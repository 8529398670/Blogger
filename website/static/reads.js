// Counts this visit: that the page was opened, and how long it is actively
// read. A tab nobody has touched for a minute, or cannot see, adds nothing.
//
// What it sends is the page, a random id this browser made up, and a number
// of seconds. Losing a report loses a few seconds and nothing else.
( function () {
	const IDLE_MS = 60000;
	const REPORT_SECONDS = 15;
	const read = ( key ) => { try { return localStorage.getItem( key ); } catch ( error ) { return null; } };
	const keep = ( key , value ) => { try { localStorage.setItem( key , value ); } catch ( error ) { /* storage is off */ } };

	// The switch on /settings/visits.
	const button = document.getElementById( "count-me" );
	if ( button ) {
		const said = document.getElementById( "counted" );
		const paint = function () {
			const off = read( "uncounted" ) === "1";
			said.textContent = off ? said.dataset.off : said.dataset.on;
			button.textContent = off ? button.dataset.off : button.dataset.on;
		};
		button.addEventListener( "click" , function () {
			keep( "uncounted" , read( "uncounted" ) === "1" ? "0" : "1" );
			paint();
		} );
		paint();
		button.hidden = false;
	}

	const page = document.body.dataset;
	if ( page.readsBlog === undefined || navigator.webdriver ) return;

	const visitor = ( function () {
		const kept = read( "visitor" );
		if ( /^[0-9a-f]{32}$/.test( kept || "" ) ) return kept;
		const made = Array.from( crypto.getRandomValues( new Uint8Array( 16 ) ) , ( byte ) => byte.toString( 16 ).padStart( 2 , "0" ) ).join( "" );
		keep( "visitor" , made );
		return made;
	}() );

	let opened = false;
	let seconds = 0;
	let touched = performance.now();
	let ticked = touched;

	const report = function () {
		const whole = Math.floor( seconds );
		seconds -= whole;
		// Asked each time: it may have been switched off in another tab.
		if ( read( "uncounted" ) === "1" ) return;
		navigator.sendBeacon( "/settings/reads" , JSON.stringify( { blog: page.readsBlog , link: page.readsLink , visitor: visitor , seconds: whole } ) );
	};
	const open = function () {
		if ( opened || document.hidden ) return;
		opened = true;
		report();
	};
	const tick = function () {
		const now = performance.now();
		// A computer that slept did not read.
		const passed = Math.min( now - ticked , 2000 );
		ticked = now;
		if ( document.hidden || now - touched > IDLE_MS ) return;
		seconds += passed / 1000;
		if ( seconds >= REPORT_SECONDS ) report();
	};
	const leave = function () {
		if ( opened && seconds >= 1 ) report();
	};

	[ "scroll" , "pointermove" , "pointerdown" , "touchmove" , "wheel" , "keydown" ].forEach( function ( name ) {
		window.addEventListener( name , () => { touched = performance.now(); } , { passive: true , capture: true } );
	} );
	document.addEventListener( "visibilitychange" , function () {
		if ( document.hidden ) {
			leave();
			return;
		}
		touched = ticked = performance.now();
		open();
	} );
	window.addEventListener( "pagehide" , leave );
	window.setInterval( tick , 1000 );
	open();
}() );
