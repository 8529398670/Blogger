"""The routes. Each asks the editor and answers with a page: nothing is kept
here but each site's own name, for the page shown while the editor restarts."""
from __future__ import annotations

import hashlib
import json
import mimetypes
import re
from pathlib import Path
from typing import Any , Callable

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.convertors import Convertor , register_url_convertor
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import HTMLResponse , PlainTextResponse , RedirectResponse , Response , StreamingResponse
from starlette.routing import Route

from website import feeds
from website.guard import REPORTS , Counter , Guard
from website.pages import ROOT , Pages , blog_home , blog_path , tag_path
from website.source import Away , Missing , Source


class SignedFile( Convertor[ str ] ):
	"""<link>.txt or <link>.asc: a post's own link has no dot in it."""

	regex = r"[A-Za-z0-9_-]+\.(?:txt|asc)"

	def convert( self , value: str ) -> str:
		return value

	def to_string( self , value: str ) -> str:
		return value


register_url_convertor( "signed_file" , SignedFile() )

# Crawlers that run a page's scripts and say who they are.
BOTS = re.compile( r"(?<!cu)bot\b|crawl|spider|slurp|headless|lighthouse|preview|facebookexternalhit|monitor" , re.IGNORECASE )
REPORT_MAX = 1024
# Longer than any host name is.
HOST_MAX = 300
# How many addresses' names are kept: anyone can make one up.
KNOWN_MAX = 100

NOINDEX = { "x-robots-tag": "noindex, nofollow" }


def static_files( root: Path ) -> dict[ str , Path ]:
	"""Everything served under /static/. The renderer, the stylesheets and
	KaTeX are the editor's own copies, so a page looks the same in both."""
	own = root / "website" / "static"
	shared = root / "static"
	files = { path.name: path for path in own.iterdir() if path.is_file() }
	files[ "md.js" ] = shared / "js" / "md.js"
	files[ "post.css" ] = shared / "css" / "post.css"
	files[ "site.css" ] = shared / "css" / "site.css"
	katex = shared / "vendor" / "katex"
	for path in katex.rglob( "*" ):
		if path.is_file():
			files[ "vendor/katex/" + path.relative_to( katex ).as_posix() ] = path
	files[ "vendor/openpgp.min.js" ] = shared / "vendor" / "openpgp" / "openpgp.min.js"
	return files


