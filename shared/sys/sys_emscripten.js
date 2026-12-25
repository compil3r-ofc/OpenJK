/*
===========================================================================
Copyright (C) 2013 - 2015, OpenJK contributors

This file is part of the OpenJK source code.

OpenJK is free software; you can redistribute it and/or modify it
under the terms of the GNU General Public License version 2 as
published by the Free Software Foundation.

This program is distributed in the hope that it will be useful,
but WITHOUT ANY WARRANTY; without even the implied warranty of
MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
GNU General Public License for more details.

You should have received a copy of the GNU General Public License
along with this program; if not, see <http://www.gnu.org/licenses/>.
===========================================================================
*/

// JavaScript half of sys_emscripten.cpp (linked with --js-library).

addToLibrary({
	// Static data of the side modules as stored in their files, by module name.
	$OpenJKModuleImages: {},

	// Reads what is needed to rebuild a side module's static data out of its
	// file: how much memory the dynamic linker reserved for it (the "dylink.0"
	// section) and the initial contents (the data section). Everything a
	// position independent module stores is relative to its memory base.
	$OpenJKParseModuleImage: (bytes) => {
		var pos = 8; // "\0asm" and the version
		var unsigned = () => {
			var result = 0, shift = 0, byte;
			do {
				byte = bytes[pos++];
				result += (byte & 0x7f) * 2 ** shift;
				shift += 7;
			} while (byte & 0x80);
			return result;
		};
		var signed = () => {
			var result = 0, shift = 0, byte;
			do {
				byte = bytes[pos++];
				result += (byte & 0x7f) * 2 ** shift;
				shift += 7;
			} while (byte & 0x80);
			return (byte & 0x40) ? result - 2 ** shift : result;
		};

		if (bytes.length < 8 || bytes[0] !== 0 || bytes[1] !== 0x61 || bytes[2] !== 0x73 || bytes[3] !== 0x6d) {
			throw new Error('not a WebAssembly module');
		}

		var image = { memorySize: 0, segments: [], markerOffset: -1 };
		while (pos < bytes.length) {
			var id = bytes[pos++];
			var end = unsigned();
			end += pos;
			if (id === 0) {
				var nameLength = unsigned();
				var name = String.fromCharCode.apply(null, bytes.subarray(pos, pos + nameLength));
				pos += nameLength;
				if (name === 'dylink.0') {
					while (pos < end) {
						var type = bytes[pos++];
						var subEnd = unsigned();
						subEnd += pos;
						if (type === 1) { // memory size, memory alignment, table size, table alignment
							image.memorySize = unsigned();
						}
						pos = subEnd;
					}
				}
			} else if (id === 11) {
				for (var count = unsigned(); count > 0; count--) {
					var flags = unsigned();
					if (flags === 1) {
						throw new Error('passive data segments are not supported');
					}
					if (flags === 2) {
						unsigned(); // memory index
					}
					// offset expression: "global.get <memory base>", optionally plus a constant
					var offset = 0, relative = false;
					for (var op = bytes[pos++]; op !== 0x0b; op = bytes[pos++]) {
						if (op === 0x23) {
							unsigned();
							relative = true;
						} else if (op === 0x41) {
							offset += signed();
						} else if (op !== 0x6a) {
							throw new Error('unexpected data segment offset expression');
						}
					}
					if (!relative) {
						throw new Error('data segment at a fixed address: not a side module');
					}
					var size = unsigned();
					image.segments.push({ offset: offset, data: bytes.slice(pos, pos + size) });
					pos += size;
				}
			}
			pos = end;
		}

		if (!image.memorySize) {
			throw new Error('no dylink.0 memory size');
		}
		for (var segment of image.segments) {
			if (segment.offset < 0 || segment.offset + segment.data.length > image.memorySize) {
				throw new Error('data segment outside the module memory');
			}
		}
		return image;
	},

	// Puts the static data of a side module back to what it was when the
	// module was loaded: zeroes, then the contents from the module's file.
	// `marker` is the address of the module's OpenJK_ModuleImageMarker text.
	// Returns 1 if that was done. The caller then has to apply the module's
	// data relocations and run its constructors.
	Sys_JS_RestoreModuleImage__deps: ['$OpenJKModuleImages', '$OpenJKParseModuleImage', '$UTF8ToString'],
	Sys_JS_RestoreModuleImage: (namePtr, marker) => {
		var name = UTF8ToString(namePtr);
		try {
			var image = OpenJKModuleImages[name];
			if (!image) {
				// The page supplies the bytes of the side module files:
				// Module.openjkSideModules = { "<file name>": Uint8Array }
				var files = Module['openjkSideModules'];
				var bytes = files && files[name];
				if (!bytes) {
					return 0;
				}
				image = OpenJKModuleImages[name] = OpenJKParseModuleImage(bytes);
				files[name] = null; // only the data is needed from here on
			}

			if (image.markerOffset < 0) {
				var length = 0;
				while (HEAPU8[marker + length]) {
					length++;
				}
				length++; // the terminator is part of what is searched for
				var found = 0;
				for (var segment of image.segments) {
					var data = segment.data;
					for (var at = data.indexOf(HEAPU8[marker]); at >= 0 && at + length <= data.length; at = data.indexOf(HEAPU8[marker], at + 1)) {
						var i = 1;
						while (i < length && data[at + i] === HEAPU8[marker + i]) {
							i++;
						}
						if (i === length) {
							image.markerOffset = segment.offset + at;
							found++;
						}
					}
				}
				if (found !== 1) {
					image.markerOffset = -1;
					throw new Error('image marker found ' + found + ' times');
				}
			}

			var base = marker - image.markerOffset;
			if (base <= 0 || base + image.memorySize > HEAPU8.length) {
				throw new Error('module memory out of range');
			}
			HEAPU8.fill(0, base, base + image.memorySize);
			for (var segment of image.segments) {
				HEAPU8.set(segment.data, base + segment.offset);
			}
			return 1;
		} catch (e) {
			err('Sys_JS_RestoreModuleImage(' + name + '): ' + e.message);
			return 0;
		}
	},
});
