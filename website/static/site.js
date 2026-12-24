// Draws each post from its Markdown with the editor's renderer (md.js).
( function () {
	document.querySelectorAll( "[data-markdown]" ).forEach( function ( holder ) {
		const source = holder.textContent;
		try {
			Markdown.renderInto( holder , source );
		} catch ( error ) {
			// The words as written are better than nothing.
			holder.textContent = source;
			holder.classList.add( "plain" );
		}
		holder.classList.remove( "raw" );
	} );

	document.querySelectorAll( "[data-formulas]" ).forEach( function ( holder ) {
		Markdown.formulasIn( holder );
	} );

	document.querySelectorAll( "time[datetime]" ).forEach( function ( time ) {
		const when = new Date( time.dateTime );
		if ( isNaN( when ) ) return;
		time.textContent = when.toLocaleDateString( undefined , { year: "numeric" , month: "long" , day: "numeric" } );
		time.title = when.toLocaleString();
	} );

	const page = document.documentElement;
	const button = document.getElementById( "theme" );
	const label = function () { button.textContent = page.dataset.theme === "dark" ? button.dataset.light : button.dataset.dark; };
	button.addEventListener( "click" , function () {
		page.dataset.theme = page.dataset.theme === "dark" ? "light" : "dark";
		try { localStorage.setItem( "theme" , page.dataset.theme ); } catch ( error ) { /* storage is off */ }
		label();
	} );
	label();
	button.hidden = false;
}() );
