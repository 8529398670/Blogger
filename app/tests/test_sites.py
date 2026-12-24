"""Each instance's public site at an address of its own (app/core/sites.py),
from the owner's Instances screen to the page a visitor gets."""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest import mock

from app.core import instances , public_socket , sites
from app.models import blogs , files , posts , reads , users
from app.tests.route_support import RoutesTestCase , TestClient
from website.main import build as build_site
from website.source import Missing

FAMILY , SCHOOL = "family.example.com" , "school.example.com"
BROWSER = "Mozilla/5.0 (X11; Linux x86_64) Firefox/140.0"


class SitesCase( RoutesTestCase ):
	def setUp( self ) -> None:
		super().setUp()
		socket = TestClient( public_socket.build( self.manager , self.holder ) )

		def ask( *parts: str , **query: str ) -> dict[ str , Any ]:
			answer = socket.get( "/" + "/".join( parts ) , params={ name: value for name , value in query.items() if value } )
			if answer.status_code == 404:
				raise Missing()
			return answer.json()

		def tell( report: dict[ str , Any ] , host: str ) -> None:
			socket.post( "/reads" , json=report , params={ "host": host } )

		def picture( file_id: str , host: str ) -> tuple[ str , str , Any ]:
			answer = socket.get( f"/pictures/{file_id}" , params={ "host": host } )
			if answer.status_code == 404:
				raise Missing()
			return answer.headers[ "content-type" ] , answer.headers[ "content-length" ] , iter( [ answer.content ] )

		self.socket = socket
		self.site = TestClient( build_site( Path( __file__ ).parents[ 2 ] , mock.Mock( ask=ask , tell=tell , picture=picture ) ) , follow_redirects=False )
		self.other , self.other_store , _ = self.second_instance()
		self.kid = users.create_user( self.other_store , "Kid" , users.ROLE_USER )
		self.boss = self.sign_in( self.control_owner.id , self.control )
		self.home = self.up( self.store , self.user , "Family news" )
		self.away = self.up( self.other_store , self.kid , "School news" )

	def up( self , store: Any , user: users.User , title: str ) -> str:
		posts.publish( store , user.id , posts.create( store , user.id , title , "Words" , [ "tagged" ] , posts.PUBLIC ).id )
		return blogs.blog_of( store , user ).name

	def place( self , iid: str , url: str , status: int = 200 , **more: str ) -> None:
		got , body = self.send( self.boss , f"/api/owner/instances/{iid}/site" , url=url , **more )
		self.assertEqual( got , status , body )

	def page( self , host: str , path: str = "/" ) -> tuple[ int , str ]:
		answer = self.site.get( path , headers={ "host": host } )
		return answer.status_code , answer.text


class WhoIsShownWhere( SitesCase ):
	def test_each_address_shows_its_own_instance_only( self ) -> None:
		self.place( self.iid , "https://" + FAMILY , title="The family" )
		self.place( self.other.iid , "https://" + SCHOOL , title="The school" , description="For class" )
		for host , mine , theirs , title , blog , not_blog in (
			( FAMILY , "Family news" , "School news" , "The family" , self.home , self.away ) ,
			( SCHOOL , "School news" , "Family news" , "The school" , self.away , self.home ) ,
			( SCHOOL.upper() + ":443" , "School news" , "Family news" , "The school" , self.away , self.home ) ,
		):
			slug , not_slug = ( name.lower().replace( " " , "-" ) for name in ( mine , theirs ) )
			for path in ( "/" , f"/{blog}" , f"/{blog}/{slug}" , f"/{blog}/tag/tagged" , "/feed.xml" , f"/{blog}/feed.xml" ):
				status , text = self.page( host , path )
				self.assertEqual( status , 200 , ( host , path ) )
				self.assertIn( mine , text , ( host , path ) )
				self.assertNotIn( theirs , text , ( host , path ) )
			for path in ( f"/{not_blog}" , f"/{not_blog}/{not_slug}" , f"/{not_blog}/feed.xml" ):
				self.assertEqual( self.page( host , path )[ 0 ] , 404 , ( host , path ) )
			self.assertIn( title , self.page( host )[ 1 ] )
			for path in ( "/sitemap.xml" , "/robots.txt" , "/feed.xml" ):
				text = self.page( host , path )[ 1 ]
				self.assertIn( f"https://{host.lower().removesuffix( ':443' )}/" , text )
				self.assertEqual( FAMILY in text , host == FAMILY , path )

	def test_an_address_nobody_has_shows_nothing( self ) -> None:
		self.place( self.iid , "https://" + FAMILY )
		for host in ( "nope.example.com" , FAMILY + ".evil.com" , "x" * 5000 , FAMILY + ":8080" , "" ):
			status , text = self.page( host )
			self.assertEqual( status , 200 , host[ :40 ] )
			self.assertNotIn( "news" , text )
			self.assertEqual( self.page( host , f"/{self.home}" )[ 0 ] , 404 )

	def test_one_instance_left_is_not_put_up_by_itself( self ) -> None:
		self.place( self.iid , "https://" + FAMILY )
		self.manager.archive( self.iid )
		for host in ( FAMILY , "nope.example.com" ):
			self.assertNotIn( "news" , self.page( host )[ 1 ] )

	def test_without_addresses_it_is_as_it_was( self ) -> None:
		self.assertNotIn( "news" , self.page( "any" )[ 1 ] , "two active, none named" )
		self.set_config( website=replace( self.holder.get().website , instance=self.other.iid ) )
		self.assertIn( "School news" , self.page( "any" )[ 1 ] )
		self.place( self.iid , "https://" + FAMILY )
		self.assertIn( "School news" , self.page( "any" )[ 1 ] , "named in config.yaml, so still shown" )
		self.assertIn( "Family news" , self.page( FAMILY )[ 1 ] )
		self.set_config( website=replace( self.holder.get().website , instance="" ) )
		self.place( self.iid , "" )
		self.manager.archive( self.other.iid )
		self.assertIn( "Family news" , self.page( "any" )[ 1 ] , "the only one" )

	def test_the_name_of_one_site_is_not_shown_at_another( self ) -> None:
		self.place( self.iid , "https://" + FAMILY , title="The family" )
		self.page( FAMILY )
		status , text = self.page( SCHOOL , "/no/such/page/at/all" )
		self.assertEqual( status , 404 )
		self.assertNotIn( "The family" , text )
		self.assertNotIn( FAMILY , text )
		self.assertIn( "The family" , self.page( FAMILY , "/no/such/page/at/all" )[ 1 ] )

	def test_reads_count_where_they_happened( self ) -> None:
		self.place( self.iid , "https://" + FAMILY )
		self.place( self.other.iid , "https://" + SCHOOL )
		report = json.dumps( { "blog": self.away , "link": "school-news" , "visitor": "a" * 32 , "seconds": 0 } )
		for host in ( FAMILY , "nope.example.com" , SCHOOL ):
			self.assertEqual( self.site.post( "/settings/reads" , content=report , headers={ "host": host , "user-agent": BROWSER } ).status_code , 204 )
		self.assertEqual( ( reads.totals( self.store ).views , reads.totals( self.other_store ).views ) , ( 0 , 1 ) )

	def test_pictures_stay_with_their_instance( self ) -> None:
		self.place( self.iid , "https://" + FAMILY )
		self.place( self.other.iid , "https://" + SCHOOL )
		held = mock.Mock( user_id=self.kid.id , size=3 )
		found = lambda store , _id: held if store is self.other_store or store.scope == self.other.iid else None
		index = posts.PublicIndex()
		index.images[ "pic" ] = { self.kid.id }
		with mock.patch.object( files , "get_file" , found ) , mock.patch.object( posts , "public_index" , lambda store: index ) , mock.patch( "app.core.public_socket.images.open_picture" , lambda _s , _f: ( "image/png" , iter( [ b"abc" ] ) ) ):
			self.assertEqual( self.page( SCHOOL , "/media/pic" ) , ( 200 , "abc" ) )
			self.assertEqual( self.page( FAMILY , "/media/pic" )[ 0 ] , 404 )


