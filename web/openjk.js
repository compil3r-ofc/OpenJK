// Web shell for the OpenJK single-player engine built with Emscripten.
//
// It collects the game data (the bundled test pack, or pk3 files the user
// picks from their own copy of the game), puts it into the engine's in-memory
// filesystem, connects persistent storage for saves and settings, and starts
// the engine on the page's canvas.
//
// The user's own files can be kept in the browser's private storage for this
// site (OPFS), so that they are chosen once. Nothing is ever sent anywhere.
//
// URL parameters, mainly for automated tests:
//   autostart=test   start the test level pack without a click
//   autostart=empty  start with no game data at all
//   args=...         extra engine command line, space separated
//   w=..&h=..        force the render resolution (it then no longer follows
//                    the size of the window)

const ENGINE_SCRIPT = 'openjk_sp.wasm32.js';
// The game and the renderer: wasm side modules the engine links at start-up.
const SIDE_MODULES = ['jagamewasm32.so', 'rdsp-vanilla_wasm32.so'];
const TEST_PACK = 'testpack/assets_wasmtest.pk3';
const BASE_DIR = '/game/base';
const HOME_DIR = '/home/openjk';
const STORE_DIR = 'openjk-base';   // in the browser's private storage
const MAX_LOG_LINES = 4000;
const PERSIST_DELAY_MS = 750;
const RESIZE_DELAY_MS = 600;

const $ = (id) => document.getElementById(id);
const params = new URLSearchParams(location.search);

const shell = {
	module: null,
	log: [],                 // the most recent engine output, one entry per line
	logDropped: 0,           // how many older lines are no longer in `log`
	state: 'idle',           // idle | loading | running | quit | error
	error: null,
	pickedFiles: [],
	persistTimer: 0,
	persisting: null,
	resizeTimer: 0,
	hadPointerLock: false,
	lastEscape: 0,           // when the page last saw the Esc key itself
};

// Handle for the browser console and for automated tests.
window.openjk = {
	shell,
	exec: (text) => shell.module.ccall('OpenJK_Exec', null, ['string'], [text]),
	cvar: (name) => shell.module.ccall('OpenJK_Cvar', 'string', ['string'], [name]),
	heapInUse: () => shell.module.ccall('OpenJK_HeapInUse', 'number', [], []) >>> 0,
	heapSize: () => shell.module.ccall('OpenJK_HeapSize', 'number', [], []) >>> 0,
	persist: () => persistNow(),
};

// ---------------------------------------------------------------- logging

function log(line) {
	shell.log.push(line);
	if (shell.log.length > MAX_LOG_LINES) {
		// drop in blocks rather than one line at a time
		const excess = shell.log.length - MAX_LOG_LINES + MAX_LOG_LINES / 4;
		shell.log.splice(0, excess);
		shell.logDropped += excess;
	}
	if ($('log-dialog').open) {
		renderLog();
	}
}

function renderLog() {
	const pre = $('log');
	pre.textContent = shell.log.join('\n');
	pre.scrollTop = pre.scrollHeight;
}

function setStatus(text, isError = false) {
	const el = $('status');
	el.textContent = text;
	el.classList.toggle('error', isError);
}

function showError(title, message, logText) {
	shell.state = 'error';
	shell.error = message;
	$('error-title').textContent = title;
	$('error-message').textContent = message;
	$('error-log').textContent = logText || shell.log.slice(-200).join('\n');
	if (!$('error-dialog').open) {
		$('error-dialog').showModal();
	}
	const pre = $('error-log');
	pre.scrollTop = pre.scrollHeight;
}

// ------------------------------------------------------------- game data

async function fetchBytes(url, label) {
	const response = await fetch(url);
	if (!response.ok) {
		throw new Error(`Could not download ${label} (${response.status} ${response.statusText})`);
	}
	if (!response.body) {
		return new Uint8Array(await response.arrayBuffer());
	}
	// The length the server gives is only good for showing progress and as a
	// first guess: for a compressed transfer it is the compressed size, and
	// what arrives here is larger.
	const expected = Number(response.headers.get('Content-Length')) || 0;
	const reader = response.body.getReader();
	let data = new Uint8Array(expected || 1024 * 1024);
	let received = 0;
	for (;;) {
		const { done, value } = await reader.read();
		if (done) break;
		if (received + value.length > data.length) {
			const larger = new Uint8Array(Math.max(data.length * 2, received + value.length));
			larger.set(data.subarray(0, received));
			data = larger;
		}
		data.set(value, received);
		received += value.length;
		setStatus(expected && received <= expected
			? `Downloading ${label}: ${Math.round((received / expected) * 100)}%`
			: `Downloading ${label}: ${megabytes(received)}`);
	}
	// exactly the bytes, in a buffer of its own: the filesystem may keep it
	return received === data.length ? data : data.slice(0, received);
}

