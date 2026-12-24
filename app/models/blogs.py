"""Blogs. Every account has one, at /<name> on the public site.

The record is keyed by the account's id. An account that has never saved its
blog's settings or published has no record yet: blog_of answers what it would
get, and ensure_tx writes that down the first time something needs it.

The owner's blog may have no name (ROOT): it is then at / itself, and its posts
at /<link>. No other blog can have the name of one of those links, nor one of
those posts the name of a blog.

Its layout (app/models/layouts.py) is two: layout is the draft the Layout
screen saves, layout_live what readers get, and either is None while there is
nothing of its own in it.

A blog that changes its name keeps the old one, so links to it still arrive
(find_tx), and nobody else can take it.
"""
from __future__ import annotations

import re
import threading
from dataclasses import dataclass , field
from typing import Any

from app.core.db import BUCKET_BLOGS , BUCKET_FILES , BUCKET_POSTS , BUCKET_USERS , Record , Store , Transaction
from app.core.error_codes import CODE_CONFLICT , CODE_INVALID , Coded
from app.models import files , images , layouts , to_iso , utc_now
from app.models.post_text import slug_from
from app.models.user_data import CopyOptions , IDMap , PartReport , register_user_data
from app.models.users import User , owner_id_tx

NAME = re.compile( r"[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])" )
NAME_RULE = "a blog's name is 2-40 lowercase letters, digits and dashes, and starts and ends with a letter or digit"
ROOT = ""
TITLE_MAX = 120
DESCRIPTION_MAX = 500
OLD_NAMES_MAX = 10

# The public site's own paths, and words that would read as part of it.
RESERVED = frozenset( {
	"about" , "admin" , "api" , "app" , "assets" , "blog" , "blogs" , "css" , "feed" , "feeds" , "font" , "fonts" , "health" ,
	"help" , "home" , "icon" , "icons" , "images" , "img" , "index" , "js" , "legal" , "login" , "logout" , "media" , "new" ,
	"page" , "post" , "posts" , "privacy" , "robots" , "rss" , "search" , "settings" , "sign-in" , "signin" , "signup" ,
	"sitemap" , "static" , "tag" , "tags" , "terms" , "theme" , "user" , "users" , "vendor" , "write" , "www" ,
} )


# Counts every write to a post or blog in this process, so what is worked out
# from them (public_socket's index) knows when to look again.
_generation = 0
_generation_lock = threading.Lock()


def generation() -> int:
	return _generation


def changed() -> None:
	global _generation
	with _generation_lock:
		_generation += 1


@dataclass
class Blog:
	user_id: int
	name: str
	title: str
	description: str = ""
	old_names: list[ str ] = field( default_factory=list )
	created_at: str = ""
	# Whether readers see how often the blog and its posts were viewed. A post
	# can say otherwise (posts.Post.show_views).
	show_views: bool = True
	layout: layouts.Layout | None = None
	layout_live: layouts.Layout | None = None
	layout_revision: int = 0

	@property
	def draft( self ) -> layouts.Layout:
		return self.layout or self.live_layout

	@property
	def live_layout( self ) -> layouts.Layout:
		return self.layout_live or layouts.standard()

	def to_record( self ) -> Record:
		return {
			"id": self.user_id ,
			"user_id": self.user_id ,
			"name": self.name ,
			"title": self.title ,
			"description": self.description ,
			"old_names": self.old_names ,
			"created_at": self.created_at ,
			"show_views": self.show_views ,
			"layout": self.layout ,
			"layout_live": self.layout_live ,
			"layout_revision": self.layout_revision ,
		}

	@classmethod
	def from_record( cls , record: Record ) -> "Blog":
		return cls(
			user_id=record[ "user_id" ] ,
			name=record[ "name" ] ,
			title=record.get( "title" , "" ) ,
			description=record.get( "description" , "" ) ,
			old_names=list( record.get( "old_names" ) or [] ) ,
			created_at=record.get( "created_at" , "" ) ,
			show_views=record.get( "show_views" , True ) ,
			layout=record.get( "layout" ) ,
			layout_live=record.get( "layout_live" ) ,
			layout_revision=record.get( "layout_revision" , 0 ) ,
		)


def at_root_tx( tx: Transaction , user_id: int ) -> bool:
	record = tx.get( BUCKET_BLOGS , user_id )
	return record is not None and record[ "name" ] == ROOT


def names_taken_tx( tx: Transaction , besides: int ) -> set[ str ]:
	"""Every first part of an address that is not the account's to use."""
	taken = set( RESERVED )
	for _ , record in tx.all( BUCKET_BLOGS ):
		if record[ "user_id" ] != besides:
			taken.add( record[ "name" ] )
			taken.update( record.get( "old_names" ) or [] )
			if record[ "name" ] == ROOT:
				taken.update( _links_tx( tx , record[ "user_id" ] ) )
	return taken


