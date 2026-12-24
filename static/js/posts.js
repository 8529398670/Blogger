// The Posts screen: your posts, drafts included.
const Posts = {
	async init() {
		Dom.show( Dom.get( "posts-panel" ) , true );
		Nav.fallback = "posts";
		Pager.sortable( "posts-table" , () => this.refresh() );
		Pager.search( "posts-table" , "posts-search" , () => this.refresh() );
		Dom.get( "posts-filter" ).addEventListener( "change" , ( event ) => {
			const [ field , value ] = event.target.value.split( ":" );
			Pager.filters[ "posts-table" ] = value ? { [ field ]: value } : {};
			this.refresh();
		} );
		window.addEventListener( "nav" , ( event ) => {
			if ( event.detail.screen === "posts" && this.stale ) this.refresh();
		} );
		await this.refresh();
	},

	// Something on the Write screen changed a post.
	stale: false,

	async remove( post ) {
		const remove = async () => {
			await Api.deletePost( post.id );
			await this.refresh();
		};
		const restore = async () => {
			await Api.restorePost( post.id );
			await this.refresh();
		};
		try {
			await remove();
		} catch ( error ) {
			App.showError( error.message );
			return;
		}
		Undo.record( { label: I18n.get( "undo.deleted_post" ) , toast: true , undo: restore , redo: remove } );
	},

	// A date and time in this browser's own zone.
	moment( value ) {
		return new Date( value ).toLocaleString( undefined , { dateStyle: "medium" , timeStyle: "short" } );
	},

	// Who can read it now, in a word or two, and what will happen to it.
	badges( post ) {
		const shown = [];
		const on = ( key , at ) => I18n.get( key ).replace( "{time}" , () => this.moment( at ) );
		if ( !post.published ) shown.push( Dom.badge( I18n.get( "posts.draft" ) , "secondary" ) );
		else if ( post.scheduled ) shown.push( Dom.badge( on( "posts.goes_up" , post.opens_at ) , "primary" ) );
		if ( post.published && !post.scheduled && post.visibility === "public" ) shown.push( Dom.badge( I18n.get( "posts.public" ) , "success" ) );
		if ( post.visibility !== "public" ) shown.push( Dom.badge( I18n.get( "posts." + post.visibility ) , post.visibility === "private" ? "dark" : "info" ) );
		if ( post.change_to && post.change_at && post.change_to !== post.visibility ) shown.push( Dom.badge( on( "posts.becomes_" + post.change_to , post.change_at ) , "secondary" ) );
		if ( post.delete_at ) shown.push( Dom.badge( on( "posts.deletes" , post.delete_at ) , "danger" ) );
		if ( post.published && post.signed ) shown.push( Dom.badge( I18n.get( "posts.signed" ) , "secondary" ) );
		if ( post.changed ) shown.push( Dom.badge( I18n.get( "posts.changed" ) , "warning" ) );
		return shown;
	},

	renderRow( post ) {
		const title = Dom.el( "a" , { class: "fw-semibold" , text: post.title || I18n.get( "posts.untitled" ) , attrs: { href: "/write/" + post.id } } );
		const words = post.excerpt ? Dom.el( "div" , { class: "small text-body-secondary text-truncate-2" , text: post.excerpt } ) : null;
		const actions = [
			post.url ? Dom.el( "a" , { class: "btn btn-sm btn-outline-secondary" , text: I18n.get( "posts.view_button" ) , attrs: { href: post.url , target: "_blank" , rel: "noopener" } } ) : null,
			Dom.el( "button" , {
				class: "btn btn-sm btn-outline-danger",
				attrs: { type: "button" , "data-write": "" },
				text: I18n.get( "posts.delete_button" ),
				on: { click: () => this.remove( post ) },
			} ),
		];
		Dom.get( "posts-table" ).querySelector( "tbody" ).appendChild( Dom.el( "tr" , { children: [
			Dom.el( "td" , { class: "text-break" , children: [ title , words ].filter( Boolean ) } ),
			Dom.el( "td" , { children: [ Dom.el( "div" , { class: "d-flex flex-wrap gap-1" , children: this.badges( post ) } ) ] } ),
			Dom.el( "td" , { class: "text-nowrap" , children: [ Dom.when( post.updated_at ) ] } ),
			Dom.el( "td" , { text: post.views.toLocaleString() } ),
			Dom.el( "td" , { class: "text-nowrap" , children: [ Dom.rowActions( post.title || I18n.get( "posts.untitled" ) , actions ) ] } ),
		] } ) );
	},

	async refresh() {
		this.stale = false;
		await Pager.load( "posts-table" , "posts" , ( offset ) => Api.posts( offset , Pager.params( "posts-table" ) ) , this.renderRow.bind( this ) );
	},
};