const megabytes = (bytes) => `${Math.round(bytes / (1024 * 1024))} MB`;

// Read a file into memory. The engine needs every pk3 there in full, because
// it reads them synchronously, which a page cannot do with files on disk.
async function readBlob(blob, label) {
	const data = new Uint8Array(blob.size);
	const reader = blob.stream().getReader();
	let received = 0;
	for (;;) {
		const { done, value } = await reader.read();
		if (done) break;
		data.set(value, received);
		received += value.length;
		setStatus(`Reading ${label}: ${Math.round((received / Math.max(blob.size, 1)) * 100)}%`);
	}
	return data;
}

// From a selection of files or a whole folder, the pk3 files of the game's
// "base" directory: those in a folder of that name if there is one, else
// those at the top of what was chosen.
function gamePaks(files) {
	const paks = files
		.map((file) => ({ file, parts: (file.webkitRelativePath || file.relativePath || file.name).split('/').filter(Boolean) }))
		.filter(({ file }) => /\.pk3$/i.test(file.name));
	const inBase = paks.filter(({ parts }) => parts.length >= 2 && parts[parts.length - 2].toLowerCase() === 'base');
	const chosen = inBase.length ? inBase : paks.filter(({ parts }) => parts.length <= 2);
	const byName = new Map(chosen.map(({ file }) => [file.name.toLowerCase(), file]));
	return [...byName.values()].sort((a, b) => a.name.localeCompare(b.name));
}

// Files and folders dropped on the page.
async function droppedFiles(dataTransfer) {
	const entries = [...dataTransfer.items]
		.map((item) => (item.webkitGetAsEntry ? item.webkitGetAsEntry() : null))
		.filter(Boolean);
	if (!entries.length) {
		return [...dataTransfer.files];
	}
	const files = [];
	const visit = async (entry, depth) => {
		if (entry.isFile) {
			const file = await new Promise((resolve, reject) => entry.file(resolve, reject));
			file.relativePath = entry.fullPath;
			files.push(file);
		} else if (entry.isDirectory && depth < 3) {
			const reader = entry.createReader();
			for (;;) {
				const batch = await new Promise((resolve, reject) => reader.readEntries(resolve, reject));
				if (!batch.length) break;
				for (const child of batch) {
					await visit(child, depth + 1);
				}
			}
		}
	};
	for (const entry of entries) {
		await visit(entry, 0);
	}
	return files;
}

// ------------------------------------------- stored copy of the user's files

async function storeDirectory(create) {
	if (!navigator.storage || !navigator.storage.getDirectory) {
		return null;
	}
	try {
		const root = await navigator.storage.getDirectory();
		return await root.getDirectoryHandle(STORE_DIR, { create });
	} catch (err) {
		return null;
	}
}

async function storedFiles() {
	const dir = await storeDirectory(false);
	const files = [];
	if (dir) {
		for await (const handle of dir.values()) {
			if (handle.kind === 'file') {
				files.push(await handle.getFile());
			}
		}
	}
	return files.sort((a, b) => a.name.localeCompare(b.name));
}

// Whether this browser can write to its private storage from a page.
async function canStore() {
	const dir = await storeDirectory(true);
	return Boolean(dir && 'createWritable' in FileSystemFileHandle.prototype);
}

async function forgetStoredFiles() {
	const root = await navigator.storage.getDirectory();
	await root.removeEntry(STORE_DIR, { recursive: true }).catch(() => {});
}

// Replace the stored copy with these files: all of them, or none (a private
// window, for one, has little room).
async function storeFiles(files) {
	await forgetStoredFiles();
	const dir = await storeDirectory(true);
	if (navigator.storage.persist) {
		// ask the browser not to evict the copy when it is short of space
		await navigator.storage.persist().catch(() => false);
	}
	for (const file of files) {
		setStatus(`Storing ${file.name} (${megabytes(file.size)})`);
		let writable = null;
		try {
			const handle = await dir.getFileHandle(file.name, { create: true });
			writable = await handle.createWritable();
			await writable.write(file);   // streamed by the browser, not held in memory
			await writable.close();
		} catch (err) {
			if (writable) {
				await writable.abort().catch(() => {});
			}
			await forgetStoredFiles();
			throw new Error(`could not keep a copy of ${file.name} in this browser (${err.message || err}); ` +
				'the game starts from the files as chosen');
		}
	}
}