def build( root: Path , source: Source ) -> Starlette:
	paths = static_files( root )
	pages = Pages( root , paths )
	files = { name: path.read_bytes() for name , path in paths.items() }
	tags = { name: '"' + hashlib.sha256( body ).hexdigest()[ :20 ] + '"' for name , body in files.items() }
	mimetypes.add_type( "font/woff2" , ".woff2" )
	reports = Counter( REPORTS )
	# By the address asked for: one site's name is never shown at another's.
	known: dict[ str , dict[ str , Any ] ] = {}

	def host_of( request: Request ) -> str:
		return request.headers.get( "host" , "" )[ :HOST_MAX ].lower()

	def known_of( request: Request ) -> dict[ str , Any ]:
		return known.get( host_of( request ) , { "title": "" , "url": "" , "accent": "" } )

	async def ask( request: Request , *parts: str , **query: str ) -> dict[ str , Any ]:
		host = host_of( request )
		found = await run_in_threadpool( lambda: source.ask( *parts , host=host , **query ) )
		if len( known ) >= KNOWN_MAX and host not in known:
			known.clear()
		known[ host ] = found[ "site" ]
		return found

	def page_of( request: Request ) -> str:
		return request.query_params.get( "page" , "" )[ :8 ]

	def name_of( request: Request ) -> str:
		name = request.path_params.get( "name" )
		if name == ROOT:
			raise Missing()
		return name or ROOT

	async def home( request: Request ) -> Response:
		found = await ask( request , "home" , page=page_of( request ) )
		return HTMLResponse( pages.blog( found ) if "blog" in found else pages.home( found ) )

	async def blog( request: Request ) -> Response:
		name , tag = name_of( request ) , request.path_params.get( "tag" , "" )
		found = await ask( request , "blogs" , name , tag=tag , page=page_of( request ) )
		if "moved" in found:
			moved = found[ "moved" ][ "blog" ]
			return RedirectResponse( tag_path( moved , tag ) if tag else blog_home( moved ) , 301 )
		return HTMLResponse( pages.blog( found ) )

	async def blog_or_post( request: Request ) -> Response:
		"""A blog, or a post on the blog that has no name. No two share one
		(app/models/blogs.py)."""
		try:
			return await blog( request )
		except Missing:
			request.path_params[ "link" ] = request.path_params.pop( "name" )
			return await post( request )

	async def post( request: Request ) -> Response:
		found = await ask( request , "blogs" , name_of( request ) , request.path_params[ "link" ] )
		if "moved" in found:
			return RedirectResponse( f"{blog_path( found[ 'moved' ][ 'blog' ] )}/{found[ 'moved' ][ 'link' ]}" , 301 )
		return HTMLResponse( pages.post( found ) , headers=None if found[ "post" ][ "listed" ] else NOINDEX )

	async def signed_file( request: Request ) -> Response:
		"""The words a signature is of, or the signature, as files gpg takes."""
		name , ( link , _ , kind ) = name_of( request ) , request.path_params[ "file" ].rpartition( "." )
		found = await ask( request , "blogs" , name , link )
		if "moved" in found:
			return RedirectResponse( f"{blog_path( found[ 'moved' ][ 'blog' ] )}/{found[ 'moved' ][ 'link' ]}.{kind}" , 301 )
		if found[ "signed" ] is None:
			raise Missing()
		headers = {} if found[ "post" ][ "listed" ] else dict( NOINDEX )
		if kind == "txt":
			return PlainTextResponse( found[ "signed" ][ "text" ] , headers=headers )
		return Response( found[ "signed" ][ "signature" ] + "\n" , media_type="application/pgp-signature" , headers={ **headers , "content-disposition": f'attachment; filename="{link}.asc"' } )

	async def blog_key( request: Request ) -> Response:
		found = await ask( request , "keys" , name_of( request ) , fingerprint=request.query_params.get( "fingerprint" , "" )[ :64 ] )
		if "moved" in found:
			return RedirectResponse( blog_path( found[ "moved" ][ "blog" ] ) + "/key.asc" , 301 )
		return Response( found[ "public_key" ] + "\n" , media_type="application/pgp-keys" , headers={ "content-disposition": f'attachment; filename="{found[ "fingerprint" ]}.asc"' } )

	def feed( title: str , description: str , home: str , found: dict[ str , Any ] ) -> Response:
		site = found[ "site" ][ "url" ]
		own = f"{site}{home.rstrip( '/' )}/feed.xml"
		return Response( feeds.rss( title , description , site + home , own , site , found[ "posts" ] ) , media_type="application/rss+xml" )

	def feed_of( found: dict[ str , Any ] ) -> Response:
		about = found[ "blog" ]
		return feed( about[ "title" ] or about[ "author" ] , about[ "description" ] , blog_home( about[ "name" ] ) , found )

	async def site_feed( request: Request ) -> Response:
		found = await ask( request , "home" , feed="1" )
		if "blog" in found:
			return feed_of( found )
		return feed( found[ "site" ][ "title" ] , found[ "site" ][ "description" ] , "/" , found )

	async def blog_feed( request: Request ) -> Response:
		found = await ask( request , "blogs" , request.path_params[ "name" ] , feed="1" )
		if "moved" in found:
			return RedirectResponse( blog_path( found[ "moved" ][ "blog" ] ) + "/feed.xml" , 301 )
		return feed_of( found )

	async def sitemap( request: Request ) -> Response:
		found = await ask( request , "sitemap" )
		return Response( feeds.sitemap( found[ "site" ][ "url" ] , found[ "blogs" ] , found[ "posts" ] ) , media_type="application/xml" )

	async def robots( request: Request ) -> Response:
		return PlainTextResponse( feeds.robots( ( await ask( request , "site" ) )[ "site" ][ "url" ] ) )

	async def icon( request: Request ) -> Response:
		kind , body = await run_in_threadpool( source.icon , request.url.path[ 1: ] )
		return Response( body , media_type=kind , headers={ "cache-control": "private, max-age=3600" } )

	async def media( request: Request ) -> Response:
		kind , length , pieces = await run_in_threadpool( source.picture , request.path_params[ "file_id" ] , host_of( request ) )
		headers = { "cache-control": "private, max-age=600" , "content-length": length }
		return StreamingResponse( pieces , media_type=kind , headers=headers )

	async def static( request: Request ) -> Response:
		name = request.path_params[ "path" ]
		body = files.get( name )
		if body is None:
			raise Missing()
		# Named by build in every page, so a copy can be kept.
		headers = { "etag": tags[ name ] , "cache-control": "public, max-age=604800" if request.query_params.get( "v" ) == pages.build or name.endswith( ".woff2" ) else "no-cache" }
		if request.headers.get( "if-none-match" ) == tags[ name ]:
			return Response( status_code=304 , headers=headers )
		return Response( body , media_type=mimetypes.guess_type( name )[ 0 ] or "application/octet-stream" , headers=headers )

	async def reads( request: Request ) -> Response:
		"""What static/reads.js reports. It is told the same whether or not it
		counted."""
		done = Response( status_code=204 )
		headers = request.headers
		length = headers.get( "content-length" , "" )
		if not ( length.isascii() and length.isdigit() ) or int( length[ :8 ] ) > REPORT_MAX or len( length ) > 8:
			return Response( status_code=413 )
		if headers.get( "sec-fetch-site" , "same-origin" ) != "same-origin" or BOTS.search( headers.get( "user-agent" , "bot" ) ) or reports.over( request.scope ):
			return done
		try:
			report = json.loads( await request.body() )
			wanted = { key: report[ key ] for key in ( "blog" , "link" , "visitor" , "seconds" ) }
			await run_in_threadpool( source.tell , wanted , host_of( request ) )
		except ( ValueError , RecursionError , KeyError , TypeError , Missing , Away ):
			pass
		return done

	async def visits( request: Request ) -> Response:
		return HTMLResponse( pages.visits( ( await ask( request , "site" ) )[ "site" ] ) , headers=NOINDEX )

	async def health( _request: Request ) -> Response:
		return PlainTextResponse( "ok\n" )

	async def missing( request: Request , _error: Exception ) -> Response:
		return HTMLResponse( pages.message( known_of( request ) , "missing_title" , "missing" ) , 404 , headers=NOINDEX )

	async def away( request: Request , error: Exception ) -> Response:
		print( f"[website] the editor is not answering: {error}" , flush=True )
		return HTMLResponse( pages.message( known_of( request ) , "away_title" , "away" , refresh=True ) , 503 , headers={ **NOINDEX , "retry-after": "15" } )

	# "settings" is a name no blog can have (app/models/blogs.py).
	table: list[ tuple[ str , Callable[ ... , Any ] ] ] = [
		( "/" , home ) ,
		( "/health" , health ) ,
		( "/feed.xml" , site_feed ) ,
		( "/sitemap.xml" , sitemap ) ,
		( "/robots.txt" , robots ) ,
		( "/icon.svg" , icon ) ,
		( "/favicon.ico" , icon ) ,
		( "/apple-touch-icon.png" , icon ) ,
		( "/media/{file_id}" , media ) ,
		( "/static/{path:path}" , static ) ,
		( "/settings/visits" , visits ) ,
		# The blog with no name, whose posts are at /<link>.
		( "/tag/{tag}" , blog ) ,
		( "/key.asc" , blog_key ) ,
		( "/{file:signed_file}" , signed_file ) ,
		( "/{name}" , blog_or_post ) ,
		( "/{name}/feed.xml" , blog_feed ) ,
		( "/{name}/tag/{tag}" , blog ) ,
		( "/{name}/key.asc" , blog_key ) ,
		( "/{name}/{file:signed_file}" , signed_file ) ,
		( "/{name}/{link}" , post ) ,
	]
	app = Starlette(
		routes=[ Route( "/settings/reads" , reads , methods=[ "POST" ] ) , *( Route( path , endpoint ) for path , endpoint in table ) ] ,
		middleware=[ Middleware( Guard ) ] ,
		exception_handlers={ Missing: missing , 404: missing , Away: away } ,
	)
	# A redirect it made up would be to whatever Host the visitor sent.
	app.router.redirect_slashes = False
	return app
