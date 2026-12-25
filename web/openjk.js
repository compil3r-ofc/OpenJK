// Web shell for the OpenJK single-player engine built with Emscripten.
//
// It collects the game data (the bundled test pack, or pk3 files the user
// picks from their own copy of the game), puts it into the engine's in-memory
// filesystem, connects persistent storage for saves and settings, and starts
// the engine on the page's canvas.
//
// URL parameters, mainly for automated tests:
//   autostart=test   start the test level pack without a click
//   autostart=empty  start with no game data at all
//   args=...         extra engine command line, space separated
//   w=..&h=..        force the render resolution

const ENGINE_SCRIPT = 'openjk_sp.wasm32.js';
// The game and the renderer: wasm side modules the engine links at start-up.
const SIDE_MODULES = ['jagamewasm32.so', 'rdsp-vanilla_wasm32.so'];
const TEST_PACK = 'testpack/assets_wasmtest.pk3';
const BASE_DIR = '/game/base';
const HOME_DIR = '/home/openjk';
const MAX_LOG_LINES = 4000;
const PERSIST_DELAY_MS = 750;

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
};

// Handle for the browser console and for automated tests.
window.openjk = {
	shell,
	exec: (text) => shell.module.ccall('OpenJK_Exec', null, ['string'], [text]),
	cvar: (name) => shell.module.ccall('OpenJK_Cvar', 'string', ['string'], [name]),
	heapInUse: () => shell.module.ccall('OpenJK_HeapInUse', 'number', [], []) >>> 0,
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
	const total = Number(response.headers.get('Content-Length')) || 0;
	if (!response.body || !total) {
		return new Uint8Array(await response.arrayBuffer());
	}
	const data = new Uint8Array(total);
	const reader = response.body.getReader();
	let received = 0;
	for (;;) {
		const { done, value } = await reader.read();
		if (done) break;
		if (received + value.length > total) {
			throw new Error(`${label} is larger than the server said it would be`);
		}
		data.set(value, received);
		received += value.length;
		setStatus(`Downloading ${label}: ${Math.round((received / total) * 100)}%`);
	}
	return data.subarray(0, received);
}

async function readPickedFiles(files) {
	const out = [];
	for (const file of files) {
		setStatus(`Reading ${file.name}`);
		out.push({ name: file.name, data: new Uint8Array(await file.arrayBuffer()) });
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

	try {
		module.callMain(args);
	} catch (err) {
		// "unwind" is how Emscripten leaves main() while keeping the frame
		// callback alive; anything else is a real failure.
		if (err !== 'unwind' && !(err && err.name === 'ExitStatus')) {
			throw err;
		}
	}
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

$('pick-files').addEventListener('change', (event) => {
	shell.pickedFiles = [...event.target.files].filter((file) => /\.pk3$/i.test(file.name));
	const picked = $('picked');
	const megabytes = shell.pickedFiles.reduce((sum, file) => sum + file.size, 0) / (1024 * 1024);
	picked.hidden = false;
	picked.textContent = shell.pickedFiles.length
		? `${shell.pickedFiles.length} file(s), ${megabytes.toFixed(0)} MB: ${shell.pickedFiles.map((f) => f.name).join(', ')}`
		: 'No .pk3 files in that selection.';
	$('play-files').hidden = shell.pickedFiles.length === 0;
});

$('play-files').addEventListener('click', () => {
	start(() => readPickedFiles(shell.pickedFiles));
});

$('fullscreen').addEventListener('click', () => {
	if (document.fullscreenElement) {
		document.exitFullscreen();
	} else {
		$('stage').requestFullscreen().catch((err) => log(`[shell] fullscreen refused: ${err}`));
	}
	$('canvas').focus();
});

$('show-log').addEventListener('click', () => {
	renderLog();
	$('log-dialog').showModal();
});

$('error-reload').addEventListener('click', () => location.reload());

window.addEventListener('resize', fitCanvas);
document.addEventListener('fullscreenchange', fitCanvas);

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
