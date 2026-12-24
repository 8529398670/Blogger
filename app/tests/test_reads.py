"""Views, visitors and reading time (app/models/reads.py): how they are counted,
from the public site's own page to the Stats routes, and who is told."""
from __future__ import annotations

import json
from datetime import datetime , timedelta , timezone
from pathlib import Path
from unittest import mock

from app.core import db , encryption , public_socket
from app.core.db import BUCKET_BLOGS , BUCKET_POSTS
from app.models import blogs , posts , reads , transfer , user_data , users
from app.tests.route_support import RoutesTestCase , TestClient
from website.main import build as build_site
from website.source import Missing

START = datetime( 2030 , 1 , 1 , 12 , tzinfo=timezone.utc )
MINUTE = timedelta( minutes=1 )
ANN , BOB = "a" * 32 , "b" * 32
BROWSER = "Mozilla/5.0 (X11; Linux x86_64) Firefox/140.0"


class ReadsCase( RoutesTestCase ):
	def setUp( self ) -> None:
		super().setUp()
		self.now = START
		for name in ( "app.models.posts.utc_now" , "app.models.reads.utc_now" , "app.core.public_socket.utc_now" ):
			patch = mock.patch( name , lambda: self.now )
			patch.start()
			self.addCleanup( patch.stop )
		socket = TestClient( public_socket.build( self.manager , self.holder ) )

		def ask( *parts: str , **query: str ) -> dict:
			answer = socket.get( "/" + "/".join( parts ) , params={ name: value for name , value in query.items() if value } )
			if answer.status_code == 404:
				raise Missing()
			return answer.json()

		self.told: list[ int ] = []

		def tell( report: dict , host: str ) -> None:
			self.told.append( socket.post( "/reads" , json=report , params={ "host": host } ).status_code )

		self.socket = socket
		self.site = TestClient( build_site( Path( __file__ ).parents[ 2 ] , mock.Mock( ask=ask , tell=tell ) ) , follow_redirects=False )
		self.post = self.up( "Hello" )
		self.blog = blogs.blog_of( self.store , self.user ).name

	def up( self , title: str , visibility: str = posts.PUBLIC , user: users.User | None = None ) -> posts.Post:
		owner = ( user or self.user ).id
		return posts.publish( self.store , owner , posts.create( self.store , owner , title , "Words" , [] , visibility ).id )

	def say( self , seconds: int = 0 , visitor: str = ANN , link: str = "hello" , blog: str | None = None , **headers: str ) -> int:
		report = { "blog": self.blog if blog is None else blog , "link": link , "visitor": visitor , "seconds": seconds }
		return self.site.post( "/settings/reads" , content=json.dumps( report ) , headers={ "user-agent": BROWSER , **headers } ).status_code

	def numbers( self , post: posts.Post | None = None , days: int = 0 ) -> tuple[ int , int , int ]:
		found = reads.totals( self.store , reads.since( days ) , self.user.id , ( post or self.post ).id )
		return found.views , found.visitors , found.seconds


