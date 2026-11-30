# Gui

OpenFOAM gui

This repository vendors the full source of **OpenFOAM v14** from
[openfoam.org](https://openfoam.org/download/source) so the GUI can be built
against a pinned, reproducible copy of the solver sources:

- `OpenFOAM-14/` — OpenFOAM 14 source tree (~17.6k files)
- `thirdparty/ThirdParty-14/` — matching third-party build scripts and sources
  (Scotch, Zoltan, …)

Both are the untouched `version-14` release archives; the exact commits,
download URLs and SHA-256 checksums are recorded in [SOURCE.md](SOURCE.md).
Licence: GPL-3.0-or-later (see `OpenFOAM-14/COPYING`).

## Documentation

- [`docs/STRUCTURE-OpenFOAM-14.md`](docs/STRUCTURE-OpenFOAM-14.md) — full map of the
  OpenFOAM v14 tree: top-level layout, `src/` library families, solver modules and
  utilities, case (`0/` `constant/` `system/`) structure, `etc/` environment and
  dictionary templates, the `wmake` build system, and ThirdParty.
- [`docs/tree-OpenFOAM-14.txt`](docs/tree-OpenFOAM-14.txt) — generated `tree -L 3`
  listing of both vendored trees.
- [`SOURCE.md`](SOURCE.md) — provenance and checksums of the vendored archives.
