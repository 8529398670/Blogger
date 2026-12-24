// Markdown to DOM. Not markdown to an HTML string -- there is no point in
// this file where user text becomes markup that something later parses.
//
// That is the whole reason this exists instead of a vendored library. Every
// node is built with createElement and every piece of text lands in a text
// node, so a post containing "<img src=x onerror=alert(1)>" renders as those
// literal characters and there is no sanitizer to get wrong. Raw HTML in
// markdown is therefore not supported, on purpose.
//
// The one exception is mathematics. TeX is not markup and cannot be typeset
// by hand, so formulas are handed to KaTeX -- which also builds real nodes
// rather than an HTML string, and with trust off cannot emit a link, an
// image or a script. See the "math" section below for how a formula survives
// a round trip: its source, never its rendering, is what is stored.
//
// Chemistry goes between the same dollars as everything else. Nothing has to
// be marked as chemical: "$2H2 + O2 -> 2H2O$" is recognised as a reaction and
// "$E = mc^2$" is not. That test is the "chemistry, or mathematics?" section.
const Markdown = {
	// Only schemes that can do nothing but navigate. "javascript:" and "data:"
	// are the two that turn a link into code execution, and a link is the one
	// place a reader's click is enough to trigger it.
	safeUrl( raw ) {
		const url = String( raw || "" ).trim();
		if ( url === "" ) return null;
		if ( /^(https?:|mailto:)/i.test( url ) ) return url;
		if ( /^[/#?]/.test( url ) ) return url;
		// A bare "example.com/page" is a link people expect to work.
		if ( /^[\w.-]+\.[a-z]{2,}(\/|$)/i.test( url ) ) return "https://" + url;
		return null;
	},

	// -----------------------------------------------------------------------
	// inline
	// -----------------------------------------------------------------------

	// Ordered by precedence. Code spans come first so that backticks protect
	// whatever is inside them from every other rule -- `**not bold**` has to
	// stay literal.
	inlineRules: [
		{ name: "code" , pattern: /^(`+)([\s\S]*?[^`])\1(?!`)/ },
		{ name: "math" , pattern: /^\$([^$\n]+)\$(?!\d)/ },
		{ name: "image" , pattern: /^!\[([^\]]*)\]\(([^)\s]+)(?:\s+"([^"]*)")?\)/ },
		{ name: "link" , pattern: /^\[([^\]]*)\]\(([^)\s]+)(?:\s+"([^"]*)")?\)/ },
		// "(?!\*)" lets "***both***" close as emphasis inside strong, and the
		// "**...**" inside the em rule lets strong sit inside emphasis.
		{ name: "strong" , pattern: /^\*\*((?:\\[\s\S]|[^\\])+?)\*\*(?!\*)/ },
		{ name: "strong" , pattern: /^__((?:\\[\s\S]|[^\\])+?)__(?!_)/ , intraword: false },
		{ name: "del" , pattern: /^~~((?:\\[\s\S]|[^\\])+?)~~/ },
		{ name: "mark" , pattern: /^==((?:\\[\s\S]|[^\\])+?)==/ },
		{ name: "em" , pattern: /^\*((?=[^*\s]|\*\*[^*\s])(?:\\[\s\S]|\*\*[^*]+\*\*|[^*\\])+)\*(?!\*)/ },
		{ name: "em" , pattern: /^_((?=[^_\s])(?:\\[\s\S]|__[^_]+__|[^_\\])+)_(?![A-Za-z0-9])/ , intraword: false },
		{ name: "auto" , pattern: /^<((?:https?:\/\/|mailto:)[^>\s]+)>/ },
		{ name: "url" , pattern: /^(https?:\/\/[^\s<>()]*[^\s<>().,;:!?'"*_~=])/ },
	],

	inline( text , into ) {
		const target = into || document.createDocumentFragment();
		let rest = String( text );
		let plain = "";
		// Tracked so the underscore rules can tell "_emphasis_" from the
		// underscores inside snake_case_names -- the second is far more common in
		// posts that contain code, and turning it into italics silently rewrites
		// an identifier.
		let previous = "";

		const flush = function () {
			if ( plain !== "" ) {
				target.appendChild( document.createTextNode( plain ) );
				plain = "";
			}
		};

		while ( rest.length > 0 ) {
			// A backslash escape is the reader saying "this character is not
			// syntax". Handling it before the rules is what makes that true.
			if ( rest[ 0 ] === "\\" && rest.length > 1 && /[\\`*_{}[\]()#+\-.!~=<>|$]/.test( rest[ 1 ] ) ) {
				// An escaped "$" is the one case where losing the escape would cost
				// the author something they cannot get back: promoteMathSource would
				// read the bare dollars it leaves behind as a formula the editor had
				// failed to build, and turn "\$5\$" into mathematics. The mark says
				// "these dollars are already literal", and is rebuilt on every render
				// rather than stored, so nothing has to carry it.
				if ( rest[ 1 ] === "$" && target.setAttribute != null ) {
					target.setAttribute( "data-literal-dollar" , "" );
				}
				plain += rest[ 1 ];
				previous = rest[ 1 ];
				rest = rest.slice( 2 );
				continue;
			}
			// Two trailing spaces, or a lone backslash, before a newline is a hard
			// line break -- the one piece of whitespace markdown treats as content.
			if ( /^(?:  |\\)\n/.test( rest ) ) {
				flush();
				target.appendChild( document.createElement( "br" ) );
				rest = rest.replace( /^(?:  |\\)\n/ , "" );
				continue;
			}

			let matched = false;
			for ( let index = 0; index < this.inlineRules.length; index += 1 ) {
				const rule = this.inlineRules[ index ];
				if ( rule.intraword === false && /[A-Za-z0-9]/.test( previous ) ) continue;
				const found = rule.pattern.exec( rest );
				if ( !found ) continue;

				const node = this.inlineNode( rule.name , found );
				if ( node == null ) continue;

				flush();
				target.appendChild( node );
				previous = found[ 0 ].slice( -1 );
				rest = rest.slice( found[ 0 ].length );
				matched = true;
				break;
			}
			if ( matched ) continue;

			// Everything up to the next character that could open something, in
			// one step: a long paragraph is otherwise a dozen tests a letter.
			const run = /^[\s\S][^\\`$![*_~=<h \n]*/.exec( rest )[ 0 ];
			plain += run;
			previous = run.slice( -1 );
			rest = rest.slice( run.length );
		}

		flush();
		return target;
	},

	insideLink: false,

	anchor( href , title ) {
		const anchor = document.createElement( "a" );
		anchor.setAttribute( "href" , href );
		// The page a link opens gets no handle back into this one.
		anchor.setAttribute( "rel" , "noopener noreferrer" );
		anchor.setAttribute( "target" , "_blank" );
		if ( title ) anchor.setAttribute( "title" , title );
		return anchor;
	},

	inlineNode( name , found ) {
		if ( name === "math" ) {
			// Pandoc's rule, and the reason "$5 and $10" is a price rather than a
			// formula: no space just inside either delimiter, and no digit after
			// the closing one (that is in the pattern). Returning null puts the
			// "$" back in the running text instead of consuming it.
			if ( /^\s|\s$/.test( found[ 1 ] ) ) return null;
			return this.math( found[ 1 ] , "inline" );
		}
		if ( name === "code" ) {
			const code = document.createElement( "code" );
			code.textContent = found[ 1 ].length > 1 ? found[ 2 ].replace( /^ ([\s\S]*) $/ , "$1" ) : found[ 2 ];
			return code;
		}
		if ( name === "image" ) {
			const source = this.safeUrl( found[ 2 ] );
			if ( source == null ) return null;
			// Only pictures uploaded here are shown. One on another site would tell
			// that site who reads the post, and the Content-Security-Policy blocks
			// it: it becomes a link. data-image is how mdwrite.js knows to write it
			// back as the image it was.
			if ( /^\/media\/[\w-]+$/.test( source ) === false ) {
				const away = this.anchor( source , found[ 3 ] );
				away.setAttribute( "data-image" , found[ 1 ] || "" );
				away.textContent = found[ 1 ] || source;
				return away;
			}
			const image = document.createElement( "img" );
			image.setAttribute( "src" , source );
			image.setAttribute( "alt" , found[ 1 ] || "" );
			if ( found[ 3 ] ) image.setAttribute( "title" , found[ 3 ] );
			return image;
		}
		if ( name === "link" || name === "auto" || name === "url" ) {
			const href = this.safeUrl( name === "link" ? found[ 2 ] : found[ 1 ] );
			if ( href == null ) return null;
			// A link's own words cannot hold another link.
			if ( this.insideLink ) return null;
			const anchor = this.anchor( href , name === "link" ? found[ 3 ] : null );
			if ( name === "link" ) {
				this.insideLink = true;
				try { this.inline( found[ 1 ] , anchor ); } finally { this.insideLink = false; }
			} else {
				anchor.textContent = found[ 1 ];
			}
			return anchor;
		}

		const tags = { strong: "strong" , em: "em" , del: "del" , mark: "mark" };
		const element = document.createElement( tags[ name ] );
		this.inline( found[ 1 ] , element );
		return element;
	},

	// -----------------------------------------------------------------------
	// math
	// -----------------------------------------------------------------------
	//
	// A formula is stored, searched and edited as its source; the glyphs are a
	// view of it. So the source lives on the element in data-math and every
	// other part of the app -- the serialiser writing markdown back out, the
	// plain-text preview, the editor's click-to-edit -- reads it from there
	// rather than trying to reverse-engineer KaTeX's spans.
	//
	// Which also means the app is honest when KaTeX is missing: nothing is
	// lost, the formula simply reads as the source the author typed.

	// Everything KaTeX is allowed to do. The defaults would already refuse to
	// build a link or an image, but a post can be handed to anyone through a
	// link, so the two that matter are named rather than assumed:
	// trust off, and a ceiling on the sizes a formula can ask for.
	katexOptions( display ) {
		return {
			displayMode: display === true,
			// A mistyped formula shows as red source with the parser's complaint in
			// its tooltip. Throwing would take the rest of the post down with it.
			throwOnError: false,
			strict: false,
			// No \href, no \url, no \includegraphics -- with this off KaTeX renders
			// them as inert error text instead of markup that navigates or loads.
			trust: false,
			// \rule{9999em}{9999em} is otherwise a one-line way to push a
			// post's layout off the screen.
			maxSize: 30,
			maxExpand: 1000,
			// The MathML copy is what a screen reader reads, and what a copy-paste
			// out of a rendered formula puts on the clipboard as TeX. It costs a
			// hidden duplicate of every formula, which is why toPlainText below
			// reads data-math instead of the rendered text.
			output: "htmlAndMathml",
		};
	},

	// mode is "inline" or "display": where the formula sits, not what is in it.
	// Whether it is chemistry or mathematics is decided at typeset time and is
	// not recorded anywhere, because the source is the only thing that has to
	// survive a round trip.
	math( source , mode ) {
		const display = mode === "display";
		const element = document.createElement( display ? "div" : "span" );
		element.className = display ? "math math-display" : "math math-inline";
		element.setAttribute( "data-math" , String( source ) );
		element.setAttribute( "data-math-mode" , mode );
		element.textContent = String( source );
		// One atom as far as the editor is concerned. The caret belongs beside a
		// formula, never inside KaTeX's spans, where an edit would mean nothing
		// and could not be written back to source.
		element.setAttribute( "contenteditable" , "false" );
		return element;
	},

	// -----------------------------------------------------------------------
	// chemistry, or mathematics?
	// -----------------------------------------------------------------------
	//
	// Both are written between dollars, so something has to tell them apart.
	// This is that something, and every test in it leans the same way: when in
	// doubt, mathematics. Reading "H2O" as maths gives italic letters, which is
	// only ugly; reading "E=mc^2" as chemistry gives nonsense.
	//
	// The escape hatch in both directions is a backslash. "$\ce{N}$" is
	// chemistry however it looks, and any TeX command at all -- "$\text{H2O}$"
	// -- is maths.

	// Longest-first matching happens in the loop, not here: "Cl" is chlorine,
	// never carbon followed by a letter. D and T are not elements but are how
	// deuterium and tritium are written, and "D2O" is a thing people write.
	ELEMENTS: new Set( ( "H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca " +
		"Sc Ti V Cr Mn Fe Co Ni Cu Zn Ga Ge As Se Br Kr Rb Sr Y Zr Nb Mo Tc Ru " +
		"Rh Pd Ag Cd In Sn Sb Te I Xe Cs Ba La Ce Pr Nd Pm Sm Eu Gd Tb Dy Ho Er " +
		"Tm Yb Lu Hf Ta W Re Os Ir Pt Au Hg Tl Pb Bi Po At Rn Fr Ra Ac Th Pa U " +
		"Np Pu Am Cm Bk Cf Es Fm Md No Lr Rf Db Sg Bh Hs Mt Ds Rg Cn Nh Fl Mc " +
		"Lv Ts Og D T" ).split( " " ) ),

	// mhchem's arrows, and the state a species is in. Neither is something
	// anyone types in maths without a backslash, so either one settles it.
	CHEMISTRY_ARROW: /<->|<=>>|<<=>|<=>|->|<-/,
	CHEMISTRY_STATE: /\((?:s|l|g|aq|cr)\)/,

	looksLikeChemistry( source ) {
		const text = String( source ).trim();
		if ( text === "" ) return false;
		// mhchem notation has no backslashes in it. That one fact keeps every
		// formula that spells itself out -- \frac, \alpha, \ce{} written on
		// purpose -- clear of the guesswork below.
		if ( text.indexOf( "\\" ) !== -1 ) return false;
		// A reaction on several lines is an aligned environment, which is maths.
		if ( text.indexOf( "\n" ) !== -1 ) return false;

		if ( this.CHEMISTRY_ARROW.test( text ) ) return true;
		if ( this.CHEMISTRY_STATE.test( text ) ) return true;
		return this.looksLikeFormula( text );
	},

	// A formula all the way through: element symbols, counts, charges, brackets,
	// bonds, and the "+" between species. One character that fits none of those
	// and it is not chemistry.
	looksLikeFormula( text ) {
		// What no variable is ever spelled with: a count written straight after a
		// symbol ("H2", "SO4"), or a charge ("^2-", "Na+").
		const counted = /[A-Z][a-z]?\d/.test( text ) ||
			/\^\d*[+-]/.test( text ) ||
			/[A-Za-z\d)\]}][+-]+(?=$|\s)/.test( text );

		let rest = text;
		let symbols = 0;

		while ( rest.length > 0 ) {
			const letters = /^[A-Z][a-z]?/.exec( rest );
			if ( letters ) {
				let symbol = letters[ 0 ];
				if ( symbol.length === 2 && this.ELEMENTS.has( symbol ) === false ) symbol = symbol[ 0 ];
				if ( this.ELEMENTS.has( symbol ) === false ) return false;
				symbols += 1;
				rest = rest.slice( symbol.length );
				continue;
			}
			// An isotope wears its mass number in front: "^{227}_{90}Th". That is
			// the only underscore a formula has, which is what keeps "H_2O" -- the
			// TeX spelling, with the "_" after the symbol -- on the maths side.
			const isotope = /^\^\{?\d+\}?(?:_\{?\d+\}?)?/.exec( rest );
			if ( isotope ) { rest = rest.slice( isotope[ 0 ].length ); continue; }

			// Counts, charges, brackets, hydrates, bonds, separators.
			const rubble = /^(?:\^\d*[+-]+|\d+|[-+^()[\]{}·.*=#,;\s])/.exec( rest );
			if ( rubble == null ) return false;
			rest = rest.slice( rubble[ 0 ].length );
		}

		// "H2O" and "NaCl", but not "N" -- one symbol on its own with nothing
		// else to go on is far more often the variable N than it is nitrogen.
		return symbols > 0 && ( counted || symbols > 1 );
	},

	// Typesetting is a separate pass from rendering because it is the expensive
	// half and not every caller wants it: toPlainText builds a fragment only to
	// read its text, and paying for KaTeX there would put a full typeset on the
	// path of every save.
	//
	// Idempotent -- a formula that already has its glyphs is left alone -- so it
	// is safe to call on a subtree that is partly rendered, which is what a
	// paste into the editor produces.
	//
	// KaTeX builds its nodes with createElement and sets their styles through
	// the CSSOM, so the policy in app/core/middleware.py lets all of it through. The
	// exceptions are three style attributes -- \pmb and \fcolorbox in the
	// hidden MathML copy, and the red on a formula that failed to parse -- which
	// the browser refuses and logs. Nothing is lost: the visible half of each is
	// drawn the ordinary way, and style.css colours .katex-error itself.
	typeset( root ) {
		const engine = window.katex;
		if ( root == null || engine == null || typeof root.querySelectorAll !== "function" ) return root;

		const pending = Array.from( root.querySelectorAll( "[data-math]" ) );
		// querySelectorAll looks at descendants only, and re-rendering one edited
		// formula passes that formula itself.
		if ( root.hasAttribute != null && root.hasAttribute( "data-math" ) ) pending.unshift( root );

		const self = this;
		pending.forEach( function ( element ) {
			if ( element.querySelector( ".katex" ) != null ) return;
			const source = element.getAttribute( "data-math" ) || "";
			const display = element.getAttribute( "data-math-mode" ) === "display";
			// The stored source is what the author typed. \ce{} is what mhchem
			// needs to see, and it is added here rather than saved, so a post keeps
			// saying "2H2 + O2 -> 2H2O" on disk.
			const expression = self.looksLikeChemistry( source ) ? "\\ce{" + source + "}" : source;
			try {
				engine.render( expression , element , self.katexOptions( display ) );
			} catch ( renderError ) {
				// throwOnError is off, so getting here means KaTeX itself failed
				// rather than the formula being wrong. Put the source back.
				element.textContent = source;
			}
		} );
		return root;
	},

	// A formula's *source* can reach the editor without passing an input rule,
	// for the same reasons a built one can: a paste, a drag, an undo, a bulk
	// insertion by the browser. The inline rules only fire on the keystroke
	// that closes a formula, so text arriving any other way stays as literal
	// dollars -- and the serialiser, seeing characters it would read back as
	// syntax, escapes them. "$\ce{H2O}$" becomes "\$\\ce{H2O}\$" in the file,
	// which renders as those literal characters ever after: the formula is not
	// hidden, it is gone, and no amount of retyping in the live view brings it
	// back.
	//
	// So this is the sweep for source, next to the one for glyphs. It leaves
	// the DOM saying what a fresh render of the serialised markdown would say,
	// which is the round trip this file and mdwrite.js are supposed to agree on.
	//
	// `skip` is the text node the caret is in, which belongs to the inline
	// rules: promoting mid-keystroke would render a formula the author is still
	// halfway through typing.
	promoteMathSource( root , skip ) {
		if ( root == null || typeof root.querySelectorAll !== "function" ) return false;
		if ( typeof document.createTreeWalker !== "function" ) return false;

		const walker = document.createTreeWalker( root , NodeFilter.SHOW_TEXT , null );
		const candidates = [];
		let node = walker.nextNode();

		while ( node != null ) {
			const value = node.nodeValue || "";
			const parent = node.parentElement;
			// Inside code nothing is markdown; inside a formula, built or open for
			// editing, the dollars are the thing being rendered or corrected; and
			// an escaped dollar was already declared literal by its author.
			const inert = parent != null && parent.closest(
				"pre, code, [data-math], [data-math-source], [data-literal-dollar]" ) != null;
			// "$$" belongs to the display rules, and reading it here would take one
			// of its two dollars and leave the other behind as text.
			if ( node !== skip && inert === false && value.indexOf( "$$" ) === -1 &&
				this.INLINE_MATH.test( value ) ) {
				candidates.push( node );
			}
			node = walker.nextNode();
		}
		if ( candidates.length === 0 ) return false;

		const self = this;
		candidates.forEach( function ( text ) {
			text.replaceWith( self.splitMathSource( text.nodeValue ) );
		} );
		return true;
	},

	// Only the formulas come out. Everything around them is kept as the exact
	// characters it already was: this text has been rendered once, so putting
	// it back through inline() would read an asterisk the author escaped as
	// emphasis and a bracket as a link -- rendering the same run twice.
	splitMathSource( value ) {
		const fragment = document.createDocumentFragment();
		const pattern = new RegExp( this.INLINE_MATH.source , "g" );
		let cursor = 0;
		let found = pattern.exec( value );

		while ( found != null ) {
			if ( found.index > cursor ) {
				fragment.appendChild( document.createTextNode( value.slice( cursor , found.index ) ) );
			}
			fragment.appendChild( this.math( found[ 0 ].slice( 1 , -1 ) , "inline" ) );
			cursor = found.index + found[ 0 ].length;
			found = pattern.exec( value );
		}
		if ( cursor < value.length ) {
			fragment.appendChild( document.createTextNode( value.slice( cursor ) ) );
		}
		return fragment;
	},

	// Typeset the formulas in an element's plain text and nothing else, for a
	// title: "Why $E = mc^2$ matters", where an asterisk is an asterisk.
	formulasIn( element ) {
		element.replaceChildren( this.splitMathSource( element.textContent ) );
		return this.typeset( element );
	},

	// inlineRules' formula test, unanchored: a body with no space just inside
	// either delimiter, and no digit after the closing one.
	INLINE_MATH: /\$[^$\s\n](?:[^$\n]*[^$\s\n])?\$(?!\d)/,

	// -----------------------------------------------------------------------
	// blocks
	// -----------------------------------------------------------------------

	render( text ) {
		const fragment = document.createDocumentFragment();
		const lines = String( text == null ? "" : text ).replace( /\r\n?/g , "\n" ).split( "\n" );
		let cursor = 0;

		while ( cursor < lines.length ) {
			const line = lines[ cursor ];

			if ( line.trim() === "" ) { cursor += 1; continue; }

			const fence = /^\s*(`{3,}|~{3,})\s*([\w+#.-]*)\s*$/.exec( line );
			if ( fence ) { cursor = this.readFence( lines , cursor , fence , fragment ); continue; }

			if ( this.DISPLAY_MATH.test( line ) ) { cursor = this.readDisplayMath( lines , cursor , fragment ); continue; }

			if ( /^ {0,3}(?:-{3,}|\*{3,}|_{3,})\s*$/.test( line ) ) {
				fragment.appendChild( document.createElement( "hr" ) );
				cursor += 1;
				continue;
			}

			const heading = /^ {0,3}(#{1,6})\s+(.*?)(?:\s+#+)?\s*$/.exec( line );
			if ( heading ) {
				const element = document.createElement( "h" + heading[ 1 ].length );
				this.inline( heading[ 2 ] , element );
				fragment.appendChild( element );
				cursor += 1;
				continue;
			}

			if ( this.quoteDepth < 20 && /^ {0,3}>/.test( line ) ) { cursor = this.readQuote( lines , cursor , fragment ); continue; }
			if ( this.listMarker( line ) ) { cursor = this.readList( lines , cursor , fragment ); continue; }
			if ( this.isTableStart( lines , cursor ) ) { cursor = this.readTable( lines , cursor , fragment ); continue; }

			cursor = this.readParagraph( lines , cursor , fragment );
		}
		return fragment;
	},

	renderInto( element , text ) {
		element.replaceChildren();
		element.appendChild( this.render( text ) );
		// renderInto is the display path -- everything that shows a post to
		// somebody comes through here, so this is where the formulas get set.
		this.typeset( element );
		return element;
	},

	// The same character, at least as many of them, and nothing else: so a block
	// that shows a fence of its own is written with a longer one.
	closesFence( line , opening ) {
		const text = line.trim();
		return text.length >= opening.length && text === opening[ 0 ].repeat( text.length );
	},

	readFence( lines , cursor , fence , fragment ) {
		const closing = fence[ 1 ];
		const body = [];
		let index = cursor + 1;
		while ( index < lines.length && this.closesFence( lines[ index ] , closing ) === false ) {
			body.push( lines[ index ] );
			index += 1;
		}
		const pre = document.createElement( "pre" );
		const code = document.createElement( "code" );
		if ( fence[ 2 ] ) code.className = "language-" + fence[ 2 ];
		code.textContent = body.join( "\n" );
		pre.appendChild( code );
		fragment.appendChild( pre );
		// Skip the closing fence when there was one; an unterminated fence just
		// runs to the end of the post rather than throwing the rest away.
		return index < lines.length ? index + 1 : index;
	},

	// A line opening with "$$" starts a display formula, which runs to the
	// next "$$" -- the one block whose body is not markdown at all. It is read
	// here rather than left to the paragraph reader so a formula can span lines,
	// and contain blank ones, without being cut in half.
	DISPLAY_MATH: /^ {0,3}\$\$/,

	readDisplayMath( lines , cursor , fragment ) {
		const opening = lines[ cursor ].replace( /^ {0,3}\$\$/ , "" );

		// "$$x^2$$" on one line is the same block written compactly.
		const single = /^([\s\S]*?)\$\$\s*$/.exec( opening );
		if ( single ) {
			fragment.appendChild( this.math( single[ 1 ].trim() , "display" ) );
			return cursor + 1;
		}

		const body = opening.trim() === "" ? [] : [ opening ];
		let index = cursor + 1;
		while ( index < lines.length && /\$\$\s*$/.test( lines[ index ] ) === false ) {
			body.push( lines[ index ] );
			index += 1;
		}
		// As with an unterminated fence: a formula nobody closed runs to the end
		// of the post rather than throwing the rest of it away.
		if ( index < lines.length ) {
			const last = lines[ index ].replace( /\$\$\s*$/ , "" );
			if ( last.trim() !== "" ) body.push( last );
			index += 1;
		}
		fragment.appendChild( this.math( body.join( "\n" ).trim() , "display" ) );
		return index;
	},

	quoteDepth: 0,

	readQuote( lines , cursor , fragment ) {
		const body = [];
		let index = cursor;
		while ( index < lines.length && /^ {0,3}>/.test( lines[ index ] ) ) {
			body.push( lines[ index ].replace( /^ {0,3}>\s?/ , "" ) );
			index += 1;
		}
		const quote = document.createElement( "blockquote" );
		// Recursing means a quote can hold lists, code and nested quotes without
		// this function knowing anything about them.
		// Past 20 deep, a ">" is only a character: each level is a call inside a
		// call, and a line of thousands would run out of stack.
		this.quoteDepth += 1;
		try { quote.appendChild( this.render( body.join( "\n" ) ) ); } finally { this.quoteDepth -= 1; }
		fragment.appendChild( quote );
		return index;
	},

	listMarker( line ) {
		const bullet = /^(\s*)([-*+])\s+(.*)$/.exec( line );
		if ( bullet ) return { indent: bullet[ 1 ].length , ordered: false , text: bullet[ 3 ] };
		const ordered = /^(\s*)(\d{1,9})[.)]\s+(.*)$/.exec( line );
		if ( ordered ) return { indent: ordered[ 1 ].length , ordered: true , start: Number( ordered[ 2 ] ) , text: ordered[ 3 ] };
		return null;
	},

	readList( lines , cursor , fragment ) {
		const first = this.listMarker( lines[ cursor ] );
		const list = document.createElement( first.ordered ? "ol" : "ul" );
		if ( first.ordered && first.start !== 1 ) list.setAttribute( "start" , String( first.start ) );

		let index = cursor;
		while ( index < lines.length ) {
			const marker = this.listMarker( lines[ index ] );
			if ( !marker || marker.indent < first.indent || marker.ordered !== first.ordered ) break;

			// A deeper marker belongs to the item above, so gather it as part of
			// that item's body and let the recursive render build the sublist.
			if ( marker.indent > first.indent ) {
				const nested = [];
				while ( index < lines.length ) {
					const deeper = this.listMarker( lines[ index ] );
					if ( !deeper || deeper.indent <= first.indent ) break;
					nested.push( lines[ index ].slice( first.indent + 2 ) );
					index += 1;
				}
				const last = list.lastElementChild;
				if ( last ) last.appendChild( this.render( nested.join( "\n" ) ) );
				continue;
			}

			const item = document.createElement( "li" );
			let content = marker.text;

			// Task list items get a real disabled checkbox: readable at a glance,
			// and not something a reader can silently toggle in a shared post.
			const task = /^\[([ xX])\]\s+(.*)$/.exec( content );
			if ( task ) {
				const box = document.createElement( "input" );
				box.type = "checkbox";
				box.disabled = true;
				box.checked = task[ 1 ].toLowerCase() === "x";
				item.className = "task";
				item.appendChild( box );
				content = task[ 2 ];
			}

			list.appendChild( item );
			index += 1;

			// Continuation lines: an indented, non-blank line that is not itself a
			// new item extends the current one.
			while ( index < lines.length && lines[ index ].trim() !== "" && !this.listMarker( lines[ index ] ) && /^\s{2,}/.test( lines[ index ] ) ) {
				content += "\n" + lines[ index ].trimStart();
				index += 1;
			}
			this.inline( content , item );
		}

		fragment.appendChild( list );
		return index;
	},

	isTableStart( lines , cursor ) {
		if ( cursor + 1 >= lines.length ) return false;
		if ( lines[ cursor ].indexOf( "|" ) === -1 ) return false;
		return /^[\s:|-]+$/.test( lines[ cursor + 1 ] ) && lines[ cursor + 1 ].indexOf( "-" ) !== -1;
	},

	// Split on the pipes that are column separators, which is not all of them:
	// "\\|" is a pipe inside a cell, and splitting there turns one cell into two
	// and gives the row a column its header does not have. The backslash is left
	// in place for inline() to take off, the same as every other escape.
	splitRow( line ) {
		const body = line.replace( /^\s*\|/ , "" ).replace( /(^|[^\\])\|\s*$/ , "$1" );
		const cells = [];
		let cell = "";

		for ( let index = 0; index < body.length; index += 1 ) {
			const character = body[ index ];
			if ( character === "\\" && index + 1 < body.length ) {
				cell += character + body[ index + 1 ];
				index += 1;
				continue;
			}
			if ( character === "|" ) { cells.push( cell.trim() ); cell = ""; continue; }
			cell += character;
		}
		cells.push( cell.trim() );
		return cells;
	},

	readTable( lines , cursor , fragment ) {
		const headers = this.splitRow( lines[ cursor ] );
		const alignments = this.splitRow( lines[ cursor + 1 ] ).map( function ( spec ) {
			if ( /^:-+:$/.test( spec ) ) return "center";
			if ( /^-+:$/.test( spec ) ) return "right";
			return "left";
		} );

		const table = document.createElement( "table" );
		const head = document.createElement( "thead" );
		const headRow = document.createElement( "tr" );
		const self = this;
		headers.forEach( function ( label , column ) {
			const cell = document.createElement( "th" );
			// Alignment goes through the CSSOM rather than a style attribute --
			// the Content-Security-Policy has no 'unsafe-inline' for styles, and
			// this keeps it that way.
			cell.style.textAlign = alignments[ column ] || "left";
			self.inline( label , cell );
			headRow.appendChild( cell );
		} );
		head.appendChild( headRow );
		table.appendChild( head );

		const body = document.createElement( "tbody" );
		let index = cursor + 2;
		while ( index < lines.length && lines[ index ].indexOf( "|" ) !== -1 && lines[ index ].trim() !== "" ) {
			const row = document.createElement( "tr" );
			this.splitRow( lines[ index ] ).forEach( function ( value , column ) {
				const cell = document.createElement( "td" );
				cell.style.textAlign = alignments[ column ] || "left";
				self.inline( value , cell );
				row.appendChild( cell );
			} );
			body.appendChild( row );
			index += 1;
		}
		table.appendChild( body );

		// Tables are the one block that can be wider than a phone. Wrapping it
		// in its own scroller keeps the page itself from scrolling sideways.
		const scroller = document.createElement( "div" );
		scroller.className = "table-scroll";
		scroller.appendChild( table );
		fragment.appendChild( scroller );
		return index;
	},

	readParagraph( lines , cursor , fragment ) {
		const body = [];
		let index = cursor;
		while ( index < lines.length && lines[ index ].trim() !== "" ) {
			const line = lines[ index ];
			// Stop at anything that starts a block of its own, so a heading
			// immediately after a paragraph is not swallowed into it.
			if ( index > cursor && (
				/^ {0,3}(#{1,6})\s+/.test( line ) ||
				/^\s*(`{3,}|~{3,})\s*[\w+#.-]*\s*$/.test( line ) ||
				this.DISPLAY_MATH.test( line ) ||
				/^ {0,3}>/.test( line ) ||
				/^ {0,3}(?:-{3,}|\*{3,}|_{3,})\s*$/.test( line ) ||
				this.listMarker( line )
			) ) break;
			body.push( line );
			index += 1;
		}
		const paragraph = document.createElement( "p" );
		this.inline( body.join( "\n" ) , paragraph );
		fragment.appendChild( paragraph );
		return index;
	},

	// Plain text of a post, for previews and for the search box. Rendering to a
	// detached fragment and reading textContent means the preview can never
	// contain markup for the same reason the post cannot.
	toPlainText( text ) {
		const holder = document.createElement( "div" );
		holder.appendChild( this.render( text ) );
		// Deliberately not typeset. A formula's text is its source -- that is what
		// someone searching for "H2O" is looking for, and KaTeX's output would
		// contribute the same glyphs twice, once from the MathML it renders for
		// screen readers.
		Array.from( holder.querySelectorAll( "[data-math]" ) ).forEach( function ( element ) {
			element.replaceWith( document.createTextNode( element.getAttribute( "data-math" ) || "" ) );
		} );
		return holder.textContent.replace( /\s+/g , " " ).trim();
	},
};
