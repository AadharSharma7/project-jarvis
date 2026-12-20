#!/bin/sh
set -eu

cd "$(dirname "$0")"
docker compose -f compose.yaml -f compose.tracing.yaml up --build -d --wait

printf '%s\n' 'Jarvis: http://localhost:8765' 'Phoenix: http://localhost:6006'
