#!/bin/sh
# Fast tier: no model calls. Usage: sh tests/fast/run.sh   (on Windows: bun tests/fast/run.ts)
cd "$(dirname "$0")/../.." || exit 2
if command -v node >/dev/null 2>&1; then exec node --no-warnings tests/fast/run.ts "$@"; fi
exec bun tests/fast/run.ts "$@"
