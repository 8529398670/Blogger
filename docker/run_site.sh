#!/usr/bin/env bash
# Builds and starts the public site (website/) in a container of its own.
#
# Its settings are the website section of config/config.yaml, read through the
# app's image like every other setting, so run docker/run.sh first. It shares
# nothing with the editor's container: no config.yaml, no secret.key and no
# data. The one thing they share is a volume with a socket on it, where the
# site asks for published posts (app/core/public_socket.py).
#
# With website.enabled false this does nothing, so a deploy can always call it.
set -euo pipefail
cd "$( dirname "${BASH_SOURCE[0]}" )/.."

source docker/lib.sh
load_last_deployment
IMAGE_ID="${docker_image}:latest"
settings="$( config_run shell website )"
eval "$settings"

if [ "$website_enabled" != "true" ]; then
	echo "website.enabled is false, so the public site does not run here."
	exit 0
fi

# The image docker/ship.sh sent for this commit, or else a build of its own.
if ! use_shipped_extra site "${website_container}:latest"; then
	echo "Building ${website_container}..."
	docker build --file docker/website/Dockerfile --tag "${website_container}:latest" .
fi

if [ -n "$( docker ps -a -q --filter "name=^${website_container}\$" )" ]; then
	docker rm -f "$website_container" >/dev/null
fi

echo "Starting ${website_container} on 127.0.0.1:${website_port}..."
docker run -d \
	--name "$website_container" \
	--restart unless-stopped \
	-p "127.0.0.1:${website_port}:8070" \
	--read-only \
	--cap-drop ALL \
	--security-opt no-new-privileges:true \
	--pids-limit 64 \
	--memory 128m \
	--cpus 0.5 \
	-v "${docker_container}-website:/app/socket:ro" \
	"${website_container}:latest" >/dev/null

for _ in $( seq 1 30 ); do
	if docker exec "$website_container" python -m website health >/dev/null 2>&1; then
		echo "Ready: http://127.0.0.1:${website_port}"
		prune_shipped_images site
		exit 0
	fi
	sleep 1
done
echo "ERROR: ${website_container} does not answer. Its last log lines:" >&2
docker logs --tail 30 "$website_container" >&2
exit 1
