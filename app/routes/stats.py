"""How much your blog is read. What a view, a visitor and a second of reading
are is in app/models/reads.py. Everyone sees their own blog's numbers; the
whole site's are for admins."""
from __future__ import annotations

from typing import Annotated , Any , ClassVar

from msgspec import Meta
from starlette.requests import Request

from app.apidocs import ADMIN , QUERY , Reply , route
from app.apidocs import Request as RequestType
from app.core.security import actor_from
from app.models import blogs , posts , reads , users
from app.routes.helpers import Refused , get_store
from app.routes.posts import PostPath


class Reading( Reply ):
	"""Numbers over the days asked about."""

	api_name: ClassVar[ str ] = "Reading"
	views: Annotated[ int , Meta( description="Pages opened. Coming back within 30 minutes is the same view." ) ]
	visitors: Annotated[ int , Meta( description="Different browsers. Someone who comes back is one; someone on two devices is two." ) ]
	seconds: Annotated[ int , Meta( description="Active reading, all visitors together: the page was visible, and touched in the last minute." ) ]


class ReadingDay( Reading ):
	api_name: ClassVar[ str ] = "ReadingDay"
	day: Annotated[ str , Meta( description="YYYY-MM-DD, in UTC." ) ]


class ReadingPost( Reading ):
	api_name: ClassVar[ str ] = "ReadingPost"
	id: str
	title: str


class ReadingBlog( Reading ):
	api_name: ClassVar[ str ] = "ReadingBlog"
	name: Annotated[ str , Meta( description="Empty for the site's home page, which has no title either, and for the owner's blog when it is the front page." ) ]
	title: str


class StatsReply( Reply ):
	total: Reading
	days: Annotated[ list[ ReadingDay ] , Meta( description="Oldest first, without gaps." ) ]


class BlogStats( StatsReply ):
	front: Annotated[ Reading , Meta( description="The blog's own page, its lists of posts." ) ]
	posts: Annotated[ list[ ReadingPost ] , Meta( description="Every post that was read, most views first. A visitor who read two is in both, so these add up to more than total." ) ]


class PostStats( StatsReply ):
	id: str
	title: str


class SiteStats( StatsReply ):
	blogs: Annotated[ list[ ReadingBlog ] , Meta( description="Every blog that was read, and the home page, most views first." ) ]


Days = Annotated[ int , QUERY , Meta( ge=0 , le=3660 , description="How many days back, today included. 0 for all of them." ) ]


class StatsQuery( RequestType ):
	days: Days = 30


def _numbers( found: reads.Numbers ) -> dict[ str , int ]:
	return { "views": found.views , "visitors": found.visitors , "seconds": found.seconds }


def _reply( request: Request , days: int , user_id: int | None = None , post_id: str | None = None ) -> dict[ str , Any ]:
	store , start = get_store( request ) , reads.since( days )
	return {
		"total": Reading( **_numbers( reads.totals( store , start , user_id , post_id ) ) ) ,
		"days": [ ReadingDay( **_numbers( each ) , day=each.day ) for each in reads.by_day( store , start , user_id , post_id ) ] ,
	}


@route(
	"GET /api/stats" , summary="How much your blog is read" ,
	tag="Stats" ,
	description="Views, different visitors and seconds of active reading, for your blog and each of its posts, over the last days. Counted on the public site, in browsers that run scripts." ,
	mcp="get_stats" , read_only=True ,
)
def get_stats( request: Request , body: StatsQuery ) -> BlogStats:
	store , me = get_store( request ) , actor_from( request ).user.id
	found = reads.by_post( store , me , reads.since( body.days ) )
	rows = [ ReadingPost( **_numbers( found[ post.id ] ) , id=post.id , title=post.title ) for post in posts.of_user( store , me ) if post.id in found ]
	rows.sort( key=lambda row: row.views , reverse=True )
	return BlogStats( **_reply( request , body.days , me ) , front=Reading( **_numbers( found.get( "" , reads.Numbers() ) ) ) , posts=rows )


class PostStatsQuery( PostPath ):
	days: Days = 30


@route(
	"GET /api/stats/posts/{post_id}" , summary="How much one of your posts is read" ,
	tag="Stats" ,
	description="Views, different visitors and seconds of active reading of one post, over the last days." ,
	mcp="get_post_stats" , read_only=True ,
)
def get_post_stats( request: Request , body: PostStatsQuery ) -> PostStats:
	me = actor_from( request ).user.id
	post = posts.get( get_store( request ) , body.post_id )
	if post is None or post.deleted or post.user_id != me:
		raise Refused( 404 , posts.NO_SUCH_POST )
	return PostStats( **_reply( request , body.days , me , post.id ) , id=post.id , title=post.title )


@route(
	"GET /api/stats/site" , summary="How much the whole site is read" ,
	tag="Stats" , role=ADMIN ,
	description="Views, different visitors and seconds of active reading over the last days, for every blog here and the home page. Posts are not named: they are their authors' to see." ,
	mcp="get_site_stats" , read_only=True ,
)
def get_site_stats( request: Request , body: StatsQuery ) -> SiteStats:
	store = get_store( request )
	found = reads.by_blog( store , reads.since( body.days ) )
	rows = [ ReadingBlog( **_numbers( found[ reads.HOME ] ) , name="" , title="" ) ] if reads.HOME in found else []
	for user in users.list_users( store ):
		if user.id in found:
			blog = blogs.blog_of( store , user )
			rows.append( ReadingBlog( **_numbers( found[ user.id ] ) , name=blog.name , title=blog.title or user.display_name ) )
	rows.sort( key=lambda row: row.views , reverse=True )
	return SiteStats( **_reply( request , body.days ) , blogs=rows )
