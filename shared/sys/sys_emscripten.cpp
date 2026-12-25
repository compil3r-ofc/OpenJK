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

#include "qcommon/qcommon.h"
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
	emscripten_force_exit( code );

	// not reached
	abort();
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
runs and never unloads them. dlopen() by bare file name returns the module
that is already loaded.

==============================================================
*/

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

	return dlopen( name, RTLD_NOW );
}

/*
=================
Sys_EmscriptenUnloadLibrary
=================
*/
void Sys_EmscriptenUnloadLibrary( void *handle )
{
	if ( handle )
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

// Current value of a cvar ("" if it does not exist). The pointer is only
// valid until the engine runs again.
EMSCRIPTEN_KEEPALIVE const char *OpenJK_Cvar( const char *name )
{
	return Cvar_VariableString( name );
}

}
