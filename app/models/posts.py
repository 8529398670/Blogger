"""Posts, and who may read them.

A post has two texts. title, body and tags at the top of the record are the
working copy, which autosave writes. live is what readers get: publish copies
the working copy into it. So typing in a published post changes nothing for
readers until it is published again.

Visibility:

    public     in feeds, on the blog, in the sitemap. Its link comes from the
               title. A link it had before redirects to it.
    unlisted   anyone with the link, and in no list. The link is random unless
               the author chose one.
    private    its author, in the editor. It has no link.

open_to is the one test for "may someone who is not signed in read this at
this moment". Everything the public site is told goes through it
(app/core/public_socket.py).

Timing: a published post can wait for opens_at before readers get it, change
its visibility once (change_to), and delete itself. The last two are a date, or
a number of seconds after the post goes up; _start_clock makes the second kind
a date. Going up needs nobody to act. The timed-posts job does the other two
(apply_due), and until it has, a post whose time came is hidden from readers.

Making a public post unlisted or private drops its old links, since people and
search engines know them. Every write is one transaction, and every save says
which revision it started from, so two open tabs cannot overwrite each other.
"""
from __future__ import annotations

from dataclasses import dataclass , field
from datetime import datetime , timedelta
from typing import Any

from app.core import encryption
from app.core.db import BUCKET_BLOGS , BUCKET_PGP_KEYS , BUCKET_POSTS , BUCKET_USERS , Record , Store , Transaction
from app.core.error_codes import CODE_CONFLICT , CODE_INVALID , CODE_NOT_FOUND , Coded
from app.models import RestoreGoneError , blogs , deleted_long_ago , from_iso , mark_deleted , post_text , to_iso , unmark_deleted , users , utc_now
from app.models import layouts , pgp_keys , reads
from app.models.user_data import CLASH_SKIP , CopyOptions , IDMap , PartReport , name_key , register_user_data
from app.models.users import User

PUBLIC = "public"
UNLISTED = "unlisted"
PRIVATE = "private"
VISIBILITIES = ( PUBLIC , UNLISTED , PRIVATE )

# Whether readers see how often a post was viewed. Empty is as its blog says.
SHOW = "show"
HIDE = "hide"
SHOW_VIEWS = ( "" , SHOW , HIDE )

TITLE_MAX = 200
# Characters. As JSON it stays under server.body_limit_bytes in any script.
BODY_MAX = 200_000
TAGS_MAX = 12
TAG_MAX = 40
OLD_LINKS_MAX = 20
# How far ahead a date may be, and how long a duration.
TIMING_MAX = timedelta( days=3660 )

NO_SUCH_POST = "no such post"
LINK_RULE = "a link is 1-120 letters, digits, dashes and underscores"

class StaleError( Exception ):
	"""The post was saved somewhere else since the caller read it."""

	def __init__( self , revision: int ) -> None:
		super().__init__( "this post was changed somewhere else" )
		self.revision = revision


@dataclass
class Live:
	"""What readers get."""

	title: str
	body: str
	tags: list[ str ]
	images: list[ str ]
	updated_at: str
	# A detached PGP signature of post_text.signed_text, as its author's browser
	# made it, and the fingerprint of the key. Both empty when unsigned.
	signature: str = ""
	signed_by: str = ""

	def to_record( self ) -> Record:
		return {
			"title": self.title , "body": self.body , "tags": self.tags , "images": self.images , "updated_at": self.updated_at ,
			"signature": self.signature , "signed_by": self.signed_by ,
		}

	@classmethod
	def from_record( cls , record: Record ) -> "Live":
		return cls( record[ "title" ] , record[ "body" ] , list( record[ "tags" ] ) , list( record[ "images" ] ) , record[ "updated_at" ] , record.get( "signature" , "" ) , record.get( "signed_by" , "" ) )


