#!/usr/bin/env bash
# Builds the schema on a fresh, DISPOSABLE PostgreSQL database:
# Alembic migrations + stored functions.
# Requires DATABASE_URL (postgresql+asyncpg://...) and psql on PATH.
set -euo pipefail

: "${DATABASE_URL:?DATABASE_URL must be set}"

# Safety: only ever touch a local / CI database.
HOST_PART="${DATABASE_URL#*@}"
HOST="${HOST_PART%%[:/]*}"
case "$HOST" in
  localhost|127.0.0.1|postgres) ;;
  *) echo "Refusing to run: DB host '$HOST' is not local/CI." >&2; exit 1 ;;
esac

# alembic/env.py prefers DIRECT_URL (and loads .env). Force it to the test DB so a
# developer's .env can never redirect migrations to a real database.
export DIRECT_URL="$DATABASE_URL"

PSQL_URL="${DATABASE_URL/postgresql+asyncpg:/postgresql:}"
PSQL_URL="${PSQL_URL%%\?*}"

echo "==> Running Alembic migrations on $HOST"
python -m alembic upgrade head

echo "==> Applying stored procedures"
for f in src/infrastructure/storedProcedures/*.sql; do
  echo "    $f"
  psql "$PSQL_URL" -v ON_ERROR_STOP=1 -q -f "$f"
done
echo "==> Database ready"
