// The Blog settings screen: the blog's address, title and description, and
// whether readers see view counts.
const Blog = {
	saved: null,

	async init() {
		Dom.show( Dom.get( "blog-panel" ) , true );
		Dom.onSubmit( Dom.get( "blog-form" ) , ( event ) => this.onSave( event ) );
		try {
			this.fill( await Api.blog() );
		} catch ( error ) {
			App.showError( error.message );
		}
	},

	fill( blog ) {
		this.saved = blog;
		Dom.get( "blog-name" ).value = blog.name;
		Dom.get( "blog-name" ).required = !blog.may_be_root;
		Dom.show( Dom.get( "blog-root-help" ) , blog.may_be_root );
		Dom.get( "blog-title" ).value = blog.title;
		Dom.get( "blog-description" ).value = blog.description;
		Dom.get( "blog-show-views" ).checked = blog.show_views;
		Dom.text( Dom.get( "blog-address" ) , blog.site_url + "/" );
		Dom.show( Dom.get( "blog-no-site" ) , blog.site_url === "" );
		[ "blog-view" , "posts-view-blog" ].forEach( ( id ) => {
			Dom.get( id ).setAttribute( "href" , blog.url );
			Dom.show( Dom.get( id ) , blog.url !== "" );
		} );
	},

	async save( values ) {
		this.fill( await Api.saveBlog( values ) );
	},

	async onSave( event ) {
		event.preventDefault();
		const { name , title , description , show_views } = this.saved;
		const before = { name , title , description , show_views };
		const after = {
			name: Dom.get( "blog-name" ).value.trim().toLowerCase(),
			title: Dom.get( "blog-title" ).value.trim(),
			description: Dom.get( "blog-description" ).value.trim(),
			show_views: Dom.get( "blog-show-views" ).checked,
		};
		if ( Object.keys( after ).every( ( key ) => after[ key ] === before[ key ] ) ) {
			Dom.toast( I18n.get( "ui.unchanged" ) , "ok" );
			return;
		}
		try {
			await this.save( after );
		} catch ( error ) {
			App.showError( error.message );
			return;
		}
		Dom.toast( I18n.get( "ui.saved" ) , "ok" );
		Undo.saved( Dom.get( "blog-form" ) );
		Undo.record( { label: I18n.get( "undo.blog" ) , undo: () => this.save( before ) , redo: () => this.save( after ) } );
	},
};