@dataclass
class Post:
	id: str
	user_id: int
	title: str
	body: str
	tags: list[ str ]
	visibility: str
	created_at: datetime
	updated_at: datetime
	revision: int = 1
	published: bool = False
	# When it was first published. It stays when the post is taken down and
	# put back up.
	published_at: datetime | None = None
	live: Live | None = None
	link: str = ""
	# Whether the author chose the link, so it is kept rather than remade.
	link_chosen: bool = False
	old_links: list[ str ] = field( default_factory=list )
	# When readers first get it, or None for as soon as it is published.
	opens_at: datetime | None = None
	# The visibility it changes to, and when: a date, or seconds after it goes up.
	change_to: str = ""
	change_at: datetime | None = None
	change_after: int | None = None
	delete_at: datetime | None = None
	delete_after: int | None = None
	# Whether the author wants it signed when it is published.
	sign: bool = True
	show_views: str = ""
	deleted_at: datetime | None = None
	deleted_by: int | None = None

	@property
	def deleted( self ) -> bool:
		return self.deleted_at is not None

	def up( self , now: datetime ) -> bool:
		"""Published, and past any date it was waiting for."""
		return self.published and self.live is not None and ( self.opens_at is None or self.opens_at <= now )

	def scheduled( self , now: datetime ) -> bool:
		return self.published and self.opens_at is not None and self.opens_at > now

	def _due( self , at: datetime | None , after: int | None ) -> datetime | None:
		if at is None and after is not None and self.opens_at is not None:
			return self.opens_at + timedelta( seconds=after )
		return at

	@property
	def change_due( self ) -> datetime | None:
		"""When its visibility changes, or None while that is not known."""
		return self._due( self.change_at , self.change_after ) if self.change_to else None

	@property
	def delete_due( self ) -> datetime | None:
		return self._due( self.delete_at , self.delete_after )

	def open_to( self , now: datetime ) -> bool:
		"""Whether anyone with the link may read it. The account being live is
		the other half, which public_index checks."""
		if not self.up( now ) or self.deleted or self.link == "" or self.visibility not in ( PUBLIC , UNLISTED ):
			return False
		delete , change = self.delete_due , self.change_due
		if delete is not None and delete <= now:
			return False
		# About to be public: whoever has the link keeps it meanwhile.
		return change is None or change > now or self.change_to in ( PUBLIC , self.visibility )

	@property
	def open_to_readers( self ) -> bool:
		return self.open_to( utc_now() )

	@property
	def listed( self ) -> bool:
		return self.open_to_readers and self.visibility == PUBLIC

	def views_shown( self , blog: blogs.Blog ) -> bool:
		return blog.show_views if self.show_views == "" else self.show_views == SHOW

	@property
	def changed_since_live( self ) -> bool:
		"""Whether the working copy says something readers do not see yet."""
		live = self.live
		return self.published and live is not None and ( self.title , self.body , self.tags ) != ( live.title , live.body , live.tags )

	def to_record( self ) -> Record:
		return {
			"id": self.id ,
			"user_id": self.user_id ,
			"title": self.title ,
			"body": self.body ,
			"tags": self.tags ,
			"visibility": self.visibility ,
			"created_at": to_iso( self.created_at ) ,
			"updated_at": to_iso( self.updated_at ) ,
			"revision": self.revision ,
			"published": self.published ,
			"published_at": to_iso( self.published_at ) ,
			"live": None if self.live is None else self.live.to_record() ,
			"link": self.link ,
			"link_chosen": self.link_chosen ,
			"old_links": self.old_links ,
			"opens_at": to_iso( self.opens_at ) ,
			"change_to": self.change_to ,
			"change_at": to_iso( self.change_at ) ,
			"change_after": self.change_after ,
			"delete_at": to_iso( self.delete_at ) ,
			"delete_after": self.delete_after ,
			"sign": self.sign ,
			"show_views": self.show_views ,
			"deleted_at": to_iso( self.deleted_at ) ,
			"deleted_by": self.deleted_by ,
		}

	@classmethod
	def from_record( cls , record: Record ) -> "Post":
		return cls(
			id=record[ "id" ] ,
			user_id=record[ "user_id" ] ,
			title=record[ "title" ] ,
			body=record[ "body" ] ,
			tags=list( record[ "tags" ] ) ,
			visibility=record[ "visibility" ] ,
			created_at=from_iso( record[ "created_at" ] ) ,  # type: ignore[arg-type]
			updated_at=from_iso( record[ "updated_at" ] ) ,  # type: ignore[arg-type]
			revision=record[ "revision" ] ,
			published=record[ "published" ] ,
			published_at=from_iso( record.get( "published_at" ) ) ,
			live=None if record.get( "live" ) is None else Live.from_record( record[ "live" ] ) ,
			link=record.get( "link" , "" ) ,
			link_chosen=record.get( "link_chosen" , False ) ,
			old_links=list( record.get( "old_links" ) or [] ) ,
			opens_at=from_iso( record.get( "opens_at" ) ) ,
			change_to=record.get( "change_to" , "" ) ,
			change_at=from_iso( record.get( "change_at" ) ) ,
			change_after=record.get( "change_after" ) ,
			delete_at=from_iso( record.get( "delete_at" ) ) ,
			delete_after=record.get( "delete_after" ) ,
			sign=record.get( "sign" , True ) ,
			show_views=record.get( "show_views" , "" ) ,
			deleted_at=from_iso( record.get( "deleted_at" ) ) ,
			deleted_by=record.get( "deleted_by" ) ,
		)


