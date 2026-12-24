"""Signing keys and signed posts, through the routes and as the public site
gets them. The keys are packets put together here, not real ones: the server
reads their outside alone."""
from __future__ import annotations

import base64
import hashlib
from datetime import timedelta
from unittest import mock

from starlette.testclient import TestClient

from app.core import public_socket
from app.models import pgp_keys , posts , transfer , user_data , users , utc_now , view_links
from app.tests.route_support import RoutesTestCase
from website.main import build as build_site
from website.source import Missing


def packet( tag: int , body: bytes ) -> bytes:
	return bytes( [ 0xC0 | tag , 255 ] ) + len( body ).to_bytes( 4 , "big" ) + body


def armor( kind: str , data: bytes ) -> str:
	return f"-----BEGIN PGP {kind}-----\n\n{base64.encodebytes( data ).decode()}=AAAA\n-----END PGP {kind}-----\n"


def key( seed: bytes , usage: int = 254 ) -> tuple[ str , str , str ]:
	"""A public key, its private one and the fingerprint. usage 0 is what an
	unlocked key has."""
	body = b"\x04" + b"\x00\x00\x00\x01" + b"\x16" + seed * 20
	public = armor( "PUBLIC KEY BLOCK" , packet( 6 , body ) + packet( 13 , b"Writer" ) )
	private = armor( "PRIVATE KEY BLOCK" , packet( 5 , body + bytes( [ usage ] ) + b"secret" ) + packet( 13 , b"Writer" ) )
	return public , private , hashlib.sha1( b"\x99" + len( body ).to_bytes( 2 , "big" ) + body ).hexdigest().upper()


PUBLIC , PRIVATE , MARK = key( b"a" )
SIGNATURE = armor( "SIGNATURE" , packet( 2 , b"signed" ) )


class PgpCase( RoutesTestCase ):
	def ask( self , method: str , path: str , body: dict | None = None , cookie: str | None = None , api_key: str = "" ) -> tuple[ int , dict ]:
		headers = { "Authorization": f"Bearer {api_key}" } if api_key else { "Cookie": cookie or self.user_cookie }
		if method == "POST":
			body = dict( body or {} )
			if not api_key:
				body[ "csrf_token" ] = self.client.get( "/api/me" , headers=headers ).json()[ "csrf_token" ]
		answer = self.client.request( method , path , headers=headers , json=body )
		return answer.status_code , answer.json()

	def set_key( self , public: str = PUBLIC , private: str = PRIVATE ) -> tuple[ int , dict ]:
		return self.ask( "POST" , "/api/pgp-key" , { "public_key": public , "private_key": private } )

	def make_post( self , **more: object ) -> dict:
		status , post = self.ask( "POST" , "/api/posts" , { "title": "Signed" , "body": "Words" , "tags": [ "a" , "b" ] , **more } )
		self.assertEqual( status , 201 , post )
		return post

	def publish( self , post: dict , **more: object ) -> tuple[ int , dict ]:
		return self.ask( "POST" , f"/api/posts/{post[ 'id' ]}/publish" , { "revision": post[ "revision" ] , **more } )


