# Blogger

A small blog server. People write in a WYSIWYG editor that understands plain
text, Markdown, and KaTeX with mhchem. Everyone with an account has one blog, at
`/<blog-name>` on the public site. The owner can leave theirs empty: it is then the
front page, with its posts at `/<link>`.

One public site serves every instance, each at an address of its own: set it with
Public site on the Instances screen, and point it at the site's port. An instance
without one is not public. `website.instance` in `config/config.yaml` names the instance
shown at any other address; empty shows the only instance while none has an address, and
nothing after that.

## Who can read a post

| | Listed (home, blog, tags, RSS, sitemap) | On the public site |
|---|---|---|
| Public (default) | yes | anyone |
| Unlisted | no | anyone with the link: random, or one the author sets |
| Private | no | never; only its author, in the editor |

A new post is a draft until it is published. Typing saves to a working copy, so
edits to a published post show once it is updated.

## Timing

A post can go up on a date, change who can read it, and delete itself. The last two
take a date, or a time after the post goes up.

- Scheduling freezes the text as it is; later edits need Update, as on any published post.
- A post goes up on the second. Changes and deletions are made by the `timed-posts` job,
  which runs every 30 seconds; until it has, an overdue post is hidden from readers.
- A post that deleted itself can be restored for ten minutes through the API or MCP.

## Layout

Each author designs their own blog on the Layout screen: drag blocks (banner, title,
pictures, galleries, text, tags, posts) between the top, main, side and bottom areas of a
preview, and set the link color, background and font.

- Changes are saved as a draft. Readers see them on Publish; until then neither the draft
  nor its new pictures are public.
- Post pages take the banner and look only, or everything around the main area.
- A blog with no published layout keeps the standard page. The shared home page never changes.

The rules are in `app/models/layouts.py`. `website/pages.py` and `static/js/layout.js` both
draw the blocks, with the same `static/css/site.css`, so change the two together.

## Stats

The Stats screen shows views, unique visitors and active reading time for a blog and each
of its posts, and for admins the whole site. Reading time counts only while the page is
visible and was touched in the last minute. Visitors are told apart by a random id in
their browser, stored as a hash; no address is kept. `/settings/visits` on the public site
stops a browser from being counted.

Readers see a view count on each post and each blog's page unless Blog settings, or the
post, says otherwise.

## Signatures

An author can make or import a PGP key on Blog settings, and sign posts with it. The key
is locked with a passphrase in the browser; the server keeps only the locked copy and
cannot sign. A signed post's page shows the key's fingerprint and can check the signature.
To check it with gpg:

```bash
curl -O <site>/<blog>/<link>.txt -O <site>/<blog>/<link>.asc -O <site>/<blog>/key.asc
gpg --import key.asc && gpg --verify <link>.asc <link>.txt
```

A signature covers the title, tags and text. A picture is covered by its address, not by
what it shows. Posts copied or moved to another account arrive unsigned. Someone who signs
over the API signs `GET /api/posts/{post_id}/signing-text` and sends that to publish.

## Two containers

- **The editor** (`app/`, `docker/run.sh`): sign-in, the encrypted database, the API.
- **The public site** (`website/`, `docker/run_site.sh`): read-only pages. It has no
  config, key, database or sign-in. All it shares with the editor is a Unix socket
  (`app/core/public_socket.py`) that answers only for posts readers may open, and takes
  the counts of who read them.

## Run it

```bash
docker/run.sh        # the first time: writes config/config.yaml and config/secret.key, and stops
docker/run.sh        # build and start the editor, and print the first login link
docker/run_site.sh   # build and start the public site
```

Settings are in `config/config.yaml`, which is not committed: `server.public_url` is
the editor's address and `website.public_url` the public site's.
`config/config.example.yaml` documents every setting. Back up `config/secret.key`:
nothing can read the database without it.

For development, `scripts/run.sh` starts the editor and
`.venv/bin/python -m website --listen 127.0.0.1:27836 --socket ~/.config/blogger/website.sock`
the public site.

The API is in `config/api.md` and the MCP tools in `config/mcp.md`.