# -- checks ----------------------------------------------------------------


def clean_tags( tags: list[ str ] ) -> list[ str ]:
	"""Trimmed, without repeats (in any case), in the order given."""
	found: dict[ str , str ] = {}
	for tag in tags:
		tag = post_text.clean_tag( tag )
		if tag:
			found.setdefault( tag.lower() , tag )
	if len( found ) > TAGS_MAX:
		raise Coded( 400 , CODE_INVALID , f"a post has at most {TAGS_MAX} tags" )
	if any( len( tag ) > TAG_MAX for tag in found.values() ):
		raise Coded( 400 , CODE_INVALID , f"a tag is at most {TAG_MAX} characters" )
	return list( found.values() )


def check_text( title: str , body: str ) -> None:
	if len( title ) > TITLE_MAX:
		raise Coded( 400 , CODE_INVALID , f"a title is at most {TITLE_MAX} characters" )
	if len( body ) > BODY_MAX:
		raise Coded( 400 , CODE_INVALID , f"a post is at most {BODY_MAX} characters" )


def _links_taken( tx: Transaction , post: Post ) -> set[ str ]:
	"""Every link in use on the post's blog, besides its own."""
	taken: set[ str ] = set()
	for _ , record in tx.all( BUCKET_POSTS ):
		if record[ "user_id" ] == post.user_id and record[ "id" ] != post.id and record.get( "deleted_at" ) is None:
			taken.add( record.get( "link" , "" ) )
			taken.update( record.get( "old_links" ) or [] )
	if blogs.at_root_tx( tx , post.user_id ):
		# Its links are beside the other blogs' names.
		taken |= blogs.names_taken_tx( tx , post.user_id )
	taken.discard( "" )
	return taken


def _link_from_title( tx: Transaction , post: Post ) -> str:
	title = post.live.title if post.live is not None else post.title
	base = post_text.slug_from( title ) or "post"
	taken = _links_taken( tx , post )
	link , number = base , 1
	while link in taken:
		number += 1
		link = f"{base}-{number}"
	return link


def _choose_link( tx: Transaction , post: Post , link: str ) -> None:
	if not post_text.LINK.fullmatch( link ):
		raise Coded( 400 , CODE_INVALID , LINK_RULE )
	if link in _links_taken( tx , post ):
		raise Coded( 409 , CODE_CONFLICT , "another of your posts has that link" )
	post.link , post.link_chosen = link , True


def _settle_link( tx: Transaction , post: Post ) -> None:
	"""Give a published post the link its visibility calls for, if it has
	none. A draft gets one when it is published, from the title it has then."""
	if post.visibility == PRIVATE:
		post.link , post.link_chosen , post.old_links = "" , False , []
	elif post.link == "" and post.published:
		post.link = _link_from_title( tx , post ) if post.visibility == PUBLIC else post_text.random_link()


def _show_to( tx: Transaction , post: Post , visibility: str ) -> None:
	"""Change who may read it, and what that does to its links."""
	before , post.visibility = post.visibility , visibility
	if before == visibility:
		return
	if visibility == UNLISTED and before == PUBLIC and post.published_at is not None:
		# The links people already know stop working, a chosen one too.
		post.link , post.link_chosen , post.old_links = "" , False , []
	elif visibility == PUBLIC and before == UNLISTED and post.link and not post.link_chosen:
		# Whoever has the random link still gets here.
		post.old_links = [ post.link , *post.old_links ][ :OLD_LINKS_MAX ]
		post.link = ""
	_settle_link( tx , post )


