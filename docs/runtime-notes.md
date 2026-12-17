# Notes on the PSP runner (v1.0.0)

Findings from static analysis of the runner `EBOOT.PBP`. Nothing here comes from the runner's
source, which is not published. These are
observations about one binary, not a specification.

| Property | Value |
|---|---|
| SHA-256 | `d59ac61cf0ddab3916f0a6c5a8852993af446a55f3af4d7a3af62e12bf0f14d9` |
| PBP size | 2,683,558 bytes |
| `DATA.PSP` | plain little-endian ELF32 MIPS, `ET_EXEC`, 2,532,488 bytes at PBP offset 0x24e1e |
| Symbols | 2,621 named, 1,817 functions, 191 `native_*` |
| `PARAM.SFO` | `MEMSIZE=1`, `CATEGORY=MG`, `TITLE=UNDERTALE` |
| Segments | text VA `0x08804000` at file offset `0x100`; data VA `0x089300bc` at file offset `va − 0x08804000` |

No decryption is needed to inspect or patch it. The DWARF information describes SDK, newlib and
libgcc only, not the port's own sources, so types and structure layouts are not recovered.

## Inspecting it

```sh
python3 tools/inspect_eboot.py path/to/EBOOT.PBP                    # writes an analysis folder
python3 tools/inspect_eboot.py path/to/EBOOT.PBP --function main
```

The tool uses only the standard library. Its MIPS decoder is deliberately partial: unknown words
stay `.word`. It is not a decompiler; branch delay slots and branch-likely annulment must be
read by hand, and dynamic vtable calls need `vtable_slots.tsv`. For C-like output, load the
extracted ELF in Ghidra as MIPS little-endian. Keep extracted binaries out of version control.

## Functions of interest

| Function | Address | Notes |
|---|---|---|
| `main` | `0x0880403c` | initialisation, room speed, frame limiter |
| `getDefaultPath` | `0x088d847c` | probes `<dir>/data.win` in `ms0:/PSP/GAME/{butterscotch,Butterscotch,BCOTCH}`, `host0:/`, then `.` |
| `resolvePath` | `0x088d8544` | `"<fs base>/<name>"`; a device colon in the first 10 characters passes the path through |
| `writeFileText` | `0x088d87b4` | writes through `resolvePath`, checks the `fwrite` count |
| `imaAdpcmDecodeBlock` | `0x088d885c` | software IMA decode, low nibble first |
| `pspInit` (audio) | `0x088d9868` | parses the packed bank, caches samples, starts the I/O thread |
| `pspUpdate` | `0x088d9dd4` | advances gain fades; delta time clamped to 0.1 s |
| `pspPlaySound` | `0x088da248` | sound IDs, stream selection, voice setup |
| `seekMusicStream` | `0x088db6a0` | seek, decoder state, buffer reset |
| `pspAudioIoThread` | `0x088dbeb0` | stream reads and locks |
| `mixAudio` | `0x088dc36c` | sample advance and underflow |
| `pspAudioCallback` | `0x088dcd88` | callback locking and mixing |
| `AudioChannelThread` | `0x088f7b7c` | SDK output thread, 1,024-frame requests |
| `pspEndFrame` | `0x088df448` | GE sync, VBlank wait, buffer swap |
| `pspFileSystemVtable` | `0x0893b340` | slot 0 = `resolvePath` |
| `pspAudioSystemVtable` | `0x0893b35c` | slot `+0x48` is NULL |

## File system

`resolvePath` is the single base used by reads, existence checks, writes and deletes, so saves and
bundled files (for example `credits.txt`) share one directory. The base is set once in `main` with
`strdup`. `sceIoMkdir` is not imported, so the runner cannot create folders. The renderer opens
`ATLAS.BIN`, `TEXTURES.BIN`, `CLUT4.BIN` and `CLUT8.BIN` by bare name, relative to the current
working directory.

## Timing and audio

- `main` calls `scePowerSetClockFrequency(333, 333, 166)` at startup.
- The room speed is read at `0x0880478c` (30 when zero); the step runs once per outer iteration,
  then the audio update runs with `1 / room_speed`. That update advances fades; it is not the
  device playback clock.
- The frame limiter (`0x08804df8`–`0x08804e50`) busy-polls `sceRtcGetCurrentTick` until
  `tick_resolution / room_speed` has elapsed, and `pspEndFrame` also waits for VBlank. The outer
  loop has no catch-up steps. Whether this affects audio under load is unmeasured.
- `builtin_audioSoundLength` (`0x088b3c0c`) calls audio vtable slot `+0x48` without a NULL check,
  and that slot is NULL. Whether normal gameplay reaches it is not established.

## Controller mapping

`CONFIG.JSN` `controllerMappings` maps a PSP button mask to a GameMaker key code. The port's
default is `{"8":27,"64":40,"128":37,"16":38,"32":39,"4096":67,"8192":88,"16384":90}`
(Start → Esc, D-pad → arrows, Triangle → C, Circle → X, Cross → Z). The swapped layout exchanges
`8192` and `16384`. Select, L, R, Square and the analog nub are unmapped in the original.

## Working on the runner

1. Reproduce first and keep the failing artefact with its SHA-256.
2. Decide which stage a symptom belongs to by swapping one stage's output for a known-good one
   (stock-order bank with its matching payload, tuned against stock runner).
3. Run changed machine code in Unicorn (`tools/emu/`) with null and edge inputs, and check stack
   and register preservation.
4. Change one thing, re-measure, and record before and after.
5. Label every result as static analysis, emulator (Unicorn), PPSSPP or hardware. A hardware or
   performance claim needs a measurement on a named PSP model.

`psp-objdump` is available in the `pspdev/pspdev` Docker image if you need a real disassembler.
