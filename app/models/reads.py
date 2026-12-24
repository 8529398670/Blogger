"""How often the public site is read, by how many people, and for how long.

The site's own script (website/static/reads.js) says when a page is opened and,
every few seconds while someone is actively reading, how many seconds of that
there were. record is the one place it is written.

The counts are in a table of their own, one row per day, page and visitor, so
that "how many different people this month" is a question SQL can answer. Its
columns are not encrypted at rest: they are ids, dates, counts and a visitor's
hash. The visitor is a random id their browser made up, stored only as its
SHA-256. No address, browser or name is kept.

A page is a post, by its id; a blog's own page, with an empty post_id; or the
site's home page, which is user_id 0.

    view       a page opened. Coming back within VIEW_GAP of the last sign of
               the same visitor there is the same view.
    visitors   different ids in the days asked about.
    seconds    active reading. What a browser claims is held to the time that
               really passed since it last said something, so neither a forged
               request nor a second tab adds more than the clock does.

Days are UTC.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import date , datetime , timedelta , timezone
from typing import Any

from app.core.db import BUCKET_POSTS , BUCKET_USERS , Store , Transaction
from app.models import utc_now
from app.models.user_data import CopyOptions , IDMap , PartReport , register_user_data_not_copied
from app.models.users import User

HOME = 0
VIEW_GAP = timedelta( minutes=30 )
# The most one report may add. The site's script reports every 15 seconds.
SECONDS_MAX = 20


@dataclass
class Numbers:
	views: int = 0
	visitors: int = 0
	seconds: int = 0


@dataclass
class Day( Numbers ):
	day: str = ""


SUMS = "COALESCE(SUM(views), 0), COUNT(DISTINCT visitor), COALESCE(SUM(seconds), 0)"


# A row, added to the one already there for that day, page and visitor.
ADD = (
	"INSERT INTO reads (day, user_id, post_id, visitor, views, seconds, last_at) VALUES (?, ?, ?, ?, ?, ?, ?) "
	"ON CONFLICT (day, user_id, post_id, visitor) DO UPDATE SET "
	"views = views + excluded.views, seconds = seconds + excluded.seconds, last_at = MAX(last_at, excluded.last_at)"
)


def record( store: Store , user_id: int , post_id: str , visitor: str , seconds: int ) -> None:
	"""One report from a reader's browser: visitor is the id it made up, and
	seconds the active reading since its last report (0 on opening)."""
	now = utc_now()
	stamp = now.timestamp()
	hashed = hashlib.sha256( visitor.encode( "utf-8" ) ).hexdigest()
	with store.transaction() as tx:
		last = tx.sql( "SELECT MAX(last_at) FROM reads WHERE user_id = ? AND post_id = ? AND visitor = ?" , ( user_id , post_id , hashed ) )[ 0 ][ 0 ]
		passed = 0.0 if last is None else max( stamp - last , 0.0 )
		view = 1 if last is None or passed >= VIEW_GAP.total_seconds() else 0
		added = max( 0 , min( seconds , SECONDS_MAX , round( passed ) ) )
		tx.sql(
			ADD ,
			( _day( now ) , user_id , post_id , hashed , view , added , stamp ) ,
		)


# -- reading them --------------------------------------------------------------


def _day( at: datetime ) -> str:
	return at.astimezone( timezone.utc ).date().isoformat()


def since( days: int ) -> str:
	"""The first of the last so many days, today included; "" for all of them."""
	return _day( utc_now() - timedelta( days=days - 1 ) ) if days > 0 else ""


def _where( start: str , user_id: int | None , post_id: str | None ) -> tuple[ str , list[ Any ] ]:
	words = [ "day >= ?" ]
	values: list[ Any ] = [ start ]
	if user_id is not None:
		words.append( "user_id = ?" )
		values.append( user_id )
	if post_id is not None:
		words.append( "post_id = ?" )
		values.append( post_id )
	return " AND ".join( words ) , values


def totals( store: Store , start: str = "" , user_id: int | None = None , post_id: str | None = None ) -> Numbers:
	"""From start on, for the whole site, one blog or one page."""
	where , values = _where( start , user_id , post_id )
	with store.reading() as tx:
		return Numbers( *tx.sql( f"SELECT {SUMS} FROM reads WHERE {where}" , values )[ 0 ] )


def by_day( store: Store , start: str = "" , user_id: int | None = None , post_id: str | None = None ) -> list[ Day ]:
	"""Every day from start (or the first with a reader) to today, the ones
	nobody came included."""
	where , values = _where( start , user_id , post_id )
	with store.reading() as tx:
		found = { day: Day( *numbers , day=day ) for day , *numbers in tx.sql( f"SELECT day, {SUMS} FROM reads WHERE {where} GROUP BY day" , values ) }
	today = date.fromisoformat( _day( utc_now() ) )
	at = date.fromisoformat( start or min( found , default=today.isoformat() ) )
	days = []
	while at <= today:
		days.append( found.get( at.isoformat() ) or Day( day=at.isoformat() ) )
		at += timedelta( days=1 )
	return days


def by_post( store: Store , user_id: int , start: str = "" ) -> dict[ str , Numbers ]:
	"""A blog's pages, by post id; "" is the blog's own page."""
	with store.reading() as tx:
		rows = tx.sql( f"SELECT post_id, {SUMS} FROM reads WHERE day >= ? AND user_id = ? GROUP BY post_id" , ( start , user_id ) )
	return { post_id: Numbers( *numbers ) for post_id , *numbers in rows }


def by_blog( store: Store , start: str = "" ) -> dict[ int , Numbers ]:
	"""Every blog, by its account's id; HOME is the site's home page."""
	with store.reading() as tx:
		rows = tx.sql( f"SELECT user_id, {SUMS} FROM reads WHERE day >= ? GROUP BY user_id" , ( start , ) )
	return { user_id: Numbers( *numbers ) for user_id , *numbers in rows }


def views( store: Store , user_id: int , post_id: str | None = None ) -> int:
	"""All there ever were, of a blog and its posts or of one page."""
	return totals( store , "" , user_id , post_id ).views


# -- clearing up, and an account's move ------------------------------------------


def purge( store: Store ) -> int:
	"""For housekeeping: the counts of posts and accounts that are gone. A
	deleted post that can still be restored keeps its own."""
	with store.transaction() as tx:
		accounts = { HOME , *( key for key , _ in tx.all( BUCKET_USERS ) ) }
		posts = { "" , *( key for key , _ in tx.all( BUCKET_POSTS ) ) }
		gone = [ page for page in tx.sql( "SELECT DISTINCT user_id, post_id FROM reads" ) if page[ 0 ] not in accounts or page[ 1 ] not in posts ]
		return sum( len( tx.sql( "DELETE FROM reads WHERE user_id = ? AND post_id = ? RETURNING 1" , page ) ) for page in gone )


COLUMNS = ( "day" , "post_id" , "visitor" , "views" , "seconds" , "last_at" )


def _export( tx: Transaction , user: User , out: Any ) -> None:
	for row in tx.sql( f"SELECT {', '.join( COLUMNS )} FROM reads WHERE user_id = ? ORDER BY day, post_id, visitor" , ( user.id , ) ):
		out.write( dict( zip( COLUMNS , row ) ) )


def _import( tx: Transaction , user: User , reader: Any , ids: IDMap , options: CopyOptions ) -> PartReport:
	from app.models.transfer import BadBundleError

	report = PartReport()
	for record in reader:
		try:
			day = date.fromisoformat( record[ "day" ] ).isoformat()
			old , visitor , last_at = str( record[ "post_id" ] ) , str( record[ "visitor" ] )[ :64 ] , float( record[ "last_at" ] )
			counts = [ int( record[ "views" ] ) , int( record[ "seconds" ] ) ]
			if min( counts ) < 0 or max( counts ) > 1_000_000:
				raise ValueError( "not a count" )
		except ( KeyError , TypeError , ValueError , OverflowError ):
			raise BadBundleError( "a reads record is not a count of reads" ) from None
		post_id = ids.get( "posts" , old ) if old else ""
		if post_id is None:
			report.skipped += 1
			continue
		tx.sql(
			ADD ,
			( day , user.id , post_id , visitor , *counts , last_at ) ,
		)
		report.copied += 1
	return report


def _left( tx: Transaction , user: User ) -> None:
	tx.sql( "DELETE FROM reads WHERE user_id = ?" , ( user.id , ) )


# app.models.posts calls this once its own part is registered: parts run in
# order, and _import needs the new id of every post.
def register() -> None:
	register_user_data_not_copied( "reads" , "nobody has read the copy yet" , export=_export , import_=_import , left=_left )
