"""What a blog's page is made of: blocks in four areas, and a look.

A layout is plain JSON, kept on the blog's record (app/models/blogs.py):

    { "look": { accent , background , backdrop , font } ,
      "post_pages": what a single post's page takes of it ,
      "side": which side the side column is on ,
      "blocks": [ { "id" , "type" , "area" , and what the type needs } ] }

The blocks of an area are shown in the order of the list. clean is the one
check: whatever comes in, from the API or another instance's bundle, goes
through it, and what it answers holds known values only. The public site
(website/pages.py) and the Layout screen (static/js/layout.js) both draw it.
"""
from __future__ import annotations

import re
from typing import Any , Callable
from urllib.parse import urlsplit

from app.core.error_codes import CODE_INVALID , Coded
from app.models import post_text

Layout = dict[ str , Any ]

BANNER , TITLE , IMAGE , GALLERY , TEXT , TAGS , POSTS = "banner" , "title" , "image" , "gallery" , "text" , "tags" , "posts"
TYPES = ( BANNER , TITLE , IMAGE , GALLERY , TEXT , TAGS , POSTS )
ONCE = ( BANNER , TITLE , TAGS , POSTS )

TOP , MAIN , SIDE , BOTTOM = "top" , "main" , "side" , "bottom"
AREAS = ( TOP , MAIN , SIDE , BOTTOM )

FONTS = ( "" , "serif" , "sans" , "rounded" , "mono" )
SIZES = ( "small" , "medium" , "large" )
FOCUSES = ( "top" , "center" , "bottom" )
ALIGNS = ( "left" , "center" )
STYLES = ( "list" , "grid" , "large" )
SIDES = ( "right" , "left" )
# A single post's page: the banner and the look, or everything but the main area.
LOOK , WHOLE = "look" , "whole"
POST_PAGES = ( LOOK , WHOLE )

BLOCKS_MAX = 40
PICTURES_MAX = 24
TEXT_MAX = 10_000
TEXTS_MAX = 100_000
ALT_MAX = 300
CAPTION_MAX = 500
LINK_MAX = 1000

_COLOR = re.compile( r"#[0-9a-f]{6}" )
_ID = re.compile( r"[A-Za-z0-9_-]{1,32}" )
_FILE = re.compile( r"[A-Za-z0-9_-]{8,64}" )


class StaleError( Exception ):
	"""The layout was saved somewhere else since the caller read it."""

	def __init__( self , revision: int ) -> None:
		super().__init__( "this layout was changed somewhere else" )
		self.revision = revision


def standard() -> Layout:
	"""How a blog looks when nobody has laid it out."""
	return clean( { "blocks": [ { "id": kind , "type": kind , "area": MAIN } for kind in ( TITLE , TAGS , POSTS ) ] } )


def _refuse( words: str ) -> Coded:
	return Coded( 400 , CODE_INVALID , words )


def _text( source: dict[ str , Any ] , name: str , most: int ) -> str:
	value = source.get( name , "" )
	if not isinstance( value , str ):
		raise _refuse( f"{name} must be text" )
	value = value.strip()
	if len( value ) > most:
		raise _refuse( f"{name} is at most {most} characters" )
	return value


def _one_of( source: dict[ str , Any ] , name: str , values: tuple[ Any , ... ] , default: Any ) -> Any:
	value = source.get( name , default )
	if type( value ) is not type( default ) or value not in values:
		raise _refuse( f"{name} must be one of: " + ", ".join( str( each ) or '""' for each in values ) )
	return value


def _flag( source: dict[ str , Any ] , name: str , default: bool ) -> bool:
	return _one_of( source , name , ( True , False ) , default )


def _color( source: dict[ str , Any ] , name: str ) -> str:
	value = _text( source , name , 40 ).lower()
	if value and not _COLOR.fullmatch( value ):
		raise _refuse( f"{name} must be a color like #1f5fd6, or empty" )
	return value


def _picture( source: dict[ str , Any ] , name: str ) -> str:
	value = _text( source , name , 64 )
	if value and not _FILE.fullmatch( value ):
		raise _refuse( f"{name} must be a picture's file id, or empty" )
	return value


def _link( source: dict[ str , Any ] , name: str ) -> str:
	value = _text( source , name , LINK_MAX )
	if not value:
		return ""
	try:
		parts = urlsplit( value )
		good = parts.scheme in ( "http" , "https" ) and bool( parts.hostname )
	except ValueError:
		good = False
	if not good or re.search( r"[\s\x00-\x1f]" , value ):
		raise _refuse( f"{name} must be an address that starts with https:// or http://" )
	return value


def _objects( source: dict[ str , Any ] , name: str , most: int ) -> list[ dict[ str , Any ] ]:
	value = source.get( name , [] )
	if not isinstance( value , list ) or not all( isinstance( each , dict ) for each in value ):
		raise _refuse( f"{name} must be a list of objects" )
	if len( value ) > most:
		raise _refuse( f"{name} has at most {most} entries" )
	return value