# -- timing ------------------------------------------------------------------


def _start_clock( post: Post , start: datetime ) -> None:
	"""Make what happens some time after the post goes up happen on a date."""
	if post.change_after is not None:
		post.change_at , post.change_after = start + timedelta( seconds=post.change_after ) , None
	if post.delete_after is not None:
		post.delete_at , post.delete_after = start + timedelta( seconds=post.delete_after ) , None


def _check_date( at: datetime | None , now: datetime ) -> None:
	if at is None:
		return
	if at <= now:
		raise Coded( 400 , CODE_INVALID , "that time has already passed" )
	if at > now + TIMING_MAX:
		raise Coded( 400 , CODE_INVALID , "that is more than ten years away" )


def _check_order( post: Post , now: datetime ) -> None:
	"""It goes up, then changes, then is deleted. A duration on a draft is
	counted from now, the earliest it could start."""
	start = post.opens_at if post.opens_at is not None and post.opens_at > now else now

	def when( at: datetime | None , after: int | None ) -> datetime | None:
		return at if after is None else start + timedelta( seconds=after )

	change = when( post.change_at , post.change_after ) if post.change_to else None
	delete = when( post.delete_at , post.delete_after )
	if change is not None and change <= start:
		raise Coded( 400 , CODE_INVALID , "who can read it cannot change before it goes up" )
	if delete is not None and delete <= start:
		raise Coded( 400 , CODE_INVALID , "it cannot be deleted before it goes up" )
	if change is not None and delete is not None and delete <= change:
		raise Coded( 400 , CODE_INVALID , "it cannot be deleted before who can read it changes" )


# -- reading -----------------------------------------------------------------


def get( store: Store , post_id: str ) -> Post | None:
	record = store.get( BUCKET_POSTS , post_id )
	return None if record is None else Post.from_record( record )


def of_user( store: Store , user_id: int ) -> list[ Post ]:
	"""An account's posts that are not deleted, last changed first."""
	found = [ Post.from_record( record ) for _ , record in store.all( BUCKET_POSTS ) if record[ "user_id" ] == user_id and record.get( "deleted_at" ) is None ]
	return sorted( found , key=lambda post: post.updated_at , reverse=True )


# -- writing -----------------------------------------------------------------


def create( store: Store , user_id: int , title: str = "" , body: str = "" , tags: list[ str ] | None = None , visibility: str = PUBLIC , sign: bool = True ) -> Post:
	check_text( title , body )
	now = utc_now()
	post = Post(
		id=encryption.url_token( 12 ) ,
		user_id=user_id ,
		title=title.strip() ,
		body=body ,
		tags=clean_tags( tags or [] ) ,
		visibility=visibility ,
		sign=sign ,
		created_at=now ,
		updated_at=now ,
	)
	store.put( BUCKET_POSTS , post.id , post.to_record() )
	return post


class _Editing:
	"""One change to one post: with editing(...) as (tx, post). Raises a 404
	Coded for a post that is not the account's, and StaleError when expect is
	not the revision stored."""

	def __init__( self , store: Store , user_id: int , post_id: str , expect: int | None = None ) -> None:
		self.scope = store.transaction()
		self.user_id , self.post_id , self.expect = user_id , post_id , expect

	def __enter__( self ) -> tuple[ Transaction , Post ]:
		self.tx = self.scope.__enter__()
		try:
			record = self.tx.get( BUCKET_POSTS , self.post_id )
			if record is None or record[ "user_id" ] != self.user_id or record.get( "deleted_at" ) is not None:
				raise Coded( 404 , CODE_NOT_FOUND , NO_SUCH_POST )
			self.post = Post.from_record( record )
			if self.expect is not None and self.expect != self.post.revision:
				raise StaleError( self.post.revision )
		except BaseException as error:
			self.scope.__exit__( type( error ) , error , error.__traceback__ )
			raise
		return self.tx , self.post

	def __exit__( self , kind: Any , error: Any , trace: Any ) -> None:
		if kind is None:
			self.post.revision += 1
			self.tx.put( BUCKET_POSTS , self.post.id , self.post.to_record() )
		self.scope.__exit__( kind , error , trace )
		if kind is None:
			blogs.changed()


