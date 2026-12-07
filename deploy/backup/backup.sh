#!/usr/bin/env bash
# Stockwright backup: PostgreSQL custom-format dump + the artifact directory, with a manifest and checksums.
#
# Usage: backup.sh [--output-dir DIR] [--artifact-dir DIR|--no-artifacts] [--keep-days N]
#
# Connection (libpq): PGHOST, PGPORT, PGUSER, PGDATABASE and PGPASSWORD (POSTGRES_PASSWORD is accepted as a
# fallback for PGPASSWORD), or STOCKWRIGHT_BACKUP_DATABASE_URL as a full postgresql:// URL. Use a superuser:
# every tenant table has FORCE ROW LEVEL SECURITY, so the owner role would dump them empty or fail.
#
# Settings (flags override):
#   STOCKWRIGHT_BACKUP_DIR            output directory (default /backups)
#   STOCKWRIGHT_BACKUP_ARTIFACT_DIR   artifact directory to archive (default: none)
#   STOCKWRIGHT_BACKUP_KEEP_DAYS      delete backups older than N days after a successful run (default 14; 0 keeps all)
#
# Result: <output>/<UTC timestamp>/ with database.dump, artifacts.tar.gz (when an artifact directory is given),
# MANIFEST and SHA256SUMS. The directory is written as .partial-<timestamp> and renamed only when complete, so a
# directory without the prefix is always a finished backup. The final path is printed on stdout.
set -Eeuo pipefail
umask 077

die() {
    printf 'backup: %s\n' "$*" >&2
    exit 1
}

usage() {
    sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'
}

output_dir="${STOCKWRIGHT_BACKUP_DIR:-/backups}"
artifact_dir="${STOCKWRIGHT_BACKUP_ARTIFACT_DIR:-}"
keep_days="${STOCKWRIGHT_BACKUP_KEEP_DAYS:-14}"

while (($# > 0)); do
    case "$1" in
        --output-dir) output_dir="${2:?--output-dir needs a value}"; shift 2 ;;
        --artifact-dir) artifact_dir="${2:?--artifact-dir needs a value}"; shift 2 ;;
        --no-artifacts) artifact_dir=""; shift ;;
        --keep-days) keep_days="${2:?--keep-days needs a value}"; shift 2 ;;
        -h | --help) usage; exit 0 ;;
        *) die "unknown argument: $1 (see --help)" ;;
    esac
done

[[ "$keep_days" =~ ^[0-9]+$ ]] || die "--keep-days must be a non-negative integer, got '$keep_days'"
command -v pg_dump >/dev/null || die "pg_dump not found on PATH"
command -v pg_restore >/dev/null || die "pg_restore not found on PATH"
command -v psql >/dev/null || die "psql not found on PATH"

if [[ -z "${PGPASSWORD:-}" && -n "${POSTGRES_PASSWORD:-}" ]]; then
    export PGPASSWORD="$POSTGRES_PASSWORD"
fi
database="${STOCKWRIGHT_BACKUP_DATABASE_URL:-${PGDATABASE:-}}"
[[ -n "$database" ]] || die "set PGDATABASE (with PGHOST/PGUSER/PGPASSWORD) or STOCKWRIGHT_BACKUP_DATABASE_URL"

sha256_of() {
    if command -v sha256sum >/dev/null; then
        sha256sum "$@"
    else
        shasum -a 256 "$@"
    fi
}

mkdir -p "$output_dir"
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
final="$output_dir/$stamp"
work="$output_dir/.partial-$stamp"
[[ ! -e "$final" && ! -e "$work" ]] || die "a backup named $stamp already exists in $output_dir"
mkdir "$work"
cleanup() {
    rm -rf -- "$work"
}
trap cleanup EXIT

query() {
    psql --no-psqlrc --no-password --quiet --tuples-only --no-align --set ON_ERROR_STOP=1 \
        --dbname="$database" --command="$1"
}

server_version="$(query 'SHOW server_version')" || die "cannot connect to the database"
database_name="$(query 'SELECT current_database()')"
# Two queries: PostgreSQL resolves every table of a statement when it parses it, so a single query that reads
# alembic_version fails outright on a database that was never migrated instead of answering 'none'.
revision="none"
if [[ "$(query "SELECT to_regclass('public.alembic_version') IS NOT NULL")" == "t" ]]; then
    revision="$(query "SELECT coalesce(max(version_num), 'none') FROM alembic_version")"
fi

# Dump to stdout so pg_dump may run anywhere (container, remote host); custom format, compressed.
pg_dump --no-password --format=custom --compress=6 --dbname="$database" >"$work/database.dump" \
    || die "pg_dump failed"
# A readable table of contents proves the archive is complete and not truncated.
pg_restore --list <"$work/database.dump" >"$work/toc.txt" || die "the dump is not a readable archive"
toc_entries="$(grep -cv '^;' "$work/toc.txt" || true)"
rm -f -- "$work/toc.txt"

files=(database.dump)
artifacts="absent"
if [[ -n "$artifact_dir" ]]; then
    # A missing directory means a wrong path or a volume the application never initialised: refuse rather than
    # silently produce a backup without artifacts (pass --no-artifacts to skip them deliberately).
    [[ -d "$artifact_dir" ]] || die "artifact directory $artifact_dir does not exist (use --no-artifacts to skip)"
    tar -C "$artifact_dir" -czf "$work/artifacts.tar.gz" . || die "archiving $artifact_dir failed"
    files+=(artifacts.tar.gz)
    artifacts="artifacts.tar.gz"
fi

{
    printf 'format=stockwright-backup/1\n'
    printf 'created_at=%s\n' "$stamp"
    printf 'database=%s\n' "$database_name"
    printf 'server_version=%s\n' "$server_version"
    printf 'pg_dump_version=%s\n' "$(pg_dump --version)"
    printf 'alembic_revision=%s\n' "$revision"
    printf 'toc_entries=%s\n' "$toc_entries"
    printf 'artifacts=%s\n' "$artifacts"
} >"$work/MANIFEST"
files+=(MANIFEST)
(cd "$work" && sha256_of "${files[@]}" >SHA256SUMS)

mv -- "$work" "$final"
trap - EXIT

if ((keep_days > 0)); then
    # Only finished backups (timestamp-named directories) are candidates; partial runs are never touched here.
    find "$output_dir" -mindepth 1 -maxdepth 1 -type d -name '[0-9]*T[0-9]*Z' -mtime "+$keep_days" \
        -exec rm -rf -- {} +
fi

printf '%s\n' "$final"