class Counting( ReadsCase ):
	def test_coming_back_within_half_an_hour_is_one_view( self ) -> None:
		self.assertEqual( self.say() , 204 )
		self.now += 29 * MINUTE
		self.say()
		self.assertEqual( self.numbers() , ( 1 , 1 , 0 ) )
		self.now += 30 * MINUTE
		self.say()
		self.say( visitor=BOB )
		self.assertEqual( self.numbers() , ( 3 , 2 , 0 ) )

	def test_time_is_held_to_the_clock( self ) -> None:
		self.say( 15 )
		self.assertEqual( self.numbers()[ 2 ] , 0 , "nothing has passed yet" )
		self.now += timedelta( seconds=15 )
		self.say( 15 )
		self.say( 15 )
		self.assertEqual( self.numbers()[ 2 ] , 15 , "a second tab adds nothing" )
		self.now += 10 * MINUTE
		self.say( 100000 )
		self.assertEqual( self.numbers()[ 2 ] , 15 + reads.SECONDS_MAX )
		self.now += MINUTE
		self.say( -50 )
		self.assertEqual( self.numbers()[ 2 ] , 15 + reads.SECONDS_MAX )

	def test_across_midnight_and_days( self ) -> None:
		self.now = START.replace( hour=23 , minute=59 , second=55 )
		self.say()
		self.now += timedelta( seconds=15 )
		self.say( 15 )
		self.assertEqual( self.numbers() , ( 1 , 1 , 15 ) )
		self.now += timedelta( days=2 )
		self.say()
		self.assertEqual( self.numbers() , ( 2 , 1 , 15 ) )
		self.assertEqual( self.numbers( days=1 ) , ( 1 , 1 , 0 ) )
		days = reads.by_day( self.store , "" , self.user.id , self.post.id )
		self.assertEqual( [ ( each.day[ -2: ] , each.views , each.visitors ) for each in days ] , [ ( "01" , 1 , 1 ) , ( "02" , 0 , 1 ) , ( "03" , 0 , 0 ) , ( "04" , 1 , 1 ) ] )

	def test_only_what_readers_may_open_counts( self ) -> None:
		unlisted = self.up( "Quiet" , posts.UNLISTED )
		self.up( "Mine" , posts.PRIVATE )
		posts.create( self.store , self.user.id , "Draft" )
		self.say( link=unlisted.link )
		self.assertEqual( self.numbers( unlisted )[ 0 ] , 1 )
		self.told.clear()
		for link in ( "mine" , "draft" , "nope" ):
			self.assertEqual( self.say( link=link ) , 204 )
		self.say( blog="nobody" )
		posts.delete( self.store , self.user.id , self.post.id )
		self.say()
		self.assertEqual( self.told , [ 404 ] * 5 )
		self.assertEqual( reads.totals( self.store ).views , 1 )

	def test_an_old_link_counts_for_the_post( self ) -> None:
		posts.set_link( self.store , self.user.id , self.post.id , "new" )
		blogs.save( self.store , self.user.id , "renamed" , None , None )
		self.say()
		self.assertEqual( self.numbers()[ 0 ] , 1 )

	def test_what_is_not_a_reader( self ) -> None:
		self.say( **{ "user-agent": "Mozilla/5.0 (compatible; Googlebot/2.1)" } )
		self.say( **{ "sec-fetch-site": "cross-site" } )
		self.assertEqual( self.told , [] )
		self.say( **{ "user-agent": "Mozilla/5.0 (Linux; Android 14; CUBOT NOTE 50)" } )
		self.assertEqual( self.told , [ 200 ] )
		for bad in ( { "visitor": "x" } , { "visitor": ANN , "seconds": "1" } , { "blog": "" } , { "link": 7 } , { "seconds": True } ):
			self.told.clear()
			report = { "blog": self.blog , "link": "hello" , "visitor": BOB , "seconds": 1 , **bad }
			self.assertEqual( self.site.post( "/settings/reads" , json=report , headers={ "user-agent": BROWSER } ).status_code , 204 )
			self.assertEqual( self.told , [ 404 ] , bad )
		for body in ( "" , "[]" , "{" , "null" , '{"blog":""}' ):
			self.assertEqual( self.site.post( "/settings/reads" , content=body , headers={ "user-agent": BROWSER } ).status_code , 204 )
			self.assertEqual( self.socket.post( "/reads" , content=body ).status_code , 404 )
		self.assertEqual( self.site.post( "/settings/reads" , content="x" * 2000 , headers={ "user-agent": BROWSER } ).status_code , 413 )
		self.assertEqual( self.numbers()[ 0 ] , 1 )

	def test_nothing_kept_says_who( self ) -> None:
		self.say()
		with self.store.reading() as tx:
			self.assertNotIn( ANN , str( tx.sql( "SELECT * FROM reads" ) ) )


