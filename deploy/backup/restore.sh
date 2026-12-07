#!/usr/bin/env bash
# Stockwright restore: verify a backup made by backup.sh and load it into an empty, bootstrapped database.
#
# Usage: restore.sh BACKUP_DIR [--artifact-dir DIR|--no-artifacts]
#
# Target connection (libpq): PGHOST, PGPORT, PGUSER, PGDATABASE and PGPASSWORD (POSTGRES_PASSWORD accepted as a
# fallback), or STOCKWRIGHT_RESTORE_DATABASE_URL. Connect as a superuser to the TARGET database.
#
# Preconditions, all checked before anything is written:
#   * SHA256SUMS matches every file in the backup;
#   * the roles stockwright_owner, stockwright_app and stockwright_api exist on the target server, i.e.
#     deploy/postgres/init.sql has been run in the target database (roles are cluster-wide and not in the dump);
#   * the target database has no tables, sequences or views in the public schema (never restores over data);
#   * the artifact directory (STOCKWRIGHT_RESTORE_ARTIFACT_DIR or --artifact-dir) is missing or empty.
#
# The database is restored in a single transaction with ownership, grants, RLS policies and FORCE ROW LEVEL
# SECURITY exactly as dumped; a failure leaves the target database unchanged. Afterwards the Alembic revision
# is compared with the manifest.
set -Eeuo pipefail
umask 027

die() {
    printf 'restore: %s\n' "$*" >&2
    exit 1
}

usage() {
    sed -n '2,19p' "$0" | sed 's/^# \{0,1\}//'
}

backup_dir=""
artifact_dir="${STOCKWRIGHT_RESTORE_ARTIFACT_DIR:-}"

while (($# > 0)); do
    case "$1" in
        --artifact-dir) artifact_dir="${2:?--artifact-dir needs a value}"; shift 2 ;;
        --no-artifacts) artifact_dir=""; shift ;;
        -h | --help) usage; exit 0 ;;
        -*) die "unknown option: $1 (see --help)" ;;
        *)
            [[ -z "$backup_dir" ]] || die "only one BACKUP_DIR may be given"
            backup_dir="$1"
            shift
            ;;
    esac
done

[[ -n "$backup_dir" ]] || die "BACKUP_DIR is required (see --help)"
[[ -d "$backup_dir" ]] || die "backup directory $backup_dir does not exist"
for required in database.dump MANIFEST SHA256SUMS; do
    [[ -f "$backup_dir/$required" ]] || die "$backup_dir is not a complete backup (missing $required)"
done
command -v pg_restore >/dev/null || die "pg_restore not found on PATH"
command -v psql >/dev/null || die "psql not found on PATH"

if [[ -z "${PGPASSWORD:-}" && -n "${POSTGRES_PASSWORD:-}" ]]; then
    export PGPASSWORD="$POSTGRES_PASSWORD"
fi
database="${STOCKWRIGHT_RESTORE_DATABASE_URL:-${PGDATABASE:-}}"
[[ -n "$database" ]] || die "set PGDATABASE (with PGHOST/PGUSER/PGPASSWORD) or STOCKWRIGHT_RESTORE_DATABASE_URL"

manifest_value() {
    sed -n "s/^$1=//p" "$backup_dir/MANIFEST" | head -n 1
}

[[ "$(manifest_value format)" == "stockwright-backup/1" ]] || die "unsupported backup format in MANIFEST"

# 1. Integrity.
# Only -c: GNU coreutils, busybox (postgres alpine images) and macOS shasum all support it.
if command -v sha256sum >/dev/null; then
    (cd "$backup_dir" && sha256sum -c SHA256SUMS >/dev/null) || die "checksum verification failed"
else
    (cd "$backup_dir" && shasum -a 256 -c SHA256SUMS >/dev/null) || die "checksum verification failed"
fi
artifacts="$(manifest_value artifacts)"
if [[ "$artifacts" == "artifacts.tar.gz" ]]; then
    grep -q ' artifacts.tar.gz$' "$backup_dir/SHA256SUMS" || die "artifacts.tar.gz is not covered by SHA256SUMS"
fi

query() {
    psql --no-psqlrc --no-password --quiet --tuples-only --no-align --set ON_ERROR_STOP=1 \
        --dbname="$database" --command="$1"
}

# 2. Target checks.
roles="$(query "SELECT count(*) FROM pg_roles
                WHERE rolname IN ('stockwright_owner', 'stockwright_app', 'stockwright_api')")" \
    || die "cannot connect to the target database"
[[ "$roles" == "3" ]] || die "the Stockwright roles are missing on the target server: run deploy/postgres/init.sql first"
existing="$(query "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                   WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'S', 'v', 'm', 'f')")"
[[ "$existing" == "0" ]] || die "the target database is not empty ($existing relations in public); restore into a fresh database"

restore_artifacts=false
if [[ -n "$artifact_dir" && "$artifacts" == "artifacts.tar.gz" ]]; then
    if [[ -d "$artifact_dir" ]] && [[ -n "$(ls -A "$artifact_dir")" ]]; then
        die "artifact directory $artifact_dir is not empty"
    fi
    restore_artifacts=true
fi

# 3. Database: one transaction, stop at the first error.
pg_restore --no-password --exit-on-error --single-transaction --dbname="$database" <"$backup_dir/database.dump" \
    || die "pg_restore failed; the target database was left unchanged"

# 4. Artifacts.
if [[ "$restore_artifacts" == true ]]; then
    mkdir -p "$artifact_dir"
    tar -C "$artifact_dir" -xzf "$backup_dir/artifacts.tar.gz" || die "extracting artifacts failed"
fi

# 5. Post-check.
expected="$(manifest_value alembic_revision)"
# Two queries, as in backup.sh: a single statement that reads alembic_version fails on a database without it.
actual="none"
if [[ "$(query "SELECT to_regclass('public.alembic_version') IS NOT NULL")" == "t" ]]; then
    actual="$(query "SELECT coalesce(max(version_num), 'none') FROM alembic_version")"
fi
[[ "$actual" == "$expected" ]] || die "restored revision '$actual' does not match the manifest ('$expected')"

printf 'restored %s into %s (alembic revision %s, artifacts: %s)\n' \
    "$(manifest_value created_at)" "$(query 'SELECT current_database()')" "$actual" \
    "$([[ "$restore_artifacts" == true ]] && echo restored || echo skipped)"
