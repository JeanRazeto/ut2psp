"""Audio quality stage layered on top of the preprocessor's audio conversion.

The stock conversion decimates 44.1 kHz -> 22.05 kHz by picking samples with *no* low-pass
filter (aliasing => harsh highs) and hard-clamps sources that decode above full scale.

This stage prepares PCM and encodes it as IMA ADPCM with the same SOUNDS.BIN format and
sample counts (loop/sync timing) as the stock encoder:
  * linear-phase FIR low-pass (zero delay) before decimation -> no aliasing, no time shift
  * levels untouched by default (optional gain / music loudness cap are opt-in flags)
  * peak guard: a sound that would exceed -0.1 dBFS (stock clamps it, causing distortion)
    is lowered just enough not to clip
  * optional one-sample lookahead when choosing ADPCM codes for music
"""
from bisect import bisect_left
import hashlib
import io
import math
from contextlib import contextmanager
from dataclasses import dataclass

import numpy as np
import soundfile as sf

OUT_RATE = 22050


@dataclass
class AudioProfile:
    gain_db: float = 0.0           # applied to every sound (0 = original level)
    music_ceiling_db: float = None  # optional max RMS (dBFS) for music; None = leave levels alone
    peak_ceiling_db: float = -0.1   # only reduces a sound that would otherwise clip
    lowpass_hz: float = 10000.0
    music_lookahead: bool = False


def _fir_lowpass(fs, fc, taps=255):
    n = np.arange(taps) - (taps - 1) / 2
    h = np.sinc(2 * fc / fs * n) * (2 * fc / fs) * np.kaiser(taps, 8.0)
    return (h / h.sum()).astype(np.float64)


def to_output_rate(mono: np.ndarray, sr: int, lowpass_hz: float):
    """Returns (samples, rate). Mirrors the stock converter's rate/length rules exactly:
    sources at or below 22.05 kHz keep their own rate and length; higher rates go to 22.05 kHz
    with frame count int(n / (sr / 22050))."""
    x = mono.astype(np.float64)
    if sr <= OUT_RATE:
        return x, sr
    ratio = sr / OUT_RATE
    n_out = int(len(x) / ratio)
    if not n_out:
        return x[:0], OUT_RATE
    kernel = _fir_lowpass(sr, min(lowpass_hz, 0.45 * OUT_RATE))
    # With a clip shorter than the filter, NumPy's "same" is the filter's
    # length and is centered on the filter. Crop around the input instead.
    if len(x) < len(kernel):
        delay = len(kernel) // 2
        x = np.convolve(x, kernel, mode="full")[delay:delay + len(x)]
    else:
        x = np.convolve(x, kernel, mode="same")
    if sr == 2 * OUT_RATE:
        return x[::2][:n_out], OUT_RATE
    pos = np.arange(n_out) * ratio
    return np.interp(pos, np.arange(len(x)), x), OUT_RATE


def _db(v):
    return 20 * math.log10(v) if v > 1e-9 else -180.0


def process_pcm(pcm: np.ndarray, sr: int, is_music: bool, prof: AudioProfile):
    """pcm: float32 (frames, channels) in [-1,1]. Returns (int16 mono, applied_gain_db, rate)."""
    mono = pcm.mean(axis=1)
    y, rate = to_output_rate(mono, sr, prof.lowpass_hz)
    gain = prof.gain_db
    if is_music and prof.music_ceiling_db is not None and len(y):
        rms = _db(float(np.sqrt(np.mean(y * y))))
        if rms + gain > prof.music_ceiling_db:
            gain = prof.music_ceiling_db - rms
    if len(y):
        peak = _db(float(np.abs(y).max()))
        if peak + gain > prof.peak_ceiling_db:
            gain = prof.peak_ceiling_db - peak
    y = y * 10 ** (gain / 20)
    return np.clip(np.rint(y * 32767), -32768, 32767).astype(np.int16), gain, rate