def save( store: Store , user_id: int , post_id: str , expect: int , title: str , body: str , tags: list[ str ] , sign: bool | None = None ) -> Post:
	"""The working copy. Readers see none of it until publish."""
	check_text( title , body )
	tags = clean_tags( tags )
	with _Editing( store , user_id , post_id , expect ) as ( _ , post ):
		post.title , post.body , post.tags = title.strip() , body , tags
		post.sign = post.sign if sign is None else sign
		post.updated_at = utc_now()
	return post


def publish(
	store: Store , user_id: int , post_id: str , expect: int | None = None ,
	opens_at: datetime | None = None , at_once: bool = False , signature: str = "" , signed_by: str = "" ,
) -> Post:
	"""Make the working copy what readers get: from opens_at, when that is
	given. A post already waiting for a date keeps it unless at_once. Without a
	signature it is unsigned, whatever it was before."""
	with _Editing( store , user_id , post_id , expect ) as ( tx , post ):
		if not post.title and not post.body.strip():
			raise Coded( 400 , CODE_INVALID , "there is nothing in this post yet" )
		now = utc_now()
		was_up = post.up( now )
		if opens_at is not None:
			if was_up:
				raise Coded( 409 , CODE_CONFLICT , "this post is already published; take it down to schedule it" )
			if post.visibility == PRIVATE:
				raise Coded( 409 , CODE_CONFLICT , "a private post has nobody to go up for; make it public or unlisted first" )
			_check_date( opens_at , now )
			post.opens_at = opens_at
			_check_order( post , now )
		elif at_once or not post.published:
			post.opens_at = None
		if signature:
			pgp_keys.check_signature_tx( tx , user_id , signature , signed_by )
		post.live = Live( post.title , post.body , post.tags , post_text.image_ids( post.body ) , to_iso( now ) or "" , signature , signed_by if signature else "" )
		post.published = True
		if not was_up and post.up( now ):
			_start_clock( post , now )
		if post.published_at is None or post.published_at > now:
			post.published_at = post.opens_at or now
		blogs.ensure_tx( tx , user_id )
		_settle_link( tx , post )
	return post


def unpublish( store: Store , user_id: int , post_id: str ) -> Post:
	"""Take it down, or stop it going up. It keeps its link, for when it goes
	back up, and what was to happen to it on a date still does."""
	with _Editing( store , user_id , post_id ) as ( _ , post ):
		now = utc_now()
		if post.scheduled( now ):
			if post.published_at is not None and post.published_at > now:
				post.published_at = None
		elif post.opens_at is not None:
			_start_clock( post , post.opens_at )
		post.published , post.opens_at = False , None
	return post


def set_timing(
	store: Store , user_id: int , post_id: str , change_to: str = "" , change_at: datetime | None = None , change_after: int | None = None ,
	delete_at: datetime | None = None , delete_after: int | None = None ,
) -> Post:
	"""When its visibility changes and when it is deleted, both replaced."""
	if change_to and ( change_at is None ) == ( change_after is None ):
		raise Coded( 400 , CODE_INVALID , "change_to needs change_at or change_after, and not both" )
	if not change_to and not ( change_at is None and change_after is None ):
		raise Coded( 400 , CODE_INVALID , "change_at and change_after need change_to" )
	if delete_at is not None and delete_after is not None:
		raise Coded( 400 , CODE_INVALID , "give delete_at or delete_after, not both" )
	with _Editing( store , user_id , post_id ) as ( _ , post ):
		now = utc_now()
		_check_date( change_at , now )
		_check_date( delete_at , now )
		post.change_to , post.change_at , post.change_after = change_to , change_at , change_after
		post.delete_at , post.delete_after = delete_at , delete_after
		_check_order( post , now )
		if post.up( now ):
			_start_clock( post , now )
	return post


@dataclass
class Applied:
	"""One thing apply_due did. visibility is empty for a deletion."""

	post_id: str
	user_id: int
	visibility: str = ""


def _overdue( post: Post , now: datetime ) -> bool:
	return not post.deleted and any( due is not None and due <= now for due in ( post.change_due , post.delete_due ) )


