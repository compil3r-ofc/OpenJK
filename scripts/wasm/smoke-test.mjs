#!/usr/bin/env node
// Browser smoke test for the WebAssembly build.
//
//   node scripts/wasm/smoke-test.mjs [dist-dir] [output-dir] [test...]
//
// Tests: no-assets, menu, level, combat, save, input, launcher, bigpak,
// helpers, failures, quit (default: all of them). "bigpak" writes a 1.3 GB
// file to the output directory while it runs; OPENJK_BIGPAK_MB changes its
// size.
//
// Serves the built distribution, opens it in headless Chromium (Playwright,
// WebGL on the SwiftShader software rasteriser) and checks that the engine
// starts, draws, and reports errors the way the native build does.
// Screenshots and engine logs are written to the output directory.
// Exit status is 0 only if every check passes.
//
// With OPENJK_COVERAGE=<directory> the run also records what it executed:
// of the page's script (the browser's own coverage data) and, if the engine
// was built with WasmCoverage, of the engine. scripts/wasm/coverage.sh does
// that and reports on it.

import { createRequire } from 'node:module';
import {
	closeSync, copyFileSync, mkdirSync, openSync, readdirSync, readFileSync, rmSync, writeFileSync, writeSync,
} from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { crc32 } from 'node:zlib';
import { serve } from './serve.mjs';

const require = createRequire(import.meta.url);
const { chromium } = require('playwright');

const root = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const distDir = resolve(process.argv[2] || join(root, 'build-wasm/dist'));
const outDir = resolve(process.argv[3] || join(root, 'build-wasm/test-results'));
mkdirSync(outDir, { recursive: true });

const WIDTH = 800;
const HEIGHT = 600;
const ENGINE_ARGS = '+set in_nograb 1 +set developer 1 +set s_volume 0';
const LEVEL_ARGS = '+set in_nograb 1 +set developer 1 +set s_volume 0.8';
const BROWSER_ARGS = [
	'--use-gl=angle',
	'--use-angle=swiftshader',
	'--enable-unsafe-swiftshader',
	'--ignore-gpu-blocklist',
	'--autoplay-policy=no-user-gesture-required',
];
if (process.env.OPENJK_COVERAGE) {
	// Without this a reloaded page reuses its compiled scripts, and for those
	// the browser only says which functions ran, not which lines.
	BROWSER_ARGS.push('--js-flags=--no-compilation-cache');
}
const results = [];

