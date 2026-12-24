"""What the server reads out of a post's Markdown: links made from titles,
the plain text for a feed or a link preview, and which images it shows.
Drawing a post is the browser's job (static/js/md.js); nothing here makes HTML.
"""
from __future__ import annotations

import re
import unicodedata

from app.core import encryption

LINK_MAX = 120
LINK = re.compile( r"[A-Za-z0-9_-]{1,120}" )
EXCERPT_MAX = 280
# The first paragraph is shown as it is written, formulas and all, up to this.
LEAD_MAX = 700

# Where a post's Markdown points at an uploaded image: /media/<file id>.
MEDIA = re.compile( r"/media/([A-Za-z0-9_-]{8,64})" )

_FENCE = re.compile( r"^(`{3,}|~{3,}).*?(?:^\1[ \t]*$|\Z)" , re.MULTILINE | re.DOTALL )
_DISPLAY_MATH = re.compile( r"\$\$.*?\$\$" , re.DOTALL )
_IMAGE = re.compile( r"!\[([^\]\n]*)\]\([^)\n]*\)" )
_LINK = re.compile( r"\[([^\]\n]*)\]\([^)\n]*\)" )
_BLOCK_START = re.compile( r"^[ \t]*(?:#{1,6}[ \t]+|>[ \t]?|[-*+][ \t]+(?:\[[ xX]\][ \t]+)?|\d+[.)][ \t]+)" , re.MULTILINE )
_RULE = re.compile( r"^[ \t]*(?:[-*_][ \t]*){3,}$" , re.MULTILINE )
_TABLE_LINE = re.compile( r"^[ \t]*\|.*$" , re.MULTILINE )
_MARKS = re.compile( r"(\*\*|__|~~|==|`|(?<!\\)\*|(?<![A-Za-z0-9\\])_|_(?![A-Za-z0-9]))" )
_ESCAPE = re.compile( r"\\([\\`*_{}\[\]()#+\-.!~=<>|$])" )


def slug_from( text: str , limit: int = 80 ) -> str:
	"""A title as a link: lowercase letters, digits and dashes. Empty when it
	has none of those (a title in another script)."""
	plain = unicodedata.normalize( "NFKD" , text ).encode( "ascii" , "ignore" ).decode( "ascii" ).lower()
	slug = re.sub( r"[^a-z0-9]+" , "-" , plain.replace( "'" , "" ) ).strip( "-" )
	if len( slug ) > limit:
		cut = slug[ :limit + 1 ].rpartition( "-" )[ 0 ]
		slug = ( cut or slug[ :limit ] ).strip( "-" )
	return slug


def random_link() -> str:
	"""96 random bits: not something anyone finds by trying."""
	return encryption.url_token( 12 )


def image_ids( markdown: str ) -> list[ str ]:
	"""The uploaded images a post mentions, once each, in order."""
	return list( dict.fromkeys( MEDIA.findall( markdown ) ) )


def replace_images( markdown: str , new_id: dict[ str , str ] ) -> str:
	"""The Markdown with each image pointed at its copy, for a post copied to
	another account. One with no copy keeps its old address, and shows as
	missing there."""
	return MEDIA.sub( lambda found: "/media/" + new_id.get( found.group( 1 ) , found.group( 1 ) ) , markdown )


def first_image( markdown: str ) -> str:
	found = re.search( r"!\[[^\]\n]*\]\(\s*/media/([A-Za-z0-9_-]{8,64})" , _FENCE.sub( "" , markdown ) )
	return found.group( 1 ) if found else ""


def plain_text( markdown: str ) -> str:
	"""Roughly what a reader would read aloud: for a meta description or a
	feed, never for showing the post itself."""
	text = _FENCE.sub( " " , markdown )
	text = _DISPLAY_MATH.sub( " " , text )
	text = _IMAGE.sub( " " , text )
	text = _LINK.sub( r"\1" , text )
	text = _RULE.sub( " " , text )
	text = _TABLE_LINE.sub( " " , text )
	text = _BLOCK_START.sub( "" , text )
	text = _MARKS.sub( "" , text )
	text = _ESCAPE.sub( r"\1" , text )
	return re.sub( r"\s+" , " " , text ).strip()


def excerpt( markdown: str ) -> str:
	text = plain_text( markdown )
	if len( text ) <= EXCERPT_MAX:
		return text
	return text[ :EXCERPT_MAX ].rpartition( " " )[ 0 ].rstrip( ",;:-" ) + "…"


def lead( markdown: str ) -> str:
	"""The first paragraph of prose, as Markdown, for a list of posts. Empty
	when it is too long to show whole: cutting could land inside a formula."""
	text = _DISPLAY_MATH.sub( "\n\n" , _FENCE.sub( "\n\n" , markdown ) )
	for block in re.split( r"\n[ \t]*\n" , text ):
		block = _IMAGE.sub( "" , block ).strip()
		if not block or block.startswith( "|" ) or _BLOCK_START.match( block ) or _RULE.fullmatch( block ):
			continue
		return block if len( block ) <= LEAD_MAX else ""
	return ""


def clean_tag( tag: str ) -> str:
	return re.sub( r"\s+" , " " , tag.replace( "/" , " " ).replace( "," , " " ) ).strip().lstrip( "#" ).strip()


def signed_text( title: str , tags: list[ str ] , body: str ) -> str:
	"""What a post's PGP signature is of, as UTF-8. This is the only place that
	says so: the editor signs what GET /api/posts/{post_id}/signing-text
	answers, and the public site serves the same words as a file. Changing it
	breaks every signature there is."""
	return f"Title: {title}\nTags: {', '.join( tags )}\n\n{body}\n"
