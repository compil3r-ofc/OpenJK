// Shader scripts for the OpenJK wasm test pack. Original content.

console
{
	nopicmip
	nomipmaps
	{
		map gfx/wasmtest/console_bg
		blendFunc GL_SRC_ALPHA GL_ONE_MINUS_SRC_ALPHA
		alphaGen const 0.9
		tcMod scroll 0.02 0.01
	}
}

// The UI fills rectangles with this; colour and alpha come from the vertex colour.
white
{
	nopicmip
	nomipmaps
	{
		map *white
		blendFunc GL_SRC_ALPHA GL_ONE_MINUS_SRC_ALPHA
		rgbGen vertex
		alphaGen vertex
	}
}
