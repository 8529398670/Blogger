"""RSS, the sitemap and robots.txt. Public posts only: an unlisted one never
gets this far, since the editor leaves it out of every list."""
from __future__ import annotations

import re
from datetime import datetime
from email.utils import format_datetime
from typing import Any
from urllib.parse import quote
from xml.sax.saxutils import escape , quoteattr

from website.pages import blog_path

# What XML 1.0 has no way to write.
_UNWRITABLE = re.compile( "[^\t\n\r\u0020-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]" )


def text( value: str ) -> str:
	return escape( _UNWRITABLE.sub( "" , value ) )


def post_url( site: str , post: dict[ str , Any ] ) -> str:
	return f"{site}{blog_path( post[ 'blog' ] )}/{quote( post[ 'link' ] , safe='' )}"


def rss( title: str , description: str , home: str , own: str , site: str , posts: list[ dict[ str , Any ] ] ) -> str:
	items = []
	for post in posts:
		url = text( post_url( site , post ) )
		tags = "".join( f"<category>{text( tag )}</category>" for tag in post[ "tags" ] )
		items.append(
			f"<item><title>{text( post[ 'title' ] or post[ 'excerpt' ][ :80 ] )}</title><link>{url}</link><guid>{url}</guid>"
			f"<pubDate>{format_datetime( datetime.fromisoformat( post[ 'published_at' ] ) )}</pubDate>"
			f"<dc:creator>{text( post[ 'author' ] )}</dc:creator>{tags}<description>{text( post[ 'excerpt' ] )}</description></item>"
		)
	return (
		'<?xml version="1.0" encoding="UTF-8"?>\n'
		'<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom" xmlns:dc="http://purl.org/dc/elements/1.1/"><channel>'
		f"<title>{text( title )}</title><link>{text( home )}</link><description>{text( description or title )}</description>"
		f"<atom:link href={quoteattr( own )} rel=\"self\" type=\"application/rss+xml\"/>{''.join( items )}</channel></rss>\n"
	)


def sitemap( site: str , blogs: list[ str ] , posts: list[ dict[ str , Any ] ] ) -> str:
	urls = [ f"<url><loc>{text( site )}/</loc></url>" ]
	urls += [ f"<url><loc>{text( site )}{blog_path( name )}</loc></url>" for name in blogs if name ]
	urls += [ f"<url><loc>{text( post_url( site , post ) )}</loc><lastmod>{text( post[ 'updated_at' ] )}</lastmod></url>" for post in posts ]
	return f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{"".join( urls[ :50000 ] )}</urlset>\n'


def robots( site: str ) -> str:
	return f"User-agent: *\nAllow: /\nSitemap: {site}/sitemap.xml\n"
