#!/usr/bin/env python3
"""Export the legacy VerifiScale app (FastAPI + PostgreSQL) to one archive.

The archive is the input of the Odoo wizard *Configuration > Import Legacy
Data* (model ``verifiscale.legacy.import.wizard``). See docs/DEPLOYMENT.md.

Standalone: needs Python 3.9+ and ``psycopg2`` or ``psycopg`` (v3), nothing from
the old application. It runs as is inside the old ``api`` container, where
``DATABASE_URL`` and ``STORAGE_LOCAL_DIR`` are already set::

    docker compose -f docker-compose.prod.yml cp legacy_export.py api:/tmp/
    docker compose -f docker-compose.prod.yml exec api \
        python /tmp/legacy_export.py --output /tmp/legacy_export.zip

Settings (environment variable, or the option when there is one):

* ``LEGACY_DATABASE_URL`` or ``DATABASE_URL`` (``--dsn``): PostgreSQL URL of
  the old database. Prefer the environment: options show in the process list.
* ``LEGACY_STORAGE_DIR`` or ``STORAGE_LOCAL_DIR`` (``--storage-dir``): folder
  of the uploaded files when the old app stores them on disk (its production
  setup).
* ``LEGACY_MINIO_ENDPOINT`` / ``_BUCKET`` / ``_ACCESS_KEY`` / ``_SECRET_KEY`` /
  ``_SECURE`` (or the same names without ``LEGACY_``): object storage, when
  the files are in MinIO. The keys are read from the environment only.

Without storage settings the files are skipped and the manifest says so.

The database is only read: one ``REPEATABLE READ READ ONLY`` transaction.
Passwords hashes and invitation tokens are never exported. Credentials are
never written to the archive or to the log.

Archive layout (zip)::

    manifest.json              format, date, row counts, notes
    tables/<table>.json        one JSON array per table, one row per line
    tables/gl_lines.json       journal_entry_lines joined to their entry
    files.json                 storage key -> member, size, sha256; missing keys
    files/NNNNNN_<name>        the uploaded files
"""

import argparse
import datetime
import hashlib
import hmac
import json
import logging
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

FORMAT = "verifiscale-legacy-export"
FORMAT_VERSION = 1
FETCH_ROWS = 5000

# Never exported: secrets that have no use in Odoo.
EXCLUDED_COLUMNS = {
    "users": {"password_hash"},
    "org_invitations": {"token"},
}
# Exported joined as tables/gl_lines.json instead (one self-contained row per line).
JOINED_TABLES = {"journal_entries", "journal_entry_lines"}
# Not data.
SKIPPED_TABLES = {"alembic_version"}
# Columns that hold the storage key of an uploaded file.
FILE_COLUMNS = ("storage_key", "storage_path", "convention_storage_path")

GL_LINES_SQL = """
    SELECT l.id, l.entry_id, e.dataset_id, e.piece_number, e.journal_code, e.entry_date,
           l.line_number, l.account_code, l.account_name, l.libelle, l.debit, l.credit,
           l.lettrage
      FROM journal_entry_lines l
      JOIN journal_entries e ON e.id = l.entry_id
      JOIN datasets d ON d.id = e.dataset_id
     ORDER BY d.uploaded_at, e.dataset_id, e.entry_date, e.piece_number, l.line_number, l.id
"""

_logger = logging.getLogger("legacy_export")


class ExportError(Exception):
    pass


# ------------------------------------------------------------------ database
def clean_dsn(dsn):
    """SQLAlchemy URLs name a driver (postgresql+psycopg://): libpq does not."""
    return re.sub(r"^postgres(?:ql)?\+\w+://", "postgresql://", dsn.strip())


def connect(dsn):
    """Autocommit connection with psycopg2 or psycopg 3, whichever is installed."""
    try:
        import psycopg2  # noqa: PLC0415

        conn = psycopg2.connect(dsn)
        conn.autocommit = True
        return conn
    except ImportError:
        pass
    try:
        import psycopg  # noqa: PLC0415
    except ImportError as exc:
        raise ExportError("Install psycopg2 (or psycopg): pip install psycopg2-binary") from exc
    return psycopg.connect(dsn, autocommit=True)


