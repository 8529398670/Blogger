"""python -m website [--listen HOST:PORT] [--socket PATH] [health]"""
from __future__ import annotations

import argparse
import http.client
import sys
from pathlib import Path

ROOT = Path( __file__ ).resolve().parent.parent


def main() -> int:
	parser = argparse.ArgumentParser( prog="python -m website" )
	parser.add_argument( "--listen" , default="127.0.0.1:8070" )
	parser.add_argument( "--socket" , default="/app/socket/website.sock" , help="the editor's socket" )
	parser.add_argument( "command" , nargs="?" , choices=[ "serve" , "health" ] , default="serve" )
	args = parser.parse_args()
	host , _ , port = args.listen.rpartition( ":" )
	if args.command == "health":
		connection = http.client.HTTPConnection( "127.0.0.1" , int( port ) , timeout=2 )
		try:
			connection.request( "GET" , "/health" )
			return 0 if connection.getresponse().status == 200 else 1
		except OSError:
			return 1
	# Only here: the health check runs every 30 seconds and needs none of it,
	# and loading it all takes seconds on a Raspberry Pi.
	import uvicorn

	from website.main import build
	from website.source import Source

	print( f"[website] listening on {args.listen}, reading from {args.socket}" , flush=True )
	uvicorn.run(
		build( ROOT , Source( args.socket ) ) ,
		host=host ,
		port=int( port ) ,
		server_header=False ,
		proxy_headers=False ,
		access_log=False ,
		log_level="warning" ,
		limit_concurrency=200 ,
		timeout_graceful_shutdown=5 ,
	)
	return 0


if __name__ == "__main__":
	sys.exit( main() )