def _links_tx( tx: Transaction , user_id: int ) -> set[ str ]:
	"""The links of an account's posts, old ones too."""
	links: set[ str ] = set()
	for _ , record in tx.all( BUCKET_POSTS ):
		if record[ "user_id" ] == user_id and record.get( "deleted_at" ) is None:
			links.update( [ record.get( "link" ) or "" , *( record.get( "old_links" ) or [] ) ] )
	links.discard( "" )
	return links


def _check_root_tx( tx: Transaction , user_id: int ) -> None:
	if owner_id_tx( tx ) != user_id:
		raise Coded( 400 , CODE_INVALID , "only the owner's blog can have an empty address" )
	if any( record[ "name" ] == ROOT and record[ "user_id" ] != user_id for _ , record in tx.all( BUCKET_BLOGS ) ):
		raise Coded( 409 , CODE_CONFLICT , "another blog already has the empty address" )
	both = sorted( _links_tx( tx , user_id ) & names_taken_tx( tx , user_id ) )
	if both:
		raise Coded( 409 , CODE_CONFLICT , f"one of your posts has the link \"{both[ 0 ]}\", which is another blog's address or one of the site's own; change that link first" )


def _free_name( tx: Transaction , user_id: int , wanted: str ) -> str:
	base = slug_from( wanted , 34 )
	if len( base ) < 2:
		base = f"blog-{user_id}"
	taken = names_taken_tx( tx , user_id )
	name , number = base , 1
	while name in taken:
		number += 1
		name = f"{base}-{number}"
	return name


def of_tx( tx: Transaction , user: User ) -> tuple[ Blog , bool ]:
	"""An account's blog, and whether it is written down yet."""
	record = tx.get( BUCKET_BLOGS , user.id )
	if record is not None:
		return Blog.from_record( record ) , True
	return Blog( user.id , _free_name( tx , user.id , user.display_name ) , user.display_name ) , False


def blog_of( store: Store , user: User ) -> Blog:
	with store.reading() as tx:
		return of_tx( tx , user )[ 0 ]


def ensure_tx( tx: Transaction , user_id: int ) -> Blog:
	"""The account's blog, written down if this is the first need of it."""
	record = tx.get( BUCKET_USERS , user_id )
	if record is None:
		raise Coded( 404 , "not_found" , "no such user" )
	blog , kept = of_tx( tx , User.from_record( record ) )
	if not kept:
		blog.created_at = to_iso( utc_now() ) or ""
		tx.put( BUCKET_BLOGS , user_id , blog.to_record() )
	return blog


def save( store: Store , user_id: int , name: str | None , title: str | None , description: str | None , show_views: bool | None = None ) -> Blog:
	"""Change what is given. A new name keeps the old one pointing here."""
	with store.transaction() as tx:
		blog = ensure_tx( tx , user_id )
		if name is not None and name != blog.name:
			if name == ROOT:
				_check_root_tx( tx , user_id )
			elif not NAME.fullmatch( name ):
				raise Coded( 400 , CODE_INVALID , NAME_RULE )
			elif name in names_taken_tx( tx , user_id ):
				raise Coded( 409 , CODE_CONFLICT , "that blog name is taken" )
			blog.old_names = [ old for old in [ blog.name , *blog.old_names ] if old != name ][ :OLD_NAMES_MAX ]
			blog.name = name
		if title is not None:
			blog.title = title.strip()[ :TITLE_MAX ]
		if description is not None:
			blog.description = description.strip()[ :DESCRIPTION_MAX ]
		if show_views is not None:
			blog.show_views = show_views
		tx.put( BUCKET_BLOGS , user_id , blog.to_record() )
	changed()
	return blog


# -- its layout ----------------------------------------------------------------


def _check_pictures( store: Store , user_id: int , layout: layouts.Layout , known: set[ str ] ) -> None:
	"""A picture new to the layout has to be the account's own, and a picture.
	One already in it may have been deleted since: readers are not shown it."""
	for image in layouts.picked_images( layout ):
		if image in known:
			continue
		file = files.get_file( store , image )
		opened = images.open_picture( store , file ) if file is not None and file.user_id == user_id else None
		if opened is None:
			raise Coded( 400 , CODE_INVALID , f"{image} is not one of your pictures" )
		opened[ 1 ].close()  # type: ignore[attr-defined]


