# Audio

## Format

The runner plays mono IMA ADPCM at up to 22.05 kHz. Sources at or below 22.05 kHz keep their own
rate and length; higher rates are reduced to 22.05 kHz with the stock frame-count rule
(`int(n / (rate / 22050))`), so loop and sync timing match the stock conversion.

## What the stock conversion does

44.1 kHz audio is reduced to 22.05 kHz by dropping samples, with no low-pass filter, so
frequencies above 11 kHz fold back as aliasing (audible as harshness). Sources that decode above
full scale are hard-clamped.

## What UT2PSP does (`--audio lookahead`, the default)

- A zero-delay Kaiser FIR low-pass (255 taps) before decimation.
- Levels are left as in the game (`--gain-db 0`, no ceiling). A clip guard at −0.1 dBFS only
  acts on sources that would clip; a few music tracks are lowered by under 1 dB.
- An IMA ADPCM encoder whose output is byte-identical to the stock one in the `original` mode,
  with a better encoding search in `lookahead` mode.
- Clips shorter than the filter are aligned with their source samples.
- Conversion runs in parallel with a content-keyed cache and falls back to sequential.

Modes: `lookahead` (default), `balanced` (earlier filtered encoder), `original` (stock).
Optional and off by default: `--gain-db`, `--music-ceiling-db`.

## Sound bank

`SOUNDBNK.BIN` (version 0) is `<BHH>` (version, sound count, audio count), then one 12-byte
`<HIHHH>` record per sound (audio reference, flags, gain Q8, pitch Q8, reserved) and one 16-byte
`<IIHBBBBH>` record per audio entry (payload offset, length, rate, channels, bits, format,
reserved). IMA is `format=1, bits=4`. The bank is always generated together with `SOUNDS.BIN`,
and `audio_bank.validate_audio_bank` checks it before install. This validation is structural;
it cannot prove playback is correct.

Four sounds (`snd_fall2`, `snd_flameloop`, `snd_heavydamage`, `snd_buzzing`) are Ogg data stored
inside the game's `AUDO` chunk, which the stock preprocessor treats as external files and leaves
silent. UT2PSP supplies them from `AUDO`. External file names are matched case-insensitively
(for example `mus_bgflameA.ogg` against macOS `mus_bgflamea.ogg`).

## Runtime audio scheduling (experimental)

The tuned game folder (`setup`, `folder`) applies two small runner changes:

- **bounded wait**: the audio callback waits up to 1 ms for the mixer lock instead of emitting a
  block of silence when the lock is briefly busy.
- **single channel**: the SDK starts four output threads but the runner mixes into one; the
  tuned copy starts only that one.

Unicorn checks (`tools/emu/runtime_audio_check.py`) run the real callback and SDK setup/teardown
against stubs with simulated lock contention. They do not measure real contention or frame timing;
those need a PSP.

## XMB preview audio

The menu preview uses ATRAC3 at 132 kbps by default (`preview --xmb-audio lp4` selects 66 kbps).
Encoding needs the external `atracdenc` helper; see
[../packaging/media-tools.md](../packaging/media-tools.md).
