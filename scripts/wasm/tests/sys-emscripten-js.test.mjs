// Tests of the engine's JavaScript half (shared/sys/sys_emscripten.js): the
// reader of a side module's static data and the routine that puts that data
// back into the program's memory.
//
// The file is written for Emscripten's linker, which calls addToLibrary()
// and lets the functions find each other and the runtime by name. Here those
// names are globals of the test.
//
//   node --test "scripts/wasm/tests/*.test.mjs"
//
// OPENJK_DIST names a built distribution (default: build-wasm/dist); the
// tests that read the real side modules are skipped if there is none.

import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { dirname, join, resolve } from 'node:path';
import { beforeEach, test } from 'node:test';
import { fileURLToPath } from 'node:url';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..', '..');
const DIST = resolve(process.env.OPENJK_DIST || join(ROOT, 'build-wasm', 'dist'));
const MARKER = 'OpenJK side module image marker 5e1f0c9a-73b4-4d1e-9a52-c0d8e6b7a413';

let library;
globalThis.addToLibrary = (functions) => {
	library = functions;
};
createRequire(import.meta.url)(join(ROOT, 'shared', 'sys', 'sys_emscripten.js'));
const parse = library.$OpenJKParseModuleImage;
const restore = library.Sys_JS_RestoreModuleImage;

// ------------------------------------------------- the runtime, in small

const NAME_AT = 16;       // where the module's name is put for the call
let errors;

function resetRuntime(heapSize = 64 * 1024) {
	errors = [];
	globalThis.HEAPU8 = new Uint8Array(heapSize);
	globalThis.Module = {};
	globalThis.OpenJKModuleImages = {};
	globalThis.OpenJKParseModuleImage = parse;
	globalThis.err = (text) => errors.push(text);
	globalThis.UTF8ToString = (pointer) => {
		let end = pointer;
		while (HEAPU8[end]) end++;
		return Buffer.from(HEAPU8.subarray(pointer, end)).toString('utf8');
	};
}

function setName(name) {
	HEAPU8.fill(0, NAME_AT, NAME_AT + 64);
	HEAPU8.set(Buffer.from(name), NAME_AT);
	return NAME_AT;
}

beforeEach(() => resetRuntime());

// ------------------------------------------- WebAssembly files, by hand

function leb(value) {
	const out = [];
	do {
		let byte = value % 128;
		value = Math.floor(value / 128);
		if (value) byte |= 0x80;
		out.push(byte);
	} while (value);
	return out;
}

function sleb(value) {
	const out = [];
	for (;;) {
		const byte = value & 0x7f;
		value >>= 7;
		if ((value === 0 && !(byte & 0x40)) || (value === -1 && (byte & 0x40))) {
			out.push(byte);
			return out;
		}
		out.push(byte | 0x80);
	}
}

const text = (string) => [...Buffer.from(string)];
const section = (id, body) => [id, ...leb(body.length), ...body];
const custom = (name, body) => section(0, [...leb(name.length), ...text(name), ...body]);
const dylink = (memorySize, extra = []) => custom('dylink.0', [
	...extra,
	1, ...leb(leb(memorySize).length + 3), ...leb(memorySize), 4, 0, 0,
]);
const GLOBAL_GET_BASE = [0x23, 0x00];
const END = [0x0b];
const constant = (value) => [0x41, ...sleb(value)];
const ADD = [0x6a];
const segment = (expression, data, flags = [0]) => [...flags, ...expression, ...END, ...leb(data.length), ...data];
const dataSection = (segments) => section(11, [...leb(segments.length), ...segments.flat()]);
const wasm = (...sections) => Uint8Array.from([0, 0x61, 0x73, 0x6d, 1, 0, 0, 0, ...sections.flat()]);

// A module with its marker at offset 300 and some other data.
function sampleModule({ memorySize = 4096, markerTwice = false, marker = MARKER } = {}) {
	const segments = [
		segment(GLOBAL_GET_BASE, text('first')),
		segment([...GLOBAL_GET_BASE, ...constant(300), ...ADD], [...text(marker), 0]),
		segment([...GLOBAL_GET_BASE, ...constant(2000), ...ADD], [1, 2, 3, 4, 5, 6, 7, 8]),
	];
	if (markerTwice) {
		segments.push(segment([...GLOBAL_GET_BASE, ...constant(3000), ...ADD], [...text(marker), 0]));
	}
	return wasm(custom('name', [1, 2, 3]), dylink(memorySize), section(1, [0]), dataSection(segments));
}

