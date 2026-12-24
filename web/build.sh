#!/bin/bash
# Builds the interface into web/dist. Uses Docker, so Node isn't needed on this Mac.
set -e
cd "$(dirname "$0")"
docker run --rm -v "$PWD:/app" -v nook-web-modules:/app/node_modules -w /app node:22-bookworm-slim sh -c '
  cmp -s package-lock.json node_modules/.nook-lock || { npm ci --ignore-scripts --no-fund --no-audit --loglevel=error && cp package-lock.json node_modules/.nook-lock; }
  npm run build --silent'
