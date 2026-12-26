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

// ---------------------------------------------------------------- level
// Plain walls and floors (stone, floor, wood, pillar) have no script: the
// engine gives them its default lightmapped shader.

textures/wasmtest/arch
{
	cull disable
	{
		map $lightmap
	}
	{
		map textures/wasmtest/arch
		blendFunc GL_DST_COLOR GL_ZERO
	}
}

textures/wasmtest/sky
{
	qer_editorimage textures/wasmtest/sky
	surfaceparm sky
	surfaceparm noimpact
	surfaceparm nolightmap
	q3map_sun 0.75 0.8 1.0 90 200 75
	q3map_surfacelight 60
	skyParms - 512 -
	{
		map textures/wasmtest/sky
		tcMod scale 3 3
	}
	{
		map textures/wasmtest/clouds
		blendFunc GL_ONE GL_ONE
		tcMod scroll 0.02 0.035
		tcMod scale 2 2
	}
}

textures/wasmtest/water
{
	qer_editorimage textures/wasmtest/water
	qer_trans 0.5
	surfaceparm water
	surfaceparm trans
	surfaceparm nonsolid
	surfaceparm nolightmap
	cull disable
	{
		map textures/wasmtest/water
		blendFunc GL_SRC_ALPHA GL_ONE_MINUS_SRC_ALPHA
		alphaGen const 0.7
		rgbGen identity
		tcMod turb 0 0.06 0 0.25
		tcMod scroll 0.03 0.01
	}
	{
		map textures/wasmtest/clouds
		blendFunc GL_ONE GL_ONE
		tcMod scroll -0.02 0.03
	}
}

textures/wasmtest/grate
{
	qer_editorimage textures/wasmtest/grate
	surfaceparm trans
	surfaceparm alphashadow
	cull disable
	{
		map textures/wasmtest/grate
		alphaFunc GE128
		depthWrite
		rgbGen identity
	}
	{
		map $lightmap
		blendFunc GL_DST_COLOR GL_ZERO
		depthFunc equal
	}
}

textures/wasmtest/rune
{
	qer_editorimage textures/wasmtest/rune
	surfaceparm nonsolid
	surfaceparm trans
	surfaceparm nolightmap
	q3map_surfacelight 300
	{
		map textures/wasmtest/rune
		blendFunc GL_ONE GL_ONE
		rgbGen wave sin 0.7 0.3 0 0.4
		tcMod scroll 0 0.05
	}
}

textures/wasmtest/fog
{
	qer_editorimage textures/wasmtest/fog
	surfaceparm fog
	surfaceparm trans
	surfaceparm nonsolid
	surfaceparm nolightmap
	fogparms ( 0.55 0.62 0.8 ) 700
}

// ------------------------------------------------- map compiler shaders

textures/system/caulk
{
	surfaceparm nodraw
	surfaceparm nomarks
}

textures/system/nodraw
{
	surfaceparm nodraw
	surfaceparm nonsolid
	surfaceparm trans
	surfaceparm nomarks
}

textures/system/clip
{
	surfaceparm nodraw
	surfaceparm nolightmap
	surfaceparm nonsolid
	surfaceparm trans
	surfaceparm nomarks
	surfaceparm noimpact
	surfaceparm playerclip
}

textures/system/trigger
{
	surfaceparm nodraw
}

// ------------------------------------------------------------ characters

models/players/wtwizard/robe
{
	cull disable
	{
		map models/players/wtwizard/robe
		rgbGen lightingDiffuse
	}
}

models/players/wtwizard/hat
{
	cull disable
	{
		map models/players/wtwizard/hat
		rgbGen lightingDiffuse
	}
}

models/players/wtwizard/beard
{
	cull disable
	{
		map models/players/wtwizard/beard
		rgbGen lightingDiffuse
	}
}

// the flame sword's blade glows on its own
models/weapons2/wtflame/blade
{
	cull disable
	{
		map models/weapons2/wtflame/blade
		rgbGen wave sin 0.85 0.15 0 3
	}
}

gfx/wasmtest/flame
{
	nopicmip
	nomipmaps
	cull disable
	{
		map gfx/wasmtest/flame
		blendFunc GL_SRC_ALPHA GL_ONE
		rgbGen vertex
	}
}

// The game draws this over the screen where two swords clash. It asks for
// the shader by this name; without one the renderer's placeholder image
// would flash up instead.
gfx/effects/saberFlare
{
	nopicmip
	nomipmaps
	{
		map gfx/wasmtest/flare
		blendFunc GL_ONE GL_ONE
		rgbGen vertex
	}
}
