"""Your blog's name, title and description. Rules in app/models/blogs.py."""
from __future__ import annotations

from typing import Annotated

from msgspec import Meta
from starlette.requests import Request

from app.apidocs import Reply , route
from app.apidocs import Request as RequestType
from app.core.logs import KIND_ADMIN
from app.core.security import actor_from
from app.models import blogs as models
from app.models.users import get_owner_id
from app.routes.helpers import get_store , public_site
from app.routes.logs import audit


class Blog( Reply ):
	name: Annotated[ str , Meta( description="Its address on the public site: /<name>. Empty is the site's own front page, with posts at /<link>." ) ]
	may_be_root: Annotated[ bool , Meta( description="Whether name may be empty: only the owner's." ) ]
	title: str
	description: str
	show_views: Annotated[ bool , Meta( description="Whether readers see how often the blog and its posts were viewed. A post can say otherwise." ) ]
	url: Annotated[ str , Meta( description="Where readers find it. Empty when the instance has no public site." ) ]
	site_url: Annotated[ str , Meta( description="The public site's own address. Empty when the instance has none." ) ]


def _row( request: Request , blog: models.Blog ) -> Blog:
	site = public_site( request )
	return Blog( name=blog.name , may_be_root=get_owner_id( get_store( request ) ) == blog.user_id , title=blog.title , description=blog.description , show_views=blog.show_views , url=f"{site}/{blog.name}" if site else "" , site_url=site )


@route(
	"GET /api/blog" , summary="Your blog" ,
	tag="Blog" ,
	description="Your blog's name, title, description, address, and whether readers see view counts. Every account has one blog." ,
	mcp="get_blog" , read_only=True ,
)
def get_blog( request: Request ) -> Blog:
	return _row( request , models.blog_of( get_store( request ) , actor_from( request ).user ) )


class SaveBlog( RequestType ):
	name: Annotated[ str | None , Meta( description="2-40 lowercase letters, digits and dashes, or empty for the owner's blog to be the site's front page. The old name redirects to the new one." ) ] = None
	title: Annotated[ str , Meta( max_length=models.TITLE_MAX ) ] | None = None
	description: Annotated[ str , Meta( max_length=models.DESCRIPTION_MAX ) ] | None = None
	show_views: Annotated[ bool | None , Meta( description="Whether readers see how often the blog and its posts were viewed." ) ] = None


@route(
	"POST /api/blog" , summary="Change your blog" ,
	tag="Blog" , errors=( 409 , ) ,
	description="Set your blog's name, title or description, or whether readers see view counts. What is left out stays as it is." ,
	mcp="update_blog" ,
)
def save_blog( request: Request , body: SaveBlog ) -> Blog:
	blog = models.save( get_store( request ) , actor_from( request ).user.id , body.name , body.title , body.description , body.show_views )
	audit( request , KIND_ADMIN , "blog changed" , { "user_id": blog.user_id , "name": blog.name } )
	return _row( request , blog )
