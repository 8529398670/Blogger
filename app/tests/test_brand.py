"""The app's icon (app/core/brand.py): what is drawn, and whose logo wins."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.core import brand


class BrandIcon( unittest.TestCase ):
	def setUp( self ) -> None:
		made = tempfile.TemporaryDirectory()
		self.addCleanup( made.cleanup )
		self.data , self.static = Path( made.name , "data" ) , Path( made.name , "static" )
		self.data.mkdir()
		self.static.mkdir()
		self.icons = brand.Icons( self.static )
		self.made = brand.from_settings( "Blogger" )

	def logo( self , color: str ) -> bytes:
		return brand.picture( brand.from_settings( "Logo" , color ) , 16 )

	def test_initials_replace_the_mark_only_when_set( self ) -> None:
		lettered = brand.from_settings( "Blogger" , initials="B" )
		self.assertNotEqual( brand.svg( self.made ) , brand.svg( lettered ) )

	def test_the_icon_keeps_its_own_colors_until_an_accent_is_set( self ) -> None:
		self.assertIn( brand.ICON_GROUND.encode() , brand.svg( self.made ) )
		self.assertNotIn( self.made.accent.encode() , brand.svg( self.made ) )
		self.assertIn( b"#112233" , brand.svg( brand.from_settings( "Blogger" , "#112233" ) ) )

	def test_the_data_directory_wins_and_a_change_shows( self ) -> None:
		drawn = self.icons.current( self.made , self.data )[ "/icon-512.png" ][ 0 ]
		shared , own = self.logo( "#112233" ) , self.logo( "#aabbcc" )
		( self.static / "icon.png" ).write_bytes( shared )
		self.assertEqual( self.icons.current( self.made , self.data )[ "/icon-512.png" ][ 0 ] , shared )
		( self.data / "icon.png" ).write_bytes( own )
		self.assertEqual( self.icons.current( self.made , self.data )[ "/icon-512.png" ][ 0 ] , own )
		( self.data / "icon.png" ).write_bytes( b"not a picture" )
		( self.static / "icon.png" ).unlink()
		self.assertEqual( self.icons.current( self.made , self.data )[ "/icon-512.png" ][ 0 ] , drawn )


if __name__ == "__main__":
	unittest.main()
