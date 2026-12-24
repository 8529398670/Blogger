"""Your posts: write, publish, and choose who may read them. The rules are in
app/models/posts.py. Everyone sees only their own here, an admin too: someone
else's post answers 404, like one that is not there. What readers get comes
from the public site (app/core/public_socket.py), not from these routes.
"""
from __future__ import annotations

from datetime import datetime , timezone
from typing import Annotated , Any , ClassVar , Literal

from msgspec import Meta
from starlette.requests import Request
from starlette.responses import Response , StreamingResponse

from app.apidocs import PATH , QUERY , Reply , route
from app.apidocs import Request as RequestType
from app.core.logs import KIND_ADMIN
from app.core.security import actor_from
from app.models import RestoreError , blogs , files , images , pgp_keys , post_text , reads , to_iso , utc_now
from app.models import posts as models
from app.routes.admin import OkReply
from app.routes.helpers import DateTime , Dir , Page , Paged , Refused , get_store , match_rows , public_site , restore_refusal , run , sorted_page
from app.routes.logs import audit

Visibility = Literal[ "public" , "unlisted" , "private" ]
ShowViews = Literal[ "" , "show" , "hide" ]


class PostRow( Reply ):
	"""A post on the list, without its text."""

	api_name: ClassVar[ str ] = "PostRow"
	id: str
	title: str
	excerpt: Annotated[ str , Meta( description="The start of the working copy, as plain text." ) ]
	image: Annotated[ str , Meta( description="The file id of the first picture in the working copy, or empty." ) ]
	tags: list[ str ]
	visibility: Visibility
	published: Annotated[ bool , Meta( description="False for a draft, and for a post taken down. True for one waiting for its date (scheduled)." ) ]
	scheduled: Annotated[ bool , Meta( description="Published, and waiting for opens_at." ) ]
	changed: Annotated[ bool , Meta( description="Published, with edits readers do not see until it is published again." ) ]
	link: Annotated[ str , Meta( description="The last part of its address. Empty until it has one; a private post has none." ) ]
	link_chosen: Annotated[ bool , Meta( description="Whether you set the link yourself." ) ]
	url: Annotated[ str , Meta( description="Where readers open it. Empty while nobody but you can." ) ]
	revision: Annotated[ int , Meta( description="Goes up with every change. Send it back when saving." ) ]
	created_at: DateTime
	updated_at: DateTime
	published_at: DateTime | None
	opens_at: Annotated[ DateTime | None , Meta( description="When readers get it. null when it did not wait." ) ]
	change_to: Annotated[ Literal[ "" , "public" , "unlisted" , "private" ] , Meta( description="Who can read it after change_at. Empty when that does not change." ) ]
	change_at: DateTime | None
	change_after: Annotated[ int | None , Meta( description="Seconds after it goes up, for a post that is not up yet." ) ]
	delete_at: Annotated[ DateTime | None , Meta( description="When it deletes itself." ) ]
	delete_after: Annotated[ int | None , Meta( description="Seconds after it goes up, for a post that is not up yet." ) ]
	sign: Annotated[ bool , Meta( description="Whether you want the editor to sign it when you publish." ) ]
	signed: Annotated[ bool , Meta( description="Whether what readers get has a signature." ) ]
	views: Annotated[ int , Meta( description="How often it was opened on the public site, ever. More in GET /api/stats." ) ]
	show_views: Annotated[ ShowViews , Meta( description="Whether readers see that number. Empty is as your blog says." ) ]


class Post( PostRow ):
	api_name: ClassVar[ str ] = "Post"
	body: Annotated[ str , Meta( description="The working copy, as Markdown. Formulas are $...$ or $$...$$, chemistry \\ce{...}." ) ]


def _fields( post: models.Post , home: str , views: int ) -> dict[ str , Any ]:
	return {
		"id": post.id ,
		"title": post.title ,
		"excerpt": post_text.excerpt( post.body ) ,
		"image": post_text.first_image( post.body ) ,
		"tags": post.tags ,
		"visibility": post.visibility ,
		"published": post.published ,
		"changed": post.changed_since_live ,
		"link": post.link ,
		"link_chosen": post.link_chosen ,
		"url": f"{home}/{post.link}" if home and post.open_to_readers else "" ,
		"revision": post.revision ,
		"created_at": to_iso( post.created_at ) ,
		"updated_at": to_iso( post.updated_at ) ,
		"published_at": to_iso( post.published_at ) ,
		"scheduled": post.scheduled( utc_now() ) ,
		"opens_at": to_iso( post.opens_at ) ,
		"change_to": post.change_to ,
		"change_at": to_iso( post.change_due ) ,
		"change_after": post.change_after ,
		"delete_at": to_iso( post.delete_due ) ,
		"delete_after": post.delete_after ,
		"sign": post.sign ,
		"signed": post.live is not None and post.live.signature != "" ,
		"views": views ,
		"show_views": post.show_views ,
	}


