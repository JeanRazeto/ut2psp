# Known issues and open work

Status values: **fixed**, **open**, **by design**, **experimental**, **unverified**.

## Issues

| # | Issue | Status |
|---|---|---|
| 1 | True Pacifist ending: on a PSP-3000, after the credits the screen stays black and neither the ending nor the True Reset option appears. See below. | open |
| 3 | Reports of choppy music while the intro's text is typed. Not reproduced or measured; runtime audio scheduling changes exist as options ([audio.md](audio.md)) but are not proven to help. | open |
| 4 | `builtin_audioSoundLength` can call a NULL vtable slot in the runner. Reachability in normal play is unknown. | unverified |
| 5 | No physical PSP performance measurements exist; none are claimed. | open |
| 6 | Audio is mono, at most 22.05 kHz IMA ADPCM, by design of the port. | by design |
| 7 | Four sounds stored inside `AUDO` were silent with the stock preprocessor. | fixed |
| 8 | Sound bank/payload mismatch (a bank copied from the release combined with a payload built in a different order) played wrong data, heard as harsh intro audio. The bank is now generated with the payload. | fixed |
| 9 | `tools/emu/boot_diagnostic_check.py` fails an assertion on the first path probe and needs updating to match the current diagnostic build. | open |
| 10 | Windows, Linux and Apple Silicon builds are untested; only the macOS Intel build has been exercised. | unverified |

## True Pacifist ending stall

Observed on a PSP-3000: complete the True Pacifist route and let the credits finish. After the
music stops the screen stays black for minutes; neither the ending text nor the Annoying Dog
appears, and there is no True Reset option. The exact installed EBOOT, the last visible scene and
the first screen on relaunch were not recorded.

The tested build's `data.win` and `credits.txt` matched the Steam originals byte for byte, but its
runner differed from the one the release tool generates, so the stall cannot yet be attributed to a
local patch, the upstream runner or converted assets.

To reproduce: keep a copy of a save from before the ending; install the stock folder runner and
the build under test on the same firmware and assets, each with its own copy of the save; record the
last visible scene and whether reopening the game shows Flowey and True Reset. A fix should reach
the normal post-credits ending and persist route completion across a restart.

## Open work

- Windows and Apple Silicon builds; one-directory builds to ease replacing LGPL libsndfile and to
  reduce antivirus false positives.
- Unit tests for `SOND` parsing and the install step.
- Profile the graphics stage (about three minutes of unmodified pure-Python preprocessor code in a
  full conversion) before changing it.
- A hardware measurement harness for frame time and audio underruns.

## Measured

macOS Intel (6-core i7), packaged app: full conversion 3 min 42 s (437 sounds converted in
parallel in about 40 s; graphics and palettes about 3 min). Output is byte-identical to the
sequential build. This is conversion time only, not game performance.