// ------------------------------------------------------------ the reader

test('reads the memory size and the data segments of a side module', () => {
	const image = parse(sampleModule());
	assert.equal(image.memorySize, 4096);
	assert.equal(image.markerOffset, -1);
	assert.deepEqual(image.segments.map((s) => [s.offset, s.data.length]), [[0, 5], [300, MARKER.length + 1], [2000, 8]]);
	assert.equal(Buffer.from(image.segments[0].data).toString(), 'first');
	assert.deepEqual([...image.segments[2].data], [1, 2, 3, 4, 5, 6, 7, 8]);
});

test('the data is a copy: the file can be changed or dropped afterwards', () => {
	const bytes = sampleModule();
	const image = parse(bytes);
	bytes.fill(0xee);
	assert.equal(Buffer.from(image.segments[0].data).toString(), 'first');
});

test('reads numbers that take several bytes', () => {
	const big = new Array(70000).fill(0).map((_, i) => i % 251);
	const image = parse(wasm(
		dylink(5 * 1024 * 1024),
		dataSection([segment([...GLOBAL_GET_BASE, ...constant(1234567), ...ADD], big)]),
	));
	assert.equal(image.memorySize, 5 * 1024 * 1024);
	assert.equal(image.segments[0].offset, 1234567);
	assert.equal(image.segments[0].data.length, 70000);
	assert.equal(image.segments[0].data[69999], 69999 % 251);
});

test('a segment that names its memory, and offsets made of several terms', () => {
	const image = parse(wasm(dylink(1000), dataSection([
		segment(GLOBAL_GET_BASE, [9], [2, 0]),
		segment([...constant(100), ...GLOBAL_GET_BASE, ...ADD, ...constant(-36), ...ADD], [8]),
	])));
	assert.deepEqual(image.segments.map((s) => s.offset), [0, 64]);
});

test('skips the parts of the dylink section it has no use for', () => {
	// "needed libraries" before the memory information
	const image = parse(wasm(dylink(640, [2, 3, 1, 1, 0x61]), dataSection([segment(GLOBAL_GET_BASE, [1])])));
	assert.equal(image.memorySize, 640);
});

test('a module without data has no segments', () => {
	assert.deepEqual(parse(wasm(dylink(64))).segments, []);
});

test('refuses what is not a side module it can restore', () => {
	const base = (segments) => wasm(dylink(100), dataSection(segments));
	const cases = [
		[Uint8Array.from([1, 2, 3]), /not a WebAssembly module/],
		[Uint8Array.from(text('<!doctype html><html>not found</html>')), /not a WebAssembly module/],
		[wasm(dataSection([segment(GLOBAL_GET_BASE, [1])])), /no dylink\.0 memory size/],
		[wasm(custom('other', [1, 2])), /no dylink\.0 memory size/],
		[base([[1, ...leb(1), 7]]), /passive data segments/],
		[base([segment(constant(1024), [1])]), /fixed address/],
		[base([segment([0x42, 0x00], [1])]), /unexpected data segment offset expression/],
		[base([segment([...GLOBAL_GET_BASE, ...constant(99), ...ADD], [1, 2])]), /outside the module memory/],
		[base([segment([...GLOBAL_GET_BASE, ...constant(-1), ...ADD], [1])]), /outside the module memory/],
	];
	for (const [bytes, message] of cases) {
		assert.throws(() => parse(bytes), message);
	}
});

// ----------------------------------------------------- putting it back

const BASE = 8192;

// Lays the module out in memory the way the dynamic linker does, then
// changes all of it the way a running module would: all but the marker,
// which is constant data that a module does not write to.
function loadAndDirty(bytes, base = BASE) {
	const image = parse(bytes);
	for (const { offset, data } of image.segments) {
		HEAPU8.set(data, base + offset);
	}
	const pristine = HEAPU8.slice(base, base + image.memorySize);
	const marker = base + Buffer.from(pristine).indexOf(`${MARKER}\0`);
	assert.ok(marker >= base, 'the module has the marker');
	HEAPU8.fill(0x55, base, marker);
	HEAPU8.fill(0x66, marker + MARKER.length + 1, base + image.memorySize);
	return { marker, pristine, size: image.memorySize };
}

