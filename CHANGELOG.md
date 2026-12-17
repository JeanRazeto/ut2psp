# Changelog

## Unreleased

- The PSP runtime archive is downloaded from its Game Jolt page on the first build when no copy is
  found (verified against a pinned SHA-256; `UT2PSP_NO_DOWNLOAD=1` disables it). The web UI says so
  instead of asking players to find the file.
- Removed the experimental single-ISO builder. The game folder is the supported install.

## 1.0.1

- `Start.command` clears the download quarantine flag, explains a missing Python 3.14 or a failed
  first-run setup, and retries cleanly. The install guide covers both.
- The Mac download runs from source with Python 3.14 through `Start.command`. A checkout also finds
  a `port/` folder with the runner archive and `media/bin` helpers next to it.

## 1.0

- Music encodes tested on a PSP-3000 are the defaults. In-game music keeps the same size and
  playback format. The six-second menu preview uses 132 kbps ATRAC3.
- One installation guide in the download; the setup screen shows a recovery message if the
  preprocessor is missing.
- The setup page and guide walk through Steam detection, USB installation and ARK's **Force MAX**
  setting.
- Builds keep the PSP button layout, analog movement in battles and save preservation during USB
  updates.
