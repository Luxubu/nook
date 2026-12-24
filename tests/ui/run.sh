#!/bin/bash
# Drives the whole interface in Chrome, Safari's and Firefox's engines, against a throwaway Nook.
# Everything runs in a container, so it can't touch your repos, apps or files. Pictures go to $SHOTS.
set -e
cd "$(dirname "$0")/../.."
if ! cmp -s requirements.txt tests/ui/.deps/.made-from; then
  rm -rf tests/ui/.deps
  .venv/bin/python -m pip install -q --disable-pip-version-check --target tests/ui/.deps --platform "manylinux2014_$(uname -m | sed s/arm64/aarch64/)" --python-version 3.12 --only-binary=:all: -r requirements.txt
  cp requirements.txt tests/ui/.deps/.made-from
fi
shots="${SHOTS:-$(mktemp -d)}"; mkdir -p "$shots"
exec docker run --rm --init --ipc=host -v "$PWD:/nook:ro" -v "$shots:/shots" -v nook-ui-modules:/w/node_modules -e PYTHONDONTWRITEBYTECODE=1 -e WORKERS \
  mcr.microsoft.com/playwright:v1.63.0-noble bash -c '
  cp /nook/tests/ui/*.ts /nook/tests/ui/package.json /w/; cd /w
  [ -d node_modules/@playwright/test ] || npm install --ignore-scripts --no-fund --no-audit --loglevel=error
  npx playwright test "$@"' -- "$@"
