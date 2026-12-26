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

// Browser specific parts of the system layer. Everything else comes from
// sys_unix.cpp, which Emscripten's POSIX emulation is able to compile.
//
// The page that hosts the engine may set these optional callbacks on the
// Emscripten Module object:
//
//   Module.openjkOnError( message, log )   fatal error, the engine has stopped
//   Module.openjkOnQuit( code )            the engine exited (code 0 = "quit")
//   Module.openjkPersist()                 files under fs_homepath changed

#include <emscripten.h>
#include <emscripten/heap.h>
#include <malloc.h>
#include <SDL.h>

#include "qcommon/qcommon.h"
#include "client/keycodes.h"
#include "sys_local.h"
#include "sys_loadlib.h"
#include "con_local.h"

// con_log.cpp keeps at most this much console text
#define ERROR_LOG_SIZE 65536

EM_JS( void, Sys_JS_Error, ( const char *message, const char *log ), {
	var fn = Module['openjkOnError'];
	if ( fn ) {
		fn( UTF8ToString( message ), UTF8ToString( log ) );
	}
} );

EM_JS( void, Sys_JS_Quit, ( int code ), {
	var fn = Module['openjkOnQuit'];
	if ( fn ) {
		fn( code );
	}
} );

EM_JS( void, Sys_JS_Persist, ( void ), {
	var fn = Module['openjkPersist'];
	if ( fn ) {
		fn();
	}
} );

/*
=================
Sys_EmscriptenReportError

Hands a fatal error and the console log to the page. There is no message
box or crash log file in a browser.
=================
*/
void Sys_EmscriptenReportError( const char *error )
{
	static char log[ERROR_LOG_SIZE + 1];
	FILE *fp;

	log[0] = '\0';

	// ConsoleLogWriteOut only knows how to write to a FILE, so use a
	// scratch file in the in-memory filesystem.
	fp = fopen( "/tmp/openjk-console.log", "w+" );
	if ( fp )
	{
		ConsoleLogWriteOut( fp );
		fflush( fp );
		rewind( fp );
		size_t len = fread( log, 1, sizeof( log ) - 1, fp );
		log[len] = '\0';
		fclose( fp );
	}

	Sys_JS_Error( error, log );
}

#ifdef OPENJK_COVERAGE
/*
=================
OpenJK_WriteCoverage

Coverage builds only (WasmCoverage in CMake): writes the execution counts of
the engine's code to a file in the in-memory filesystem, where the browser
tests pick it up. Called by them, and when the engine exits.
=================
*/
extern "C" void __llvm_profile_set_filename( const char *name );
extern "C" int __llvm_profile_write_file( void );

extern "C" EMSCRIPTEN_KEEPALIVE void OpenJK_WriteCoverage( void )
{
	// the counts are totals, and a second write would be appended to the first
	remove( "/openjk.profraw" );
	__llvm_profile_set_filename( "/openjk.profraw" );
	__llvm_profile_write_file();
}
#endif

/*
=================
Sys_EmscriptenExit

Stops the frame callback and tears the runtime down. Does not return.
=================
*/
void Sys_EmscriptenExit( int code )
{
	emscripten_cancel_main_loop();
	Sys_JS_Quit( code );
#ifdef OPENJK_COVERAGE
	OpenJK_WriteCoverage();
#endif

	// Not exit(): that would run the static destructors of the game and the
	// renderer, and those were registered once for every time the module was
	// set up again (see Sys_EmscriptenLoadLibrary). Nothing of the program
	// outlives the page, so all that is left to do is flush stdio.
	fflush( NULL );
	_Exit( code );
}

/*
=================
Sys_PersistFiles

Called after the engine has finished writing a file below fs_homepath
(config, save game, screenshot) so that the page can write the in-memory
filesystem back to persistent storage.
=================
*/
void Sys_PersistFiles( void )
{
	Sys_JS_Persist();
}

/*
==============================================================

MODULE LOADING

The game and the renderer are wasm side modules. They are named on the
engine's link line, so Emscripten's dynamic linker loads them before main()
runs, and it never unloads anything. dlopen() by bare file name returns the
module that is already loaded.

The engine however relies on what unloading a shared library does: every
map load unloads the game and loads it again, every vid_restart does the
same to the renderer, and both expect to start from scratch, with their
global variables back at their initial values. So instead of unloading, a
module that is loaded again after having been released is put back into the
state the dynamic linker left it in: its static data is restored from the
module's file, its data relocations are applied and its constructors run.
Memory the module still owned through its globals is not given back.

==============================================================
*/

extern "C" int Sys_JS_RestoreModuleImage( const char *name, const char *marker );

#define MAX_SIDE_MODULES 8

typedef struct sideModule_s {
	char		name[MAX_QPATH];
	void		*handle;
	int			users;		// loads without a matching unload
	qboolean	released;	// has been in use: needs a fresh image before the next use
} sideModule_t;

static sideModule_t sideModules[MAX_SIDE_MODULES];

