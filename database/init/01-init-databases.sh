#!/usr/bin/env bash
set -euo pipefail

# Initialize isolated PostgreSQL databases and roles for Project Sentinel:
# - sentinel: Owned by POSTGRES_USER; CONNECT revoked from PUBLIC
# - demo_shop: Owned by dedicated DEMO_SHOP_DB_USER role (no access to sentinel)

SENTINEL_DB="${SENTINEL_DB_NAME:-sentinel}"
DEMO_SHOP_DB="${DEMO_SHOP_DB_NAME:-demo_shop}"
DEMO_USER="${DEMO_SHOP_DB_USER:-demo_shop_app}"
DEMO_PASS="${DEMO_SHOP_DB_PASSWORD:?DEMO_SHOP_DB_PASSWORD must be set}"

escaped_demo_pass="${DEMO_PASS//\'/\'\'}"

psql -v ON_ERROR_STOP=1 --username "${POSTGRES_USER}" --dbname "${POSTGRES_DB:-postgres}" <<EOSQL
DO \$\$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '${DEMO_USER}') THEN
    CREATE ROLE "${DEMO_USER}" WITH LOGIN PASSWORD '${escaped_demo_pass}' NOSUPERUSER NOCREATEDB NOCREATEROLE;
  ELSE
    ALTER ROLE "${DEMO_USER}" WITH LOGIN PASSWORD '${escaped_demo_pass}' NOSUPERUSER NOCREATEDB NOCREATEROLE;
  END IF;
END
\$\$;
EOSQL

if ! psql -v ON_ERROR_STOP=1 --username "${POSTGRES_USER}" --dbname "${POSTGRES_DB:-postgres}" -tAc \
  "SELECT 1 FROM pg_database WHERE datname = '${SENTINEL_DB}'" | grep -q 1; then
  psql -v ON_ERROR_STOP=1 --username "${POSTGRES_USER}" --dbname "${POSTGRES_DB:-postgres}" -c \
    "CREATE DATABASE \"${SENTINEL_DB}\" OWNER \"${POSTGRES_USER}\";"
fi

if ! psql -v ON_ERROR_STOP=1 --username "${POSTGRES_USER}" --dbname "${POSTGRES_DB:-postgres}" -tAc \
  "SELECT 1 FROM pg_database WHERE datname = '${DEMO_SHOP_DB}'" | grep -q 1; then
  psql -v ON_ERROR_STOP=1 --username "${POSTGRES_USER}" --dbname "${POSTGRES_DB:-postgres}" -c \
    "CREATE DATABASE \"${DEMO_SHOP_DB}\" OWNER \"${DEMO_USER}\";"
else
  psql -v ON_ERROR_STOP=1 --username "${POSTGRES_USER}" --dbname "${POSTGRES_DB:-postgres}" -c \
    "ALTER DATABASE \"${DEMO_SHOP_DB}\" OWNER TO \"${DEMO_USER}\";"
fi

psql -v ON_ERROR_STOP=1 --username "${POSTGRES_USER}" --dbname "${POSTGRES_DB:-postgres}" <<EOSQL
REVOKE CONNECT ON DATABASE "${SENTINEL_DB}" FROM PUBLIC;
REVOKE ALL ON DATABASE "${SENTINEL_DB}" FROM "${DEMO_USER}";
GRANT CONNECT ON DATABASE "${SENTINEL_DB}" TO "${POSTGRES_USER}";
EOSQL

echo "Initialized isolated databases '${SENTINEL_DB}' and '${DEMO_SHOP_DB}' (owner '${DEMO_USER}')."
