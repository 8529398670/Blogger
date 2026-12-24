"""Asks the editor for what readers may see, over its Unix socket, and tells it
what was read."""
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
	"""One per process. Every method blocks: call it from a worker thread.
	host is the address the visitor asked for, by which the editor knows whose
	site to answer with (app/core/sites.py)."""

	def __init__( self , path: str ) -> None:
		self.path = path

	def _open( self , *parts: str , told: bytes | None = None , **query: str ) -> tuple[ _Connection , http.client.HTTPResponse ]:
		target = "/" + "/".join( quote( part , safe="" ) for part in parts )
		query = { name: value for name , value in query.items() if value }
		if query:
			target += "?" + urlencode( query )
		connection = _Connection( self.path )
		try:
			connection.request( "GET" if told is None else "POST" , target , body=told )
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

	def tell( self , report: dict[ str , Any ] , host: str ) -> None:
		"""One report from a reader's browser (static/reads.js)."""
		connection , response = self._open( "reads" , told=json.dumps( report ).encode( "utf-8" ) , host=host )
		connection.close()
		response.close()

	def icon( self , name: str ) -> tuple[ str , bytes ]:
		"""Its type and its bytes."""
		return self._read( "icons" , name )

	def picture( self , file_id: str , host: str ) -> tuple[ str , str , Iterator[ bytes ] ]:
		"""Its type, its length, and its bytes."""
		connection , response = self._open( "pictures" , file_id , host=host )

		def pieces() -> Iterator[ bytes ]:
			try:
				while piece := response.read( PIECE ):
					yield piece
			finally:
				connection.close()

		return response.getheader( "content-type" , "" ) , response.getheader( "content-length" , "" ) , pieces()