function check(name, ok, detail = '') {
	results.push({ name, ok });
	console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${detail ? `  (${detail})` : ''}`);
}

// ---------------------------------------------------------------- coverage

const coverageDir = process.env.OPENJK_COVERAGE ? resolve(process.env.OPENJK_COVERAGE) : null;
const COVERED_SCRIPTS = ['openjk.js', 'openjk_sp.wasm32.js'];
const scriptCounts = new Map();   // script name -> { source, counts per character }
const profilers = new Map();      // page -> its DevTools session
let engineProfiles = 0;
if (coverageDir) {
	mkdirSync(coverageDir, { recursive: true });
}

// The engine's execution counts, which it writes to a file in its in-memory
// filesystem: when asked to, and when it exits. Fetched before a page goes.
async function collectEngineProfile(page) {
	const profiler = profilers.get(page);
	if (!profiler) return;
	const expression = `(() => {
		const shell = window.openjk && window.openjk.shell;
		const module = shell && shell.module;
		if (!module || typeof module._OpenJK_WriteCoverage !== 'function') return null;
		try {
			if (shell.state === 'running') module._OpenJK_WriteCoverage();
			const bytes = module.FS.readFile('/openjk.profraw');
			let text = '';
			for (let i = 0; i < bytes.length; i += 32768) {
				text += String.fromCharCode.apply(null, bytes.subarray(i, i + 32768));
			}
			return btoa(text);
		} catch {
			return null;
		}
	})()`;
	const answer = await profiler.send('Runtime.evaluate', { expression, returnByValue: true }).catch(() => null);
	const encoded = answer && answer.result && answer.result.value;
	if (encoded) {
		writeFileSync(join(coverageDir, `engine-${String(++engineProfiles).padStart(3, '0')}.profraw`), Buffer.from(encoded, 'base64'));
	}
}

// What the browser recorded for the page's scripts since it was last asked:
// for every function a list of nested ranges with execution counts. Flattened
// to a count per character (inner ranges over outer ones) and added up.
async function collectScriptCoverage(page) {
	const profiler = profilers.get(page);
	if (!profiler) return;
	const { result } = await profiler.send('Profiler.takePreciseCoverage').catch(() => ({ result: [] }));
	for (const entry of result) {
		let name = null;
		try {
			name = COVERED_SCRIPTS.find((script) => new URL(entry.url).pathname.endsWith(`/${script}`));
		} catch {
			// not a URL: something the test evaluated
		}
		if (!name) continue;
		let total = scriptCounts.get(name);
		if (!total) {
			const source = readFileSync(join(distDir, name), 'utf8');
			total = { source, counts: new Float64Array(source.length) };
			scriptCounts.set(name, total);
		}
		const ranges = entry.functions.flatMap((fn) => fn.ranges);
		ranges.sort((a, b) => a.startOffset - b.startOffset || b.endOffset - a.endOffset);
		const once = new Uint32Array(total.source.length);
		for (const range of ranges) {
			once.fill(range.count, range.startOffset, range.endOffset);
		}
		for (let i = 0; i < once.length; i++) {
			total.counts[i] += once[i];
		}
	}
}

async function startCoverage(page) {
	if (!coverageDir) return;
	const profiler = await page.context().newCDPSession(page);
	await profiler.send('Profiler.enable');
	await profiler.send('Profiler.startPreciseCoverage', { callCount: true, detailed: true });
	profilers.set(page, profiler);
}

// One record per script in lcov's format: for every line with code on it,
// how often the code that starts the line ran.
function writeScriptCoverage() {
	if (!coverageDir) return;
	for (const [name, { source, counts }] of scriptCounts) {
		const records = [`SF:${name}`];
		let offset = 0;
		let inComment = false;
		source.split('\n').forEach((line, index) => {
			const text = line.trim();
			const lineOffset = offset;
			offset += line.length + 1;
			if (inComment) {
				inComment = !text.includes('*/');
				return;
			}
			if (text.startsWith('/*') && !text.includes('*/')) {
				inComment = true;
				return;
			}
			// no code, or nothing but the end of something that began earlier
			if (!text || text.startsWith('//') || text.startsWith('/*') || /^[\])}>;,]+$/.test(text)) return;
			const first = lineOffset + line.length - line.trimStart().length;
			records.push(`DA:${index + 1},${counts[first]}`);
		});
		records.push('end_of_record', '');
		writeFileSync(join(coverageDir, `${name}.lcov`), records.join('\n'));
	}
}

// A page's scripts, and their counts, are gone once it has navigated: the
// tests leave a page through these two, which fetch the data first.
async function reloadPage(page) {
	await collectEngineProfile(page);
	await collectScriptCoverage(page);
	await page.reload();
}

async function closePage(page) {
	await collectEngineProfile(page);
	await collectScriptCoverage(page);
	await page.close();
}

// ------------------------------------------------------------ page helpers

// `browser` is the shared browser, or a context of its own (see testBigPak).
async function openPage(browser, query, initScript = null) {
	const page = typeof browser.newContext === 'function'
		? await browser.newPage({ viewport: { width: WIDTH, height: HEIGHT } })
		: await browser.newPage();
	if (initScript) {
		await page.addInitScript(initScript);
	}
	await startCoverage(page);
	const problems = [];
	// The page has the browser ask before a running game is left. Say yes,
	// and keep note of having been asked.
	const dialogs = [];
	page.on('dialog', (dialog) => {
		dialogs.push(dialog.type());
		dialog.accept().catch(() => {});
	});
	page.on('pageerror', (error) => problems.push(`pageerror: ${error.stack || error}`));
	page.on('requestfailed', (request) => problems.push(`requestfailed: ${request.url()}`));
	page.on('console', (message) => {
		if (message.type() === 'error') {
			problems.push(`console.error: ${message.text()}`);
		}
	});
	await page.goto(`${baseUrl}?${query}`);
	return { page, problems, dialogs };
}

const shellState = (page) => page.evaluate(() => window.openjk.shell.state);
const shellError = (page) => page.evaluate(() => window.openjk.shell.error);
const engineLog = (page) => page.evaluate(() => window.openjk.shell.log.join('\n'));
const exec = (page, text) => page.evaluate((command) => window.openjk.exec(command), text);

// Lines are counted from the start of the run; the page only keeps the most
// recent ones (shell.logDropped says how many are gone).
const logLength = (page) => page.evaluate(() => window.openjk.shell.logDropped + window.openjk.shell.log.length);

// Wait until a line matching `pattern` (a string or a RegExp) has been logged
// at or after line `from`. Returns the line and the number of the next one.
async function waitForLog(page, pattern, { from = 0, timeout = 60000 } = {}) {
	const isRegExp = pattern instanceof RegExp;
	const handle = await page.waitForFunction(
		([source, flags, start]) => {
			const { log, logDropped, state } = window.openjk.shell;
			const matches = flags === null
				? (line) => line.includes(source)
				: (line) => new RegExp(source, flags).test(line);
			for (let i = Math.max(0, start - logDropped); i < log.length; i++) {
				if (matches(log[i])) return { line: log[i], next: logDropped + i + 1 };
			}
			if (state === 'error') return { failed: window.openjk.shell.error || 'engine error' };
			return null;
		},
		[isRegExp ? pattern.source : pattern, isRegExp ? pattern.flags : null, from],
		{ timeout },
	);
	const found = await handle.jsonValue();
	if (found.failed) {
		throw new Error(`engine stopped while waiting for ${pattern}: ${found.failed}`);
	}
	return found;
}

// Grab the WebGL canvas right after the engine has drawn a frame. The
// drawing buffer is only readable inside the same animation frame, so this
// registers its callback after the engine's and reads there.
async function captureCanvas(page, file) {
	const capture = await page.evaluate(() => new Promise((done) => {
		requestAnimationFrame(() => {
			const canvas = document.getElementById('canvas');
			const url = canvas.toDataURL('image/png');
			const image = new Image();
			image.onload = () => {
				const copy = document.createElement('canvas');
				copy.width = canvas.width;
				copy.height = canvas.height;
				const context = copy.getContext('2d');
				context.drawImage(image, 0, 0);
				const { data } = context.getImageData(0, 0, copy.width, copy.height);
				let sum = 0;
				let sumSquares = 0;
				const count = data.length / 4;
				for (let i = 0; i < data.length; i += 4) {
					const luma = 0.2126 * data[i] + 0.7152 * data[i + 1] + 0.0722 * data[i + 2];
					sum += luma;
					sumSquares += luma * luma;
				}
				const mean = sum / count;
				done({ url, width: canvas.width, height: canvas.height, mean, deviation: Math.sqrt(sumSquares / count - mean * mean) });
			};
			image.src = url;
		});
	}));
	writeFileSync(join(outDir, file), Buffer.from(capture.url.split(',')[1], 'base64'));
	return capture;
}

async function saveLog(page, file) {
	writeFileSync(join(outDir, file), await engineLog(page));
}

// Where the camera is, read back through the game's own "viewpos" command.
async function viewpos(page) {
	const mark = await logLength(page);
	await exec(page, 'viewpos');
	const { line } = await waitForLog(page, /\((-?\d+) (-?\d+) (-?\d+)\) : (-?\d+)/, { from: mark, timeout: 15000 });
	const [, x, y, z, yaw] = line.match(/\((-?\d+) (-?\d+) (-?\d+)\) : (-?\d+)/).map(Number);
	return { x, y, z, yaw };
}

async function holdKey(page, key, ms) {
	await page.keyboard.down(key);
	await page.waitForTimeout(ms);
	await page.keyboard.up(key);
}

// Records the loudest sample the engine hands to the browser. SDL's audio
// callback runs in a ScriptProcessorNode; this wraps its handler.
function tapAudio() {
	window.openjkAudioPeak = 0;
	const property = Object.getOwnPropertyDescriptor(ScriptProcessorNode.prototype, 'onaudioprocess');
	Object.defineProperty(ScriptProcessorNode.prototype, 'onaudioprocess', {
		configurable: true,
		get() {
			return property.get.call(this);
		},
		set(handler) {
			property.set.call(this, typeof handler !== 'function' ? handler : function (event) {
				handler.call(this, event);
				for (let channel = 0; channel < event.outputBuffer.numberOfChannels; channel++) {
					for (const sample of event.outputBuffer.getChannelData(channel)) {
						if (Math.abs(sample) > window.openjkAudioPeak) window.openjkAudioPeak = Math.abs(sample);
					}
				}
			});
		},
	});
}

// ------------------------------------------------------------------ tests

// With no game data the engine must stop with its usual fatal error, and the
// page must show it. This exercises module instantiation, dynamic linking
// and the fatal error path.
async function testNoAssets(browser) {
	const { page, problems } = await openPage(browser, 'autostart=empty');
	try {
		await page.waitForFunction(() => window.openjk.shell.state === 'error', null, { timeout: 60000 });
		const error = await shellError(page);
		check('no assets: engine reports the missing default.cfg', /default\.cfg/.test(error || ''), error);
		check('no assets: error dialog is shown', await page.locator('#error-dialog').evaluate((dialog) => dialog.open));
	} catch (error) {
		check('no assets: engine reports the missing default.cfg', false, String(error));
	}
	await saveLog(page, 'no-assets.log');
	if (problems.length) console.log(`      page problems: ${problems.join(' | ')}`);
	await closePage(page);
}

// With the test pack the engine must reach the main menu and draw it, survive
// a recoverable (drop) error, and stop cleanly on a fatal one.
async function testMenu(browser) {
	const query = `autostart=test&w=${WIDTH}&h=${HEIGHT}&args=${encodeURIComponent(ENGINE_ARGS)}`;
	const { page, problems } = await openPage(browser, query);
	try {
		await waitForLog(page, 'Common Initialization Complete');
		await page.waitForTimeout(1500);

		const menu = await captureCanvas(page, 'menu.png');
		check('menu: engine is running', (await shellState(page)) === 'running', await shellError(page));
		check('menu: canvas has the requested size', menu.width === WIDTH && menu.height === HEIGHT, `${menu.width}x${menu.height}`);
		check('menu: something is drawn', menu.deviation > 10, `luma mean ${menu.mean.toFixed(1)}, deviation ${menu.deviation.toFixed(1)}`);

		const log = await engineLog(page);
		check('menu: renderer runs on gl4es', /GL_RENDERER: GL4ES/.test(log));
		check('menu: no GL error during start-up', !/glGetError\(\) = /.test(log));

		// ERR_DROP is a C++ exception thrown in the engine and caught in its
		// frame loop; the engine must carry on afterwards.
		let mark = await logLength(page);
		await exec(page, 'error drop');
		await waitForLog(page, 'Testing drop error', { from: mark });
		await page.waitForTimeout(1500);
		const afterDrop = await captureCanvas(page, 'after-drop.png');
		check('drop error: engine keeps running', (await shellState(page)) === 'running', await shellError(page));
		check('drop error: still drawing', afterDrop.deviation > 10, `deviation ${afterDrop.deviation.toFixed(1)}`);

		mark = await logLength(page);
		await exec(page, 'error');
		await page.waitForFunction(() => window.openjk.shell.state === 'error', null, { timeout: 30000 });
		const error = await shellError(page);
		check('fatal error: reported to the page', /Testing fatal error/.test(error || ''), error);
	} catch (error) {
		check('menu: test completed', false, String(error));
	}
	await saveLog(page, 'menu.log');
	const unexpected = problems.filter((problem) => !/ScriptProcessorNode/.test(problem));
	check('menu: no page errors', unexpected.length === 0, unexpected.join(' | '));
	await closePage(page);
}

// The test level: started from the main menu the way a player would, then
// driven with key presses. Positions are read back with "viewpos"; the
// camera sits 80 units behind the wizard, who starts at (0, -160) facing +y.
async function testLevel(browser) {
	const query = `autostart=test&w=${WIDTH}&h=${HEIGHT}&args=${encodeURIComponent(LEVEL_ARGS)}`;
	const { page, problems } = await openPage(browser, query, tapAudio);
	try {
		await waitForLog(page, 'Common Initialization Complete');
		await page.waitForTimeout(1500);

		// Down moves the focus to the first button, "Start test level".
		await page.focus('#canvas');
		await page.keyboard.press('ArrowDown', { delay: 80 });
		await page.waitForTimeout(300);
		await page.keyboard.press('Enter', { delay: 80 });
		await waitForLog(page, 'SV_ClientEnterWorld', { timeout: 120000 });
		check('level: starts from the main menu', true);
		await page.waitForTimeout(4000);

		const start = await viewpos(page);
		check('level: wizard stands at the start point',
			Math.abs(start.x) <= 2 && Math.abs(start.y + 240) <= 4 && start.yaw === 90, JSON.stringify(start));

		const level = await captureCanvas(page, 'level.png');
		check('level: engine is running', (await shellState(page)) === 'running', await shellError(page));
		check('level: something is drawn', level.deviation > 10, `luma mean ${level.mean.toFixed(1)}, deviation ${level.deviation.toFixed(1)}`);

		// forward for two seconds: out of the first room, towards the door
		// one second of walking stays well short of the door: opening it lets
		// the skeleton in the next room see the wizard, and that fight belongs
		// to the combat test
		await holdKey(page, 'KeyW', 1000);
		await page.waitForTimeout(500);
		const walked = await viewpos(page);
		check('level: W walks the wizard forward', walked.y - start.y > 150 && Math.abs(walked.x - start.x) < 30,
			`moved ${walked.y - start.y} units, now at ${JSON.stringify(walked)}`);

		await holdKey(page, 'ArrowLeft', 600);
		await page.waitForTimeout(300);
		const turned = await viewpos(page);
		check('level: the arrow key turns the view', turned.yaw > walked.yaw + 20, `yaw ${walked.yaw} -> ${turned.yaw}`);

		// The first swing lights the sword, which is loud enough to measure.
		await page.evaluate(() => { window.openjkAudioPeak = 0; });
		await holdKey(page, 'ControlLeft', 150);
		await page.waitForTimeout(1500);
		const peak = await page.evaluate(() => window.openjkAudioPeak);
		const audioState = await page.evaluate(() => window.openjk.shell.module.SDL2?.audioContext?.state);
		check('level: swinging the sword makes sound', peak > 0.01, `peak sample ${peak.toFixed(3)}, audio context ${audioState}`);
		await captureCanvas(page, 'level-swing.png');

		// A video restart starts the renderer module afresh. What the old
		// state of a module still held on the heap is lost every time (see
		// "MODULE LOADING" in sys_emscripten.cpp); it has to stay a little.
		const heapInUse = () => page.evaluate(() => window.openjk.heapInUse() / (1024 * 1024));
		const heapBefore = await heapInUse();
		const beforeRestart = await viewpos(page);
		let mark = await logLength(page);
		await exec(page, 'vid_restart');
		await waitForLog(page, 'rdsp-vanilla_wasm32.so: initial state restored', { from: mark, timeout: 60000 });
		await page.waitForTimeout(4000);
		const restarted = await captureCanvas(page, 'level-vid-restart.png');
		check('video restart: engine keeps running', (await shellState(page)) === 'running', await shellError(page));
		check('video restart: still drawing', restarted.deviation > 10, `deviation ${restarted.deviation.toFixed(1)}`);
		const afterRestart = await viewpos(page);
		check('video restart: the game carries on where it was',
			Math.abs(afterRestart.x - beforeRestart.x) <= 4 && Math.abs(afterRestart.y - beforeRestart.y) <= 4
				&& Math.abs(afterRestart.yaw - beforeRestart.yaw) <= 2,
			`${JSON.stringify(beforeRestart)} -> ${JSON.stringify(afterRestart)}`);
		const heapRestarted = await heapInUse();
		check('video restart: the heap grows by little', heapBefore > 1 && heapRestarted - heapBefore < 4,
			`${heapBefore.toFixed(1)} MB -> ${heapRestarted.toFixed(1)} MB`);

		// Loading a map starts the game module afresh.
		mark = await logLength(page);
		await exec(page, 'map wasm_test');
		await waitForLog(page, 'jagamewasm32.so: initial state restored', { from: mark, timeout: 60000 });
		await waitForLog(page, 'SV_ClientEnterWorld', { from: mark, timeout: 120000 });
		await page.waitForTimeout(4000);
		const again = await viewpos(page);
		check('second load: wizard is back at the start point',
			Math.abs(again.x) <= 2 && Math.abs(again.y + 240) <= 4 && again.yaw === 90, JSON.stringify(again));
		const reloaded = await captureCanvas(page, 'level-second-load.png');
		check('second load: engine keeps running', (await shellState(page)) === 'running', await shellError(page));
		check('second load: still drawing', reloaded.deviation > 10, `deviation ${reloaded.deviation.toFixed(1)}`);
		const heapAgain = await heapInUse();
		check('second load: the heap grows by little', heapAgain - heapRestarted < 4,
			`${heapRestarted.toFixed(1)} MB -> ${heapAgain.toFixed(1)} MB`);

		const log = await engineLog(page);
		check('level: no GL error', !/glGetError\(\) = /.test(log));
	} catch (error) {
		check('level: test completed', false, String(error));
	}
	await saveLog(page, 'level.log');
	const unexpected = problems.filter((problem) => !/ScriptProcessorNode/.test(problem));
	check('level: no page errors', unexpected.length === 0, unexpected.join(' | '));
	await closePage(page);
}

// Damage the game reports (g_debugDamage 1) at or after log line `from`:
// who was hit (entity number, 0 is the player), their health before the
// hit, and how much health and armour it took.
async function damageEvents(page, from) {
	return page.evaluate((start) => {
		const { log, logDropped } = window.openjk.shell;
		const events = [];
		for (let i = Math.max(0, start - logDropped); i < log.length; i++) {
			const match = log[i].match(/client:(\d+) health:(-?\d+) damage:(-?\d+) armor:(-?\d+)/);
			if (match) {
				const [, target, health, damage, armor] = match.map(Number);
				events.push({ target, health, damage, armor });
			}
		}
		return events;
	}, from);
}

// Walk forward until the camera (80 units behind the wizard) has reached
// `cameraY`, in bursts that get shorter as the target gets closer.
async function walkNorthTo(page, cameraY) {
	let position = await viewpos(page);
	for (let i = 0; i < 25 && position.y < cameraY; i++) {
		const ms = Math.min(1500, Math.max(40, (cameraY - position.y) * 3));   // about 0.25 units per ms
		await holdKey(page, 'KeyW', ms);
		await page.waitForTimeout(300);
		position = await viewpos(page);
	}
	return position;
}

async function loadTestLevel(page, extra = []) {
	const mark = await logLength(page);
	await exec(page, 'devmap wasm_test');
	await waitForLog(page, 'SV_ClientEnterWorld', { from: mark, timeout: 120000 });
	await page.waitForTimeout(3000);
	// the wizard cannot die, so that a scripted fight always runs its course
	for (const command of ['undying', 'set g_debugDamage 1', ...extra]) {
		await exec(page, command);
	}
	await page.waitForTimeout(300);
}

// The skeleton waits in the second room, 1060 units north of the start, and
// attacks on sight once the door between the rooms opens.
//
// "slay": with "notarget" it does not react to the wizard, who walks up to
// it and swings until it is dead.
// "duel": the wizard stops in the corridor, 450 units and a doorway short of
// the skeleton, and waits, facing it. To land a hit the skeleton has to
// notice him, follow the waypoints to him and attack. (He must face it: the
// duelist AI often holds back from an enemy whose back is turned, and did so
// for the whole wait in about one run in three.) Its spawn script (the game's
// ICARUS scripting) is checked on the way.
async function testCombat(browser) {
	const query = `autostart=test&w=${WIDTH}&h=${HEIGHT}&args=${encodeURIComponent(LEVEL_ARGS)}`;
	const { page, problems } = await openPage(browser, query);
	try {
		await waitForLog(page, 'Common Initialization Complete');
		await page.waitForTimeout(1500);
		await page.focus('#canvas');

		await loadTestLevel(page, ['notarget']);
		let mark = await logLength(page);
		const reached = await walkNorthTo(page, 765);
		check('slay: wizard walks up to the skeleton', reached.y >= 765 && reached.y < 800 && Math.abs(reached.x) < 20, JSON.stringify(reached));
		await captureCanvas(page, 'combat-before.png');

		let hits = [];
		let killed = false;
		for (let swing = 0; swing < 40 && !killed; swing++) {
			await holdKey(page, 'ControlLeft', 150);
			await page.waitForTimeout(550);
			hits = (await damageEvents(page, mark)).filter((event) => event.target !== 0);
			killed = hits.some((event) => event.damage >= event.health);
		}
		const summary = hits.map((event) => `${event.health}-${event.damage}`).join(' ');
		check('slay: the sword damages the skeleton', hits.some((event) => event.damage > 0), summary);
		check('slay: the skeleton dies', killed, summary);
		await page.waitForTimeout(2500);
		const dead = await captureCanvas(page, 'combat-slain.png');
		check('slay: engine keeps running', (await shellState(page)) === 'running', await shellError(page));
		check('slay: still drawing', dead.deviation > 10, `deviation ${dead.deviation.toFixed(1)}`);

		mark = await logLength(page);
		await exec(page, 'set g_ICARUSDebug 4');   // scripts log each command they run
		await loadTestLevel(page);
		const scripted = await waitForLog(page, 'set( "SET_CHASE_ENEMIES", "true" )', { from: mark, timeout: 5000 }).then(() => true, () => false);
		check('duel: the skeleton\'s spawn script runs', scripted);
		await exec(page, 'set g_ICARUSDebug 0');
		mark = await logLength(page);
		const stand = await walkNorthTo(page, 350);
		check('duel: wizard stops in the corridor', stand.y >= 350 && stand.y < 420, JSON.stringify(stand));
		let wounds = [];
		for (let waited = 0; waited < 60 && !wounds.length; waited++) {
			await page.waitForTimeout(500);
			wounds = (await damageEvents(page, mark)).filter((event) => event.target === 0 && (event.damage > 0 || event.armor > 0));
		}
		check('duel: the skeleton comes after the wizard and hits him', wounds.length > 0,
			wounds.map((event) => `health ${event.health}, damage ${event.damage}, armour ${event.armor}`).join(' | '));
		const after = await captureCanvas(page, 'combat-duel.png');
		check('duel: engine keeps running', (await shellState(page)) === 'running', await shellError(page));
		check('duel: still drawing', after.deviation > 10, `deviation ${after.deviation.toFixed(1)}`);
	} catch (error) {
		check('combat: test completed', false, String(error));
	}
	await saveLog(page, 'combat.log');
	const unexpected = problems.filter((problem) => !/ScriptProcessorNode/.test(problem));
	check('combat: no page errors', unexpected.length === 0, unexpected.join(' | '));
	await closePage(page);
}

// Files under the engine's home path that match `pattern`, with their sizes.
function homeFiles(page, pattern) {
	return page.evaluate((source) => {
		const { FS } = window.openjk.shell.module;
		const matches = new RegExp(source);
		const found = [];
		const walk = (dir) => {
			for (const name of FS.readdir(dir)) {
				if (name === '.' || name === '..') continue;
				const path = `${dir}/${name}`;
				const stat = FS.stat(path);
				if (FS.isDir(stat.mode)) walk(path);
				else if (matches.test(path)) found.push({ path, size: stat.size });
			}
		};
		walk('/home/openjk');
		return found;
	}, pattern.source);
}

// Saved games and settings are written to the engine's in-memory home
// directory; the page copies that to IndexedDB. Save a game, load the page
// again, load the save: the wizard has to be where he was.
async function testSaveGame(browser) {
	const query = `autostart=test&w=${WIDTH}&h=${HEIGHT}&args=${encodeURIComponent(LEVEL_ARGS)}`;
	const { page, problems, dialogs } = await openPage(browser, query);
	try {
		await waitForLog(page, 'Common Initialization Complete');
		await page.waitForTimeout(1500);
		await page.focus('#canvas');
		await loadTestLevel(page, ['notarget']);
		await holdKey(page, 'KeyW', 900);
		await holdKey(page, 'ArrowLeft', 500);
		await page.waitForTimeout(700);
		const before = await viewpos(page);

		await exec(page, 'save wasmtest');
		await page.waitForFunction(() => {
			const { FS } = window.openjk.shell.module;
			return FS.analyzePath('/home/openjk/base/saves/wasmtest.sav').exists;
		}, null, { timeout: 30000 }).catch(() => {});
		const written = await homeFiles(page, /wasmtest\.sav$/);
		check('save: the game writes the save file', written.length === 1 && written[0].size > 10000, JSON.stringify(written));
		check('save: engine keeps running', (await shellState(page)) === 'running', await shellError(page));
		// the page writes changed files back shortly after the engine reports them
		await page.waitForTimeout(2500);

		await reloadPage(page);
		check('save: the browser asks before a running game is left', dialogs.includes('beforeunload'), dialogs.join(' '));
		await waitForLog(page, 'Common Initialization Complete');
		await page.waitForTimeout(1500);
		const restored = await homeFiles(page, /wasmtest\.sav$/);
		check('save: the file is still there after reloading the page',
			restored.length === 1 && written.length === 1 && restored[0].size === written[0].size, JSON.stringify(restored));

		const mark = await logLength(page);
		await exec(page, 'load wasmtest');
		await waitForLog(page, 'SV_ClientEnterWorld', { from: mark, timeout: 120000 });
		await page.waitForTimeout(3000);
		const after = await viewpos(page);
		const same = Math.abs(after.x - before.x) <= 2 && Math.abs(after.y - before.y) <= 2 &&
			Math.abs(after.z - before.z) <= 2 && Math.abs(after.yaw - before.yaw) <= 2;
		check('save: loading it puts the wizard back where he was', same && before.y > -200,
			`${JSON.stringify(before)} -> ${JSON.stringify(after)}`);
		const capture = await captureCanvas(page, 'savegame.png');
		check('save: engine keeps running after the load', (await shellState(page)) === 'running', await shellError(page));
		check('save: still drawing', capture.deviation > 10, `deviation ${capture.deviation.toFixed(1)}`);

		// Deleting a saved game has to last as well.
		await exec(page, 'wipe wasmtest');
		await page.waitForFunction(() => {
			const { FS } = window.openjk.shell.module;
			return !FS.analyzePath('/home/openjk/base/saves/wasmtest.sav').exists;
		}, null, { timeout: 15000 }).catch(() => {});
		const wiped = await homeFiles(page, /wasmtest\.sav$/);
		check('save: the game deletes the save file', wiped.length === 0, JSON.stringify(wiped));
		await page.waitForTimeout(2500);
		await reloadPage(page);
		await waitForLog(page, 'Common Initialization Complete');
		await page.waitForTimeout(1000);
		const gone = await homeFiles(page, /wasmtest\.sav$/);
		check('save: it is still gone after reloading the page', gone.length === 0, JSON.stringify(gone));
	} catch (error) {
		check('save: test completed', false, String(error));
	}
	await saveLog(page, 'savegame.log');
	const unexpected = problems.filter((problem) => !/ScriptProcessorNode/.test(problem));
	check('save: no page errors', unexpected.length === 0, unexpected.join(' | '));
	await closePage(page);
}

// Mouse capture and window size, with the page left to its defaults: no
// forced resolution and the engine free to grab the mouse.
async function testInput(browser) {
	const query = `autostart=test&args=${encodeURIComponent('+set developer 1 +set s_volume 0')}`;
	const { page, problems } = await openPage(browser, query);
	const canvasSize = () => page.evaluate(() => {
		const canvas = document.getElementById('canvas');
		return { width: canvas.width, height: canvas.height };
	});
	const pointerLocked = () => page.evaluate(() => document.pointerLockElement === document.getElementById('canvas'));
	const paused = () => page.evaluate(() => window.openjk.cvar('cl_paused'));
	try {
		await waitForLog(page, 'Common Initialization Complete');
		await page.waitForTimeout(1500);
		const initial = await canvasSize();
		check('input: the engine renders at the size of the window', initial.width === WIDTH && initial.height === HEIGHT, JSON.stringify(initial));
		await loadTestLevel(page, ['notarget']);

		// the first click hands the mouse to the game
		await page.mouse.move(WIDTH / 2, HEIGHT / 2);
		await page.mouse.down();
		await page.mouse.up();
		await page.waitForTimeout(800);
		check('mouse: a click captures the pointer', await pointerLocked());
		const before = await viewpos(page);
		for (let step = 1; step <= 10; step++) {
			await page.mouse.move(WIDTH / 2 + step * 12, HEIGHT / 2);
			await page.waitForTimeout(40);
		}
		await page.waitForTimeout(500);
		const turned = await viewpos(page);
		check('mouse: moving it turns the view', Math.abs(turned.yaw - before.yaw) >= 3, `yaw ${before.yaw} -> ${turned.yaw}`);

		// What Esc does in a browser: the pointer is released and the page
		// does not get the key. The game still has to open its menu.
		check('mouse: game is running before the release', (await paused()) === '0');
		await page.evaluate(() => document.exitPointerLock());
		await page.waitForTimeout(1000);
		check('mouse: releasing the pointer opens the game menu', (await paused()) === '1' && !(await pointerLocked()),
			`cl_paused ${await paused()}`);
		await captureCanvas(page, 'input-menu.png');
		await page.keyboard.press('Escape');
		await page.waitForTimeout(1000);
		check('mouse: Esc closes the menu again', (await paused()) === '0', `cl_paused ${await paused()}`);

		// fullscreen and back: the game goes on, at the size of the window
		await page.click('#fullscreen', { force: true });
		await page.waitForTimeout(4000);
		const wasFullscreen = await page.evaluate(() => document.fullscreenElement !== null);
		check('fullscreen: the button takes the game fullscreen', wasFullscreen);
		check('fullscreen: engine keeps running', (await shellState(page)) === 'running', await shellError(page));
		await page.click('#fullscreen', { force: true });
		await page.waitForTimeout(4000);
		check('fullscreen: the button leaves it again', await page.evaluate(() => document.fullscreenElement === null));
		const windowed = await canvasSize();
		check('fullscreen: back in the window the size is the window\'s again',
			windowed.width === WIDTH && windowed.height === HEIGHT, JSON.stringify(windowed));
		check('fullscreen: engine still running', (await shellState(page)) === 'running', await shellError(page));

		// a new window size restarts the renderer at that size
		const mark = await logLength(page);
		await page.setViewportSize({ width: 1024, height: 640 });
		await waitForLog(page, 'rdsp-vanilla_wasm32.so: initial state restored', { from: mark, timeout: 60000 });
		await page.waitForTimeout(3000);
		const resized = await canvasSize();
		check('resize: the renderer restarts at the new window size', resized.width === 1024 && resized.height === 640, JSON.stringify(resized));
		const capture = await captureCanvas(page, 'input-resized.png');
		check('resize: still drawing', capture.deviation > 10, `deviation ${capture.deviation.toFixed(1)}`);
		check('resize: engine keeps running', (await shellState(page)) === 'running', await shellError(page));
		check('resize: no GL error', !/glGetError\(\) = /.test(await engineLog(page)));
	} catch (error) {
		check('input: test completed', false, String(error));
	}
	await saveLog(page, 'input.log');
	const unexpected = problems.filter((problem) => !/ScriptProcessorNode/.test(problem));
	check('input: no page errors', unexpected.length === 0, unexpected.join(' | '));
	await closePage(page);
}

// The launcher's own controls: pick files, pick a folder, drop files, and
// the copy that is kept in the browser's private storage.
async function testLauncher(browser) {
	const pack = join(distDir, 'testpack/assets_wasmtest.pk3');
	// what a user's game folder looks like: GameData/base/*.pk3 and more
	const folder = join(outDir, 'launcher/GameData');
	rmSync(join(outDir, 'launcher'), { recursive: true, force: true });
	mkdirSync(join(folder, 'base'), { recursive: true });
	mkdirSync(join(folder, 'othermod'), { recursive: true });
	copyFileSync(pack, join(folder, 'base/assets_wasmtest.pk3'));
	writeFileSync(join(folder, 'base/readme.txt'), 'not a pk3');
	writeFileSync(join(folder, 'othermod/other.pk3'), 'not the base game');
	writeFileSync(join(folder, 'loose.pk3'), 'not in base');

	const query = `w=${WIDTH}&h=${HEIGHT}&args=${encodeURIComponent(ENGINE_ARGS)}`;
	const { page, problems } = await openPage(browser, query);
	const text = (id) => page.evaluate((element) => document.getElementById(element).textContent.trim(), id);
	const hidden = (id) => page.evaluate((element) => document.getElementById(element).hidden, id);
	const ready = () => page.evaluate(() => window.openjk.shell.ready);
	const loadedPaks = async () => {
		const mark = await logLength(page);
		await exec(page, 'path');
		await page.waitForTimeout(700);
		return (await engineLog(page)).split('\n').slice(mark).filter((line) => /\.pk3/.test(line)).join(' ');
	};
	try {
		await ready();
		check('launcher: nothing is stored at first', await hidden('stored'));
		check('launcher: offers to keep a copy', !(await hidden('keep-option')));

		// a folder: only the pk3 files of its "base" directory are taken
		await page.setInputFiles('#pick-folder', folder);
		check('launcher: a folder gives the pk3 files of its base directory',
			/^1 file\(s\).*assets_wasmtest\.pk3$/.test(await text('picked')), await text('picked'));

		// dropped files
		await page.evaluate(() => {
			const transfer = new DataTransfer();
			transfer.items.add(new File(['x'], 'dropped.pk3'));
			transfer.items.add(new File(['x'], 'notes.txt'));
			document.getElementById('own-files').dispatchEvent(new DragEvent('drop', { dataTransfer: transfer, bubbles: true, cancelable: true }));
		});
		await page.waitForTimeout(300);
		check('launcher: dropped files are taken', /^1 file\(s\).*dropped\.pk3$/.test(await text('picked')), await text('picked'));

		// the file picker, then start with a copy kept
		await page.setInputFiles('#pick-files', pack);
		check('launcher: picked files are listed', /assets_wasmtest\.pk3$/.test(await text('picked')) && !(await hidden('play-files')),
			await text('picked'));
		await page.click('#play-files');
		await waitForLog(page, 'Common Initialization Complete');
		await page.waitForTimeout(1500);
		check('launcher: the engine starts from picked files', (await shellState(page)) === 'running', await shellError(page));
		check('launcher: the engine reads the picked pk3', /assets_wasmtest\.pk3/.test(await loadedPaks()));
		const first = await captureCanvas(page, 'launcher-picked.png');
		check('launcher: the menu is drawn', first.deviation > 10, `deviation ${first.deviation.toFixed(1)}`);

		// the next visit: no picking
		await reloadPage(page);
		await ready();
		check('launcher: the stored copy is offered on the next visit',
			!(await hidden('stored')) && /assets_wasmtest\.pk3/.test(await text('stored-list')), await text('stored-list'));
		await page.click('#play-stored');
		await waitForLog(page, 'Common Initialization Complete');
		await page.waitForTimeout(1500);
		check('launcher: the engine starts from the stored copy', (await shellState(page)) === 'running', await shellError(page));
		check('launcher: the engine reads the stored pk3', /assets_wasmtest\.pk3/.test(await loadedPaks()));
		const second = await captureCanvas(page, 'launcher-stored.png');
		check('launcher: the menu is drawn again', second.deviation > 10, `deviation ${second.deviation.toFixed(1)}`);
		await saveLog(page, 'launcher.log');

		// and removing it
		await reloadPage(page);
		await ready();
		await page.click('#forget-stored');
		await page.waitForFunction(() => document.getElementById('stored').hidden, null, { timeout: 10000 }).catch(() => {});
		check('launcher: the stored copy can be removed', await hidden('stored'));
		await reloadPage(page);
		await ready();
		check('launcher: it stays removed', await hidden('stored'));

		// no room for a copy (a private window has little): the game starts
		// from the files as picked, and no half copy is left behind
		await page.evaluate(() => {
			const createWritable = FileSystemFileHandle.prototype.createWritable;
			FileSystemFileHandle.prototype.createWritable = async function create(...options) {
				const writable = await createWritable.apply(this, options);
				writable.write = async () => {
					throw new DOMException('The quota has been exceeded.', 'QuotaExceededError');
				};
				return writable;
			};
		});
		await page.setInputFiles('#pick-files', pack);
		await page.click('#play-files');
		await waitForLog(page, 'Common Initialization Complete');
		await page.waitForTimeout(1500);
		const notKept = (await engineLog(page)).split('\n').find((line) => line.startsWith('[shell] could not keep')) || '';
		check('launcher: a copy that cannot be stored is reported',
			notKept === '[shell] could not keep a copy of assets_wasmtest.pk3 in this browser ' +
				'(The quota has been exceeded.); the game starts from the files as chosen', notKept);
		check('launcher: the engine starts all the same', (await shellState(page)) === 'running', await shellError(page));
		check('launcher: and reads the picked pk3', /assets_wasmtest\.pk3/.test(await loadedPaks()));
		await reloadPage(page);
		await ready();
		check('launcher: no part of the failed copy is left', await hidden('stored'));
		const leftOver = await page.evaluate(async () => {
			const files = [];
			const list = async (directory, path) => {
				for await (const [name, handle] of directory.entries()) {
					if (handle.kind === 'file') files.push(path + name);
					else await list(handle, `${path}${name}/`);
				}
			};
			await list(await navigator.storage.getDirectory(), '');
			return files;
		});
		check('launcher: the browser\'s storage holds no file', leftOver.length === 0, leftOver.join(' '));
	} catch (error) {
		check('launcher: test completed', false, String(error));
	}
	const unexpected = problems.filter((problem) => !/ScriptProcessorNode/.test(problem));
	check('launcher: no page errors', unexpected.length === 0, unexpected.join(' | '));
	await closePage(page);
	rmSync(join(outDir, 'launcher'), { recursive: true, force: true });
}

// A pk3 (a zip archive with nothing compressed) of about `megabytes` MB,
// plus one small config file that the engine can be asked to run.
function writeDummyPak(file, megabytes) {
	const block = Buffer.alloc(1024 * 1024);
	for (let i = 0; i < block.length; i += 4) {
		block.writeUInt32LE((Math.imul(i + 12345, 2654435761) ^ (i >>> 3)) >>> 0, i);
	}
	const entries = [{ name: 'bigpak_marker.cfg', data: Buffer.from('echo BIGPAK_MARKER_OK\n') }];
	for (let i = 0; i < megabytes; i++) {
		entries.push({ name: `dummy/block${String(i).padStart(5, '0')}.bin`, data: block });
	}
	const fd = openSync(file, 'w');
	const directory = [];
	let offset = 0;
	const checksums = new Map();
	for (const { name, data } of entries) {
		if (!checksums.has(data)) checksums.set(data, crc32(data));
		const header = Buffer.alloc(30);
		header.writeUInt32LE(0x04034b50, 0);
		header.writeUInt16LE(20, 4);                    // version needed
		header.writeUInt16LE(0x21, 12);                 // date: 1980-01-01
		header.writeUInt32LE(checksums.get(data), 14);
		header.writeUInt32LE(data.length, 18);
		header.writeUInt32LE(data.length, 22);
		header.writeUInt16LE(name.length, 26);
		const central = Buffer.alloc(46);
		central.writeUInt32LE(0x02014b50, 0);
		central.writeUInt16LE(20, 4);
		header.copy(central, 6, 4, 30);                 // same fields as the local header
		central.writeUInt32LE(offset, 42);
		directory.push(central, Buffer.from(name));
		for (const part of [header, Buffer.from(name), data]) {
			writeSync(fd, part);
			offset += part.length;
		}
	}
	const directoryBytes = Buffer.concat(directory);
	const end = Buffer.alloc(22);
	end.writeUInt32LE(0x06054b50, 0);
	end.writeUInt16LE(entries.length, 8);
	end.writeUInt16LE(entries.length, 10);
	end.writeUInt32LE(directoryBytes.length, 12);
	end.writeUInt32LE(offset, 16);
	writeSync(fd, directoryBytes);
	writeSync(fd, end);
	closeSync(fd);
	return offset + directoryBytes.length + end.length;
}

// Resident memory of the browser's page process, in MB (Linux only).
function pageProcessMemory() {
	let largest = 0;
	try {
		for (const pid of readdirSync('/proc').filter((name) => /^\d+$/.test(name))) {
			try {
				if (!readFileSync(`/proc/${pid}/cmdline`, 'latin1').includes('--type=renderer')) continue;
				const rss = /VmRSS:\s+(\d+) kB/.exec(readFileSync(`/proc/${pid}/status`, 'latin1'));
				if (rss) largest = Math.max(largest, Number(rss[1]) / 1024);
			} catch {
				// the process went away
			}
		}
	} catch {
		// no /proc
	}
	return largest;
}

// The retail game's pk3 files come to about 1.3 GB, and all of it has to sit
// in the page's memory. Check that a pack of that size can be picked, stored
// and started from, and how much memory that takes.
//
// The other tests share a browser whose pages keep their storage in memory,
// as a private window does, and that has no room for this. So this one runs
// a browser with a profile on disk, as an ordinary window has.
async function testBigPak() {
	const megabytes = Number(process.env.OPENJK_BIGPAK_MB) || 1300;
	const dir = join(outDir, 'bigpak');
	rmSync(dir, { recursive: true, force: true });
	mkdirSync(dir, { recursive: true });
	const dummy = join(dir, 'assets_dummy.pk3');
	const bytes = writeDummyPak(dummy, megabytes);
	const pack = join(distDir, 'testpack/assets_wasmtest.pk3');

	const context = await chromium.launchPersistentContext(join(dir, 'profile'), {
		args: BROWSER_ARGS,
		viewport: { width: WIDTH, height: HEIGHT },
	});
	const query = `w=${WIDTH}&h=${HEIGHT}&args=${encodeURIComponent(ENGINE_ARGS)}`;
	const { page, problems } = await openPage(context, query);
	let peak = 0;
	const sampler = setInterval(() => { peak = Math.max(peak, pageProcessMemory()); }, 250);
	const heapSize = () => page.evaluate(() => window.openjk.heapSize() / (1024 * 1024));
	const startAndCheck = async (button, label) => {
		const started = Date.now();
		await page.click(button);
		await waitForLog(page, 'Common Initialization Complete', { timeout: 600000 });
		const seconds = (Date.now() - started) / 1000;
		await page.waitForTimeout(1500);
		check(`bigpak: the engine starts from ${label}`, (await shellState(page)) === 'running',
			`${seconds.toFixed(1)} s ${await shellError(page) || ''}`);
		const mark = await logLength(page);
		await exec(page, 'exec bigpak_marker');
		const found = await waitForLog(page, 'BIGPAK_MARKER_OK', { from: mark, timeout: 20000 }).catch(() => null);
		check(`bigpak: the engine reads a file from the big pk3 (${label})`, found !== null);
		const heap = await heapSize();
		// the pk3 files are kept outside the engine's own memory (4 GB at
		// most), which starts at 256 MB and should not have had to grow
		check(`bigpak: the engine's own memory has not grown (${label})`, heap <= 256, `${heap.toFixed(0)} MB`);
		const capture = await captureCanvas(page, `bigpak-${label.replace(/\W+/g, '-')}.png`);
		check(`bigpak: the menu is drawn (${label})`, capture.deviation > 10, `deviation ${capture.deviation.toFixed(1)}`);
	};
	try {
		await page.evaluate(() => window.openjk.shell.ready);
		await page.setInputFiles('#pick-files', [pack, dummy]);
		await startAndCheck('#play-files', 'picked files');
		const afterPicked = pageProcessMemory();
		// one copy of the files in memory, and room for the engine: not two copies
		check('bigpak: memory use stays near the size of the files', peak < megabytes * 1.6 + 700,
			`files ${megabytes} MB, page process ${afterPicked.toFixed(0)} MB, peak ${peak.toFixed(0)} MB`);

		await reloadPage(page);
		await page.evaluate(() => window.openjk.shell.ready);
		const stored = await page.evaluate(() => document.getElementById('stored-list').textContent);
		check('bigpak: the big pk3 was stored in the browser', stored.includes('assets_dummy.pk3'), stored);
		peak = 0;
		await startAndCheck('#play-stored', 'the stored copy');
		check('bigpak: memory use stays near the size of the files again', peak < megabytes * 1.6 + 700,
			`page process ${pageProcessMemory().toFixed(0)} MB, peak ${peak.toFixed(0)} MB`);
		await saveLog(page, 'bigpak.log');

		await reloadPage(page);
		await page.evaluate(() => window.openjk.shell.ready);
		await page.click('#forget-stored');
		await page.waitForFunction(() => document.getElementById('stored').hidden, null, { timeout: 30000 }).catch(() => {});
	} catch (error) {
		check('bigpak: test completed', false, String(error));
	}
	clearInterval(sampler);
	const unexpected = problems.filter((problem) => !/ScriptProcessorNode/.test(problem));
	check('bigpak: no page errors', unexpected.length === 0, unexpected.join(' | '));
	check('bigpak: wrote a file of the intended size', bytes > megabytes * 1024 * 1024, `${bytes} bytes`);
	await closePage(page);
	await context.close();
	rmSync(dir, { recursive: true, force: true });
}

