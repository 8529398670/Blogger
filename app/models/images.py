"""Uploaded files shown as pictures: which ones may be, and how they are sent.

A file is a picture by its first bytes, never by its name or what the uploader
called it, and only in the four formats below. SVG is not one: it can carry
scripts. Everything else is a download (app/routes/files.py).
"""
from __future__ import annotations

from typing import Iterator

from app.core.db import Store
from app.models import files


def picture_type( start: bytes ) -> str:
	"""The media type of a PNG, JPEG, GIF or WebP, or "" for anything else."""
	if start.startswith( b"\x89PNG\r\n\x1a\n" ):
		return "image/png"
	if start.startswith( b"\xff\xd8\xff" ):
		return "image/jpeg"
	if start[ :6 ] in ( b"GIF87a" , b"GIF89a" ):
		return "image/gif"
	if start[ :4 ] == b"RIFF" and start[ 8:12 ] == b"WEBP":
		return "image/webp"
	return ""


def open_picture( store: Store , file: files.File | None ) -> tuple[ str , Iterator[ bytes ] ] | None:
	"""Its type and its bytes, or None when it is not a finished picture."""
	if file is None or file.deleted or file.state != files.READY or file.size == 0:
		return None
	try:
		pieces = iter( files.FileReader( store , file ) )
		first = next( pieces )
	except files.FileMissingError:
		return None
	kind = picture_type( first )
	if not kind:
		pieces.close()  # type: ignore[attr-defined]
		return None

	def whole() -> Iterator[ bytes ]:
		yield first
		yield from pieces

	return kind , whole()