def _home( request: Request ) -> str:
	"""The address of the caller's blog, which a post's link goes after, or ""
	when its instance has no public site."""
	blog = blogs.blog_of( get_store( request ) , actor_from( request ).user )
	site = public_site( request )
	return f"{site}/{blog.name}" if site and blog.name else site


def _full( request: Request , post: models.Post ) -> Post:
	return Post( **_fields( post , _home( request ) , reads.views( get_store( request ) , post.user_id , post.id ) ) , body=post.body )


def _me( request: Request ) -> int:
	return actor_from( request ).user.id


def _stale( error: models.StaleError ) -> Refused:
	return Refused( 409 , str( error ) , revision=error.revision )


class PostPath( RequestType ):
	post_id: Annotated[ str , PATH , Meta( description="The post's id, from GET /api/posts (list_posts over MCP)." ) ]


class ListPosts( Page ):
	q: Annotated[ str , QUERY , Meta( description="Keep posts whose title, text or tags contain this, in any case." ) ] = ""
	visibility: Annotated[ Literal[ "public" , "unlisted" , "private" ] , QUERY , Meta( description="Keep only these." ) ] = ""  # type: ignore[assignment]
	state: Annotated[ Literal[ "draft" , "published" , "scheduled" ] , QUERY , Meta( description="Keep only drafts, only what is up, or only what waits for its date." ) ] = ""  # type: ignore[assignment]
	sort: Annotated[ Literal[ "title" , "updated_at" , "published_at" , "views" ] , QUERY , Meta( description="Field to sort the whole list by. Default: last changed first." ) ] = ""  # type: ignore[assignment]
	dir: Dir = ""  # type: ignore[assignment]


class PostsReply( Paged ):
	posts: list[ PostRow ]


@route(
	"GET /api/posts" , summary="List your posts" ,
	tag="Posts" ,
	description="Your posts, drafts included, without their text. next is the offset of the following page, or null on the last one." ,
	mcp="list_posts" , read_only=True ,
)
def list_posts( request: Request , body: ListPosts ) -> PostsReply:
	found = models.of_user( get_store( request ) , _me( request ) )
	if body.visibility:
		found = [ post for post in found if post.visibility == body.visibility ]
	if body.state:
		now = utc_now()
		found = [ post for post in found if body.state == ( "draft" if not post.published else "scheduled" if post.scheduled( now ) else "published" ) ]
	texts = match_rows( [ { "post": post , "title": post.title , "body": post.body , "tags": " ".join( post.tags ) } for post in found ] , body.q , "title" , "body" , "tags" )
	home = _home( request )
	counts = reads.by_post( get_store( request ) , _me( request ) )
	page = sorted_page( [ PostRow( **_fields( text[ "post" ] , home , counts.get( text[ "post" ].id , reads.Numbers() ).views ) ) for text in texts ] , body.sort , body.dir , body )
	return PostsReply( posts=page.pop( "rows" ) , **page )


class CreatePost( RequestType ):
	title: Annotated[ str , Meta( max_length=models.TITLE_MAX ) ] = ""
	body: Annotated[ str , Meta( max_length=models.BODY_MAX , description="Markdown." ) ] = ""
	tags: list[ str ] = []
	visibility: Visibility = "public"
	sign: Annotated[ bool , Meta( description="Whether you want the editor to sign it when you publish." ) ] = True


@route(
	"POST /api/posts" , summary="Start a post" ,
	tag="Posts" , status=201 ,
	description="Makes a draft, which only you can see until it is published. visibility is who may read it then: public (the default), unlisted (anyone with the link) or private (only you)." ,
	reply_description="Created" ,
	mcp="create_post" ,
)
def create_post( request: Request , body: CreatePost ) -> Post:
	post = models.create( get_store( request ) , _me( request ) , body.title , body.body , body.tags , body.visibility , body.sign )
	audit( request , KIND_ADMIN , "post created" , { "post_id": post.id } )
	return _full( request , post )