class Keys( PgpCase ):
	def test_set_read_remove_restore( self ) -> None:
		status , row = self.set_key()
		self.assertEqual( ( status , row[ "fingerprint" ] , row[ "has_private" ] ) , ( 200 , MARK , True ) )
		self.assertNotIn( "private_key" , row )
		self.assertEqual( self.set_key( *key( b"b" )[ :2 ] )[ 0 ] , 409 )
		self.assertEqual( self.ask( "GET" , "/api/pgp-key/private" )[ 1 ][ "private_key" ] , pgp_keys.tidy( PRIVATE ) )
		self.assertEqual( self.ask( "POST" , "/api/pgp-key/delete" )[ 0 ] , 200 )
		self.assertEqual( self.ask( "GET" , "/api/pgp-key" )[ 1 ][ "fingerprint" ] , "" )
		self.assertEqual( self.ask( "GET" , "/api/pgp-key/private" )[ 0 ] , 404 )
		self.assertEqual( self.ask( "POST" , "/api/pgp-key/restore" )[ 1 ][ "fingerprint" ] , MARK )

	def test_what_is_not_a_locked_pair_is_refused( self ) -> None:
		self.assertIn( pgp_keys.NOT_LOCKED , self.set_key( PUBLIC , key( b"a" , 0 )[ 1 ] )[ 1 ][ "error" ] )
		self.assertIn( pgp_keys.NOT_PRIVATE , self.set_key( PUBLIC , key( b"b" )[ 1 ] )[ 1 ][ "error" ] )
		# A private key sent as the public one would be shown to everybody.
		disguised = armor( "PUBLIC KEY BLOCK" , packet( 5 , b"\x04secret" ) )
		hidden = armor( "PUBLIC KEY BLOCK" , packet( 6 , b"\x04public" ) + packet( 7 , b"\x04secret" ) )
		for public in ( PRIVATE , disguised , hidden , "" , "hello" , PUBLIC + PUBLIC , "<script>" ):
			with self.subTest( public=public[ :40 ] ):
				status , answer = self.set_key( public , "" )
				self.assertEqual( ( status , answer[ "error" ] ) , ( 400 , pgp_keys.NOT_PUBLIC ) )

	def test_the_private_key_never_goes_to_an_api_key_or_a_view_link( self ) -> None:
		pgp_keys.set_key( self.store , self.owner.id , PUBLIC , PRIVATE )
		self.assertEqual( self.ask( "GET" , "/api/pgp-key" , api_key=self.user_key )[ 1 ][ "fingerprint" ] , MARK )
		self.assertEqual( self.ask( "GET" , "/api/pgp-key/private" , api_key=self.user_key )[ 0 ] , 403 )
		self.assertEqual( self.ask( "POST" , "/api/pgp-key/delete" , api_key=self.user_key )[ 0 ] , 403 )
		self.assertEqual( self.ask( "GET" , "/api/pgp-key/private" , cookie=self.owner_cookie )[ 0 ] , 200 )
		with mock.patch( "app.core.security.Actor.viewing" , new_callable=mock.PropertyMock , return_value=True ):
			self.assertEqual( self.ask( "GET" , "/api/pgp-key/private" , cookie=self.owner_cookie )[ 0 ] , 403 )

	def test_purge_forgets_the_private_half_and_keeps_the_public( self ) -> None:
		pgp_keys.set_key( self.store , self.user.id , PUBLIC , PRIVATE )
		pgp_keys.delete_key( self.store , self.user.id )
		self.assertEqual( pgp_keys.purge( self.store ) , 0 )
		with mock.patch( "app.models.utc_now" , lambda: utc_now() + timedelta( hours=1 ) ):
			self.assertEqual( pgp_keys.purge( self.store ) , 1 )
		found = pgp_keys.key_of( self.store , self.user.id )
		self.assertEqual( ( found.fingerprint , found.private_key , found.public( MARK ) ) , ( "" , "" , pgp_keys.tidy( PUBLIC ) ) )