def apply_due( store: Store ) -> list[ Applied ]:
	"""Change or delete every post whose time has come. The revision stays: it
	guards the words, and an open editor would take a new one for someone
	else's edit."""
	now = utc_now()
	waiting = [ key for key , record in store.all( BUCKET_POSTS ) if _overdue( Post.from_record( record ) , now ) ]
	done: list[ Applied ] = []
	for post_id in waiting:
		with store.transaction() as tx:
			record = tx.get( BUCKET_POSTS , post_id )
			post = None if record is None else Post.from_record( record )
			if post is None or not _overdue( post , now ):
				continue
			if post.delete_due is not None and post.delete_due <= now:
				record = post.to_record()
				mark_deleted( record , post.user_id )
				applied = Applied( post.id , post.user_id )
			else:
				if post.opens_at is not None:
					_start_clock( post , post.opens_at )
				applied = Applied( post.id , post.user_id , post.change_to )
				_show_to( tx , post , post.change_to )
				post.change_to , post.change_at = "" , None
				record = post.to_record()
			tx.put( BUCKET_POSTS , post.id , record )
		done.append( applied )
	if done:
		blogs.changed()
	return done


def revert( store: Store , user_id: int , post_id: str , expect: int | None = None ) -> Post:
	"""Throw away the working copy for what readers see."""
	with _Editing( store , user_id , post_id , expect ) as ( _ , post ):
		if post.live is None:
			raise Coded( 409 , CODE_CONFLICT , "this post has not been published" )
		post.title , post.body , post.tags = post.live.title , post.live.body , list( post.live.tags )
		post.updated_at = utc_now()
	return post


def set_visibility( store: Store , user_id: int , post_id: str , visibility: str ) -> Post:
	with _Editing( store , user_id , post_id ) as ( tx , post ):
		_show_to( tx , post , visibility )
	return post


def set_show_views( store: Store , user_id: int , post_id: str , show_views: str ) -> Post:
	"""At once, for readers too: it is not part of the text."""
	with _Editing( store , user_id , post_id ) as ( _ , post ):
		post.show_views = show_views
	return post


def set_link( store: Store , user_id: int , post_id: str , link: str ) -> Post:
	"""The author's own link, or the usual one again for an empty link."""
	link = link.strip()
	with _Editing( store , user_id , post_id ) as ( tx , post ):
		if post.visibility == PRIVATE:
			raise Coded( 409 , CODE_CONFLICT , "a private post has no link" )
		before = post.link
		if link:
			_choose_link( tx , post , link )
		else:
			post.link , post.link_chosen = "" , False
			_settle_link( tx , post )
		if post.visibility == PUBLIC and post.published_at is not None and before and before != post.link:
			post.old_links.insert( 0 , before )
		post.old_links = [ old for old in post.old_links if old != post.link ][ :OLD_LINKS_MAX ]
	return post


def delete( store: Store , user_id: int , post_id: str ) -> None:
	with _Editing( store , user_id , post_id ) as ( _ , post ):
		record = post.to_record()
		mark_deleted( record , user_id )
		post.deleted_at , post.deleted_by = from_iso( record[ "deleted_at" ] ) , user_id


def restore( store: Store , user_id: int , post_id: str ) -> Post:
	"""Undo delete, within the undo window. A link another post took
	meanwhile is made again. Raises a RestoreError when it may not happen."""
	with store.transaction() as tx:
		record = tx.get( BUCKET_POSTS , post_id )
		if record is None or record[ "user_id" ] != user_id:
			raise RestoreGoneError()
		unmark_deleted( record , user_id , False , None )
		post = Post.from_record( record )
		if post.delete_due is not None and post.delete_due <= utc_now():
			# Or the next pass would delete it again.
			post.delete_at = post.delete_after = None
		taken = _links_taken( tx , post )
		post.old_links = [ old for old in post.old_links if old not in taken ]
		if post.link in taken:
			post.link , post.link_chosen = "" , False
			_settle_link( tx , post )
		post.revision += 1
		tx.put( BUCKET_POSTS , post.id , post.to_record() )
	blogs.changed()
	return post


