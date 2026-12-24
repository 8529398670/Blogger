"""A blog's own layout (app/models/layouts.py): what may be in one, who sees
it, and the page it makes."""
from __future__ import annotations

import copy
from pathlib import Path
from typing import Any
from unittest import mock

from app.core import public_socket
from app.core.error_codes import Coded
from app.models import blogs , credentials , files , layouts , posts , transfer , user_data , users
from app.tests.route_support import RoutesTestCase , TestClient
from website.main import build as build_site
from website.source import Missing

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def layout( *blocks: dict[ str , Any ] , **rest: Any ) -> dict[ str , Any ]:
	"""blocks and the posts, numbered."""
	every = [ *blocks , { "type": "posts" } ]
	return { "blocks": [ { "id": f"b{number}" , **block } for number , block in enumerate( every ) ] , **rest }


class Rules( RoutesTestCase ):
	def refused( self , wanted: Any , words: str ) -> None:
		with self.assertRaisesRegex( Coded , words ):
			layouts.clean( wanted )

	def test_what_a_layout_may_not_be( self ) -> None:
		self.refused( [] , "object" )
		self.refused( { "blocks": [] } , "posts" )
		self.refused( { "blocks": [ { "id": "a" , "type": "posts" } , { "id": "b" , "type": "posts" } ] } , "at most one posts" )
		self.refused( layout( { "type": "banner" , "area": "side" } ) , "top" )
		self.refused( { "blocks": [ { "id": "a" , "type": "posts" , "area": "side" } ] } , "main" )
		self.refused( layout( { "type": "script" } ) , "type" )
		self.refused( layout( { "type": "text" , "id": "b1" } ) , "same id" )
		self.refused( layout( { "type": "text" , "id": "a b" } ) , "id" )
		self.refused( layout( { "type": "text" , "text": "x" * ( layouts.TEXT_MAX + 1 ) } ) , "text" )
		self.refused( layout( *( { "type": "text" } for _ in range( layouts.BLOCKS_MAX ) ) ) , "entries" )
		self.refused( layout( { "type": "image" , "image": "../../etc/passwd" } ) , "file id" )
		self.refused( layout( { "type": "gallery" , "columns": 9 } ) , "columns" )
		for link in ( "javascript:alert(1)" , "//evil.example" , "https://" , "https://a b.example" , "data:text/html,x" ):
			self.refused( layout( { "type": "image" , "link": link } ) , "https" )
		for color in ( "red" , "#fff" , "#12345g" , "#123456;" ):
			self.refused( layout( look={ "accent": color } ) , "color" )

	def test_what_is_left_out_is_filled_in_and_the_rest_dropped( self ) -> None:
		made = layouts.clean( layout( { "type": "tags" , "text": "no" , "evil": 1 } , look={ "accent": "#ABCDEF" } ) )
		self.assertEqual( made[ "blocks" ][ 0 ] , { "id": "b0" , "type": "tags" , "area": "main" } )
		self.assertEqual( made[ "look" ] , { "accent": "#abcdef" , "background": "" , "backdrop": "" , "font": "" } )
		self.assertEqual( layouts.clean( made ) , made )
		self.assertEqual( layouts.clean( layouts.standard() ) , layouts.standard() )


class LayoutCase( RoutesTestCase ):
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
		self.up( "Hello" , [ "news" ] )
		self.name = blogs.save( self.store , self.user.id , None , "My <blog>" , "About & more" ).name
		self.token = self.csrf( self.user_cookie )

	def up( self , title: str , tags: list[ str ] | None = None ) -> posts.Post:
		return posts.publish( self.store , self.user.id , posts.create( self.store , self.user.id , title , "Words" , tags ).id )

	def picture( self , user: users.User | None = None , body: bytes = PNG ) -> str:
		file = files.create_file( self.store , self.cfg , ( user or self.user ).id , "a.png" , "image/png" , len( body ) )
		files.write_chunk( self.store , self.cfg , file , 0 , body )
		return files.finish_file( self.store , self.cfg , files.get_file( self.store , file.id ) ).id

	def send_layout( self , action: str = "" , **body: Any ) -> tuple[ int , Any ]:
		return self.call( "POST" , "/api/blog/layout" + action , cookie=self.user_cookie , body={ **body , "csrf_token": self.token } )

	def publish( self , wanted: dict[ str , Any ] ) -> None:
		blogs.save_layout( self.store , self.user.id , blogs.blog_of( self.store , self.user ).layout_revision , wanted )
		blogs.publish_layout( self.store , self.user.id )

	def page( self , path: str = "" ) -> str:
		answer = self.site.get( f"/{self.name}{path}" )
		self.assertEqual( answer.status_code , 200 )
		self.assertEqual( answer.text.count( "<h1" ) , 1 , "one h1 on every page" )
		self.assertNotIn( " style=" , answer.text )
		return answer.text

	def shown( self , image: str ) -> int:
		return self.socket.get( f"/pictures/{image}" ).status_code