/*
=================
Sys_EmscriptenResetModule
=================
*/
static void Sys_EmscriptenResetModule( sideModule_t *module )
{
	typedef void ( *moduleFunc_t )( void );

	const char *marker = (const char *)dlsym( module->handle, "OpenJK_ModuleImageMarker" );
	if ( !marker || !Sys_JS_RestoreModuleImage( module->name, marker ) )
	{
		// The module still has the state its last user left behind. Going on
		// with that ends in a crash somewhere else (the renderer, for one,
		// would draw into a context that is gone), so stop here and say why.
		Com_Error( ERR_FATAL, "Could not restore the initial state of %s", module->name );
	}

	// same order as the dynamic linker
	moduleFunc_t applyRelocs = (moduleFunc_t)dlsym( module->handle, "__wasm_apply_data_relocs" );
	if ( applyRelocs )
		applyRelocs();

	moduleFunc_t callCtors = (moduleFunc_t)dlsym( module->handle, "__wasm_call_ctors" );
	if ( callCtors )
		callCtors();

	Com_DPrintf( "%s: initial state restored\n", module->name );
}

/*
=================
Sys_EmscriptenLoadLibrary
=================
*/
void *Sys_EmscriptenLoadLibrary( const char *name )
{
	// Anything with a directory in it would make the dynamic linker look for
	// a file to compile, which it must not do on the browser's main thread.
	const char *base = strrchr( name, '/' );
	if ( base )
		name = base + 1;

	void *handle = dlopen( name, RTLD_NOW );
	if ( !handle )
		return NULL;

	// Once loading a module has failed, the dynamic linker answers the next
	// request for the same name with a handle that has nothing behind it.
	// Every module built for this engine has the marker (see
	// sys_emscripten_module.c), so nothing else is taken for a module.
	if ( !dlsym( handle, "OpenJK_ModuleImageMarker" ) )
	{
		dlclose( handle );
		return NULL;
	}

	sideModule_t *module = NULL;
	for ( int i = 0; i < MAX_SIDE_MODULES; i++ )
	{
		if ( !sideModules[i].name[0] )
		{
			module = &sideModules[i];
			Q_strncpyz( module->name, name, sizeof( module->name ) );
			break;
		}
		if ( !strcmp( sideModules[i].name, name ) )
		{
			module = &sideModules[i];
			break;
		}
	}
	if ( !module )
		return handle;

	module->handle = handle;
	if ( module->users == 0 && module->released )
	{
		Sys_EmscriptenResetModule( module );
		module->released = qfalse;
	}
	module->users++;

	return handle;
}

/*
=================
Sys_EmscriptenUnloadLibrary
=================
*/
void Sys_EmscriptenUnloadLibrary( void *handle )
{
	if ( !handle )
		return;

	for ( int i = 0; i < MAX_SIDE_MODULES; i++ )
	{
		sideModule_t *module = &sideModules[i];
		if ( module->name[0] && module->handle == handle && module->users > 0 )
		{
			if ( --module->users == 0 )
				module->released = qtrue;
			break;
		}
	}

	dlclose( handle );
}

/*
=================
Sys_EmscriptenLibraryError
=================
*/
const char *Sys_EmscriptenLibraryError( void )
{
	const char *error = dlerror();
	return error ? error : "unknown error";
}

/*
==============================================================

ENTRY POINTS FOR THE WEB PAGE

Exported from the engine so that the hosting page (and the automated browser
tests) can drive it without synthesising key presses.

==============================================================
*/

extern "C" {

// Queue console command text; it runs at the start of the next frame.
EMSCRIPTEN_KEEPALIVE void OpenJK_Exec( const char *text )
{
	Cbuf_AddText( text );
	Cbuf_AddText( "\n" );
}

// Bytes of heap in use, for the memory checks of the browser tests.
EMSCRIPTEN_KEEPALIVE unsigned int OpenJK_HeapInUse( void )
{
	struct mallinfo info = mallinfo();
	return (unsigned int)info.uordblks;
}

// Size of the WebAssembly memory. It only ever grows.
EMSCRIPTEN_KEEPALIVE unsigned int OpenJK_HeapSize( void )
{
	return (unsigned int)emscripten_get_heap_size();
}

// Whether the engine wants the mouse captured at the moment (it does not
// while the console is open, for one).
EMSCRIPTEN_KEEPALIVE int OpenJK_MouseCaptured( void )
{
	return SDL_GetRelativeMouseMode() == SDL_TRUE;
}

// Press and release Esc. A browser keeps that key to itself when it uses it
// to release a captured mouse, so the page passes it on with this.
EMSCRIPTEN_KEEPALIVE void OpenJK_Escape( void )
{
	Sys_QueEvent( 0, SE_KEY, A_ESCAPE, qtrue, 0, NULL );
	Sys_QueEvent( 0, SE_KEY, A_ESCAPE, qfalse, 0, NULL );
}

// Current value of a cvar ("" if it does not exist). The pointer is only
// valid until the engine runs again.
EMSCRIPTEN_KEEPALIVE const char *OpenJK_Cvar( const char *name )
{
	return Cvar_VariableString( name );
}

}