@route(
	"GET /api/posts/{post_id}" , summary="One of your posts" ,
	tag="Posts" ,
	description="A post with its text: the working copy, which may be ahead of what readers see (changed)." ,
	mcp="get_post" , read_only=True ,
)
def get_post( request: Request , body: PostPath ) -> Post:
	post = models.get( get_store( request ) , body.post_id )
	if post is None or post.deleted or post.user_id != _me( request ):
		raise Refused( 404 , models.NO_SUCH_POST )
	return _full( request , post )


class SavePost( PostPath ):
	revision: Annotated[ int , Meta( description="The revision you read. Answers 409, with the current one, if the post changed since." ) ]
	title: Annotated[ str , Meta( max_length=models.TITLE_MAX ) ]
	body: Annotated[ str , Meta( max_length=models.BODY_MAX , description="Markdown." ) ]
	tags: Annotated[ list[ str ] , Meta( description="All of them: this replaces the list." ) ]
	sign: Annotated[ bool | None , Meta( description="Whether the editor signs it when you publish. Left out, it stays as it is." ) ] = None


@route(
	"POST /api/posts/{post_id}/save" , summary="Save a post's working copy" ,
	tag="Posts" , errors=( 409 , ) ,
	description="Replaces the title, text and tags. Readers of a published post see none of it until it is published again." ,
	mcp="save_post" ,
)
def save_post( request: Request , body: SavePost ) -> Post:
	try:
		post = models.save( get_store( request ) , _me( request ) , body.post_id , body.revision , body.title , body.body , body.tags , body.sign )
	except models.StaleError as error:
		raise _stale( error ) from None
	return _full( request , post )


class SigningText( Reply ):
	text: Annotated[ str , Meta( description="What to sign, as UTF-8, exactly: a detached signature of these bytes." ) ]
	revision: Annotated[ int , Meta( description="Send it with the signature when publishing." ) ]


@route(
	"GET /api/posts/{post_id}/signing-text" , summary="What a post's signature is of" ,
	tag="Posts" ,
	description="The title, tags and text of the working copy as they are signed. Sign it with your PGP key (gpg --armor --detach-sign) and send that to publish. "
	"Pictures are covered by their address alone, not by what they show." ,
	mcp="get_post_signing_text" , read_only=True ,
)
def get_signing_text( request: Request , body: PostPath ) -> SigningText:
	post = models.get( get_store( request ) , body.post_id )
	if post is None or post.deleted or post.user_id != _me( request ):
		raise Refused( 404 , models.NO_SUCH_POST )
	return SigningText( text=post_text.signed_text( post.title , post.tags , post.body ) , revision=post.revision )


class RevertPost( PostPath ):
	revision: Annotated[ int | None , Meta( description="The revision you read. Answers 409, with the current one, if the post changed since." ) ] = None


class PublishPost( RevertPost ):
	opens_at: Annotated[ str | None , Meta( description="When readers get it: an RFC 3339 time with its offset. Left out, a post already waiting keeps its date, and any other goes up now." , extra_json_schema={ "format": "date-time" } ) ] = None
	now: Annotated[ bool , Meta( description="Put a waiting post up at once." ) ] = False
	signature: Annotated[ str , Meta( max_length=pgp_keys.SIGNATURE_MAX , description="An armored, detached PGP signature of the post's signing text. Needs revision and fingerprint. Without one the post is unsigned. It is not checked here: readers check it." ) ] = ""
	fingerprint: Annotated[ str , Meta( max_length=64 , description="Of the key that signed: it has to be your signing key." ) ] = ""


def _time( value: str | None , field: str ) -> datetime | None:
	if value is None:
		return None
	try:
		when = datetime.fromisoformat( value.strip() ).astimezone( timezone.utc ) if datetime.fromisoformat( value.strip() ).tzinfo else None
	except ( ValueError , OverflowError ):
		when = None
	if when is None:
		raise Refused( 400 , f"{field} must be an RFC 3339 time with its offset" )
	return when


