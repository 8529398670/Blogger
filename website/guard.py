"""The headers on every reply, and how many requests one address may make."""
from __future__ import annotations

import ipaddress
import time

from starlette.datastructures import Headers , MutableHeaders
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp , Message , Receive , Scope , Send

HEADERS = {
	"content-security-policy": "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self' data:; connect-src 'self'; "
	"base-uri 'none'; form-action 'none'; frame-ancestors 'none'" ,
	"x-content-type-options": "nosniff" ,
	"x-frame-options": "DENY" ,
	# Only the site's name goes to other sites: an unlisted post's address is
	# the only thing keeping it unlisted.
	"referrer-policy": "strict-origin" ,
	"cross-origin-opener-policy": "same-origin" ,
	"permissions-policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=()" ,
	# A post taken down is gone from the next look, in any cache.
	"cache-control": "private, no-cache" ,
}

WINDOW_SECONDS = 60
REQUESTS = 600
# Reports of reading (static/reads.js), which are written down: a tab sends four.
REPORTS = 120
ADDRESSES_MAX = 20000


class Counter:
	"""How many requests each address made this minute."""

	def __init__( self , most: int ) -> None:
		self.most = most
		self.started = time.monotonic()
		self.counts: dict[ str , int ] = {}

	def over( self , scope: Scope ) -> bool:
		now = time.monotonic()
		if now - self.started > WINDOW_SECONDS or len( self.counts ) > ADDRESSES_MAX:
			self.started , self.counts = now , {}
		key = visitor( scope )
		self.counts[ key ] = self.counts.get( key , 0 ) + 1
		return self.counts[ key ] > self.most


class Guard:
	def __init__( self , app: ASGIApp ) -> None:
		self.app = app
		self.counter = Counter( REQUESTS )

	async def __call__( self , scope: Scope , receive: Receive , send: Send ) -> None:
		if scope[ "type" ] != "http":
			await self.app( scope , receive , send )
			return

		async def send_guarded( message: Message ) -> None:
			if message[ "type" ] == "http.response.start":
				headers = MutableHeaders( scope=message )
				for name , value in HEADERS.items():
					headers.setdefault( name , value )
			await send( message )

		if scope[ "path" ] != "/health" and self.counter.over( scope ):
			await PlainTextResponse( "Too many requests.\n" , 429 , { "retry-after": str( WINDOW_SECONDS ) } )( scope , receive , send_guarded )
			return
		await self.app( scope , receive , send_guarded )


def visitor( scope: Scope ) -> str:
	"""Whose request it is, an IPv6 address by its /64. The port is published
	on 127.0.0.1 alone (docker/run_site.sh), so what reaches it is this
	machine's own tunnel, and the header is the tunnel's word."""
	client = scope.get( "client" )
	raw = Headers( scope=scope ).get( "cf-connecting-ip" ) or ( client[ 0 ] if client else "" )
	try:
		address = ipaddress.ip_address( raw.strip() )
	except ValueError:
		return client[ 0 ] if client else ""
	if isinstance( address , ipaddress.IPv6Address ):
		return str( ipaddress.IPv6Network( ( address , 64 ) , strict=False ) )
	return str( address )
