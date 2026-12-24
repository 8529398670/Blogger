// Before the first paint: the reader's own choice of light or dark, else their
// system's, and the site's or the blog's own colors.
( function () {
	const page = document.documentElement;
	let chosen = "";
	try { chosen = localStorage.getItem( "theme" ) || ""; } catch ( error ) { /* storage is off */ }
	const dark = chosen ? chosen === "dark" : matchMedia( "(prefers-color-scheme: dark)" ).matches;
	page.dataset.theme = dark ? "dark" : "light";
	page.classList.add( "js" );
	[ "accent" , "tint" ].forEach( function ( name ) {
		if ( /^#[0-9a-f]{6}$/i.test( page.dataset[ name ] || "" ) ) page.style.setProperty( "--" + name , page.dataset[ name ] );
	} );
}() );
