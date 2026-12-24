"""Posts that go up, change or delete themselves on a date (app/models/posts.py,
app/core/public_socket.py), with the clock in the test's hands."""
from __future__ import annotations

import tempfile
import unittest
from datetime import datetime , timedelta , timezone
from pathlib import Path
from unittest import mock

from app.core import encryption , housekeeping , instances
from app.core.db import BUCKET_POSTS , open_store
from app.core.error_codes import Coded
from app.models import RestoreGoneError , blogs , posts , users
from app.tests.support import new_holder

START = datetime( 2030 , 1 , 1 , 12 , tzinfo=timezone.utc )
HOUR = timedelta( hours=1 )


class TimingCase( unittest.TestCase ):
	def setUp( self ) -> None:
		directory = tempfile.TemporaryDirectory()
		self.addCleanup( directory.cleanup )
		self.store = open_store( Path( directory.name ) / "app.db" , encryption.generate_key_hex() , True )
		self.user = users.create_user( self.store , "Writer" , users.ROLE_ADMIN ).id
		self.now = START
		for name in ( "app.models.posts.utc_now" , "app.models.utc_now" ):
			patch = mock.patch( name , lambda: self.now )
			patch.start()
			self.addCleanup( patch.stop )

	def draft( self , visibility: str = posts.PUBLIC , title: str = "Hello" ) -> posts.Post:
		return posts.create( self.store , self.user , title , "Words" , [] , visibility )

	def up( self , visibility: str = posts.PUBLIC ) -> posts.Post:
		return posts.publish( self.store , self.user , self.draft( visibility ).id )

	def get( self , post: posts.Post ) -> posts.Post:
		found = posts.get( self.store , post.id )
		assert found is not None
		return found

	def open( self ) -> list[ str ]:
		"""Every link a reader could open now, listed ones marked."""
		index = posts.public_index( self.store )
		return sorted( f"{link}*" if post in shelf.listed else link for shelf in index.shelves.values() for link , post in shelf.by_link.items() )

	def refused( self , status: int , work: object , *args: object , **more: object ) -> None:
		with self.assertRaises( Coded ) as caught:
			work( *args , **more )  # type: ignore[operator]
		self.assertEqual( caught.exception.status , status )


class GoingUp( TimingCase ):
	def test_it_goes_up_on_its_date_without_any_job( self ) -> None:
		post = posts.publish( self.store , self.user , self.draft().id , opens_at=START + HOUR )
		self.assertTrue( post.scheduled( self.now ) )
		self.assertEqual( self.open() , [] )
		self.assertEqual( posts.public_index( self.store ).good_until , START + HOUR )
		self.now += HOUR
		self.assertEqual( self.open() , [ "hello*" ] )
		self.assertEqual( self.get( post ).published_at , START + HOUR )

	def test_an_edit_does_not_go_up_and_an_update_keeps_the_date( self ) -> None:
		post = posts.publish( self.store , self.user , self.draft().id , opens_at=START + HOUR )
		post = posts.save( self.store , self.user , post.id , post.revision , "Hello" , "New words" , [] )
		self.assertEqual( self.get( post ).live.body , "Words" )
		post = posts.publish( self.store , self.user , post.id )
		self.assertEqual( ( post.live.body , post.opens_at , post.published_at ) , ( "New words" , START + HOUR , START + HOUR ) )

	def test_at_once_and_rescheduling( self ) -> None:
		post = posts.publish( self.store , self.user , self.draft().id , opens_at=START + HOUR )
		post = posts.publish( self.store , self.user , post.id , opens_at=START + 3 * HOUR )
		self.assertEqual( post.published_at , START + 3 * HOUR )
		post = posts.publish( self.store , self.user , post.id , at_once=True )
		self.assertEqual( ( post.opens_at , post.published_at ) , ( None , START ) )
		self.assertEqual( self.open() , [ "hello*" ] )

	def test_taking_a_scheduled_post_down_cancels_it( self ) -> None:
		post = posts.publish( self.store , self.user , self.draft().id , opens_at=START + HOUR )
		posts.unpublish( self.store , self.user , post.id )
		self.now += 2 * HOUR
		self.assertEqual( self.open() , [] )
		self.assertIsNone( self.get( post ).published_at )

	def test_what_cannot_be_scheduled( self ) -> None:
		draft = self.draft()
		self.refused( 400 , posts.publish , self.store , self.user , draft.id , opens_at=START )
		self.refused( 400 , posts.publish , self.store , self.user , draft.id , opens_at=START + timedelta( days=5000 ) )
		self.refused( 409 , posts.publish , self.store , self.user , self.draft( posts.PRIVATE ).id , opens_at=START + HOUR )
		self.refused( 409 , posts.publish , self.store , self.user , self.up().id , opens_at=START + HOUR )

	def test_a_post_that_was_up_keeps_its_first_date( self ) -> None:
		post = self.up()
		self.now += HOUR
		posts.unpublish( self.store , self.user , post.id )
		post = posts.publish( self.store , self.user , post.id , opens_at=START + 5 * HOUR )
		self.assertEqual( post.published_at , START )


