#!/usr/bin/env bash
set -euo pipefail

# Initialize empty databases for Project Sentinel Phase 0:
# - sentinel: Sentinel platform database
# - demo_shop: Reserved empty database for Phase 1 Demo Shop
# No tables are created in Phase 0.

SENTINEL_DB="${SENTINEL_DB_NAME:-sentinel}"
DEMO_SHOP_DB="${DEMO_SHOP_DB_NAME:-demo_shop}"

create_db_if_missing() {
  local db_name="$1"
  if ! psql -v ON_ERROR_STOP=1 --username "${POSTGRES_USER}" --dbname "${POSTGRES_DB:-postgres}" -tAc \
    "SELECT 1 FROM pg_database WHERE datname = '${db_name}'" | grep -q 1; then
    psql -v ON_ERROR_STOP=1 --username "${POSTGRES_USER}" --dbname "${POSTGRES_DB:-postgres}" -c \
      "CREATE DATABASE \"${db_name}\" OWNER \"${POSTGRES_USER}\";"
    echo "Created database: ${db_name}"
  else
    echo "Database already exists: ${db_name}"
  fi
}

create_db_if_missing "${SENTINEL_DB}"
create_db_if_missing "${DEMO_SHOP_DB}"
