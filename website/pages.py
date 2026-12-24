"""The pages. Every value from a post or a blog goes through e(), and a post's
text is put in the page as text: static/site.js draws it with the editor's own
renderer (static/js/md.js), which never makes HTML from a string. A reader or
a search engine without scripts gets the Markdown as it was written.
"""
from __future__ import annotations

import hashlib
from html import escape
from pathlib import Path
from typing import Any
from urllib.parse import quote

import yaml


def e( value: object ) -> str:
	return escape( str( value ) , quote=True )


# What the editor is asked for to get the blog with no name, at / itself.
ROOT = "-"


def blog_path( name: str ) -> str:
	"""What a blog's other addresses start with: empty for the one at /."""
	return "/" + quote( name , safe="" ) if name else ""


def blog_home( name: str ) -> str:
	return blog_path( name ) or "/"


def post_path( post: dict[ str , Any ] ) -> str:
	return f"{blog_path( post[ 'blog' ] )}/{quote( post[ 'link' ] , safe='' )}"


def tag_path( blog: str , tag: str ) -> str:
	return f"{blog_path( blog )}/tag/{quote( tag , safe='' )}"


class Pages:
	def __init__( self , root: Path , files: dict[ str , Path ] ) -> None:
		language = yaml.safe_load( ( root / "config" / "language.yaml" ).read_text( encoding="utf-8" ) )
		self.words: dict[ str , str ] = language[ "site" ]
		# Every link to a script or stylesheet names the build it came with.
		digest = hashlib.sha256()
		for name in sorted( files ):
			digest.update( files[ name ].read_bytes() )
		self.build = digest.hexdigest()[ :12 ]

	def w( self , name: str , **values: str ) -> str:
		"""Words from language.yaml's site section, escaped."""
		words = str( self.words.get( name ) or "" )
		for key , value in values.items():
			words = words.replace( "{" + key + "}" , value )
		return e( words )

	def page(
		self , site: dict[ str , Any ] , title: str , main: str , * ,
		path: str = "" , description: str = "" , listed: bool = True , kind: str = "website" , image: str = "" , feed: str = "/feed.xml" , extra: str = "" , reads: tuple[ str , str ] | None = None ,
	) -> str:
		"""path is the page's one address, for a page search engines may keep;
		listed=False asks them not to. reads is the blog and link a visit counts
		for (static/reads.js), both empty for the home page."""
		name = site.get( "title" ) or ""
		url = site.get( "url" ) or ""
		full = f"{title} · {name}" if title and name and title != name else title or name
		head = [
			'<meta charset="utf-8">' ,
			'<meta name="viewport" content="width=device-width, initial-scale=1">' ,
			f"<title>{e( full )}</title>" ,
			f'<meta property="og:title" content="{e( title or name )}">' ,
			f'<meta property="og:site_name" content="{e( name )}">' ,
			f'<meta property="og:type" content="{kind}">' ,
			'<meta name="color-scheme" content="light dark">' ,
		]
		if description:
			head += [ f'<meta name="description" content="{e( description )}">' , f'<meta property="og:description" content="{e( description )}">' ]
		if image and url:
			head += [ f'<meta property="og:image" content="{e( url )}/media/{e( image )}">' , '<meta name="twitter:card" content="summary_large_image">' ]
		if not listed:
			head.append( '<meta name="robots" content="noindex, nofollow">' )
		elif path and url:
			head += [ f'<link rel="canonical" href="{e( url + path )}">' , f'<meta property="og:url" content="{e( url + path )}">' ]
		head += [
			'<link rel="icon" href="/favicon.ico" sizes="48x48">' ,
			'<link rel="icon" type="image/svg+xml" href="/icon.svg">' ,
			'<link rel="apple-touch-icon" href="/apple-touch-icon.png">' ,
			f'<link rel="alternate" type="application/rss+xml" title="{e( name )}" href="{e( feed )}">' ,
			extra ,
			f'<link rel="stylesheet" href="/static/vendor/katex/katex.min.css?v={self.build}">' ,
			f'<link rel="stylesheet" href="/static/post.css?v={self.build}">' ,
			f'<link rel="stylesheet" href="/static/site.css?v={self.build}">' ,
			f'<script src="/static/theme.js?v={self.build}"></script>' ,
		]
		for script in ( "vendor/katex/katex.min.js" , "vendor/katex/contrib/mhchem.min.js" , "md.js" , "site.js" , "reads.js" ):
			head.append( f'<script defer src="/static/{script}?v={self.build}"></script>' )
		body = "<body>" if reads is None else f'<body data-reads-blog="{e( reads[ 0 ] )}" data-reads-link="{e( reads[ 1 ] )}">'
		return (
			f'<!DOCTYPE html>\n<html lang="{self.w( "lang" )}" data-accent="{e( site.get( "accent" ) or "" )}">\n<head>\n' + "\n".join( filter( None , head ) ) + f"\n</head>\n{body}\n"
			f'<a class="skip" href="#main">{self.w( "skip" )}</a>\n'
			f'<header class="top"><a class="site-name" href="/">{e( name )}</a><nav>'
			f'<a href="{e( feed )}">{self.w( "rss" )}</a>'
			f'<button type="button" id="theme" hidden data-light="{self.w( "light" )}" data-dark="{self.w( "dark" )}"></button></nav></header>\n'
			f'<main id="main">{main}</main>\n</body>\n</html>\n'
		)

	def views( self , count: int | None ) -> str:
		"""None when its author does not show it."""
		return "" if count is None else self.w( "views_one" if count == 1 else "views" , count=f"{count:,}" )

	@staticmethod
	def when( stamp: str ) -> str:
		return f'<time datetime="{e( stamp )}">{e( stamp[ :10 ] )}</time>'

	def tags( self , blog: str , tags: list[ str ] ) -> str:
		if not tags:
			return ""
		links = "".join( f'<li><a href="{e( tag_path( blog , tag ) )}">{e( tag )}</a></li>' for tag in tags )
		return f'<ul class="tags" aria-label="{self.w( "tags" )}">{links}</ul>'

	def heading( self , post: dict[ str , Any ] ) -> str:
		return f"<span data-formulas>{e( post[ 'title' ] )}</span>" if post[ "title" ] else self.w( "untitled" )

	def card( self , post: dict[ str , Any ] , whose: bool ) -> str:
		"""One post on a list: whose=True says which blog it is on."""
		by = f' · <a href="{e( blog_home( post[ "blog" ] ) )}">{e( post[ "blog_title" ] or post[ "author" ] )}</a>' if whose else ""
		start = f'<div class="post raw" data-markdown>{e( post[ "lead" ] )}</div>' if post[ "lead" ] else f"<p>{e( post[ 'excerpt' ] )}</p>"
		image = f'<a class="thumb" href="{e( post_path( post ) )}" tabindex="-1" aria-hidden="true"><img src="/media/{e( post[ "image" ] )}" alt="" loading="lazy"></a>' if post[ "image" ] else ""
		return (
			f'<article class="card">{image}<div class="card-text"><p class="meta">{self.when( post[ "published_at" ] )}{by}</p>'
			f'<h2><a href="{e( post_path( post ) )}">{self.heading( post )}</a></h2>{start}{self.tags( post[ "blog" ] , post[ "tags" ] )}</div></article>'
		)

	def listing( self , found: dict[ str , Any ] , whose: bool , path: str ) -> str:
		if not found[ "posts" ]:
			return f'<p class="empty">{self.w( "nothing" )}</p>'
		cards = "".join( self.card( post , whose ) for post in found[ "posts" ] )
		page , turn = found[ "page" ] , ""
		if page > 1:
			back = path if page == 2 else f"{path}?page={page - 1}"
			turn += f'<a rel="prev" href="{e( back )}">{self.w( "newer" )}</a>'
		if found[ "more" ]:
			turn += f'<a class="next" rel="next" href="{e( path )}?page={page + 1}">{self.w( "older" )}</a>'
		return cards + ( f'<nav class="turn" aria-label="{self.w( "pages" )}">{turn}</nav>' if turn else "" )

	def home( self , found: dict[ str , Any ] ) -> str:
		site = found[ "site" ]
		intro = f'<header class="intro"><h1>{e( site[ "title" ] )}</h1>' + ( f"<p>{e( site[ 'description' ] )}</p>" if site[ "description" ] else "" ) + "</header>"
		return self.page( site , site[ "title" ] , intro + self.listing( found , True , "/" ) , path="/" , description=site[ "description" ] , listed=found[ "page" ] == 1 , reads=( "" , "" ) )

	def blog( self , found: dict[ str , Any ] ) -> str:
		site , blog , tag = found[ "site" ] , found[ "blog" ] , found[ "tag" ]
		home = blog_home( blog[ "name" ] )
		title = blog[ "title" ] or blog[ "author" ]
		path = tag_path( blog[ "name" ] , tag ) if tag else home
		if tag:
			intro = f'<header class="intro"><p class="meta"><a href="{e( home )}">{e( title )}</a></p><h1>{self.w( "tagged" , tag=tag )}</h1></header>'
		else:
			about = f"<p>{e( blog[ 'description' ] )}</p>" if blog[ "description" ] else ""
			seen = f'<p class="meta">{self.views( blog[ "views" ] )}</p>' if blog[ "views" ] is not None else ""
			intro = f'<header class="intro"><h1>{e( title )}</h1>{about}{seen}{self.tags( blog[ "name" ] , [ each[ "name" ] for each in blog[ "tags" ][ :20 ] ] )}</header>'
		return self.page(
			site , f"{tag} · {title}" if tag else title , intro + self.listing( found , False , path ) ,
			path=path , description=blog[ "description" ] , listed=found[ "page" ] == 1 and bool( found[ "posts" ] ) , feed=f"{blog_path( blog[ 'name' ] )}/feed.xml" , reads=( blog[ "name" ] or ROOT , "" ) ,
		)

	def signature( self , post: dict[ str , Any ] , signed: dict[ str , str ] | None ) -> str:
		"""That a post is signed, by which key, and how to check it: here
		(static/site.js), or with gpg and the three files."""
		if signed is None:
			return ""
		mark = signed[ "fingerprint" ]
		spaced = " ".join( mark[ at:at + 4 ] for at in range( 0 , len( mark ) , 4 ) )
		path , name = post_path( post ) , post[ "link" ]
		key = f"{blog_path( post[ 'blog' ] )}/key.asc?fingerprint={mark}"
		commands = f"gpg --import {mark}.asc\ngpg --verify {name}.asc {name}.txt"
		words = "".join( f' data-{each}="{self.w( "signed_" + each )}"' for each in ( "checking" , "good" , "bad" , "failed" ) )
		return (
			f'<details class="signed"><summary>{self.w( "signed" )}</summary>'
			f'<p>{self.w( "signed_by" )} <code class="mark">{e( spaced )}</code></p><p>{self.w( "signed_help" )}</p>'
			f'<p><button type="button" id="check" hidden data-text="{e( path )}.txt" data-signature="{e( path )}.asc" data-key="{e( key )}" data-fingerprint="{e( mark )}"'
			f' data-script="/static/vendor/openpgp.min.js?v={self.build}"{words}>{self.w( "signed_check" )}</button> <span id="checked" role="status"></span></p>'
			f'<p>{self.w( "signed_gpg" )} <a href="{e( path )}.txt" download="{e( name )}.txt">{self.w( "signed_text" )}</a>, '
			f'<a href="{e( path )}.asc" download>{self.w( "signed_signature" )}</a>, <a href="{e( key )}" download>{self.w( "signed_key" )}</a></p>'
			f"<pre><code>{e( commands )}</code></pre></details>"
		)

	def post( self , found: dict[ str , Any ] ) -> str:
		site , blog , post = found[ "site" ] , found[ "blog" ] , found[ "post" ]
		home = blog_path( blog[ "name" ] )
		title = blog[ "title" ] or blog[ "author" ]
		updated = ""
		if post[ "updated_at" ][ :10 ] > post[ "published_at" ][ :10 ]:
			updated = f' · {self.w( "updated" )} {self.when( post[ "updated_at" ] )}'
		seen = f' · {self.views( post[ "views" ] )}' if post[ "views" ] is not None else ""
		note = "" if post[ "listed" ] else f'<p class="note">{self.w( "unlisted" )}</p>'
		around , turn = found[ "around" ] , ""
		if around[ "older" ]:
			turn += f'<a rel="prev" href="{e( home )}/{e( around[ "older" ][ "link" ] )}"><small>{self.w( "older" )}</small><span data-formulas>{e( around[ "older" ][ "title" ] ) or self.w( "untitled" )}</span></a>'
		if around[ "newer" ]:
			turn += f'<a class="next" rel="next" href="{e( home )}/{e( around[ "newer" ][ "link" ] )}"><small>{self.w( "newer" )}</small><span data-formulas>{e( around[ "newer" ][ "title" ] ) or self.w( "untitled" )}</span></a>'
		main = (
			f'<article><header class="post-head"><p class="meta"><a href="{e( home or "/" )}">{e( title )}</a></p><h1>{self.heading( post )}</h1>'
			f'<p class="meta">{e( post[ "author" ] )} · {self.when( post[ "published_at" ] )}{updated}{seen}</p>{note}</header>'
			f'<div class="post raw" data-markdown>{e( post[ "body" ] )}</div>{self.tags( post[ "blog" ] , post[ "tags" ] )}{self.signature( post , found[ "signed" ] )}</article>'
			+ ( f'<nav class="turn" aria-label="{self.w( "more_posts" )}">{turn}</nav>' if turn else "" )
		)
		dates = f'<meta property="article:published_time" content="{e( post[ "published_at" ] )}"><meta name="author" content="{e( post[ "author" ] )}">'
		return self.page(
			site , post[ "title" ] or self.words[ "untitled" ] , main ,
			path=post_path( post ) , description=post[ "excerpt" ] , listed=post[ "listed" ] , kind="article" , image=post[ "image" ] , feed=f"{home}/feed.xml" , extra=dates , reads=( post[ "blog" ] or ROOT , post[ "link" ] ) ,
		)

	def visits( self , site: dict[ str , Any ] ) -> str:
		"""Where someone, the author above all, stops their own visits from
		being counted. static/reads.js works the switch."""
		words = "".join( f' data-{each}="{self.w( f"visits_{each}" )}"' for each in ( "on" , "off" ) )
		button = "".join( f' data-{each}="{self.w( f"visits_{each}_button" )}"' for each in ( "on" , "off" ) )
		main = (
			f'<div class="message visits"><h1>{self.w( "visits_title" )}</h1><p>{self.w( "visits_help" )}</p>'
			f'<p id="counted" role="status"{words}></p><p><button type="button" id="count-me" hidden{button}></button></p></div>'
		)
		return self.page( site , str( self.words[ "visits_title" ] ) , main , listed=False )

	def message( self , site: dict[ str , Any ] , title: str , words: str , refresh: bool = False ) -> str:
		main = f'<div class="message"><h1>{self.w( title )}</h1><p>{self.w( words )}</p><p><a href="/">{self.w( "go_home" )}</a></p></div>'
		return self.page( site , str( self.words[ title ] ) , main , listed=False , extra='<meta http-equiv="refresh" content="15">' if refresh else "" )
