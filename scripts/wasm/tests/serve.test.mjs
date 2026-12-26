// Tests of the static file server (scripts/wasm/serve.mjs).
//
//   node --test "scripts/wasm/tests/*.test.mjs"

import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { request } from 'node:http';
import { connect } from 'node:net';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { after, before, test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { serve } from '../serve.mjs';

const SERVE = join(dirname(fileURLToPath(import.meta.url)), '..', 'serve.mjs');

// One request with the path sent exactly as given: fetch() would tidy it up.
function get(url, path, method = 'GET') {
	const { hostname, port } = new URL(url);
	return new Promise((resolve, reject) => {
		const req = request({ hostname, port, path, method }, (response) => {
			const chunks = [];
			response.on('data', (chunk) => chunks.push(chunk));
			response.on('end', () => resolve({
				status: response.statusCode,
				headers: response.headers,
				body: Buffer.concat(chunks),
			}));
		});
		req.on('error', reject);
		req.end();
	});
}

let work;
let root;
let server;
let url;

before(async () => {
	work = mkdtempSync(join(tmpdir(), 'openjk-serve-'));
	root = join(work, 'dist');
	mkdirSync(join(root, 'testpack', 'empty'), { recursive: true });
	mkdirSync(join(root, 'sub'));
	// a directory next to the served one whose name starts the same way
	mkdirSync(join(work, 'dist-private'));
	writeFileSync(join(work, 'dist-private', 'secret.txt'), 'SECRET');
	writeFileSync(join(work, 'secret.txt'), 'SECRET');

	writeFileSync(join(root, 'index.html'), '<!doctype html><title>start page</title>');
	writeFileSync(join(root, 'sub', 'index.html'), 'sub index');
	writeFileSync(join(root, 'a file.txt'), 'with a space');
	writeFileSync(join(root, 'big.pk3'), Buffer.alloc(300000, 7));
	for (const name of ['x.js', 'x.mjs', 'x.css', 'x.json', 'x.map', 'x.wasm', 'x.so', 'x.png', 'x.pk3', 'x.unknown', 'noext']) {
		writeFileSync(join(root, name), name);
	}
	({ server, url } = await serve(root));
});

after(() => {
	server.close();
	rmSync(work, { recursive: true, force: true });
});

test('listens on a free port of this machine only', () => {
	const address = server.address();
	assert.equal(address.address, '127.0.0.1');
	assert.ok(address.port > 0);
	assert.equal(url, `http://127.0.0.1:${address.port}/`);
});

test('a directory gives its index.html', async () => {
	const top = await get(url, '/');
	assert.equal(top.status, 200);
	assert.equal(top.headers['content-type'], 'text/html; charset=utf-8');
	assert.match(top.body.toString(), /start page/);
	assert.equal((await get(url, '/sub/')).body.toString(), 'sub index');
	assert.equal((await get(url, '/sub')).body.toString(), 'sub index');
});

test('what a page needs has the type a browser insists on', async () => {
	const types = {
		'x.js': 'text/javascript; charset=utf-8',
		'x.mjs': 'text/javascript; charset=utf-8',
		'x.css': 'text/css; charset=utf-8',
		'x.json': 'application/json',
		'x.map': 'application/json',
		// compiled while it downloads, which browsers only do for this type
		'x.wasm': 'application/wasm',
		'x.so': 'application/wasm',
		'x.png': 'image/png',
		'x.pk3': 'application/octet-stream',
		'x.unknown': 'application/octet-stream',
		noext: 'application/octet-stream',
	};
	for (const [name, type] of Object.entries(types)) {
		const response = await get(url, `/${name}`);
		assert.equal(response.status, 200, name);
		assert.equal(response.headers['content-type'], type, name);
		assert.equal(response.body.toString(), name);
	}
});

test('files arrive whole, with their length, and are not cached', async () => {
	const response = await get(url, '/big.pk3');
	assert.equal(response.status, 200);
	// the page shows download progress from this
	assert.equal(response.headers['content-length'], '300000');
	assert.equal(response.headers['cache-control'], 'no-store');
	assert.equal(response.body.length, 300000);
	assert.ok(response.body.every((byte) => byte === 7));
});

test('HEAD gives the headers without the file', async () => {
	const response = await get(url, '/big.pk3', 'HEAD');
	assert.equal(response.status, 200);
	assert.equal(response.headers['content-length'], '300000');
	assert.equal(response.body.length, 0);
});

test('the query of a URL is not part of the file name', async () => {
	const response = await get(url, '/index.html?autostart=test&w=800');
	assert.equal(response.status, 200);
	assert.match(response.body.toString(), /start page/);
});

test('escaped characters in a name are decoded', async () => {
	const response = await get(url, '/a%20file.txt');
	assert.equal(response.status, 200);
	assert.equal(response.body.toString(), 'with a space');
});

test('what is not there is 404', async () => {
	for (const path of ['/missing.js', '/sub/missing', '/testpack/empty/', '/index.html/x']) {
		const response = await get(url, path);
		assert.equal(response.status, 404, path);
		assert.equal(response.body.toString(), 'Not found');
	}
});

test('nothing outside the directory is served', async () => {
	const outside = [
		'/../secret.txt',
		'/..%2fsecret.txt',
		'/%2e%2e/secret.txt',
		'/sub/..%2f..%2fsecret.txt',
		'/..%2fdist-private%2fsecret.txt',
		'/..%5csecret.txt',
	];
	for (const path of outside) {
		const response = await get(url, path);
		assert.notEqual(response.status, 200, path);
		assert.ok(!response.body.toString().includes('SECRET'), path);
	}
	// these two reach the check itself, the others are stopped by the URL parser
	assert.equal((await get(url, '/..%2fsecret.txt')).status, 403);
	assert.equal((await get(url, '/..%2fdist-private%2fsecret.txt')).status, 403);
});

test('a URL that cannot be decoded is a bad request', async () => {
	const response = await get(url, '/%E0%A4%A');
	assert.equal(response.status, 400);
});

test('a port that is taken is reported', async () => {
	await assert.rejects(serve(root, server.address().port), { code: 'EADDRINUSE' });
});

test('run as a program it serves the directory and port it is given, until it is told to stop', async () => {
	const free = await serve(root);
	const { port } = free.server.address();
	await new Promise((resolve) => free.server.close(resolve));

	const child = spawn(process.execPath, [SERVE, root, String(port)], { stdio: ['ignore', 'pipe', 'inherit'] });
	const exited = new Promise((resolve) => child.on('exit', (code, signal) => resolve({ code, signal })));
	try {
		const line = await new Promise((resolve, reject) => {
			let output = '';
			child.stdout.on('data', (chunk) => {
				output += chunk;
				if (output.includes('\n')) resolve(output.trim());
			});
			exited.then(({ code }) => reject(new Error(`exited with ${code}: ${output}`)));
		});
		assert.equal(line, `Serving ${root} at http://127.0.0.1:${port}/`);
		const response = await get(`http://127.0.0.1:${port}/`, '/x.wasm');
		assert.equal(response.status, 200);
		assert.equal(response.headers['content-type'], 'application/wasm');

		// a browser keeps its connection open; that must not keep the server alive
		const idle = connect(port, '127.0.0.1');
		await new Promise((resolve) => idle.on('connect', resolve));
		child.kill('SIGTERM');
		assert.deepEqual(await exited, { code: 0, signal: null });
		idle.destroy();
		// the port is free again
		const again = await serve(root, port);
		await new Promise((resolve) => again.server.close(resolve));
	} finally {
		child.kill('SIGKILL');
	}
});