@route(
	"POST /api/posts/{post_id}/publish" , summary="Publish a post, or its latest edits" ,
	tag="Posts" , errors=( 409 , ) ,
	description="Makes the working copy what readers get, now or from opens_at. Edits after that need publishing again, before the date too. A private post is still only yours to read." ,
	mcp="publish_post" ,
)
def publish_post( request: Request , body: PublishPost ) -> Post:
	opens_at = _time( body.opens_at , "opens_at" )
	if body.now and opens_at is not None:
		raise Refused( 400 , "give now or opens_at, not both" )
	if body.signature and body.revision is None:
		raise Refused( 400 , "a signature needs the revision it was made for" )
	try:
		post = models.publish( get_store( request ) , _me( request ) , body.post_id , body.revision , opens_at , body.now , pgp_keys.tidy( body.signature ) , body.fingerprint.replace( " " , "" ).upper() )
	except models.StaleError as error:
		raise _stale( error ) from None
	audit( request , KIND_ADMIN , "post scheduled" if post.scheduled( utc_now() ) else "post published" , { "post_id": post.id , "visibility": post.visibility , "opens_at": to_iso( post.opens_at ) , "signed": body.signature != "" } )
	return _full( request , post )


@route(
	"POST /api/posts/{post_id}/unpublish" , summary="Take a post down" ,
	tag="Posts" ,
	description="Back to a draft only you can see, or, for a scheduled post, it does not go up. It keeps its link for when it is published again. A date it changes or is deleted on still counts." ,
	mcp="unpublish_post" ,
)
def unpublish_post( request: Request , body: PostPath ) -> Post:
	post = models.unpublish( get_store( request ) , _me( request ) , body.post_id )
	audit( request , KIND_ADMIN , "post unpublished" , { "post_id": post.id } )
	return _full( request , post )


@route(
	"POST /api/posts/{post_id}/revert" , summary="Drop unpublished edits" ,
	tag="Posts" , errors=( 409 , ) ,
	description="Puts the working copy back to what readers see." ,
	mcp="revert_post" , destructive=True ,
)
def revert_post( request: Request , body: RevertPost ) -> Post:
	try:
		post = models.revert( get_store( request ) , _me( request ) , body.post_id , body.revision )
	except models.StaleError as error:
		raise _stale( error ) from None
	return _full( request , post )


class SetVisibility( PostPath ):
	visibility: Visibility


@route(
	"POST /api/posts/{post_id}/visibility" , summary="Choose who may read a post" ,
	tag="Posts" ,
	description="public: listed on your blog and in feeds. unlisted: anyone with the link, and in no list. private: only you. "
	"A published post made unlisted gets a new random link, and its old ones stop working." ,
	mcp="set_post_visibility" ,
)
def set_visibility( request: Request , body: SetVisibility ) -> Post:
	post = models.set_visibility( get_store( request ) , _me( request ) , body.post_id , body.visibility )
	audit( request , KIND_ADMIN , "post visibility changed" , { "post_id": post.id , "visibility": post.visibility } )
	return _full( request , post )


Seconds = Annotated[ int , Meta( ge=60 , le=int( models.TIMING_MAX.total_seconds() ) , extra={ "error": "a duration is from one minute to ten years, in seconds" } ) ]


class SetTiming( PostPath ):
	change_to: Annotated[ Literal[ "" , "public" , "unlisted" , "private" ] , Meta( description="Who can read it from then on. Empty for no change." ) ] = ""
	change_at: Annotated[ str | None , Meta( description="When: an RFC 3339 time with its offset. This or change_after." , extra_json_schema={ "format": "date-time" } ) ] = None
	change_after: Annotated[ Seconds | None , Meta( description="Seconds after the post goes up, or from now when it is up." ) ] = None
	delete_at: Annotated[ str | None , Meta( description="When it deletes itself: an RFC 3339 time with its offset. This or delete_after." , extra_json_schema={ "format": "date-time" } ) ] = None
	delete_after: Annotated[ Seconds | None , Meta( description="Seconds after the post goes up, or from now when it is up." ) ] = None