class Shown( ReadsCase ):
	def page( self , path: str = "/hello" ) -> str:
		return self.site.get( f"/{self.blog}{path}" ).text

	def test_every_combination( self ) -> None:
		self.say()
		self.say( visitor=BOB )
		self.say( link="" )
		self.assertIn( "2 views" , self.page() )
		self.assertIn( "3 views" , self.page( "" ) )
		for blog_shows in ( True , False ):
			blogs.save( self.store , self.user.id , None , None , None , blog_shows )
			self.assertEqual( "3 views" in self.page( "" ) , blog_shows )
			for post_says , shown in ( ( "" , blog_shows ) , ( "show" , True ) , ( "hide" , False ) ):
				posts.set_show_views( self.store , self.user.id , self.post.id , post_says )
				self.assertEqual( "2 views" in self.page() , shown , ( blog_shows , post_says ) )
				self.assertEqual( self.socket.get( f"/blogs/{self.blog}/hello" ).json()[ "post" ][ "views" ] , 2 if shown else None )

	def test_records_from_before( self ) -> None:
		for bucket , key in ( ( BUCKET_BLOGS , self.user.id ) , ( BUCKET_POSTS , self.post.id ) ):
			self.store.update_value( bucket , key , lambda record: record.pop( "show_views" ) and None )
		blogs.changed()
		self.assertIn( "0 views" , self.page() )

	def test_the_page_says_what_to_count( self ) -> None:
		self.assertIn( f'<body data-reads-blog="{self.blog}" data-reads-link="hello">' , self.page() )
		self.assertIn( '<body data-reads-blog="" data-reads-link="">' , self.site.get( "/" ).text )
		self.assertIn( "<body>" , self.page( "/nope" ) )
		visits = self.site.get( "/settings/visits" )
		self.assertIn( 'id="count-me"' , visits.text )
		self.assertIn( "noindex" , visits.headers[ "x-robots-tag" ] )

	def test_the_routes_that_choose( self ) -> None:
		mine , theirs = self.sign_in( self.user.id ) , self.sign_in( self.admin.id )
		status , blog = self.send( mine , "/api/blog" , show_views=False )
		self.assertEqual( ( status , blog[ "show_views" ] ) , ( 200 , False ) )
		_ , blog = self.send( mine , "/api/blog" , title="Hi" )
		self.assertFalse( blog[ "show_views" ] )
		path = f"/api/posts/{self.post.id}/views"
		status , post = self.send( mine , path , show_views="show" )
		self.assertEqual( ( status , post[ "show_views" ] ) , ( 200 , "show" ) )
		self.assertEqual( self.send( mine , path , show_views="maybe" )[ 0 ] , 400 )
		self.assertEqual( self.send( theirs , path , show_views="hide" )[ 0 ] , 404 )


