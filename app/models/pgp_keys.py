"""The PGP key an account signs its posts with.

The browser makes the key, or reads one its owner already has, and locks the
private half with a passphrase before it is sent (static/js/pgp.js). What is
stored is that locked copy, so this server cannot sign for anyone, and set_key
refuses a private key that has no passphrase.

Every fingerprint here is worked out from the public key itself: a post can
never claim to be signed by somebody else's.

Signatures are made and checked in browsers, or with gpg. The server only looks
at a signature's shape and that it names the account's own key.

A key that is removed or replaced leaves its public half behind (old), so the
posts it signed can still be checked.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import re
from dataclasses import dataclass , field
from datetime import datetime
from typing import Any , Iterator

from app.core.db import BUCKET_PGP_KEYS , BUCKET_USERS , Record , Store , Transaction
from app.core.error_codes import CODE_CONFLICT , CODE_INVALID , Coded
from app.models import RestoreGoneError , blogs , deleted_long_ago , from_iso , mark_deleted , to_iso , unmark_deleted , utc_now
from app.models.user_data import CopyOptions , IDMap , PartReport , register_user_data_not_copied
from app.models.users import User

# Characters of armor.
KEY_MAX = 100_000
SIGNATURE_MAX = 20_000

NOT_PUBLIC = "that is not a PGP public key"
NOT_PRIVATE = "that is not the private half of the public key"
NOT_LOCKED = "the private key has no passphrase"

_SECRET_KEY , _PUBLIC_KEY , _SECRET_SUBKEY , _PUBLIC_SUBKEY = 5 , 6 , 7 , 14
_SIGNATURE = 2


# -- reading OpenPGP (RFC 9580), as little of it as this needs -----------------


def _packets( armored: str , kind: str , limit: int ) -> Iterator[ tuple[ int , bytes ] ]:
	"""The packets in one armored block: their type and body. Raises
	ValueError for anything that is not exactly that."""
	if len( armored ) > limit:
		raise ValueError( "too long" )
	found = re.fullmatch( rf"-----BEGIN PGP {kind}-----\n((?:[A-Za-z]+: [ -~]*\n)*)[ \t]*\n([A-Za-z0-9+/=\n]+?)\n-----END PGP {kind}-----" , armored )
	if found is None:
		raise ValueError( "not armored" )
	# The last line can be a checksum, which nothing needs.
	lines = [ line for line in found.group( 2 ).split( "\n" ) if line and not re.fullmatch( r"=[A-Za-z0-9+/]{4}" , line ) ]
	try:
		data = base64.b64decode( "".join( lines ) , validate=True )
	except binascii.Error:
		raise ValueError( "not base64" ) from None
	at = 0

	def number( size: int ) -> int:
		nonlocal at
		if at + size > len( data ):
			raise ValueError( "cut short" )
		at += size
		return int.from_bytes( data[ at - size:at ] , "big" )

	while at < len( data ):
		head = number( 1 )
		if not head & 0x80:
			raise ValueError( "not a packet" )
		if head & 0x40:
			tag , size = head & 0x3F , number( 1 )
			if 192 <= size < 224:
				size = ( ( size - 192 ) << 8 ) + number( 1 ) + 192
			elif size == 255:
				size = number( 4 )
			elif size >= 224:
				raise ValueError( "a packet in pieces" )
		else:
			tag = ( head >> 2 ) & 0x0F
			if head & 0x03 == 3:
				raise ValueError( "a packet with no length" )
			size = number( 1 << ( head & 0x03 ) )
		if at + size > len( data ):
			raise ValueError( "cut short" )
		yield tag , data[ at:at + size ]
		at += size


def tidy( armored: str ) -> str:
	return "\n".join( line.rstrip() for line in armored.strip().splitlines() )


def fingerprint_of( public_key: str ) -> str:
	"""The key's fingerprint, in capitals. Raises a 400 for what is not one
	public key, or has a private part in it: this one is shown to everybody."""
	try:
		packets = list( _packets( public_key , "PUBLIC KEY BLOCK" , KEY_MAX ) )
	except ValueError:
		raise Coded( 400 , CODE_INVALID , NOT_PUBLIC ) from None
	tags = [ tag for tag , _ in packets ]
	if not packets or tags[ 0 ] != _PUBLIC_KEY or tags.count( _PUBLIC_KEY ) != 1 or _SECRET_KEY in tags or _SECRET_SUBKEY in tags:
		raise Coded( 400 , CODE_INVALID , NOT_PUBLIC )
	body = packets[ 0 ][ 1 ]
	if body[ :1 ] == b"\x04":
		return hashlib.sha1( b"\x99" + len( body ).to_bytes( 2 , "big" ) + body ).hexdigest().upper()
	if body[ :1 ] == b"\x06":
		return hashlib.sha256( b"\x9b" + len( body ).to_bytes( 4 , "big" ) + body ).hexdigest().upper()
	raise Coded( 400 , CODE_INVALID , "only version 4 and 6 PGP keys work here" )


def check_private( public_key: str , private_key: str ) -> None:
	"""That private_key belongs to public_key and every part of it is locked.
	A private packet is the public one, then a byte that is 0 when what
	follows is in the clear."""
	try:
		public = [ body for tag , body in _packets( public_key , "PUBLIC KEY BLOCK" , KEY_MAX ) if tag in ( _PUBLIC_KEY , _PUBLIC_SUBKEY ) ]
		packets = list( _packets( private_key , "PRIVATE KEY BLOCK" , KEY_MAX ) )
	except ValueError:
		raise Coded( 400 , CODE_INVALID , NOT_PRIVATE ) from None
	secret = [ body for tag , body in packets if tag in ( _SECRET_KEY , _SECRET_SUBKEY ) ]
	if not packets or packets[ 0 ][ 0 ] != _SECRET_KEY or not packets[ 0 ][ 1 ].startswith( public[ 0 ] ):
		raise Coded( 400 , CODE_INVALID , NOT_PRIVATE )
	for body in secret:
		own = next( ( each for each in public if body.startswith( each ) and len( body ) > len( each ) ) , None )
		if own is None:
			raise Coded( 400 , CODE_INVALID , NOT_PRIVATE )
		if body[ len( own ) ] == 0:
			raise Coded( 400 , CODE_INVALID , NOT_LOCKED )


# -- the record ----------------------------------------------------------------


@dataclass
class SigningKey:
	user_id: int
	# Empty once the key is gone for good and only old ones are left.
	fingerprint: str = ""
	public_key: str = ""
	private_key: str = ""
	created_at: datetime | None = None
	# Public keys used before, by fingerprint.
	old: dict[ str , str ] = field( default_factory=dict )
	deleted_at: datetime | None = None
	deleted_by: int | None = None

	@property
	def current( self ) -> bool:
		return self.fingerprint != "" and self.deleted_at is None

	def public( self , fingerprint: str ) -> str:
		"""The public key with that fingerprint, one no longer used too."""
		return self.public_key if fingerprint == self.fingerprint else self.old.get( fingerprint , "" )

	def retire( self ) -> None:
		"""Forget the private half, and keep the public one for old posts."""
		if self.fingerprint:
			self.old[ self.fingerprint ] = self.public_key
		self.fingerprint = self.public_key = self.private_key = ""
		self.created_at = self.deleted_at = self.deleted_by = None

	def to_record( self ) -> Record:
		return {
			"id": self.user_id ,
			"user_id": self.user_id ,
			"fingerprint": self.fingerprint ,
			"public_key": self.public_key ,
			"private_key": self.private_key ,
			"created_at": to_iso( self.created_at ) ,
			"old": self.old ,
			"deleted_at": to_iso( self.deleted_at ) ,
			"deleted_by": self.deleted_by ,
		}

	@classmethod
	def from_record( cls , record: Record ) -> "SigningKey":
		return cls(
			user_id=record[ "user_id" ] ,
			fingerprint=record[ "fingerprint" ] ,
			public_key=record[ "public_key" ] ,
			private_key=record[ "private_key" ] ,
			created_at=from_iso( record[ "created_at" ] ) ,
			old=dict( record[ "old" ] ) ,
			deleted_at=from_iso( record.get( "deleted_at" ) ) ,
			deleted_by=record.get( "deleted_by" ) ,
		)


def of_tx( tx: Transaction , user_id: int ) -> SigningKey:
	record = tx.get( BUCKET_PGP_KEYS , user_id )
	return SigningKey( user_id ) if record is None else SigningKey.from_record( record )


def key_of( store: Store , user_id: int ) -> SigningKey:
	with store.reading() as tx:
		return of_tx( tx , user_id )


def _made( user_id: int , public_key: str , private_key: str ) -> SigningKey:
	public_key , private_key = tidy( public_key ) , tidy( private_key )
	fingerprint = fingerprint_of( public_key )
	if private_key:
		check_private( public_key , private_key )
	return SigningKey( user_id , fingerprint , public_key , private_key , utc_now() )


def set_key( store: Store , user_id: int , public_key: str , private_key: str ) -> SigningKey:
	"""The account's key. A private half can be left out by someone who signs
	with gpg. One that is there already has to be removed first, so that its
	private half is never lost by accident."""
	made = _made( user_id , public_key , private_key )
	with store.transaction() as tx:
		before = of_tx( tx , user_id )
		if before.current:
			raise Coded( 409 , CODE_CONFLICT , "you have a signing key already; remove it first" )
		before.retire()
		made.old = { name: key for name , key in before.old.items() if name != made.fingerprint }
		tx.put( BUCKET_PGP_KEYS , user_id , made.to_record() )
	blogs.changed()
	return made


def delete_key( store: Store , user_id: int ) -> None:
	with store.transaction() as tx:
		key = of_tx( tx , user_id )
		if not key.current:
			raise Coded( 404 , "not_found" , "you have no signing key" )
		record = key.to_record()
		mark_deleted( record , user_id )
		tx.put( BUCKET_PGP_KEYS , user_id , record )
	blogs.changed()


def restore_key( store: Store , user_id: int ) -> SigningKey:
	"""Undo delete_key, within the undo window. Raises a RestoreError."""
	with store.transaction() as tx:
		record = tx.get( BUCKET_PGP_KEYS , user_id )
		if record is None:
			raise RestoreGoneError()
		unmark_deleted( record , user_id , False , None )
		tx.put( BUCKET_PGP_KEYS , user_id , record )
	blogs.changed()
	return SigningKey.from_record( record )


def check_signature_tx( tx: Transaction , user_id: int , signature: str , fingerprint: str ) -> None:
	"""Refuse what cannot be a signature by the account's key. Whether it is a
	good one is for whoever checks it: see the module's note."""
	key = of_tx( tx , user_id )
	if not key.current or key.fingerprint != fingerprint:
		raise Coded( 409 , CODE_CONFLICT , "that signature is not by your signing key" )
	try:
		tags = [ tag for tag , _ in _packets( signature , "SIGNATURE" , SIGNATURE_MAX ) ]
	except ValueError:
		tags = []
	if tags != [ _SIGNATURE ]:
		raise Coded( 400 , CODE_INVALID , "that is not one detached PGP signature" )