// The page script's helpers, called directly (the script is a module and
// exports them), and the start page's controls. No engine is started.
async function testHelpers(browser) {
	const { page, problems } = await openPage(browser, 'helpers=1');   // no forced size
	const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
	const text = (id) => page.evaluate((element) => document.getElementById(element).textContent.trim(), id);
	try {
		await page.evaluate(() => window.openjk.shell.ready);

		// which files of a selection are the game's
		const picked = await page.evaluate(async () => {
			const { gamePaks } = await import('./openjk.js');
			const names = (paths) => gamePaks(paths.map((path) => ({ name: path.split('/').pop(), relativePath: path })))
				.map((file) => file.name);
			return {
				folder: names(['GameData/base/assets1.pk3', 'GameData/base/assets0.pk3', 'GameData/Base/extra.PK3',
					'GameData/base/readme.txt', 'GameData/mod/mod.pk3', 'GameData/top.pk3']),
				noBase: names(['stuff/one.pk3', 'stuff/deeper/two.pk3', 'stuff/notes.txt']),
				loose: names(['b.pk3', 'a.pk3', 'A.PK3']),
				none: names(['a.txt']),
			};
		});
		check('helpers: a game folder gives the pk3 files of its base folder, in order',
			same(picked.folder, ['assets0.pk3', 'assets1.pk3', 'extra.PK3']), JSON.stringify(picked.folder));
		check('helpers: without a base folder, the pk3 files at the top', same(picked.noBase, ['one.pk3']), JSON.stringify(picked.noBase));
		check('helpers: a name given twice counts once', same(picked.loose, ['A.PK3', 'b.pk3']), JSON.stringify(picked.loose));
		check('helpers: no pk3 files, nothing', same(picked.none, []), JSON.stringify(picked.none));

		// a dropped folder, read the way the browser hands it over
		const dropped = await page.evaluate(async () => {
			const { droppedFiles, gamePaks } = await import('./openjk.js');
			const file = (path) => ({
				isFile: true, isDirectory: false, fullPath: path, file: (done) => done(new File(['x'], path.split('/').pop())),
			});
			const dir = (path, children) => ({
				isFile: false,
				isDirectory: true,
				fullPath: path,
				createReader: () => {
					// entries come in batches, and an empty batch ends them
					const batches = [children.slice(0, 1), children.slice(1), []];
					return { readEntries: (done) => done(batches.shift()) };
				},
			});
			const tree = dir('/GameData', [
				file('/GameData/readme.txt'),
				dir('/GameData/base', [
					file('/GameData/base/assets0.pk3'),
					file('/GameData/base/assets1.pk3'),
					dir('/GameData/base/a', [dir('/GameData/base/a/b', [file('/GameData/base/a/b/deep.pk3')])]),
				]),
			]);
			const files = await droppedFiles({ items: [{ webkitGetAsEntry: () => tree }, { webkitGetAsEntry: () => null }, {}], files: [] });
			const plain = await droppedFiles({ items: [{}], files: [new File(['x'], 'loose.pk3')] });
			return { all: files.map((entry) => entry.relativePath), paks: gamePaks(files).map((entry) => entry.name), plain: plain.map((entry) => entry.name) };
		});
		check('helpers: a dropped folder is read through, but not endlessly deep',
			same(dropped.all, ['/GameData/readme.txt', '/GameData/base/assets0.pk3', '/GameData/base/assets1.pk3']), JSON.stringify(dropped.all));
		check('helpers: and gives the pk3 files of base', same(dropped.paks, ['assets0.pk3', 'assets1.pk3']), JSON.stringify(dropped.paks));
		check('helpers: dropped plain files are taken as they are', same(dropped.plain, ['loose.pk3']), JSON.stringify(dropped.plain));

		// downloads, whatever the server says about their length
		const fetched = await page.evaluate(async () => {
			const { fetchBytes } = await import('./openjk.js');
			const realFetch = window.fetch;
			const body = new Uint8Array(2500000).map((_, i) => (i * 7) % 251);
			const sum = (bytes) => bytes.reduce((a, b) => (a * 31 + b) % 1000003, 7);
			const respond = (headers, status = 200) => {
				const stream = new ReadableStream({
					start(controller) {
						for (let at = 0; at < body.length; at += 300000) {
							controller.enqueue(body.slice(at, at + 300000));
						}
						controller.close();
					},
				});
				return new Response(stream, { status, statusText: status === 200 ? 'OK' : 'Not Found', headers });
			};
			const attempt = async (response) => {
				window.fetch = async () => response;
				try {
					const bytes = await fetchBytes('/thing', 'the thing');
					return {
						length: bytes.length,
						intact: bytes.length === body.length && sum(bytes) === sum(body),
						ownBuffer: bytes.byteLength === bytes.buffer.byteLength,
					};
				} catch (error) {
					return { error: error.message };
				} finally {
					window.fetch = realFetch;
				}
			};
			return {
				exact: await attempt(respond({ 'Content-Length': String(body.length) })),
				unknown: await attempt(respond({})),
				compressed: await attempt(respond({ 'Content-Length': '700000' })),
				overstated: await attempt(respond({ 'Content-Length': '4000000' })),
				missing: await attempt(respond({}, 404)),
				empty: await attempt(new Response(null, { status: 200 })),
			};
		});
		const whole = (result) => result.intact === true && result.ownBuffer === true;
		check('download: with the length the server gives', whole(fetched.exact), JSON.stringify(fetched.exact));
		check('download: with no length given', whole(fetched.unknown), JSON.stringify(fetched.unknown));
		// a compressed transfer: the length given is that of the compressed data
		check('download: with more data than the length given', whole(fetched.compressed), JSON.stringify(fetched.compressed));
		check('download: with less data than the length given', whole(fetched.overstated), JSON.stringify(fetched.overstated));
		check('download: a missing file is an error that names it',
			/Could not download the thing \(404 Not Found\)/.test(fetched.missing.error || ''), JSON.stringify(fetched.missing));
		check('download: an empty answer is empty', fetched.empty.length === 0, JSON.stringify(fetched.empty));

		const read = await page.evaluate(async () => {
			const { readBlob } = await import('./openjk.js');
			const bytes = new Uint8Array(300000).map((_, i) => i % 199);
			const out = await readBlob(new Blob([bytes]), 'blob');
			return out.length === bytes.length && out.every((value, i) => value === bytes[i]);
		});
		check('helpers: a file is read into memory byte for byte', read && (await text('status')) === 'Reading blob: 100%', await text('status'));

		// the size the engine is asked to render at
		const sizes = [];
		for (const [width, height] of [[2400, 1000], [1001, 701], [500, 300]]) {
			await page.setViewportSize({ width, height });
			sizes.push(await page.evaluate(async () => (await import('./openjk.js')).renderSize()));
		}
		check('size: a very wide window is rendered 1920 wide', same(sizes[0], { width: 1920, height: 800 }), JSON.stringify(sizes[0]));
		check('size: odd sizes are made even', same(sizes[1], { width: 1000, height: 700 }), JSON.stringify(sizes[1]));
		check('size: never below 640x480', same(sizes[2], { width: 640, height: 480 }), JSON.stringify(sizes[2]));
		const dense = await browser.newPage({ viewport: { width: 500, height: 400 }, deviceScaleFactor: 3 });
		await dense.goto(baseUrl);
		const denseSize = await dense.evaluate(async () => (await import('./openjk.js')).renderSize());
		await dense.close();
		check('size: at most two device pixels per CSS pixel', same(denseSize, { width: 1000, height: 800 }), JSON.stringify(denseSize));
		check('size: resizing the start page starts nothing',
			(await shellState(page)) === 'idle' && !(await engineLog(page)).includes('window resized'));

		// the picture is scaled to fit the window, whatever size it was rendered at
		const fit = await page.evaluate(() => {
			const canvas = document.getElementById('canvas');
			const shown = () => `${canvas.style.width} ${canvas.style.height}`;
			const out = { window: `${window.innerWidth}x${window.innerHeight}` };
			for (const [name, width, height] of [['wide', 1000, 300], ['tall', 250, 600], ['none', 0, 600], ['flat', 250, 0]]) {
				canvas.width = width;
				canvas.height = height;
				window.dispatchEvent(new Event('resize'));
				out[name] = shown();
			}
			return out;
		});
		check('size: the picture fills the window\'s width or its height, in proportion',
			fit.window === '500x300' && fit.wide === '500px 150px' && fit.tall === '125px 300px', JSON.stringify(fit));
		check('size: a canvas without a size is left as it is', fit.none === fit.tall && fit.flat === fit.tall, JSON.stringify(fit));

		// the start page's controls
		await page.setInputFiles('#pick-files', { name: 'notes.txt', mimeType: 'text/plain', buffer: Buffer.from('not a pk3') });
		check('launcher: a selection without pk3 files says so',
			(await text('picked')) === 'No .pk3 files in that selection.' && await page.evaluate(() => document.getElementById('play-files').hidden),
			await text('picked'));
		const drag = await page.evaluate(() => {
			const target = document.getElementById('own-files');
			const over = new DragEvent('dragover', { bubbles: true, cancelable: true });
			target.dispatchEvent(over);
			const marked = target.classList.contains('drop-target');
			target.dispatchEvent(new DragEvent('dragleave', { bubbles: true }));
			return { accepted: over.defaultPrevented, marked, unmarked: !target.classList.contains('drop-target') };
		});
		check('launcher: dragging over the panel marks it as a place to drop', drag.accepted && drag.marked && drag.unmarked, JSON.stringify(drag));
		const drop = (entry) => page.evaluate((source) => {
			const event = new Event('drop', { bubbles: true, cancelable: true });
			// eslint-disable-next-line no-eval
			event.dataTransfer = { items: [{ webkitGetAsEntry: () => (0, eval)(`(${source})`) }], files: [] };
			document.getElementById('own-files').dispatchEvent(event);
		}, entry);
		await drop(`{ isFile: true, isDirectory: false, fullPath: '/base/dropped.pk3', file: (done) => done(new File(['x'], 'dropped.pk3')) }`);
		await page.waitForTimeout(300);
		check('launcher: a dropped file is listed', /^1 file\(s\).*dropped\.pk3$/.test(await text('picked')), await text('picked'));
		await drop(`{ isFile: true, isDirectory: false, fullPath: '/base/bad.pk3', file: (done, failed) => failed(new Error('unreadable')) }`);
		await page.waitForTimeout(300);
		check('launcher: a drop that cannot be read says so', /Could not read what was dropped: .*unreadable/.test(await text('status')), await text('status'));
		const asks = await page.evaluate(() => {
			const event = new Event('beforeunload', { cancelable: true });
			window.dispatchEvent(event);
			return event.defaultPrevented;
		});
		check('leave: the start page can be left without a question', asks === false);
	} catch (error) {
		check('helpers: test completed', false, String(error));
	}
	check('helpers: no page errors', problems.length === 0, problems.join(' | '));
	await closePage(page);

	// A browser that does not give pages a private file store.
	const bare = await openPage(browser, 'helpers=2', () => {
		Object.defineProperty(StorageManager.prototype, 'getDirectory', { value: undefined });
	});
	try {
		await bare.page.evaluate(() => window.openjk.shell.ready);
		const offered = await bare.page.evaluate(() => ({
			keep: !document.getElementById('keep-option').hidden,
			stored: !document.getElementById('stored').hidden,
		}));
		check('launcher: without a file store no copy is offered', !offered.keep && !offered.stored, JSON.stringify(offered));
	} catch (error) {
		check('helpers: test completed', false, String(error));
	}
	check('helpers: no page errors without a file store', bare.problems.length === 0, bare.problems.join(' | '));
	await closePage(bare.page);

	// The test pack is missing from the server.
	const failing = await openPage(browser, `w=${WIDTH}&h=${HEIGHT}`);
	try {
		await failing.page.route('**/testpack/**', (route) => route.fulfill({ status: 404, body: 'gone' }));
		await failing.page.click('#play-test');
		await failing.page.waitForFunction(() => window.openjk.shell.state === 'error', null, { timeout: 60000 }).catch(() => {});
		const shown = await failing.page.evaluate(() => ({
			open: document.getElementById('error-dialog').open,
			title: document.getElementById('error-title').textContent,
			message: document.getElementById('error-message').textContent,
			status: document.getElementById('status').textContent,
			statusIsError: document.getElementById('status').classList.contains('error'),
		}));
		check('start: a failed download is shown as the reason', shown.open && shown.title === 'Could not start the engine'
			&& /Could not download the test level \(404/.test(shown.message), JSON.stringify(shown));
		check('start: the start page says that it could not start', shown.statusIsError && /Could not start/.test(shown.status), shown.status);
		await collectScriptCoverage(failing.page);
		await failing.page.unroute('**/testpack/**');
		await failing.page.click('#error-reload');
		await failing.page.waitForFunction(() => window.openjk && window.openjk.shell.state === 'idle'
			&& !document.getElementById('error-dialog').open, null, { timeout: 30000 }).catch(() => {});
		check('start: "Reload the page" brings the start page back', (await shellState(failing.page)) === 'idle');
	} catch (error) {
		check('helpers: test completed', false, String(error));
	}
	await closePage(failing.page);
}

// Things going wrong while the engine runs, and how the page and the engine
// take it.
async function testFailures(browser) {
	const start = (extra = '') => openPage(browser,
		`autostart=test&w=${WIDTH}&h=${HEIGHT}&args=${encodeURIComponent(`${ENGINE_ARGS}${extra}`)}`);

	// An unknown renderer name, from a settings file of another build say:
	// the engine reports it and uses its default renderer, as on the desktop.
	const { page, problems } = await start(' +set cl_renderer nosuch');
	try {
		await waitForLog(page, 'Common Initialization Complete');
		await page.waitForTimeout(1500);
		const log = await engineLog(page);
		check('renderer: an unknown one is reported', /Sys_LoadDll\(nosuch_wasm32\.so\) failed/.test(log) && log.includes('trying to load fallback renderer'));
		check('renderer: the default one takes over',
			(await page.evaluate(() => window.openjk.cvar('cl_renderer'))) === 'rdsp-vanilla' && (await shellState(page)) === 'running',
			await shellError(page));
		const menu = await captureCanvas(page, 'failures-fallback.png');
		check('renderer: the menu is drawn', menu.deviation > 10, `deviation ${menu.deviation.toFixed(1)}`);

		// the Log button
		await page.click('#show-log', { force: true });
		const shown = await page.evaluate(() => ({
			open: document.getElementById('log-dialog').open,
			text: document.getElementById('log').textContent,
		}));
		check('log: the button shows the engine\'s output', shown.open && shown.text.includes('Common Initialization Complete'));
		await exec(page, 'echo LOG_DIALOG_LIVE');
		const live = await page.waitForFunction(() => document.getElementById('log').textContent.includes('LOG_DIALOG_LIVE'),
			null, { timeout: 10000 }).then(() => true, () => false);
		check('log: new output appears while it is open', live);
		await page.click('#log-dialog button');
		check('log: it closes', !(await page.evaluate(() => document.getElementById('log-dialog').open)));

		const asks = await page.evaluate(() => {
			const event = new Event('beforeunload', { cancelable: true });
			window.dispatchEvent(event);
			return event.defaultPrevented;
		});
		check('leave: a running game is not left without a question', asks === true);

		// The engine's frame limiter waits by sleeping, which the page's main
		// thread must not do: frames are paced by the browser.
		await exec(page, 'set com_maxfps 20');
		await page.waitForTimeout(1500);
		let mark = await logLength(page);
		await exec(page, 'echo FRAME_CAP_OK');
		const capped = await waitForLog(page, 'FRAME_CAP_OK', { from: mark, timeout: 10000 }).then(() => true, () => false);
		check('frame cap: the engine keeps going with a low com_maxfps', capped && (await shellState(page)) === 'running', await shellError(page));

		// A module whose stored image is gone cannot be put back to its
		// initial state. The engine must stop and say so, not carry on with
		// what the module was left with.
		await page.evaluate(() => {
			delete window.openjk.shell.module.openjkSideModules['rdsp-vanilla_wasm32.so'];
		});
		mark = await logLength(page);
		await exec(page, 'vid_restart');
		await page.waitForFunction(() => window.openjk.shell.state === 'error', null, { timeout: 30000 }).catch(() => {});
		const error = (await shellError(page)) || '';
		check('reset: a module that cannot be reset stops the engine and says why',
			/Could not restore the initial state of rdsp-vanilla_wasm32\.so/.test(error), error);
		check('reset: the error is shown', await page.evaluate(() => document.getElementById('error-dialog').open));
	} catch (error) {
		check('failures: test completed', false, String(error));
	}
	await saveLog(page, 'failures.log');
	check('failures: no page errors', problems.length === 0, problems.join(' | '));
	await closePage(page);

	// Anything that goes wrong in the page while the engine runs: a trap in
	// the engine arrives like the first, a failed promise like the second.
	const crashes = [
		['an uncaught error', 'TEST_UNCAUGHT', () => setTimeout(() => { throw new Error('TEST_UNCAUGHT'); }, 0)],
		['a failed promise', 'TEST_REJECTED', () => { Promise.reject(new Error('TEST_REJECTED')); }],
	];
	for (const [what, token, trigger] of crashes) {
		const crash = await start();
		try {
			await waitForLog(crash.page, 'Common Initialization Complete');
			await crash.page.waitForTimeout(1000);
			await crash.page.evaluate(trigger);
			await crash.page.waitForFunction(() => window.openjk.shell.state === 'error', null, { timeout: 15000 }).catch(() => {});
			const shown = await crash.page.evaluate(() => ({
				open: document.getElementById('error-dialog').open,
				title: document.getElementById('error-title').textContent,
				message: document.getElementById('error-message').textContent,
				logged: window.openjk.shell.log.some((line) => line.startsWith('[shell] u')),
			}));
			check(`crash: ${what} is shown as a crash, with the log`,
				shown.open && shown.title === 'The engine crashed' && shown.message.includes(token) && shown.logged, JSON.stringify(shown));
		} catch (error) {
			check('failures: test completed', false, String(error));
		}
		const unexpected = crash.problems.filter((problem) => !problem.includes(token));
		check(`crash: nothing else went wrong (${what})`, unexpected.length === 0, unexpected.join(' | '));
		await closePage(crash.page);
	}

	// The engine's main() fails. Either it just throws, or the engine has
	// reported an error of its own first: then that one is to stay on screen.
	// main() is replaced for this, on the engine as the page set it up.
	const replaceMain = (reportFirst) => {
		let wrapped;
		Object.defineProperty(window, 'createOpenJK', {
			configurable: true,
			get: () => wrapped,
			set(factory) {
				wrapped = async (options) => {
					const module = await factory(options);
					module.callMain = () => {
						if (reportFirst) options.openjkOnError('TEST_ENGINE_ERROR', 'TEST_ENGINE_LOG');
						throw new Error('TEST_MAIN_FAILED');
					};
					return module;
				};
			},
		});
	};
	for (const reportFirst of [false, true]) {
		const failed = await openPage(browser, `autostart=test&w=${WIDTH}&h=${HEIGHT}&args=${encodeURIComponent(ENGINE_ARGS)}`,
			`(${replaceMain})(${reportFirst})`);
		try {
			await failed.page.waitForFunction(() => window.openjk.shell.log.some((line) => line.includes('TEST_MAIN_FAILED')),
				null, { timeout: 60000 });
			await failed.page.waitForTimeout(300);
			const shown = await failed.page.evaluate(() => ({
				open: document.getElementById('error-dialog').open,
				title: document.getElementById('error-title').textContent,
				message: document.getElementById('error-message').textContent,
				log: document.getElementById('error-log').textContent,
				status: document.getElementById('status').textContent,
				state: window.openjk.shell.state,
			}));
			if (reportFirst) {
				check('start: an error the engine reported is not replaced by what failed after it',
					shown.open && shown.state === 'error' && shown.title === 'The engine stopped' && shown.message === 'TEST_ENGINE_ERROR' &&
						shown.log === 'TEST_ENGINE_LOG' && !shown.status.includes('Could not start'), JSON.stringify(shown).slice(0, 300));
			} else {
				check('start: a main() that fails is shown as a failed start',
					shown.open && shown.state === 'error' && shown.title === 'Could not start the engine' && shown.message === 'TEST_MAIN_FAILED' &&
						shown.status === 'Could not start. See the log for details.', JSON.stringify(shown).slice(0, 300));
			}
		} catch (error) {
			check('failures: test completed', false, String(error));
		}
		check(`start: nothing else went wrong (${reportFirst ? 'after an engine error' : 'main() fails'})`,
			failed.problems.length === 0, failed.problems.join(' | '));
		await closePage(failed.page);
	}
}

// Starting from the start page and quitting from the game: in a browser
// without IndexedDB, so that saved games cannot be kept.
async function testQuit(browser) {
	const query = `w=${WIDTH}&h=${HEIGHT}&args=${encodeURIComponent(ENGINE_ARGS)}`;
	const { page, problems } = await openPage(browser, query, () => {
		Object.defineProperty(window, 'indexedDB', { value: undefined });
	});
	try {
		await page.evaluate(() => window.openjk.shell.ready);
		// an impatient double click
		await page.evaluate(() => {
			const button = document.getElementById('play-test');
			button.click();
			button.click();
		});
		await waitForLog(page, 'Common Initialization Complete');
		await page.waitForTimeout(2000);
		const log = await engineLog(page);
		check('start: a double click starts the engine once',
			log.split('Common Initialization Complete').length === 2 && (await shellState(page)) === 'running', await shellError(page));
		check('storage: without IndexedDB the game starts all the same, and says so', log.includes('persistent storage is not available'));
		const drawn = await captureCanvas(page, 'quit-menu.png');
		check('start: the menu is drawn', drawn.deviation > 10, `deviation ${drawn.deviation.toFixed(1)}`);

		// "Quit" ends the engine; the page then loads its start page again.
		// Stop that request, so that what the page did can still be looked at.
		let reloads = 0;
		const stopNavigation = (route) => {
			if (route.request().isNavigationRequest()) {
				reloads++;
				return route.abort('aborted');
			}
			return route.continue();
		};
		await page.route('**/*', stopNavigation);
		await exec(page, 'quit');
		await page.waitForFunction(() => window.openjk.shell.state === 'quit', null, { timeout: 30000 }).catch(() => {});
		await page.waitForTimeout(1500);
		check('quit: the engine exits', (await shellState(page)) === 'quit'
			&& (await engineLog(page)).includes('[shell] engine exited with code 0'), await shellState(page));
		check('quit: the page asks for its start page', reloads === 1, `${reloads} request(s)`);
		await page.unroute('**/*', stopNavigation);
		await reloadPage(page);
		await page.evaluate(() => window.openjk.shell.ready);
		const again = await page.evaluate(() => ({
			state: window.openjk.shell.state,
			launcher: !document.getElementById('launcher').hidden,
			button: !document.getElementById('play-test').disabled,
		}));
		check('quit: the start page is ready for another game', again.state === 'idle' && again.launcher && again.button, JSON.stringify(again));
	} catch (error) {
		check('quit: test completed', false, String(error));
	}
	const unexpected = problems.filter((problem) => !/^requestfailed: /.test(problem));
	check('quit: no page errors', unexpected.length === 0, unexpected.join(' | '));
	await closePage(page);
}

// ------------------------------------------------------------------- main

const { server, url: baseUrl } = await serve(distDir);
const browser = await chromium.launch({ args: BROWSER_ARGS });

const tests = { 'no-assets': testNoAssets, menu: testMenu, level: testLevel, combat: testCombat, save: testSaveGame, input: testInput,
	launcher: testLauncher, bigpak: testBigPak, helpers: testHelpers, failures: testFailures, quit: testQuit };
const selected = process.argv.slice(4);
try {
	for (const [name, test] of Object.entries(tests)) {
		if (!selected.length || selected.includes(name)) {
			await test(browser);
		}
	}
} finally {
	await browser.close();
	server.close();
}
writeScriptCoverage();

const failed = results.filter((result) => !result.ok);
console.log(`\n${results.length - failed.length}/${results.length} checks passed. Output: ${outDir}`);
process.exit(failed.length ? 1 : 0);
