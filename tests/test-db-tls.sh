#!/bin/sh
# Verify the real asyncpg migration and pool connections using a disposable PostgreSQL.
set -eu
cd "$(dirname "$0")/.."
app_image=$(docker compose images -q app)
: "${app_image:?Start the local Jarvis Compose stack first}"
fixture=$(mktemp -d)
test_id="jarvis-db-tls-${fixture##*/}"
network="$test_id-net"
cleanup() {
    docker rm -f "$test_id" >/dev/null 2>&1 || true
    docker network rm "$network" >/dev/null 2>&1 || true
    rm -rf "$fixture"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM

# The CA keys never leave the temporary directory. Only the disposable server
# certificate and its key are mounted into Postgres.
mkdir "$fixture/server" "$fixture/trust"
for ca in trusted unrelated; do
    openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj "/CN=Jarvis $ca test CA" \
        -addext basicConstraints=critical,CA:TRUE -keyout "$fixture/$ca.key" \
        -out "$fixture/trust/$ca.pem" 2>/dev/null
done
openssl req -new -newkey rsa:2048 -nodes -subj /CN=jarvis-test-db \
    -keyout "$fixture/server/server.key" -out "$fixture/server.csr" 2>/dev/null
printf '%s\n' 'subjectAltName=DNS:jarvis-test-db' 'extendedKeyUsage=serverAuth' > "$fixture/extensions"
openssl x509 -req -in "$fixture/server.csr" -CA "$fixture/trust/trusted.pem" \
    -CAkey "$fixture/trusted.key" -CAcreateserial -days 1 -extfile "$fixture/extensions" \
    -out "$fixture/server/server.crt" 2>/dev/null

docker network create --internal "$network" >/dev/null
docker run --rm -d --name "$test_id" --network "$network" \
    --network-alias jarvis-test-db --network-alias wrong-db-name \
    --tmpfs /var/lib/postgresql/data -v "$fixture/server:/fixture:ro" \
    -e POSTGRES_PASSWORD=local-tls-test postgres:16-alpine sh -ec '
        cp /fixture/server.* /tmp/
        chown postgres:postgres /tmp/server.key
        chmod 600 /tmp/server.key
        exec docker-entrypoint.sh postgres -c ssl=on \
            -c ssl_cert_file=/tmp/server.crt -c ssl_key_file=/tmp/server.key
    ' >/dev/null

docker run --rm -i --network "$network" -v "$fixture/trust:/trust:ro" \
    -e DATABASE_URL=postgresql://postgres:local-tls-test@jarvis-test-db/postgres \
    -e JARVIS_DB_CA_FILE=/trust/trusted.pem -e AWS_EXECUTION_ENV=AWS_ECS_FARGATE \
    "$app_image" python - <<'PY'
import asyncio
import os
import ssl
from unittest.mock import patch

import asyncpg
from jarvis.database import connection_options
from jarvis.migrate import main as migrate


async def check():
    async with asyncio.timeout(45):
        while True:
            try:
                await migrate()
                break
            except (ConnectionRefusedError, asyncpg.CannotConnectNowError):
                await asyncio.sleep(.25)
    async with asyncpg.create_pool(**connection_options(), min_size=1, max_size=1) as pool:
        assert await pool.fetchval("SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid()")
    print("Migration completed and Postgres confirmed TLS on the app pool connection.")
    for label, variables in (
        ("untrusted CA", {"JARVIS_DB_CA_FILE": "/trust/unrelated.pem"}),
        ("hostname mismatch", {"DATABASE_URL": os.environ["DATABASE_URL"].replace("jarvis-test-db", "wrong-db-name")}),
    ):
        with patch.dict(os.environ, variables):
            try:
                conn = await asyncpg.connect(**connection_options())
            except ssl.SSLCertVerificationError:
                print(f"Rejected {label}.")
            else:
                await conn.close()
                raise AssertionError(f"Accepted {label}")
    with patch.dict(os.environ, JARVIS_DB_CA_FILE=""):
        try:
            connection_options()
        except ValueError:
            print("Refused hosted startup without a CA.")
        else:
            raise AssertionError("Accepted missing CA.")

asyncio.run(check())
PY