def _layout_tx( tx: Transaction , user_id: int , expect: int | None ) -> Blog:
	blog = ensure_tx( tx , user_id )
	if expect is not None and expect != blog.layout_revision:
		raise layouts.StaleError( blog.layout_revision )
	return blog


def save_layout( store: Store , user_id: int , expect: int , layout: Any ) -> Blog:
	"""The draft. Readers see none of it until publish_layout."""
	wanted = layouts.clean( layout )
	with store.reading() as tx:
		record = tx.get( BUCKET_BLOGS , user_id )
	known = set( layouts.picked_images( Blog.from_record( record ).draft ) ) if record is not None else set()
	_check_pictures( store , user_id , wanted , known )
	with store.transaction() as tx:
		blog = _layout_tx( tx , user_id , expect )
		blog.layout = None if wanted == blog.live_layout else wanted
		blog.layout_revision += 1
		tx.put( BUCKET_BLOGS , user_id , blog.to_record() )
	return blog


def publish_layout( store: Store , user_id: int , expect: int | None = None ) -> Blog:
	"""Make the draft what readers get."""
	with store.transaction() as tx:
		blog = _layout_tx( tx , user_id , expect )
		blog.layout_live = None if blog.draft == layouts.standard() else blog.draft
		blog.layout = None
		blog.layout_revision += 1
		tx.put( BUCKET_BLOGS , user_id , blog.to_record() )
	changed()
	return blog


def revert_layout( store: Store , user_id: int , expect: int | None = None ) -> Blog:
	"""Throw away the draft for what readers see."""
	with store.transaction() as tx:
		blog = _layout_tx( tx , user_id , expect )
		blog.layout = None
		blog.layout_revision += 1
		tx.put( BUCKET_BLOGS , user_id , blog.to_record() )
	return blog


# -- an account's copy, and its move to another instance -----------------------


def _layout_copy( tx: Transaction , to_user: User , layout: Any , ids: IDMap ) -> layouts.Layout | None:
	"""A layout with its pictures pointed at to_user's copies (the files part
	runs first). One with no copy is left out."""
	from app.models.transfer import BadBundleError

	if layout is None:
		return None
	try:
		wanted = layouts.clean( layout )
	except Coded:
		raise BadBundleError( "a blog's layout is not one" ) from None

	def theirs( image: str ) -> str:
		copy = str( ids.get( "files" , image , "" ) or "" )
		record = tx.get( BUCKET_FILES , copy ) if copy else None
		return copy if record is not None and record[ "user_id" ] == to_user.id else ""

	return layouts.replace_images( wanted , theirs )


def _add( tx: Transaction , to_user: User , record: dict[ str , Any ] , ids: IDMap ) -> PartReport:
	"""The source's blog made to_user's, unless they have one: theirs stays."""
	report = PartReport()
	if tx.get( BUCKET_BLOGS , to_user.id ) is not None:
		report.skipped = 1
		return report
	name , title , description = ( str( record.get( key ) or "" ) for key in ( "name" , "title" , "description" ) )
	made = Blog(
		user_id=to_user.id ,
		name=_free_name( tx , to_user.id , name or to_user.display_name ) ,
		title=title[ :TITLE_MAX ] or to_user.display_name ,
		description=description[ :DESCRIPTION_MAX ] ,
		created_at=to_iso( utc_now() ) or "" ,
		show_views=record.get( "show_views" , True ) is not False ,
		layout=_layout_copy( tx , to_user , record.get( "layout" ) , ids ) ,
		layout_live=_layout_copy( tx , to_user , record.get( "layout_live" ) , ids ) ,
	)
	tx.put( BUCKET_BLOGS , to_user.id , made.to_record() )
	tx.after_commit( changed )
	report.copied = 1
	return report


def _copy( tx: Transaction , from_user: User , to_user: User , ids: IDMap , options: CopyOptions ) -> PartReport:
	record = tx.get( BUCKET_BLOGS , from_user.id )
	return PartReport() if record is None else _add( tx , to_user , record , ids )


def _export( tx: Transaction , user: User , out: Any ) -> None:
	record = tx.get( BUCKET_BLOGS , user.id )
	if record is not None:
		out.write( record )


def _import( tx: Transaction , user: User , reader: Any , ids: IDMap , options: CopyOptions ) -> PartReport:
	total = PartReport()
	for record in reader:
		report = _add( tx , user , record , ids )
		total.copied += report.copied
		total.skipped += report.skipped
	return total


def _left( tx: Transaction , user: User ) -> None:
	tx.delete( BUCKET_BLOGS , user.id )


register_user_data( "blogs" , _copy , export=_export , import_=_import , left=_left , not_mirrored="a blog has one address and one author" )