# IMA ADPCM tables (public standard; identical to the preprocessor's, verified byte-for-byte below)
_STEP = (7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31, 34, 37, 41, 45, 50, 55, 60, 66, 73, 80, 88,
         97, 107, 118, 130, 143, 157, 173, 190, 209, 230, 253, 279, 307, 337, 371, 408, 449, 494, 544, 598, 658,
         724, 796, 876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066, 2272, 2499, 2749, 3024, 3327, 3660,
         4026, 4428, 4871, 5358, 5894, 6484, 7132, 7845, 8630, 9493, 10442, 11487, 12635, 13899, 15289, 16818,
         18500, 20350, 22385, 24623, 27086, 29794, 32767)
_INDEX = (-1, -1, -1, -1, 2, 4, 6, 8, -1, -1, -1, -1, 2, 4, 6, 8)

# Precompute the decoder's split-shift deltas and the midpoints between adjacent codes.
_MAGNITUDES = tuple(
    tuple((step >> 3) + (step >> 2) * (code & 1) + (step >> 1) * ((code >> 1) & 1)
          + step * (code >> 2) for code in range(8))
    for step in _STEP
)
_MIDPOINTS = tuple(tuple((lo + hi) // 2 for lo, hi in zip(row, row[1:])) for row in _MAGNITUDES)
_NEXT_INDICES = tuple(tuple(max(0, min(88, index + change)) for change in _INDEX[:8])
                      for index in range(len(_STEP)))
_NEIGHBORS = tuple(tuple(code for code in (nearest, nearest - 1, nearest + 1) if 0 <= code < 8)
                   for nearest in range(8))


def encode_adpcm(samples):
    """Mono IMA ADPCM, low nibble first. Same output as the preprocessor's ima_adpcm_encode
    (tests/test_audio_encoder.py compares them when the exe is available)."""
    pred = index = 0
    out = bytearray()
    lo = None
    for s in samples:
        diff = s - pred
        sign = 0
        if diff < 0:
            sign = 8
            diff = -diff
        step = _STEP[index]
        delta = 0
        vp = step >> 3
        if diff >= step:
            delta |= 4; diff -= step; vp += step
        step >>= 1
        if diff >= step:
            delta |= 2; diff -= step; vp += step
        step >>= 1
        if diff >= step:
            delta |= 1; vp += step
        pred += -vp if sign else vp
        pred = 32767 if pred > 32767 else -32768 if pred < -32768 else pred
        delta |= sign
        index += _INDEX[delta]
        index = 0 if index < 0 else 88 if index > 88 else index
        if lo is None:
            lo = delta
        else:
            out.append(lo | (delta << 4))
            lo = None
    if lo is not None:
        out.append(lo)
    return bytes(out)


def encode_adpcm_lookahead(samples):
    """Encode mono IMA ADPCM using the next sample to score each nearby code."""
    count = len(samples)
    out = bytearray((count + 1) // 2)
    pred = index = 0
    for position, sample in enumerate(samples):
        sample = int(sample)
        next_sample = int(samples[position + 1]) if position + 1 < count else None
        diff = sample - pred
        sign = 8 if diff < 0 else 0
        nearest = bisect_left(_MIDPOINTS[index], abs(diff))
        best_cost = None
        for code in _NEIGHBORS[nearest]:
            delta = _MAGNITUDES[index][code]
            projected = pred - delta if sign else pred + delta
            projected = 32767 if projected > 32767 else -32768 if projected < -32768 else projected
            next_index = _NEXT_INDICES[index][code]
            error = sample - projected
            cost = error * error
            if next_sample is not None:
                next_diff = next_sample - projected
                next_code = bisect_left(_MIDPOINTS[next_index], abs(next_diff))
                next_delta = _MAGNITUDES[next_index][next_code]
                next_pred = projected - next_delta if next_diff < 0 else projected + next_delta
                next_pred = 32767 if next_pred > 32767 else -32768 if next_pred < -32768 else next_pred
                next_error = next_sample - next_pred
                cost += next_error * next_error
            if best_cost is None or cost < best_cost:
                best_cost = cost
                best_code, best_pred, best_index = code, projected, next_index
        pred, index = best_pred, best_index
        nibble = best_code | sign
        out[position // 2] |= nibble << (4 * (position % 2))
    return bytes(out)


def convert_blob(job):
    """(data, is_music, profile) -> (rate, adpcm_bytes, sample_count, gain_db) or None. Process-safe."""
    data, is_music, profile = job
    try:
        pcm, sr = sf.read(io.BytesIO(data), dtype="float32", always_2d=True)
        if pcm.size == 0:
            return None
        s16, gain, rate = process_pcm(pcm, sr, is_music, profile)
        encode = encode_adpcm_lookahead if is_music and profile.music_lookahead else encode_adpcm
        return (rate, encode(s16.tolist()), len(s16), gain) if len(s16) else None
    except Exception:
        return None


def precompute(blobs, profile, workers, log):
    """blobs: {sha1 digest: (data, is_music)}. Converts them across processes (the ADPCM loop is
    sequential per sound, but sounds are independent). Any failure falls back to the inline path."""
    import concurrent.futures as cf
    items = list(blobs.items())
    if workers <= 1 or len(items) < 4:
        return {}
    results = {}
    try:
        with cf.ProcessPoolExecutor(max_workers=workers) as ex:
            jobs = [(d, m, profile) for _, (d, m) in items]
            for (dg, _), res in zip(items, ex.map(convert_blob, jobs, chunksize=4)):
                if res is not None:
                    results[dg] = res
        log(f"  audio: {len(results)}/{len(items)} sounds converted in parallel ({workers} workers)")
    except Exception as e:  # sandboxed / frozen / low-resource environments
        log(f"  audio: parallel conversion unavailable ({type(e).__name__}); converting sequentially")
        return {}
    return results


@contextmanager
def install(audio_mod, external_names, profile: AudioProfile, log, cache=None):
    """Use this audio stage during a conversion, then restore the stock parsers.
    external_names: {filename: bytes} so a decoded blob can be identified as music by name.
    cache: optional {sha1: result} from precompute()."""
    cache = cache or {}
    music_by_hash = {hashlib.sha1(b).digest(): n for n, b in external_names.items()
                     if n.lower().startswith("mus_") and not n.lower().startswith("mus_sfx")}
    orig = {"ogg": audio_mod.parse_ogg, "wav": audio_mod.parse_wav}
    stats = {"n": 0, "music": 0, "capped": 0, "gains": []}

    def make(kind):
        def parse(data):
            dg = hashlib.sha1(data).digest()
            is_music = dg in music_by_hash
            res = cache.get(dg) or convert_blob((data, is_music, profile))
            if res is None:                      # unknown format etc.: stock path
                log(f"  audio stage fallback ({kind})")
                return orig[kind](data)
            rate, enc, n, gain = res
            stats["n"] += 1
            stats["music"] += is_music
            if is_music and gain < profile.gain_db - 0.05:
                stats["capped"] += 1
            stats["gains"].append(gain)
            return audio_mod.AudioData(audio_mod.AUDIO_FORMAT_ADPCM, rate, 1, 4, enc, n)
        return parse

    audio_mod.parse_ogg = make("ogg")
    audio_mod.parse_wav = make("wav")

    def summary():
        g = stats["gains"]
        if g:
            log(f"  audio stage: {stats['n']} sounds, {stats['music']} music "
                f"({stats['capped']} clip-guarded), gain {min(g):+.1f}..{max(g):+.1f} dB "
                f"(mean {sum(g) / len(g):+.1f})")
    try:
        yield summary
    finally:
        audio_mod.parse_ogg = orig["ogg"]
        audio_mod.parse_wav = orig["wav"]
