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
const results = [];

function check(name, ok, detail = '') {
	results.push({ name, ok });
	console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${detail ? `  (${detail})` : ''}`);
}

// ------------------------------------------------------------ page helpers

async function openPage(browser, query) {
	const page = await browser.newPage({ viewport: { width: WIDTH, height: HEIGHT } });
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

// Wait until a line containing `text` has been logged after line `from`.
async function waitForLog(page, text, { from = 0, timeout = 60000 } = {}) {
	const handle = await page.waitForFunction(
		([needle, start]) => {
			const { log } = window.openjk.shell;
			for (let i = start; i < log.length; i++) {
				if (log[i].includes(needle)) return i + 1;
			}
			return 0;
		},
		[text, from],
		{ timeout },
	);
	return handle.jsonValue();
}

const logLength = (page) => page.evaluate(() => window.openjk.shell.log.length);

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
} finally {
	await browser.close();
	server.close();
}

const failed = results.filter((result) => !result.ok);
console.log(`\n${results.length - failed.length}/${results.length} checks passed. Output: ${outDir}`);
process.exit(failed.length ? 1 : 0);
