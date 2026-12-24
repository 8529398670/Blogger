"""Your signing key: what posts are signed with. Rules in
app/models/pgp_keys.py.

Changing it, and reading the locked private half, take a browser session its
owner signed in to: an API key, or a session one opened, could otherwise swap
the key posts are trusted by, or take the private half away to guess at.
"""
from __future__ import annotations

from typing import Annotated

from msgspec import Meta
from starlette.requests import Request

from app.apidocs import SESSION_ONLY , Reply , route
from app.apidocs import Request as RequestType
from app.core.error_codes import CODE_SESSION_ONLY
from app.core.logs import KIND_ADMIN
from app.core.security import actor_from
from app.models import RestoreError , to_iso
from app.models import pgp_keys as models
from app.routes.admin import OkReply
from app.routes.helpers import DateTime , Refused , get_store , refuse_key_born , restore_refusal
from app.routes.logs import audit


class SigningKey( Reply ):
	fingerprint: Annotated[ str , Meta( description="Empty when you have no key." ) ]
	public_key: Annotated[ str , Meta( description="Armored. Readers can download it." ) ]
	has_private: Annotated[ bool , Meta( description="Whether the locked private half is kept here, so the editor can sign." ) ]
	created_at: DateTime | None


def _row( key: models.SigningKey ) -> SigningKey:
	if not key.current:
		return SigningKey( fingerprint="" , public_key="" , has_private=False , created_at=None )
	return SigningKey( fingerprint=key.fingerprint , public_key=key.public_key , has_private=key.private_key != "" , created_at=to_iso( key.created_at ) )


@route(
	"GET /api/pgp-key" , summary="Your signing key" ,
	tag="Blog" ,
	description="The public half of the PGP key your posts are signed with." ,
	mcp="get_pgp_key" , read_only=True ,
)
def get_pgp_key( request: Request ) -> SigningKey:
	return _row( models.key_of( get_store( request ) , actor_from( request ).user.id ) )


class PrivateKey( Reply ):
	private_key: Annotated[ str , Meta( description="Armored, and locked with a passphrase this server never sees." ) ]


@route(
	"GET /api/pgp-key/private" , summary="Your locked private key" ,
	tag="Blog" , access=SESSION_ONLY ,
	description="What the editor unlocks in your browser to sign a post." ,
)
def get_private_key( request: Request ) -> PrivateKey:
	refuse_key_born( request )
	actor = actor_from( request )
	if actor.viewing:
		raise Refused( 403 , "a view link does not show the private key" , code=CODE_SESSION_ONLY )
	key = models.key_of( get_store( request ) , actor.user.id )
	if not key.current or not key.private_key:
		raise Refused( 404 , "there is no private key here" )
	return PrivateKey( private_key=key.private_key )


class SetKey( RequestType ):
	public_key: Annotated[ str , Meta( max_length=models.KEY_MAX , description="Armored. The name and address in it are public." ) ]
	private_key: Annotated[ str , Meta( max_length=models.KEY_MAX , description="Armored, and locked with a passphrase: one without is refused. Leave it out to sign with gpg yourself." ) ] = ""


@route(
	"POST /api/pgp-key" , summary="Set your signing key" ,
	tag="Blog" , access=SESSION_ONLY , errors=( 409 , ) ,
	description="Answers 409 while you have one: remove that first. Posts signed with an earlier key can still be checked." ,
)
def set_pgp_key( request: Request , body: SetKey ) -> SigningKey:
	refuse_key_born( request )
	key = models.set_key( get_store( request ) , actor_from( request ).user.id , body.public_key , body.private_key )
	audit( request , KIND_ADMIN , "signing key set" , { "user_id": key.user_id , "fingerprint": key.fingerprint } )
	return _row( key )


@route(
	"POST /api/pgp-key/delete" , summary="Remove your signing key" ,
	tag="Blog" , access=SESSION_ONLY ,
	description="It can be restored for ten minutes; after that the private half is gone. Its public half stays with the posts it signed." ,
)
def delete_pgp_key( request: Request ) -> OkReply:
	refuse_key_born( request )
	user_id = actor_from( request ).user.id
	models.delete_key( get_store( request ) , user_id )
	audit( request , KIND_ADMIN , "signing key removed" , { "user_id": user_id } )
	return OkReply( ok=True )


@route(
	"POST /api/pgp-key/restore" , summary="Restore your signing key" ,
	tag="Blog" , access=SESSION_ONLY , errors=( 409 , ) ,
	description="Bring back a key you removed in the last ten minutes." ,
)
def restore_pgp_key( request: Request ) -> SigningKey:
	refuse_key_born( request )
	try:
		key = models.restore_key( get_store( request ) , actor_from( request ).user.id )
	except RestoreError as refused:
		raise restore_refusal( refused ) from None
	audit( request , KIND_ADMIN , "signing key restored" , { "user_id": key.user_id , "fingerprint": key.fingerprint } )
	return _row( key )
