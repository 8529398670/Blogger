"""What the public site may ask for.

The public site (website/) runs in a container of its own, with no database,
keys or settings. The one thing it shares with this app is a Unix socket, and
this is what listens there: a few GET routes that answer JSON, and pictures,
and one POST, which adds to the counts of who read what (app/models/reads.py).
It is a separate app from the editor's, so none of the editor's routes, nor
any way to sign in, exist on it.

Every answer is made from posts.public_index, which holds published public and
unlisted posts and nothing else. An unlisted post comes back only for its exact
link, so whoever runs the site cannot list them either. Private posts, drafts,
deleted posts and ones that never were all answer the same 404.

Which instance it shows depends on the address the visitor asked for, which the
site passes on as host (app/core/sites.py). This is the one place that reads an
instance without a credential.

It runs on a thread with an event loop of its own, so readers never wait for
the editor and the editor's shutdown is not held up by readers.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any , Callable

import uvicorn
from starlette.applications import Starlette
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse , Response , StreamingResponse
from starlette.routing import Route

from app.core import assets , brand , instances , sites
from app.core.config import Config
from app.core.config_live import Holder
from app.core.db import Store
from app.models import blogs , files , images , layouts , post_text , posts , reads , to_iso , utc_now

PAGE_SIZE = 10
FEED_SIZE = 30
# How long an index is kept when nothing in this process changed a post: an
# account can be disabled by a `manage` command, which is another process.
INDEX_SECONDS = 5.0
# Longer than any host name is.
HOST_MAX = 300
# What a reader's browser calls itself: website/static/reads.js makes it.
VISITOR = re.compile( r"[0-9a-f]{32}" )
REPORT_MAX = 2048


# What the site calls the blog with no name (blogs.ROOT) when it asks for it. No
# name can be it.
ROOT = "-"


class Missing( Exception ):
	"""Not there, or not for readers. The answer does not say which."""


def _updated( post: posts.Post ) -> str:
	return max( post.live.updated_at , to_iso( post.published_at ) or "" )  # type: ignore[union-attr]


def _shows( store: Store , image: str , user_id: int ) -> bool:
	"""Deleted since, or never this person's: nothing, not a broken picture."""
	file = files.get_file( store , image )
	return file is not None and not file.deleted and file.state == files.READY and file.user_id == user_id


def _card( store: Store , shelf: posts.Shelf , post: posts.Post ) -> dict[ str , Any ]:
	live = post.live
	assert live is not None
	image = post_text.first_image( live.body )
	if image and not _shows( store , image , post.user_id ):
		image = ""
	return {
		"blog": shelf.blog.name ,
		"blog_title": shelf.blog.title ,
		"author": shelf.author ,
		"link": post.link ,
		"title": live.title ,
		"tags": live.tags ,
		"excerpt": post_text.excerpt( live.body ) ,
		"lead": post_text.lead( live.body ) ,
		"image": image ,
		"published_at": to_iso( post.published_at ) ,
		# A post that waited for its date was written before it went up.
		"updated_at": _updated( post ) ,
	}


def _layout( store: Store , blog: blogs.Blog ) -> layouts.Layout | None:
	"""The published one, without pictures that are gone. Never the draft."""
	if blog.layout_live is None:
		return None
	return layouts.with_pictures( blog.layout_live , lambda image: image if _shows( store , image , blog.user_id ) else "" )


def _blog( store: Store , shelf: posts.Shelf ) -> dict[ str , Any ]:
	tags: dict[ str , list[ Any ] ] = {}
	for post in shelf.listed:
		for tag in post.live.tags:  # type: ignore[union-attr]
			tags.setdefault( tag.lower() , [ tag , 0 ] )[ 1 ] += 1
	return {
		"name": shelf.blog.name ,
		"title": shelf.blog.title ,
		"description": shelf.blog.description ,
		"author": shelf.author ,
		# None for a blog that looks the usual way.
		"layout": _layout( store , shelf.blog ) ,
		"tags": [ { "name": name , "posts": count } for name , count in sorted( tags.values() , key=lambda pair: ( -pair[ 1 ] , pair[ 0 ].lower() ) ) ] ,
	}


# The icon files the site may ask for (app/core/brand.py).
ICONS = ( "icon.svg" , "favicon.ico" , "apple-touch-icon.png" )


