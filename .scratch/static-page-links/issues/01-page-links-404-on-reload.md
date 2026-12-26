# Page links in single-page apps give a 404 on reload

Status: needs-triage

## Problem

In a static app with client-side routes, opening or reloading a page such as `/about` gives a 404. Links clicked inside the app work, because the browser never asks the server for that page.

`nookd/static_server.py` only serves files that exist. A single-page app has one `index.html` and expects the server to return it for its other routes.

## What a fix needs

- A deploy setting for `type: static` that returns `index.html` for unknown pages. The name isn't decided.
- It must be off by default, so plain HTML sites keep their real 404s.
- Missing files such as `/assets/old.js` should probably still give a 404. This isn't decided.
- Decide whether the starter for Vite projects turns it on.

## Background

Left out of the change that gives Vite projects a starter that builds before publishing.

## Comments
