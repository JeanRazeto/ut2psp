# UT2PSP

Play **your own copy of Undertale** on a PSP-3000. UT2PSP converts the Steam version of the game
into the files the [Undertale PSP (Butterscotch)](https://gamejolt.com/games/undertale_psp/1069252)
runner expects, builds a ready-to-copy game folder (with an optional menu preview), and installs it
on your Memory Stick. It runs natively on macOS with no Wine.

> [!NOTE]
> This repository contains **no game data and no part of the PSP runner**. You supply Undertale
> (Steam, v1.08). The first time you build, UT2PSP downloads the runner archive from its Game Jolt
> page (about 32 MB, verified against a pinned SHA-256). UT2PSP reads your game in place and never
> modifies it.

## Before you start

> [!IMPORTANT]
> **On the PSP, set ARK's _Use Extra Memory_ to _Force MAX_** (called _Forced_ in older versions;
> it is in ARK's Custom Firmware Settings or Recovery Menu). Without it the game shows a short
> black screen and drops back to the XMB. A few seconds of black screen at launch is otherwise normal.

| You need | Details |
|---|---|
| A Mac | Tested on Intel. Apple Silicon is untested; the menu preview may be skipped there. |
| Python **3.14** | Required: the runner's preprocessor ships CPython 3.14 bytecode. [python.org](https://www.python.org/downloads/macos/) |
| Undertale | Steam, v1.08 |
| The runner archive | v1.0.0 from the [Game Jolt page](https://gamejolt.com/games/undertale_psp/1069252). **Downloaded automatically** on first build; or keep `undertalepsp.zip` in Downloads, put it in `port/`, or pass `--port`. Set `UT2PSP_NO_DOWNLOAD=1` to disable the download. |
| A PSP-3000 | Running ARK (tested on firmware 6.61 with the **ARK-5 cIPL**, a development build; the stable ARK-4 release should work without issue), about 175 MB free on the Memory Stick |

## Quick start

```sh
git clone <this repository> && cd ut2psp
python3.14 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m ut2psp
```

That opens a local page in your browser (nothing leaves your machine). It finds Undertale, builds
the PSP folder (about 5 minutes) and, with the PSP in USB mode, installs it and keeps your saves.

Prefer the command line?

```sh
./scripts/ut2psp.sh detect                                  # find Undertale and validate it
./scripts/ut2psp.sh setup                                   # convert + build the game folder
./scripts/ut2psp.sh install --target /Volumes/PSP           # copy to PSP/GAME/UNDERTALE and verify
```

Or copy the built `UNDERTALE` folder into `PSP/GAME` yourself. Step-by-step player instructions:
[docs/installation.md](docs/installation.md).

## Controls

| Button | Action |
|---|---|
| D-pad | Move (the analog nub also works in battles) |
| Cross / Circle | Confirm / cancel (`--controls psp3000-circle` swaps them) |
| Triangle | Menu |
| Select | Sends Escape. **Holding it quits the game.** |

`--controls original` restores the runner's own mapping (Start sends Escape).

## Known caveats

- **Hardware:** tested on one PSP-3000. Other models and firmware are untested, and there are no
  hardware performance measurements.
- **True Pacifist ending:** after the credits the screen stayed black on one playthrough, with no
  True Reset. Not yet reproduced or fixed. See [docs/known-issues.md](docs/known-issues.md).
- **Audio:** the runner plays mono IMA ADPCM at up to 22.05 kHz, so it cannot match the original's
  fidelity. UT2PSP filters before downsampling to remove the harshness of the stock conversion and
  leaves levels untouched ([docs/audio.md](docs/audio.md)).
- **Windows and Linux:** the code handles them, but only macOS builds and a Linux container
  self-test have been run.

## Commands

| Command | Purpose |
|---|---|
| `detect` | Find the Undertale install and validate its data file |
| `setup` | Convert and build the tuned game folder in one step |
| `convert` | Convert to the stock runner's file set (`out/UNDERTALE/`) |
| `folder` | Build the tuned game folder from a finished conversion |
| `preview` | Rebuild only the XMB preview media |
| `install` | Copy a build to a Memory Stick, preserving saves |
| `selftest` | Check that the libraries load |

Useful options: `--game PATH`, `--out DIR`, `--audio lookahead|balanced|original`, `--audio-only`,
`--controls psp3000|psp3000-circle|original`, `--force`. Run `ut2psp <command> -h` for the rest.

## Documentation

| | |
|---|---|
| [Installation guide](docs/installation.md) | Player instructions and troubleshooting |
| [Architecture](docs/architecture.md) | Pipeline and modules |
| [Audio](docs/audio.md) | Conversion, sound bank, runtime scheduling |
| [Hardware notes](docs/hardware-testing.md) | What was tested on a PSP-3000, and the memory setting |
| [Runner notes](docs/runtime-notes.md) | Static-analysis findings used by the patches |
| [Known issues](docs/known-issues.md) | Open problems |
| [Releasing](docs/releasing.md) | Building the download archives |

## Repository layout

```
ut2psp/      Python package: CLI, web UI, conversion, audio and runner patching
patches/     Assembly source for the runner patches
tools/       Runner inspector, boot diagnostic, emulator checks (tools/emu)
tests/       Unit tests (synthetic fixtures; no game data needed)
packaging/   Release packaging and media-helper build
scripts/     Launcher for source checkouts
docs/        Documentation
```

## Contributing

```sh
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m unittest discover -s tests -v
```

See [CONTRIBUTING.md](CONTRIBUTING.md). Never commit game data, the runner or converted assets.

## License

UT2PSP's own code is [MIT licensed](LICENSE). That license does not cover Undertale, the PSP
runner or third-party components ([THIRD_PARTY_NOTICES.txt](THIRD_PARTY_NOTICES.txt)).
Undertale © Toby Fox. UT2PSP is an independent tool, not affiliated with Undertale or the runner.
