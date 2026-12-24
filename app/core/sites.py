"""Which instance the public site shows at which address.

One site container serves every instance's public site and passes on the Host
its visitor asked for. An instance is shown at the address on its own registry
row (instances.Site, set on the owner's Instances screen). At any other address
the site shows website.instance. With that empty too it shows the only active
instance, and only while no instance has an address of its own: giving one
instance an address never puts another one on the web.

The Host is the visitor's to choose, so it may only ever pick between sites
that are public anyway.
"""
from __future__ import annotations

from urllib.parse import urlsplit

from app.core.config import WebsiteConfig , valid_public_url
from app.core.instances import STATUS_PURGED , Instance , Manager , Site

_DEFAULT_PORTS = { "http": 80 , "https": 443 }


class BadSite( ValueError ):
	"""An address that is not one."""


class TakenSite( BadSite ):
	"""An address that another instance has."""


def host_of( url: str ) -> str:
	"""An address as the Host header a browser sends for it."""
	try:
		parts = urlsplit( url )
		port = parts.port
	except ValueError:
		return ""
	name = ( parts.hostname or "" ).rstrip( "." )
	if ":" in name:
		name = f"[{name}]"
	return name if port is None or port == _DEFAULT_PORTS.get( parts.scheme ) else f"{name}:{port}"


def _placed( manager: Manager ) -> list[ Instance ]:
	return [ row for row in manager.list() if row.site.url and row.status != STATUS_PURGED ]


def scope_for( manager: Manager , website: WebsiteConfig , host: str ) -> str:
	"""The id of the instance to show a visitor who asked for host, or ""."""
	placed = _placed( manager )
	asked = host.strip().lower()
	for row in placed:
		# A tunnel may name the port it speaks to; a browser leaves out 80 and 443.
		if asked and asked in ( host_of( row.site.url ) , f"{host_of( row.site.url )}:{_DEFAULT_PORTS[ urlsplit( row.site.url ).scheme ]}" ):
			return row.iid if row.active else ""
	if website.instance:
		found = manager.get( website.instance )
		return found.iid if found is not None and found.active else ""
	return "" if placed else manager.only() or ""


def site_of( manager: Manager , website: WebsiteConfig , iid: str ) -> Site:
	"""What an instance's public site is called and where it is. url is "" for
	an instance readers cannot reach."""
	row = manager.get( iid )
	own = row.site if row is not None and row.active else Site()
	shown = own.url or ( website.public_url if iid and scope_for( manager , website , "" ) == iid else "" )
	return Site( url=shown , title=own.title or website.title , description=own.description or website.description )


def cleaned( manager: Manager , iid: str , site: Site ) -> Site:
	"""A site as it is stored, or BadSite."""
	url = site.url.strip().rstrip( "/" ).lower()
	if url and "://" not in url:
		url = "https://" + url
	if not valid_public_url( url ) or ( url and not host_of( url ) ):
		raise BadSite( "the address must be like https://blog.example.com, with nothing after the name" )
	if url and any( host_of( row.site.url ) == host_of( url ) for row in _placed( manager ) if row.iid != iid ):
		raise TakenSite( "another instance has that address" )
	return Site( url=url , title=site.title.strip() , description=site.description.strip() )
