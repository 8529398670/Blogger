// Your signing key (the Blog settings screen), and signing a post with it.
//
// The private key is made or read here and locked with a passphrase before it
// is sent, so the server only ever has the locked one. Unlocked, it is kept in
// this variable until the tab closes, and nowhere else.
const Pgp = {
	key: null,
	unlocked: null,
	me: null,

	async init( me ) {
		this.me = me;
		Dom.onPress( Dom.get( "pgp-generate" ) , () => this.generate() );
		Dom.onPress( Dom.get( "pgp-paste" ) , () => this.bring( "" ) );
		Dom.onPress( Dom.get( "pgp-open" ) , () => Dom.get( "pgp-file" ).click() );
		Dom.onPress( Dom.get( "pgp-copy" ) , () => this.copy() );
		Dom.onPress( Dom.get( "pgp-backup" ) , () => this.backup() );
		Dom.onPress( Dom.get( "pgp-remove" ) , () => this.remove() );
		Dom.get( "pgp-file" ).addEventListener( "change" , async ( event ) => {
			const file = event.target.files[ 0 ];
			event.target.value = "";
			if ( file ) await this.bring( await this.readFile( file ) );
		} );
		try {
			this.adopt( await Api.pgpKey() );
		} catch ( error ) {
			App.showError( error.message );
		}
	},

	adopt( key ) {
		if ( !this.key || this.key.fingerprint !== key.fingerprint ) this.unlocked = null;
		this.key = key;
		const some = key.fingerprint !== "";
		Dom.show( Dom.get( "pgp-none" ) , !some );
		Dom.show( Dom.get( "pgp-some" ) , some );
		Dom.show( Dom.get( "pgp-backup" ) , key.has_private );
		Dom.text( Dom.get( "pgp-fingerprint" ) , ( key.fingerprint.match( /.{4}/g ) || [] ).join( " " ) );
		if ( Write.post ) Write.adopt( Write.post );
	},

	// Whether posts can be signed here.
	ready() {
		return Boolean( this.key && this.key.has_private ) && !document.documentElement.hasAttribute( "data-view-only" );
	},

	// The library is big, and most visits never sign anything.
	load() {
		if ( !this.loading ) {
			this.loading = new Promise( ( resolve , reject ) => {
				document.head.appendChild( Dom.el( "script" , { attrs: { src: "/vendor/openpgp/openpgp.min.js" } , on: {
					load: () => resolve(),
					error: () => {
						this.loading = null;
						reject( new Error( I18n.get( "pgp.no_library" ) ) );
					},
				} } ) );
			} );
		}
		return this.loading;
	},

	// Armored text as it is, and a binary key file armored.
	async readFile( file ) {
		const bytes = new Uint8Array( await file.arrayBuffer() );
		if ( bytes.length === 0 || bytes[ 0 ] < 0x80 ) return new TextDecoder().decode( bytes );
		try {
			await this.load();
			return ( await openpgp.readKey( { binaryKey: bytes } ) ).armor();
		} catch ( error ) {
			return "";
		}
	},

	// The passphrase twice, or why not.
	chosen( values ) {
		if ( values.passphrase.length < 8 ) throw new Error( I18n.get( "pgp.short" ) );
		if ( values.passphrase !== values.again ) throw new Error( I18n.get( "pgp.differ" ) );
		return values.passphrase;
	},

	async generate() {
		const made = await Dom.form( {
			title: I18n.get( "pgp.generate" ),
			fields: [
				{ name: "name" , label: I18n.get( "pgp.name_label" ) , value: this.me.display_name , required: true , maxLength: 80 , help: I18n.get( "pgp.name_help" ) },
				{ name: "passphrase" , type: "password" , label: I18n.get( "pgp.passphrase_label" ) , required: true , help: I18n.get( "pgp.passphrase_help" ) },
				{ name: "again" , type: "password" , label: I18n.get( "pgp.again_label" ) , required: true },
			],
			save: async ( values ) => {
				const passphrase = this.chosen( values );
				await this.load();
				// Ed25519 in the form every gpg reads, for signing alone.
				const pair = await openpgp.generateKey( { type: "ecc" , curve: "ed25519Legacy" , userIDs: [ { name: values.name.replace( /[<>()]/g , " " ).trim() } ] , subkeys: [] , passphrase , format: "object" } );
				await this.keep( pair.privateKey , await openpgp.decryptKey( { privateKey: pair.privateKey , passphrase } ) );
				return true;
			},
		} );
		if ( made ) await this.offerBackup();
	},

	async bring( armored ) {
		await Dom.form( {
			title: I18n.get( "pgp.paste" ),
			fields: [
				{ name: "key" , type: "textarea" , label: I18n.get( "pgp.key_label" ) , value: armored , required: true , placeholder: "-----BEGIN PGP PRIVATE KEY BLOCK-----" , help: I18n.get( "pgp.key_help" ) },
				{ name: "passphrase" , type: "password" , label: I18n.get( "pgp.passphrase_label" ) , required: true , help: I18n.get( "pgp.bring_help" ) },
				{ name: "again" , type: "password" , label: I18n.get( "pgp.again_label" ) , help: I18n.get( "pgp.again_help" ) },
			],
			save: async ( values ) => {
				await this.load();
				let locked;
				try {
					locked = await openpgp.readPrivateKey( { armoredKey: values.key } );
				} catch ( error ) {
					throw new Error( I18n.get( "pgp.not_private" ) );
				}
				let unlocked = locked;
				if ( locked.isDecrypted() ) locked = await openpgp.encryptKey( { privateKey: locked , passphrase: this.chosen( values ) } );
				else unlocked = await this.open( locked , values.passphrase );
				await this.keep( locked , unlocked );
			},
		} );
	},

	async open( locked , passphrase ) {
		try {
			return await openpgp.decryptKey( { privateKey: locked , passphrase } );
		} catch ( error ) {
			throw new Error( I18n.get( "pgp.wrong" ) );
		}
	},

	// Sends the locked key, once the unlocked one has shown it can sign.
	async keep( locked , unlocked ) {
		try {
			await unlocked.getSigningKey();
		} catch ( error ) {
			throw new Error( I18n.get( "pgp.cannot_sign" ) );
		}
		const saved = await Api.setPgpKey( { public_key: locked.toPublic().armor() , private_key: locked.armor() } );
		this.adopt( saved );
		this.unlocked = unlocked;
		Dom.toast( I18n.get( "pgp.saved" ) , "ok" );
	},

	// True once the key can be used: asks for the passphrase the first time.
	async unlock() {
		if ( this.unlocked ) return true;
		return Boolean( await Dom.form( {
			title: I18n.get( "pgp.unlock_heading" ),
			submit: I18n.get( "pgp.unlock" ),
			fields: [ { name: "passphrase" , type: "password" , label: I18n.get( "pgp.passphrase_label" ) , required: true , help: I18n.get( "pgp.unlock_help" ) } ],
			save: async ( values ) => {
				await this.load();
				const { private_key: armored } = await Api.pgpPrivateKey();
				this.unlocked = await this.open( await openpgp.readPrivateKey( { armoredKey: armored } ) , values.passphrase );
				return true;
			},
		} ) );
	},

	// What the publish route takes beside the revision.
	async sign( text ) {
		// As bytes: a signature of text would change the line endings.
		const message = await openpgp.createMessage( { binary: new TextEncoder().encode( text ) } );
		const signature = await openpgp.sign( { message , signingKeys: this.unlocked , detached: true } );
		return { signature , fingerprint: this.key.fingerprint };
	},

	async copy() {
		try {
			await navigator.clipboard.writeText( this.key.public_key );
			Dom.toast( I18n.get( "pgp.copied" ) , "ok" );
		} catch ( error ) {
			App.showError( I18n.get( "pgp.copy_failed" ) );
		}
	},

	async offerBackup() {
		if ( await Dom.confirm( I18n.get( "pgp.backup_offer" ) ) ) await this.backup();
	},

	async backup() {
		try {
			const { private_key: armored } = await Api.pgpPrivateKey();
			const address = URL.createObjectURL( new Blob( [ armored + "\n" ] , { type: "application/pgp-keys" } ) );
			Dom.el( "a" , { attrs: { href: address , download: "signing-key-" + this.key.fingerprint.slice( -16 ) + "-private.asc" } } ).click();
			window.setTimeout( () => URL.revokeObjectURL( address ) , 10000 );
		} catch ( error ) {
			App.showError( Dom.worded( error ) );
		}
	},

	async remove() {
		if ( !await Dom.confirm( I18n.get( "pgp.remove_confirm" ) ) ) return;
		const remove = async () => {
			await Api.deletePgpKey();
			this.adopt( await Api.pgpKey() );
		};
		try {
			await remove();
		} catch ( error ) {
			App.showError( Dom.worded( error ) );
			return;
		}
		Undo.record( {
			label: I18n.get( "undo.pgp" ),
			toast: true,
			undo: async () => this.adopt( await Api.restorePgpKey() ),
			redo: remove,
		} );
	},
};
