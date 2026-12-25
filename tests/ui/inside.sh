#!/bin/bash
# The part of the browser tests that runs in the Playwright container, for run.sh and for Nook's own pipeline.
# It needs Nook's Python packages in tests/ui/.deps.
set -e
cd "$(dirname "$0")/../.."
export NOOK_SOURCE="$PWD" PYTHONDONTWRITEBYTECODE=1
mkdir -p /w /shots
cp tests/ui/*.ts tests/ui/package.json /w/; cd /w
[ -d node_modules/@playwright/test ] || npm install --ignore-scripts --no-fund --no-audit --loglevel=error
exec npx playwright test "$@"