class SettingIt( SitesCase ):
	def test_what_is_taken( self ) -> None:
		self.place( self.iid , "Family.Example.com/" )
		self.assertEqual( self.manager.get( self.iid ).site.url , "https://" + FAMILY )
		self.place( self.other.iid , "https://" + FAMILY , 409 )
		self.place( self.other.iid , "http://" + FAMILY , 409 )
		self.place( self.iid , "https://" + FAMILY , title="Again" )
		for bad in ( "https://x.example.com/path" , "ftp://x.example.com" , "javascript:alert(1)" , "https://a b" , "https://x.example.com:99999" , "https://" ):
			self.place( self.other.iid , bad , 400 )
		self.place( "A" * 12 , "https://" + SCHOOL , 404 )
		self.manager.archive( self.iid )
		self.place( self.other.iid , "https://" + FAMILY , 409 )
		self.manager.reload()
		self.assertEqual( self.manager.get( self.iid ).site , instances.Site( "https://" + FAMILY , "Again" , "" ) )

	def test_only_the_owner_sets_it( self ) -> None:
		for user in ( self.owner , self.instance_admin , self.user ):
			self.assertEqual( self.send( self.sign_in( user.id ) , f"/api/owner/instances/{self.iid}/site" , url="" )[ 0 ] , 404 )

	def test_the_list_and_the_editor_say_where_it_is( self ) -> None:
		def listed() -> dict[ str , str ]:
			_ , body = self.get( self.boss , "/api/owner/instances" )
			return { row[ "iid" ]: row[ "public_url" ] for row in body[ "instances" ] }

		self.assertEqual( listed() , { self.iid: "" , self.other.iid: "" } )
		_ , blog = self.call( "GET" , "/api/blog" , self.user_cookie )
		self.assertEqual( ( blog[ "url" ] , blog[ "site_url" ] ) , ( "" , "" ) )
		self.assertEqual( self.call( "GET" , "/api/posts" , self.user_cookie )[ 1 ][ "posts" ][ 0 ][ "url" ] , "" )
		self.place( self.iid , "https://" + FAMILY )
		self.assertEqual( listed() , { self.iid: "https://" + FAMILY , self.other.iid: "" } )
		_ , blog = self.call( "GET" , "/api/blog" , self.user_cookie )
		self.assertEqual( blog[ "url" ] , f"https://{FAMILY}/{self.home}" )
		self.assertEqual( self.call( "GET" , "/api/posts" , self.user_cookie )[ 1 ][ "posts" ][ 0 ][ "url" ] , f"https://{FAMILY}/{self.home}/family-news" )

	def test_a_row_from_before_has_none( self ) -> None:
		record = self.manager.get( self.iid ).to_record()
		del record[ "site" ]
		self.assertEqual( instances.Instance.from_record( record ).site , instances.Site() )

	def test_an_address_as_a_host( self ) -> None:
		for url , host in ( ( "https://a.example.com" , "a.example.com" ) , ( "http://A.example.com:80" , "a.example.com" ) , ( "http://127.0.0.1:27836" , "127.0.0.1:27836" ) , ( "http://[::1]:8" , "[::1]:8" ) ):
			self.assertEqual( sites.host_of( url ) , host )