async function showStoredFiles() {
	const files = await storedFiles();
	$('stored').hidden = files.length === 0;
	if (files.length) {
		const total = files.reduce((sum, file) => sum + file.size, 0);
		$('stored-list').textContent =
			`Stored in this browser: ${files.map((file) => file.name).join(', ')} (${megabytes(total)}).`;
	}
	$('keep-option').hidden = !(await canStore());
}

function showPickedFiles(files) {
	shell.pickedFiles = gamePaks(files);
	const picked = $('picked');
	const total = shell.pickedFiles.reduce((sum, file) => sum + file.size, 0);
	picked.hidden = false;
	picked.textContent = shell.pickedFiles.length
		? `${shell.pickedFiles.length} file(s), ${megabytes(total)}: ${shell.pickedFiles.map((file) => file.name).join(', ')}`
		: 'No .pk3 files in that selection.';
	$('play-files').hidden = shell.pickedFiles.length === 0;
}

async function loadGameFiles(files, keep) {
	if (keep) {
		try {
			await storeFiles(files);
		} catch (err) {
			// the game can still be played from the files as picked
			log(`[shell] ${err.message || err}`);
		}
	}
	const out = [];
	for (const file of files) {
		out.push({ name: file.name, data: await readBlob(file, file.name) });
	}
	return out;
}

// ------------------------------------------------------------ persistence

function syncfs(populate) {
	return new Promise((resolve, reject) => {
		shell.module.FS.syncfs(populate, (err) => (err ? reject(err) : resolve()));
	});
}

// Write saves/config from the in-memory filesystem to IndexedDB.
function persistNow() {
	clearTimeout(shell.persistTimer);
	shell.persistTimer = 0;
	if (!shell.module) {
		return Promise.resolve();
	}
	// syncfs must not overlap with itself
	const run = () => syncfs(false).catch((err) => log(`[shell] could not persist files: ${err}`));
	shell.persisting = (shell.persisting || Promise.resolve()).then(run);
	return shell.persisting;
}

function persistSoon() {
	if (!shell.persistTimer) {
		shell.persistTimer = setTimeout(persistNow, PERSIST_DELAY_MS);
	}
}

// ---------------------------------------------------------------- canvas

function renderSize() {
	const forcedW = Number(params.get('w'));
	const forcedH = Number(params.get('h'));
	if (forcedW > 0 && forcedH > 0) {
		return { width: forcedW, height: forcedH };
	}
	// Render at the size of the window, in device pixels, within reason.
	const scale = Math.min(window.devicePixelRatio || 1, 2);
	let width = Math.round(window.innerWidth * scale);
	let height = Math.round(window.innerHeight * scale);
	const limit = 1920 / Math.max(width, height);
	if (limit < 1) {
		width = Math.round(width * limit);
		height = Math.round(height * limit);
	}
	// even sizes, and never smaller than the engine's 640x480 virtual screen
	width = Math.max(640, width & ~1);
	height = Math.max(480, height & ~1);
	return { width, height };
}

// Scale the canvas element to fit the window while keeping the aspect ratio
// of its drawing buffer, so that mouse positions map 1:1 onto the picture.
function fitCanvas() {
	const canvas = $('canvas');
	if (!canvas.width || !canvas.height) {
		return;
	}
	const scale = Math.min(window.innerWidth / canvas.width, window.innerHeight / canvas.height);
	canvas.style.width = `${Math.floor(canvas.width * scale)}px`;
	canvas.style.height = `${Math.floor(canvas.height * scale)}px`;
}

// The engine draws at a fixed resolution, chosen when its renderer starts.
// When the window has settled on a new size, restart the renderer at it.
function followWindowSize() {
	clearTimeout(shell.resizeTimer);
	shell.resizeTimer = setTimeout(() => {
		const canvas = $('canvas');
		const size = renderSize();
		if (shell.state !== 'running' || (size.width === canvas.width && size.height === canvas.height)) {
			return;
		}
		log(`[shell] window resized, restarting the renderer at ${size.width}x${size.height}`);
		window.openjk.exec(`set r_customwidth ${size.width}; set r_customheight ${size.height}; vid_restart`);
		// the canvas has its new size once the restart has run
		setTimeout(fitCanvas, 1000);
	}, RESIZE_DELAY_MS);
}

