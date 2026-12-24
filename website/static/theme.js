// Before the first paint: the reader's own choice of light or dark, else their
// system's, and the site's accent color.
( function () {
	const page = document.documentElement;
	let chosen = "";
	try { chosen = localStorage.getItem( "theme" ) || ""; } catch ( error ) { /* storage is off */ }
	const dark = chosen ? chosen === "dark" : matchMedia( "(prefers-color-scheme: dark)" ).matches;
	page.dataset.theme = dark ? "dark" : "light";
	page.classList.add( "js" );
	if ( /^#[0-9a-f]{6}$/i.test( page.dataset.accent || "" ) ) page.style.setProperty( "--accent" , page.dataset.accent );
}() );
