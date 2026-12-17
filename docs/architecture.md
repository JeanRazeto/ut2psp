# Architecture

## Pipeline

```
Undertale (game.ios / data.win)                 runner archive (EBOOT.PBP + preprocessor .exe)
        │                                                    │
        ▼                                                    ▼
  gamedata.py  ── detect, validate, read SOND/AUDO ──►  pyz_loader.py  ── loads `butterscotch.*`
        │                                                    │            from the exe, in memory
        └───────────────────────┬────────────────────────────┘
                                ▼
                    cli.py  ── conversion driver
                      ├─ audio.py        filtered resampling + IMA ADPCM encoding (replaces the stock audio stage)
                      ├─ audio_bank.py   validates SOUNDBNK.BIN against SOUNDS.BIN
                      └─ output folder   11 files: ATLAS/CLUT4/CLUT8/TEXTURES/SOUNDS/SOUNDBNK .BIN, CONFIG.JSN,
                                         credits.txt, linearfilter.txt, data.win (unmodified copy), EBOOT.PBP
                                │
          ┌─────────────────────┴──────────────────────────┐
          ▼                                                 ▼
   folderboot.py            xmb.py / psmf.py
   tuned runner copy        XMB icon video + audio
   (runtime_audio,          (needs ffmpeg and
    runtime_controls)        atracdenc helpers)
          │
          ▼
   install (cli.py)  ── staged copy to PSP/GAME/UNDERTALE, verified, saves preserved
```

`gui.py` is a stdlib-only local web server (127.0.0.1, random port, per-run token) that drives
the same functions as the CLI.

## Modules

| Module | Responsibility |
|---|---|
| `gamedata.py` | Find Undertale (Steam on macOS, Windows, Linux, Flatpak, GOG), parse the `FORM` chunk headers, read `SOND`/`AUDO`. Read-only. |
| `pyz_loader.py` | Parse the PyInstaller archive in the user's preprocessor exe and import `butterscotch.*` from its PYZ without extracting anything. |
| `audio.py` | Low-pass before decimation, clip guard, byte-compatible IMA ADPCM encoder, parallel pre-conversion with a content-keyed cache. |
| `audio_bank.py` | Structural validation of `SOUNDBNK.BIN` (header, record sizes, references, ranges, encodings). |
| `cli.py` | Commands, output assembly (built in a scratch folder, verified, then swapped in), installer, log. |
| `elfpatch.py` | Shared helpers for patching a **copy** of the runner ELF: input SHA-256 check, PBP splitting, address-to-offset mapping. |
| `runtime_audio.py`, `runtime_controls.py`, `folderboot.py` | Optional tuned runner: mixer lock wait, single output channel, battle analog nub. Each asserts the original bytes it overwrites. |
| `xmb.py`, `psmf.py` | XMB preview media. |
| `gui.py` | One-click web UI. |

## Design rules

- **No game data in the repository, ever.** `.gitignore` excludes `*.BIN`, `*.win`, `*.ios`,
  `*.PBP`, `*.exe`, `*.iso`, `*.elf`. Release archives are checked for forbidden names.
- **Inputs are never modified.** The Steam install is read in place; patches produce new buffers.
- **Patches are pinned.** Each runner patch asserts the SHA-256 of the exact runner it was
  written for and the bytes it overwrites.
- **Outputs are atomic.** Builds are assembled in a scratch folder and swapped into place after
  verification; installs write `.part` files and copy the index (`SOUNDBNK.BIN`) last.
- **`SOUNDBNK.BIN` is generated with `SOUNDS.BIN`, never copied.** The bank indexes the payload;
  mixing a bank and payload from different builds makes sounds play the wrong data.
- **Python 3.14 is required** because the preprocessor's bytecode is CPython 3.14.