// ------------------------------------------------------------------ mouse

// The engine captures the mouse (pointer lock) as soon as the browser lets
// it, which is at the first click or key press. The user gets it back with
// Esc, and the browser keeps that key press to itself. The game needs it as
// well, since Esc is what opens its menu, so pass it on.
function onPointerLockChange() {
	const locked = document.pointerLockElement === $('canvas');
	const lost = shell.hadPointerLock && !locked;
	shell.hadPointerLock = locked;
	if (!lost || shell.state !== 'running' || !document.hasFocus()) {
		return;
	}
	setTimeout(() => {
		const sawEscape = performance.now() - shell.lastEscape < 500;
		// if the engine gave the mouse up itself there is nothing to pass on
		if (!sawEscape && shell.state === 'running' && shell.module.ccall('OpenJK_MouseCaptured', 'number', [], [])) {
			shell.module.ccall('OpenJK_Escape', null, [], []);
		}
	}, 60);
}

// In fullscreen some browsers let a page have the keys they otherwise keep
// for themselves (Esc, Ctrl+W). Esc then reaches the game directly and the
// mouse stays captured; holding Esc leaves fullscreen.
function lockKeyboard() {
	if (navigator.keyboard && navigator.keyboard.lock) {
		navigator.keyboard.lock().catch((err) => log(`[shell] keyboard lock refused: ${err}`));
	}
}

// ----------------------------------------------------------------- engine

function loadScript(src) {
	return new Promise((resolve, reject) => {
		const script = document.createElement('script');
		script.src = src;
		script.onload = resolve;
		script.onerror = () => reject(new Error(`Could not load ${src}`));
		document.head.append(script);
	});
}

async function startEngine(files) {
	if (shell.state !== 'idle') {
		return;
	}
	shell.state = 'loading';
	for (const button of document.querySelectorAll('#launcher button')) {
		button.disabled = true;
	}

	setStatus('Loading the engine');
	await loadScript(ENGINE_SCRIPT);

	// The engine needs the bytes of its side modules a second time when it
	// starts one of them afresh (new map, video restart), so download them
	// here and let the dynamic linker take them from memory.
	const sideModules = {};
	const sideModuleUrls = {};
	for (const name of SIDE_MODULES) {
		sideModules[name] = await fetchBytes(name, name);
		sideModuleUrls[name] = URL.createObjectURL(new Blob([sideModules[name]], { type: 'application/wasm' }));
	}
	setStatus('Starting the engine');

	const canvas = $('canvas');
	const size = renderSize();

	const module = await globalThis.createOpenJK({
		canvas,
		noInitialRun: true,
		print: log,
		printErr: log,
		locateFile: (path) => sideModuleUrls[path] || path,
		openjkSideModules: sideModules,
		// hooks called by the engine, see shared/sys/sys_emscripten.cpp
		openjkOnError: (message, logText) => showError('The engine stopped', message, logText),
		openjkOnQuit: (code) => {
			if (shell.state === 'running') {
				shell.state = 'quit';
			}
			log(`[shell] engine exited with code ${code}`);
			persistNow();
			if (code === 0 && !params.has('autostart')) {
				location.reload();
			}
		},
		openjkPersist: persistSoon,
	});
	shell.module = module;
	for (const url of Object.values(sideModuleUrls)) {
		URL.revokeObjectURL(url);
	}

	const { FS } = module;
	FS.mkdirTree(BASE_DIR);
	for (const file of files) {
		// canOwn: the engine's filesystem takes the buffer instead of copying it
		FS.writeFile(`${BASE_DIR}/${file.name}`, file.data, { canOwn: true });
	}

	setStatus('Restoring saved games and settings');
	FS.mkdirTree(HOME_DIR);
	FS.mount(module.IDBFS, {}, HOME_DIR);
	try {
		await syncfs(true);
	} catch (err) {
		log(`[shell] persistent storage is not available: ${err}`);
	}

	const args = [
		'+set', 'r_mode', '-1',
		'+set', 'r_customwidth', String(size.width),
		'+set', 'r_customheight', String(size.height),
		...(params.get('args') || '').split(' ').filter(Boolean),
	];

	$('launcher').hidden = true;
	$('stage').hidden = false;
	setStatus('');
	shell.state = 'running';
	log(`[shell] starting engine: ${args.join(' ')}`);

	// Returns once main() has set up the frame callback, or after the engine
	// has stopped itself with an error; throws if main() fails otherwise.
	module.callMain(args);
	fitCanvas();
	canvas.focus();
}

