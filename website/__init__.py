"""The public site: what readers see. It runs in a container of its own
(docker/website/Dockerfile, docker/run_site.sh) with no logins, database, keys
or settings file, and asks the editor for published posts over a Unix socket
(app/core/public_socket.py). Nothing here imports the editor's code."""