def purge( store: Store ) -> int:
	"""For housekeeping: posts past their undo window, and what an account
	that is gone left behind."""
	accounts = { user.id for user in users.list_users( store ) }
	removed = store.delete_where( BUCKET_POSTS , lambda _key , record: deleted_long_ago( record ) or record[ "user_id" ] not in accounts )
	removed += store.delete_where( BUCKET_BLOGS , lambda _key , record: record[ "user_id" ] not in accounts )
	if removed:
		blogs.changed()
	reads.purge( store )
	return removed


# -- what the public site may see ----------------------------------------------


@dataclass
class Shelf:
	"""One live blog and the posts readers may open on it."""

	blog: blogs.Blog
	author: str
	# Public ones, newest first.
	listed: list[ Post ] = field( default_factory=list )
	by_link: dict[ str , Post ] = field( default_factory=dict )
	# An old link, and the link it redirects to.
	moved: dict[ str , str ] = field( default_factory=dict )


@dataclass
class PublicIndex:
	shelves: dict[ str , Shelf ] = field( default_factory=dict )
	# An old blog name, and the name it redirects to.
	moved: dict[ str , str ] = field( default_factory=dict )
	listed: list[ tuple[ Shelf , Post ] ] = field( default_factory=list )
	# The images in a post readers may open, or in a blog's published layout,
	# with whose it is: an image is
	# only shown when it is that author's own file. No other file is reachable.
	images: dict[ str , set[ int ] ] = field( default_factory=dict )
	# Public signing keys, by fingerprint, of the accounts with a blog; and the
	# one each blog signs with now, by the blog's name.
	keys: dict[ str , str ] = field( default_factory=dict )
	current_key: dict[ str , str ] = field( default_factory=dict )
	# When some post next goes up, changes or is deleted: this index is wrong
	# from then on.
	good_until: datetime | None = None


def public_index( store: Store ) -> PublicIndex:
	"""Everything a reader may be shown, and nothing else: the posts that are
	open_to_readers, on blogs whose account is live."""
	index = PublicIndex()
	by_user: dict[ int , Shelf ] = {}
	now = utc_now()
	with store.reading() as tx:
		accounts = { record[ "id" ]: User.from_record( record ) for _ , record in tx.all( BUCKET_USERS ) }
		for _ , record in tx.all( BUCKET_BLOGS ):
			user = accounts.get( record[ "user_id" ] )
			if user is None or user.disabled:
				continue
			shelf = Shelf( blogs.Blog.from_record( record ) , user.display_name )
			for image in layouts.image_ids( shelf.blog.layout_live ) if shelf.blog.layout_live else ():
				index.images.setdefault( image , set() ).add( user.id )
			by_user[ user.id ] = index.shelves[ shelf.blog.name ] = shelf
			for old in shelf.blog.old_names:
				index.moved[ old ] = shelf.blog.name
		for name in index.shelves:
			index.moved.pop( name , None )
		for _ , record in tx.all( BUCKET_PGP_KEYS ):
			key , owner = pgp_keys.SigningKey.from_record( record ) , by_user.get( record[ "user_id" ] )
			if owner is None:
				continue
			index.keys.update( key.old )
			if key.fingerprint:
				index.keys[ key.fingerprint ] = key.public_key
			if key.current:
				index.current_key[ owner.blog.name ] = key.fingerprint
		for _ , record in tx.all( BUCKET_POSTS ):
			post = Post.from_record( record )
			for due in ( post.opens_at , post.change_due , post.delete_due ):
				if due is not None and due > now and ( index.good_until is None or due < index.good_until ):
					index.good_until = due
			found = by_user.get( post.user_id )
			if found is None or not post.open_to( now ):
				continue
			found.by_link[ post.link ] = post
			if post.visibility == PUBLIC:
				for old in post.old_links:
					found.moved[ old ] = post.link
				found.listed.append( post )
			for image in post.live.images:  # type: ignore[union-attr]
				index.images.setdefault( image , set() ).add( post.user_id )
	for shelf in by_user.values():
		shelf.listed.sort( key=lambda post: ( post.published_at , post.id ) , reverse=True )
		index.listed.extend( ( shelf , post ) for post in shelf.listed )
	index.listed.sort( key=lambda pair: ( pair[ 1 ].published_at , pair[ 1 ].id ) , reverse=True )
	return index


# -- an account's copy, and its move to another instance -----------------------


