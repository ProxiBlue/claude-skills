#!/usr/bin/env python3
"""watch-video: turn a local video into something Claude can read (host-tickets #18).

Claude takes text and images, not video. This makes:
  frames/      a frame at every scene cut plus at least one every --interval seconds, near-duplicates dropped
  sheets/      contact sheets (--grid x --grid) with a timestamp on every tile: a 40-minute talk is ~10-20 images
  timeline.md  each frame's time and file with the words spoken from that frame until the next one
  index.json   the same as data

Transcript, first that works: --subs FILE (SRT/VTT) | a sibling <video>.srt/.vtt/.en.vtt | faster-whisper in this
Python | the voice-local image's Whisper on CPU via docker (host only) | none (frames only, said in timeline.md).

Local files only. Use your own export (YouTube Studio → Download) or a file you are allowed to copy; keep the
public URL with --source-url as the reference. Needs ffmpeg/ffprobe and Pillow.

  watch_video.py VIDEO [--out DIR] [--subs FILE] [--interval 20] [--scene 0.2] [--grid 3]
                       [--max-frames 300] [--no-transcript] [--source-url URL]
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

WHISPER_IMAGE = os.environ.get("WATCH_VIDEO_WHISPER_IMAGE", "voice-local-qwen:0.1.1-svc")
WHISPER_MODELS = os.environ.get("WATCH_VIDEO_WHISPER_MODELS", "/home/large/voice-local/models")
WHISPER_MODEL = os.environ.get("WATCH_VIDEO_WHISPER_MODEL", "whisper-medium.en")
# Same picture = under 1% of pixels changed by more than 16/255 (160x90 grey) AND colour mean diff under 6 (16x16).
# Measured on The Setup ep 05: a slide build (one new line of text) changes 3-11% of pixels, background animation
# 0.06-1.9%. Errs toward an extra tile: a missed slide is the failure this tool exists to stop.
DUP_FRACTION = 0.01
DUP_COLOUR = 6.0
TILE_W = 420


# --- small helpers ---------------------------------------------------------
def ts(sec: float) -> str:
    s = int(sec)
    h, m, s = s // 3600, s % 3600 // 60, s % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def _sec(t: str) -> float:
    parts = t.replace(",", ".").split(":")
    out = 0.0
    for p in parts:
        out = out * 60 + float(p)
    return out


CUE = re.compile(r"((?:\d+:)?\d{1,2}:\d{2}[.,]\d{3})\s*-->\s*((?:\d+:)?\d{1,2}:\d{2}[.,]\d{3})")


def parse_subs(text: str) -> list[dict]:
    """SRT or VTT → [{start, end, text}]. Strips tags; drops lines repeated from the previous cue (auto-captions)."""
    segs: list[dict] = []
    prev_lines: list[str] = []
    for block in re.split(r"\n\s*\n", text.replace("\r", "")):
        lines = block.strip().split("\n")
        idx = next((i for i, l in enumerate(lines) if CUE.search(l)), None)
        if idx is None:
            continue
        m = CUE.search(lines[idx])
        body = [html.unescape(re.sub(r"<[^>]+>", "", l)).strip() for l in lines[idx + 1:]]
        body = [l for l in body if l]
        fresh = [l for l in body if l not in prev_lines]
        prev_lines = body
        if not fresh:
            continue
        segs.append({"start": _sec(m.group(1)), "end": _sec(m.group(2)), "text": " ".join(fresh)})
    return segs


def assign(frames: list[dict], segs: list[dict]) -> list[list[dict]]:
    """Each segment goes to the last frame shown at or before it starts (earlier ones to the first frame)."""
    out: list[list[dict]] = [[] for _ in frames]
    if not frames:
        return out
    j = 0
    for s in sorted(segs, key=lambda s: s["start"]):
        while j + 1 < len(frames) and frames[j + 1]["t"] <= s["start"]:
            j += 1
        out[j].append(s)
    return out


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


# --- frames ----------------------------------------------------------------
def duration(video: Path) -> float:
    r = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video)])
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0


def extract_frames(video: Path, dst: Path, interval: float, scene: float) -> list[dict]:
    """Scene cuts + at least one frame every `interval` s, with their times (from showinfo)."""
    dst.mkdir(parents=True, exist_ok=True)
    sel = f"isnan(prev_selected_t)+gt(scene\\,{scene})+gte(t-prev_selected_t\\,{interval})"
    vf = f"select='{sel}',showinfo,scale='min(1280,iw)':-2"
    r = run(["ffmpeg", "-hide_banner", "-nostats", "-y", "-i", str(video), "-an", "-vf", vf,
             "-fps_mode", "vfr", "-q:v", "3", str(dst / "raw-%05d.jpg")])
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg frames failed: {r.stderr.strip()[-400:]}")
    times = [float(x) for x in re.findall(r"pts_time:\s*([0-9.]+)", r.stderr)]
    files = sorted(dst.glob("raw-*.jpg"))
    return [{"t": t, "path": p} for t, p in zip(times, files)]


def dedupe(frames: list[dict]) -> tuple[list[dict], int]:
    from PIL import Image, ImageChops, ImageStat

    kept, last, dropped = [], None, 0
    for f in frames:
        with Image.open(f["path"]) as im:
            rgb = im.convert("RGB")
            sig = (rgb.resize((16, 16)), rgb.convert("L").resize((160, 90)))
        if last is not None:
            colour = sum(ImageStat.Stat(ImageChops.difference(sig[0], last[0])).mean) / 3
            grey = ImageChops.difference(sig[1], last[1]).point(lambda v: 255 if v > 16 else 0)
            changed = ImageStat.Stat(grey).mean[0] / 255
            if changed < DUP_FRACTION and colour < DUP_COLOUR:
                f["path"].unlink(missing_ok=True)
                dropped += 1
                continue
        kept.append(f)
        last = sig
    return kept, dropped


def _font(size: int):
    from PIL import ImageFont
    for name in ("DejaVuSans-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default()


def make_sheets(frames: list[dict], out: Path, grid: int) -> list[dict]:
    from PIL import Image, ImageDraw

    (out / "sheets").mkdir(parents=True, exist_ok=True)
    per, sheets, font, bar = grid * grid, [], _font(22), 30
    for n in range(0, len(frames), per):
        group = frames[n:n + per]
        tiles = []
        for f in group:
            with Image.open(out / f["file"]) as im:
                im = im.convert("RGB")
                h = max(1, round(im.height * TILE_W / im.width))
                tiles.append((f, im.resize((TILE_W, h))))
        th = max(t.height for _, t in tiles) + bar
        cols = min(grid, len(tiles))
        rows = (len(tiles) + grid - 1) // grid
        sheet = Image.new("RGB", (cols * TILE_W + (cols + 1) * 6, rows * th + (rows + 1) * 6), (20, 20, 20))
        d = ImageDraw.Draw(sheet)
        for i, (f, t) in enumerate(tiles):
            x, y = 6 + (i % grid) * (TILE_W + 6), 6 + (i // grid) * (th + 6)
            d.rectangle([x, y, x + TILE_W, y + bar], fill=(0, 0, 0))
            d.text((x + 6, y + 3), f"{ts(f['t'])}  #{f['n']}", fill=(255, 230, 80), font=font)
            sheet.paste(t, (x, y + bar))
        name = f"sheets/sheet-{len(sheets) + 1:02d}.jpg"
        sheet.save(out / name, quality=85)
        sheets.append({"file": name, "from": group[0]["t"], "to": group[-1]["t"], "frames": [f["n"] for f in group]})
    return sheets


# --- transcript ------------------------------------------------------------
def find_sibling_subs(video: Path) -> Path | None:
    for suf in (".srt", ".vtt", ".en.vtt", ".en.srt"):
        p = video.with_name(video.stem + suf)
        if p.is_file():
            return p
    return None


def whisper_segments(video: Path, work: Path) -> tuple[list[dict], str]:
    audio = work / "audio.wav"
    r = run(["ffmpeg", "-v", "error", "-y", "-i", str(video), "-vn", "-ac", "1", "-ar", "16000", str(audio)])
    if r.returncode != 0 or not audio.exists():
        return [], "none (no audio track)"
    try:
        from faster_whisper import WhisperModel  # noqa: F401
        model = os.environ.get("WATCH_VIDEO_LOCAL_MODEL", "medium.en")
        m = WhisperModel(model, device="cpu", compute_type="int8")
        segs, _ = m.transcribe(str(audio), language="en", vad_filter=True)
        return [{"start": round(s.start, 2), "end": round(s.end, 2), "text": s.text.strip()} for s in segs], \
            f"faster-whisper {model} (local)"
    except ImportError:
        pass
    if shutil.which("docker") and Path(WHISPER_MODELS, WHISPER_MODEL).is_dir():
        r = run(["docker", "run", "--rm", "--user", f"{os.getuid()}:{os.getgid()}", "-e", "HOME=/tmp",
                 "-v", f"{work.resolve()}:/work", "-v", f"{WHISPER_MODELS}:/models:ro",
                 WHISPER_IMAGE, "transcribe", "--device", "cpu",
                 "--model", f"/models/{WHISPER_MODEL}", "--audio", "/work/audio.wav",
                 "--out", "/work/whisper.json"], timeout=6 * 3600)
        out = work / "whisper.json"
        if r.returncode == 0 and out.exists():
            return json.loads(out.read_text())["segments"], f"{WHISPER_MODEL} (voice-local image, CPU)"
        err = " ".join((r.stderr or r.stdout).split())[-200:]
        return [], f"none (voice-local whisper failed: {err})"
    return [], "none (no subtitles, no faster-whisper, no docker voice-local image)"


# --- main ------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Frames, contact sheets and a timestamped transcript from a local video.")
    ap.add_argument("video")
    ap.add_argument("--out")
    ap.add_argument("--subs")
    ap.add_argument("--interval", type=float, default=20.0)
    ap.add_argument("--scene", type=float, default=0.2)
    ap.add_argument("--grid", type=int, default=3)
    ap.add_argument("--max-frames", type=int, default=300)
    ap.add_argument("--no-transcript", action="store_true")
    ap.add_argument("--source-url")
    a = ap.parse_args(argv)

    video = Path(a.video).expanduser()
    if not video.is_file():
        print(f"watch-video: no such file: {video}", file=sys.stderr)
        return 2
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            print(f"watch-video: {tool} not found", file=sys.stderr)
            return 2
    out = Path(a.out or f"watch-{video.stem}").expanduser()
    out.mkdir(parents=True, exist_ok=True)
    frames_dir = out / "frames"
    if frames_dir.exists():
        shutil.rmtree(frames_dir)

    dur = duration(video)
    raw = extract_frames(video, frames_dir, a.interval, a.scene)
    kept, dropped = dedupe(raw)
    capped = 0
    if len(kept) > a.max_frames:   # keep an even spread
        step = len(kept) / a.max_frames
        keep_ids = {int(i * step) for i in range(a.max_frames)}
        for i, f in enumerate(kept):
            if i not in keep_ids:
                f["path"].unlink(missing_ok=True)
        capped = len(kept) - len(keep_ids)
        kept = [f for i, f in enumerate(kept) if i in keep_ids]
    frames = []
    for n, f in enumerate(kept, 1):
        name = f"frames/{n:04d}-{ts(f['t']).replace(':', '')}.jpg"
        f["path"].rename(out / name)
        frames.append({"n": n, "t": round(f["t"], 2), "file": name})
    sheets = make_sheets(frames, out, a.grid) if frames else []

    segs, src = [], "none"
    if not a.no_transcript:
        sub = Path(a.subs).expanduser() if a.subs else find_sibling_subs(video)
        if sub and sub.is_file():
            segs, src = parse_subs(sub.read_text(errors="replace")), "subs"
        else:
            segs, src = whisper_segments(video, out)
    (out / "audio.wav").unlink(missing_ok=True)

    index = {"video": str(video.resolve()), "source_url": a.source_url, "duration": dur, "frames": frames,
             "dropped_duplicates": dropped, "capped": capped, "sheets": sheets,
             "transcript": {"source": src, "segments": len(segs)}}
    (out / "index.json").write_text(json.dumps(index, indent=1))
    (out / "transcript.json").write_text(json.dumps(segs, indent=1))

    md = [f"# Watch: {video.name}", ""]
    if a.source_url:
        md.append(f"Source: {a.source_url}")
    md += [f"Length {ts(dur)} · {len(frames)} frames ({dropped} near-duplicates dropped"
           + (f", {capped} over the cap" if capped else "") + f") · {len(sheets)} sheets · transcript: {src}", "",
           "Read each sheet image, then the lines under it. Open a full frame for small text. Frame times are when",
           "that picture appears; the words under a frame were spoken while it was on screen.", ""]
    by_frame = assign(frames, segs)
    fi = 0
    for s in sheets:
        md += [f"## Sheet {s['file'][-6:-4]} ({ts(s['from'])}–{ts(s['to'])})", "", f"![sheet]({s['file']})", ""]
        for _ in s["frames"]:
            f = frames[fi]
            md.append(f"- [{ts(f['t'])}] {f['file']}")
            for seg in by_frame[fi]:
                md.append(f"  - {ts(seg['start'])} {seg['text']}")
            fi += 1
        md.append("")
    (out / "timeline.md").write_text("\n".join(md))
    print(json.dumps({"timeline": str(out / "timeline.md"), "frames": len(frames), "sheets": len(sheets),
                      "transcript": src}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