class Changing( TimingCase ):
	def test_every_change_happens_once_and_leaves_the_revision( self ) -> None:
		for before in posts.VISIBILITIES:
			for after in posts.VISIBILITIES:
				if before == after:
					continue
				with self.subTest( before=before , after=after ):
					self.now = START
					post = self.up( before )
					post = posts.set_timing( self.store , self.user , post.id , after , START + HOUR )
					self.assertEqual( posts.apply_due( self.store ) , [] )
					self.now += HOUR
					self.assertEqual( posts.apply_due( self.store ) , [ posts.Applied( post.id , self.user , after ) ] )
					self.assertEqual( posts.apply_due( self.store ) , [] )
					found = self.get( post )
					self.assertEqual( ( found.visibility , found.change_to , found.change_at , found.revision ) , ( after , "" , None , post.revision ) )
					self.assertEqual( found.open_to_readers , after != posts.PRIVATE )
					if ( before , after ) == ( posts.PUBLIC , posts.UNLISTED ):
						self.assertNotEqual( found.link , post.link )
						self.assertEqual( found.old_links , [] )
					posts.delete( self.store , self.user , post.id )

	def test_an_overdue_post_is_hidden_until_the_job_runs( self ) -> None:
		for after in ( posts.UNLISTED , posts.PRIVATE ):
			with self.subTest( after=after ):
				self.now = START
				post = self.up()
				posts.set_timing( self.store , self.user , post.id , after , START + HOUR )
				self.assertEqual( len( self.open() ) , 1 )
				self.now += HOUR
				self.assertEqual( self.open() , [] )
				posts.delete( self.store , self.user , post.id )

	def test_an_unlisted_post_about_to_be_public_stays_unlisted_meanwhile( self ) -> None:
		post = self.up( posts.UNLISTED )
		posts.set_timing( self.store , self.user , post.id , posts.PUBLIC , START + HOUR )
		self.now += HOUR
		self.assertEqual( self.open() , [ post.link ] )
		posts.apply_due( self.store )
		self.assertEqual( self.open() , [ "hello*" ] )

	def test_a_duration_counts_from_going_up( self ) -> None:
		draft = self.draft()
		post = posts.set_timing( self.store , self.user , draft.id , posts.PRIVATE , change_after=7200 , delete_after=10800 )
		self.assertEqual( ( post.change_due , post.delete_due ) , ( None , None ) )
		self.now += 100 * HOUR
		self.assertEqual( posts.apply_due( self.store ) , [] )
		post = posts.publish( self.store , self.user , draft.id , opens_at=self.now + HOUR )
		self.assertEqual( post.change_due , self.now + 3 * HOUR )
		post = posts.publish( self.store , self.user , draft.id , at_once=True )
		self.assertEqual( ( post.change_at , post.change_after , post.delete_at ) , ( self.now + 2 * HOUR , None , self.now + 3 * HOUR ) )

	def test_a_duration_on_a_post_that_is_up_counts_from_now( self ) -> None:
		post = self.up()
		self.now += HOUR
		post = posts.set_timing( self.store , self.user , post.id , posts.PRIVATE , change_after=3600 )
		self.assertEqual( post.change_at , START + 2 * HOUR )

	def test_a_duration_after_a_scheduled_start_still_applies( self ) -> None:
		draft = self.draft()
		posts.set_timing( self.store , self.user , draft.id , posts.PRIVATE , change_after=3600 , delete_after=7200 )
		posts.publish( self.store , self.user , draft.id , opens_at=START + HOUR )
		self.now += 2 * HOUR
		self.assertEqual( len( posts.apply_due( self.store ) ) , 1 )
		self.assertEqual( self.get( draft ).visibility , posts.PRIVATE )
		self.now += HOUR
		self.assertEqual( posts.apply_due( self.store ) , [ posts.Applied( draft.id , self.user ) ] )

	def test_the_order_is_checked( self ) -> None:
		draft = self.draft()
		timing = lambda **more: self.refused( 400 , posts.set_timing , self.store , self.user , draft.id , **more )
		timing( change_to=posts.PRIVATE )
		timing( change_at=START + HOUR )
		timing( change_to=posts.PRIVATE , change_at=START + HOUR , change_after=60 )
		timing( delete_at=START + HOUR , delete_after=60 )
		timing( change_to=posts.PRIVATE , change_at=START - HOUR )
		timing( delete_at=START )
		timing( change_to=posts.PRIVATE , change_at=START + 2 * HOUR , delete_at=START + HOUR )
		posts.set_timing( self.store , self.user , draft.id , delete_at=START + 2 * HOUR )
		self.refused( 400 , posts.publish , self.store , self.user , draft.id , opens_at=START + 3 * HOUR )
		self.assertFalse( self.get( draft ).published )

	def test_timing_is_replaced_whole( self ) -> None:
		post = self.up()
		posts.set_timing( self.store , self.user , post.id , posts.PRIVATE , START + HOUR , delete_at=START + 2 * HOUR )
		post = posts.set_timing( self.store , self.user , post.id )
		self.assertEqual( ( post.change_to , post.change_at , post.delete_at ) , ( "" , None , None ) )


