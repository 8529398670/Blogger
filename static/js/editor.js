// The post editor: what you see is the post, and what is kept is Markdown.
//
// It edits a contenteditable element holding what md.js renders, and reads it
// back with mdwrite.js. Typing Markdown works as you go ("## " makes a heading,
// "**bold**" makes bold, "$E=mc^2$" makes a formula), and so do the toolbar, a
// paste from a web page or a document, and a picture dropped in. The Markdown
// view is the same text in a plain box.
//
// The browser edits plain typing. What it does differently from one browser to
// the next, or badly, is done here instead: formatting, lists, Enter around
// blocks, tables and undo. Undo keeps whole copies of the content, because a
// change made by script is not in the browser's own undo history.
//
// Nothing here talks to the server: write.js does, through the callbacks.
const Editor = {
	root: null,
	source: null,
	// onChange(), onImages( files ), onFormula( element or null , display ),
	// onImage( element ), onLink(), onState( state )
	callbacks: {},
	raw: false,
	past: [],
	future: [],
	limit: 100,
	// Typing without a pause this long is one undo step.
	burst: 1200,
	typedAt: 0,
	kept: null,

	BLOCKS: "p,h1,h2,h3,h4,h5,h6,li,pre,td,th",
	MARKS: { b: "strong" , i: "em" , s: "del" , strike: "del" },

	init( root , source , callbacks ) {
		this.root = root;
		this.source = source;
		this.callbacks = callbacks;
		try { document.execCommand( "defaultParagraphSeparator" , false , "p" ); } catch ( error ) { /* only a default */ }
		root.addEventListener( "beforeinput" , ( event ) => this.onBeforeInput( event ) );
		root.addEventListener( "input" , ( event ) => this.onInput( event ) );
		root.addEventListener( "keydown" , ( event ) => this.onKey( event ) );
		root.addEventListener( "paste" , ( event ) => this.onPaste( event ) );
		root.addEventListener( "click" , ( event ) => this.onClick( event ) );
		root.addEventListener( "blur" , () => this.settle() );
		// Moving text by dragging it would skip everything that keeps the content
		// in shape. Cut and paste does the same thing.
		root.addEventListener( "dragstart" , ( event ) => event.preventDefault() );
		root.addEventListener( "dragover" , ( event ) => event.preventDefault() );
		root.addEventListener( "drop" , ( event ) => this.onDrop( event ) );
		root.addEventListener( "change" , ( event ) => this.onTick( event ) );
		source.addEventListener( "input" , () => {
			this.fitSource();
			this.callbacks.onChange();
		} );
		document.addEventListener( "selectionchange" , () => {
			if ( !this.raw && this.range() ) this.tellState();
		} );
	},

	// -----------------------------------------------------------------------
	// in and out
	// -----------------------------------------------------------------------

	load( markdown ) {
		this.past = [];
		this.future = [];
		this.typedAt = 0;
		this.kept = null;
		if ( this.raw ) {
			this.source.value = markdown;
			this.fitSource();
			return;
		}
		this.show( markdown );
	},

	show( markdown ) {
		Markdown.renderInto( this.root , markdown );
		this.normalise();
	},

	markdown() {
		return this.raw ? this.source.value.replace( /\r\n?/g , "\n" ) : MarkdownWriter.serialize( this.root );
	},

	// The formatted view or the Markdown.
	setRaw( raw ) {
		if ( raw === this.raw ) return;
		this.settle();
		const text = this.markdown();
		if ( !raw ) this.remember();
		this.raw = raw;
		this.kept = null;
		if ( raw ) this.source.value = text;
		else this.show( text );
		this.root.hidden = raw;
		this.source.hidden = !raw;
		if ( raw ) this.fitSource();
	},

	fitSource() {
		this.source.style.height = "auto";
		this.source.style.height = this.source.scrollHeight + 2 + "px";
	},

	changed() {
		this.normalise();
		this.callbacks.onChange();
		this.tellState();
	},

	// -----------------------------------------------------------------------
	// undo
	// -----------------------------------------------------------------------

	snapshot() {
		const path = ( node , offset ) => {
			const steps = [];
			while ( node && node !== this.root ) {
				steps.unshift( Array.prototype.indexOf.call( node.parentNode.childNodes , node ) );
				node = node.parentNode;
			}
			return { steps , offset };
		};
		const range = this.range();
		return {
			nodes: Array.from( this.root.childNodes ).map( ( node ) => node.cloneNode( true ) ),
			from: range && path( range.startContainer , range.startOffset ),
			to: range && path( range.endContainer , range.endOffset ),
		};
	},

	// Call before changing anything by script.
	remember() {
		this.past.push( this.snapshot() );
		if ( this.past.length > this.limit ) this.past.shift();
		this.future = [];
		this.typedAt = 0;
	},

	step( from , to ) {
		if ( this.raw || from.length === 0 ) return;
		to.push( this.snapshot() );
		const state = from.pop();
		this.typedAt = 0;
		this.root.replaceChildren( ...state.nodes );
		const spot = ( path ) => {
			let node = this.root;
			for ( const step of path.steps ) {
				if ( !node.childNodes[ step ] ) break;
				node = node.childNodes[ step ];
			}
			const most = node.nodeType === Node.TEXT_NODE ? node.length : node.childNodes.length;
			return [ node , Math.min( path.offset , most ) ];
		};
		if ( state.from ) {
			const range = document.createRange();
			range.setStart( ...spot( state.from ) );
			range.setEnd( ...spot( state.to ) );
			this.select( range );
		}
		this.callbacks.onChange();
		this.tellState();
	},

	undo() { this.step( this.past , this.future ); },
	redo() { this.step( this.future , this.past ); },

	// -----------------------------------------------------------------------
	// where the caret is
	// -----------------------------------------------------------------------

	range() {
		const selection = window.getSelection();
		if ( selection.rangeCount === 0 ) return null;
		const range = selection.getRangeAt( 0 );
		return this.root.contains( range.commonAncestorContainer ) ? range : null;
	},

	select( range ) {
		const selection = window.getSelection();
		selection.removeAllRanges();
		selection.addRange( range );
	},

	caret( node , offset ) {
		const range = document.createRange();
		range.setStart( node , offset );
		range.collapse( true );
		this.select( range );
	},

	caretIn( element , atEnd ) {
		const range = document.createRange();
		range.selectNodeContents( element );
		// Not before a task's checkbox.
		const box = element.firstElementChild;
		if ( !atEnd && box && box.tagName === "INPUT" ) range.setStartAfter( box );
		range.collapse( !atEnd );
		this.select( range );
	},

	// A dialog takes the selection with it, so it is kept and put back.
	keep() {
		const range = this.range();
		this.kept = range ? range.cloneRange() : null;
	},

	back() {
		this.root.focus( { preventScroll: true } );
		if ( this.kept && this.root.contains( this.kept.commonAncestorContainer ) ) this.select( this.kept );
		else if ( !this.range() || this.range().startContainer === this.root ) this.caretIn( this.root.lastElementChild , true );
		this.kept = null;
		return this.range();
	},

	closest( selector , node ) {
		const range = node ? null : this.range();
		let at = node || ( range && range.startContainer );
		if ( at && at.nodeType !== Node.ELEMENT_NODE ) at = at.parentElement;
		const found = at && at.closest( selector );
		return found && found !== this.root && this.root.contains( found ) ? found : null;
	},

	block( node ) { return this.closest( this.BLOCKS , node ); },

	// The child of the root that holds a node.
	top( node ) {
		let at = node;
		while ( at && at.parentNode !== this.root ) at = at.parentNode;
		return at;
	},

	// What is written in a block before the caret.
	before( block ) {
		const range = this.range();
		const reach = document.createRange();
		reach.selectNodeContents( block );
		reach.setEnd( range.startContainer , range.startOffset );
		return reach;
	},

	// Of a node or a range.
	textOf( node ) { return ( node instanceof Range ? node.toString() : node.textContent ).replace( /\u200b/g , "" ); },

	isEmpty( block ) {
		return this.textOf( block ).trim() === "" && !block.querySelector( "img, [data-math], ul, ol" );
	},

	atStart( block ) {
		const range = this.range();
		if ( !range.collapsed ) return false;
		const reach = this.before( block );
		return this.textOf( reach ) === "" && !reach.cloneContents().querySelector( "img, [data-math]" );
	},

	// -----------------------------------------------------------------------
	// keeping the content in shape
	// -----------------------------------------------------------------------

	el( tag , ...children ) {
		const node = document.createElement( tag );
		node.append( ...children );
		return node;
	},

	emptyParagraph() { return this.el( "p" , document.createElement( "br" ) ); },

	rename( node , tag ) {
		const next = this.el( tag , ...node.childNodes );
		node.replaceWith( next );
		return next;
	},

	unwrap( node ) { node.replaceWith( ...node.childNodes ); },

	// Browsers leave spans, divs, fonts and loose text behind as they edit. This
	// turns them back into what md.js would have made, with the caret where it
	// was: the text nodes themselves are kept.
	normalise() {
		const range = this.range();
		const at = range && [ range.startContainer , range.startOffset , range.endContainer , range.endOffset ];
		const own = ( node ) => !node.closest( "[data-math]" );

		this.root.querySelectorAll( "b,i,s,strike" ).forEach( ( node ) => {
			if ( own( node ) ) this.rename( node , this.MARKS[ node.tagName.toLowerCase() ] );
		} );
		this.root.querySelectorAll( "span,font,u" ).forEach( ( node ) => {
			if ( own( node ) ) this.unwrap( node );
		} );
		this.root.querySelectorAll( "div" ).forEach( ( node ) => {
			if ( !own( node ) || node.classList.contains( "table-scroll" ) ) return;
			if ( MarkdownWriter.holdsBlocks( node ) ) this.unwrap( node );
			else this.rename( node , "p" );
		} );
		this.root.querySelectorAll( "p[style],li[style],h1[style],h2[style],h3[style],h4[style],strong[style],em[style],a[style],code[style]" ).forEach( ( node ) => {
			if ( own( node ) ) node.removeAttribute( "style" );
		} );
		this.root.querySelectorAll( ".table-scroll" ).forEach( ( node ) => {
			if ( !node.querySelector( "td,th" ) ) node.remove();
		} );
		this.root.querySelectorAll( "ul,ol" ).forEach( ( node ) => {
			if ( !node.querySelector( "li" ) ) node.remove();
		} );
		this.root.querySelectorAll( "li" ).forEach( ( node ) => {
			const box = Array.from( node.children ).find( ( child ) => child.tagName === "INPUT" );
			node.classList.toggle( "task" , Boolean( box ) );
			if ( node.classList.length === 0 ) node.removeAttribute( "class" );
			if ( box && node.firstChild !== box ) node.prepend( box );
			if ( box ) box.disabled = false;
		} );

		// Text or an inline element straight under the root gets a paragraph.
		const inline = ( node ) => node.nodeType === Node.TEXT_NODE || ( node.nodeType === Node.ELEMENT_NODE && !node.matches( MarkdownWriter.BLOCK_TAGS + ",[data-math-mode=display]" ) );
		let run = null;
		Array.from( this.root.childNodes ).forEach( ( node ) => {
			if ( node.nodeType !== Node.TEXT_NODE && node.nodeType !== Node.ELEMENT_NODE ) { node.remove(); return; }
			if ( !inline( node ) ) { run = null; return; }
			if ( !run && node.nodeType === Node.TEXT_NODE && node.nodeValue.trim() === "" && !( at && at[ 0 ] === node ) ) { node.remove(); return; }
			if ( !run ) {
				run = document.createElement( "p" );
				node.before( run );
			}
			run.append( node );
		} );

		// Somewhere to type: after a block that ends the post, and between or
		// above blocks the caret cannot go into.
		const atom = ( node ) => node && node.matches( "hr,[data-math-mode=display]" );
		if ( atom( this.root.firstElementChild ) ) this.root.prepend( this.emptyParagraph() );
		Array.from( this.root.children ).forEach( ( node ) => {
			if ( atom( node ) && atom( node.nextElementSibling ) ) node.after( this.emptyParagraph() );
		} );
		const last = this.root.lastElementChild;
		if ( !last || !last.matches( "p,h1,h2,h3,h4,h5,h6,ul,ol" ) ) this.root.append( this.emptyParagraph() );

		// An empty block has no height without a line in it, and the caret would
		// go to the line above.
		this.root.querySelectorAll( "p,h1,h2,h3,h4,h5,h6,td,th,li" ).forEach( ( node ) => {
			if ( node.closest( "[data-math]" ) ) return;
			const inner = Array.from( node.children ).find( ( child ) => /^(UL|OL)$/.test( child.tagName ) );
			const line = Array.from( node.childNodes ).filter( ( child ) => child !== inner && child.nodeName !== "INPUT" && !/^(UL|OL)$/.test( child.nodeName ) );
			if ( line.some( ( child ) => child.textContent !== "" || /^(BR|IMG)$/.test( child.nodeName ) || ( child.querySelector && child.querySelector( "br,img" ) ) ) ) return;
			if ( inner ) inner.before( document.createElement( "br" ) );
			else node.append( document.createElement( "br" ) );
		} );
		// The caret needs text on both sides of a formula to stand in.
		this.root.querySelectorAll( "[data-math-mode=inline]" ).forEach( ( node ) => {
			if ( !node.previousSibling || node.previousSibling.nodeType !== Node.TEXT_NODE ) node.before( "\u200b" );
			if ( !node.nextSibling || node.nextSibling.nodeType !== Node.TEXT_NODE ) node.after( "\u200b" );
		} );
		this.root.classList.toggle( "is-empty" , this.root.children.length === 1 && this.root.firstElementChild.tagName === "P" && this.isEmpty( this.root ) );

		if ( at && this.root.contains( at[ 0 ] ) && this.root.contains( at[ 2 ] ) ) {
			const now = this.range();
			if ( now && now.startContainer === at[ 0 ] && now.startOffset === at[ 1 ] && now.endContainer === at[ 2 ] && now.endOffset === at[ 3 ] ) return;
			const most = ( node ) => node.nodeType === Node.TEXT_NODE ? node.length : node.childNodes.length;
			const next = document.createRange();
			next.setStart( at[ 0 ] , Math.min( at[ 1 ] , most( at[ 0 ] ) ) );
			next.setEnd( at[ 2 ] , Math.min( at[ 3 ] , most( at[ 2 ] ) ) );
			this.select( next );
		}
	},

	// Leaving: a formula still written as "$x$" becomes one.
	settle() {
		if ( this.raw || !this.root ) return;
		if ( Markdown.promoteMathSource( this.root , null ) ) {
			Markdown.typeset( this.root );
			this.normalise();
			this.callbacks.onChange();
		}
	},

	// -----------------------------------------------------------------------
	// typing
	// -----------------------------------------------------------------------

	onBeforeInput( event ) {
		const kind = event.inputType;
		if ( kind === "historyUndo" || kind === "historyRedo" ) {
			event.preventDefault();
			if ( kind === "historyUndo" ) this.undo();
			else this.redo();
			return;
		}
		// The browser's own bold would be a <b> or a styled span.
		const mark = { formatBold: "strong" , formatItalic: "em" , formatStrikeThrough: "del" }[ kind ];
		if ( mark || kind.startsWith( "format" ) ) {
			event.preventDefault();
			if ( mark ) this.mark( mark );
			return;
		}
		if ( kind === "insertParagraph" ) {
			if ( this.enter() ) event.preventDefault();
			else this.remember();
			return;
		}
		if ( kind === "insertLineBreak" && this.closest( "pre" ) ) {
			event.preventDefault();
			this.remember();
			this.type( "\n" );
			this.changed();
			return;
		}
		if ( kind === "deleteContentBackward" && this.backspace() ) {
			event.preventDefault();
			return;
		}
		const now = Date.now();
		const sort = kind.startsWith( "delete" ) ? "delete" : "insert";
		if ( now - this.typedAt > this.burst || sort !== this.typedSort ) this.remember();
		this.typedAt = now;
		this.typedSort = sort;
	},

	onInput( event ) {
		if ( event.isComposing ) {
			this.callbacks.onChange();
			return;
		}
		if ( event.inputType && event.inputType.startsWith( "insert" ) ) {
			if ( !this.blockRule() ) this.inlineRule();
		}
		this.changed();
	},

	type( text ) {
		const range = this.range();
		range.deleteContents();
		const node = document.createTextNode( text );
		range.insertNode( node );
		this.caret( node , node.length );
	},

	// "## ", "> ", "- ", "1. ", "[ ] " at the start of a paragraph.
	blockRule() {
		const block = this.block();
		if ( !block || !this.range().collapsed || !block.matches( "p,li" ) ) return false;
		const reach = this.before( block );
		const typed = this.textOf( reach ).replace( /\u00a0/g , " " );
		const task = /^\[([ xX]?)\] $/.exec( typed );
		const heading = /^(#{1,6}) $/.exec( typed );
		const list = /^(?:[-*+]|(\d{1,9})[.)]) $/.exec( typed );
		if ( !task && ( block.tagName === "LI" || !( heading || list || typed === "> " ) ) ) return false;
		if ( task && block.classList.contains( "task" ) ) return false;
		this.remember();
		reach.deleteContents();
		if ( heading ) this.caretIn( this.rename( block , "h" + heading[ 1 ].length ) );
		else if ( task ) this.toggleList( "task" , task[ 1 ].toLowerCase() === "x" );
		else if ( list ) {
			this.toggleList( list[ 1 ] ? "ol" : "ul" );
			const made = this.closest( "ol" );
			if ( made && list[ 1 ] && Number( list[ 1 ] ) !== 1 && made.children.length === 1 ) made.setAttribute( "start" , String( Number( list[ 1 ] ) ) );
		} else this.toggleQuote();
		return true;
	},

	// Each: what is typed, up to the caret, and what it makes. The first group is
	// what comes before the mark and stays, the last what comes after.
	RULES: [
		{ tag: "code" , pattern: /(^|[^`])`([^`]+)`()$/ },
		{ tag: "strong" , pattern: /(^|[^*])\*\*([^\s*](?:[^*]*[^\s*])?)\*\*()$/ },
		{ tag: "strong" , pattern: /(^|[^\w_])__([^\s_](?:[^_]*[^\s_])?)__()$/ },
		{ tag: "em" , pattern: /(^|[^*\w])\*([^\s*](?:[^*]*[^\s*])?)\*()$/ },
		{ tag: "em" , pattern: /(^|[^\w_])_([^\s_](?:[^_]*[^\s_])?)_()$/ },
		{ tag: "del" , pattern: /(^|[^~])~~([^\s~](?:[^~]*[^\s~])?)~~()$/ },
		{ tag: "mark" , pattern: /(^|[^=])==([^\s=](?:[^=]*[^\s=])?)==()$/ },
		{ tag: "link" , pattern: /(^|[^\]])(!?\[[^[\]]*\]\([^\s()]+\))()$/ },
		// A formula waits for the character after it: "$5-$10" is money.
		{ tag: "math" , pattern: /(^|[^$\\])\$([^$\s](?:[^$]*[^$\s])?)\$([^$\d])$/ },
	],

	inlineRule() {
		const range = this.range();
		if ( !range || !range.collapsed || range.startContainer.nodeType !== Node.TEXT_NODE ) return;
		if ( this.closest( "pre,code,[data-math]" ) ) return;
		const node = range.startContainer;
		const typed = node.nodeValue.slice( 0 , range.startOffset );
		for ( const rule of this.RULES ) {
			const found = rule.pattern.exec( typed );
			if ( !found ) continue;
			let made;
			if ( rule.tag === "math" ) made = Markdown.typeset( Markdown.math( found[ 2 ] , "inline" ) );
			else if ( rule.tag === "link" ) {
				const holder = document.createElement( "span" );
				Markdown.inline( found[ 2 ] , holder );
				made = holder.children.length === 1 && holder.childNodes.length === 1 ? holder.firstChild : null;
				if ( !made ) return;
			} else made = this.el( rule.tag , found[ 2 ] );
			this.remember();
			const start = found.index + found[ 1 ].length;
			const spot = document.createRange();
			spot.setStart( node , start );
			spot.setEnd( node , range.startOffset );
			spot.deleteContents();
			// Text of its own after it, or the next letter would be inside it.
			const after = document.createTextNode( found[ 3 ] || "\u200b" );
			spot.insertNode( after );
			spot.insertNode( made );
			this.caret( after , after.length );
			return;
		}
	},

	// Enter, where the browser would do the wrong thing. True when handled.
	enter() {
		const range = this.range();
		const block = this.block();
		if ( !range || !block ) return false;
		if ( !range.collapsed ) {
			this.remember();
			range.deleteContents();
			this.normalise();
			if ( !this.block() ) return true;
			const typed = this.past.pop();
			if ( !this.enter() ) document.execCommand( "insertParagraph" );
			// One step back to before the selection was replaced.
			this.past.push( typed );
			this.changed();
			return true;
		}

		if ( block.tagName === "PRE" ) {
			this.remember();
			const text = block.textContent;
			const reach = this.before( block ).toString();
			// A second Enter on an empty last line leaves the block.
			if ( reach.endsWith( "\n" ) && text.slice( reach.length ).trim() === "" && reach.trim() !== "" ) {
				const code = block.querySelector( "code" ) || block;
				code.textContent = text.replace( /\n+$/ , "" );
				const next = this.emptyParagraph();
				block.after( next );
				this.caretIn( next );
			} else {
				// The last newline of a block is not drawn, so a line at the end takes two.
				const atEnd = text.slice( reach.length ) === "";
				this.type( atEnd && !text.endsWith( "\n" ) ? "\n\n" : "\n" );
				if ( atEnd && !text.endsWith( "\n" ) ) {
					const now = this.range();
					this.caret( now.startContainer , now.startOffset - 1 );
				}
			}
			this.changed();
			return true;
		}

		if ( block.matches( "td,th" ) ) {
			const row = block.parentElement;
			const rows = Array.from( block.closest( "table" ).rows );
			const below = rows[ rows.indexOf( row ) + 1 ];
			if ( below ) this.caretIn( below.cells[ block.cellIndex ] || below.cells[ 0 ] , true );
			else {
				const outer = block.closest( ".table-scroll" ) || block.closest( "table" );
				if ( !outer.nextElementSibling ) outer.after( this.emptyParagraph() );
				this.caretIn( outer.nextElementSibling );
			}
			return true;
		}

		if ( block.tagName === "LI" ) {
			this.remember();
			if ( this.isEmpty( block ) ) this.outdent( block );
			else {
				const rest = document.createRange();
				rest.selectNodeContents( block );
				rest.setStart( range.startContainer , range.startOffset );
				const item = this.el( "li" );
				if ( block.classList.contains( "task" ) ) item.append( this.checkbox( false ) );
				item.append( rest.extractContents() );
				block.after( item );
				if ( this.isEmpty( block ) && !block.querySelector( "br" ) ) block.append( document.createElement( "br" ) );
				this.dropEmptyMarks( item );
				this.dropEmptyMarks( block );
				const text = Array.from( item.childNodes ).find( ( node ) => node.nodeName !== "INPUT" );
				if ( !text || /^(UL|OL)$/.test( text.nodeName ) ) {
					const line = document.createElement( "br" );
					if ( text ) text.before( line );
					else item.append( line );
				}
				this.caretIn( item );
			}
			this.changed();
			return true;
		}

		const line = this.textOf( block ).trim();
		if ( block.tagName === "P" && this.fromLine( block , line ) ) return true;

		// An empty line in a quote ends the quote.
		const quote = block.parentElement.closest( "blockquote" );
		if ( quote && this.root.contains( quote ) && this.isEmpty( block ) ) {
			this.remember();
			this.liftFromQuote( block , quote );
			this.changed();
			return true;
		}

		// After a heading comes text. Mid-heading, both halves stay headings.
		if ( /^H[1-6]$/.test( block.tagName ) ) {
			const rest = document.createRange();
			rest.selectNodeContents( block );
			rest.setStart( range.startContainer , range.startOffset );
			this.remember();
			const tail = rest.extractContents();
			const next = this.el( this.textOf( tail ).trim() === "" && !tail.querySelector( "[data-math],img" ) ? "p" : block.tagName , tail );
			block.after( next );
			this.dropEmptyMarks( next );
			this.dropEmptyMarks( block );
			if ( !next.lastChild ) next.append( document.createElement( "br" ) );
			this.caretIn( next );
			this.changed();
			return true;
		}
		return false;
	},

	// A whole line that becomes something when Enter is pressed after it.
	fromLine( block , line ) {
		const fence = /^`{3,}\s*([\w+#.-]*)$/.exec( line );
		const formula = /^\$\$\s*(.+?)\s*\$\$$/.exec( line );
		const next = this.emptyParagraph();
		let made = null;
		let into = next;
		if ( fence ) {
			made = into = this.codeBlock( "" , fence[ 1 ] );
		} else if ( /^(-{3,}|\*{3,}|_{3,})$/.test( line ) ) made = document.createElement( "hr" );
		else if ( formula ) made = Markdown.typeset( Markdown.math( formula[ 1 ] , "display" ) );
		else if ( line === "$$" ) {
			this.remember();
			block.replaceChildren( document.createElement( "br" ) );
			this.caretIn( block );
			this.callbacks.onFormula( null , true );
			return true;
		} else if ( /^\|.+\|$/.test( line ) && line.length > 3 ) {
			const names = Markdown.splitRow( line );
			made = this.tableOf( [ names , names.map( () => "" ) ] );
			into = made.querySelector( "td" );
		}
		if ( !made ) return false;
		this.remember();
		block.replaceWith( made );
		if ( into === next || !made.nextElementSibling ) made.after( next );
		this.caretIn( into );
		this.changed();
		return true;
	},

	dropEmptyMarks( block ) {
		block.querySelectorAll( "strong,em,del,mark,code,a" ).forEach( ( node ) => {
			if ( node.textContent === "" && !node.querySelector( "img,[data-math]" ) && !node.closest( "[data-math]" ) ) node.remove();
		} );
	},

	// Backspace at the start of a block takes off what the block is, one step at
	// a time, before it joins the line above. True when handled.
	backspace() {
		const block = this.block();
		if ( !block || !this.atStart( block ) ) return false;
		if ( block.matches( "td,th" ) ) return true;
		const quote = block.closest( "blockquote" );
		const inQuote = quote && this.root.contains( quote ) && quote.firstElementChild === block;
		if ( block.tagName === "P" && !inQuote ) {
			// Above is something the caret cannot go into: remove that.
			const above = block.previousElementSibling;
			if ( above && above.matches( "hr,[data-math-mode=display]" ) ) {
				this.remember();
				above.remove();
				this.changed();
				return true;
			}
			if ( above && above.matches( ".table-scroll,pre" ) ) {
				if ( this.isEmpty( block ) && block.nextElementSibling ) {
					this.remember();
					block.remove();
				}
				this.caretIn( above.querySelector( "tr:last-child > :last-child" ) || above , true );
				this.changed();
				return true;
			}
			return false;
		}
		this.remember();
		if ( block.tagName === "LI" ) {
			const box = block.querySelector( ":scope > input" );
			if ( box ) box.remove();
			else this.outdent( block );
		} else if ( block.tagName === "PRE" ) this.fromCode( block );
		else if ( inQuote && block.tagName === "P" ) this.liftFromQuote( block , quote );
		else this.caretIn( this.rename( block , "p" ) );
		this.changed();
		return true;
	},

	onKey( event ) {
		const command = event.metaKey || event.ctrlKey;
		const key = event.key.toLowerCase();
		const run = ( action ) => {
			event.preventDefault();
			action();
		};
		if ( event.isComposing ) return;
		if ( command && !event.altKey ) {
			if ( key === "z" ) return run( () => event.shiftKey ? this.redo() : this.undo() );
			if ( key === "y" ) return run( () => this.redo() );
			if ( key === "b" && !event.shiftKey ) return run( () => this.mark( "strong" ) );
			if ( key === "i" && !event.shiftKey ) return run( () => this.mark( "em" ) );
			if ( key === "e" && !event.shiftKey ) return run( () => this.mark( "code" ) );
			if ( key === "k" && !event.shiftKey ) return run( () => this.callbacks.onLink() );
		}
		if ( event.key === "Tab" && !command && !event.altKey ) {
			const item = this.closest( "li" );
			const cell = this.closest( "td,th" );
			if ( cell ) return run( () => this.nextCell( cell , event.shiftKey ) );
			if ( item ) return run( () => {
				this.remember();
				if ( event.shiftKey ) this.outdent( item , true );
				else this.indent( item );
				this.changed();
			} );
			if ( this.closest( "pre" ) && !event.shiftKey ) return run( () => {
				this.remember();
				this.type( "\t" );
				this.changed();
			} );
			// Anywhere else Tab moves on, or a keyboard could never leave.
			return;
		}
		// Up from a block at the very top: room to write above it.
		if ( event.key === "ArrowUp" && !event.shiftKey && !command ) {
			const range = this.range();
			const top = range && this.top( range.startContainer );
			if ( !top || top !== this.root.firstElementChild || !top.matches( "pre,blockquote,.table-scroll" ) ) return;
			const first = top.matches( ".table-scroll" ) ? this.closest( "tr" ) === top.querySelector( "tr" ) : !this.before( top ).toString().includes( "\n" ) && ( top.tagName === "PRE" || this.block() === top.firstElementChild );
			if ( !first ) return;
			run( () => {
				this.remember();
				const line = this.emptyParagraph();
				top.before( line );
				this.caretIn( line );
				this.changed();
			} );
		}
	},

	onClick( event ) {
		const formula = event.target.closest( "[data-math]" );
		if ( formula && this.root.contains( formula ) ) {
			this.callbacks.onFormula( formula , formula.getAttribute( "data-math-mode" ) === "display" );
			return;
		}
		if ( event.target.tagName === "IMG" ) {
			this.callbacks.onImage( event.target );
			return;
		}
		// A link in a post being written is text. Ctrl or Cmd opens it.
		const link = event.target.closest( "a[href]" );
		if ( link ) {
			event.preventDefault();
			if ( event.metaKey || event.ctrlKey ) window.open( link.href , "_blank" , "noopener" );
		}
	},

	onTick( event ) {
		if ( event.target.type !== "checkbox" ) return;
		// The copy kept for undo is how it was before the click.
		event.target.checked = !event.target.checked;
		this.remember();
		event.target.checked = !event.target.checked;
		this.changed();
	},

	// -----------------------------------------------------------------------
	// bold, italic and the rest
	// -----------------------------------------------------------------------

	// Every piece of text in the selection, cut at its ends.
	pieces() {
		const range = this.range();
		let { startContainer: from , startOffset: start , endContainer: to , endOffset: end } = range;
		if ( to.nodeType === Node.TEXT_NODE && end < to.length ) to.splitText( end );
		if ( from.nodeType === Node.TEXT_NODE && start > 0 ) {
			const rest = from.splitText( start );
			if ( to === from ) { to = rest; end -= start; }
			from = rest;
			start = 0;
		}
		const cut = document.createRange();
		cut.setStart( from , start );
		cut.setEnd( to , to.nodeType === Node.TEXT_NODE ? to.length : end );
		const found = [];
		const walker = document.createTreeWalker( this.root , NodeFilter.SHOW_TEXT );
		while ( walker.nextNode() ) {
			const node = walker.currentNode;
			if ( node.length === 0 || node.parentElement.closest( "pre,[data-math]" ) || !this.closest( this.BLOCKS , node ) ) continue;
			const whole = document.createRange();
			whole.selectNodeContents( node );
			if ( cut.compareBoundaryPoints( Range.START_TO_START , whole ) <= 0 && cut.compareBoundaryPoints( Range.END_TO_END , whole ) >= 0 ) found.push( node );
		}
		return found;
	},

	mark( tag ) {
		if ( this.raw ) return;
		const range = this.range();
		if ( !range || this.closest( "pre,[data-math]" ) ) return;
		this.remember();
		if ( range.collapsed ) {
			const inside = this.closest( tag );
			const gap = document.createTextNode( "\u200b" );
			if ( inside ) {
				// Off: out of it, at the end, or splitting it where the caret is.
				const rest = document.createRange();
				rest.selectNodeContents( inside );
				rest.setStart( range.startContainer , range.startOffset );
				const tail = rest.extractContents();
				if ( this.textOf( tail ) !== "" ) inside.after( this.el( tag , tail ) );
				inside.after( gap );
				if ( this.textOf( inside ) === "" ) inside.remove();
			} else range.insertNode( this.el( tag , gap ) );
			this.caret( gap , 1 );
			this.tellState();
			return;
		}
		const pieces = this.pieces();
		if ( pieces.length === 0 ) return;
		const off = pieces.filter( ( node ) => node.nodeValue.trim() !== "" ).every( ( node ) => this.closest( tag , node ) );
		pieces.forEach( ( node ) => {
			const holder = this.closest( tag , node );
			if ( off && holder ) this.liftOut( node , holder );
			else if ( !off && !holder ) {
				const made = document.createElement( tag );
				node.replaceWith( made );
				made.append( node );
			}
		} );
		const block = this.root;
		this.joinMarks( block , tag );
		const next = document.createRange();
		next.setStart( pieces[ 0 ] , 0 );
		next.setEnd( pieces[ pieces.length - 1 ] , pieces[ pieces.length - 1 ].length );
		this.select( next );
		this.changed();
	},

	// Takes one text node out of a mark, leaving what is on either side in it.
	liftOut( node , holder ) {
		const after = document.createRange();
		after.setStartAfter( node );
		after.setEndAfter( holder.lastChild );
		const tail = after.extractContents();
		const own = document.createRange();
		own.setStartBefore( node );
		own.setEndAfter( holder.lastChild );
		// extractContents copies the elements between, and keeps the text node.
		const middle = own.extractContents();
		const rest = this.el( holder.tagName , tail );
		if ( holder.hasAttribute( "href" ) ) rest.setAttribute( "href" , holder.getAttribute( "href" ) );
		holder.after( middle , rest );
		[ holder , rest ].forEach( ( part ) => { if ( part.textContent === "" && !part.querySelector( "img" ) ) part.remove(); } );
	},

	// Two of the same mark side by side are one.
	joinMarks( root , tag ) {
		root.querySelectorAll( tag ).forEach( ( node ) => {
			if ( node.closest( "[data-math],pre" ) ) return;
			while ( node.nextSibling && node.nextSibling.nodeName === node.nodeName ) {
				node.append( ...node.nextSibling.childNodes );
				node.nextSibling.remove();
			}
		} );
	},

	// -----------------------------------------------------------------------
	// blocks
	// -----------------------------------------------------------------------

	// Every block the selection touches.
	chosen() {
		const range = this.range();
		if ( !range ) return [];
		const own = this.block();
		if ( range.collapsed ) return own ? [ own ] : [];
		const found = Array.from( this.root.querySelectorAll( this.BLOCKS ) ).filter( ( node ) => range.intersectsNode( node ) && !node.closest( "[data-math]" ) );
		// A selection dragged to the start of the next line does not mean that line.
		const last = found[ found.length - 1 ];
		if ( found.length > 1 && range.endOffset === 0 && last.contains( range.endContainer ) ) {
			const reach = document.createRange();
			reach.selectNodeContents( last );
			reach.setEnd( range.endContainer , range.endOffset );
			if ( reach.toString() === "" ) found.pop();
		}
		return found;
	},

	// Runs a change over the chosen blocks with the same text left selected.
	reshape( work ) {
		const range = this.range();
		if ( !range ) return;
		const at = [ range.startContainer , range.startOffset , range.endContainer , range.endOffset ];
		this.remember();
		const land = work( this.chosen() );
		if ( at[ 0 ].isConnected && at[ 2 ].isConnected && at[ 0 ].nodeType === Node.TEXT_NODE ) {
			const next = document.createRange();
			next.setStart( at[ 0 ] , at[ 1 ] );
			next.setEnd( at[ 2 ] , Math.min( at[ 3 ] , at[ 2 ].nodeType === Node.TEXT_NODE ? at[ 2 ].length : at[ 2 ].childNodes.length ) );
			this.select( next );
		} else if ( land && land.isConnected ) this.caretIn( land , true );
		this.changed();
	},

	// "p", "h1" to "h6".
	setBlock( tag ) {
		this.reshape( ( blocks ) => {
			let land = null;
			blocks.forEach( ( block ) => {
				if ( block.matches( "td,th" ) ) return;
				if ( block.tagName === "PRE" ) land = this.fromCode( block );
				else if ( block.tagName === "LI" ) land = this.outOfList( block );
				else land = block;
				if ( land.tagName.toLowerCase() !== tag ) land = this.rename( land , tag );
			} );
			return land;
		} );
	},

	toggleQuote() {
		this.reshape( ( blocks ) => {
			if ( blocks.length === 0 ) return null;
			const quote = blocks[ 0 ].closest( "blockquote" );
			if ( quote && this.root.contains( quote ) ) {
				this.unwrap( quote );
				return blocks[ 0 ];
			}
			const tops = [ ...new Set( blocks.map( ( block ) => this.top( block ) ) ) ];
			const made = document.createElement( "blockquote" );
			tops[ 0 ].before( made );
			made.append( ...tops );
			return blocks[ blocks.length - 1 ];
		} );
	},

	liftFromQuote( block , quote ) {
		const rest = document.createElement( "blockquote" );
		while ( block.nextSibling ) rest.append( block.nextSibling );
		quote.after( block );
		if ( rest.children.length > 0 ) block.after( rest );
		if ( quote.children.length === 0 ) quote.remove();
		this.caretIn( block );
	},

	checkbox( checked ) {
		const box = document.createElement( "input" );
		box.type = "checkbox";
		box.checked = checked;
		return box;
	},

	// kind is "ul", "ol" or "task".
	toggleList( kind , checked ) {
		const tag = kind === "ol" ? "ol" : "ul";
		this.reshape( ( blocks ) => {
			const usable = blocks.filter( ( block ) => !block.matches( "td,th,pre" ) );
			if ( usable.length === 0 ) return null;
			const is = ( block ) => block.tagName === "LI" && block.parentElement.tagName.toLowerCase() === tag && block.classList.contains( "task" ) === ( kind === "task" );
			if ( usable.every( is ) ) return usable.map( ( block ) => this.outOfList( block ) ).pop();
			let land = null;
			usable.forEach( ( block ) => {
				let item = block;
				if ( block.tagName !== "LI" ) {
					item = this.el( "li" , ...block.childNodes );
					const above = block.previousElementSibling;
					if ( above && above.tagName.toLowerCase() === tag ) {
						above.append( item );
						block.remove();
					} else block.replaceWith( this.el( tag , item ) );
				} else if ( block.parentElement.tagName.toLowerCase() !== tag ) this.rename( block.parentElement , tag );
				const box = item.querySelector( ":scope > input" );
				if ( kind === "task" && !box ) item.prepend( this.checkbox( Boolean( checked ) ) );
				if ( kind !== "task" && box ) box.remove();
				item.classList.toggle( "task" , kind === "task" );
				land = item;
			} );
			// It runs into the same kind of list below.
			const list = land.parentElement;
			const below = list.nextElementSibling;
			if ( below && below.tagName === list.tagName && this.top( list ) === list ) {
				list.append( ...below.children );
				below.remove();
			}
			return land;
		} );
	},

	// An item as a paragraph, with the list split around it.
	outOfList( item ) {
		while ( item.parentElement.closest( "li" ) && this.root.contains( item.parentElement.closest( "li" ) ) ) this.raise( item );
		const list = item.parentElement;
		const rest = document.createElement( list.tagName );
		while ( item.nextSibling ) rest.append( item.nextSibling );
		const inner = Array.from( item.children ).filter( ( child ) => /^(UL|OL)$/.test( child.tagName ) );
		const box = item.querySelector( ":scope > input" );
		if ( box ) box.remove();
		inner.forEach( ( child ) => child.remove() );
		const line = this.el( "p" , ...item.childNodes );
		if ( !line.lastChild ) line.append( document.createElement( "br" ) );
		item.remove();
		list.after( line , ...inner );
		if ( rest.children.length > 0 ) ( inner[ inner.length - 1 ] || line ).after( rest );
		if ( list.children.length === 0 ) list.remove();
		return line;
	},

	// Up one level: after the item it is under, taking along what follows it.
	raise( item ) {
		const list = item.parentElement;
		const parent = list.parentElement.closest( "li" );
		if ( item.nextElementSibling ) {
			const rest = document.createElement( list.tagName );
			while ( item.nextSibling ) rest.append( item.nextSibling );
			item.append( rest );
		}
		parent.after( item );
		if ( list.children.length === 0 ) list.remove();
	},

	indent( item ) {
		const above = item.previousElementSibling;
		if ( !above ) return;
		const range = this.range().cloneRange();
		const tag = item.parentElement.tagName;
		let inner = above.lastElementChild;
		if ( !inner || !/^(UL|OL)$/.test( inner.tagName ) ) {
			inner = document.createElement( tag );
			above.append( inner );
		}
		const at = [ range.startContainer , range.startOffset ];
		inner.append( item );
		this.caret( ...at );
	},

	outdent( item , nestedOnly ) {
		const nested = item.parentElement.closest( "li" );
		const range = this.range();
		const at = [ range.startContainer , range.startOffset ];
		if ( nested && this.root.contains( nested ) ) {
			this.raise( item );
			if ( at[ 0 ].isConnected ) this.caret( ...at );
			else this.caretIn( item );
		} else if ( !nestedOnly ) this.caretIn( this.outOfList( item ) );
	},

	codeBlock( text , language ) {
		const code = this.el( "code" , text === "" ? "\n" : text );
		if ( language ) code.className = "language-" + language;
		return this.el( "pre" , code );
	},

	fromCode( block ) {
		const lines = block.textContent.replace( /\n+$/ , "" ).split( "\n" );
		const line = document.createElement( "p" );
		lines.forEach( ( text , index ) => line.append( ...( index ? [ document.createElement( "br" ) ] : [] ) , text ) );
		if ( this.textOf( line ) === "" ) line.replaceChildren( document.createElement( "br" ) );
		block.replaceWith( line );
		this.caretIn( line );
		return line;
	},

	toggleCode() {
		const block = this.closest( "pre" );
		const range = this.range();
		if ( !range || this.closest( "td,th" ) ) return;
		this.remember();
		if ( block ) this.fromCode( block );
		else {
			const tops = [ ...new Set( this.chosen().map( ( node ) => this.top( node ) ) ) ];
			if ( tops.length === 0 ) return;
			// As it would be written, so a list keeps its dashes.
			const text = tops.map( ( node ) => node.matches( "p,h1,h2,h3,h4,h5,h6" ) ? this.lines( node ) : MarkdownWriter.serialize( this.el( "div" , node.cloneNode( true ) ) ) ).join( "\n" );
			const made = this.codeBlock( text , "" );
			tops[ 0 ].before( made );
			tops.forEach( ( node ) => node.remove() );
			this.caretIn( made.firstChild , text !== "" );
		}
		this.changed();
	},

	// A paragraph's text, a line break as one and a formula as its source.
	lines( node ) {
		const copy = node.cloneNode( true );
		copy.querySelectorAll( "[data-math]" ).forEach( ( each ) => each.replaceWith( "$" + each.getAttribute( "data-math" ) + "$" ) );
		copy.querySelectorAll( "br" ).forEach( ( each ) => each.replaceWith( "\n" ) );
		return this.textOf( copy ).replace( /\n$/ , "" );
	},

	// -----------------------------------------------------------------------
	// tables
	// -----------------------------------------------------------------------

	tableOf( rows ) {
		const make = ( tag , texts ) => this.el( "tr" , ...texts.map( ( text ) => {
			const cell = document.createElement( tag );
			Markdown.inline( text , cell );
			if ( !cell.lastChild ) cell.append( document.createElement( "br" ) );
			return cell;
		} ) );
		const table = this.el( "table" , this.el( "thead" , make( "th" , rows[ 0 ] ) ) , this.el( "tbody" , ...rows.slice( 1 ).map( ( row ) => make( "td" , row ) ) ) );
		const holder = this.el( "div" , table );
		holder.className = "table-scroll";
		return holder;
	},

	insertTable( heading ) {
		const made = this.tableOf( [ [ heading + " 1" , heading + " 2" , heading + " 3" ] , [ "" , "" , "" ] , [ "" , "" , "" ] ] );
		if ( !this.insertBlocks( [ made ] ) ) return;
		const first = made.querySelector( "th" );
		const range = document.createRange();
		range.selectNodeContents( first );
		this.select( range );
		this.tellState();
	},

	nextCell( cell , backwards ) {
		const cells = Array.from( cell.closest( "table" ).querySelectorAll( "th,td" ) );
		const next = cells[ cells.indexOf( cell ) + ( backwards ? -1 : 1 ) ];
		if ( !next && backwards ) return;
		if ( !next ) {
			this.table( "row-add" );
			return;
		}
		const range = document.createRange();
		range.selectNodeContents( next );
		this.select( range );
	},

	// "row-add", "row-remove", "column-add", "column-remove", "remove"
	table( action ) {
		const cell = this.closest( "td,th" );
		if ( !cell ) return;
		const table = cell.closest( "table" );
		const holder = table.closest( ".table-scroll" ) || table;
		const row = cell.parentElement;
		const column = cell.cellIndex;
		const blank = ( tag , like ) => {
			const made = this.el( tag , document.createElement( "br" ) );
			made.style.textAlign = like.style.textAlign;
			return made;
		};
		this.remember();
		let land = null;
		if ( action === "row-add" ) {
			const made = this.el( "tr" , ...Array.from( row.cells ).map( ( each ) => blank( "td" , each ) ) );
			if ( row.parentElement.tagName === "THEAD" ) {
				const body = table.tBodies[ 0 ] || table.appendChild( document.createElement( "tbody" ) );
				body.prepend( made );
			} else row.after( made );
			land = made.cells[ this.closest( "td" ) && cell.nextElementSibling ? column : 0 ];
		} else if ( action === "column-add" ) {
			Array.from( table.rows ).forEach( ( each ) => {
				const beside = each.cells[ Math.min( column , each.cells.length - 1 ) ];
				const made = blank( beside.tagName , beside );
				beside.after( made );
				if ( each === row ) land = made;
			} );
		} else if ( action === "row-remove" && row.parentElement.tagName !== "THEAD" ) {
			const beside = row.nextElementSibling || row.previousElementSibling || table.rows[ 0 ];
			row.remove();
			land = beside.cells[ Math.min( column , beside.cells.length - 1 ) ];
		} else if ( action === "column-remove" && row.cells.length > 1 ) {
			Array.from( table.rows ).forEach( ( each ) => { if ( each.cells[ column ] ) each.cells[ column ].remove(); } );
			land = row.cells[ Math.min( column , row.cells.length - 1 ) ];
		} else {
			// The whole table: asked for, or its header row or last column.
			const line = this.emptyParagraph();
			holder.replaceWith( line );
			land = line;
		}
		this.caretIn( land );
		this.changed();
	},

	// -----------------------------------------------------------------------
	// putting things in
	// -----------------------------------------------------------------------

	// Puts blocks where the caret is: in place of an empty line, or splitting the
	// paragraph. In a list, a table or a quote they go after it.
	insertBlocks( nodes ) {
		const range = this.range() || this.back();
		if ( !range ) return false;
		this.remember();
		range.deleteContents();
		this.normalise();
		const at = this.range();
		const top = at.startContainer === this.root ? this.root.children[ Math.min( at.startOffset , this.root.children.length - 1 ) ] : this.top( at.startContainer );
		if ( top.matches( "p,h1,h2,h3,h4,h5,h6" ) && at.startContainer !== this.root ) {
			const rest = document.createRange();
			rest.selectNodeContents( top );
			rest.setStart( at.startContainer , at.startOffset );
			const tail = this.el( top.tagName , rest.extractContents() );
			top.after( ...nodes , tail );
			[ top , tail ].forEach( ( part ) => {
				this.dropEmptyMarks( part );
				if ( this.isEmpty( part ) ) part.remove();
			} );
		} else top.after( ...nodes );
		const last = nodes[ nodes.length - 1 ];
		if ( last.matches( "hr,[data-math-mode=display],.table-scroll,p:has(> img:only-child)" ) ) {
			if ( !last.nextElementSibling || !last.nextElementSibling.matches( "p" ) ) last.after( this.emptyParagraph() );
			this.caretIn( last.nextElementSibling );
		} else this.caretIn( last.matches( "ul,ol" ) ? last.lastElementChild : last , true );
		this.changed();
		return true;
	},

	insertInline( ...nodes ) {
		const range = this.range() || this.back();
		if ( !range ) return;
		this.remember();
		range.deleteContents();
		if ( !this.block() ) {
			const line = this.emptyParagraph();
			if ( range.startContainer === this.root ) range.insertNode( line );
			else this.root.append( line );
			this.caretIn( line );
		}
		const gap = document.createTextNode( "\u200b" );
		const spot = this.range();
		const holder = document.createDocumentFragment();
		holder.append( ...nodes , gap );
		spot.insertNode( holder );
		this.caret( gap , 1 );
		this.changed();
	},

	insertMarkdown( text ) {
		const holder = document.createElement( "div" );
		Markdown.renderInto( holder , text );
		const blocks = Array.from( holder.children );
		if ( blocks.length === 0 ) return;
		if ( blocks.length === 1 && blocks[ 0 ].tagName === "P" ) this.insertInline( ...blocks[ 0 ].childNodes );
		else this.insertBlocks( blocks );
	},

	insertRule() { this.insertBlocks( [ document.createElement( "hr" ) ] ); },

	insertImage( url , alt ) {
		const image = document.createElement( "img" );
		image.setAttribute( "src" , url );
		image.setAttribute( "alt" , alt );
		this.insertBlocks( [ this.el( "p" , image ) ] );
	},

	// element is the formula being edited, or null for a new one. An empty
	// source removes it.
	putFormula( element , source , display ) {
		const text = source.trim();
		const made = text === "" ? null : Markdown.typeset( Markdown.math( display ? text : text.replace( /\s*\n\s*/g , " " ) , display ? "display" : "inline" ) );
		if ( !element ) {
			this.back();
			if ( !made ) return;
			if ( display ) this.insertBlocks( [ made ] );
			else this.insertInline( made );
			return;
		}
		this.root.focus( { preventScroll: true } );
		this.remember();
		const was = element.getAttribute( "data-math-mode" ) === "display";
		const range = document.createRange();
		if ( was === display || !made ) {
			range.setStartAfter( element );
			this.select( range );
			if ( made ) element.replaceWith( made );
			else element.remove();
			if ( made && !display ) {
				if ( !made.nextSibling || made.nextSibling.nodeType !== Node.TEXT_NODE ) made.after( "\u200b" );
				this.caret( made.nextSibling , 0 );
			}
		} else {
			range.setStartBefore( element );
			this.select( range );
			if ( display ) {
				element.remove();
				this.insertBlocks( [ made ] );
				// Both halves are one step.
				this.past.pop();
			} else {
				const line = this.el( "p" , made );
				element.replaceWith( line );
				this.caretIn( line , true );
			}
		}
		this.changed();
	},

	// The link the caret is in, and the words it would go on.
	linkHere() {
		const link = this.closest( "a[href]" );
		const range = this.range();
		return { url: link ? link.getAttribute( "href" ) : "" , text: link ? this.textOf( link ) : range ? this.textOf( range.cloneContents() ).replace( /\s+/g , " " ) : "" , link };
	},

	// link is what linkHere answered. An empty address takes the link off.
	putLink( here , url , text ) {
		const range = this.back();
		if ( here.link && here.link.isConnected ) {
			this.remember();
			if ( url === "" ) this.unwrap( here.link );
			else {
				here.link.setAttribute( "href" , url );
				if ( text !== "" && text !== here.text ) here.link.textContent = text;
			}
			this.changed();
			return;
		}
		if ( url === "" ) return;
		const words = text || url;
		const made = Markdown.anchor( url , null );
		// The selected words keep their bold and formulas, unless rewritten.
		if ( range && !range.collapsed && words === here.text && this.block( range.startContainer ) === this.block( range.endContainer ) ) made.append( range.cloneContents() );
		else made.textContent = words;
		this.insertInline( made );
	},

	// -----------------------------------------------------------------------
	// paste and drop
	// -----------------------------------------------------------------------

	onPaste( event ) {
		event.preventDefault();
		this.take( event.clipboardData );
	},

	onDrop( event ) {
		event.preventDefault();
		let spot = null;
		if ( document.caretPositionFromPoint ) {
			const found = document.caretPositionFromPoint( event.clientX , event.clientY );
			if ( found ) spot = [ found.offsetNode , found.offset ];
		} else if ( document.caretRangeFromPoint ) {
			const found = document.caretRangeFromPoint( event.clientX , event.clientY );
			if ( found ) spot = [ found.startContainer , found.startOffset ];
		}
		this.root.focus( { preventScroll: true } );
		if ( spot && this.root.contains( spot[ 0 ] ) && !this.closest( "[data-math]" , spot[ 0 ] ) ) this.caret( ...spot );
		this.take( event.dataTransfer );
	},

	take( data ) {
		const html = data.getData( "text/html" );
		const text = data.getData( "text/plain" ).replace( /\r\n?/g , "\n" );
		const files = Array.from( data.files ).filter( ( file ) => file.type.startsWith( "image/" ) );
		// A copied document carries a picture of itself beside its text.
		if ( files.length > 0 && text.trim() === "" ) {
			this.callbacks.onImages( files );
			return;
		}
		if ( text === "" && html === "" ) return;
		if ( !this.range() ) this.back();
		if ( this.closest( "pre" ) ) {
			this.remember();
			this.type( text );
			this.changed();
			return;
		}
		// A code editor's coloured text is code, and its plain copy says it best.
		const fromEditor = data.types.includes( "vscode-editor-data" );
		let markdown = null;
		if ( html !== "" && !fromEditor ) markdown = this.fromHtml( html );
		// Markdown copied from a page that only wrapped it in a line or two.
		if ( markdown === null || ( this.looksWritten( text ) && !/[*_`#[$|]|^\s*(?:[-+]|\d+\.)\s/m.test( markdown.replace( /\\[\s\S]/g , "" ) ) ) ) {
			markdown = this.looksWritten( text ) ? text : null;
		}
		if ( this.closest( "td,th" ) ) {
			const flat = ( markdown === null ? MarkdownWriter.escapeText( text ) : markdown ).replace( /\s*\n\s*/g , " " ).trim();
			const holder = document.createElement( "span" );
			Markdown.inline( flat , holder );
			Markdown.typeset( holder );
			this.insertInline( ...holder.childNodes );
			return;
		}
		if ( markdown !== null ) {
			this.insertMarkdown( markdown );
			return;
		}
		const lines = text.replace( /^\n+|\n+$/g , "" ).split( /\n{2,}/ ).map( ( part ) => {
			const line = document.createElement( "p" );
			part.split( "\n" ).forEach( ( each , index ) => line.append( ...( index ? [ document.createElement( "br" ) ] : [] ) , each ) );
			return line;
		} );
		if ( lines.length === 1 ) this.insertInline( ...lines[ 0 ].childNodes );
		else this.insertBlocks( lines );
	},

	// Whether plain text was written as Markdown.
	looksWritten( text ) {
		return /^(?:#{1,6} \S|```|> \S|\s*(?:[-*+]|\d+[.)]) \S|\|.+\|\s*$)|\*\*\S[^*\n]*\*\*|\[[^\]\n]+\]\([^)\s]+\)|\$\$|\$[^\s$][^$\n]*\$(?!\d)|`[^`\n]+`/m.test( text );
	},

	// A web page's or a document's HTML as Markdown. DOMParser makes a document
	// that runs nothing and fetches nothing, and only the Markdown leaves it.
	fromHtml( html ) {
		const page = new DOMParser().parseFromString( html , "text/html" );
		const body = page.body;
		const all = ( selector ) => Array.from( body.querySelectorAll( selector ) );
		const swap = ( node , source , display ) => {
			const made = page.createElement( display ? "div" : "span" );
			made.setAttribute( "data-math" , source );
			made.setAttribute( "data-math-mode" , display ? "display" : "inline" );
			node.replaceWith( made );
		};
		all( "[data-math]" ).forEach( ( node ) => swap( node , node.getAttribute( "data-math" ) , node.getAttribute( "data-math-mode" ) === "display" ) );
		// A formula drawn by KaTeX or MathJax elsewhere carries its source.
		all( "annotation[encoding='application/x-tex']" ).forEach( ( node ) => {
			const shown = node.closest( ".katex-display" );
			const holder = shown || node.closest( ".katex" ) || node.closest( "math" );
			if ( holder && body.contains( holder ) ) swap( holder , node.textContent.trim() , Boolean( shown ) );
		} );
		all( "script,style,title,meta,link,noscript,template,iframe,object,svg,button,select,textarea,form > input" ).forEach( ( node ) => node.remove() );
		all( "img" ).forEach( ( node ) => {
			const mine = node.getAttribute( "src" ) || "";
			// This page's own pictures come back with the whole address.
			const media = /^(?:https?:\/\/[^/]+)?(\/media\/[\w-]+)$/.exec( mine );
			if ( media && ( mine.startsWith( "/" ) || mine.startsWith( window.location.origin ) ) ) node.setAttribute( "src" , media[ 1 ] );
			else if ( !/^https?:/i.test( mine ) ) node.remove();
		} );
		all( "pre" ).forEach( ( node ) => {
			node.querySelectorAll( "br" ).forEach( ( each ) => each.replaceWith( "\n" ) );
			const code = node.querySelector( "code" );
			const made = page.createElement( "code" );
			made.textContent = node.textContent;
			if ( code ) made.className = code.className;
			node.replaceChildren( made );
		} );
		// Google Docs puts everything in a <b> that is not bold.
		all( "b[style],strong[style]" ).forEach( ( node ) => {
			if ( /^(?:normal|[1-4]00)$/.test( node.style.fontWeight ) ) this.unwrap( node );
		} );
		all( "span[style]" ).forEach( ( node ) => {
			const style = node.style;
			const wrap = ( tag ) => {
				const made = page.createElement( tag );
				made.append( ...node.childNodes );
				node.append( made );
			};
			if ( node.closest( "[data-math],pre" ) || node.textContent.trim() === "" ) return;
			if ( /^(?:bold|bolder|[6-9]00)$/.test( style.fontWeight ) && !node.closest( "h1,h2,h3,h4,h5,h6,b,strong" ) ) wrap( "strong" );
			if ( style.fontStyle === "italic" && !node.closest( "i,em" ) ) wrap( "em" );
			if ( /line-through/.test( style.textDecoration + style.textDecorationLine ) ) wrap( "del" );
		} );
		all( "h1 b,h1 strong,h2 b,h2 strong,h3 b,h3 strong,h4 b,h4 strong,h5 b,h5 strong,h6 b,h6 strong" ).forEach( ( node ) => this.unwrap( node ) );
		all( "li p,li div,td p,td div,th p,th div" ).forEach( ( node ) => {
			if ( node.hasAttribute( "data-math" ) ) return;
			if ( node.nextElementSibling && !/^(UL|OL)$/.test( node.nextElementSibling.tagName ) ) node.after( page.createElement( "br" ) );
			this.unwrap( node );
		} );
		// A line break in HTML's own text is only a space.
		const walker = page.createTreeWalker( body , NodeFilter.SHOW_TEXT );
		while ( walker.nextNode() ) {
			const node = walker.currentNode;
			if ( !node.parentElement.closest( "pre" ) ) node.nodeValue = node.nodeValue.replace( /\s+/g , " " );
		}
		const markdown = MarkdownWriter.serialize( body );
		return markdown.trim() === "" ? null : markdown;
	},

	// -----------------------------------------------------------------------
	// the toolbar's view of it
	// -----------------------------------------------------------------------

	tellState() {
		const block = this.block();
		const item = this.closest( "li" );
		this.callbacks.onState( {
			block: block ? block.tagName.toLowerCase() : "",
			quote: Boolean( this.closest( "blockquote" ) ),
			list: item ? ( item.classList.contains( "task" ) ? "task" : item.parentElement.tagName.toLowerCase() ) : "",
			table: Boolean( this.closest( "td,th" ) ),
			strong: Boolean( this.closest( "strong,b" ) ),
			em: Boolean( this.closest( "em,i" ) ),
			del: Boolean( this.closest( "del" ) ),
			code: Boolean( this.closest( "code" ) ) && !this.closest( "pre" ),
			link: Boolean( this.closest( "a[href]" ) ),
			undo: this.past.length > 0,
			redo: this.future.length > 0,
		} );
	},
};
