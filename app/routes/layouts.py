"""How your blog is laid out: the draft, and publishing it. The rules are in
app/models/layouts.py and the storing in app/models/blogs.py."""
from __future__ import annotations

from typing import Annotated , ClassVar , Literal

import msgspec
from msgspec import Meta
from starlette.requests import Request

from app.apidocs import Reply , route
from app.apidocs import Request as RequestType
from app.core.logs import KIND_ADMIN
from app.core.security import actor_from
from app.models import blogs
from app.models import layouts as models
from app.routes.helpers import Refused , get_store
from app.routes.logs import audit

PICTURE = "The file id of one of your uploaded pictures, or empty."
ALT = "What the picture shows, for someone who cannot see it."


class LayoutPicture( msgspec.Struct , forbid_unknown_fields=True , kw_only=True ):
	image: Annotated[ str , Meta( description=PICTURE ) ]
	alt: Annotated[ str , Meta( max_length=models.ALT_MAX , description=ALT ) ] = ""


class LayoutBlock( msgspec.Struct , forbid_unknown_fields=True , kw_only=True , omit_defaults=False ):
	"""Every type's fields in one: a union would come out empty in the docs."""

	id: Annotated[ str , Meta( description="Your own name for it, unlike the others': 1-32 letters, digits, dashes and underscores." ) ]
	type: Annotated[ Literal[ "banner" , "title" , "image" , "gallery" , "text" , "tags" , "posts" ] , Meta( description="posts is there exactly once; banner, title and tags at most once." ) ]
	area: Annotated[ Literal[ "top" , "main" , "side" , "bottom" ] , Meta( description="A banner is always in top, the posts always in main." ) ] = "main"
	image: Annotated[ str , Meta( description=f"banner, title, image: {PICTURE} In a title it is a small profile picture." ) ] = ""
	alt: Annotated[ str , Meta( max_length=models.ALT_MAX , description=f"banner, title, image: {ALT}" ) ] = ""
	size: Annotated[ Literal[ "" , "small" , "medium" , "large" ] , Meta( description="banner: its height. image: its width. Empty is medium for a banner and large for an image." ) ] = ""
	wide: Annotated[ bool , Meta( description="banner: as wide as the window, not the page." ) ] = True
	focus: Annotated[ Literal[ "top" , "center" , "bottom" ] , Meta( description="banner: which part of the picture stays in view when it is cut." ) ] = "center"
	show_title: Annotated[ bool , Meta( description="banner: put the blog's title on it." ) ] = False
	align: Annotated[ Literal[ "left" , "center" ] , Meta( description="title: where its words go." ) ] = "left"
	show_description: Annotated[ bool , Meta( description="title: show the blog's description under it." ) ] = True
	caption: Annotated[ str , Meta( max_length=models.CAPTION_MAX , description="image: words under the picture." ) ] = ""
	link: Annotated[ str , Meta( max_length=models.LINK_MAX , description="image: an https:// or http:// address the picture leads to." ) ] = ""
	pictures: Annotated[ list[ LayoutPicture ] , Meta( max_length=models.PICTURES_MAX , description="gallery: its pictures, in order." ) ] = []
	columns: Annotated[ Literal[ 2 , 3 , 4 ] , Meta( description="gallery: how many side by side." ) ] = 3
	text: Annotated[ str , Meta( max_length=models.TEXT_MAX , description="text: Markdown, drawn like a post." ) ] = ""
	style: Annotated[ Literal[ "list" , "grid" , "large" ] , Meta( description="posts: a list, a grid of cards, or a large picture above each." ) ] = "list"


class LayoutLook( msgspec.Struct , forbid_unknown_fields=True , kw_only=True ):
	accent: Annotated[ str , Meta( description="The color of links, like #1f5fd6. Empty is the site's own." ) ] = ""
	background: Annotated[ str , Meta( description="The page's color, like #f3efe9, made lighter or darker as needed to keep the words readable. Empty is the site's own." ) ] = ""
	backdrop: Annotated[ str , Meta( description=f"A picture behind the page. {PICTURE}" ) ] = ""
	font: Annotated[ Literal[ "" , "serif" , "sans" , "rounded" , "mono" ] , Meta( description="Empty is the site's own." ) ] = ""