class Storing( LayoutCase ):
	def test_readers_see_it_once_it_is_published( self ) -> None:
		before = self.page()
		image = self.picture()
		_ , mine = self.call( "GET" , "/api/blog/layout" , cookie=self.user_cookie )
		self.assertEqual( ( mine[ "changed" ] , mine[ "custom" ] , mine[ "layout" ] ) , ( False , False , mine[ "standard" ] ) )
		wanted = copy.deepcopy( mine[ "layout" ] )
		wanted[ "blocks" ].insert( 0 , { "id": "top" , "type": "banner" , "area": "top" , "image": image } )
		status , saved = self.send_layout( revision=mine[ "revision" ] , layout=wanted )
		self.assertEqual( ( status , saved[ "changed" ] , saved[ "custom" ] ) , ( 200 , True , False ) )
		self.assertEqual( saved[ "layout" ][ "blocks" ][ 0 ][ "size" ] , "medium" )
		self.assertEqual( self.page() , before )
		self.assertNotIn( image , self.socket.get( f"/blogs/{self.name}" ).text )
		self.assertEqual( self.shown( image ) , 404 )

		status , live = self.send_layout( "/publish" , revision=saved[ "revision" ] )
		self.assertEqual( ( status , live[ "changed" ] , live[ "custom" ] ) , ( 200 , False , True ) )
		self.assertIn( f'/media/{image}' , self.page() )
		self.assertEqual( self.shown( image ) , 200 )

		_ , saved = self.send_layout( revision=live[ "revision" ] , layout=live[ "standard" ] )
		self.assertEqual( self.shown( image ) , 200 )
		_ , back = self.send_layout( "/revert" , revision=saved[ "revision" ] )
		self.assertEqual( ( back[ "layout" ] , back[ "changed" ] ) , ( live[ "layout" ] , False ) )
		_ , saved = self.send_layout( revision=back[ "revision" ] , layout=live[ "standard" ] )
		_ , plain = self.send_layout( "/publish" )
		self.assertFalse( plain[ "custom" ] )
		self.assertEqual( self.page() , before )
		self.assertEqual( self.shown( image ) , 404 )

	def test_two_tabs( self ) -> None:
		_ , first = self.send_layout( revision=0 , layout=layout( side="left" ) )
		for action , body in ( ( "" , { "layout": layout() } ) , ( "/publish" , {} ) , ( "/revert" , {} ) ):
			status , said = self.send_layout( action , revision=0 , **body )
			self.assertEqual( ( status , said[ "revision" ] ) , ( 409 , first[ "revision" ] ) , action )

	def test_only_ones_own_pictures( self ) -> None:
		for image in ( self.picture( self.admin ) , self.picture( body=b"<svg onload=alert(1)>" ) , "nothing-there" ):
			for wanted in ( layout( { "type": "image" , "image": image } ) , layout( { "type": "gallery" , "pictures": [ { "image": image } ] } ) , layout( look={ "backdrop": image } ) ):
				self.assertEqual( self.send_layout( revision=0 , layout=wanted )[ 0 ] , 400 )
		# In a text it can be written, as in a post, and is not shown.
		theirs = self.picture( self.admin )
		self.publish( layout( { "type": "text" , "text": f"![](/media/{theirs})" } ) )
		self.assertEqual( self.shown( theirs ) , 404 )

	def test_a_deleted_picture_leaves_the_page_and_not_the_layout( self ) -> None:
		image , kept = self.picture() , self.picture()
		wanted = layout( { "type": "image" , "image": image } , { "type": "gallery" , "pictures": [ { "image": image } , { "image": kept } ] } , look={ "backdrop": image } )
		self.publish( wanted )
		files.delete_file( self.store , image , self.user.id )
		page = self.page()
		self.assertNotIn( image , page )
		self.assertNotIn( "backdrop" , page )
		self.assertIn( kept , page )
		self.publish( { **wanted , "side": "left" } )
		self.assertEqual( blogs.blog_of( self.store , self.user ).layout_live[ "look" ][ "backdrop" ] , image )

	def test_other_settings_keep_it_and_a_disabled_account_hides_it( self ) -> None:
		image = self.picture()
		self.publish( layout( { "type": "image" , "image": image } ) )
		blogs.save( self.store , self.user.id , None , "New" , None )
		self.assertIn( image , self.page() )
		credentials.set_user_disabled( self.store , self.user.id , True )
		blogs.changed()
		self.assertEqual( self.shown( image ) , 404 )

	def test_copies_and_moves( self ) -> None:
		image , drafted = self.picture() , self.picture()
		self.publish( layout( { "type": "banner" , "area": "top" , "image": image } , { "type": "text" , "text": f"![](/media/{image})" } ) )
		blogs.save_layout( self.store , self.user.id , blogs.blog_of( self.store , self.user ).layout_revision , layout( look={ "backdrop": drafted } ) )
		user_data.copy_user_data( self.store , self.admin.id , self.user.id , None , user_data.CopyOptions() )
		mine = { file.id for file in files.list_files( self.store , self.admin.id ) }
		copied = blogs.blog_of( self.store , self.admin )
		shown = layouts.image_ids( copied.layout_live ) + layouts.image_ids( copied.layout )
		self.assertEqual( ( len( shown ) , set( shown ) ) , ( 2 , mine ) )
		with self.store.transaction() as tx:
			record = blogs.blog_of( self.store , self.user ).to_record()
			with self.assertRaises( transfer.BadBundleError ):
				blogs._import( tx , self.instance_admin , [ { **record , "layout_live": { "blocks": "x" } } ] , user_data.IDMap() , user_data.CopyOptions() )
			blogs._import( tx , self.instance_admin , [ record ] , user_data.IDMap() , user_data.CopyOptions() )
		moved = blogs.blog_of( self.store , self.instance_admin )
		self.assertEqual( layouts.picked_images( moved.layout_live ) , [] , "no picture that did not come along" )


