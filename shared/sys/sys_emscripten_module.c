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

// Compiled into every WebAssembly side module (the game and the renderer).
//
// The engine finds where a side module's static data was placed in memory
// by looking this text up twice: its address in the running program (through
// dlsym) and its offset in the data stored in the module's file. See "MODULE
// LOADING" in sys_emscripten.cpp.

#include <emscripten.h>

EMSCRIPTEN_KEEPALIVE const char OpenJK_ModuleImageMarker[] =
	"OpenJK side module image marker 5e1f0c9a-73b4-4d1e-9a52-c0d8e6b7a413";
