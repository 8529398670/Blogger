// The Write screen: one post, its editor (editor.js) and who may read it.
//
// /write is a new post and /write/<id> one that exists. A new one is made on
// the server when the first thing is written in it, so opening the screen and
// leaving again leaves nothing behind.
//
// Typing saves by itself to the working copy, which readers do not see until
// Publish. Every call goes through one queue and carries the revision the last
// answer gave, so a change made in another tab is noticed, never overwritten.
const Write = {
	post: null,
	dirty: false,
	conflict: false,
	loading: false,
	timer: null,
	queue: Promise.resolve(),
	pauseMs: 1200,
	retryMs: 5000,
	// The biggest side of a picture as readers get it.
	imageSide: 2400,

	init() {
		Dom.show( Dom.get( "write-panel" ) , true );
		const viewOnly = document.documentElement.hasAttribute( "data-view-only" );
		const root = Dom.get( "write-editor" );
		root.setAttribute( "contenteditable" , String( !viewOnly ) );
		[ "write-title" , "write-tags" , "write-source" ].forEach( ( id ) => { Dom.get( id ).readOnly = viewOnly; } );
		Editor.init( root , Dom.get( "write-source" ) , {
			onChange: () => this.touched(),
			onImages: ( files ) => this.addImages( files ),
			onFormula: ( element , display ) => this.openFormula( element , display , "" ),
			onImage: ( element ) => this.editImage( element ),
			onLink: () => this.editLink(),
			onState: ( state ) => this.paintToolbar( state ),
		} );
		Dom.get( "write-title" ).addEventListener( "input" , ( event ) => {
			// A title is one line, whatever was pasted.
			if ( event.target.value.includes( "\n" ) ) event.target.value = event.target.value.replace( /\s*\n\s*/g , " " );
			this.fitTitle();
			this.touched();
		} );
		Dom.get( "write-title" ).addEventListener( "keydown" , ( event ) => {
			if ( event.key !== "Enter" || event.isComposing ) return;
			event.preventDefault();
			if ( Editor.raw ) Dom.get( "write-source" ).focus();
			else {
				root.focus();
				Editor.caretIn( root.firstElementChild );
			}
		} );
		Dom.get( "write-tags" ).addEventListener( "input" , () => this.touched() );
		this.initToolbar();
		this.initFormula();

		Dom.onPress( Dom.get( "write-publish" ) , () => this.publish() );
		Dom.onPress( Dom.get( "write-schedule" ) , () => this.schedule() );
		Dom.onPress( Dom.get( "write-now" ) , () => this.publish( { now: true } ) );
		Dom.onPress( Dom.get( "write-unpublish" ) , () => this.act( ( post ) => Api.postAction( post.id , "unpublish" ) , this.post.scheduled ? "write.unscheduled" : "write.unpublished" ) );
		Dom.get( "write-sign" ).addEventListener( "change" , ( event ) => {
			this.post.sign = event.target.checked;
			this.touched();
		} );
		Dom.get( "write-views" ).addEventListener( "change" , ( event ) => this.chooseViews( event.target.value ) );
		Timing.init();
		Dom.onPress( Dom.get( "write-revert" ) , () => this.revert() );
		Dom.onPress( Dom.get( "write-delete" ) , () => this.remove() );
		Dom.onPress( Dom.get( "write-copy" ) , () => Dom.copy( Dom.get( "write-url" ) ) );
		Dom.onPress( Dom.get( "write-link-change" ) , () => this.changeLink() );
		Dom.onPress( Dom.get( "write-theirs" ) , () => this.open( this.post.id , true ) );
		Dom.onPress( Dom.get( "write-mine" ) , () => this.keepMine() );
		Dom.all( "input[name=write-visibility]" ).forEach( ( input ) => {
			input.addEventListener( "change" , () => this.chooseVisibility( input.value ) );
		} );

		window.addEventListener( "nav" , ( event ) => {
			if ( event.detail.screen === "write" ) this.open( this.idInPath() );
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

	idInPath() {
		const found = /^\/write\/([\w-]+)\/?$/.exec( window.location.pathname );
		return found ? found[ 1 ] : "";
	},

	// -----------------------------------------------------------------------
	// opening
	// -----------------------------------------------------------------------

	async open( id , again ) {
		if ( this.post && this.post.id === id && !again ) return;
		if ( !again ) await this.flush();
		// Unsaved words stay on screen rather than be replaced.
		if ( this.dirty && !again && this.post && this.post.id !== "" ) {
			window.history.replaceState( null , "" , "/write/" + this.post.id );
			return;
		}
		const turn = this.turn = ( this.turn || 0 ) + 1;
		let post = { id: "" , title: "" , body: "" , tags: [] , visibility: "public" , published: false , changed: false , link: "" , url: "" , revision: 0 , scheduled: false , opens_at: null , change_to: "" , change_at: null , change_after: null , delete_at: null , delete_after: null , sign: true , signed: false , views: 0 , show_views: "" };
		if ( id !== "" ) {
			try {
				post = await Api.getPost( id );
			} catch ( error ) {
				if ( turn !== this.turn ) return;
				App.showError( error.status === 404 ? I18n.get( "write.gone" ) : error.message );
				Nav.show( "posts" );
				return;
			}
			if ( turn !== this.turn ) return;
		}
		this.loading = true;
		this.dirty = false;
		this.conflict = false;
		window.clearTimeout( this.timer );
		Dom.get( "write-title" ).value = post.title;
		Dom.get( "write-tags" ).value = post.tags.join( ", " );
		Editor.load( post.body );
		this.loading = false;
		this.adopt( post );
		this.say( "" );
		this.fitTitle();
		if ( id === "" && !again ) Dom.get( "write-title" ).focus( { preventScroll: true } );
	},

	// What the server answered: everything but the text, which may be ahead.
	adopt( post ) {
		const { body , ...rest } = post;
		// Ticked since that answer was asked for.
		if ( this.dirty && this.post && this.post.id === rest.id ) rest.sign = this.post.sign;
		this.post = rest;
		Posts.stale = true;
		const badges = Posts.badges( rest );
		Dom.get( "write-badges" ).replaceChildren( ...badges );
		Dom.text( Dom.get( "write-publish-label" ) , I18n.get( rest.published ? "write.update" : "write.publish" ) );
		Dom.get( "write-publish" ).disabled = rest.published && !rest.changed && !this.dirty && !( Pgp.ready() && rest.sign !== rest.signed );
		Dom.all( "input[name=write-visibility]" ).forEach( ( input ) => { input.checked = input.value === rest.visibility; } );
		const open = rest.url !== "";
		Dom.show( Dom.get( "write-view" ) , open );
		if ( open ) Dom.get( "write-view" ).setAttribute( "href" , rest.url );
		Dom.show( Dom.get( "write-link-box" ) , rest.visibility !== "private" && rest.id !== "" );
		Dom.show( Dom.get( "write-url-box" ) , open );
		Dom.text( Dom.get( "write-url" ) , rest.url );
		Dom.text( Dom.get( "write-link-help" ) , open ? "" : rest.published && !rest.scheduled ? I18n.get( "blog.no_site" ) : rest.link !== "" ? I18n.get( "write.link_ready" ).replace( "{link}" , () => rest.link ) : I18n.get( rest.visibility === "unlisted" ? "write.link_random" : "write.link_title" ) );
		Dom.show( Dom.get( "write-link-help" ) , !open );
		Dom.show( Dom.get( "write-unpublish" ) , rest.published );
		Dom.text( Dom.get( "write-unpublish" ) , I18n.get( rest.scheduled ? "write.unschedule" : "write.unpublish" ) );
		Dom.show( Dom.get( "write-schedule" ) , ( !rest.published || rest.scheduled ) && rest.visibility !== "private" );
		Dom.text( Dom.get( "write-schedule" ) , I18n.get( rest.scheduled ? "write.reschedule" : "write.schedule" ) );
		Dom.show( Dom.get( "write-now" ) , rest.scheduled );
		Dom.show( Dom.get( "write-views-box" ) , rest.visibility !== "private" && rest.id !== "" );
		Dom.get( "write-views" ).value = rest.show_views;
		Dom.text( Dom.get( "write-views-help" ) , I18n.get( "write.views_so_far" ).replace( "{count}" , rest.views.toLocaleString() ) );
		this.paintSign();
		Timing.paint( rest );
		this.watch( rest );
		Dom.show( Dom.get( "write-revert" ) , rest.published && rest.changed );
		Dom.show( Dom.get( "write-delete" ) , rest.id !== "" );
		Dom.show( Dom.get( "write-conflict" ) , this.conflict );
		document.title = I18n.get( "nav.page_title" ).replace( "{screen}" , () => rest.title || I18n.get( rest.id ? "posts.untitled" : "write.new" ) ).replace( "{app}" , I18n.get( "app.title" ) );
	},

	paintSign() {
		if ( !this.post ) return;
		Dom.show( Dom.get( "write-sign-box" ) , Pgp.ready() );
		Dom.get( "write-sign" ).checked = this.post.sign;
	},

	// Looks again just after something was due to happen to the open post: the
	// server does it by itself, within half a minute.
	watch( post ) {
		window.clearTimeout( this.watching );
		const due = [ post.scheduled ? post.opens_at : null , post.change_at , post.delete_at ].filter( Boolean ).map( ( at ) => new Date( at ).getTime() );
		if ( post.id === "" || due.length === 0 ) return;
		const wait = Math.max( Math.min( ...due ) - Date.now() , 0 ) + 35000;
		// A longer wait than a timer can hold is not one a page stays open for.
		if ( wait > 0x7fffffff ) return;
		this.watching = window.setTimeout( () => this.inTurn( async () => {
			if ( !this.post || this.post.id !== post.id ) return;
			try {
				const found = await Api.getPost( post.id );
				if ( this.post && this.post.id === post.id && !this.conflict && found.revision === this.post.revision ) this.adopt( found );
			} catch ( error ) {
				if ( error.status !== 404 || Nav.current() !== "write" ) return;
				this.dirty = false;
				this.post = null;
				App.showError( I18n.get( "write.gone" ) );
				Nav.show( "posts" );
			}
		} ) , wait );
	},

	fitTitle() {
		const title = Dom.get( "write-title" );
		title.style.height = "auto";
		title.style.height = title.scrollHeight + "px";
	},

	// -----------------------------------------------------------------------
	// saving
	// -----------------------------------------------------------------------

	say( key ) {
		Dom.text( Dom.get( "write-status" ) , key ? I18n.get( "write." + key ) : "" );
	},

	touched() {
		if ( this.loading || !this.post ) return;
		this.dirty = true;
		Dom.get( "write-publish" ).disabled = false;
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

	values() {
		return {
			title: Dom.get( "write-title" ).value.replace( /\s+/g , " " ).trim(),
			body: Editor.markdown(),
			tags: Dom.get( "write-tags" ).value.split( "," ).map( ( tag ) => tag.trim() ).filter( Boolean ),
			sign: this.post.sign,
		};
	},

	// Never throws: what went wrong is on the status line, and it tries again.
	async save() {
		if ( !this.dirty || this.conflict ) return;
		const post = this.post;
		const values = this.values();
		if ( post.id === "" && values.title === "" && values.body === "" && values.tags.length === 0 ) {
			this.dirty = false;
			this.say( "" );
			return;
		}
		this.dirty = false;
		this.say( "saving" );
		try {
			const saved = post.id === ""
				? await Api.createPost( { ...values , visibility: post.visibility } )
				: await Api.savePost( post.id , { ...values , revision: post.revision } );
			if ( post.id === "" && this.idInPath() === "" && Nav.current() === "write" ) window.history.replaceState( null , "" , "/write/" + saved.id );
			this.adopt( saved );
			this.say( this.dirty ? "unsaved" : "saved" );
		} catch ( error ) {
			this.dirty = true;
			if ( error.status === 409 && error.payload && error.payload.revision !== undefined ) {
				this.conflict = true;
				this.theirs = error.payload.revision;
				Dom.show( Dom.get( "write-conflict" ) , true );
				this.say( "failed" );
				return;
			}
			this.say( "failed" );
			// Refused for what is in it: trying the same again would not help.
			if ( error.status >= 400 && error.status < 500 && error.status !== 429 ) {
				App.showError( Dom.worded( error ) );
				return;
			}
			this.timer = window.setTimeout( () => this.flush() , this.retryMs );
		}
	},

	// Saves what is pending, then does one thing to the post. words is said once
	// it worked.
	async act( work , words ) {
		try {
			await this.inTurn( async () => {
				await this.save();
				if ( this.conflict ) throw new Error( I18n.get( "write.conflict" ) );
				if ( this.dirty ) throw new Error( I18n.get( "write.not_saved" ) );
				if ( this.post.id === "" ) throw new Error( I18n.get( "write.empty" ) );
				const answer = await work( this.post );
				if ( answer && answer.id ) this.adopt( answer );
				return answer;
			} );
		} catch ( error ) {
			App.showError( Dom.worded( error ) );
			if ( this.post ) this.adopt( this.post );
			return false;
		}
		if ( words ) Dom.toast( I18n.get( words ) , "ok" );
		return true;
	},

	// extra is opens_at or now. Signing asks for the passphrase first, so that
	// a change of mind leaves everything as it was.
	async publish( extra = {} ) {
		const { published , scheduled , visibility } = this.post;
		const sign = Pgp.ready() && this.post.sign;
		if ( sign && !await Pgp.unlock() ) return false;
		const words = extra.opens_at ? "write.scheduled"
			: published && !extra.now ? "write.updated"
				: visibility === "private" ? "write.published_private" : "write.published";
		return this.act( async ( post ) => {
			const body = { revision: post.revision , ...extra };
			if ( sign ) {
				const asked = await Api.signingText( post.id );
				if ( asked.revision !== post.revision ) throw new Error( I18n.get( "write.conflict" ) );
				Object.assign( body , await Pgp.sign( asked.text ) );
			}
			return Api.postAction( post.id , "publish" , body );
		} , words );
	},

	async schedule() {
		const start = this.post.scheduled ? new Date( this.post.opens_at ) : new Date( Math.ceil( ( Date.now() + 60000 ) / 3600000 ) * 3600000 );
		let at = null;
		await Dom.form( {
			title: I18n.get( "write.schedule_heading" ),
			submit: I18n.get( "write.schedule" ),
			fields: [ { name: "at" , type: "datetime-local" , required: true , label: I18n.get( "write.schedule_label" ) , value: Timing.toInput( start ) , help: Timing.zone() + " " + I18n.get( "write.schedule_help" ) } ],
			save: async ( values ) => { at = Timing.fromInput( values.at ); },
		} );
		if ( at ) await this.publish( { opens_at: at } );
	},

	keepMine() {
		this.post.revision = this.theirs;
		this.conflict = false;
		Dom.show( Dom.get( "write-conflict" ) , false );
		return this.flush();
	},

	async revert() {
		if ( !await Dom.confirm( I18n.get( "write.revert_confirm" ) ) ) return;
		let text = null;
		const done = await this.act( async ( post ) => {
			text = await Api.postAction( post.id , "revert" , { revision: post.revision } );
			return text;
		} , "write.reverted" );
		if ( done ) await this.open( text.id , true );
	},

	async remove() {
		const id = this.post.id;
		// What is still being typed goes with it, so a restore brings it all back.
		if ( !await this.act( ( post ) => Api.deletePost( post.id ) ) ) return;
		this.post = null;
		this.dirty = false;
		Nav.show( "posts" );
		Undo.record( {
			label: I18n.get( "undo.deleted_post" ),
			toast: true,
			screen: "posts",
			undo: async () => { await Api.restorePost( id ); await Posts.refresh(); },
			redo: async () => { await Api.deletePost( id ); await Posts.refresh(); },
		} );
	},

	// -----------------------------------------------------------------------
	// who may read it, and where
	// -----------------------------------------------------------------------

	// On the post it was done to, whatever is open when it is undone.
	async setOn( id , action , body ) {
		const send = () => Api.postAction( id , action , body );
		if ( !this.post || this.post.id !== id ) {
			await send();
			await Posts.refresh();
			return;
		}
		await this.inTurn( async () => {
			await this.save();
			this.adopt( await send() );
		} );
	},

	async chooseVisibility( next ) {
		const before = this.post.visibility;
		if ( next === before ) return;
		if ( this.post.id === "" ) {
			// Not on the server yet: it is sent along when it is made.
			this.adopt( { ...this.post , visibility: next } );
			return;
		}
		const id = this.post.id;
		if ( !await this.act( () => Api.postAction( id , "visibility" , { visibility: next } ) ) ) return;
		Undo.record( {
			label: I18n.get( "undo.visibility" ),
			toast: true,
			screen: null,
			undo: () => this.setOn( id , "visibility" , { visibility: before } ),
			redo: () => this.setOn( id , "visibility" , { visibility: next } ),
		} );
	},

	async chooseViews( next ) {
		const { id , show_views: before } = this.post;
		if ( next === before || !await this.act( () => Api.postAction( id , "views" , { show_views: next } ) , "ui.saved" ) ) return;
		Undo.record( {
			label: I18n.get( "undo.show_views" ),
			screen: null,
			undo: () => this.setOn( id , "views" , { show_views: before } ),
			redo: () => this.setOn( id , "views" , { show_views: next } ),
		} );
	},

	async changeLink() {
		const { id , link , link_chosen: chosen } = this.post;
		await Dom.form( {
			title: I18n.get( "write.link_heading" ),
			fields: [ { name: "link" , label: I18n.get( "write.link_label" ) , value: link , maxLength: 120 , help: I18n.get( "write.link_rule" ) } ],
			save: async ( values ) => {
				const next = values.link.trim();
				if ( next === link ) return;
				await this.setOn( id , "link" , { link: next } );
				Undo.record( {
					label: I18n.get( "undo.link" ),
					screen: null,
					undo: () => this.setOn( id , "link" , { link: chosen ? link : "" } ),
					redo: () => this.setOn( id , "link" , { link: next } ),
				} );
			},
		} );
	},

	// -----------------------------------------------------------------------
	// the toolbar
	// -----------------------------------------------------------------------

	ACTIONS: {
		undo: () => Editor.undo(),
		redo: () => Editor.redo(),
		strong: () => Editor.mark( "strong" ),
		em: () => Editor.mark( "em" ),
		del: () => Editor.mark( "del" ),
		code: () => Editor.mark( "code" ),
		ul: () => Editor.toggleList( "ul" ),
		ol: () => Editor.toggleList( "ol" ),
		task: () => Editor.toggleList( "task" ),
		quote: () => Editor.toggleQuote(),
		pre: () => Editor.toggleCode(),
		rule: () => Editor.insertRule(),
		link: () => Write.editLink(),
		image: () => Write.pickImage(),
		formula: () => Write.openFormula( null , false , "" ),
		chemistry: () => Write.openFormula( null , false , "\\ce{}" ),
		grid: () => Editor.insertTable( I18n.get( "write.table_heading" ) ),
	},

	initToolbar() {
		const bar = Dom.get( "write-toolbar" );
		// Pressing a button must not take the selection out of the text.
		bar.addEventListener( "mousedown" , ( event ) => {
			if ( event.target.closest( "button" ) ) event.preventDefault();
		} );
		Dom.all( "[data-action]" , bar ).forEach( ( button ) => {
			button.addEventListener( "click" , () => {
				if ( !Editor.range() ) Editor.back();
				const name = button.getAttribute( "data-action" );
				if ( name.startsWith( "table-" ) ) Editor.table( name.slice( 6 ) );
				else this.ACTIONS[ name ]();
			} );
		} );
		const style = Dom.get( "write-style" );
		style.addEventListener( "mousedown" , () => Editor.keep() );
		style.addEventListener( "focus" , () => { if ( Editor.range() ) Editor.keep(); } );
		style.addEventListener( "change" , () => {
			Editor.back();
			Editor.setBlock( style.value );
		} );
		Dom.get( "write-image-input" ).addEventListener( "change" , ( event ) => {
			const files = Array.from( event.target.files );
			event.target.value = "";
			this.addImages( files );
		} );
		Dom.all( "input[name=write-mode]" ).forEach( ( input ) => input.addEventListener( "change" , () => {
			const raw = input.value === "markdown";
			Editor.setRaw( raw );
			Dom.show( Dom.get( "write-tools" ) , !raw );
			Dom.show( Dom.get( "write-table-tools" ) , false );
		} ) );
	},

	paintToolbar( state ) {
		const pressed = {
			strong: state.strong , em: state.em , del: state.del , code: state.code , link: state.link , quote: state.quote , pre: state.block === "pre",
			ul: state.list === "ul" , ol: state.list === "ol" , task: state.list === "task",
		};
		Object.entries( pressed ).forEach( ( [ name , on ] ) => {
			const button = document.querySelector( "#write-toolbar [data-action=" + name + "]" );
			if ( !button ) return;
			button.classList.toggle( "active" , on );
			button.setAttribute( "aria-pressed" , String( on ) );
		} );
		Dom.all( "#write-toolbar [data-action=undo], #write-toolbar [data-action=redo]" ).forEach( ( button ) => { button.disabled = !state[ button.getAttribute( "data-action" ) ]; } );
		const style = Dom.get( "write-style" );
		if ( document.activeElement !== style ) style.value = /^h[1-6]$/.test( state.block ) ? ( Number( state.block[ 1 ] ) > 4 ? "h4" : state.block ) : "p";
		Dom.show( Dom.get( "write-table-tools" ) , state.table && !Editor.raw );
	},

	async editLink() {
		const here = Editor.linkHere();
		Editor.keep();
		let made = null;
		await Dom.form( {
			title: I18n.get( here.link ? "write.link_edit" : "write.link_add" ),
			fields: [
				{ name: "url" , label: I18n.get( "write.url_label" ) , value: here.url , placeholder: "https://" , help: here.link ? I18n.get( "write.url_help" ) : "" },
				{ name: "text" , label: I18n.get( "write.text_label" ) , value: here.text },
			],
			save: async ( values ) => {
				let url = values.url.trim();
				if ( /^[^\s@/:]+@[^\s@/]+\.\w+$/.test( url ) ) url = "mailto:" + url;
				else if ( url !== "" && !/^(?:[a-z][a-z\d+.-]*:|[/#])/i.test( url ) ) url = "https://" + url;
				if ( url !== "" && Markdown.safeUrl( url ) === null ) throw new Error( I18n.get( "write.url_bad" ) );
				made = { url: url.replace( /\s/g , "%20" ) , text: values.text.trim() };
			},
		} );
		if ( made ) Editor.putLink( here , made.url , made.text );
		else Editor.back();
	},

	// -----------------------------------------------------------------------
	// formulas
	// -----------------------------------------------------------------------

	initFormula() {
		const input = Dom.get( "formula-source" );
		const modal = Dom.get( "formula-modal" );
		input.addEventListener( "input" , () => this.previewFormula() );
		Dom.get( "formula-display" ).addEventListener( "change" , () => this.previewFormula() );
		input.addEventListener( "keydown" , ( event ) => {
			if ( event.key !== "Enter" || !( event.metaKey || event.ctrlKey ) ) return;
			event.preventDefault();
			Dom.get( "formula-form" ).requestSubmit();
		} );
		// Each piece goes in at the caret, which lands in its first empty braces.
		Dom.all( "[data-piece]" , modal ).forEach( ( button ) => {
			Markdown.formulasIn( button );
			button.addEventListener( "click" , () => {
				const piece = button.getAttribute( "data-piece" );
				const at = input.selectionStart;
				input.setRangeText( piece , at , input.selectionEnd , "end" );
				const gap = piece.indexOf( "{}" );
				if ( gap !== -1 ) input.setSelectionRange( at + gap + 1 , at + gap + 1 );
				input.focus();
				this.previewFormula();
			} );
		} );
		Dom.get( "formula-form" ).addEventListener( "submit" , ( event ) => {
			event.preventDefault();
			this.formula.source = input.value;
			bootstrap.Modal.getOrCreateInstance( modal ).hide();
		} );
		Dom.get( "formula-remove" ).addEventListener( "click" , () => {
			this.formula.source = "";
			bootstrap.Modal.getOrCreateInstance( modal ).hide();
		} );
		modal.addEventListener( "shown.bs.modal" , () => {
			input.focus();
			const gap = input.value.indexOf( "{}" );
			if ( gap !== -1 ) input.setSelectionRange( gap + 1 , gap + 1 );
		} );
		modal.addEventListener( "hidden.bs.modal" , () => {
			const { element , source } = this.formula;
			if ( source === null ) Editor.back();
			else Editor.putFormula( element , source === "\\ce{}" ? "" : source , Dom.get( "formula-display" ).checked );
		} );
	},

	openFormula( element , display , start ) {
		if ( document.documentElement.hasAttribute( "data-view-only" ) ) return;
		Editor.keep();
		this.formula = { element , source: null };
		Dom.get( "formula-source" ).value = element ? element.getAttribute( "data-math" ) : start;
		Dom.get( "formula-display" ).checked = display;
		Dom.show( Dom.get( "formula-remove" ) , Boolean( element ) );
		this.previewFormula();
		bootstrap.Modal.getOrCreateInstance( Dom.get( "formula-modal" ) ).show();
	},

	previewFormula() {
		const source = Dom.get( "formula-source" ).value.trim();
		const made = source === "" ? document.createTextNode( I18n.get( "write.formula_empty" ) ) : Markdown.typeset( Markdown.math( source , Dom.get( "formula-display" ).checked ? "display" : "inline" ) );
		Dom.get( "formula-preview" ).replaceChildren( made );
	},

	// -----------------------------------------------------------------------
	// pictures
	// -----------------------------------------------------------------------

	pickImage() {
		Editor.keep();
		Dom.get( "write-image-input" ).click();
	},

	async addImages( files ) {
		if ( App.currentUser.files_enabled === false ) {
			App.showError( I18n.get( "write.images_off" ) );
			return;
		}
		if ( Editor.range() ) Editor.keep();
		for ( const file of files ) {
			this.say( "uploading" );
			try {
				const id = await Files.upload( await this.shrink( file ) );
				Editor.back();
				Editor.insertImage( "/media/" + id , "" );
				Editor.keep();
			} catch ( error ) {
				App.showError( Dom.worded( error ) );
				this.say( this.dirty ? "unsaved" : "" );
			}
		}
		Dom.show( Dom.get( "file-progress-box" ) , false );
		Editor.kept = null;
	},

	// A photo is drawn again before it goes up: at a size a page needs, and
	// without what a phone writes into it, such as where it was taken.
	async shrink( file ) {
		if ( !/^image\/(?:png|jpeg|gif|webp)$/.test( file.type ) ) throw new Error( I18n.get( "write.image_kind" ) );
		if ( file.type === "image/gif" ) return file;
		let bitmap;
		try {
			bitmap = await createImageBitmap( file );
		} catch ( error ) {
			throw new Error( I18n.get( "write.image_kind" ) );
		}
		const scale = Math.min( 1 , this.imageSide / Math.max( bitmap.width , bitmap.height ) );
		const canvas = document.createElement( "canvas" );
		canvas.width = Math.max( 1 , Math.round( bitmap.width * scale ) );
		canvas.height = Math.max( 1 , Math.round( bitmap.height * scale ) );
		canvas.getContext( "2d" ).drawImage( bitmap , 0 , 0 , canvas.width , canvas.height );
		bitmap.close();
		const blob = await new Promise( ( resolve ) => canvas.toBlob( resolve , file.type , 0.88 ) );
		// Never the original instead: it may say where the photo was taken.
		if ( !blob ) throw new Error( I18n.get( "write.image_kind" ) );
		return new File( [ blob ] , file.name || "picture" , { type: blob.type } );
	},

	async editImage( element ) {
		if ( document.documentElement.hasAttribute( "data-view-only" ) ) return;
		await Dom.form( {
			title: I18n.get( "write.image_heading" ),
			fields: [
				{ name: "alt" , label: I18n.get( "write.alt_label" ) , value: element.getAttribute( "alt" ) || "" , maxLength: 300 , help: I18n.get( "write.alt_help" ) },
				{ name: "remove" , type: "checkbox" , label: I18n.get( "write.image_remove" ) , value: false },
			],
			save: async ( values ) => {
				Editor.remember();
				if ( values.remove ) element.remove();
				else element.setAttribute( "alt" , values.alt.trim() );
				Editor.changed();
			},
		} );
	},
};
