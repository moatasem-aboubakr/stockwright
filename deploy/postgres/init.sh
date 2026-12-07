#!/usr/bin/env bash
# Docker entrypoint hook for the official postgres image: bootstraps Stockwright roles on first start.
#
# Mount this file as /docker-entrypoint-initdb.d/10-stockwright.sh and init.sql at
# /opt/stockwright/init.sql (NOT inside docker-entrypoint-initdb.d, where the entrypoint would run it without
# its inputs). Required environment: STOCKWRIGHT_OWNER_PASSWORD, STOCKWRIGHT_API_PASSWORD.
# Passwords are read with psql's \getenv so they never appear on a command line, and the result rows of the
# set_config calls (the passwords themselves) go to /dev/null so they never reach the container log.
set -euo pipefail

: "${STOCKWRIGHT_OWNER_PASSWORD:?STOCKWRIGHT_OWNER_PASSWORD must be set}"
: "${STOCKWRIGHT_API_PASSWORD:?STOCKWRIGHT_API_PASSWORD must be set}"
init_sql="${STOCKWRIGHT_INIT_SQL:-/opt/stockwright/init.sql}"

psql -v ON_ERROR_STOP=1 --no-psqlrc --username "${POSTGRES_USER}" --dbname "${POSTGRES_DB}" <<EOSQL
\getenv owner_password STOCKWRIGHT_OWNER_PASSWORD
\getenv api_password STOCKWRIGHT_API_PASSWORD
\o /dev/null
SELECT set_config('stockwright.owner_password', :'owner_password', false);
SELECT set_config('stockwright.api_password', :'api_password', false);
\o
\i ${init_sql}
EOSQL