test('puts a module\'s memory back to what its file holds', () => {
	const bytes = sampleModule();
	const { marker, pristine, size } = loadAndDirty(bytes);
	HEAPU8.fill(0x77, BASE - 100, BASE);            // neighbours on both sides
	HEAPU8.fill(0x77, BASE + size, BASE + size + 100);
	Module.openjkSideModules = { 'game.so': bytes };

	assert.equal(restore(setName('game.so'), marker), 1);
	assert.deepEqual(HEAPU8.slice(BASE, BASE + size), pristine);
	assert.ok(HEAPU8.subarray(BASE - 100, BASE).every((byte) => byte === 0x77), 'memory before the module');
	assert.ok(HEAPU8.subarray(BASE + size, BASE + size + 100).every((byte) => byte === 0x77), 'memory after the module');
	assert.deepEqual(errors, []);
});

test('keeps only the data of a module, and works again without the file', () => {
	const bytes = sampleModule();
	const { marker, pristine, size } = loadAndDirty(bytes);
	Module.openjkSideModules = { 'game.so': bytes };
	assert.equal(restore(setName('game.so'), marker), 1);
	assert.equal(Module.openjkSideModules['game.so'], null);

	// the marker's place in the file is remembered: its text is not read again
	HEAPU8.fill(0x11, BASE, BASE + size);
	assert.equal(restore(setName('game.so'), marker), 1);
	assert.deepEqual(HEAPU8.slice(BASE, BASE + size), pristine);
});

test('modules are told apart by name', () => {
	const first = sampleModule();
	const second = wasm(dylink(1024), dataSection([
		segment([...GLOBAL_GET_BASE, ...constant(10), ...ADD], [...text(MARKER), 0]),
		segment([...GLOBAL_GET_BASE, ...constant(500), ...ADD], text('second module')),
	]));
	Module.openjkSideModules = { 'a.so': first, 'b.so': second };
	const a = loadAndDirty(first, 8192);
	const b = loadAndDirty(second, 20000);
	assert.equal(restore(setName('b.so'), b.marker), 1);
	assert.deepEqual(HEAPU8.slice(20000, 20000 + b.size), b.pristine);
	assert.notDeepEqual(HEAPU8.slice(8192, 8192 + a.size), a.pristine, 'the other module is left alone');
	assert.equal(restore(setName('a.so'), a.marker), 1);
	assert.deepEqual(HEAPU8.slice(8192, 8192 + a.size), a.pristine);
});

test('a module the page gave no file for is not restored', () => {
	const { marker } = loadAndDirty(sampleModule());
	const name = setName('game.so');
	const before = HEAPU8.slice();
	assert.equal(restore(name, marker), 0);          // no files at all
	Module.openjkSideModules = { 'other.so': sampleModule() };
	assert.equal(restore(name, marker), 0);          // not this one
	Module.openjkSideModules['game.so'] = null;
	assert.equal(restore(name, marker), 0);          // dropped
	assert.deepEqual(HEAPU8, before);
	assert.deepEqual(errors, []);
});

test('a file that cannot be read is reported and nothing is touched', () => {
	const { marker } = loadAndDirty(sampleModule());
	const name = setName('game.so');
	const before = HEAPU8.slice();
	Module.openjkSideModules = { 'game.so': Uint8Array.from(text('<html>404</html>')) };
	assert.equal(restore(name, marker), 0);
	assert.deepEqual(errors, ['Sys_JS_RestoreModuleImage(game.so): not a WebAssembly module']);
	assert.deepEqual(HEAPU8, before);
});