class Layout( msgspec.Struct , forbid_unknown_fields=True , kw_only=True ):
	api_name: ClassVar[ str ] = "Layout"
	api_doc: ClassVar[ str ] = "What a blog's page is made of. Blocks are shown area by area, in the order given."
	look: LayoutLook = msgspec.field( default_factory=LayoutLook )
	post_pages: Annotated[ Literal[ "look" , "whole" ] , Meta( description="What the page of a single post takes: the banner and the look, or also the top, side and bottom areas." ) ] = "look"
	side: Annotated[ Literal[ "right" , "left" ] , Meta( description="Where the side area is. It is not there while it has no blocks." ) ] = "right"
	blocks: Annotated[ list[ LayoutBlock ] , Meta( max_length=models.BLOCKS_MAX ) ]


class BlogLayout( Reply ):
	revision: Annotated[ int , Meta( description="Goes up with every change. Send it back when saving." ) ]
	layout: Annotated[ Layout , Meta( description="The draft, which may be ahead of what readers see (changed)." ) ]
	changed: Annotated[ bool , Meta( description="Whether the draft has something readers do not see yet." ) ]
	custom: Annotated[ bool , Meta( description="Whether readers see a layout of your own, rather than the standard one." ) ]
	standard: Annotated[ Layout , Meta( description="The standard layout, to start over from." ) ]


def _known( layout: models.Layout ) -> Layout:
	return msgspec.convert( layout , Layout )


def _reply( blog: blogs.Blog ) -> BlogLayout:
	return BlogLayout( revision=blog.layout_revision , layout=_known( blog.draft ) , changed=blog.layout is not None , custom=blog.layout_live is not None , standard=_known( models.standard() ) )


def _stale( error: models.StaleError ) -> Refused:
	return Refused( 409 , str( error ) , revision=error.revision )


def _plain( layout: Layout ) -> models.Layout:
	"""As the model takes it: an empty size is the one the block's type starts with."""
	plain = msgspec.to_builtins( layout )
	for block in plain[ "blocks" ]:
		if not block[ "size" ]:
			del block[ "size" ]
	return plain


@route(
	"GET /api/blog/layout" , summary="Your blog's layout" ,
	tag="Blog" ,
	description="The blocks your blog's page is made of, and its look: the draft, which readers do not see until it is published." ,
	mcp="get_blog_layout" , read_only=True ,
)
def get_layout( request: Request ) -> BlogLayout:
	return _reply( blogs.blog_of( get_store( request ) , actor_from( request ).user ) )


class SaveLayout( RequestType ):
	revision: Annotated[ int , Meta( description="The revision you read. Answers 409, with the current one, if the layout changed since." ) ]
	layout: Annotated[ Layout , Meta( description="All of it: this replaces the draft." ) ]


@route(
	"POST /api/blog/layout" , summary="Save your blog's layout" ,
	tag="Blog" , errors=( 409 , ) ,
	description="Replaces the draft. Readers see none of it until it is published." ,
	mcp="save_blog_layout" ,
)
def save_layout( request: Request , body: SaveLayout ) -> BlogLayout:
	try:
		return _reply( blogs.save_layout( get_store( request ) , actor_from( request ).user.id , body.revision , _plain( body.layout ) ) )
	except models.StaleError as error:
		raise _stale( error ) from None


class LayoutRevision( RequestType ):
	revision: Annotated[ int | None , Meta( description="The revision you read. Answers 409, with the current one, if the layout changed since." ) ] = None


@route(
	"POST /api/blog/layout/publish" , summary="Publish your blog's layout" ,
	tag="Blog" , errors=( 409 , ) ,
	description="Makes the draft what readers see. Its pictures can then be seen by anyone." ,
	mcp="publish_blog_layout" ,
)
def publish_layout( request: Request , body: LayoutRevision ) -> BlogLayout:
	try:
		blog = blogs.publish_layout( get_store( request ) , actor_from( request ).user.id , body.revision )
	except models.StaleError as error:
		raise _stale( error ) from None
	audit( request , KIND_ADMIN , "blog layout published" , { "user_id": blog.user_id } )
	return _reply( blog )


@route(
	"POST /api/blog/layout/revert" , summary="Drop unpublished layout changes" ,
	tag="Blog" , errors=( 409 , ) ,
	description="Puts the draft back to what readers see." ,
	mcp="revert_blog_layout" , destructive=True ,
)
def revert_layout( request: Request , body: LayoutRevision ) -> BlogLayout:
	try:
		return _reply( blogs.revert_layout( get_store( request ) , actor_from( request ).user.id , body.revision ) )
	except models.StaleError as error:
		raise _stale( error ) from None