@route(
	"POST /api/posts/{post_id}/timing" , summary="Change or delete a post later" ,
	tag="Posts" , errors=( 409 , ) ,
	description="Set when who can read it changes, and when it deletes itself. This replaces both: what is left out is cleared. "
	"A deletion is like one by hand, for good after ten minutes. To put a post up on a date, publish it with opens_at." ,
	mcp="set_post_timing" , destructive=True ,
)
def set_timing( request: Request , body: SetTiming ) -> Post:
	post = models.set_timing(
		get_store( request ) , _me( request ) , body.post_id , body.change_to , _time( body.change_at , "change_at" ) , body.change_after ,
		_time( body.delete_at , "delete_at" ) , body.delete_after ,
	)
	audit( request , KIND_ADMIN , "post timing changed" , { "post_id": post.id , "change_to": post.change_to , "change_at": to_iso( post.change_due ) , "delete_at": to_iso( post.delete_due ) } )
	return _full( request , post )


class SetShowViews( PostPath ):
	show_views: Annotated[ ShowViews , Meta( description="show, hide, or empty for as your blog says." ) ]


@route(
	"POST /api/posts/{post_id}/views" , summary="Show or hide a post's view count" ,
	tag="Posts" ,
	description="Whether readers see how often this post was viewed, whatever your blog says for the rest. It is counted either way." ,
	mcp="set_post_show_views" ,
)
def set_show_views( request: Request , body: SetShowViews ) -> Post:
	post = models.set_show_views( get_store( request ) , _me( request ) , body.post_id , body.show_views )
	audit( request , KIND_ADMIN , "post view count changed" , { "post_id": post.id , "show_views": post.show_views } )
	return _full( request , post )


class SetLink( PostPath ):
	link: Annotated[ str , Meta( max_length=post_text.LINK_MAX , description="Letters, digits, dashes and underscores. Empty for the usual one: from the title, or random when unlisted." ) ]


@route(
	"POST /api/posts/{post_id}/link" , summary="Set a post's link" ,
	tag="Posts" , errors=( 409 , ) ,
	description="The last part of the post's address. A public post's old link redirects to the new one; an unlisted post's old link stops working." ,
	mcp="set_post_link" ,
)
def set_link( request: Request , body: SetLink ) -> Post:
	post = models.set_link( get_store( request ) , _me( request ) , body.post_id , body.link )
	audit( request , KIND_ADMIN , "post link changed" , { "post_id": post.id } )
	return _full( request , post )


@route(
	"POST /api/posts/{post_id}/delete" , summary="Delete a post" ,
	bulk=True ,
	tag="Posts" ,
	description="Readers lose it at once. It can be restored for ten minutes; after that it is gone." ,
	mcp="delete_post" , destructive=True ,
)
def delete_post( request: Request , body: PostPath ) -> OkReply:
	models.delete( get_store( request ) , _me( request ) , body.post_id )
	audit( request , KIND_ADMIN , "post deleted" , { "post_id": body.post_id } )
	return OkReply( ok=True )


@route(
	"POST /api/posts/{post_id}/restore" , summary="Restore a deleted post" ,
	bulk=True ,
	tag="Posts" , errors=( 409 , ) ,
	description="Bring back a post you deleted, as it was, while it is still in the bin." ,
	mcp="restore_post" ,
)
def restore_post( request: Request , body: PostPath ) -> Post:
	try:
		post = models.restore( get_store( request ) , _me( request ) , body.post_id )
	except RestoreError as refused:
		raise restore_refusal( refused ) from None
	audit( request , KIND_ADMIN , "post restored" , { "post_id": post.id } )
	return _full( request , post )


class MediaPath( RequestType ):
	file_id: Annotated[ str , PATH , Meta( description="An uploaded picture's file id." ) ]


@route(
	"GET /media/{file_id}" , summary="One of your pictures" ,
	tag="Posts" , feature="files" , reply_type="image/*" ,
	description="An uploaded PNG, JPEG, GIF or WebP, shown rather than downloaded. Write ![](/media/<file id>) in a post to show it there. Any other file answers 404." ,
	mcp_http="Picture bytes: MCP messages are JSON. files_download_url gives the address of any file." ,
)
async def show_picture( request: Request , body: MediaPath ) -> Response:
	store = get_store( request )
	file = await run( files.get_file , store , body.file_id )
	if file is None or file.user_id != _me( request ):
		raise Refused( 404 , "no such picture" )
	opened = await run( images.open_picture , store , file )
	if opened is None:
		raise Refused( 404 , "no such picture" )
	return StreamingResponse( opened[ 1 ] , media_type=opened[ 0 ] , headers={ "Content-Length": str( file.size ) } )
