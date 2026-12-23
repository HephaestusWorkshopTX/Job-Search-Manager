#!/bin/bash
# Job Search Manager — setup & deploy dispatcher
#
# CADDY_STYLE=STANDALONE  → bundled Caddy in docker-compose.standalone.yml (default)
# CADDY_STYLE=EXTERNAL    → shared infrastructure Caddy + media-network
#
# Usage:
#   ./deploy.sh                 # bootstrap .env/data, build & start, wait for /api/health
#   ./deploy.sh --setup         # install local dev deps (backend/.venv, frontend/node_modules, git hooks)
#   ./deploy.sh --test          # sync local deps + run backend/frontend tests & lint before deploy
#   ./deploy.sh --pull          # pull base images before build
#   ./deploy.sh --down          # compose down before up
#   ./deploy.sh ps | logs -f    # any docker compose subcommand passes through

set -euo pipefail
cd "$(dirname "$0")"

SCRIPT_DIR="$(pwd)"

if [[ -t 1 && -z "${NO_COLOR:-}" && "${TERM:-dumb}" != "dumb" ]]; then
  GREEN=$'\033[32m'
  RED=$'\033[31m'
  YELLOW=$'\033[33m'
  RESET=$'\033[0m'
else
  GREEN="" RED="" YELLOW="" RESET=""
fi

ok()   { printf '%s%s%s\n' "$GREEN" "$1" "$RESET"; }
fail() { printf '%s%s%s\n' "$RED" "$1" "$RESET" >&2; }
warn() { printf '%s%s%s\n' "$YELLOW" "$1" "$RESET" >&2; }

usage() {
  cat <<'EOF'
Usage:
  ./deploy.sh [options]
  ./deploy.sh <docker compose args...>

Options:
  --setup      Install local dev dependencies (backend/.venv, frontend/node_modules,
               .env, data/, and .githooks pre-commit hook) and exit
  --test       Sync local deps and run pytest + frontend test/lint/build before deploy
  --pull       Pull base Docker images before building
  --down       Run docker compose down before up
  -h, --help   Show this help

Examples:
  ./deploy.sh                  # first-time or standard Docker deploy
  ./deploy.sh --setup          # prepare machine for local dev (uvicorn + vite)
  ./deploy.sh --test           # run full test suite, then build & deploy
  ./deploy.sh logs -f          # tail container logs
  ./deploy.sh ps               # show container status
EOF
}

bootstrap_files() {
  if [[ ! -f "$SCRIPT_DIR/.env" && -f "$SCRIPT_DIR/.env.example" ]]; then
    cp "$SCRIPT_DIR/.env.example" "$SCRIPT_DIR/.env"
    ok "Created .env from .env.example (edit it or configure settings in the UI)"
  fi
  mkdir -p "$SCRIPT_DIR/data"

  if [[ -f "$SCRIPT_DIR/.env" ]]; then
    if grep -q $'\r' "$SCRIPT_DIR/.env" 2>/dev/null; then
      warn ".env contains Windows CRLF line endings; normalizing to LF"
      sed -i 's/\r$//' "$SCRIPT_DIR/.env"
    fi
    if grep -nE '^[[:space:]]*[A-Za-z_][A-Za-z0-9_]*[[:space:]]+=' "$SCRIPT_DIR/.env" | grep -qv '^[[:space:]]*#'; then
      warn ".env has spaces before '=' — use KEY=value so bash source works cleanly"
    fi
  fi
}

install_local_deps() {
  bootstrap_files

  if ! command -v python3 >/dev/null 2>&1; then
    fail "ERROR: python3 (3.12+) is required for local setup/tests."
    exit 1
  fi
  if ! command -v npm >/dev/null 2>&1; then
    fail "ERROR: npm (Node 22+) is required for local setup/tests."
    exit 1
  fi

  echo "Installing backend dependencies (backend/.venv)..."
  if [[ ! -x "$SCRIPT_DIR/backend/.venv/bin/python" ]]; then
    python3 -m venv "$SCRIPT_DIR/backend/.venv"
  fi
  "$SCRIPT_DIR/backend/.venv/bin/pip" install -q -r "$SCRIPT_DIR/backend/requirements.txt"

  echo "Installing frontend dependencies (frontend/node_modules)..."
  npm --prefix "$SCRIPT_DIR/frontend" install --no-audit --no-fund

  if command -v git >/dev/null 2>&1 && git -C "$SCRIPT_DIR" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    git -C "$SCRIPT_DIR" config core.hooksPath .githooks 2>/dev/null || true
  fi

  ok "Local dependencies ready."
}

