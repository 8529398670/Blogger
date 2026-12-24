// Draws each post from its Markdown with the editor's renderer (md.js).
( function () {
	// The post's Markdown as it came, before it is drawn.
	const article = document.querySelector( "article > [data-markdown]" );
	const shown = article ? article.textContent : "";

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

	// A signed post: check its signature with the key it names. The renderer's
	// words have to be the signed ones too, or this would vouch for others.
	const check = document.getElementById( "check" );
	const loadScript = function ( address ) {
		return new Promise( function ( resolve , reject ) {
			if ( window.openpgp ) { resolve(); return; }
			const script = document.createElement( "script" );
			script.src = address;
			script.onload = resolve;
			script.onerror = reject;
			document.head.appendChild( script );
		} );
	};
	const read = async function ( address ) {
		const answer = await fetch( address );
		if ( !answer.ok ) throw new Error( String( answer.status ) );
		return new Uint8Array( await answer.arrayBuffer() );
	};
	const verify = async function () {
		const said = check.dataset;
		const words = new TextDecoder();
		const [ , text , signature , key ] = await Promise.all( [ loadScript( said.script ) , read( said.text ) , read( said.signature ) , read( said.key ) ] );
		const publicKey = await openpgp.readKey( { armoredKey: words.decode( key ) } );
		if ( publicKey.getFingerprint().toUpperCase() !== said.fingerprint ) return false;
		// A browser reads every line ending in a page as \n.
		if ( !words.decode( text ).replace( /\r\n?/g , "\n" ).endsWith( "\n\n" + shown + "\n" ) ) return false;
		const result = await openpgp.verify( {
			message: await openpgp.createMessage( { binary: text } ),
			signature: await openpgp.readSignature( { armoredSignature: words.decode( signature ) } ),
			verificationKeys: publicKey,
		} );
		return result.signatures[ 0 ].verified.then( () => true , () => false );
	};
	if ( check ) {
		check.hidden = false;
		check.addEventListener( "click" , async function () {
			const answer = document.getElementById( "checked" );
			answer.textContent = check.dataset.checking;
			answer.className = "";
			check.disabled = true;
			try {
				const good = await verify();
				answer.textContent = good ? check.dataset.good : check.dataset.bad;
				answer.className = good ? "good" : "bad";
			} catch ( error ) {
				answer.textContent = check.dataset.failed;
			}
			check.disabled = false;
		} );
	}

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
