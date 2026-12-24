// The other direction: the editor's live DOM back into markdown.
//
// This is what makes the editor WYSIWYG rather than a split-pane preview.
// The author edits rendered nodes directly; markdown is the storage format,
// produced from the DOM on every change. Which means this file and md.js have
// to agree exactly -- anything one can render, the other has to be able to
// write back, or a round trip through save-and-reopen would quietly rewrite
// the document.
//
// So the supported set is deliberately narrow, and both files cover the same
// ground: headings, paragraphs, quotes, lists (including task lists), code
// blocks, rules, tables, formulas, and the inline marks. Anything a browser
// invents on its own -- a stray <span style>, a <font>, a pasted <div> -- is
// unwrapped to its text rather than preserved.
const MarkdownWriter = {
	// Characters that would be read back as syntax -- and only in the positions
	// where they actually would be. That second half is the whole point: "#" is
	// a heading at the start of a line and a plain character everywhere else, so
	// escaping every one of them put a backslash in front of every "#" in a post
	// that merely mentions one. The reader is not supposed to be able to tell
	// this file ran.
	//
	// Every test below mirrors a rule in md.js. If one changes there it has to
	// change here too, or a round trip starts rewriting the author's text.
	//
	// What is deliberately *not* here: "#", ">", "|" and the list and fence
	// markers, which are block syntax and are handled by escapeBlockStart where
	// the line position is known. Formula source never comes through here at all
	// -- see the data-math branches below, which write it out verbatim.
	escapeText( text ) {
		return String( text )
			// The zero-width spaces are the editor's caret anchors, not content --
			// see Editor.CARET_ANCHOR. Left in, they would be invisible passengers
			// in every exported markdown file.
			.replace( /\u200b/g , "" )
			// Browsers type a non-breaking space where an ordinary one would
			// collapse. The author pressed the space bar.
			.replace( /\u00a0/g , " " )
			// The escape character itself, and the one mark that opens from any
			// position at all. These two are unconditional.
			.replace( /([\\`])/g , "\\$1" )
			// "*" opens emphasis only with a non-space after it and a closing "*"
			// later on the line. Both halves of that matter: the first leaves
			// "2 * 3 * 4" as arithmetic, the second leaves "3*4" alone as well,
			// because a mark nothing closes is not a mark.
			.replace( /\*(?=\S[^\n]*\*)/g , "\\*" )
			// "_" is emphasis only at a word boundary -- md.js refuses it inside a
			// word so that snake_case_names survive being written down -- and, the
			// same as "*", only when something closes it.
			.replace( /(^|[^A-Za-z0-9])_(?=\S[^\n]*_)/g , "$1\\_" )
			// Doubled marks. A lone "~" or "=" is not syntax anywhere.
			.replace( /~~/g , "\\~~" )
			.replace( /==/g , "\\==" )
			// A bracket is a link or an image only when the rest of the form
			// follows it. "[draft]" on its own is text.
			.replace( /\[(?=[^\]\n]*\]\()/g , "\\[" )
			// An autolink is the only thing "<" starts.
			.replace( /<(?=(?:https?:\/\/|mailto:)[^>\s]+>)/g , "\\<" )
			// A formula, by the renderer's own test: no space just inside either
			// delimiter and no digit after the closing one. That is what keeps
			// "$5 to $10" a pair of prices.
			.replace( /\$([^$\n]+)\$(?!\d)/g , function ( whole , body ) {
				return /^\s|\s$/.test( body ) ? whole : "\\$" + body + "\\$";
			} );
	},

	// The markers that open a block, which only do so as the first thing on a
	// line. A paragraph beginning "# not a heading" has to say so or reading it
	// back would promote it -- but escaping the character everywhere instead is
	// what littered ordinary prose with backslashes.
	escapeBlockStart( text ) {
		return String( text ).split( "\n" ).map( function ( line ) {
			// Ordered by what each one needs escaped: for "1. " it is the dot, for
			// everything else the first character of the marker.
			const numbered = /^(\s{0,3}\d{1,9})([.)]\s)/.exec( line );
			if ( numbered ) return numbered[ 1 ] + "\\" + line.slice( numbered[ 1 ].length );

			const marker = /^(\s{0,3})(#{1,6}\s|>|[-*+]\s|-{3,}\s*$|\*{3,}\s*$|_{3,}\s*$|`{3}|~{3}|\${2}|\|)/.exec( line );
			if ( marker ) return marker[ 1 ] + "\\" + line.slice( marker[ 1 ].length );

			return line;
		} ).join( "\n" );
	},

	serialize( root ) {
		const blocks = [];
		this.walkBlocks( root , blocks , "" );
		return this.tidy( blocks.join( "\n\n" ) ).trim();
	},

	// Cosmetic clean-up of the finished document: collapse blank runs, drop
	// trailing whitespace. Both of those are wrong inside a fenced code block,
	// where a blank line and a trailing space are content, so the pass tracks
	// fences and leaves their insides alone.
	//
	// The two spaces that end a hard-broken line are content everywhere, and
	// trimming them was silently deleting every line break in the post -- the
	// serialiser wrote the break and this pass immediately took it back out.
	tidy( text ) {
		const lines = text.split( "\n" );
		const out = [];
		let fenced = "";

		for ( let index = 0; index < lines.length; index += 1 ) {
			const line = lines[ index ];
			if ( fenced !== "" ) {
				if ( line.replace( /^[\s>]*/ , "" ) === fenced ) fenced = "";
				out.push( line );
				continue;
			}
			const fence = /^[\s>]*(`{3,})[^`]*$/.exec( line );
			if ( fence ) { fenced = fence[ 1 ]; out.push( line ); continue; }

			// A run of two or more spaces before the newline is a hard break, so
			// the trim leaves exactly that much behind rather than nothing.
			const trimmed = /\S {2,}$/.test( line )
				? line.replace( /[ \t]+$/ , "  " )
				: line.replace( /[ \t]+$/ , "" );

			if ( trimmed === "" && out.length > 0 && out[ out.length - 1 ] === "" ) continue;
			out.push( trimmed );
		}
		return out.join( "\n" );
	},

	walkBlocks( parent , blocks , prefix ) {
		const children = Array.from( parent.childNodes );
		let looseText = [];

		const flushLooseText = () => {
			if ( looseText.length === 0 ) return;
			const text = this.escapeBlockStart( looseText.join( "" ).trim() );
			looseText = [];
			if ( text !== "" ) blocks.push( prefix + text );
		};

		for ( let index = 0; index < children.length; index += 1 ) {
			const node = children[ index ];

			if ( node.nodeType === Node.TEXT_NODE ) {
				// Bare text directly under the editor root happens constantly:
				// browsers drop typed characters outside any block. Treat it as a
				// paragraph rather than losing it.
				looseText.push( this.escapeText( node.nodeValue ) );
				continue;
			}
			if ( node.nodeType !== Node.ELEMENT_NODE ) continue;

			const tag = node.tagName.toLowerCase();
			if ( tag === "br" && looseText.length > 0 ) { flushLooseText(); continue; }

			const block = this.blockFor( tag , node , prefix );
			if ( block === null ) {
				looseText.push( this.inline( node ) );
				continue;
			}
			flushLooseText();
			if ( block !== "" ) blocks.push( block );
		}
		flushLooseText();
	},

	blockFor( tag , node , prefix ) {
		// Before the tag is looked at: a display formula is a <div>, and the div
		// branch below would descend into KaTeX's spans looking for a paragraph.
		if ( node.getAttribute && node.getAttribute( "data-math-mode" ) === "display" ) {
			const source = ( node.getAttribute( "data-math" ) || "" ).split( "\n" );
			return prefix + "$$\n" +
				source.map( function ( line ) { return prefix + line; } ).join( "\n" ) +
				"\n" + prefix + "$$";
		}
		if ( /^h[1-6]$/.test( tag ) ) {
			const text = this.oneLine( this.inline( node ) );
			// A heading with nothing in it is a leftover, not a document element.
			// Writing it out would put a bare "#" in the file, which reads back as
			// a literal hash.
			if ( text === "" ) return "";
			return prefix + "#".repeat( Number( tag[ 1 ] ) ) + " " + text;
		}
		if ( /^(p|div|section|article|header|footer|main|figure)$/.test( tag ) ) {
			// A div is ambiguous: browsers use one for a typed paragraph, and this
			// app uses one to wrap a wide table in its own scroller. Whether it
			// holds block-level children is what tells the two apart -- descend
			// through a wrapper, serialise a paragraph.
			if ( this.holdsBlocks( node ) ) {
				const inner = [];
				this.walkBlocks( node , inner , prefix );
				return inner.join( "\n\n" );
			}
			// A paragraph is the one place a line can start with something the
			// reader would take for a block marker, so it is escaped here rather
			// than in escapeText, which cannot see where a line begins.
			const text = this.escapeBlockStart( this.inline( node ).trim() );
			// An empty div is how a browser represents a blank line being typed.
			// Dropping it is right: blank lines come back from block separation.
			return text === "" ? "" : prefix + text.split( "\n" ).join( "\n" + prefix );
		}
		if ( tag === "hr" ) return prefix + "---";
		if ( tag === "pre" ) return this.codeBlock( node , prefix );
		if ( tag === "blockquote" ) {
			const inner = [];
			this.walkBlocks( node , inner , "" );
			return inner.map( function ( line ) {
				return line.split( "\n" ).map( function ( part ) { return prefix + "> " + part; } ).join( "\n" );
			} ).join( "\n" + prefix + ">\n" );
		}
		if ( tag === "ul" || tag === "ol" ) return this.list( node , prefix , tag === "ol" );
		if ( tag === "table" ) return this.table( node , prefix );
		// An image on its own is a block in every sense that matters here, even
		// though it is an inline element -- without this it would serialise as
		// its (empty) child list and vanish.
		if ( tag === "img" ) return prefix + this.image( node );
		return null;
	},

	// For the places a line break would end the block: a heading, a table cell.
	oneLine( text ) {
		return text.replace( /\s*\n\s*/g , " " ).trim();
	},

	BLOCK_TAGS: "p,div,section,article,header,footer,main,h1,h2,h3,h4,h5,h6,ul,ol,pre,blockquote,table,hr",

	holdsBlocks( node ) {
		return node.querySelector != null && node.querySelector( this.BLOCK_TAGS ) != null;
	},

	codeBlock( node , prefix ) {
		const code = node.querySelector( "code" ) || node;
		const language = ( code.className || "" ).replace( /^.*language-([\w+#.-]+).*$/ , "$1" );
		const body = ( code.textContent || "" ).replace( /\n+$/ , "" );
		const longest = Math.max( 2 , ...( body.match( /`{3,}/g ) || [] ).map( function ( run ) { return run.length; } ) );
		const fence = "`".repeat( longest + 1 );
		return prefix + fence + ( language && language !== code.className ? language : "" ) + "\n" + body.split( "\n" ).map( function ( line ) { return prefix + line; } ).join( "\n" ) + "\n" + prefix + fence;
	},

	list( node , prefix , ordered ) {
		const items = [];
		const self = this;
		let counter = Number( node.getAttribute( "start" ) || 1 );

		Array.from( node.children ).forEach( function ( item ) {
			if ( item.tagName.toLowerCase() !== "li" ) return;
			const marker = ordered ? counter + ". " : "- ";
			counter += 1;

			// A checkbox at the front of the item is a task list. Reading the
			// element's checked property rather than the attribute matters: the
			// attribute is the initial state, the property is the current one.
			let task = "";
			const box = item.firstElementChild;
			if ( box && box.tagName === "INPUT" && box.type === "checkbox" ) {
				task = box.checked ? "[x] " : "[ ] ";
			}

			// Sublists are serialised separately and indented, so nesting survives
			// a round trip at any depth.
			const sublists = Array.from( item.children ).filter( function ( child ) {
				const childTag = child.tagName.toLowerCase();
				return childTag === "ul" || childTag === "ol";
			} );
			const clone = item.cloneNode( true );
			Array.from( clone.children ).forEach( function ( child ) {
				const childTag = child.tagName.toLowerCase();
				if ( childTag === "ul" || childTag === "ol" || ( childTag === "input" && child.type === "checkbox" ) ) {
					clone.removeChild( child );
				}
			} );

			// A line break inside an item goes on indented, or it would end the list.
			let line = prefix + marker + task + self.inline( clone ).trim().replace( /\n+/g , "\n" + prefix + "  " );
			sublists.forEach( function ( sublist ) {
				line += "\n" + self.list( sublist , prefix + "  " , sublist.tagName.toLowerCase() === "ol" );
			} );
			items.push( line );
		} );
		return items.join( "\n" );
	},

	table( node , prefix ) {
		const rows = Array.from( node.querySelectorAll( "tr" ) );
		if ( rows.length === 0 ) return "";
		const self = this;

		const renderRow = function ( row ) {
			const cells = Array.from( row.children ).map( function ( cell ) {
				return self.oneLine( self.inline( cell ) ).replace( /\|/g , "\\|" );
			} );
			return prefix + "| " + cells.join( " | " ) + " |";
		};

		const header = rows[ 0 ];
		const alignment = Array.from( header.children ).map( function ( cell ) {
			const align = cell.style.textAlign;
			if ( align === "center" ) return ":---:";
			if ( align === "right" ) return "---:";
			return "---";
		} );

		const lines = [ renderRow( header ) , prefix + "| " + alignment.join( " | " ) + " |" ];
		rows.slice( 1 ).forEach( function ( row ) { lines.push( renderRow( row ) ); } );
		return lines.join( "\n" );
	},

	// -----------------------------------------------------------------------
	// inline
	// -----------------------------------------------------------------------

	inline( node ) {
		let out = "";
		const children = Array.from( node.childNodes );

		for ( let index = 0; index < children.length; index += 1 ) {
			const child = children[ index ];

			if ( child.nodeType === Node.TEXT_NODE ) {
				out += this.escapeText( child.nodeValue );
				continue;
			}
			if ( child.nodeType !== Node.ELEMENT_NODE ) continue;

			const tag = child.tagName.toLowerCase();

			// A formula is written back from its source, never from its rendering.
			// This is also what stops the walk from descending into KaTeX's spans
			// and serialising the glyphs as text.
			const mathMode = child.getAttribute ? child.getAttribute( "data-math-mode" ) : null;
			if ( mathMode != null ) {
				const source = child.getAttribute( "data-math" ) || "";
				out += mathMode === "display" ? "$$" + source + "$$" : "$" + source + "$";
				continue;
			}
			// A formula opened for editing, holding its own delimiters. Written
			// through untouched: it is already markdown, and escaping it would turn
			// the "$$" the author is in the middle of correcting into literal
			// dollars.
			if ( child.hasAttribute && child.hasAttribute( "data-math-source" ) ) {
				out += ( child.textContent || "" ).replace( /\u200b/g , "" );
				continue;
			}

			const inner = this.inline( child );

			// An empty mark would serialise to "****", which reads back as
			// literal asterisks. Skipping it keeps the round trip clean when a
			// browser leaves behind an emptied <b> after a deletion.
			const wrap = function ( fence ) {
				// Spaces go outside: "** bold**" is not bold.
				const body = inner.trim();
				if ( body === "" ) return inner;
				const at = inner.indexOf( body );
				return inner.slice( 0 , at ) + fence + body + fence + inner.slice( at + body.length );
			};

			// A <br> at the end of a block is the browser's placeholder for an
			// empty line, not a hard break the author asked for -- and a hard
			// break at the end of a block would mean nothing anyway.
			if ( tag === "br" && child === node.lastChild ) continue;

			switch ( tag ) {
				case "strong": case "b":       out += wrap( "**" ); break;
				case "em": case "i":           out += wrap( "*" ); break;
				case "del": case "s": case "strike": out += wrap( "~~" ); break;
				case "mark":                   out += wrap( "==" ); break;
				case "code":                   out += this.codeSpan( child.textContent || "" ); break;
				case "br":                     out += "  \n"; break;
				case "img":                    out += this.image( child ); break;
				case "a":                      out += this.link( child , inner ); break;
				case "input":                  break; // task checkboxes are handled by list()
				// u/ins have no markdown spelling. Keeping the text and dropping the
				// underline is better than inventing syntax md.js cannot read back.
				default:                       out += inner;
			}
		}
		return out;
	},

	codeSpan( text ) {
		const body = text.replace( /\u200b/g , "" ).replace( /\s+/g , " " );
		if ( body.trim() === "" ) return "";
		if ( body.indexOf( "`" ) === -1 ) return "`" + body + "`";
		const longest = Math.max( ...body.match( /`+/g ).map( function ( run ) { return run.length; } ) );
		const fence = "`".repeat( longest + 1 );
		return fence + " " + body + " " + fence;
	},

	// An address as it can stand inside "( )": a space or a bracket would end it.
	address( url ) {
		return url.replace( /\s/g , "%20" ).replace( /\(/g , "%28" ).replace( /\)/g , "%29" );
	},

	titled( node ) {
		const title = ( node.getAttribute( "title" ) || "" ).replace( /"/g , "'" );
		return title === "" ? "" : ' "' + title + '"';
	},

	image( node ) {
		const source = node.getAttribute( "src" ) || "";
		// A picture pasted from elsewhere can carry all of itself in its address.
		if ( source === "" || /^(data|blob):/i.test( source ) ) return "";
		const alt = ( node.getAttribute( "alt" ) || "" ).replace( /[[\]\n]/g , "" );
		return "![" + alt + "](" + this.address( source ) + this.titled( node ) + ")";
	},

	link( node , inner ) {
		const href = node.getAttribute( "href" ) || "";
		if ( href === "" ) return inner;
		if ( node.hasAttribute( "data-image" ) ) {
			return "![" + node.getAttribute( "data-image" ) + "](" + this.address( href ) + this.titled( node ) + ")";
		}
		// A link whose text is already its own URL is an autolink; writing it as
		// "[url](url)" would be noise in the source.
		const text = ( node.textContent || "" ).replace( /\u200b/g , "" ).trim();
		if ( text === href && /^https?:\/\/[^\s<>()]*[^\s<>().,;:!?'"*_~=]$/.test( href ) ) return href;
		return "[" + ( inner.trim() === "" ? this.escapeText( href ) : inner.trim() ) + "](" + this.address( href ) + this.titled( node ) + ")";
	},
};