def _own( kind: str , block: dict[ str , Any ] ) -> dict[ str , Any ]:
	"""What a block of this type has besides id, type and area."""
	if kind == BANNER:
		return {
			"image": _picture( block , "image" ) , "alt": _text( block , "alt" , ALT_MAX ) , "size": _one_of( block , "size" , SIZES , "medium" ) ,
			"wide": _flag( block , "wide" , True ) , "focus": _one_of( block , "focus" , FOCUSES , "center" ) , "show_title": _flag( block , "show_title" , False ) ,
		}
	if kind == TITLE:
		return {
			"image": _picture( block , "image" ) , "alt": _text( block , "alt" , ALT_MAX ) ,
			"align": _one_of( block , "align" , ALIGNS , "left" ) , "show_description": _flag( block , "show_description" , True ) ,
		}
	if kind == IMAGE:
		return {
			"image": _picture( block , "image" ) , "alt": _text( block , "alt" , ALT_MAX ) , "caption": _text( block , "caption" , CAPTION_MAX ) ,
			"link": _link( block , "link" ) , "size": _one_of( block , "size" , SIZES , "large" ) ,
		}
	if kind == GALLERY:
		pictures = [ { "image": _picture( each , "image" ) , "alt": _text( each , "alt" , ALT_MAX ) } for each in _objects( block , "pictures" , PICTURES_MAX ) ]
		return { "pictures": [ each for each in pictures if each[ "image" ] ] , "columns": _one_of( block , "columns" , ( 2 , 3 , 4 ) , 3 ) }
	if kind == TEXT:
		return { "text": _text( block , "text" , TEXT_MAX ) }
	if kind == POSTS:
		return { "style": _one_of( block , "style" , STYLES , "list" ) }
	return {}


def clean( layout: Any ) -> Layout:
	"""The layout with every value checked and every one left out filled in.
	What a block's type does not have is dropped. Raises a 400 Coded."""
	if not isinstance( layout , dict ):
		raise _refuse( "a layout is an object" )
	look = layout.get( "look" , {} )
	if not isinstance( look , dict ):
		raise _refuse( "look must be an object" )
	blocks: list[ dict[ str , Any ] ] = []
	for block in _objects( layout , "blocks" , BLOCKS_MAX ):
		kind = _one_of( block , "type" , TYPES , "" )
		area = _one_of( block , "area" , AREAS , MAIN )
		if kind == BANNER and area != TOP:
			raise _refuse( "a banner is always in the top area" )
		if kind == POSTS and area != MAIN:
			raise _refuse( "the posts are always in the main area" )
		made = _text( block , "id" , 32 )
		if not _ID.fullmatch( made ):
			raise _refuse( "a block's id is 1-32 letters, digits, dashes and underscores" )
		blocks.append( { "id": made , "type": kind , "area": area , **_own( kind , block ) } )
	if len( { block[ "id" ] for block in blocks } ) != len( blocks ):
		raise _refuse( "two blocks have the same id" )
	kinds = [ block[ "type" ] for block in blocks ]
	for kind in ONCE:
		if kinds.count( kind ) > 1:
			raise _refuse( f"a layout has at most one {kind} block" )
	if POSTS not in kinds:
		raise _refuse( "a layout needs its posts block" )
	if sum( len( block.get( "text" , "" ) ) for block in blocks ) > TEXTS_MAX:
		raise _refuse( f"the text blocks have at most {TEXTS_MAX} characters together" )
	return {
		"look": {
			"accent": _color( look , "accent" ) ,
			"background": _color( look , "background" ) ,
			"backdrop": _picture( look , "backdrop" ) ,
			"font": _one_of( look , "font" , FONTS , "" ) ,
		} ,
		"post_pages": _one_of( layout , "post_pages" , POST_PAGES , LOOK ) ,
		"side": _one_of( layout , "side" , SIDES , "right" ) ,
		"blocks": blocks ,
	}


def with_pictures( layout: Layout , change: Callable[ [ str ] , str ] ) -> Layout:
	"""A copy with each picture's id put through change, which answers "" to
	leave one out. The pictures in a text block's Markdown stay as they are."""
	blocks = []
	for block in layout[ "blocks" ]:
		block = dict( block )
		if block.get( "image" ):
			block[ "image" ] = change( block[ "image" ] )
		if "pictures" in block:
			changed = [ { **each , "image": change( each[ "image" ] ) } for each in block[ "pictures" ] ]
			block[ "pictures" ] = [ each for each in changed if each[ "image" ] ]
		blocks.append( block )
	look = dict( layout[ "look" ] )
	if look[ "backdrop" ]:
		look[ "backdrop" ] = change( look[ "backdrop" ] )
	return { **layout , "look": look , "blocks": blocks }


def picked_images( layout: Layout ) -> list[ str ]:
	"""The pictures chosen for a block or the background, once each."""
	found: dict[ str , None ] = {}

	def note( image: str ) -> str:
		found[ image ] = None
		return image

	with_pictures( layout , note )
	return list( found )


def image_ids( layout: Layout ) -> list[ str ]:
	"""Every picture a layout shows, the ones in its text too."""
	texts = [ image for block in layout[ "blocks" ] for image in post_text.image_ids( block.get( "text" , "" ) ) ]
	return list( dict.fromkeys( [ *picked_images( layout ) , *texts ] ) )


def replace_images( layout: Layout , new_id: Callable[ [ str ] , str ] ) -> Layout:
	"""For a layout copied to another account: it shows the copies."""
	made = with_pictures( layout , new_id )
	for block in made[ "blocks" ]:
		if block[ "type" ] == TEXT:
			block[ "text" ] = post_text.replace_images( block[ "text" ] , { image: new_id( image ) or image for image in post_text.image_ids( block[ "text" ] ) } )
	return made