test('the marker has to be in the file exactly once', () => {
	const twice = sampleModule({ markerTwice: true });
	const { marker } = loadAndDirty(twice);
	const name = setName('game.so');
	const before = HEAPU8.slice();
	Module.openjkSideModules = { 'game.so': twice };
	assert.equal(restore(name, marker), 0);
	assert.deepEqual(errors, ['Sys_JS_RestoreModuleImage(game.so): image marker found 2 times']);
	assert.deepEqual(HEAPU8, before);

	// a file of another build: its marker is a different text
	resetRuntime();
	const { marker: at } = loadAndDirty(sampleModule());
	Module.openjkSideModules = { 'game.so': sampleModule({ marker: 'OpenJK side module image marker of another build' }) };
	assert.equal(restore(setName('game.so'), at), 0);
	assert.deepEqual(errors, ['Sys_JS_RestoreModuleImage(game.so): image marker found 0 times']);
	// and it is looked for again the next time, not taken as found
	assert.equal(restore(setName('game.so'), at), 0);
	assert.equal(errors.length, 2);
});

test('text that only begins like the marker is not the marker', () => {
	const bytes = wasm(dylink(2048), dataSection([
		segment([...GLOBAL_GET_BASE, ...constant(100), ...ADD], [...text(MARKER.slice(0, 40)), 0]),
		segment([...GLOBAL_GET_BASE, ...constant(200), ...ADD], [...text(`${MARKER} and more`), 0]),
		segment([...GLOBAL_GET_BASE, ...constant(600), ...ADD], [...text('O'), ...text(MARKER), 0]),
	]));
	HEAPU8.set(Buffer.from(MARKER), BASE + 601);
	Module.openjkSideModules = { 'game.so': bytes };
	assert.equal(restore(setName('game.so'), BASE + 601), 1);
	assert.equal(OpenJKModuleImages['game.so'].markerOffset, 601);
});

test('memory outside the heap is never written', () => {
	const bytes = sampleModule();
	Module.openjkSideModules = { 'game.so': bytes };
	// the marker's address says the module would begin before address 0 ...
	HEAPU8.set(Buffer.from(MARKER), 200);
	assert.equal(restore(setName('game.so'), 200), 0);
	// ... at address 0 itself ...
	HEAPU8.set(Buffer.from(MARKER), 300);
	assert.equal(restore(setName('game.so'), 300), 0);
	// ... or end beyond the heap
	const late = HEAPU8.length - 1000;
	HEAPU8.set(Buffer.from(MARKER), late);
	assert.equal(restore(setName('game.so'), late), 0);
	assert.deepEqual(errors, new Array(3).fill('Sys_JS_RestoreModuleImage(game.so): module memory out of range'));

	// right up to the end of the heap is fine
	const last = HEAPU8.length - 4096;
	HEAPU8.set(Buffer.from(MARKER), last + 300);
	assert.equal(restore(setName('game.so'), last + 300), 1);
});

// --------------------------------------------- the modules of a real build

for (const name of ['jagamewasm32.so', 'rdsp-vanilla_wasm32.so']) {
	const file = join(DIST, name);
	test(`${name}: the built module can be read and restored`, { skip: existsSync(file) ? false : `${file} is not built` }, () => {
		const bytes = new Uint8Array(readFileSync(file));
		const image = parse(bytes);
		assert.ok(image.memorySize > 64 * 1024, `memory size ${image.memorySize}`);
		assert.ok(image.segments.length > 0);
		for (const { offset, data } of image.segments) {
			assert.ok(offset >= 0 && offset + data.length <= image.memorySize);
		}
		// segments do not overlap: restoring is the same in any order
		const sorted = [...image.segments].sort((a, b) => a.offset - b.offset);
		for (let i = 1; i < sorted.length; i++) {
			assert.ok(sorted[i - 1].offset + sorted[i - 1].data.length <= sorted[i].offset);
		}

		resetRuntime(image.memorySize + 3 * 65536);
		const base = 65536;
		const { marker, pristine } = loadAndDirty(bytes, base);
		Module.openjkSideModules = { [name]: bytes };
		assert.equal(restore(setName(name), marker), 1, errors.join('; '));
		assert.ok(Buffer.from(HEAPU8.subarray(base, base + image.memorySize)).equals(Buffer.from(pristine)));
		assert.equal(UTF8ToString(base + OpenJKModuleImages[name].markerOffset), MARKER);
	});
}
