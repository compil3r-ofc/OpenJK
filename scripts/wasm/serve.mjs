#!/usr/bin/env node
// Minimal static file server for the WebAssembly build.
//
//   node scripts/wasm/serve.mjs [directory] [port]
//
// Any static server works; this one exists so that the build has no
// dependencies beyond Node, and so that the tests can start it in-process.

import { createServer } from 'node:http';
import { createReadStream, statSync } from 'node:fs';
import { extname, join, normalize, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

const TYPES = {
	'.html': 'text/html; charset=utf-8',
	'.js': 'text/javascript; charset=utf-8',
	'.mjs': 'text/javascript; charset=utf-8',
	'.css': 'text/css; charset=utf-8',
	'.json': 'application/json',
	'.map': 'application/json',
	'.wasm': 'application/wasm',
	'.so': 'application/wasm',
	'.png': 'image/png',
	'.pk3': 'application/octet-stream',
};

export function serve(directory, port = 0, host = '127.0.0.1') {
	const root = resolve(directory);

	const server = createServer((request, response) => {
		let pathname;
		try {
			pathname = decodeURIComponent(new URL(request.url, 'http://localhost').pathname);
		} catch {
			response.writeHead(400).end('Bad request');
			return;
		}
		let file = normalize(join(root, pathname));
		if (file !== root && !file.startsWith(root + sep)) {
			response.writeHead(403).end('Forbidden');
			return;
		}
		let stat;
		try {
			stat = statSync(file);
			if (stat.isDirectory()) {
				file = join(file, 'index.html');
				stat = statSync(file);
			}
		} catch {
			response.writeHead(404).end('Not found');
			return;
		}
		response.writeHead(200, {
			'Content-Type': TYPES[extname(file)] || 'application/octet-stream',
			'Content-Length': stat.size,
			'Cache-Control': 'no-store',
		});
		if (request.method === 'HEAD') {
			response.end();
			return;
		}
		createReadStream(file).pipe(response);
	});

	return new Promise((resolvePromise, reject) => {
		server.once('error', reject);
		server.listen(port, host, () => {
			const address = server.address();
			resolvePromise({ server, url: `http://${host}:${address.port}/` });
		});
	});
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
	const directory = process.argv[2] || 'build-wasm/dist';
	const port = Number(process.argv[3] || 8080);
	const { server, url } = await serve(directory, port);
	console.log(`Serving ${resolve(directory)} at ${url}`);
	// stop when asked to, without waiting for connections a browser keeps open
	for (const signal of ['SIGINT', 'SIGTERM']) {
		process.on(signal, () => {
			server.closeAllConnections();
			server.close(() => process.exit(0));
		});
	}
}
