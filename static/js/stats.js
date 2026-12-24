// The Stats screen: how much your blog, one of your posts or (for an admin)
// the whole site is read. What is counted is in app/models/reads.py.
const Stats = {
	data: null,
	// The post being looked at, or null for them all.
	post: null,
	turn: 0,

	init( me ) {
		Dom.show( Dom.get( "stats-panel" ) , true );
		Dom.show( Dom.get( "stats-scope" ) , App.isAdmin( me ) );
		Pager.sortable( "stats-table" , () => this.renderTable() );
		Dom.get( "stats-days" ).addEventListener( "change" , () => this.refresh() );
		Dom.get( "stats-measure" ).addEventListener( "change" , () => this.renderChart() );
		Dom.get( "stats-scope" ).addEventListener( "change" , () => {
			this.post = null;
			this.refresh();
		} );
		Dom.onPress( Dom.get( "stats-back" ) , () => {
			this.post = null;
			return this.refresh();
		} );
		window.addEventListener( "nav" , ( event ) => {
			if ( event.detail.screen === "stats" ) this.refresh();
		} );
		new ResizeObserver( () => this.renderChart() ).observe( Dom.get( "stats-chart" ) );
	},

	number( value ) {
		return value.toLocaleString();
	},

	// Seconds as the two biggest units that say something.
	time( seconds ) {
		const words = ( key , first , second ) => I18n.get( "stats." + key ).replace( "{a}" , this.number( first ) ).replace( "{b}" , String( second ) );
		if ( seconds < 60 ) return words( "seconds" , Math.round( seconds ) , 0 );
		if ( seconds < 3600 ) return words( "minutes" , Math.floor( seconds / 60 ) , Math.round( seconds ) % 60 );
		return words( "hours" , Math.floor( seconds / 3600 ) , Math.floor( seconds % 3600 / 60 ) );
	},

	each( numbers ) {
		return numbers.visitors ? numbers.seconds / numbers.visitors : 0;
	},

	// A day as the server names it, which is a UTC one.
	date( day , options ) {
		return new Date( day + "T00:00:00Z" ).toLocaleDateString( undefined , { timeZone: "UTC" , month: "short" , day: "numeric" , ...options } );
	},

	async refresh() {
		const turn = this.turn += 1;
		const site = Dom.get( "stats-scope" ).value === "site";
		const days = Dom.get( "stats-days" ).value;
		const post = this.post;
		// What is there stays, dimmed, until the new numbers are in.
		Dom.get( "stats-numbers" ).classList.add( "opacity-50" );
		try {
			const data = post ? await Api.postStats( post.id , days ) : site ? await Api.siteStats( days ) : await Api.stats( days );
			if ( turn !== this.turn ) return;
			this.data = data;
		} catch ( error ) {
			if ( turn === this.turn ) App.showError( error.message );
			return;
		} finally {
			if ( turn === this.turn ) Dom.get( "stats-numbers" ).classList.remove( "opacity-50" );
		}
		const total = this.data.total;
		Dom.text( Dom.get( "stats-views" ) , this.number( total.views ) );
		Dom.text( Dom.get( "stats-visitors" ) , this.number( total.visitors ) );
		Dom.text( Dom.get( "stats-time" ) , this.time( total.seconds ) );
		Dom.text( Dom.get( "stats-each" ) , this.time( this.each( total ) ) );
		Dom.show( Dom.get( "stats-post" ) , post !== null );
		Dom.text( Dom.get( "stats-post-title" ) , post ? post.title : "" );
		Dom.show( Dom.get( "stats-list" ) , post === null );
		Dom.text( Dom.get( "stats-name" ) , I18n.get( site ? "stats.table_blog" : "stats.table_post" ) );
		if ( Blog.saved ) {
			Dom.get( "stats-uncount" ).setAttribute( "href" , Blog.saved.site_url + "/settings/visits" );
			Dom.show( Dom.get( "stats-uncount" ) , Blog.saved.site_url !== "" );
		}
		this.renderChart();
		if ( post === null ) await this.renderTable();
	},

	// -----------------------------------------------------------------------
	// the table
	// -----------------------------------------------------------------------

	rows() {
		const site = this.data.blogs !== undefined;
		const rows = site
			? this.data.blogs.map( ( blog ) => ( { ...blog , title: blog.name === "" && blog.title === "" ? I18n.get( "stats.home" ) : blog.title } ) )
			: this.data.posts.map( ( post ) => ( { ...post , title: post.title || I18n.get( "posts.untitled" ) } ) );
		if ( !site && this.data.front.visitors > 0 ) rows.push( { ...this.data.front , id: "" , title: I18n.get( "stats.front" ) } );
		rows.forEach( ( row ) => { row.each = this.each( row ); } );
		const { sort = "views" , dir = "desc" } = Pager.sortOf( "stats-table" );
		const way = dir === "desc" ? -1 : 1;
		return rows.sort( ( a , b ) => way * ( sort === "title" ? a.title.localeCompare( b.title ) : a[ sort ] - b[ sort ] ) );
	},

	renderTable() {
		if ( !this.data || this.post ) return null;
		return Pager.load( "stats-table" , "rows" , async () => ( { rows: this.rows() , next: null } ) , this.renderRow.bind( this ) );
	},

	renderRow( row ) {
		const title = row.id ? Dom.el( "button" , {
			class: "btn btn-link p-0 text-start fw-semibold",
			attrs: { type: "button" },
			text: row.title,
			on: { click: () => {
				this.post = row;
				return this.refresh();
			} },
		} ) : Dom.el( "span" , { text: row.title } );
		const cell = ( text ) => Dom.el( "td" , { class: "text-nowrap stats-figure" , text: text } );
		Dom.get( "stats-table" ).querySelector( "tbody" ).appendChild( Dom.el( "tr" , { children: [
			Dom.el( "td" , { class: "text-break" , children: [ title ] } ),
			cell( this.number( row.views ) ),
			cell( this.number( row.visitors ) ),
			cell( this.time( row.seconds ) ),
			cell( this.time( row.each ) ),
		] } ) );
	},

	// -----------------------------------------------------------------------
	// the chart: one bar a day, or a line when they would be too thin
	// -----------------------------------------------------------------------

	HEIGHT: 220,

	// The step between lines, and the top one: 1, 2 or 5 and noughts. Time goes
	// by minutes, so its steps are whole ones.
	scale( most ) {
		const rough = Math.max( most , 1 ) / 4;
		const power = 10 ** Math.floor( Math.log10( rough ) );
		const step = Math.max( 1 , [ 1 , 2 , 5 , 10 ].map( ( each ) => each * power ).find( ( each ) => each >= rough ) );
		return { step , top: Math.ceil( Math.max( most , 1 ) / step ) * step };
	},

	svg( tag , attrs , text ) {
		const node = document.createElementNS( "http://www.w3.org/2000/svg" , tag );
		Object.entries( attrs ).forEach( ( [ name , value ] ) => node.setAttribute( name , value ) );
		if ( text !== undefined ) node.textContent = text;
		return node;
	},

	renderChart() {
		const holder = Dom.get( "stats-chart" );
		const width = Math.floor( holder.clientWidth );
		if ( !this.data || width === 0 ) return;
		const measure = Dom.get( "stats-measure" ).value;
		const days = this.data.days;
		const value = ( day ) => measure === "seconds" ? day.seconds / 60 : day[ measure ];
		const said = ( day ) => measure === "seconds" ? this.time( day.seconds ) : this.number( day[ measure ] );
		const name = I18n.get( "stats.measure_" + measure );
		Dom.text( Dom.get( "stats-chart-title" ) , I18n.get( "stats.by_day" ).replace( "{measure}" , name ) );

		const { step , top } = this.scale( Math.max( ...days.map( value ) ) );
		const left = Math.max( 24 , this.number( top ).length * 8 + 10 );
		const [ up , down ] = [ 10 , this.HEIGHT - 26 ];
		const slot = ( width - left - 4 ) / days.length;
		const middle = ( index ) => left + slot * ( index + 0.5 );
		const y = ( amount ) => down - ( down - up ) * amount / top;
		const svg = this.svg( "svg" , { viewBox: `0 0 ${width} ${this.HEIGHT}` , width: width , height: this.HEIGHT , role: "img" , tabindex: "0" , "aria-label": Dom.get( "stats-chart-title" ).textContent + ". " + I18n.get( "stats.chart_help" ) } );

		for ( let at = 0; at <= top; at += step ) {
			svg.appendChild( this.svg( "line" , { class: "stats-grid" , x1: left , x2: width , y1: y( at ) , y2: y( at ) } ) );
			svg.appendChild( this.svg( "text" , { class: "stats-tick" , x: left - 8 , y: y( at ) + 4 , "text-anchor": "end" } , this.number( at ) ) );
		}
		const labels = Math.min( days.length , Math.max( 2 , Math.floor( ( width - left ) / 90 ) ) );
		const years = days[ 0 ].day.slice( 0 , 4 ) !== days[ days.length - 1 ].day.slice( 0 , 4 );
		for ( let at = 0; at < labels; at += 1 ) {
			const index = labels === 1 ? 0 : Math.round( at * ( days.length - 1 ) / ( labels - 1 ) );
			const anchor = days.length > 10 && at === 0 ? "start" : days.length > 10 && at === labels - 1 ? "end" : "middle";
			svg.appendChild( this.svg( "text" , { class: "stats-tick" , x: middle( index ) , y: this.HEIGHT - 6 , "text-anchor": anchor } , this.date( days[ index ].day , years ? { year: "2-digit" } : {} ) ) );
		}

		const thin = slot < 5;
		const marks = [];
		if ( thin ) {
			const points = days.map( ( day , index ) => `${middle( index ).toFixed( 1 )},${y( value( day ) ).toFixed( 1 )}` );
			svg.appendChild( this.svg( "polygon" , { class: "stats-area" , points: [ `${middle( 0 )},${down}` , ...points , `${middle( days.length - 1 )},${down}` ].join( " " ) } ) );
			svg.appendChild( this.svg( "polyline" , { class: "stats-line" , points: points.join( " " ) } ) );
		} else {
			const wide = Math.min( 24 , slot - 2 );
			days.forEach( ( day , index ) => {
				const tall = down - y( value( day ) );
				const round = Math.min( 4 , wide / 2 , tall );
				const x = middle( index ) - wide / 2;
				const bar = this.svg( "path" , { class: "stats-bar" , d: `M${x},${down}v${round - tall}q0,${-round} ${round},${-round}h${wide - 2 * round}q${round},0 ${round},${round}v${tall - round}z` } );
				marks.push( bar );
				svg.appendChild( bar );
			} );
		}
		const cross = this.svg( "line" , { class: "stats-cross" , y1: up , y2: down , visibility: "hidden" } );
		const dot = this.svg( "circle" , { class: "stats-dot" , r: 5 , visibility: "hidden" } );
		if ( thin ) svg.append( cross , dot );

		const tip = Dom.el( "div" , { class: "stats-tip" , attrs: { role: "status" , hidden: "" } , children: [ Dom.el( "strong" ) , Dom.el( "span" ) ] } );
		let shown = -1;
		const point = ( index ) => {
			if ( marks[ shown ] ) marks[ shown ].classList.remove( "stats-on" );
			shown = index;
			tip.hidden = index < 0;
			[ cross , dot ].forEach( ( mark ) => mark.setAttribute( "visibility" , index < 0 ? "hidden" : "visible" ) );
			if ( index < 0 ) return;
			const day = days[ index ];
			if ( marks[ index ] ) marks[ index ].classList.add( "stats-on" );
			tip.firstChild.textContent = said( day );
			tip.lastChild.textContent = this.date( day.day , { weekday: "short" , year: years ? "numeric" : undefined } );
			cross.setAttribute( "x1" , middle( index ) );
			cross.setAttribute( "x2" , middle( index ) );
			dot.setAttribute( "cx" , middle( index ) );
			dot.setAttribute( "cy" , y( value( day ) ) );
			const half = tip.offsetWidth / 2;
			tip.style.left = Math.min( Math.max( middle( index ) , half ) , width - half ) + "px";
			tip.style.top = Math.max( y( value( day ) ) - tip.offsetHeight - 10 , 0 ) + "px";
		};
		const nearest = ( event ) => {
			const at = Math.floor( ( event.clientX - svg.getBoundingClientRect().left - left ) / slot );
			point( Math.min( Math.max( at , 0 ) , days.length - 1 ) );
		};
		svg.addEventListener( "pointermove" , nearest );
		svg.addEventListener( "pointerdown" , nearest );
		svg.addEventListener( "pointerleave" , () => point( -1 ) );
		svg.addEventListener( "blur" , () => point( -1 ) );
		svg.addEventListener( "keydown" , ( event ) => {
			const move = { ArrowLeft: -1 , ArrowRight: 1 }[ event.key ];
			if ( !move ) return;
			event.preventDefault();
			point( shown < 0 ? days.length - 1 : Math.min( Math.max( shown + move , 0 ) , days.length - 1 ) );
		} );
		holder.replaceChildren( svg , tip );
		this.renderDays();
	},

	// The same numbers as a table, the days someone came, latest first.
	renderDays() {
		const body = Dom.get( "stats-days-table" ).querySelector( "tbody" );
		body.replaceChildren( ...this.data.days.filter( ( day ) => day.visitors > 0 ).reverse().map( ( day ) => Dom.el( "tr" , { children: [
			this.date( day.day , { year: "numeric" } ) , this.number( day.views ) , this.number( day.visitors ) , this.time( day.seconds ) ,
		].map( ( text ) => Dom.el( "td" , { class: "text-nowrap stats-figure" , text: text } ) ) } ) ) );
		Pager.label( "stats-days-table" );
	},
};