class Told( ReadsCase ):
	def test_the_stats_routes( self ) -> None:
		self.up( "Other" , user=self.admin )
		other = blogs.blog_of( self.store , self.admin ).name
		self.say()
		self.now += timedelta( seconds=15 )
		self.say( 15 )
		self.say( link="" )
		self.say( blog="" , link="" )
		self.say( blog=other , link="other" , visitor=BOB )

		status , mine = self.call( "GET" , "/api/stats?days=7" , cookie=self.user_cookie )
		self.assertEqual( status , 200 )
		self.assertEqual( mine[ "total" ] , { "views": 2 , "visitors": 1 , "seconds": 15 } )
		self.assertEqual( mine[ "front" ][ "views" ] , 1 )
		self.assertEqual( [ ( row[ "id" ] , row[ "views" ] ) for row in mine[ "posts" ] ] , [ ( self.post.id , 1 ) ] )
		self.assertEqual( ( len( mine[ "days" ] ) , mine[ "days" ][ -1 ][ "views" ] ) , ( 7 , 2 ) )

		path = f"/api/stats/posts/{self.post.id}"
		self.assertEqual( self.call( "GET" , path , cookie=self.user_cookie )[ 1 ][ "total" ][ "seconds" ] , 15 )
		self.assertEqual( self.call( "GET" , path , cookie=self.admin_cookie )[ 0 ] , 404 )

		self.assertIn( self.call( "GET" , "/api/stats/site" , cookie=self.user_cookie )[ 0 ] , ( 403 , 404 ) )
		status , site = self.call( "GET" , "/api/stats/site" , cookie=self.admin_cookie )
		self.assertEqual( ( status , site[ "total" ] ) , ( 200 , { "views": 4 , "visitors": 2 , "seconds": 15 } ) )
		self.assertEqual( { row[ "name" ]: row[ "views" ] for row in site[ "blogs" ] } , { "": 1 , self.blog: 2 , other: 1 } )

		_ , listed = self.call( "GET" , "/api/posts?sort=views&dir=desc" , cookie=self.user_cookie )
		self.assertEqual( [ row[ "views" ] for row in listed[ "posts" ] ] , [ 1 ] )

	def test_nobody_yet( self ) -> None:
		_ , mine = self.call( "GET" , "/api/stats?days=0" , cookie=self.user_cookie )
		self.assertEqual( ( mine[ "total" ][ "views" ] , len( mine[ "days" ] ) , mine[ "posts" ] ) , ( 0 , 1 , [] ) )


class Kept( ReadsCase ):
	def test_purge_keeps_what_can_come_back( self ) -> None:
		other = self.up( "Other" , user=self.admin )
		self.say()
		self.say( link="" )
		self.say( blog="" , link="" )
		self.say( blog=blogs.blog_of( self.store , self.admin ).name , link=other.link )
		posts.delete( self.store , self.user.id , self.post.id )
		posts.purge( self.store )
		self.assertEqual( reads.totals( self.store ).views , 4 )
		self.store.delete( BUCKET_POSTS , self.post.id )
		posts.purge( self.store )
		self.assertEqual( ( self.numbers()[ 0 ] , reads.totals( self.store ).views ) , ( 0 , 3 ) )
		self.store.delete( db.BUCKET_USERS , self.admin.id )
		posts.purge( self.store )
		self.assertEqual( set( reads.by_blog( self.store ) ) , { reads.HOME , self.user.id } )

	def test_a_move_takes_them_and_a_copy_does_not( self ) -> None:
		self.say()
		self.say( link="" )
		parts = { part.name: part for part in user_data.all_parts() }
		self.assertIsNone( parts[ "reads" ].copy )
		names = [ part.name for part in user_data.all_parts() ]
		self.assertLess( names.index( "posts" ) , names.index( "reads" ) )
		written: list[ dict ] = []
		ids = user_data.IDMap()
		ids.set( "posts" , self.post.id , "new" )
		with self.store.transaction() as tx:
			reads._export( tx , self.user , mock.Mock( write=written.append ) )
			options = user_data.CopyOptions()
			self.assertEqual( reads._import( tx , self.admin , written , ids , options ).copied , 2 )
			self.assertEqual( reads._import( tx , self.admin , written , user_data.IDMap() , options ).skipped , 1 )
			for bad in ( { "day": "x" } , { "views": -1 } , { "seconds": None } ):
				with self.assertRaises( transfer.BadBundleError ):
					reads._import( tx , self.admin , [ { **written[ 0 ] , **bad } ] , ids , options )
			reads._left( tx , self.user )
		self.assertEqual( set( reads.by_post( self.store , self.admin.id ) ) , { "" , "new" } )
		self.assertEqual( reads.by_post( self.store , self.user.id ) , {} )

	def test_a_new_key_leaves_them( self ) -> None:
		self.say()
		copy = self.path.parent / "copy.db"
		self.store.snapshot( copy )
		new = encryption.generate_key_hex()
		db.rekey( copy , self.store.root , new , True , lambda _bucket , _record: None )
		self.assertEqual( reads.totals( db.open_store( copy , new , True ) ).views , 1 )
