# Hardware notes

Everything below was observed on one **PSP-3000** running firmware **6.61 with the ARK-5 cIPL**, a development build rather than a stable release. The stable ARK-4 release should work without issue.
Other PSP models and firmware are untested. There are no frame-rate or performance measurements from hardware.

## Extra memory is required

The stock runner exits silently on a short black screen when ARK's extra memory is off. With the
boot diagnostic (`tools/boot_diagnostic.py`) the cause was identified: the game parser aborts
at `0x0880e5e8` when a whole-chunk prefetch allocation fails (heap 17,752,320 bytes, of which
14,573,824 were committed by newlib). The runner's `PARAM.SFO` already requests extra memory
(`MEMSIZE=1`), but the custom firmware decides whether to grant it.

**Fix:** in ARK's Custom Firmware Settings set **Use Extra Memory** to **Force MAX** (called
*Forced* in older versions). This resolved the launch failure with the original runner.

A tuned diagnostic build also falls back to unbuffered chunk reads when a temporary buffer cannot
be allocated, and shows an on-screen message naming the setting. It was parsed and run to the first
room in an emulator with stubbed services; it has not been run on a PSP.

## Which runner was tested

The launch results above come from the diagnostic build of the runner, which adds low-memory
fallbacks. The runner that `ut2psp setup` builds is different: the stock runner plus the tuned
mixer wait, single audio channel and battle analog nub, without the low-memory fallbacks. With
**Force MAX** the fallbacks should not be needed, but a launch of the `setup` runner on a PSP is
not recorded here. Please report results using the exact build you installed.

## XMB

The game's icon animation plays on the XMB. The original `PBP` ships an empty `SND0.AT3`, so the
menu entry is silent unless the preview step adds audio. Playback of the preview's
six-second clip on a PSP is unconfirmed.

## Reproduction notes for the open problems

See [known-issues.md](known-issues.md) for the true-pacifist ending stall and what is needed to
reproduce it.

## Reporting a hardware result

Include the PSP model, firmware, ARK version, the "Use Extra Memory" setting, the exact build
(release number, and whether the EBOOT is stock or tuned), what you
saw, and, if available, `BOOTTRACE.BIN` from a diagnostic build.
