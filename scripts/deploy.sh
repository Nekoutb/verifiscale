#!/usr/bin/env bash
# VeriFiscale production upgrade (docs/DEPLOYMENT.md): pull the code, build the
# image, back up, upgrade the module, restart.
#
#   scripts/deploy.sh               # normal upgrade
#   scripts/deploy.sh --no-pull     # the code is already in place
#   scripts/deploy.sh --no-backup   # skip the backup (not advised)
#
# The first install is done by hand: see "First install" in docs/DEPLOYMENT.md.
set -euo pipefail

cd "$(dirname "$0")/.."

pull=1
backup=1
for arg in "$@"; do
    case "$arg" in
        --no-pull) pull=0 ;;
        --no-backup) backup=0 ;;
        -h | --help)
            sed -n '2,9p' "$0"
            exit 0
            ;;
        *)
            echo "Unknown option: $arg" >&2
            exit 2
            ;;
    esac
done

# Value of a key of .env (the shell environment wins), or the default.
env_value() {
    local value="${!1:-}"
    if [ -z "$value" ] && [ -f .env ]; then
        value=$(grep -E "^$1=" .env | tail -n 1 | cut -d= -f2- | tr -d '\r' || true)
    fi
    printf '%s' "${value:-$2}"
}

# COMPOSE_FILE set in the environment: Compose reads it by itself.
if [ -n "${COMPOSE_FILE:-}" ]; then
    compose=(docker compose)
else
    compose=(docker compose -f docker-compose.prod.yml)
    if [ ! -f .env ]; then
        echo "No .env file: copy .env.example to .env and fill it (docs/DEPLOYMENT.md)." >&2
        exit 1
    fi
fi

db=$(env_value ODOO_DB verifiscale)
case "$db" in
    "" | *[!A-Za-z0-9_-]*)
        echo "Invalid database name in ODOO_DB." >&2
        exit 1
        ;;
esac
previous=$(git rev-parse --short HEAD 2> /dev/null || echo unknown)

if [ "$pull" = 1 ]; then
    echo "== Pulling the code"
    git pull --ff-only
fi

echo "== Checking the configuration"
"${compose[@]}" config --quiet

echo "== Building the image"
"${compose[@]}" build odoo

echo "== Starting the database"
"${compose[@]}" up -d --wait db
exists=$("${compose[@]}" exec -T db sh -c \
    "psql -U \"\$POSTGRES_USER\" -d postgres -Atc \"SELECT 1 FROM pg_database WHERE datname = '$db'\"")
if [ "$exists" != 1 ]; then
    echo "Database $db does not exist yet: follow 'First install' in docs/DEPLOYMENT.md." >&2
    exit 1
fi

if [ "$backup" = 1 ]; then
    echo "== Backup"
    bash scripts/backup.sh
fi

echo "== Upgrading the module (Odoo is stopped meanwhile)"
"${compose[@]}" stop odoo
if ! "${compose[@]}" run --rm -T odoo odoo -u verifiscale --stop-after-init --no-http --workers=0; then
    echo "The upgrade failed. Odoo is stopped; the code before this run was $previous." >&2
    echo "Read the error above, then fix it or roll back (docs/DEPLOYMENT.md, Rollback)." >&2
    exit 1
fi

echo "== Restarting"
"${compose[@]}" up -d
for _ in $(seq 1 60); do
    if "${compose[@]}" exec -T odoo curl -fsS -o /dev/null http://127.0.0.1:8069/web/health \
        2> /dev/null; then
        echo "VeriFiscale is up ($previous -> $(git rev-parse --short HEAD 2> /dev/null || echo unknown))."
        exit 0
    fi
    sleep 5
done
echo "Odoo does not answer after 5 minutes. Read the logs:" >&2
echo "  docker compose -f docker-compose.prod.yml logs --tail 200 odoo" >&2
exit 1