class Shop:
	"""The answers. host is the address the visitor asked the site for."""

	def __init__( self , manager: instances.Manager , settings: Holder ) -> None:
		self.manager = manager
		self.settings = settings
		self._lock = threading.Lock()
		# By instance: the generation of posts it was made from, when, and the index.
		self._kept: dict[ str , tuple[ int , float , posts.PublicIndex ] ] = {}
		self.icons = brand.Icons( Path( assets.resolve( settings.get().static_dir , "" ).static_dir ) )

	def scope( self , host: str ) -> str:
		return sites.scope_for( self.manager , self.settings.get().website , host )

	def index( self , scope: str , store: Store ) -> posts.PublicIndex:
		with self._lock:
			generation = blogs.generation()
			made_from , made , index = self._kept.get( scope , ( -1 , 0.0 , posts.PublicIndex() ) )
			until = index.good_until
			if made_from != generation or ( until is not None and until <= utc_now() ) or time.monotonic() - made > INDEX_SECONDS:
				index = posts.public_index( store )
				active = { row.iid for row in self.manager.active() }
				self._kept = { iid: kept for iid , kept in self._kept.items() if iid in active }
				self._kept[ scope ] = ( generation , time.monotonic() , index )
			return index

	def reading( self , host: str , answer: Callable[ [ Store , posts.PublicIndex ] , Any ] ) -> Any:
		scope = self.scope( host )
		if not scope:
			raise Missing()
		try:
			store , release = self.manager.acquire( scope )
		except instances.InstanceError:
			raise Missing() from None
		try:
			return answer( store , self.index( scope , store ) )
		finally:
			release()

	def site( self , host: str ) -> dict[ str , Any ]:
		"""What every page says about the site itself."""
		cfg: Config = self.settings.get()
		scope = self.scope( host )
		about = sites.site_of( self.manager , cfg.website , scope ) if scope else instances.Site( title=cfg.website.title )
		made = brand.from_settings( cfg.project_name , cfg.accent , cfg.initials , cfg.look )
		return {
			"title": about.title ,
			"description": about.description ,
			"url": about.url or cfg.website.public_url ,
			"accent": made.accent ,
		}

	def icon( self , name: str ) -> tuple[ bytes , str ]:
		"""One of the editor's own icon files, and its type."""
		if name not in ICONS:
			raise Missing()
		cfg: Config = self.settings.get()
		made = brand.from_settings( cfg.project_name , cfg.accent , cfg.initials , cfg.look )
		return self.icons.current( made , Path( cfg.app_dir ) )[ "/" + name ]

	def listing( self , store: Store , pairs: list[ tuple[ posts.Shelf , posts.Post ] ] , page: int , size: int ) -> dict[ str , Any ]:
		start = ( page - 1 ) * size
		shown = pairs[ start:start + size ]
		if page > 1 and not shown:
			raise Missing()
		return { "posts": [ _card( store , *pair ) for pair in shown ] , "page": page , "more": start + size < len( pairs ) }

	def home( self , host: str , page: int , size: int ) -> dict[ str , Any ]:
		"""Every blog's posts, or the blog that has no name of its own."""
		def answer( store: Store , index: posts.PublicIndex ) -> dict[ str , Any ]:
			if blogs.ROOT in index.shelves:
				return self.blog_of( store , index , blogs.ROOT , "" , page , size )
			return self.listing( store , index.listed , page , size )

		try:
			return self.reading( host , answer )
		except Missing:
			if page > 1:
				raise
			return { "posts": [] , "page": 1 , "more": False }

	@staticmethod
	def shelf( index: posts.PublicIndex , name: str ) -> posts.Shelf:
		found = index.shelves.get( name )
		if found is None:
			raise Missing()
		return found

	def blog( self , host: str , name: str , tag: str , page: int , size: int ) -> dict[ str , Any ]:
		return self.reading( host , lambda store , index: self.blog_of( store , index , name , tag , page , size ) )

	def blog_of( self , store: Store , index: posts.PublicIndex , name: str , tag: str , page: int , size: int ) -> dict[ str , Any ]:
		if name in index.moved:
			return { "moved": { "blog": index.moved[ name ] } }
		shelf = self.shelf( index , name )
		shown = [ post for post in shelf.listed if not tag or tag.lower() in ( each.lower() for each in post.live.tags ) ]  # type: ignore[union-attr]
		if tag and not shown:
			raise Missing()
		views = reads.views( store , shelf.blog.user_id ) if shelf.blog.show_views else None
		return { "blog": { **_blog( store , shelf ) , "views": views } , "tag": tag , **self.listing( store , [ ( shelf , post ) for post in shown ] , page , size ) }

	def post( self , host: str , name: str , link: str ) -> dict[ str , Any ]:
		def answer( store: Store , index: posts.PublicIndex ) -> dict[ str , Any ]:
			target = index.moved.get( name , name )
			shelf = self.shelf( index , target )
			post = shelf.by_link.get( link )
			if post is None:
				if link in shelf.moved:
					return { "moved": { "blog": target , "link": shelf.moved[ link ] } }
				raise Missing()
			if target != name:
				return { "moved": { "blog": target , "link": link } }
			# None, not a number the page is told not to show.
			views = reads.views( store , post.user_id , post.id ) if post.views_shown( shelf.blog ) else None
			return {
				"blog": _blog( store , shelf ) ,
				"post": { **_card( store , shelf , post ) , "body": post.live.body , "listed": post.listed , "views": views } ,  # type: ignore[union-attr]
				"signed": self.signed( index , post ) ,
				"around": self.around( shelf , post ) ,
			}

		return self.reading( host , answer )

	def read( self , host: str , report: Any ) -> dict[ str , Any ]:
		"""What a reader's browser says it is doing. blog and link name a page
		the way its address does, both empty for the home page, and only one
		readers may open is counted."""
		if not isinstance( report , dict ):
			raise Missing()
		name , link , visitor , seconds = ( report.get( key ) for key in ( "blog" , "link" , "visitor" , "seconds" ) )
		if not isinstance( name , str ) or not isinstance( link , str ) or not isinstance( visitor , str ) or type( seconds ) is not int:
			raise Missing()
		if not VISITOR.fullmatch( visitor ) or ( link and not name ):
			raise Missing()

		def answer( store: Store , index: posts.PublicIndex ) -> dict[ str , Any ]:
			user_id , post_id = reads.HOME , ""
			if name:
				named = blogs.ROOT if name == ROOT else name
				shelf = self.shelf( index , index.moved.get( named , named ) )
				user_id = shelf.blog.user_id
				if link:
					post = shelf.by_link.get( link ) or shelf.by_link.get( shelf.moved.get( link , "" ) )
					if post is None:
						raise Missing()
					post_id = post.id
			reads.record( store , user_id , post_id , visitor , seconds )
			return {}

		return self.reading( host , answer )

	@staticmethod
	def signed( index: posts.PublicIndex , post: posts.Post ) -> dict[ str , str ] | None:
		"""A post's signature, what it is of, and the key it is by."""
		live = post.live
		key = index.keys.get( live.signed_by , "" ) if live is not None and live.signature else ""
		if live is None or not key:
			return None
		return { "fingerprint": live.signed_by , "signature": live.signature , "public_key": key , "text": post_text.signed_text( live.title , live.tags , live.body ) }

	def key( self , host: str , name: str , fingerprint: str ) -> dict[ str , Any ]:
		"""The public key a blog signs with now, or the one asked for, if a
		post readers may open is signed with it."""
		def answer( _store: Store , index: posts.PublicIndex ) -> dict[ str , Any ]:
			if name in index.moved:
				return { "moved": { "blog": index.moved[ name ] } }
			shelf = self.shelf( index , name )
			current = index.current_key.get( name , "" )
			wanted = fingerprint or current
			used = { post.live.signed_by for post in shelf.by_link.values() }  # type: ignore[union-attr]
			if not wanted or wanted not in { current , *used } or wanted not in index.keys:
				raise Missing()
			return { "fingerprint": wanted , "public_key": index.keys[ wanted ] }

		return self.reading( host , answer )

	@staticmethod
	def around( shelf: posts.Shelf , post: posts.Post ) -> dict[ str , Any ]:
		"""The public posts before and after a public one."""
		if not post.listed:
			return { "newer": None , "older": None }
		at = next( place for place , each in enumerate( shelf.listed ) if each.id == post.id )

		def named( place: int ) -> dict[ str , str ] | None:
			if not 0 <= place < len( shelf.listed ):
				return None
			other = shelf.listed[ place ]
			return { "link": other.link , "title": other.live.title }  # type: ignore[union-attr]

		return { "newer": named( at - 1 ) , "older": named( at + 1 ) }

	def sitemap( self , host: str ) -> dict[ str , Any ]:
		def answer( _store: Store , index: posts.PublicIndex ) -> dict[ str , Any ]:
			return {
				"blogs": [ shelf.blog.name for shelf in index.shelves.values() if shelf.listed ] ,
				"posts": [ { "blog": shelf.blog.name , "link": post.link , "updated_at": _updated( post ) } for shelf , post in index.listed ] ,
			}

		try:
			return self.reading( host , answer )
		except Missing:
			return { "blogs": [] , "posts": [] }

	def picture( self , host: str , file_id: str ) -> tuple[ str , int , Any , Callable[ [] , None ] ]:
		"""Type, size and bytes of a picture in a post readers may open, or in a
		published layout. The
		database is held until the last byte is sent: call the release."""
		scope = self.scope( host )
		if not scope:
			raise Missing()
		try:
			store , release = self.manager.acquire( scope )
		except instances.InstanceError:
			raise Missing() from None
		try:
			owners = self.index( scope , store ).images.get( file_id )
			file = files.get_file( store , file_id ) if owners else None
			if file is None or file.user_id not in ( owners or () ):
				raise Missing()
			opened = images.open_picture( store , file )
			if opened is None:
				raise Missing()
		except BaseException:
			release()
			raise
		return opened[ 0 ] , file.size , opened[ 1 ] , release