def purge( store: Store ) -> int:
	"""For housekeeping: the private half of a key removed too long ago to put
	back, and the keys of accounts that are gone."""
	with store.reading() as tx:
		accounts = { key for key , _ in tx.all( BUCKET_USERS ) }
		waiting = [ key for key , record in tx.all( BUCKET_PGP_KEYS ) if deleted_long_ago( record ) ]
	removed = store.delete_where( BUCKET_PGP_KEYS , lambda _key , record: record[ "user_id" ] not in accounts )
	for user_id in waiting:
		with store.transaction() as tx:
			record = tx.get( BUCKET_PGP_KEYS , user_id )
			if record is None or not deleted_long_ago( record ):
				continue
			key = SigningKey.from_record( record )
			key.retire()
			tx.put( BUCKET_PGP_KEYS , user_id , key.to_record() )
			removed += 1
	return removed


# -- an account's move to another instance --------------------------------------


def _export( tx: Transaction , user: User , out: Any ) -> None:
	key = of_tx( tx , user.id )
	if key.current:
		out.write( { "public_key": key.public_key , "private_key": key.private_key } )


def _import( tx: Transaction , user: User , reader: Any , ids: IDMap , options: CopyOptions ) -> PartReport:
	from app.models.transfer import BadBundleError

	report = PartReport()
	for record in reader:
		try:
			made = _made( user.id , record[ "public_key" ] , record[ "private_key" ] )
		except ( KeyError , TypeError , AttributeError , Coded ):
			raise BadBundleError( "a pgp_keys record is not a key" ) from None
		before = of_tx( tx , user.id )
		if before.current:
			report.skipped += 1
			continue
		before.retire()
		made.old = before.old
		tx.put( BUCKET_PGP_KEYS , user.id , made.to_record() )
		report.copied += 1
	return report


def _left( tx: Transaction , user: User ) -> None:
	tx.delete( BUCKET_PGP_KEYS , user.id )


register_user_data_not_copied( "pgp_keys" , "a signing key is one person's" , export=_export , import_=_import , left=_left )