run_tests() {
  install_local_deps
  echo "Running PII & security check..."
  python3 "$SCRIPT_DIR/.githooks/test_repo_security.py" --scan-all
  echo "Running backend pytest..."
  local tmp_data
  tmp_data="$(mktemp -d)"
  (
    trap 'rm -rf "$tmp_data"' EXIT
    cd "$SCRIPT_DIR/backend"
    DATA_DIR="$tmp_data" \
      DATABASE_URL="sqlite:///$tmp_data/test.db" \
      GMAIL_TOKEN_FILE="" \
      .venv/bin/python -m pytest tests/ -q
  )
  echo "Running frontend test, lint, and build..."
  (cd "$SCRIPT_DIR/frontend" && npm test && npm run lint && npm run build)
  ok "All tests, lint, and build checks passed."
}

check_docker() {
  if ! command -v docker >/dev/null 2>&1; then
    fail "ERROR: docker not found in PATH. Install Docker Engine / Docker Desktop first."
    exit 1
  fi
  if ! docker info >/dev/null 2>&1; then
    fail "ERROR: Cannot reach the Docker daemon. Start Docker and check your user permissions."
    exit 1
  fi
  if ! docker compose version >/dev/null 2>&1; then
    fail "ERROR: 'docker compose' (Compose v2) is not available."
    exit 1
  fi
}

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

probe_health() {
  local mode="$1"
  local url="$2"
  if [[ "$mode" == "EXTERNAL" ]]; then
    docker exec jobsearch-manager python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:3020/api/health', timeout=5)" >/dev/null 2>&1
  elif command -v curl >/dev/null 2>&1; then
    curl -sf --max-time 5 "$url" >/dev/null 2>&1
  elif command -v python3 >/dev/null 2>&1; then
    python3 -c "import sys, urllib.request; urllib.request.urlopen(sys.argv[1], timeout=5)" "$url" >/dev/null 2>&1
  else
    docker exec jobsearch-manager python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:3020/api/health', timeout=5)" >/dev/null 2>&1
  fi
}

health_check() {
  local mode="$1"
  local port="${JOBSEARCH_PORT:-3020}"
  local url="http://127.0.0.1:${port}/api/health"
  echo ""
  if [[ "$mode" == "EXTERNAL" ]]; then
    echo "Waiting for API health (in-container :3020/api/health)..."
  else
    echo "Waiting for API health ($url)..."
  fi

  local ready=false
  local restarts_before restarts_prev restarts_now
  restarts_before="$(docker inspect -f '{{.RestartCount}}' jobsearch-manager 2>/dev/null || echo 0)"
  restarts_prev="$restarts_before"

  for _ in 1 2 3 4 5 6 7 8 9 10; do
    if probe_health "$mode" "$url"; then
      ready=true
      break
    fi
    restarts_now="$(docker inspect -f '{{.RestartCount}}' jobsearch-manager 2>/dev/null || echo 0)"
    if [[ "$restarts_now" =~ ^[0-9]+$ && "$restarts_now" -ge 2 \
      && "$restarts_now" != "$restarts_before" && "$restarts_now" != "$restarts_prev" ]]; then
      warn "Container is crash-looping (restart #${restarts_now}) — showing recent logs:"
      break
    fi
    restarts_prev="$restarts_now"
    sleep 2
  done

  if $ready; then
    ok "API health: OK"
  else
    echo ""
    echo "--- last container log lines ---"
    docker logs jobsearch-manager --tail 40 2>&1 | sed 's/^/  /' || true
    fail "API health check failed — see container logs above."
    exit 1
  fi
}