def _add( tx: Transaction , to_user: User , source: Any , ids: IDMap , options: CopyOptions ) -> PartReport:
	"""Each of source's posts made one of to_user's, pointing at the copies of
	its images (the files part runs first). A title already there is a clash
	only in name: posts may share one, so only skip leaves it out."""
	from app.models.transfer import BadBundleError

	report = PartReport()
	titles = { name_key( record[ "title" ] ) for _ , record in tx.all( BUCKET_POSTS ) if record[ "user_id" ] == to_user.id and record.get( "deleted_at" ) is None }
	for record in source:
		if record.get( "deleted_at" ) is not None:
			report.skipped += 1
			continue
		try:
			post = Post.from_record( record )
			texts = [ post.title , post.body , *post.tags , post.link , *post.old_links ]
			if post.live is not None:
				texts += [ post.live.title , post.live.body , *post.live.tags ]
			if post.visibility not in VISIBILITIES or not all( isinstance( text , str ) for text in texts ):
				raise ValueError( "not a post" )
			if post.show_views not in SHOW_VIEWS:
				raise ValueError( "not a post" )
			if post.change_to not in ( "" , *VISIBILITIES ) or any( type( after ) is not int for after in ( post.change_after , post.delete_after ) if after is not None ):
				raise ValueError( "not a post" )
			if any( at.tzinfo is None for at in ( post.opens_at , post.change_at , post.delete_at ) if at is not None ):
				raise ValueError( "not a post" )
			check_text( post.title , post.body )
			post.tags = clean_tags( post.tags )
			if post.live is not None:
				check_text( post.live.title , post.live.body )
				# Its pictures get new addresses below, so the signature would
				# not match, and the key may be somebody else's.
				post.live.signature = post.live.signed_by = ""
				post.live.tags = clean_tags( post.live.tags )
		except ( KeyError , TypeError , ValueError , AttributeError , Coded ):
			raise BadBundleError( "a posts record is not a post" ) from None
		if post.title and name_key( post.title ) in titles:
			report.clash( post.title )
			if options.on_name_clash == CLASH_SKIP:
				report.skipped += 1
				continue
		old_id = post.id
		mentioned = post_text.image_ids( post.body ) + ( post_text.image_ids( post.live.body ) if post.live is not None else [] )
		copies = { image: str( ids.get( "files" , image , image ) ) for image in mentioned }
		post.id , post.user_id , post.revision = encryption.url_token( 12 ) , to_user.id , 1
		post.body = post_text.replace_images( post.body , copies )
		if post.live is not None:
			post.live.body = post_text.replace_images( post.live.body , copies )
			post.live.images = post_text.image_ids( post.live.body )
		taken = _links_taken( tx , post )
		post.old_links = [ old for old in post.old_links if post_text.LINK.fullmatch( old ) and old not in taken ]
		if post.link in taken or not post_text.LINK.fullmatch( post.link ):
			post.link , post.link_chosen = "" , False
		_settle_link( tx , post )
		tx.put( BUCKET_POSTS , post.id , post.to_record() )
		ids.set( "posts" , old_id , post.id )
		report.copied += 1
	tx.after_commit( blogs.changed )
	return report


def _copy( tx: Transaction , from_user: User , to_user: User , ids: IDMap , options: CopyOptions ) -> PartReport:
	theirs = [ record for _ , record in tx.all( BUCKET_POSTS ) if record[ "user_id" ] == from_user.id and record.get( "deleted_at" ) is None ]
	return _add( tx , to_user , theirs , ids , options )


def _export( tx: Transaction , user: User , out: Any ) -> None:
	for _ , record in tx.all( BUCKET_POSTS ):
		if record[ "user_id" ] == user.id and record.get( "deleted_at" ) is None:
			out.write( record )


def _import( tx: Transaction , user: User , reader: Any , ids: IDMap , options: CopyOptions ) -> PartReport:
	return _add( tx , user , reader , ids , options )


def _left( tx: Transaction , user: User ) -> None:
	tx.delete_where( BUCKET_POSTS , lambda _key , record: record[ "user_id" ] == user.id )
	tx.after_commit( blogs.changed )


register_user_data( "posts" , _copy , export=_export , import_=_import , left=_left , not_mirrored="a post is on one blog, at one address" )
reads.register()
