"""Asks the editor for what readers may see, over its Unix socket."""
from __future__ import annotations

import http.client
import json
import socket
from typing import Any , Iterator
from urllib.parse import quote , urlencode

TIMEOUT_SECONDS = 5
PIECE = 64 * 1024


class Missing( Exception ):
	"""There is no such thing, or readers may not have it."""


class Away( Exception ):
	"""The editor did not answer: it is restarting, or gone."""


class _Connection( http.client.HTTPConnection ):
	def __init__( self , path: str ) -> None:
		super().__init__( "editor" , timeout=TIMEOUT_SECONDS )
		self.path = path

	def connect( self ) -> None:
		self.sock = socket.socket( socket.AF_UNIX , socket.SOCK_STREAM )
		self.sock.settimeout( self.timeout )
		self.sock.connect( self.path )


class Source:
	"""One per process. Every method blocks: call it from a worker thread."""

	def __init__( self , path: str ) -> None:
		self.path = path

	def _open( self , *parts: str , **query: str ) -> tuple[ _Connection , http.client.HTTPResponse ]:
		target = "/" + "/".join( quote( part , safe="" ) for part in parts )
		query = { name: value for name , value in query.items() if value }
		if query:
			target += "?" + urlencode( query )
		connection = _Connection( self.path )
		try:
			connection.request( "GET" , target )
			response = connection.getresponse()
		except ( OSError , http.client.HTTPException ) as error:
			connection.close()
			raise Away( str( error ) ) from None
		if response.status == 200:
			return connection , response
		connection.close()
		if response.status == 404:
			raise Missing()
		raise Away( f"the editor answered {response.status}" )

	def _read( self , *parts: str , **query: str ) -> tuple[ str , bytes ]:
		connection , response = self._open( *parts , **query )
		try:
			return response.getheader( "content-type" , "" ) , response.read()
		except ( OSError , http.client.HTTPException ) as error:
			raise Away( str( error ) ) from None
		finally:
			connection.close()

	def ask( self , *parts: str , **query: str ) -> dict[ str , Any ]:
		return json.loads( self._read( *parts , **query )[ 1 ] )

	def icon( self ) -> bytes:
		return self._read( "icon" )[ 1 ]

	def picture( self , file_id: str ) -> tuple[ str , str , Iterator[ bytes ] ]:
		"""Its type, its length, and its bytes."""
		connection , response = self._open( "pictures" , file_id )

		def pieces() -> Iterator[ bytes ]:
			try:
				while piece := response.read( PIECE ):
					yield piece
			finally:
				connection.close()

		return response.getheader( "content-type" , "" ) , response.getheader( "content-length" , "" ) , pieces()
