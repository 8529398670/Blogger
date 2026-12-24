// The Timing card on the Write screen: when who can read a post changes, and
// when it deletes itself. Each is a date, or a while after the post goes up
// (from now, for one that is up, and then the server makes it a date).
const Timing = {
	UNITS: [ [ "minutes" , 60 ] , [ "hours" , 3600 ] , [ "days" , 86400 ] , [ "weeks" , 604800 ] ],
	parts: {},
	// What the card was last filled from, so that a save of the text does not
	// throw away a date somebody is in the middle of choosing.
	shown: "",

	init() {
		Dom.text( Dom.get( "timing-zone" ) , this.zone() );
		[ "change" , "delete" ].forEach( ( name ) => {
			this.parts[ name ] = this.build( name );
			Dom.get( "timing-" + name ).addEventListener( "change" , () => this.edited() );
		} );
		Dom.onSubmit( Dom.get( "timing-form" ) , ( event ) => {
			event.preventDefault();
			return this.save();
		} );
	},

	zone() {
		return I18n.get( "timing.zone" ).replace( "{zone}" , () => Intl.DateTimeFormat().resolvedOptions().timeZone );
	},

	// "After 3 days" or "on this date", as one row.
	build( name ) {
		const label = ( key ) => ( { "aria-label": I18n.get( key ) } );
		const options = ( pairs ) => pairs.map( ( [ value , key ] ) => Dom.el( "option" , { text: I18n.get( key ) , attrs: { value: value } } ) );
		const mode = Dom.el( "select" , { class: "form-select flex-grow-0 w-auto" , attrs: label( "timing.mode" ) , children: options( [ [ "after" , "timing.after" ] , [ "on" , "timing.on" ] ] ) } );
		const amount = Dom.el( "input" , { class: "form-control" , attrs: { type: "number" , min: "1" , step: "1" , ...label( "timing.amount" ) } } );
		const unit = Dom.el( "select" , { class: "form-select" , attrs: label( "timing.unit" ) , children: options( this.UNITS.map( ( [ key , seconds ] ) => [ seconds , "timing." + key ] ) ) } );
		const date = Dom.el( "input" , { class: "form-control" , attrs: { type: "datetime-local" , ...label( "timing.date" ) } } );
		const row = Dom.get( "timing-" + name + "-when" );
		row.replaceChildren( mode , amount , unit , date );
		row.addEventListener( "input" , () => this.edited() );
		return { row , mode , amount , unit , date };
	},

	toInput( date ) {
		return new Date( date.getTime() - date.getTimezoneOffset() * 60000 ).toISOString().slice( 0 , 16 );
	},

	fromInput( value ) {
		const at = new Date( value );
		if ( value === "" || isNaN( at ) ) throw new Error( I18n.get( "timing.no_date" ) );
		if ( at.getTime() <= Date.now() ) throw new Error( I18n.get( "timing.past" ) );
		return at.toISOString();
	},

	layout() {
		[ "change" , "delete" ].forEach( ( name ) => {
			const part = this.parts[ name ];
			const on = part.mode.value === "on";
			Dom.show( part.row , Dom.get( "timing-" + name ).value !== "" );
			Dom.show( part.amount , !on );
			Dom.show( part.unit , !on );
			Dom.show( part.date , on );
		} );
		Dom.show( Dom.get( "timing-change-help" ) , Dom.get( "timing-change" ).value === "unlisted" );
		Dom.show( Dom.get( "timing-delete-help" ) , Dom.get( "timing-delete" ).value !== "" );
	},

	edited() {
		this.layout();
		Dom.get( "timing-save" ).disabled = false;
	},

	// The settings of a post, as the timing route takes them.
	of( post ) {
		return {
			change_to: post.change_to,
			change_at: post.change_after === null ? post.change_at : null,
			change_after: post.change_after,
			delete_at: post.delete_after === null ? post.delete_at : null,
			delete_after: post.delete_after,
		};
	},

	paint( post ) {
		const now = [];
		const say = ( key , at ) => now.push( I18n.get( key ).replace( "{time}" , () => Posts.moment( at ) ) );
		if ( post.scheduled ) say( "timing.goes_up" , post.opens_at );
		if ( post.change_to && post.change_at ) say( "timing.becomes_" + post.change_to , post.change_at );
		if ( post.delete_at ) say( "timing.deletes" , post.delete_at );
		Dom.text( Dom.get( "timing-now" ) , now.join( " " ) );
		Dom.show( Dom.get( "timing-now" ) , now.length > 0 );

		const settings = this.of( post );
		const shown = JSON.stringify( [ post.id , settings ] );
		// A post that has just been made is still the one being timed.
		const made = this.shown === JSON.stringify( [ "" , settings ] );
		if ( shown === this.shown || made ) {
			this.shown = shown;
			return;
		}
		this.shown = shown;
		Dom.get( "timing-change" ).value = settings.change_to;
		Dom.get( "timing-delete" ).value = settings.delete_at || settings.delete_after !== null ? "yes" : "";
		[ [ "change" , settings.change_at , settings.change_after ] , [ "delete" , settings.delete_at , settings.delete_after ] ].forEach( ( [ name , at , after ] ) => {
			const part = this.parts[ name ];
			const seconds = after === null ? 7 * 86400 : after;
			const [ , size ] = [ ...this.UNITS ].reverse().find( ( [ , each ] ) => seconds % each === 0 && ( each !== 604800 || after !== null ) ) || this.UNITS[ 0 ];
			part.mode.value = at ? "on" : "after";
			part.unit.value = String( size );
			part.amount.value = String( Math.round( seconds / size ) );
			part.date.value = this.toInput( at ? new Date( at ) : new Date( Date.now() + 7 * 86400000 ) );
		} );
		this.layout();
		Dom.get( "timing-save" ).disabled = true;
	},

	read( name , wanted ) {
		if ( !wanted ) return { at: null , after: null };
		const part = this.parts[ name ];
		if ( part.mode.value === "on" ) return { at: this.fromInput( part.date.value ) , after: null };
		const amount = Number( part.amount.value );
		if ( !Number.isInteger( amount ) || amount < 1 ) throw new Error( I18n.get( "timing.no_amount" ) );
		return { at: null , after: amount * Number( part.unit.value ) };
	},

	async save() {
		let next;
		try {
			const to = Dom.get( "timing-change" ).value;
			const change = this.read( "change" , to !== "" );
			const remove = this.read( "delete" , Dom.get( "timing-delete" ).value !== "" );
			next = { change_to: to , change_at: change.at , change_after: change.after , delete_at: remove.at , delete_after: remove.after };
		} catch ( error ) {
			App.showError( error.message );
			return;
		}
		const before = this.of( Write.post );
		if ( !await Write.act( ( post ) => Api.postAction( post.id , "timing" , next ) , "ui.saved" ) ) return;
		Dom.get( "timing-save" ).disabled = true;
		const id = Write.post.id;
		Undo.record( {
			label: I18n.get( "undo.timing" ),
			screen: null,
			undo: () => Write.setOn( id , "timing" , before ),
			redo: () => Write.setOn( id , "timing" , next ),
		} );
	},
};