def _page( request: Request ) -> int:
	raw = request.query_params.get( "page" , "1" )
	if not ( raw.isascii() and raw.isdigit() ) or not 1 <= len( raw ) <= 6 or int( raw ) < 1:
		raise Missing()
	return int( raw )


def _name( request: Request ) -> str:
	name = request.path_params[ "name" ]
	return blogs.ROOT if name == ROOT else name


def _size( request: Request ) -> int:
	return FEED_SIZE if request.query_params.get( "feed" ) == "1" else PAGE_SIZE


def _host( request: Request ) -> str:
	return request.query_params.get( "host" , "" )[ :HOST_MAX ]


def build( manager: instances.Manager , settings: Holder ) -> Starlette:
	shop = Shop( manager , settings )

	async def answer( request: Request , fn: Callable[ ... , Any ] , *args: Any ) -> Response:
		body = await run_in_threadpool( fn , _host( request ) , *args )
		return JSONResponse( { "site": await run_in_threadpool( shop.site , _host( request ) ) , **body } )

	async def health( _request: Request ) -> Response:
		return JSONResponse( { "ok": True } )

	async def icon( request: Request ) -> Response:
		body , kind = await run_in_threadpool( shop.icon , request.path_params[ "name" ] )
		return Response( body , media_type=kind )

	async def site( request: Request ) -> Response:
		return await answer( request , lambda _host: {} )

	async def home( request: Request ) -> Response:
		return await answer( request , shop.home , _page( request ) , _size( request ) )

	async def blog( request: Request ) -> Response:
		return await answer( request , shop.blog , _name( request ) , request.query_params.get( "tag" , "" ) , _page( request ) , _size( request ) )

	async def post( request: Request ) -> Response:
		return await answer( request , shop.post , _name( request ) , request.path_params[ "link" ] )

	async def key( request: Request ) -> Response:
		return await answer( request , shop.key , _name( request ) , request.query_params.get( "fingerprint" , "" ).upper() )

	async def read( request: Request ) -> Response:
		try:
			length = int( request.headers.get( "content-length" , "" ) )
			if not 0 <= length <= REPORT_MAX:
				raise Missing()
			report = json.loads( await request.body() )
		except ( ValueError , RecursionError ):
			raise Missing() from None
		await run_in_threadpool( shop.read , _host( request ) , report )
		return JSONResponse( { "ok": True } )

	async def sitemap( request: Request ) -> Response:
		return await answer( request , shop.sitemap )

	async def picture( request: Request ) -> Response:
		kind , size , pieces , release = await run_in_threadpool( shop.picture , _host( request ) , request.path_params[ "file_id" ] )
		return StreamingResponse( pieces , media_type=kind , headers={ "content-length": str( size ) } , background=BackgroundTask( release ) )

	async def missing( _request: Request , _error: Exception ) -> Response:
		return JSONResponse( { "error": "not found" } , status_code=404 )

	return Starlette(
		routes=[
			Route( "/health" , health ) ,
			Route( "/icons/{name}" , icon ) ,
			Route( "/site" , site ) ,
			Route( "/home" , home ) ,
			Route( "/sitemap" , sitemap ) ,
			Route( "/blogs/{name}" , blog ) ,
			Route( "/blogs/{name}/{link}" , post ) ,
			Route( "/keys/{name}" , key ) ,
			Route( "/reads" , read , methods=[ "POST" ] ) ,
			Route( "/pictures/{file_id}" , picture ) ,
		] ,
		exception_handlers={ Missing: missing , 404: missing } ,
	)


class PublicSocket:
	"""The listener: start and stop with the server."""

	def __init__( self , manager: instances.Manager , settings: Holder ) -> None:
		self.path = settings.boot().website.socket
		self.server = uvicorn.Server(
			uvicorn.Config(
				build( manager , settings ) ,
				uds=str( self.path ) ,
				lifespan="off" ,
				access_log=False ,
				log_level="warning" ,
				server_header=False ,
				proxy_headers=False ,
				timeout_graceful_shutdown=3 ,
			)
		)
		# uvicorn takes over the process's signals only on the main thread.
		self.thread = threading.Thread( target=self._run , name="public-socket" , daemon=True )

	def _run( self ) -> None:
		try:
			self.server.run()
		except ( Exception , SystemExit ) as error:  # noqa: BLE001 -- the editor goes on without it
			print( f"[website] the public site's socket stopped: {error}" , flush=True )

	def start( self ) -> None:
		# Left by a server that was killed: a new one cannot listen over it.
		if self.path.is_socket():
			os.unlink( self.path )
		self.thread.start()
		print( f"[website] the public site reads from {self.path}" , flush=True )

	def stop( self ) -> None:
		self.server.should_exit = True
		self.thread.join( timeout=5 )