SETUP_ONLY=false
RUN_TEST=false
PULL=false
DOWN=false
PASSTHROUGH=()

while [[ $# -gt 0 ]]; do
  case "$1" in
    --setup)
      SETUP_ONLY=true
      shift
      ;;
    --test)
      RUN_TEST=true
      shift
      ;;
    --pull)
      PULL=true
      shift
      ;;
    --down)
      DOWN=true
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      PASSTHROUGH+=("$1")
      shift
      ;;
  esac
done

if $SETUP_ONLY; then
  install_local_deps
  echo ""
  echo "Start local dev servers:"
  echo "  Backend:  cd backend && .venv/bin/uvicorn app.main:app --reload"
  echo "  Frontend: cd frontend && npm run dev"
  exit 0
fi

load_env_preserving_caller() {
  local env_file="$1"
  [[ -f "$env_file" ]] || return 0
  local _saved_keys=()
  local _saved_vals=()
  local _k _i
  while IFS= read -r _k; do
    [[ "$_k" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || continue
    case "$_k" in
      BASH_*|EUID|UID|PPID|SHLVL|PWD|OLDPWD|_) continue ;;
    esac
    _saved_keys+=("$_k")
    _saved_vals+=("${!_k}")
  done < <(compgen -e)

  set -a
  # shellcheck disable=SC1090
  source "$env_file"
  set +a

  for _i in "${!_saved_keys[@]}"; do
    export "${_saved_keys[$_i]}=${_saved_vals[$_i]}"
  done
}

bootstrap_files
load_env_preserving_caller "$SCRIPT_DIR/.env"

check_docker

style="$(printf '%s' "${CADDY_STYLE:-STANDALONE}" | tr '[:lower:]' '[:upper:]')"
case "$style" in
  EXTERNAL)
    compose_args=(-f docker-compose.yml)
    echo "Caddy: shared infrastructure (EXTERNAL)"
    if ! docker network inspect media-network >/dev/null 2>&1; then
      fail "ERROR: Docker network 'media-network' not found."
      echo "Start your external proxy stack first, or set CADDY_STYLE=STANDALONE in .env." >&2
      exit 1
    fi
    ;;
  STANDALONE)
    compose_args=(-f docker-compose.yml -f docker-compose.standalone.yml)
    echo "Caddy: bundled (caddy/Caddyfile)"
    ;;
  *)
    fail "ERROR: Unknown CADDY_STYLE=$style (use STANDALONE or EXTERNAL in .env)"
    exit 1
    ;;
esac

# Pass-through mode for docker compose subcommands (ps, logs, down, etc.)
if [[ ${#PASSTHROUGH[@]} -gt 0 ]]; then
  echo "Compose: ${compose_args[*]} ${PASSTHROUGH[*]}"
  if [[ " ${PASSTHROUGH[*]} " == *" up "* ]]; then
    remove_orphaned_container_conflicts
  fi
  exec docker compose "${compose_args[@]}" "${PASSTHROUGH[@]}"
fi

if $RUN_TEST; then
  run_tests
fi

if $DOWN; then
  echo "Stopping existing containers..."
  docker compose "${compose_args[@]}" down
fi

if $PULL; then
  echo "Pulling base images..."
  docker compose "${compose_args[@]}" pull
fi

remove_orphaned_container_conflicts
echo "Building and starting Job Search Manager..."
docker compose "${compose_args[@]}" up -d --build
docker compose "${compose_args[@]}" ps

health_check "$style"

port="${JOBSEARCH_PORT:-3020}"
echo ""
echo "========================================"
echo "Deployment complete"
echo "========================================"
echo "Local:  http://localhost:${port}"
if [[ -n "${PUBLIC_URL:-}" ]]; then
  echo "Public: ${PUBLIC_URL}"
fi
echo "Logs:   ./deploy.sh logs -f"
echo "Stop:   ./deploy.sh down"
