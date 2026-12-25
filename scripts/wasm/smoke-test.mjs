#!/usr/bin/env node
// Browser smoke test for the WebAssembly build.
//
//   node scripts/wasm/smoke-test.mjs [dist-dir] [output-dir]
//
// Serves the built distribution, opens it in headless Chromium (Playwright,
// WebGL on the SwiftShader software rasteriser) and checks that the engine
// starts, draws, and reports errors the way the native build does.
// Screenshots and engine logs are written to the output directory.
// Exit status is 0 only if every check passes.

import { createRequire } from 'node:module';
import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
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
const results = [];

function check(name, ok, detail = '') {
	results.push({ name, ok });
	console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${detail ? `  (${detail})` : ''}`);
}

// ------------------------------------------------------------ page helpers

async function openPage(browser, query, initScript = null) {
	const page = await browser.newPage({ viewport: { width: WIDTH, height: HEIGHT } });
	if (initScript) {
		await page.addInitScript(initScript);
	}
	const problems = [];
	page.on('pageerror', (error) => problems.push(`pageerror: ${error.stack || error}`));
	page.on('requestfailed', (request) => problems.push(`requestfailed: ${request.url()}`));
	page.on('console', (message) => {
		if (message.type() === 'error') {
			problems.push(`console.error: ${message.text()}`);
		}
	});
	await page.goto(`${baseUrl}?${query}`);
	return { page, problems };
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
	await page.close();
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
	await page.close();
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
		await holdKey(page, 'KeyW', 2000);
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

		// A video restart starts the renderer module afresh.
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

		const log = await engineLog(page);
		check('level: no GL error', !/glGetError\(\) = /.test(log));
	} catch (error) {
		check('level: test completed', false, String(error));
	}
	await saveLog(page, 'level.log');
	const unexpected = problems.filter((problem) => !/ScriptProcessorNode/.test(problem));
	check('level: no page errors', unexpected.length === 0, unexpected.join(' | '));
	await page.close();
}

// ------------------------------------------------------------------- main

const { server, url: baseUrl } = await serve(distDir);
const browser = await chromium.launch({
	args: [
		'--use-gl=angle',
		'--use-angle=swiftshader',
		'--enable-unsafe-swiftshader',
		'--ignore-gpu-blocklist',
		'--autoplay-policy=no-user-gesture-required',
	],
});

try {
	await testNoAssets(browser);
	await testMenu(browser);
	await testLevel(browser);
} finally {
	await browser.close();
	server.close();
}

const failed = results.filter((result) => !result.ok);
console.log(`\n${results.length - failed.length}/${results.length} checks passed. Output: ${outDir}`);
process.exit(failed.length ? 1 : 0);
