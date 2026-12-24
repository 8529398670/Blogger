"""The owner's blog with an empty name: at / on the public site, with its posts
at /<link>, beside the other blogs' names."""
from __future__ import annotations

import dataclasses
from pathlib import Path
from unittest import mock

from app.core import config , public_socket
from app.core.error_codes import Coded
from app.models import blogs , posts , users
from app.tests.route_support import RoutesTestCase , TestClient
from website.main import build as build_site
from website.source import Missing


class RootBlog( RoutesTestCase ):
	def setUp( self ) -> None:
		super().setUp()
		socket = TestClient( public_socket.build( self.manager , self.holder ) )

		def ask( *parts: str , **query: str ) -> dict:
			answer = socket.get( "/" + "/".join( parts ) , params={ name: value for name , value in query.items() if value } )
			if answer.status_code == 404:
				raise Missing()
			return answer.json()

		self.socket = socket
		self.site = TestClient( build_site( Path( __file__ ).parents[ 2 ] , mock.Mock( ask=ask ) ) , follow_redirects=False )
		self.me = users.get_owner_id( self.store )
		self.up( self.user.id , "Theirs" )
		self.theirs = blogs.blog_of( self.store , self.user ).name
		self.up( self.me , "Hello" , [ "news" ] )
		blogs.save( self.store , self.me , "boss" , "Boss" , None )

	def up( self , user_id: int , title: str , tags: list[ str ] | None = None ) -> posts.Post:
		return posts.publish( self.store , user_id , posts.create( self.store , user_id , title , "Words" , tags ).id )

	def rename( self , name: str , user_id: int | None = None ) -> None:
		blogs.save( self.store , user_id or self.me , name , None , None )

	def moved( self , path: str ) -> str:
		answer = self.site.get( path )
		self.assertEqual( answer.status_code , 301 , path )
		return answer.headers[ "location" ]

	def test_it_is_the_front_page( self ) -> None:
		self.assertIn( "Theirs" , self.site.get( "/" ).text )
		self.rename( "" )
		front = self.site.get( "/" ).text
		self.assertIn( 'href="/hello"' , front )
		self.assertIn( 'href="/tag/news"' , front )
		self.assertIn( 'data-reads-blog="-"' , front )
		self.assertNotIn( "Theirs" , front )
		self.assertNotIn( 'href="//' , front )
		post = self.site.get( "/hello" )
		self.assertEqual( post.status_code , 200 )
		self.assertNotIn( 'href="//' , post.text )
		self.assertNotIn( 'href=""' , post.text )
		self.assertEqual( self.site.get( "/tag/news" ).status_code , 200 )
		self.assertEqual( self.site.get( f"/{self.theirs}/theirs" ).status_code , 200 )
		for path in ( "/-" , "/-/hello" , "/nope" , "/tag/nope" , "/hello.txt" , "/key.asc" ):
			self.assertEqual( self.site.get( path ).status_code , 404 , path )
		self.assertIn( "/hello</link>" , self.site.get( "/feed.xml" ).text )
		self.assertNotIn( "//hello" , self.site.get( "/feed.xml" ).text + self.site.get( "/sitemap.xml" ).text )
		self.assertEqual( self.site.get( "/robots.txt" ).status_code , 200 )

	def test_old_addresses_lead_to_the_new( self ) -> None:
		self.rename( "" )
		self.assertEqual( self.moved( "/boss" ) , "/" )
		self.assertEqual( self.moved( "/boss/hello" ) , "/hello" )
		self.assertEqual( self.moved( "/boss/tag/news" ) , "/tag/news" )
		self.rename( "chief" )
		self.assertEqual( self.moved( "/hello" ) , "/chief/hello" )
		self.assertEqual( self.moved( "/boss/hello" ) , "/chief/hello" )
		self.assertIn( "Theirs" , self.site.get( "/" ).text )

	def test_no_link_and_name_are_the_same( self ) -> None:
		self.rename( "" )
		with self.assertRaises( Coded ):
			self.rename( "hello" , self.user.id )
		self.assertEqual( self.up( self.me , self.theirs ).link , self.theirs + "-2" )
		self.assertEqual( self.up( self.me , "Settings" ).link , "settings-2" )
		self.rename( "chief" )
		self.up( self.me , "Search" )
		with self.assertRaisesRegex( Coded , "search" ):
			self.rename( "" )

	def test_only_the_owner( self ) -> None:
		with self.assertRaises( Coded ):
			self.rename( "" , self.user.id )

	def test_reads_count( self ) -> None:
		self.rename( "" )
		for link in ( "" , "hello" ):
			self.assertEqual( self.socket.post( "/reads" , json={ "blog": "-" , "link": link , "visitor": "a" * 32 , "seconds": 0 } ).status_code , 200 )

	def test_the_route( self ) -> None:
		owner = self.sign_in( self.me )
		status , mine = self.send( owner , "/api/blog" , name="" )
		self.assertEqual( status , 200 , mine )
		self.assertEqual( ( mine[ "name" ] , mine[ "may_be_root" ] ) , ( "" , True ) )
		self.assertEqual( mine[ "url" ] , mine[ "site_url" ] + "/" )
		_ , listed = self.get( owner , "/api/posts" )
		self.assertEqual( listed[ "posts" ][ 0 ][ "url" ] , mine[ "site_url" ] + "/hello" )
		self.assertEqual( self.send( self.sign_in( self.user.id ) , "/api/blog" , name="" )[ 0 ] , 400 )


class WhichInstance( RoutesTestCase ):
	def test_any_instance_id_can_be_named( self ) -> None:
		for iid in ( self.iid , "Ab3-dEfGhIjK" , "a-b2CdEfGh4_" ):
			self.assertTrue( config._INSTANCE_ID.fullmatch( iid ) )

	def test_naming_one_shows_its_blogs( self ) -> None:
		posts.publish( self.store , self.user.id , posts.create( self.store , self.user.id , "Hello" , "Words" ).id )
		name = blogs.blog_of( self.store , self.user ).name
		self.manager.create( "Second" )
		socket = TestClient( public_socket.build( self.manager , self.holder ) )
		self.assertEqual( socket.get( f"/blogs/{name}/hello" ).status_code , 404 )
		self.set_config( website=dataclasses.replace( self.holder.get().website , instance=self.iid ) )
		self.assertEqual( socket.get( f"/blogs/{name}/hello" ).status_code , 200 )
