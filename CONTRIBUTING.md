# Contributing

Thanks for helping. UT2PSP is a small tool, so the process is light.

## Ground rules

- **Never commit game data or the PSP runner**: no `data.win`, `game.ios`, `*.BIN`, `EBOOT.PBP`,
  `*.iso`, extracted ELF/bytecode, or the preprocessor `.exe`. `.gitignore` blocks the common
  names, and the release packager refuses them, but check your diff.
- **Never write to a player's Undertale install.** The converter only reads it.
- **Runner patches must be pinned.** Assert the input SHA-256 and every original byte before
  writing, and produce a new buffer. See [docs/runtime-notes.md](docs/runtime-notes.md).
- **Say how you tested.** Label results as static analysis, emulator (Unicorn), PPSSPP or
  hardware, and name the PSP model for hardware. Please don't claim performance without a measurement.

## Setup

Python **3.14** is required: the runner's preprocessor ships CPython 3.14 bytecode that
UT2PSP loads, and other versions cannot read it.

```sh
python3.14 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
```

`requirements.txt` pins `numpy`, `Pillow` and `soundfile` to the versions bundled in the
preprocessor so that output matches it exactly. Don't bump them casually.

## Tests

```sh
.venv/bin/python -m unittest discover -s tests -v
```

The default suite uses synthetic fixtures and runs without any game files. Two checks compare
against the real files and are skipped unless these variables point at them:

```sh
export UT2PSP_RUNNER_PBP=/path/to/EBOOT.PBP
export UT2PSP_PREPROCESSOR_EXE="/path/to/Butterscotch Preprocessor.exe"
```

Machine-code checks for runner patches live in `tools/emu/` and need `unicorn` and the original
`EBOOT.PBP`. Run the relevant one whenever you change a patch (see the header of each script).

## Pull requests

- Keep changes focused; include a test when behaviour changes.
- Update `docs/` and `CHANGELOG.md` for user-visible changes.
- Describe what you ran and on what (macOS, Windows, Linux, PPSSPP, PSP model and firmware).

## Reporting bugs

Open an issue with your OS and Python version, the command or UI step, and the log. For game
problems include whether you used the stock or tuned runner, the ARK **Use Extra Memory**
setting, and the PSP model. See [docs/hardware-testing.md](docs/hardware-testing.md).
