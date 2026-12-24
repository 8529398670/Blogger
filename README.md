# Blogger

A small blog server. People write in a WYSIWYG editor that understands plain
text, Markdown, and KaTeX with mhchem. Everyone with an account has one blog, at
`/<blog-name>` on the public site.

## Who can read a post

| | Listed (home, blog, tags, RSS, sitemap) | On the public site |
|---|---|---|
| Public (default) | yes | anyone |
| Unlisted | no | anyone with the link: random, or one the author sets |
| Private | no | never; only its author, in the editor |

A new post is a draft until it is published. Typing saves to a working copy, so
edits to a published post show once it is updated.

## Two containers

- **The editor** (`app/`, `docker/run.sh`): sign-in, the encrypted database, the API.
- **The public site** (`website/`, `docker/run_site.sh`): read-only pages. It has no
  config, key, database or sign-in. All it shares with the editor is a Unix socket
  (`app/core/public_socket.py`) that answers only for posts readers may open.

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