function start(getFiles) {
	return Promise.resolve()
		.then(getFiles)
		.then(startEngine)
		.catch((err) => {
			log(`[shell] ${err && err.stack ? err.stack : err}`);
			if (shell.state === 'error') {
				return;
			}
			showError('Could not start the engine', String(err && err.message ? err.message : err));
			setStatus('Could not start. See the log for details.', true);
		});
}

// --------------------------------------------------------------------- UI

$('play-test').addEventListener('click', () => {
	start(async () => [{ name: 'assets_wasmtest.pk3', data: await fetchBytes(TEST_PACK, 'the test level') }]);
});

$('pick-files').addEventListener('change', (event) => showPickedFiles([...event.target.files]));
$('pick-folder').addEventListener('change', (event) => showPickedFiles([...event.target.files]));

const dropTarget = $('own-files');
dropTarget.addEventListener('dragover', (event) => {
	event.preventDefault();
	dropTarget.classList.add('drop-target');
});
dropTarget.addEventListener('dragleave', () => dropTarget.classList.remove('drop-target'));
dropTarget.addEventListener('drop', (event) => {
	event.preventDefault();
	dropTarget.classList.remove('drop-target');
	droppedFiles(event.dataTransfer).then(showPickedFiles, (err) => setStatus(`Could not read what was dropped: ${err}`, true));
});

$('play-files').addEventListener('click', () => {
	const keep = !$('keep-option').hidden && $('keep-files').checked;
	start(() => loadGameFiles(shell.pickedFiles, keep));
});

$('play-stored').addEventListener('click', () => {
	start(async () => loadGameFiles(await storedFiles(), false));
});

$('forget-stored').addEventListener('click', () => {
	forgetStoredFiles().then(showStoredFiles);
});

$('fullscreen').addEventListener('click', () => {
	if (document.fullscreenElement) {
		document.exitFullscreen();
	} else {
		$('stage').requestFullscreen().then(lockKeyboard, (err) => log(`[shell] fullscreen refused: ${err}`));
	}
	$('canvas').focus();
});

$('show-log').addEventListener('click', () => {
	renderLog();
	$('log-dialog').showModal();
});

$('error-reload').addEventListener('click', () => location.reload());

window.addEventListener('resize', () => {
	fitCanvas();
	followWindowSize();
});
document.addEventListener('fullscreenchange', () => {
	if (!document.fullscreenElement && navigator.keyboard && navigator.keyboard.unlock) {
		navigator.keyboard.unlock();
	}
	fitCanvas();
	followWindowSize();
});
document.addEventListener('pointerlockchange', onPointerLockChange);
window.addEventListener('keydown', (event) => {
	if (event.code === 'Escape') {
		shell.lastEscape = performance.now();
	}
}, true);

// Ctrl is the game's attack key and W walks forward, and Ctrl+W closes a
// browser tab. A page cannot stop that, but it can have the browser ask
// first while a game is running.
window.addEventListener('beforeunload', (event) => {
	if (shell.state === 'running') {
		event.preventDefault();
		event.returnValue = '';
	}
});

// Last chance to write saves before the tab goes away.
document.addEventListener('visibilitychange', () => {
	if (document.visibilityState === 'hidden' && shell.state === 'running') {
		persistNow();
	}
});

// A trap or an uncaught exception inside the engine ends up here.
window.addEventListener('error', (event) => {
	if (shell.state === 'running' || shell.state === 'loading') {
		const detail = event.error && event.error.stack ? event.error.stack : event.message;
		log(`[shell] uncaught error: ${detail}`);
		showError('The engine crashed', String(event.message || event.error));
	}
});

window.addEventListener('unhandledrejection', (event) => {
	if (shell.state === 'running' || shell.state === 'loading') {
		const reason = event.reason;
		log(`[shell] unhandled rejection: ${reason && reason.stack ? reason.stack : reason}`);
		showError('The engine crashed', String(reason && reason.message ? reason.message : reason));
	}
});

// ---------------------------------------------------------------- autostart

shell.ready = showStoredFiles().catch((err) => log(`[shell] could not look for stored files: ${err}`));

switch (params.get('autostart')) {
	case 'test':
		$('play-test').click();
		break;
	case 'empty':
		start(() => []);
		break;
	default:
		break;
}

// The helpers that can be tried without starting the engine, for the tests.
export { droppedFiles, fetchBytes, gamePaks, readBlob, renderSize };