class SignedPosts( PgpCase ):
	def test_a_signature_goes_with_one_publish( self ) -> None:
		self.set_key()
		post = self.make_post()
		_ , asked = self.ask( "GET" , f"/api/posts/{post[ 'id' ]}/signing-text" )
		self.assertEqual( asked , { "text": "Title: Signed\nTags: a, b\n\nWords\n" , "revision": post[ "revision" ] } )
		status , post = self.publish( post , signature=SIGNATURE , fingerprint=MARK )
		self.assertEqual( ( status , post[ "signed" ] ) , ( 200 , True ) )
		status , post = self.publish( post )
		self.assertEqual( ( status , post[ "signed" ] ) , ( 200 , False ) )

	def test_a_signature_it_cannot_take( self ) -> None:
		post = self.make_post()
		self.assertEqual( self.publish( post , signature=SIGNATURE , fingerprint=MARK )[ 0 ] , 409 )
		self.set_key()
		self.assertEqual( self.publish( post , signature=SIGNATURE , fingerprint=key( b"b" )[ 2 ] )[ 0 ] , 409 )
		self.assertEqual( self.publish( post , signature="hello" , fingerprint=MARK )[ 0 ] , 400 )
		self.assertEqual( self.publish( post , signature=armor( "SIGNATURE" , packet( 6 , b"key" ) ) , fingerprint=MARK )[ 0 ] , 400 )
		self.assertEqual( self.publish( { **post , "revision": None } , signature=SIGNATURE , fingerprint=MARK )[ 0 ] , 400 )
		self.assertEqual( self.publish( { **post , "revision": 99 } , signature=SIGNATURE , fingerprint=MARK )[ 0 ] , 409 )

	def test_the_wish_to_sign_is_kept_by_a_save( self ) -> None:
		post = self.make_post()
		save = { "revision": post[ "revision" ] , "title": "T" , "body": "B" , "tags": [] }
		_ , post = self.ask( "POST" , f"/api/posts/{post[ 'id' ]}/save" , { **save , "sign": False } )
		self.assertFalse( post[ "sign" ] )
		_ , post = self.ask( "POST" , f"/api/posts/{post[ 'id' ]}/save" , { **save , "revision": post[ "revision" ] } )
		self.assertFalse( post[ "sign" ] )

	def test_timing_through_the_routes( self ) -> None:
		post = self.make_post()
		at = ( utc_now() + timedelta( hours=1 ) ).isoformat()
		path = f"/api/posts/{post[ 'id' ]}/timing"
		self.assertEqual( self.ask( "POST" , path , { "delete_at": "2030-01-01T00:00:00" } )[ 0 ] , 400 )
		self.assertEqual( self.ask( "POST" , path , { "delete_after": 5 } )[ 0 ] , 400 )
		_ , row = self.ask( "POST" , path , { "change_to": "private" , "change_after": 7200 } )
		self.assertEqual( ( row[ "change_to" ] , row[ "change_after" ] , row[ "change_at" ] ) , ( "private" , 7200 , None ) )
		status , row = self.publish( row , opens_at=at )
		self.assertEqual( ( status , row[ "scheduled" ] , row[ "url" ] ) , ( 200 , True , "" ) )
		self.assertIsNotNone( row[ "change_at" ] )
		for state , count in ( ( "scheduled" , 1 ) , ( "published" , 0 ) , ( "draft" , 0 ) ):
			self.assertEqual( self.ask( "GET" , f"/api/posts?state={state}" )[ 1 ][ "total" ] , count , state )

	def test_copies_and_moves( self ) -> None:
		self.set_key()
		self.publish( self.make_post() , signature=SIGNATURE , fingerprint=MARK )
		user_data.copy_user_data( self.store , self.admin.id , self.user.id , None , user_data.CopyOptions() )
		copied = posts.of_user( self.store , self.admin.id )
		self.assertEqual( ( len( copied ) , copied[ 0 ].live.signature , copied[ 0 ].live.signed_by ) , ( 1 , "" , "" ) )
		self.assertFalse( pgp_keys.key_of( self.store , self.admin.id ).current )
		written: list[ dict ] = []
		with self.store.transaction() as tx:
			pgp_keys._export( tx , self.user , mock.Mock( write=written.append ) )
			options = user_data.CopyOptions()
			self.assertEqual( pgp_keys._import( tx , self.admin , written , user_data.IDMap() , options ).copied , 1 )
			self.assertEqual( pgp_keys._import( tx , self.admin , written , user_data.IDMap() , options ).skipped , 1 )
			with self.assertRaises( transfer.BadBundleError ):
				pgp_keys._import( tx , self.instance_admin , [ { "public_key": PUBLIC , "private_key": key( b"a" , 0 )[ 1 ] } ] , user_data.IDMap() , options )
		self.assertEqual( pgp_keys.key_of( self.store , self.admin.id ).private_key , pgp_keys.tidy( PRIVATE ) )


