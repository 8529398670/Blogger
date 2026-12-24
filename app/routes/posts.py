"""Your posts: write, publish, and choose who may read them. The rules are in
app/models/posts.py. Everyone sees only their own here, an admin too: someone
else's post answers 404, like one that is not there. What readers get comes
from the public site (app/core/public_socket.py), not from these routes.
"""
from __future__ import annotations

from typing import Annotated , Any , ClassVar , Literal

from msgspec import Meta
from starlette.requests import Request
from starlette.responses import Response , StreamingResponse

from app.apidocs import PATH , QUERY , Reply , route
from app.apidocs import Request as RequestType
from app.core.logs import KIND_ADMIN
from app.core.security import actor_from
from app.models import RestoreError , blogs , files , images , post_text , to_iso
from app.models import posts as models
from app.routes.admin import OkReply
from app.routes.helpers import DateTime , Dir , Page , Paged , Refused , get_config , get_store , match_rows , restore_refusal , run , sorted_page
from app.routes.logs import audit

Visibility = Literal[ "public" , "unlisted" , "private" ]


class PostRow( Reply ):
	"""A post on the list, without its text."""

	api_name: ClassVar[ str ] = "PostRow"
	id: str
	title: str
	excerpt: Annotated[ str , Meta( description="The start of the working copy, as plain text." ) ]
	tags: list[ str ]
	visibility: Visibility
	published: Annotated[ bool , Meta( description="False for a draft, and for a post taken down." ) ]
	changed: Annotated[ bool , Meta( description="Published, with edits readers do not see until it is published again." ) ]
	link: Annotated[ str , Meta( description="The last part of its address. Empty until it has one; a private post has none." ) ]
	link_chosen: Annotated[ bool , Meta( description="Whether you set the link yourself." ) ]
	url: Annotated[ str , Meta( description="Where readers open it. Empty while nobody but you can." ) ]
	revision: Annotated[ int , Meta( description="Goes up with every change. Send it back when saving." ) ]
	created_at: DateTime
	updated_at: DateTime
	published_at: DateTime | None


class Post( PostRow ):
	api_name: ClassVar[ str ] = "Post"
	body: Annotated[ str , Meta( description="The working copy, as Markdown. Formulas are $...$ or $$...$$, chemistry \\ce{...}." ) ]


def _fields( post: models.Post , home: str ) -> dict[ str , Any ]:
	return {
		"id": post.id ,
		"title": post.title ,
		"excerpt": post_text.excerpt( post.body ) ,
		"tags": post.tags ,
		"visibility": post.visibility ,
		"published": post.published ,
		"changed": post.changed_since_live ,
		"link": post.link ,
		"link_chosen": post.link_chosen ,
		"url": f"{home}/{post.link}" if post.open_to_readers else "" ,
		"revision": post.revision ,
		"created_at": to_iso( post.created_at ) ,
		"updated_at": to_iso( post.updated_at ) ,
		"published_at": to_iso( post.published_at ) ,
	}


def _home( request: Request ) -> str:
	"""The address of the caller's blog, which a post's link goes after."""
	blog = blogs.blog_of( get_store( request ) , actor_from( request ).user )
	return f"{get_config( request ).website.public_url}/{blog.name}"


def _full( request: Request , post: models.Post ) -> Post:
	return Post( **_fields( post , _home( request ) ) , body=post.body )


def _me( request: Request ) -> int:
	return actor_from( request ).user.id


def _stale( error: models.StaleError ) -> Refused:
	return Refused( 409 , str( error ) , revision=error.revision )


class PostPath( RequestType ):
	post_id: Annotated[ str , PATH , Meta( description="The post's id, from GET /api/posts (list_posts over MCP)." ) ]


class ListPosts( Page ):
	q: Annotated[ str , QUERY , Meta( description="Keep posts whose title, text or tags contain this, in any case." ) ] = ""
	visibility: Annotated[ Literal[ "public" , "unlisted" , "private" ] , QUERY , Meta( description="Keep only these." ) ] = ""  # type: ignore[assignment]
	state: Annotated[ Literal[ "draft" , "published" ] , QUERY , Meta( description="Keep only drafts, or only what is published." ) ] = ""  # type: ignore[assignment]
	sort: Annotated[ Literal[ "title" , "updated_at" , "published_at" ] , QUERY , Meta( description="Field to sort the whole list by. Default: last changed first." ) ] = ""  # type: ignore[assignment]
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
		found = [ post for post in found if post.published == ( body.state == "published" ) ]
	texts = match_rows( [ { "post": post , "title": post.title , "body": post.body , "tags": " ".join( post.tags ) } for post in found ] , body.q , "title" , "body" , "tags" )
	home = _home( request )
	page = sorted_page( [ PostRow( **_fields( text[ "post" ] , home ) ) for text in texts ] , body.sort , body.dir , body )
	return PostsReply( posts=page.pop( "rows" ) , **page )


class CreatePost( RequestType ):
	title: Annotated[ str , Meta( max_length=models.TITLE_MAX ) ] = ""
	body: Annotated[ str , Meta( max_length=models.BODY_MAX , description="Markdown." ) ] = ""
	tags: list[ str ] = []
	visibility: Visibility = "public"


@route(
	"POST /api/posts" , summary="Start a post" ,
	tag="Posts" , status=201 ,
	description="Makes a draft, which only you can see until it is published. visibility is who may read it then: public (the default), unlisted (anyone with the link) or private (only you)." ,
	reply_description="Created" ,
	mcp="create_post" ,
)
def create_post( request: Request , body: CreatePost ) -> Post:
	post = models.create( get_store( request ) , _me( request ) , body.title , body.body , body.tags , body.visibility )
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


@route(
	"POST /api/posts/{post_id}/save" , summary="Save a post's working copy" ,
	tag="Posts" , errors=( 409 , ) ,
	description="Replaces the title, text and tags. Readers of a published post see none of it until it is published again." ,
	mcp="save_post" ,
)
def save_post( request: Request , body: SavePost ) -> Post:
	try:
		post = models.save( get_store( request ) , _me( request ) , body.post_id , body.revision , body.title , body.body , body.tags )
	except models.StaleError as error:
		raise _stale( error ) from None
	return _full( request , post )


class PublishPost( PostPath ):
	revision: Annotated[ int | None , Meta( description="The revision you read. Answers 409, with the current one, if the post changed since." ) ] = None


@route(
	"POST /api/posts/{post_id}/publish" , summary="Publish a post, or its latest edits" ,
	tag="Posts" , errors=( 409 , ) ,
	description="Makes the working copy what readers get. A private post is still only yours to read." ,
	mcp="publish_post" ,
)
def publish_post( request: Request , body: PublishPost ) -> Post:
	try:
		post = models.publish( get_store( request ) , _me( request ) , body.post_id , body.revision )
	except models.StaleError as error:
		raise _stale( error ) from None
	audit( request , KIND_ADMIN , "post published" , { "post_id": post.id , "visibility": post.visibility } )
	return _full( request , post )


@route(
	"POST /api/posts/{post_id}/unpublish" , summary="Take a post down" ,
	tag="Posts" ,
	description="Back to a draft only you can see. It keeps its link for when it is published again." ,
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
def revert_post( request: Request , body: PublishPost ) -> Post:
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
