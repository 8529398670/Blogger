// The Layout screen: what a blog's page is made of. The rules are the server's
// (app/models/layouts.py), and website/pages.py draws the same blocks for
// readers, so a change to what a block looks like is made there and in block()
// below.
//
// The preview is in a shadow root with the public site's own stylesheets, so
// neither they nor this app's touch each other. It is laid out at the width of
// a real screen and zoomed to fit.
//
// Every change goes through change(), which redraws, records an undo step and
// saves the draft after a pause. As on the Write screen (write.js), calls go
// through one queue and carry the revision the last answer gave.
const Layout = {
	SHEETS: [ "/vendor/katex/katex.min.css" , "/css/post.css" , "/css/site.css" , "/css/layout.css" ],
	AREAS: [ "top" , "main" , "side" , "bottom" ],
	// Where a type may go, when that is not anywhere, and how many there may be.
	ONLY: { banner: "top" , posts: "main" },
	ONCE: [ "banner" , "title" , "tags" , "posts" ],
	ICONS: { banner: "image" , title: "card-heading" , image: "image" , gallery: "images" , text: "text-paragraph" , tags: "tags" , posts: "card-list" },
	START: {
		banner: { image: "" , alt: "" , size: "medium" , wide: true , focus: "center" , show_title: false },
		title: { image: "" , alt: "" , align: "left" , show_description: true },
		image: { image: "" , alt: "" , caption: "" , link: "" , size: "large" },
		gallery: { pictures: [] , columns: 3 },
		text: { text: "" },
		tags: {},
		posts: { style: "list" },
	},
	BLOCKS_MAX: 40,
	PICTURES_MAX: 24,
	WIDTHS: { desktop: 1200 , phone: 390 },
	POSTS_SHOWN: 10,

	layout: null,
	standard: null,
	revision: 0,
	changedLive: false,
	blog: null,
	posts: [],
	// Pictures of posts that did not load, so a redraw does not ask again.
	gone: new Set(),
	selected: "",
	width: "desktop",
	dirty: false,
	busy: false,
	conflict: false,
	theirs: 0,
	timer: null,
	queue: Promise.resolve(),
	pauseMs: 1000,
	retryMs: 5000,

	init() {
		Dom.show( Dom.get( "layout-panel" ) , true );
		this.viewOnly = document.documentElement.hasAttribute( "data-view-only" );
		this.host = Dom.get( "layout-preview" );
		this.shadow = this.host.attachShadow( { mode: "open" } );
		this.page = Dom.el( "div" , { class: "body" } );
		this.shadow.append( ...this.SHEETS.map( ( href ) => Dom.el( "link" , { attrs: { rel: "stylesheet" , href: href } } ) ) , this.page );
		// Nothing in the preview goes anywhere: a click picks a block.
		this.page.addEventListener( "click" , ( event ) => {
			event.preventDefault();
			const block = event.target.closest( "[data-block]" );
			this.select( block ? block.getAttribute( "data-block" ) : "" );
			if ( block ) this.showSettings();
		} );
		this.watchDrops();
		new ResizeObserver( () => this.fit() ).observe( Dom.get( "layout-frame" ) );
		new ResizeObserver( () => this.fit() ).observe( this.page );

		Dom.all( "input[name=layout-width]" ).forEach( ( input ) => input.addEventListener( "change" , () => {
			this.width = input.value;
			this.fit();
		} ) );
		Dom.all( "input[name=layout-shade]" ).forEach( ( input ) => input.addEventListener( "change" , () => this.host.setAttribute( "data-theme" , input.value ) ) );
		Dom.onPress( Dom.get( "layout-publish" ) , () => this.publish() );
		Dom.onPress( Dom.get( "layout-discard" ) , () => this.discard() );
		Dom.onPress( Dom.get( "layout-restart" ) , () => this.change( I18n.get( "undo.layout_restart" ) , () => { this.layout = this.copy( this.standard ); } , { toast: true } ) );
		Dom.onPress( Dom.get( "layout-theirs" ) , () => this.load() );
		Dom.onPress( Dom.get( "layout-mine" ) , () => this.keepMine() );

		window.addEventListener( "nav" , ( event ) => {
			if ( event.detail.screen === "layout" ) this.open();
			else this.flush();
		} );
		document.addEventListener( "visibilitychange" , () => {
			if ( document.hidden ) this.flush();
		} );
		window.addEventListener( "beforeunload" , ( event ) => {
			if ( !this.dirty && !this.busy ) return;
			this.flush();
			event.preventDefault();
		} );
		Fresh.holdWhile( () => this.dirty || this.busy );
	},

	copy( value ) {
		return JSON.parse( JSON.stringify( value ) );
	},

	// -----------------------------------------------------------------------
	// loading and saving
	// -----------------------------------------------------------------------

	async open() {
		await this.flush();
		// Unsaved changes stay on screen rather than be replaced.
		if ( !this.dirty ) await this.load();
	},

	async load() {
		try {
			const [ found , blog , posts ] = await Promise.all( [ Api.layout() , Api.blog() , Api.posts( 0 , { state: "published" , visibility: "public" , sort: "published_at" , dir: "desc" } ) ] );
			this.blog = blog;
			this.posts = posts.posts;
			this.dirty = this.conflict = false;
			window.clearTimeout( this.timer );
			this.layout = found.layout;
			this.standard = found.standard;
			this.adopt( found );
			this.say( "" );
		} catch ( error ) {
			App.showError( Dom.worded( error ) );
			return;
		}
		Dom.get( "layout-view" ).setAttribute( "href" , this.blog.url );
		Dom.show( Dom.get( "layout-view" ) , this.blog.url !== "" );
		this.draw();
		this.drawPanel();
	},

	adopt( found ) {
		this.revision = found.revision;
		this.changedLive = found.changed;
		this.paint();
	},

	paint() {
		const ahead = this.changedLive || this.dirty;
		Dom.get( "layout-publish" ).disabled = !ahead;
		Dom.show( Dom.get( "layout-discard" ) , ahead );
		Dom.show( Dom.get( "layout-ahead" ) , ahead );
		Dom.show( Dom.get( "layout-conflict" ) , this.conflict );
	},

	say( key ) {
		Dom.text( Dom.get( "layout-status" ) , key ? I18n.get( "write." + key ) : "" );
	},

	// Runs make, which changes this.layout. Options: merge folds quick repeats
	// into one undo step, panel: false leaves the settings alone (they are where
	// the change is being typed), toast offers Undo at once.
	change( label , make , options = {} ) {
		if ( this.viewOnly || !this.layout ) return;
		const before = this.copy( this.layout );
		make();
		const after = this.copy( this.layout );
		if ( JSON.stringify( before ) === JSON.stringify( after ) ) return;
		Undo.record( { label: label , merge: options.merge , toast: options.toast , undo: () => this.put( before ) , redo: () => this.put( after ) } );
		this.touched( options.panel !== false );
	},

	put( layout ) {
		this.layout = this.copy( layout );
		this.touched( true );
		return this.flush();
	},

	touched( panel ) {
		this.dirty = true;
		this.draw();
		if ( panel ) this.drawPanel();
		this.paint();
		if ( this.conflict ) return;
		this.say( "unsaved" );
		window.clearTimeout( this.timer );
		this.timer = window.setTimeout( () => this.flush() , this.pauseMs );
	},

	flush() {
		window.clearTimeout( this.timer );
		return this.inTurn( () => this.save() );
	},

	// One call at a time, in the order they were asked for.
	inTurn( work ) {
		const next = this.queue.then( async () => {
			this.busy = true;
			try {
				return await work();
			} finally {
				this.busy = false;
			}
		} );
		this.queue = next.catch( () => {} );
		return next;
	},

	// Never throws: what went wrong is on the status line, and it tries again.
	async save() {
		if ( !this.dirty || this.conflict ) return;
		this.dirty = false;
		this.say( "saving" );
		try {
			this.adopt( await Api.saveLayout( this.revision , this.layout ) );
			this.say( this.dirty ? "unsaved" : "saved" );
		} catch ( error ) {
			this.dirty = true;
			this.say( "failed" );
			if ( this.stale( error ) ) return;
			// Refused for what is in it: trying the same again would not help.
			if ( error.status >= 400 && error.status < 500 && error.status !== 429 ) {
				App.showError( Dom.worded( error ) );
				return;
			}
			this.timer = window.setTimeout( () => this.flush() , this.retryMs );
		}
	},

	stale( error ) {
		if ( error.status !== 409 || !error.payload || error.payload.revision === undefined ) return false;
		this.conflict = true;
		this.theirs = error.payload.revision;
		this.paint();
		return true;
	},

	keepMine() {
		this.revision = this.theirs;
		this.conflict = false;
		this.dirty = true;
		this.paint();
		return this.flush();
	},

	// Saves what is pending, then publishes or reverts.
	async act( action ) {
		try {
			return await this.inTurn( async () => {
				if ( action === "publish" ) await this.save();
				else this.dirty = false;
				if ( this.conflict ) throw new Error( I18n.get( "layout.conflict" ) );
				if ( this.dirty ) throw new Error( I18n.get( "write.not_saved" ) );
				window.clearTimeout( this.timer );
				const found = await Api.layoutAction( action , this.revision );
				this.adopt( found );
				return found;
			} );
		} catch ( error ) {
			if ( !this.stale( error ) ) App.showError( Dom.worded( error ) );
			return null;
		}
	},

	async publish() {
		if ( await this.act( "publish" ) ) Dom.toast( I18n.get( "layout.published" ) , "ok" );
	},

	async discard() {
		const before = this.copy( this.layout );
		const wasDirty = this.dirty;
		const found = await this.act( "revert" );
		if ( !found ) {
			this.dirty = wasDirty;
			this.paint();
			return;
		}
		this.layout = found.layout;
		this.say( "" );
		this.draw();
		this.drawPanel();
		const after = this.copy( found.layout );
		Undo.record( { label: I18n.get( "undo.layout_discard" ) , toast: true , undo: () => this.put( before ) , redo: () => this.put( after ) } );
	},

	// -----------------------------------------------------------------------
	// the blocks
	// -----------------------------------------------------------------------

	find( id ) {
		return this.layout.blocks.find( ( block ) => block.id === id );
	},

	inArea( area ) {
		return this.layout.blocks.filter( ( block ) => block.area === area );
	},

	named( type ) {
		return I18n.get( "layout.type_" + type );
	},

	select( id ) {
		if ( id === this.selected ) return;
		this.selected = id;
		this.markSelected();
		this.drawPanel();
	},

	// The picked block's settings are the first card: at the top of their own
	// scroll beside the preview, or below it on a narrow screen.
	showSettings() {
		Dom.get( "layout-settings" ).scrollTop = 0;
		if ( !Nav.wide.matches ) Dom.reveal( Dom.get( "layout-block" ) , "start" );
	},

	markSelected() {
		Dom.all( "[data-block]" , this.page ).forEach( ( node ) => node.classList.toggle( "is-selected" , node.getAttribute( "data-block" ) === this.selected ) );
	},

	canAdd( type ) {
		return this.layout.blocks.length < this.BLOCKS_MAX && !( this.ONCE.includes( type ) && this.layout.blocks.some( ( block ) => block.type === type ) );
	},

	// Puts a new block at the end of an area; in the main one, before the posts.
	add( type , area , values , place ) {
		if ( !this.canAdd( type ) ) return;
		const block = { id: "b" + Date.now().toString( 36 ) + Math.floor( Math.random() * 1296 ).toString( 36 ) , type: type , area: this.ONLY[ type ] || area , ...this.copy( this.START[ type ] ) , ...values };
		this.change( I18n.get( "undo.layout_add" ) , () => {
			this.selected = block.id;
			const posts = this.inArea( "main" ).findIndex( ( each ) => each.type === "posts" );
			this.insert( block , place !== undefined ? place : type === "banner" ? 0 : block.area === "main" ? posts : this.inArea( block.area ).length );
		} );
	},

	// Before the block now at that place in its area, or after them all.
	insert( block , place ) {
		const next = this.inArea( block.area )[ place ];
		const at = next ? this.layout.blocks.indexOf( next ) : this.layout.blocks.length;
		this.layout.blocks.splice( at , 0 , block );
	},

	// place counts the area's blocks without the one being moved.
	move( id , area , place ) {
		const block = this.find( id );
		if ( !block || ( this.ONLY[ block.type ] || area ) !== area ) return;
		this.change( I18n.get( "undo.layout_move" ) , () => {
			this.layout.blocks.splice( this.layout.blocks.indexOf( block ) , 1 );
			block.area = area;
			this.insert( block , place );
		} );
	},

	step( id , by ) {
		const block = this.find( id );
		const place = this.inArea( block.area ).indexOf( block ) + by;
		if ( place >= 0 && place < this.inArea( block.area ).length ) this.move( id , block.area , place );
	},

	remove( id ) {
		this.change( I18n.get( "undo.layout_remove" ) , () => {
			this.layout.blocks = this.layout.blocks.filter( ( block ) => block.id !== id );
			this.selected = "";
		} , { toast: true } );
	},

	// -----------------------------------------------------------------------
	// the preview
	// -----------------------------------------------------------------------

	fit() {
		const room = Dom.get( "layout-frame" ).clientWidth;
		if ( room === 0 ) return;
		const width = this.WIDTHS[ this.width ];
		const scale = Math.min( 1 , room / width );
		this.page.style.width = width + "px";
		this.page.style.zoom = String( scale );
		this.host.style.width = Math.floor( width * scale ) + "px";
	},

	draw() {
		if ( !this.layout ) return;
		const { look } = this.layout;
		const data = { "data-tint": look.background , "data-font": look.font };
		Object.entries( data ).forEach( ( [ name , value ] ) => this.host.setAttribute( name , value ) );
		this.host.toggleAttribute( "data-own-accent" , look.accent !== "" );
		const accent = look.accent || ( typeof Brand !== "undefined" && Brand.accent ) || "";
		this.host.style.setProperty( "--accent" , accent || null );
		this.host.style.setProperty( "--tint" , look.background || null );

		// The focus is on a handle when a block is moved with the keyboard.
		const focused = this.shadow.activeElement ? this.shadow.activeElement.closest( "[data-block]" ) : null;
		const areas = this.AREAS.map( ( area ) => this.drawArea( area ) );
		// An empty side has no column of its own: it waits below the main area.
		const main = Dom.el( "main" , { class: "layout" , attrs: { "data-side": this.layout.side } , children: areas } );
		Dom.swap( this.page ,
			look.backdrop ? this.picture( look.backdrop , "" , "backdrop" ) : null ,
			Dom.el( "div" , { class: "page" , children: [ main ] } ) );
		if ( focused ) {
			const handle = this.page.querySelector( '[data-block="' + focused.getAttribute( "data-block" ) + '"] > .handle' );
			if ( handle ) handle.focus( { preventScroll: true } );
		}
		this.fit();
	},

	drawArea( area ) {
		const blocks = this.inArea( area ).map( ( block ) => this.drawBlock( block ) );
		const empty = blocks.length === 0;
		const node = Dom.el( area === "side" && !empty ? "aside" : "div" , { class: "area area-" + ( empty ? "none" : area ) , attrs: { "data-area": area } , children: blocks } );
		if ( empty ) node.append( Dom.el( "p" , { class: "hint" , text: I18n.get( "layout.empty_" + area ) } ) );
		return node;
	},

	drawBlock( block ) {
		const node = this.block( block );
		node.setAttribute( "data-block" , block.id );
		node.classList.add( "block" );
		node.classList.toggle( "is-selected" , block.id === this.selected );
		if ( !this.viewOnly ) {
			const name = I18n.get( "layout.handle" ).replace( "{block}" , this.named( block.type ) );
			const handle = Dom.el( "button" , { class: "handle" , text: "⠿ " + this.named( block.type ) , attrs: { type: "button" , "aria-label": name , title: name } } );
			handle.addEventListener( "pointerdown" , ( event ) => this.startDrag( event , handle , block.id ) );
			handle.addEventListener( "keydown" , ( event ) => {
				const by = { ArrowUp: -1 , ArrowDown: 1 }[ event.key ];
				if ( !by ) return;
				event.preventDefault();
				this.step( block.id , by );
			} );
			node.append( handle );
		}
		return node;
	},

	picture( id , alt , kind ) {
		const image = Dom.el( "img" , { class: kind , attrs: { src: "/media/" + encodeURIComponent( id ) , alt: alt || "" , draggable: "false" } } );
		image.addEventListener( "error" , () => image.classList.add( "is-missing" ) );
		return image;
	},

	missing( words ) {
		return Dom.el( "p" , { class: "hint" , text: I18n.get( words ) } );
	},

	// One block as website/pages.py draws it, or a hint where it draws nothing.
	block( block ) {
		const title = this.blog.title;
		if ( block.type === "banner" ) {
			const node = Dom.el( "div" , { class: "banner" , attrs: { "data-size": block.size , "data-focus": block.focus } } );
			node.toggleAttribute( "data-wide" , block.wide );
			if ( block.image ) node.append( this.picture( block.image , block.alt ) );
			if ( block.show_title ) node.append( Dom.el( "h1" , { class: "banner-title blog-title" , text: title } ) );
			else if ( !block.image ) node.append( this.missing( "layout.no_picture" ) );
			return node;
		}
		if ( block.type === "title" ) {
			const node = Dom.el( "header" , { class: "intro" , attrs: { "data-align": block.align } } );
			if ( block.image ) node.append( this.picture( block.image , block.alt , "portrait" ) );
			node.append( Dom.el( "h1" , { text: title } ) );
			if ( block.show_description && this.blog.description ) node.append( Dom.el( "p" , { text: this.blog.description } ) );
			return node;
		}
		if ( block.type === "image" ) {
			const node = Dom.el( "figure" , { class: "picture" , attrs: { "data-size": block.size } } );
			node.append( block.image ? this.picture( block.image , block.alt ) : this.missing( "layout.no_picture" ) );
			if ( block.caption ) node.append( Dom.el( "figcaption" , { text: block.caption } ) );
			return node;
		}
		if ( block.type === "gallery" ) {
			if ( block.pictures.length === 0 ) return Dom.el( "div" , { children: [ this.missing( "layout.no_pictures" ) ] } );
			return Dom.el( "div" , { class: "gallery" , attrs: { "data-columns": block.columns } , children: block.pictures.map( ( each ) => this.picture( each.image , each.alt ) ) } );
		}
		if ( block.type === "text" ) {
			const node = Dom.el( "div" , { class: "post" } );
			if ( block.text.trim() === "" ) node.append( this.missing( "layout.no_text" ) );
			else Markdown.renderInto( node , block.text );
			return node;
		}
		if ( block.type === "tags" ) return this.drawTags();
		return this.drawPosts( block );
	},

	drawTags() {
		const counts = new Map();
		this.posts.forEach( ( post ) => post.tags.forEach( ( tag ) => {
			const key = tag.toLowerCase();
			counts.set( key , { tag: counts.has( key ) ? counts.get( key ).tag : tag , count: ( counts.has( key ) ? counts.get( key ).count : 0 ) + 1 } );
		} ) );
		const tags = Array.from( counts.values() ).sort( ( a , b ) => b.count - a.count || a.tag.localeCompare( b.tag ) ).slice( 0 , 20 );
		if ( tags.length === 0 ) return Dom.el( "div" , { children: [ this.missing( "layout.no_tags" ) ] } );
		return Dom.el( "div" , { children: [ this.tagList( tags.map( ( each ) => each.tag ) ) ] } );
	},

	tagList( tags ) {
		return Dom.el( "ul" , { class: "tags" , children: tags.map( ( tag ) => Dom.el( "li" , { children: [ Dom.el( "a" , { text: tag , attrs: { href: "#" , tabindex: "-1" } } ) ] } ) ) } );
	},

	drawPosts( block ) {
		const node = Dom.el( "div" , { class: "block-posts" , attrs: { "data-style": block.style } } );
		if ( this.posts.length === 0 ) node.append( this.missing( "layout.no_posts" ) );
		this.posts.slice( 0 , this.POSTS_SHOWN ).forEach( ( post ) => {
			const heading = Dom.el( "a" , { text: post.title || I18n.get( "posts.untitled" ) , attrs: { href: "#" , tabindex: "-1" } } );
			Markdown.formulasIn( heading );
			const when = new Date( post.published_at ).toLocaleDateString( undefined , { year: "numeric" , month: "long" , day: "numeric" } );
			const words = Dom.el( "div" , { class: "card-text" , children: [ Dom.el( "p" , { class: "meta" , text: when } ) , Dom.el( "h2" , { children: [ heading ] } ) , Dom.el( "p" , { text: post.excerpt } ) ] } );
			if ( post.tags.length > 0 ) words.append( this.tagList( post.tags ) );
			const card = Dom.el( "article" , { class: "card" , children: [ words ] } );
			if ( post.image && !this.gone.has( post.image ) ) {
				const thumb = Dom.el( "span" , { class: "thumb" , children: [ this.picture( post.image , "" ) ] } );
				// One that is gone, or not theirs: readers get no thumbnail either.
				thumb.firstChild.addEventListener( "error" , () => {
					this.gone.add( post.image );
					thumb.remove();
				} );
				card.prepend( thumb );
			}
			node.append( card );
		} );
		return node;
	},

	// -----------------------------------------------------------------------
	// dragging
	// -----------------------------------------------------------------------

	// Pointer events rather than the browser's own dragging, which a touch
	// screen does not have.
	startDrag( event , handle , id ) {
		if ( event.button !== 0 ) return;
		event.preventDefault();
		handle.focus( { preventScroll: true } );
		this.select( id );
		const from = { x: event.clientX , y: event.clientY };
		const block = this.find( id );
		let point = null;
		let target = null;
		let scroller = 0;
		const follow = () => {
			target = this.placeAt( point.x , point.y , this.ONLY[ block.type ] , id );
			this.mark( target , id );
		};
		// Near the top or bottom of the window, the page moves along.
		const scroll = () => {
			const edge = 80;
			const by = point.y < edge + 60 ? -12 : point.y > window.innerHeight - edge ? 12 : 0;
			if ( by !== 0 ) {
				window.scrollBy( { top: by , behavior: "instant" } );
				follow();
			}
			scroller = window.requestAnimationFrame( scroll );
		};
		const onMove = ( moved ) => {
			if ( !point && Math.hypot( moved.clientX - from.x , moved.clientY - from.y ) < 5 ) return;
			const starting = !point;
			point = { x: moved.clientX , y: moved.clientY };
			if ( starting ) {
				this.page.classList.add( "is-dragging" );
				scroller = window.requestAnimationFrame( scroll );
			}
			follow();
		};
		const stop = ( keep ) => {
			window.cancelAnimationFrame( scroller );
			[ [ "pointermove" , onMove ] , [ "pointerup" , onUp ] , [ "pointercancel" , onCancel ] ].forEach( ( [ name , listener ] ) => window.removeEventListener( name , listener ) );
			window.removeEventListener( "keydown" , onKey , true );
			this.page.classList.remove( "is-dragging" );
			this.mark( null );
			if ( keep && target ) this.move( id , target.area , target.place );
		};
		const onUp = () => stop( true );
		const onCancel = () => stop( false );
		const onKey = ( pressed ) => {
			if ( pressed.key !== "Escape" ) return;
			pressed.preventDefault();
			pressed.stopPropagation();
			stop( false );
		};
		window.addEventListener( "pointermove" , onMove );
		window.addEventListener( "pointerup" , onUp );
		window.addEventListener( "pointercancel" , onCancel );
		window.addEventListener( "keydown" , onKey , true );
	},

	// The area nearest a point, and the place in it, not counting the block
	// besides. only is the one area allowed, if there is just one.
	placeAt( x , y , only , besides ) {
		let best = null;
		Dom.all( "[data-area]" , this.page ).forEach( ( node ) => {
			if ( only && node.getAttribute( "data-area" ) !== only ) return;
			const box = node.getBoundingClientRect();
			const away = Math.hypot( Math.max( box.left - x , 0 , x - box.right ) , Math.max( box.top - y , 0 , y - box.bottom ) );
			if ( !best || away < best.away ) best = { node: node , away: away };
		} );
		if ( !best ) return null;
		const others = Dom.all( ":scope > [data-block]" , best.node ).filter( ( node ) => node.getAttribute( "data-block" ) !== besides );
		const next = others.findIndex( ( node ) => {
			const box = node.getBoundingClientRect();
			return y < box.top + box.height / 2;
		} );
		const place = next === -1 ? others.length : next;
		return { area: best.node.getAttribute( "data-area" ) , place: place , node: best.node , before: others[ place ] || null };
	},

	// The line where a dropped block would go.
	mark( target , id ) {
		Dom.all( ".drop-line" , this.page ).forEach( ( line ) => line.remove() );
		Dom.all( "[data-block]" , this.page ).forEach( ( node ) => node.classList.toggle( "is-moving" , Boolean( target ) && node.getAttribute( "data-block" ) === id ) );
		if ( target ) target.node.insertBefore( Dom.el( "div" , { class: "drop-line" } ) , target.before );
	},

	// Picture files dropped on the preview: into the block under them if it
	// takes pictures, else as new blocks there.
	watchDrops() {
		if ( this.viewOnly ) return;
		const carries = ( event ) => Array.from( event.dataTransfer.types ).includes( "Files" );
		this.host.addEventListener( "dragover" , ( event ) => {
			if ( !carries( event ) || !this.layout ) return;
			event.preventDefault();
			this.mark( this.placeAt( event.clientX , event.clientY ) );
		} );
		this.host.addEventListener( "dragleave" , () => this.mark( null ) );
		this.host.addEventListener( "drop" , async ( event ) => {
			if ( !carries( event ) || !this.layout ) return;
			event.preventDefault();
			this.mark( null );
			const under = event.composedPath().find( ( node ) => node.getAttribute && node.getAttribute( "data-block" ) );
			const id = under ? under.getAttribute( "data-block" ) : "";
			const target = this.placeAt( event.clientX , event.clientY );
			const ids = await this.upload( Array.from( event.dataTransfer.files ) );
			const block = this.find( id );
			if ( ids.length === 0 ) return;
			if ( block && "pictures" in block ) this.addPictures( id , ids );
			else if ( block && "image" in block ) this.set( id , "image" , ids[ 0 ] );
			else ids.forEach( ( image , index ) => this.add( "image" , target.area , { image: image } , target.place + index ) );
		} );
	},

	// -----------------------------------------------------------------------
	// pictures
	// -----------------------------------------------------------------------

	filesOn() {
		return App.currentUser.files_enabled !== false;
	},

	// Answers the ids of those that went up.
	async upload( files ) {
		if ( !this.filesOn() ) {
			App.showError( I18n.get( "write.images_off" ) );
			return [];
		}
		const ids = [];
		for ( const file of files ) {
			this.say( "uploading" );
			try {
				ids.push( await Files.upload( await Files.shrink( file ) ) );
			} catch ( error ) {
				App.showError( Dom.worded( error ) );
			}
		}
		Dom.show( Dom.get( "file-progress-box" ) , false );
		this.say( "" );
		return ids;
	},

	addPictures( id , images ) {
		this.change( I18n.get( "undo.layout_picture" ) , () => {
			const block = this.find( id );
			if ( block ) block.pictures = [ ...block.pictures , ...images.map( ( image ) => ( { image: image , alt: "" } ) ) ].slice( 0 , this.PICTURES_MAX );
		} );
	},

	set( id , name , value , options ) {
		this.change( I18n.get( "undo.layout_change" ) , () => {
			const block = this.find( id );
			if ( block ) block[ name ] = value;
		} , options );
	},

	// Upload, and choosing from what is there. use( ids ) gets the pictures.
	picker( use , many ) {
		if ( !this.filesOn() ) return Dom.el( "p" , { class: "form-text" , text: I18n.get( "write.images_off" ) } );
		const input = Dom.el( "input" , { attrs: { type: "file" , accept: "image/png,image/jpeg,image/gif,image/webp" , hidden: "" } } );
		input.multiple = Boolean( many );
		const upload = Dom.el( "button" , { class: "btn btn-sm btn-outline-secondary" , text: I18n.get( "layout.upload" ) , attrs: { type: "button" } } );
		upload.addEventListener( "click" , () => input.click() );
		input.addEventListener( "change" , () => Dom.busy( upload , async () => {
			const ids = await this.upload( Array.from( input.files ) );
			if ( ids.length > 0 ) use( ids );
		} ) );
		const shelf = Dom.el( "div" , { class: "layout-shelf mt-2" , attrs: { hidden: "" } } );
		const choose = Dom.el( "button" , {
			class: "btn btn-sm btn-outline-secondary",
			text: I18n.get( "layout.choose" ),
			attrs: { type: "button" , "aria-expanded": "false" },
			on: { click: async () => {
				if ( shelf.hidden ) await this.fillShelf( shelf , use );
				shelf.hidden = !shelf.hidden;
				choose.setAttribute( "aria-expanded" , String( !shelf.hidden ) );
			} },
		} );
		return Dom.el( "div" , { children: [ Dom.el( "div" , { class: "d-flex flex-wrap gap-2" , children: [ upload , choose , input ] } ) , shelf ] } );
	},

	async fillShelf( shelf , use , offset = 0 ) {
		let found;
		try {
			found = await Api.files( offset , { limit: 60 } );
		} catch ( error ) {
			App.showError( Dom.worded( error ) );
			return;
		}
		const pictures = found.files.filter( ( file ) => /^image\/(?:png|jpeg|gif|webp)$/.test( file.type ) ).map( ( file ) => {
			const image = Dom.el( "img" , { attrs: { src: "/media/" + encodeURIComponent( file.id ) , alt: file.name , loading: "lazy" } } );
			const button = Dom.el( "button" , { class: "layout-thumb" , attrs: { type: "button" , title: file.name } , children: [ image ] , on: { click: () => use( [ file.id ] ) } } );
			image.addEventListener( "error" , () => button.remove() );
			return button;
		} );
		if ( offset === 0 ) shelf.replaceChildren();
		shelf.append( ...pictures );
		const next = offset + found.files.length;
		if ( next < found.total && found.files.length > 0 ) {
			const more = Dom.el( "button" , { class: "btn btn-sm btn-link" , text: I18n.get( "layout.more" ) , attrs: { type: "button" } , on: { click: async () => {
				await this.fillShelf( shelf , use , next );
				more.remove();
			} } } );
			shelf.append( more );
		} else if ( shelf.childElementCount === 0 ) shelf.append( Dom.el( "p" , { class: "form-text m-0" , text: I18n.get( "layout.no_files" ) } ) );
	},

	// -----------------------------------------------------------------------
	// the settings beside the preview
	// -----------------------------------------------------------------------

	drawPanel() {
		if ( !this.layout ) return;
		const block = this.find( this.selected );
		Dom.show( Dom.get( "layout-block" ) , Boolean( block ) );
		if ( block ) {
			Dom.text( Dom.get( "layout-block-heading" ) , this.named( block.type ) );
			Dom.swap( Dom.get( "layout-block-fields" ) , ...this.blockFields( block ) , this.viewOnly ? null : this.moveButtons( block ) );
		}
		Dom.swap( Dom.get( "layout-add" ) , ...Object.keys( this.START ).filter( ( type ) => type !== "posts" ).map( ( type ) => {
			const button = Dom.el( "button" , {
				class: "btn btn-sm btn-outline-secondary",
				// The new block's settings open above this button, which is where to look.
				attrs: { type: "button" , "data-scroll": "free" },
				children: [ Dom.el( "i" , { class: "bi bi-" + this.ICONS[ type ] , attrs: { "aria-hidden": "true" } } ) , document.createTextNode( " " + this.named( type ) ) ],
				on: { click: () => {
					this.add( type , Dom.get( "layout-add-area" ).value );
					this.showSettings();
				} },
			} );
			button.disabled = !this.canAdd( type );
			return button;
		} ) );
		this.drawLook();
		if ( this.viewOnly ) Dom.all( "input, select, textarea" , Dom.get( "layout-settings" ) ).forEach( ( input ) => { input.disabled = true; } );
	},

	label( words , input , help ) {
		this.count = ( this.count || 0 ) + 1;
		input.id = "layout-field-" + this.count;
		const note = help ? Dom.el( "p" , { class: "form-text mb-0" , text: help , attrs: { id: input.id + "-help" } } ) : null;
		if ( note ) input.setAttribute( "aria-describedby" , note.id );
		const label = Dom.el( "label" , { class: input.type === "checkbox" ? "form-check-label" : "form-label" , text: words , attrs: { for: input.id } } );
		return Dom.el( "div" , { class: input.type === "checkbox" ? "form-check" : "" , children: [ ...( input.type === "checkbox" ? [ input , label ] : [ label , input ] ) , note ].filter( Boolean ) } );
	},

	// words is the key of the choices' names: layout.size_small.
	choice( label , value , values , words , use ) {
		const select = Dom.el( "select" , { class: "form-select" , children: values.map( ( each ) => Dom.el( "option" , { text: I18n.get( "layout." + words + "_" + ( each || "default" ) ) , attrs: { value: each } } ) ) } );
		select.value = String( value );
		select.addEventListener( "change" , () => use( select.value ) );
		return this.label( I18n.get( "layout." + label ) , select );
	},

	check( label , value , use ) {
		const input = Dom.el( "input" , { class: "form-check-input" , attrs: { type: "checkbox" } } );
		input.checked = value;
		input.addEventListener( "change" , () => use( input.checked ) );
		return this.label( I18n.get( "layout." + label ) , input );
	},

	words( block , name , most , options = {} ) {
		const input = Dom.el( options.rows ? "textarea" : "input" , { class: "form-control" , attrs: options.rows ? { rows: options.rows } : { type: "text" } } );
		input.maxLength = most;
		input.value = block[ name ];
		input.addEventListener( "input" , () => this.set( block.id , name , input.value , { merge: "layout-" + block.id + name , panel: false } ) );
		return this.label( I18n.get( "layout." + name ) , input , options.help );
	},

	// Kept back until it is whole: half an address is not one.
	address( block ) {
		const input = Dom.el( "input" , { class: "form-control" , attrs: { type: "url" , placeholder: "https://" } } );
		input.maxLength = 1000;
		input.value = block.link;
		input.addEventListener( "change" , () => {
			const value = input.value.trim();
			if ( value !== "" && !( /^https?:\/\/[^\s/]+\S*$/i.test( value ) && URL.canParse( value ) ) ) {
				Dom.fieldError( input , I18n.get( "layout.link_bad" ) );
				return;
			}
			this.set( block.id , "link" , value , { panel: false } );
		} );
		return this.label( I18n.get( "layout.link" ) , input );
	},

	onePicture( current , use ) {
		const children = [];
		if ( current ) {
			const remove = Dom.el( "button" , { class: "btn btn-sm btn-outline-danger" , text: I18n.get( "layout.picture_remove" ) , attrs: { type: "button" , "data-write": "" } , on: { click: () => use( "" ) } } );
			children.push( Dom.el( "div" , { class: "d-flex align-items-center gap-2 mb-2" , children: [ Dom.el( "img" , { class: "layout-chosen" , attrs: { src: "/media/" + encodeURIComponent( current ) , alt: "" } } ) , remove ] } ) );
		}
		if ( !this.viewOnly ) children.push( this.picker( ( ids ) => use( ids[ 0 ] ) ) );
		return Dom.el( "div" , { children: children } );
	},

	blockFields( block ) {
		const set = ( name ) => ( value ) => this.set( block.id , name , value );
		const alt = () => this.words( block , "alt" , 300 , { help: I18n.get( "write.alt_help" ) } );
		const sizes = [ "small" , "medium" , "large" ];
		switch ( block.type ) {
			case "banner": return [
				this.onePicture( block.image , set( "image" ) ) , alt() ,
				this.choice( "height" , block.size , sizes , "size" , set( "size" ) ) ,
				this.choice( "focus" , block.focus , [ "top" , "center" , "bottom" ] , "focus" , set( "focus" ) ) ,
				this.check( "wide" , block.wide , set( "wide" ) ) , this.check( "show_title" , block.show_title , set( "show_title" ) ) ];
			case "title": return [
				Dom.el( "p" , { class: "mb-0 text-body-secondary" , text: I18n.get( "layout.title_help" ) } ) ,
				Dom.el( "div" , { children: [ Dom.el( "p" , { class: "form-label" , text: I18n.get( "layout.portrait" ) } ) , this.onePicture( block.image , set( "image" ) ) ] } ) ,
				block.image ? alt() : null ,
				this.choice( "align" , block.align , [ "left" , "center" ] , "align" , set( "align" ) ) ,
				this.check( "show_description" , block.show_description , set( "show_description" ) ) ];
			case "image": return [
				this.onePicture( block.image , set( "image" ) ) , alt() , this.words( block , "caption" , 500 ) , this.address( block ) ,
				this.choice( "width" , block.size , sizes , "size" , set( "size" ) ) ];
			case "gallery": return [ this.galleryFields( block ) , this.choice( "columns" , block.columns , [ 2 , 3 , 4 ] , "columns" , ( value ) => this.set( block.id , "columns" , Number( value ) ) ) ];
			case "text": return [ this.words( block , "text" , 10000 , { rows: 10 , help: I18n.get( "layout.text_help" ) } ) ];
			case "posts": return [ this.choice( "style" , block.style , [ "list" , "grid" , "large" ] , "style" , set( "style" ) ) ];
			default: return [ Dom.el( "p" , { class: "mb-0 text-body-secondary" , text: I18n.get( "layout.tags_help" ) } ) ];
		}
	},

	galleryFields( block ) {
		const act = ( icon , words , make , off ) => {
			const button = Dom.el( "button" , { class: "btn btn-sm btn-outline-secondary" , attrs: { type: "button" , "aria-label": I18n.get( words ) , title: I18n.get( words ) , "data-write": "" } , children: [ Dom.el( "i" , { class: "bi bi-" + icon , attrs: { "aria-hidden": "true" } } ) ] , on: { click: () => this.change( I18n.get( "undo.layout_picture" ) , () => make( this.find( block.id ).pictures ) ) } } );
			button.disabled = off;
			return button;
		};
		const swap = ( list , a , b ) => { [ list[ a ] , list[ b ] ] = [ list[ b ] , list[ a ] ]; };
		const rows = block.pictures.map( ( each , at ) => {
			const alt = Dom.el( "input" , { class: "form-control form-control-sm" , attrs: { type: "text" , maxlength: "300" , "aria-label": I18n.get( "layout.alt" ) , placeholder: I18n.get( "layout.alt" ) } } );
			alt.value = each.alt;
			alt.addEventListener( "input" , () => this.change( I18n.get( "undo.layout_change" ) , () => { this.find( block.id ).pictures[ at ].alt = alt.value; } , { merge: "layout-" + block.id + at , panel: false } ) );
			return Dom.el( "li" , { class: "d-flex align-items-center gap-1" , children: [
				Dom.el( "img" , { class: "layout-chosen" , attrs: { src: "/media/" + encodeURIComponent( each.image ) , alt: "" } } ) , alt ,
				act( "arrow-up" , "layout.move_up" , ( list ) => swap( list , at , at - 1 ) , at === 0 ) ,
				act( "arrow-down" , "layout.move_down" , ( list ) => swap( list , at , at + 1 ) , at === block.pictures.length - 1 ) ,
				act( "x-lg" , "layout.picture_remove" , ( list ) => list.splice( at , 1 ) , false ) ] } );
		} );
		return Dom.el( "div" , { children: [
			rows.length > 0 ? Dom.el( "ul" , { class: "list-unstyled vstack gap-2 mb-2" , children: rows } ) : null ,
			this.viewOnly || block.pictures.length >= this.PICTURES_MAX ? null : this.picker( ( ids ) => this.addPictures( block.id , ids ) , true ) ].filter( Boolean ) } );
	},

	moveButtons( block ) {
		const near = this.inArea( block.area );
		const at = near.indexOf( block );
		const button = ( words , run , off , kind = "secondary" ) => {
			const made = Dom.el( "button" , { class: "btn btn-sm btn-outline-" + kind , text: I18n.get( words ) , attrs: { type: "button" } , on: { click: run } } );
			made.disabled = off;
			return made;
		};
		const row = Dom.el( "div" , { class: "d-flex flex-wrap gap-2" , children: [
			button( "layout.move_up" , () => this.step( block.id , -1 ) , at === 0 ) ,
			button( "layout.move_down" , () => this.step( block.id , 1 ) , at === near.length - 1 ) ] } );
		// The one block that has to be there.
		if ( block.type !== "posts" ) row.append( button( "layout.remove" , () => this.remove( block.id ) , false , "danger" ) );
		const parts = [ row ];
		if ( !this.ONLY[ block.type ] ) parts.unshift( this.choice( "area" , block.area , this.AREAS , "area" , ( area ) => this.move( block.id , area , this.inArea( area ).length ) ) );
		return Dom.el( "div" , { class: "vstack gap-3 border-top pt-3" , children: parts } );
	},

	color( label , name , start ) {
		const value = this.layout.look[ name ];
		const input = Dom.el( "input" , { class: "form-control form-control-color" , attrs: { type: "color" } } );
		input.value = value || start;
		const set = ( next , options ) => this.change( I18n.get( "undo.layout_look" ) , () => { this.layout.look[ name ] = next; } , options );
		const clear = Dom.el( "button" , { class: "btn btn-sm btn-link" , text: I18n.get( "layout.color_clear" ) , attrs: { type: "button" , "data-write": "" } , on: { click: () => set( "" ) } } );
		clear.hidden = value === "";
		input.addEventListener( "input" , () => {
			set( input.value , { merge: "layout-" + name , panel: false } );
			clear.hidden = false;
		} );
		const field = this.label( I18n.get( "layout." + label ) , input );
		const row = Dom.el( "div" , { class: "d-flex align-items-center gap-2" } );
		input.replaceWith( row );
		row.append( input , clear );
		return field;
	},

	drawLook() {
		const { look } = this.layout;
		const label = I18n.get( "undo.layout_look" );
		Dom.swap( Dom.get( "layout-look" ) ,
			this.color( "accent" , "accent" , ( typeof Brand !== "undefined" && Brand.accent ) || "#7a3b52" ) ,
			this.color( "background" , "background" , "#fcfbf9" ) ,
			Dom.el( "div" , { children: [ Dom.el( "p" , { class: "form-label" , text: I18n.get( "layout.backdrop" ) } ) , this.onePicture( look.backdrop , ( image ) => this.change( label , () => { this.layout.look.backdrop = image; } ) ) ] } ) ,
			this.choice( "font" , look.font , [ "" , "serif" , "sans" , "rounded" , "mono" ] , "font" , ( font ) => this.change( label , () => { this.layout.look.font = font; } ) ) ,
			this.choice( "side" , this.layout.side , [ "right" , "left" ] , "side" , ( side ) => this.change( label , () => { this.layout.side = side; } ) ) ,
			this.choice( "post_pages" , this.layout.post_pages , [ "look" , "whole" ] , "post_pages" , ( pages ) => this.change( label , () => { this.layout.post_pages = pages; } ) ) );
	},
};
