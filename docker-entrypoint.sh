#!/bin/bash
set -e

# Make the src packages importable at runtime. The editable install is built from a stub before the
# source is copied (Dockerfile layer-cache trick), so its resolution is unreliable for ad-hoc
# commands like the db-init below; src on PYTHONPATH is deterministic and matches the test config.
export PYTHONPATH="/app/src${PYTHONPATH:+:$PYTHONPATH}"

if [ -n "$YASUKI_DATABASE_URL" ]; then
    DB_URL="$YASUKI_DATABASE_URL"
elif [ -n "$DATABASE_URL" ]; then
    DB_URL="$DATABASE_URL"
else
    DB_URL=""
fi

export YASUKI_DATABASE_URL="$DB_URL"

if [ -z "$DB_URL" ]; then
    echo "WARNING: No database URL configured."
    echo "  Set DATABASE_URL or YASUKI_DATABASE_URL."
    echo "  On Railway: add a PostgreSQL service, then set"
    echo "    DATABASE_URL = \${{Postgres.DATABASE_URL}}"
    echo "  on your web service's Variables tab."
    echo ""
    echo "  DEBUG: YASUKI_DATABASE_URL='${YASUKI_DATABASE_URL:-(unset)}'"
    echo "  DEBUG: DATABASE_URL='${DATABASE_URL:-(unset)}'"
    echo ""
    echo "Skipping database initialization. Starting server anyway..."
    exec "$@"
fi

MASKED_URL=$(echo "$DB_URL" | sed -E 's|(://[^:]+:)[^@]+(@)|\1****\2|')
echo "Database URL: $MASKED_URL"

# The card database is rebuilt before the server starts, and only when the card data or the
# installer changed since the last rebuild. A failure exits here, so the deploy fails and the
# previous deployment keeps serving: the rebuild is one transaction, so its data is untouched.
echo "Checking the card database..."
pixi run -e prod python -u -c "
import time, sys, os
import psycopg
from yasuki_core.database import get_connection_string

db_url = get_connection_string()

for attempt in range(1, 16):
    try:
        conn = psycopg.connect(db_url)
        conn.close()
        print(f'[db-init] Database reachable (attempt {attempt})')
        break
    except psycopg.OperationalError as e:
        print(f'[db-init] Waiting for database... ({attempt}/15)')
        if attempt == 15:
            print(f'[db-init] Last error: {e}', file=sys.stderr)
        time.sleep(2)
else:
    print('[db-init] ERROR: Database not reachable after 15 attempts', file=sys.stderr)
    sys.exit(1)

from yasuki_core.install.install_db import main as install_main
sys.exit(install_main(['--dsn', db_url, '--if-changed']))
"

echo "Starting server..."
exec "$@"
