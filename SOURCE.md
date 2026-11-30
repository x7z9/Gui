# OpenFOAM v14 (openfoam.org) — vendored source

This repository contains a complete, unmodified copy of the source code that
[openfoam.org](https://openfoam.org) publishes for **OpenFOAM version 14**,
plus the matching third-party library sources it is built against.

## What is included

| Directory         | Upstream repository                                   | GitHub ref | Commit                                    | Archive SHA-256 |
|-------------------|-------------------------------------------------------|-----------|-------------------------------------------|-----------------|
| `OpenFOAM-14/`    | https://github.com/OpenFOAM/OpenFOAM-14                | `version-14` tag | `b4f91ad8bbbab628441562fc419f040cc4796f11` | `f9eaa89b1f1986ff8b7ce04cf5aaf11ceeeb05bd0c4e4fc3d4bfd199d56f82e9` |
| `thirdparty/ThirdParty-14/` | https://github.com/OpenFOAM/ThirdParty-14    | `version-14` tag | `6f75cb6aa1a3d8f1ba768840f9ee535244b4c70a` | `efeeb3cf7e8ef5102978e48c38420377069412ec80c936fe816149402bcc4249` |

Both archives were produced by GitHub (`codeload.github.com`) from the release
tag, i.e.

```bash
curl -L -o OpenFOAM-14.tar.gz   https://codeload.github.com/OpenFOAM/OpenFOAM-14/tar.gz/refs/tags/version-14
curl -L -o ThirdParty-14.tar.gz https://codeload.github.com/OpenFOAM/ThirdParty-14/tar.gz/refs/tags/version-14
```

The SHA-256 values above were computed over exactly those downloaded files, so
they can be re-checked with `sha256sum` at any time. The extracted trees were
committed as-is (`--strip-components=1`); no file contents were altered.

## Contents at a glance

`OpenFOAM-14/` (≈ 204 MB, ~19.5k files)

- `applications/` — solvers, utilities, solvers' libraries
- `src/` — finite volume, mesh, numerics, turbulence, transport, etc.
- `tutorials/` — ~100 MB of tutorial cases
- `etc/` — dictionaries, `bashrc`, config and unit/regression data
- `wmake/` — build system
- `doc/` — Doxygen config and the OpenFOAM User Guide PDFs
- `bin/`, `test/` — helper scripts and regression test cases

`thirdparty/ThirdParty-14/` (≈ 48 MB)

- `makeCmake`, `makeGcc`, `makeLLVM`, `makeParaView`, `makeMesa`, … build scripts
- `scotch_7.0.12/`, `Zoltan-3.90/` bundled sources
- ParaView patch files and `etc/` configuration

## Building

```bash
# with the bundled third-party sources
cd thirdparty/ThirdParty-14 && ./Allwmake      # compiles cmake/gcc/etc. into ../platforms
source etc/bashrc
cd ../../OpenFOAM-14 && ./Allwmake -j
```

or use the system libraries by exporting `WM_COMPILER`, `WM_MPLIB`, etc. as
described in `OpenFOAM-14/README.org`.

## Licence

OpenFOAM 14 is released by the OpenFOAM Foundation under the **GNU General
Public License v3 (or later)** — see `OpenFOAM-14/COPYING` and
`OpenFOAM-14/README.org`. Third-party components carry their own licences, kept
in place inside `thirdparty/ThirdParty-14/`. The top-level `LICENSE` file of this
repository applies only to the repository scaffolding (this file and the
README), not to the vendored OpenFOAM sources.