class Pages( LayoutCase ):
	def test_every_block( self ) -> None:
		image = self.picture()
		self.publish( layout(
			{ "type": "banner" , "area": "top" , "image": image , "alt": 'A "view"' , "show_title": True } ,
			{ "type": "title" , "area": "side" , "image": image } ,
			{ "type": "image" , "area": "side" , "image": image , "link": 'https://example.org/?a="><script>' , "caption": "<b>Hi</b>" } ,
			{ "type": "gallery" , "area": "bottom" , "pictures": [ { "image": image } ] , "columns": 2 } ,
			{ "type": "text" , "area": "side" , "text": "<script>alert(1)</script> **bold**" } ,
			{ "type": "tags" , "area": "side" } ,
			look={ "accent": "#112233" , "background": "#ddeeff" , "backdrop": image , "font": "sans" } , side="left" ,
		) )
		page = self.page()
		for part in (
			'data-accent="#112233" data-tint="#ddeeff" data-font="sans" data-own-accent' , 'class="backdrop"' , 'class="layout" data-side="left"' , 'alt="A &quot;view&quot;"' ,
			"<h1>My &lt;blog&gt;</h1>" , "About &amp; more" , "&lt;b&gt;Hi&lt;/b&gt;" , "&lt;script&gt;alert(1)" , '<aside class="area area-side">' , 'data-columns="2"' , f'/tag/news"' , "og:image" ,
		):
			self.assertIn( part , page )
		self.assertNotIn( "<script>" , page )
		order = [ page.index( f"area-{area}" ) for area in ( "top" , "main" , "side" , "bottom" ) ]
		self.assertEqual( order , sorted( order ) )

	def test_what_the_page_of_a_post_takes( self ) -> None:
		image = self.picture()
		blocks = ( { "type": "banner" , "area": "top" , "image": image } , { "type": "title" , "area": "side" } , { "type": "text" , "area": "main" , "text": "In main" } , { "type": "text" , "area": "side" , "text": "Beside" } )
		self.publish( layout( *blocks , look={ "font": "mono" } ) )
		page = self.page( "/hello" )
		self.assertIn( f"/media/{image}" , page )
		self.assertIn( 'data-font="mono"' , page )
		self.assertNotIn( "Beside" , page )
		self.publish( layout( *blocks , post_pages="whole" ) )
		page = self.page( "/hello" )
		self.assertIn( "Beside" , page )
		self.assertIn( f'<p class="blog-title"><a href="/{self.name}">' , page )
		self.assertNotIn( "In main" , page )
		self.assertNotIn( "block-posts" , page )

	def test_tags_later_pages_and_a_blog_without_a_title( self ) -> None:
		for number in range( 11 ):
			self.up( f"Post {number}" , [ "news" ] )
		self.publish( layout( { "type": "title" , "area": "top" } , { "type": "text" , "text": "Always here" } ) )
		self.assertIn( "Tagged news" , self.page( "/tag/news" ) )
		self.assertIn( "Always here" , self.page( "/tag/news" ) )
		self.assertIn( "Always here" , self.page( "?page=2" ) )
		self.publish( layout() )
		self.assertIn( '<h1 class="hidden">My &lt;blog&gt;</h1>' , self.page() )
		self.assertIn( "Tagged news" , self.page( "/tag/news" ) )
		self.publish( layout( { "type": "banner" , "area": "top" , "show_title": True } ) )
		self.assertIn( '<h1 class="banner-title blog-title">My &lt;blog&gt;</h1>' , self.page() )

	def test_the_front_page( self ) -> None:
		owner = users.get_owner_id( self.store )
		posts.publish( self.store , owner , posts.create( self.store , owner , "First" , "Words" ).id )
		plain = self.site.get( "/" ).text
		self.publish( layout( { "type": "text" , "text": "Not here" } ) )
		self.assertEqual( self.site.get( "/" ).text , plain )
		blogs.save( self.store , owner , "" , None , None )
		blogs.save_layout( self.store , owner , 0 , layout( { "type": "text" , "text": "Front words" } ) )
		blogs.publish_layout( self.store , owner )
		self.assertIn( "Front words" , self.site.get( "/" ).text )
		self.assertEqual( self.site.get( "/first" ).status_code , 200 )
