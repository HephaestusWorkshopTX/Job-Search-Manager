#!/bin/bash
# Job Search Manager — deploy dispatcher
#
# CADDY_STYLE=STANDALONE  → bundled Caddy in docker-compose.standalone.yml (default)
# CADDY_STYLE=EXTERNAL    → shared infrastructure Caddy + media-network
#                           (requires docker-files/infrastructure running and a
#                           :3020 route added to its Caddyfile)
#
# Any extra args are passed through to `docker compose`, e.g.:
#   ./deploy.sh ps
#   ./deploy.sh logs -f jobsearch
#   ./deploy.sh down

set -euo pipefail
cd "$(dirname "$0")"

if [[ -f .env ]]; then
  set -a
  # shellcheck disable=SC1091
  source .env
  set +a
fi

style="$(printf '%s' "${CADDY_STYLE:-STANDALONE}" | tr '[:lower:]' '[:upper:]')"
case "$style" in
  EXTERNAL)
    compose_args=(-f docker-compose.yml)
    echo "Caddy: shared infrastructure (not this repo)"
    ;;
  STANDALONE)
    compose_args=(-f docker-compose.yml -f docker-compose.standalone.yml)
    echo "Caddy: bundled (caddy/Caddyfile)"
    ;;
  *)
    echo "ERROR: Unknown CADDY_STYLE=$style (use STANDALONE or EXTERNAL in .env)"
    exit 1
    ;;
esac

# No args → build and start detached. Any args pass through to compose.
if [[ $# -eq 0 ]]; then
  set -- up -d --build
fi


# Remove containers squatting on this project's container names without belonging
# to it. Compose only adopts containers carrying its own project labels — after a
# directory rename, fresh clone, or manual start, a foreign container with a
# conflicting name hard-fails `up` with "name already in use".
remove_orphaned_container_conflicts() {
  local owned name id
  owned="$(docker compose "${compose_args[@]}" ps -aq 2>/dev/null || true)"
  docker compose "${compose_args[@]}" config 2>/dev/null \
    | awk '$1=="container_name:"{print $2}' \
    | while read -r name; do
        [ -z "$name" ] && continue
        id="$(docker ps -aq --filter "name=^/${name}$" | head -1)"
        if [ -n "$id" ] && ! printf '%s\n' "$owned" | grep -qF "$id"; then
          echo "Removing orphaned container occupying '$name' (not part of this compose project)"
          docker rm -f "$id" >/dev/null
        fi
      done
}

echo "Compose: ${compose_args[*]} $*"
if [[ " $* " == *" up "* ]]; then
  remove_orphaned_container_conflicts
fi
docker compose "${compose_args[@]}" "$@"