def quote(identifier):
    return '"' + identifier.replace('"', '""') + '"'


def list_tables(cur):
    cur.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = 'public' AND table_type = 'BASE TABLE' ORDER BY table_name"
    )
    return [row[0] for row in cur.fetchall()]


def list_columns(cur, table):
    cur.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = 'public' AND table_name = %s ORDER BY ordinal_position",
        (table,),
    )
    return [row[0] for row in cur.fetchall()]


def table_query(table, columns):
    """All rows of ``table`` in a stable order (datasets by upload date)."""
    selected = [c for c in columns if c not in EXCLUDED_COLUMNS.get(table, ())]
    order = [c for c in ("uploaded_at", "created_at", "id") if c in selected]
    if table == "trial_balance_lines":
        order = [c for c in ("dataset_id", "account_code", "id") if c in selected]
    sql = f"SELECT {', '.join(quote(c) for c in selected)} FROM {quote(table)}"  # noqa: S608
    if order:
        sql += " ORDER BY " + ", ".join(quote(c) for c in order)
    return sql


def dump_query(cur, archive, member, sql):
    """Stream the rows of ``sql`` as JSON (made by PostgreSQL) into ``member``."""
    cur.execute(
        f"DECLARE legacy_cur NO SCROLL CURSOR FOR SELECT row_to_json(t)::text FROM ({sql}) t"
    )  # noqa: S608
    count = 0
    with archive.open(member, "w", force_zip64=True) as out:
        out.write(b"[\n")
        while True:
            cur.execute(f"FETCH {FETCH_ROWS} FROM legacy_cur")
            rows = cur.fetchall()
            if not rows:
                break
            for (text,) in rows:
                out.write((",\n" if count else "").encode() + text.encode("utf-8"))
                count += 1
        out.write(b"\n]\n")
    cur.execute("CLOSE legacy_cur")
    return count


def file_keys(cur, tables):
    """Storage keys referenced by the database, in a stable order."""
    keys = {}
    for table in tables:
        columns = list_columns(cur, table)
        for column in FILE_COLUMNS:
            if column not in columns:
                continue
            cur.execute(
                f"SELECT {quote(column)} FROM {quote(table)} "  # noqa: S608
                f"WHERE {quote(column)} IS NOT NULL AND {quote(column)} <> ''"
            )
            for (key,) in cur.fetchall():
                keys.setdefault(key, table)
    return keys


# ------------------------------------------------------------------- storage
class LocalStorage:
    """Files on disk (STORAGE_LOCAL_DIR of the old app)."""

    label = "local folder"

    def __init__(self, directory):
        self.base = Path(directory).resolve()
        if not self.base.is_dir():
            raise ExportError(f"Storage folder not found: {self.base}")

    def get(self, key):
        path = (self.base / key).resolve()
        if self.base not in path.parents or not path.is_file():
            return None
        return path.read_bytes()


