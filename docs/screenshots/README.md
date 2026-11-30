# Screenshots

These PNGs are produced by `gui/tests/screenshots.mjs` from a live server (the
`screenshots` job in `.github/workflows/ci.yml` runs it on every push to `main` and
commits the result). The README links to `home.png`, `solver.png`, `post.png`,
`solver-dark.png` and the other pages.

To make them locally:

```bash
python3 -m uvicorn gui.backend.server:app --port 8000 &
node gui/tests/screenshots.mjs http://127.0.0.1:8000
```
