"""The icon files, the manifest and /js/brand.js (app/core/brand.py). Each
is made on first ask and kept until a setting or an icon.png changes.
Go's twin is server/brand/handler.go."""
from __future__ import annotations

from pathlib import Path

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from app.core import brand
from app.core.static_files import etag , etag_matches

# What routes() serves. Every page's <head> links them.
PATHS = (
	"/favicon.ico" , "/icon.svg" , "/icon-192.png" , "/icon-512.png" ,
	"/apple-touch-icon.png" , "/site.webmanifest" , "/js/brand.js" ,
)


class Endpoint:
	def __init__( self , static_dir: Path ) -> None:
		self.icons = brand.Icons( static_dir )

	async def endpoint( self , request: Request ) -> Response:
		"""Answered like a text asset (app/core/static_files.py): the browser
		keeps a copy but asks every load, so a new color or logo shows on the
		next page view rather than when a week-long cache runs out."""
		cfg = request.app.state.settings.get()
		made = brand.from_settings( cfg.project_name , cfg.accent , cfg.initials , cfg.look )
		files = await run_in_threadpool( self.icons.current , made , Path( cfg.app_dir ) )
		body , kind = files[ request.url.path ]
		tag = etag( body )
		headers = { "cache-control": "private, no-cache" , "etag": tag }
		if etag_matches( request.headers.get( "if-none-match" , "" ) , tag ):
			return Response( status_code=304 , headers=headers )
		return Response( body , media_type=kind , headers=headers )


def routes( static_dir: Path ) -> list[ Route ]:
	"""The routes. They go before the static catch-all."""
	icons = Endpoint( static_dir )
	return [ Route( path , icons.endpoint , methods=[ "GET" ] ) for path in PATHS ]