class Deleting( TimingCase ):
	def test_it_is_hidden_then_deleted_and_can_be_restored( self ) -> None:
		post = self.up()
		posts.set_timing( self.store , self.user , post.id , delete_at=START + HOUR )
		self.now += HOUR
		self.assertEqual( self.open() , [] )
		self.assertEqual( posts.apply_due( self.store ) , [ posts.Applied( post.id , self.user ) ] )
		self.assertTrue( self.get( post ).deleted )
		posts.restore( self.store , self.user , post.id )
		self.assertEqual( posts.apply_due( self.store ) , [] )
		self.assertEqual( self.open() , [ "hello*" ] )

	def test_deletion_wins_when_both_are_overdue( self ) -> None:
		post = self.up()
		posts.set_timing( self.store , self.user , post.id , posts.PRIVATE , START + HOUR , delete_at=START + 2 * HOUR )
		self.now += 5 * HOUR
		self.assertEqual( posts.apply_due( self.store ) , [ posts.Applied( post.id , self.user ) ] )

	def test_it_is_gone_after_the_undo_window( self ) -> None:
		post = self.up()
		posts.set_timing( self.store , self.user , post.id , delete_at=START + HOUR )
		self.now += HOUR
		posts.apply_due( self.store )
		self.now += HOUR
		self.assertEqual( posts.purge( self.store ) , 1 )
		with self.assertRaises( RestoreGoneError ):
			posts.restore( self.store , self.user , post.id )

	def test_readers_are_told_the_moment_something_changes( self ) -> None:
		post = self.up()
		posts.set_timing( self.store , self.user , post.id , delete_at=START + HOUR )
		before = blogs.generation()
		self.now += HOUR
		posts.apply_due( self.store )
		self.assertGreater( blogs.generation() , before )


class OldRecords( TimingCase ):
	def test_a_record_from_before_timing_loads( self ) -> None:
		post = self.up()
		record = post.to_record()
		for key in ( "opens_at" , "change_to" , "change_at" , "change_after" , "delete_at" , "delete_after" , "sign" ):
			del record[ key ]
		del record[ "live" ][ "signature" ] , record[ "live" ][ "signed_by" ]
		self.store.put( BUCKET_POSTS , post.id , record )
		self.assertEqual( self.get( post ) , post )
		self.assertEqual( self.open() , [ "hello*" ] )


class TheJob( unittest.TestCase ):
	def test_it_runs_in_every_instance_and_says_what_it_did( self ) -> None:
		directory = tempfile.TemporaryDirectory()
		self.addCleanup( directory.cleanup )
		holder , _ = new_holder( self , app_dir=str( Path( directory.name ) / "data" ) )
		holder.get().app_dir.mkdir( parents=True , exist_ok=True )
		manager = instances.Manager.open( holder.get() )
		self.addCleanup( manager.close )
		users.create_user( manager.control , "Owner" , users.ROLE_ADMIN )
		store , release = manager.acquire( manager.create( "One" ).iid )
		self.addCleanup( release )
		user = users.create_user( store , "Writer" , users.ROLE_USER ).id
		soon = datetime.now( timezone.utc ) + timedelta( seconds=30 )
		for title , timing in ( ( "a" , { "change_to": posts.PRIVATE , "change_at": soon } ) , ( "b" , { "delete_at": soon } ) ):
			post = posts.publish( store , user , posts.create( store , user , title , "x" ).id )
			posts.set_timing( store , user , post.id , **timing )
		logger = mock.Mock( enabled=True )
		self.assertEqual( housekeeping.timed_posts( manager , logger )[ 0 ] , "changed 0, deleted 0" )
		with mock.patch( "app.models.posts.utc_now" , lambda: soon ):
			note , errors = housekeeping.timed_posts( manager , logger )
		self.assertEqual( ( note , str( errors ) ) , ( "changed 1, deleted 1" , "" ) )
		self.assertEqual(
			sorted( call.args[ 1 ] for call in logger.for_scope.return_value.system.call_args_list ) ,
			[ "post deleted on schedule" , "post visibility changed on schedule" ] ,
		)


if __name__ == "__main__":
	unittest.main()