class OnThePublicSite( PgpCase ):
	def setUp( self ) -> None:
		super().setUp()
		socket = TestClient( public_socket.build( self.manager , self.holder ) )

		def ask( *parts: str , **query: str ) -> dict:
			answer = socket.get( "/" + "/".join( parts ) , params={ name: value for name , value in query.items() if value } )
			if answer.status_code == 404:
				raise Missing()
			return answer.json()

		from pathlib import Path

		self.site = TestClient( build_site( Path( __file__ ).parents[ 2 ] , mock.Mock( ask=ask ) ) , follow_redirects=False )
		self.set_key()
		self.home = "/" + self.ask( "GET" , "/api/blog" )[ 1 ][ "name" ]

	def test_the_files_of_a_signed_post( self ) -> None:
		status , post = self.publish( self.make_post() , signature=SIGNATURE , fingerprint=MARK )
		self.assertEqual( status , 200 )
		page = self.site.get( f"{self.home}/signed" )
		self.assertIn( 'id="check"' , page.text )
		self.assertEqual( self.site.get( f"{self.home}/signed.txt" ).text , "Title: Signed\nTags: a, b\n\nWords\n" )
		self.assertEqual( self.site.get( f"{self.home}/signed.asc" ).text.strip() , pgp_keys.tidy( SIGNATURE ) )
		self.assertEqual( self.site.get( f"{self.home}/key.asc" ).text.strip() , pgp_keys.tidy( PUBLIC ) )
		self.assertEqual( self.site.get( f"{self.home}/key.asc?fingerprint={MARK}" ).status_code , 200 )
		self.assertEqual( self.site.get( f"{self.home}/key.asc?fingerprint=AAAA" ).status_code , 404 )
		# Removed and replaced, and the post can still be checked.
		self.ask( "POST" , "/api/pgp-key/delete" )
		self.set_key( *key( b"b" )[ :2 ] )
		self.assertEqual( self.site.get( f"{self.home}/key.asc?fingerprint={MARK}" ).text.strip() , pgp_keys.tidy( PUBLIC ) )
		self.assertIn( MARK , self.site.get( f"{self.home}/signed" ).text )
		self.ask( "POST" , f"/api/posts/{post[ 'id' ]}/unpublish" )
		for path in ( f"{self.home}/signed" , f"{self.home}/signed.txt" , f"{self.home}/signed.asc" , f"{self.home}/key.asc?fingerprint={MARK}" ):
			self.assertEqual( self.site.get( path ).status_code , 404 , path )

	def test_an_unsigned_post_has_none( self ) -> None:
		self.publish( self.make_post() )
		self.assertNotIn( 'id="check"' , self.site.get( f"{self.home}/signed" ).text )
		self.assertEqual( self.site.get( f"{self.home}/signed.txt" ).status_code , 404 )

	def test_an_unlisted_post_s_files_are_not_for_search_engines( self ) -> None:
		_ , post = self.publish( self.make_post( visibility="unlisted" ) , signature=SIGNATURE , fingerprint=MARK )
		for kind in ( "txt" , "asc" ):
			self.assertIn( "noindex" , self.site.get( f"{self.home}/{post[ 'link' ]}.{kind}" ).headers[ "x-robots-tag" ] )

	def test_a_scheduled_post_shows_nothing_until_then( self ) -> None:
		at = utc_now() + timedelta( hours=1 )
		status , _ = self.publish( self.make_post() , signature=SIGNATURE , fingerprint=MARK , opens_at=at.isoformat() )
		self.assertEqual( status , 200 )
		for path in ( f"{self.home}/signed" , f"{self.home}/signed.txt" , f"{self.home}/signed.asc" ):
			self.assertEqual( self.site.get( path ).status_code , 404 , path )
		self.assertNotIn( "Signed" , self.site.get( "/" ).text + self.site.get( "/feed.xml" ).text + self.site.get( self.home ).text )
		with mock.patch( "app.models.posts.utc_now" , lambda: at ) , mock.patch( "app.core.public_socket.utc_now" , lambda: at ):
			self.assertEqual( self.site.get( f"{self.home}/signed" ).status_code , 200 )
			self.assertIn( "signed" , self.site.get( "/feed.xml" ).text )
