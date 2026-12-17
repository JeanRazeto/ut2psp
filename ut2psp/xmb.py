"""Build the PSP XMB preview (icon video and audio) from the player's own Undertale installation."""
import io
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile

from .psmf import make_icon

DURATION = 6.006  # 180 frames at 30000/1001
MEDIA_BUDGET = 480_000
DEFAULT_AUDIO_MODE = "lp2"
ATRAC3_MODES = {"lp4": ("atrac3_lp4", 192), "lp2": ("atrac3", 384)}


class PreviewError(Exception):
    pass


def tool(name):
    root = (Path(sys.executable).parent if getattr(sys, "frozen", False)
            else Path(__file__).resolve().parent.parent)
    candidates = [root / "media" / "bin" / name, shutil.which(name)]
    if os.name == "posix":
        candidates += [Path(p) / name for p in ("/opt/local/bin", "/usr/local/bin", "/opt/homebrew/bin")]
    return next((str(p) for p in candidates if p and Path(p).is_file() and os.access(p, os.X_OK)), None)


def _run(program, *args, data=None):
    try:
        proc = subprocess.run([program, *map(str, args)], input=data, capture_output=True, check=True, timeout=60)
    except subprocess.CalledProcessError as exc:
        message = exc.stderr.decode(errors="replace").strip().splitlines()
        raise PreviewError(f"{Path(program).name}: {message[-1] if message else 'conversion failed'}") from exc
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PreviewError(f"{Path(program).name}: {exc}") from exc
    return proc.stdout


