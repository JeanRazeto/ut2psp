# Developer tools

These need the original runner (`EBOOT.PBP`, v1.0.0) that you obtain yourself; none of it is
distributed here.

| Tool | Purpose |
|---|---|
| `inspect_eboot.py` | Read-only PBP/ELF inspector: symbols, call edges, imports, vtables, strings, partial MIPS disassembly. Standard library only. See [docs/runtime-notes.md](../docs/runtime-notes.md). |
| `boot_diagnostic.py` | Builds a diagnostic EBOOT that writes `BOOTTRACE.BIN` (boot stages, path, heap) for debugging silent exits on hardware. |
| `emu/runtime_audio_check.py` | Runs the audio-scheduling patch against simulated mixer-lock contention. |
| `emu/battle_controls_check.py` | Runs the controller polling and key dispatch with fake pad samples. |
| `emu/boot_diagnostic_check.py` | Smoke test for the diagnostic build. **Currently fails** its first-path-probe assertion (`GAME_PATH + "/data.win"`); it predates later changes to the diagnostic and needs updating. |

The `emu/` checks need `pip install unicorn`. Their results are emulator evidence, not PSP or
PPSSPP measurements.
