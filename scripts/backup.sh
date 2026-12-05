#!/usr/bin/env bash
# VeriFiscale production backup: database dump + filestore archive, dated.
#
#   scripts/backup.sh                  # into BACKUP_DIR (.env), else ../verifiscale-backups
#   scripts/backup.sh /mnt/backups     # into another folder
#
# Writes <folder>/<YYYYMMDD-HHMMSS>/ with:
#   db.dump            pg_dump, custom format (restore with pg_restore)
#   filestore.tar.gz   the files of the database (attachments, uploads)
#   SHA256SUMS         checksums of both
# Old backups are deleted only when BACKUP_KEEP_DAYS is set (days to keep).
# Restore: docs/DEPLOYMENT.md. Run it from cron and copy the folder off the server.
set -euo pipefail

cd "$(dirname "$0")/.."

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
fi

db=$(env_value ODOO_DB verifiscale)
case "$db" in
    "" | *[!A-Za-z0-9_-]*)
        echo "Invalid database name in ODOO_DB." >&2
        exit 1
        ;;
esac
root=${1:-$(env_value BACKUP_DIR ../verifiscale-backups)}
keep=$(env_value BACKUP_KEEP_DAYS 0)
stamp=$(date +%Y%m%d-%H%M%S)
dest="$root/$stamp"

umask 077
mkdir -p "$dest"

echo "Database $db -> $dest/db.dump"
"${compose[@]}" exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -Fc "$1"' sh "$db" > "$dest/db.dump"

# The filestore is read after the dump: Odoo only adds files, so the archive
# holds every file the dump refers to.
echo "Filestore -> $dest/filestore.tar.gz"
"${compose[@]}" run --rm --no-deps -T --entrypoint sh odoo -c \
    'mkdir -p "/var/lib/odoo/filestore/$1" && tar -C /var/lib/odoo -czf - "filestore/$1"' sh "$db" \
    > "$dest/filestore.tar.gz"

echo "Checking the backup"
"${compose[@]}" exec -T db pg_restore --list < "$dest/db.dump" > /dev/null
tar -tzf - < "$dest/filestore.tar.gz" > /dev/null
(cd "$dest" && sha256sum db.dump filestore.tar.gz > SHA256SUMS)

if [ "$keep" -gt 0 ] 2> /dev/null; then
    echo "Deleting backups older than $keep days in $root"
    find "$root" -mindepth 1 -maxdepth 1 -type d \
        -name '20[0-9][0-9][01][0-9][0-3][0-9]-[0-2][0-9][0-5][0-9][0-5][0-9]' \
        -mtime "+$keep" -print -exec rm -r -- {} +
fi

echo "Backup done: $dest"
du -sh "$dest" | cut -f1