def _intro_images(game):
    from PIL import Image

    raw = game.data_file.read_bytes()

    def uint(offset):
        return struct.unpack_from("<I", raw, offset)[0]

    def entries(chunk):
        offset, size = game.chunks[chunk]
        count = uint(offset + 8)
        if count > (size - 4) // 4:
            raise PreviewError(f"Invalid {chunk} table in game data")
        return struct.unpack_from(f"<{count}I", raw, offset + 12)

    try:
        sprites = entries("SPRT")
        pages = entries("TXTR")
        name = b"spr_introimage\0"
        sprite = next(p for p in sprites if raw.startswith(name, uint(p)))
        width, height = struct.unpack_from("<II", raw, sprite + 4)
        if (width, height) != (320, 240) or uint(sprite + 56) < 2:
            raise PreviewError("Unsupported Undertale intro sprite layout")
        textures = {}
        frames = []
        for index in range(2):
            item = uint(sprite + 60 + 4 * index)
            x, y, w, h, left, top, dw, dh, _, _, page = struct.unpack_from("<11H", raw, item)
            if not w or not h or (dw, dh) != (w, h) or left + w > width or top + h > height:
                raise PreviewError("Invalid Undertale intro sprite dimensions")
            if page not in textures:
                start = uint(pages[page] + 4)
                if not raw.startswith(b"\x89PNG\r\n\x1a\n", start):
                    raise PreviewError("Undertale intro is on an unsupported texture page")
                textures[page] = Image.open(io.BytesIO(raw[start:])).convert("RGB")
            image = Image.new("RGB", (width, height))
            image.paste(textures[page].crop((x, y, x + w, y + h)), (left, top))
            frames.append(image)
    except (StopIteration, IndexError, KeyError, struct.error, OSError) as exc:
        raise PreviewError("Could not read the original Undertale intro pictures") from exc

    boxes = [image.getbbox() for image in frames]
    if any(box is None for box in boxes):
        raise PreviewError("The original intro pictures are empty")
    crop = (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))
    canvases = []
    for frame in frames:
        frame = frame.crop(crop)
        frame.thumbnail((144, 80), Image.Resampling.LANCZOS)
        canvas = Image.new("RGB", (144, 80))
        canvas.paste(frame, ((144 - frame.width) // 2, (80 - frame.height) // 2))
        canvases.append(canvas)
    return canvases


def intro_video(game, ffmpeg):
    from PIL import Image

    scenes = _intro_images(game)
    black = Image.new("RGB", (144, 80))
    frames = []
    for index in range(180):
        if index < 90:
            frame = Image.blend(black, scenes[0], min(1, index / 12))
        else:
            frame = Image.blend(scenes[0], scenes[1], min(1, (index - 90) / 12))
        if index >= 168:
            frame = Image.blend(black, frame, (179 - index) / 12)
        frames.append(frame.tobytes())
    video = _run(ffmpeg, "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "144x80",
                 "-r", "30000/1001", "-i", "pipe:0", "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                 "-vf", "scale=out_range=full", "-color_range", "pc", "-profile:v", "main",
                 "-level:v", "2.1", "-crf", "21", "-maxrate", "600k", "-bufsize", "600k",
                 "-x264-params", "aud=1:repeat-headers=1:keyint=15:min-keyint=15:scenecut=0:bframes=0:ref=1:nal-hrd=vbr",
                 "-f", "h264", "pipe:1", data=b"".join(frames))
    return make_icon(video, expected_frames=len(frames))


def intro_wav(game, ffmpeg, path):
    music = next((p for p in game.ogg_files if p.name.casefold() == "mus_story.ogg"), None)
    if not music:
        raise PreviewError("Couldn't find mus_story.ogg beside the original game data")
    _run(ffmpeg, "-nostdin", "-v", "error", "-y", "-i", music, "-t", DURATION,
         "-af", "afade=t=out:st=5.65:d=0.35", "-ar", 44100, "-ac", 2, "-c:a", "pcm_s16le", path)


def _riff_parts(blob):
    if len(blob) < 12 or blob[:4] != b"RIFF" or blob[8:12] != b"WAVE":
        raise PreviewError("Expected a RIFF WAVE audio file")
    cursor = 12
    stop = struct.unpack_from("<I", blob, 4)[0] + 8
    if stop != len(blob):
        raise PreviewError("Incorrect RIFF size")
    while cursor + 8 <= stop:
        tag, size = struct.unpack_from("<4sI", blob, cursor)
        start = cursor + 8
        if start + size > stop:
            raise PreviewError("Truncated RIFF chunk")
        yield tag, blob[start:start + size]
        cursor = start + size + (size & 1)


def snd0(atrac_wav, pcm_frames, *, expected_block_size=None):
    chunks = dict(_riff_parts(atrac_wav))
    fmt, data = chunks.get(b"fmt ", b""), chunks.get(b"data", b"")
    if len(fmt) < 18 or not data:
        raise PreviewError("ATRAC3 file is missing its fmt or data chunk")
    codec, channels, rate, _, block_size = struct.unpack_from("<HHIIH", fmt)
    if (codec, channels, rate) != (0x270, 2, 44100) or block_size not in (192, 304, 384):
        raise PreviewError("Preview audio must be 44.1 kHz stereo ATRAC3")
    if expected_block_size is not None and block_size != expected_block_size:
        raise PreviewError("ATRAC3 encoder returned an unexpected bitrate")
    if len(data) % block_size:
        raise PreviewError("Truncated ATRAC3 frame")
    delay = 1024
    # Leave the tail margin required by the PSP's preview decoder.
    sample_count = min(pcm_frames, len(data) // block_size * 1024 - delay - 368)
    if sample_count <= 0:
        raise PreviewError("ATRAC3 preview is too short")
    # Match the sampler header used in the hardware-tested PSP XMB wrapper.
    loop = struct.pack("<15I", 0, 0, round(1e9 / rate), 60, 0, 0, 0, 1, 24,
                       0, 0, delay, delay + sample_count - 1, 0, 0)
    payload = b"WAVE"
    for tag, chunk in ((b"fmt ", fmt), (b"fact", struct.pack("<2I", sample_count, delay)),
                       (b"smpl", loop), (b"data", data)):
        payload += struct.pack("<4sI", tag, len(chunk)) + chunk + b"\0" * (len(chunk) % 2)
    return b"RIFF" + struct.pack("<I", len(payload)) + payload


def encode_audio(wav, ffmpeg, encoder, *, audio_mode=DEFAULT_AUDIO_MODE):
    import wave

    with wave.open(str(wav), "rb") as pcm:
        frames = pcm.getnframes()
    codec, block_size = ATRAC3_MODES[audio_mode]
    enc = wav.with_suffix(".oma")
    _run(encoder, "-e", codec, "-i", wav, "-o", enc)
    remux = wav.with_suffix(".atrac.wav")
    _run(ffmpeg, "-nostdin", "-v", "error", "-y", "-i", enc, "-c:a", "copy", remux)
    preview = snd0(remux.read_bytes(), frames, expected_block_size=block_size)
    verify = wav.with_suffix(".at3")
    verify.write_bytes(preview)
    _run(ffmpeg, "-nostdin", "-v", "error", "-xerror", "-i", verify, "-f", "null", "-")
    return preview


def build_preview(game, log=print, *, audio_mode=DEFAULT_AUDIO_MODE):
    ffmpeg = tool("ffmpeg")
    if not ffmpeg:
        log("XMB preview skipped. Install FFmpeg with libx264 to generate the animated icon.")
        return None, None
    log("Preparing XMB preview from your own Undertale files ...")
    video = intro_video(game, ffmpeg)
    encoder = tool("atracdenc")
    if not encoder:
        log("XMB music skipped. A native atracdenc encoder is required for SND0.AT3.")
        return video, None
    try:
        with tempfile.TemporaryDirectory(prefix="ut2psp-xmb-") as tmp:
            wave = Path(tmp) / "intro.wav"
            intro_wav(game, ffmpeg, wave)
            audio = encode_audio(wave, ffmpeg, encoder, audio_mode=audio_mode)
        if len(video) + len(audio) > MEDIA_BUDGET:
            raise PreviewError("Combined video and audio exceed the PSP XMB size budget")
    except PreviewError as exc:
        log(f"XMB music skipped. {exc}")
        audio = None
    return video, audio


def with_preview(pbp, video=None, audio=None):
    if not video and not audio:
        return pbp
    if len(pbp) < 40 or pbp[:4] != b"\0PBP":
        raise PreviewError("Invalid EBOOT.PBP header")
    offsets = (*struct.unpack_from("<8I", pbp, 8), len(pbp))
    if offsets[0] < 40 or list(offsets) != sorted(offsets):
        raise PreviewError("Invalid EBOOT.PBP section offsets")
    parts = [pbp[start:end] for start, end in zip(offsets, offsets[1:])]
    if video:
        if not re.match(rb"PSMF00\d\d", video):
            raise PreviewError("ICON1.PMF does not have a PSMF header")
        parts[2] = video
    if audio:
        audio_chunks = dict(_riff_parts(audio))
        fmt = audio_chunks.get(b"fmt ", b"")
        if (fmt[:2] not in (b"\x70\x02", b"\xfe\xff") or not audio_chunks.get(b"data")
                or not audio_chunks.get(b"fact")):
            raise PreviewError("SND0.AT3 does not contain ATRAC preview audio")
        parts[5] = audio
    if len(parts[2]) + len(parts[5]) > MEDIA_BUDGET:
        raise PreviewError("Combined video and audio exceed the PSP XMB size budget")
    new_offsets = [offsets[0]]
    for part in parts[:-1]:
        new_offsets.append(new_offsets[-1] + len(part))
    return pbp[:8] + struct.pack("<8I", *new_offsets) + pbp[40:offsets[0]] + b"".join(parts)