class MinioStorage:
    """Read objects from MinIO/S3 with a signed GET (AWS signature v4)."""

    label = "MinIO"

    def __init__(self, endpoint, bucket, access_key, secret_key, secure=False, region="us-east-1"):
        endpoint = re.sub(r"^https?://", "", endpoint).rstrip("/")
        self.host = endpoint
        self.base_url = f"{'https' if secure else 'http'}://{endpoint}"
        self.bucket = bucket
        self.access_key = access_key
        self._secret_key = secret_key
        self.region = region

    def _headers(self, path, now):
        amz_date = now.strftime("%Y%m%dT%H%M%SZ")
        day = now.strftime("%Y%m%d")
        payload_hash = hashlib.sha256(b"").hexdigest()
        canonical = "\n".join(
            [
                "GET",
                path,
                "",
                f"host:{self.host}\nx-amz-content-sha256:{payload_hash}\nx-amz-date:{amz_date}\n",
                "host;x-amz-content-sha256;x-amz-date",
                payload_hash,
            ]
        )
        scope = f"{day}/{self.region}/s3/aws4_request"
        to_sign = "\n".join(
            ["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical.encode()).hexdigest()]
        )
        key = ("AWS4" + self._secret_key).encode()
        for part in (day, self.region, "s3", "aws4_request"):
            key = hmac.new(key, part.encode(), hashlib.sha256).digest()
        signature = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
        return {
            "x-amz-date": amz_date,
            "x-amz-content-sha256": payload_hash,
            "Authorization": (
                f"AWS4-HMAC-SHA256 Credential={self.access_key}/{scope}, "
                f"SignedHeaders=host;x-amz-content-sha256;x-amz-date, Signature={signature}"
            ),
        }

    def get(self, key):
        path = "/" + urllib.parse.quote(f"{self.bucket}/{key}", safe="/-_.~")
        now = datetime.datetime.now(datetime.UTC)
        request = urllib.request.Request(self.base_url + path, headers=self._headers(path, now))  # noqa: S310
        try:
            with urllib.request.urlopen(request, timeout=120) as response:  # noqa: S310
                return response.read()
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            raise ExportError(f"MinIO answered HTTP {exc.code} for an object") from exc
        except urllib.error.URLError as exc:
            raise ExportError(f"MinIO is not reachable: {exc.reason}") from exc


def _env(*names):
    for name in names:
        value = os.environ.get(name)
        if value:
            return value
    return ""


def build_storages(args):
    storages = []
    directory = args.storage_dir or _env("LEGACY_STORAGE_DIR", "STORAGE_LOCAL_DIR")
    if directory:
        storages.append(LocalStorage(directory))
    endpoint = args.minio_endpoint or _env("LEGACY_MINIO_ENDPOINT", "MINIO_ENDPOINT")
    access_key = _env("LEGACY_MINIO_ACCESS_KEY", "MINIO_ACCESS_KEY", "MINIO_ROOT_USER")
    secret_key = _env("LEGACY_MINIO_SECRET_KEY", "MINIO_SECRET_KEY", "MINIO_ROOT_PASSWORD")
    if endpoint and access_key and secret_key:
        bucket = args.minio_bucket or _env("LEGACY_MINIO_BUCKET", "MINIO_BUCKET")
        if not bucket:
            raise ExportError("Set the MinIO bucket (LEGACY_MINIO_BUCKET or --minio-bucket).")
        secure = args.minio_secure or _env("LEGACY_MINIO_SECURE", "MINIO_SECURE").lower() in (
            "1",
            "true",
            "yes",
        )
        storages.append(MinioStorage(endpoint, bucket, access_key, secret_key, secure))
    elif endpoint:
        _logger.warning("MinIO endpoint given without access keys in the environment: ignored.")
    return storages


def member_name(index, key):
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", key.rsplit("/", 1)[-1])[-80:] or "file"
    return f"files/{index:06d}_{base}"


def export_files(archive, keys, storages, max_bytes):
    """Copy the uploaded files into the archive. Returns the files.json content."""
    index = {"files": {}, "missing": [], "too_large": [], "storage": [s.label for s in storages]}
    if not storages:
        return index
    for number, (key, table) in enumerate(sorted(keys.items()), start=1):
        content = None
        for storage in storages:
            content = storage.get(key)
            if content is not None:
                break
        if content is None:
            index["missing"].append({"key": key, "table": table})
            continue
        if max_bytes and len(content) > max_bytes:
            index["too_large"].append({"key": key, "table": table, "size": len(content)})
            continue
        member = member_name(number, key)
        archive.writestr(member, content)
        index["files"][key] = {
            "member": member,
            "size": len(content),
            "sha256": hashlib.sha256(content).hexdigest(),
        }
    return index


# ---------------------------------------------------------------------- main
def export(dsn, output, storages, skip_files=False, max_file_mb=0):
    conn = connect(clean_dsn(dsn))
    cur = conn.cursor()
    notes = []
    counts = {}
    partial = Path(str(output) + ".part")
    try:
        cur.execute("BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        cur.execute("SELECT current_database()")
        database = cur.fetchone()[0]
        _logger.info("Reading database %s (read-only snapshot)", database)
        tables = list_tables(cur)
        if "audit_cases" not in tables or "taxpayers" not in tables:
            raise ExportError("This database does not look like the legacy VerifiScale app.")
        alembic = None
        if "alembic_version" in tables:
            cur.execute("SELECT version_num FROM alembic_version")
            row = cur.fetchone()
            alembic = row[0] if row else None
        with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
            for table in tables:
                if table in SKIPPED_TABLES or table in JOINED_TABLES:
                    continue
                sql = table_query(table, list_columns(cur, table))
                counts[table] = dump_query(cur, archive, f"tables/{table}.json", sql)
                _logger.info("%-32s %8d rows", table, counts[table])
            if set(tables) >= JOINED_TABLES:
                counts["gl_lines"] = dump_query(cur, archive, "tables/gl_lines.json", GL_LINES_SQL)
                _logger.info("%-32s %8d rows", "gl_lines", counts["gl_lines"])
                notes.append(
                    "journal_entries and journal_entry_lines are exported joined as gl_lines."
                )
            keys = file_keys(cur, [t for t in tables if t not in SKIPPED_TABLES])
            if skip_files:
                files = {"files": {}, "missing": [], "too_large": [], "storage": []}
                notes.append(f"Files skipped on request ({len(keys)} referenced).")
            else:
                files = export_files(archive, keys, storages, max_file_mb * 1024 * 1024)
                if not storages:
                    notes.append(
                        f"Files skipped: no storage configured ({len(keys)} referenced). "
                        "Set LEGACY_STORAGE_DIR or the LEGACY_MINIO_* variables."
                    )
            files["referenced"] = len(keys)
            archive.writestr("files.json", json.dumps(files, indent=1, sort_keys=True))
            _logger.info(
                "files: %d copied, %d missing, %d too large, %d referenced",
                len(files["files"]),
                len(files["missing"]),
                len(files["too_large"]),
                len(keys),
            )
            notes.append("Password hashes and invitation tokens are not exported.")
            manifest = {
                "format": FORMAT,
                "version": FORMAT_VERSION,
                "exported_at": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"),
                "database": database,
                "alembic_version": alembic,
                "tables": counts,
                "files": {
                    "referenced": len(keys),
                    "included": len(files["files"]),
                    "missing": len(files["missing"]),
                    "too_large": len(files["too_large"]),
                },
                "notes": notes,
            }
            archive.writestr("manifest.json", json.dumps(manifest, indent=1, sort_keys=True))
        cur.execute("ROLLBACK")
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    finally:
        conn.close()
    partial.replace(output)
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dsn", help="PostgreSQL URL (default: LEGACY_DATABASE_URL, DATABASE_URL)")
    parser.add_argument("--output", "-o", help="archive to write (default: dated .zip)")
    parser.add_argument("--storage-dir", help="folder of the uploaded files (local storage)")
    parser.add_argument("--minio-endpoint", help="MinIO host:port (keys from the environment)")
    parser.add_argument("--minio-bucket", help="MinIO bucket")
    parser.add_argument("--minio-secure", action="store_true", help="use HTTPS for MinIO")
    parser.add_argument("--skip-files", action="store_true", help="export the data only")
    parser.add_argument(
        "--max-file-mb", type=int, default=0, help="skip files above this size (0: no limit)"
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stderr)
    dsn = args.dsn or _env("LEGACY_DATABASE_URL", "DATABASE_URL")
    if not dsn:
        parser.error("no database: set LEGACY_DATABASE_URL (or DATABASE_URL), or pass --dsn")
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    output = Path(args.output or f"verifiscale_legacy_export_{stamp}.zip")
    try:
        storages = [] if args.skip_files else build_storages(args)
        manifest = export(dsn, output, storages, args.skip_files, args.max_file_mb)
    except ExportError as exc:
        _logger.error("Export failed: %s", exc)
        return 1
    except Exception as exc:  # noqa: BLE001  database errors of either driver
        # The driver's message names the host and the user, never the password.
        _logger.error("Export failed: %s", str(exc).strip().splitlines()[0] if str(exc) else exc)
        return 1
    for note in manifest["notes"]:
        _logger.info("note: %s", note)
    _logger.info("Archive written: %s (%.1f MB)", output, output.stat().st_size / 1e6)
    return 0


if __name__ == "__main__":
    sys.exit(main())
