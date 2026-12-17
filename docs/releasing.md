# Building a release

Release archives are produced by [packaging/make_release.py](../packaging/make_release.py). The
current recipe packages **macOS Intel** only; other platforms must be built and tested separately.

## Prerequisites

- Intel Mac, Python 3.14 virtualenv with `requirements-dev.txt` installed.
- The runner archive (`Undertale-PreProcess.zip`, SHA-256 `967ef86d9acc382bbcf62f033eecd5c25018f0eb0f874f65d3830bccac204b78`).
- The menu-preview helpers (`ffmpeg`, `atracdenc`) built from the matching sources as described in
  [packaging/media-tools.md](../packaging/media-tools.md), plus the source archives they were built from.

## Steps

```sh
.venv/bin/python -m unittest discover -s tests          # must pass
sh packaging/build.sh                                    # PyInstaller onedir app + self-test
.venv/bin/python packaging/make_release.py \
    --port /path/to/Undertale-PreProcess.zip \
    --media-source /path/to/media-source-archives \
    --selftest passed
```

Pass `--selftest passed` only after the packaged self-test succeeded. Output goes to
`release/<version>/`:

| File | Contents |
|---|---|
| `uploads/UT2PSP-<version>-IntelMac.zip` | the Mac download: sources, media helpers, runner archive, `Start.command`, licenses |
| `uploads/UT2PSP-<version>-Source.zip` | complete source |
| `uploads/UT2PSP-<version>-Media-Source.zip` | sources and build script for the bundled GPL/LGPL helpers |
| `uploads/RELEASE_MANIFEST.json`, `SHA256SUMS.txt` | version, source digest, checksums |
| `store/` | store page text and changelog |

The Mac download bundles the runner archive so that it works offline; source checkouts download it
on first use (`ut2psp/portfetch.py`).

The packager refuses to overwrite an existing archive and refuses any archive containing game data
or the original runner under their usual file names (`EBOOT.PBP`, `data.win`, `*.BIN`, ...).

## Store pages

[packaging/store/page.md](../packaging/store/page.md) is the text for the Game Jolt and itch.io
pages. On itch.io choose the *Tool* kind and mark the Mac download as macOS. Keep the source
archives available next to the download: FFmpeg/x264 (GPL) and atracdenc/libsndfile (LGPL) are
redistributed and their corresponding source must be offered.

## Linux

`packaging/build_linux_in_container.sh` builds a one-file Linux app inside
`python:3.14-slim-bookworm` (`linux/amd64`). It is not part of the release recipe and has only been
used as a smoke test.
