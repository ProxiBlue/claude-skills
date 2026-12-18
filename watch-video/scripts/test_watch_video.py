"""host-tickets #18: watch-video. Synthetic clips made with ffmpeg lavfi, no network, no Whisper.

python3 -m unittest discover -s watch-video/scripts
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import watch_video as wv  # noqa: E402

HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def make_clip(path: Path, parts: list[tuple[str, float]], size="320x240") -> None:
    """Solid colour segments back to back: [(colour, seconds), ...]."""
    args, labels = [], ""
    for i, (c, d) in enumerate(parts):
        args += ["-f", "lavfi", "-i", f"color=c={c}:s={size}:d={d}:r=10"]
        labels += f"[{i}:v]"
    fc = f"{labels}concat=n={len(parts)}:v=1:a=0[v]"
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args, "-filter_complex", fc, "-map", "[v]",
                    "-pix_fmt", "yuv420p", str(path)], check=True)


SRT = """1
00:00:01,000 --> 00:00:04,500
Welcome to the overview.

2
00:00:25,200 --> 00:00:26,000
Look at this slide.

3
00:01:02,000 --> 00:01:05,000
Second part, line one
and line two.
"""

VTT = """WEBVTT

00:00:01.000 --> 00:00:04.500 align:start
Welcome to the <c>overview</c>.

01:02.000 --> 01:05.000
Second part.
"""


class SubsParse(unittest.TestCase):
    def test_srt(self):
        segs = wv.parse_subs(SRT)
        self.assertEqual(len(segs), 3)
        self.assertEqual(segs[0], {"start": 1.0, "end": 4.5, "text": "Welcome to the overview."})
        self.assertEqual(segs[2]["start"], 62.0)
        self.assertEqual(segs[2]["text"], "Second part, line one and line two.")

    def test_vtt_tags_and_short_times(self):
        segs = wv.parse_subs(VTT)
        self.assertEqual([s["start"] for s in segs], [1.0, 62.0])
        self.assertEqual(segs[0]["text"], "Welcome to the overview.")

    def test_rolling_duplicate_lines_collapse(self):
        # auto-captions repeat the previous line as the next cue's first line
        txt = "WEBVTT\n\n00:00:01.000 --> 00:00:03.000\nhello there\n\n00:00:03.000 --> 00:00:05.000\nhello there\ngeneral\n"
        segs = wv.parse_subs(txt)
        self.assertEqual(" ".join(s["text"] for s in segs), "hello there general")


class Helpers(unittest.TestCase):
    def test_ts(self):
        self.assertEqual(wv.ts(0), "00:00")
        self.assertEqual(wv.ts(65.4), "01:05")
        self.assertEqual(wv.ts(3725), "1:02:05")

    def test_assign_segments_to_frames(self):
        frames = [{"t": 0.0}, {"t": 25.0}, {"t": 60.0}]
        segs = [{"start": 1, "end": 4, "text": "a"}, {"start": 25.2, "end": 26, "text": "b"},
                {"start": 59.9, "end": 61, "text": "c"}, {"start": 62, "end": 65, "text": "d"}]
        out = wv.assign(frames, segs)
        self.assertEqual([[s["text"] for s in f] for f in out], [["a"], ["b", "c"], ["d"]])


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg missing")
class EndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.clip = cls.tmp / "clip.mp4"
        # 1.4 s blue slide inside long red: the periodic sampler alone would miss it
        make_clip(cls.clip, [("red", 25), ("blue", 1.4), ("red", 33.6), ("green", 20)])
        (cls.tmp / "clip.srt").write_text(SRT)
        cls.out = cls.tmp / "out"
        cls.rc = wv.main([str(cls.clip), "--out", str(cls.out), "--subs", str(cls.tmp / "clip.srt"),
                          "--interval", "20", "--source-url", "https://youtu.be/example"])
        cls.index = json.loads((cls.out / "index.json").read_text())
        cls.md = (cls.out / "timeline.md").read_text()

    def test_rc(self):
        self.assertEqual(self.rc, 0)

    def test_short_slide_caught_by_scene_cut(self):
        ts = [f["t"] for f in self.index["frames"]]
        self.assertTrue(any(24.5 <= t <= 26.4 for t in ts), ts)

    def test_static_repeats_dropped(self):
        # red/blue/red/green → 4 distinct looks; periodic repeats of the same colour are deduped
        self.assertEqual(len(self.index["frames"]), 4, self.index["frames"])
        self.assertGreater(self.index["dropped_duplicates"], 0)

    def test_every_frame_file_exists_and_sheet_made(self):
        for f in self.index["frames"]:
            self.assertTrue((self.out / f["file"]).is_file(), f)
        self.assertEqual(len(self.index["sheets"]), 1)
        self.assertTrue((self.out / self.index["sheets"][0]["file"]).is_file())

    def test_timeline_pairs_transcript_with_frames(self):
        self.assertIn("https://youtu.be/example", self.md)
        self.assertIn("Welcome to the overview.", self.md)
        blue = next(f for f in self.index["frames"] if 24.5 <= f["t"] <= 26.4)
        line = next(l for l in self.md.splitlines() if blue["file"] in l)
        after = self.md.split(line, 1)[1].split("\n- [", 1)[0]
        self.assertIn("Look at this slide.", after)
        self.assertIn("sheets/sheet-01.jpg", self.md)

    def test_transcript_source_recorded(self):
        self.assertEqual(self.index["transcript"]["source"], "subs")


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg missing")
class Sheets(unittest.TestCase):
    def test_many_frames_split_over_sheets(self):
        tmp = Path(tempfile.mkdtemp())
        clip = tmp / "c.mp4"
        cols = ["red", "blue", "green", "yellow", "white", "black", "cyan", "magenta", "orange", "purple", "gray"]
        make_clip(clip, [(c, 2) for c in cols])
        rc = wv.main([str(clip), "--out", str(tmp / "o"), "--no-transcript", "--grid", "3"])
        self.assertEqual(rc, 0)
        idx = json.loads((tmp / "o" / "index.json").read_text())
        self.assertEqual(len(idx["frames"]), len(cols))
        self.assertEqual(len(idx["sheets"]), 2)          # 9 + 2
        self.assertEqual(idx["transcript"]["source"], "none")

    def test_text_line_on_dark_slide_is_kept(self):
        # one short line appearing on a dark slide (~1.7% of the frame) is new content, not a duplicate
        tmp = Path(tempfile.mkdtemp())
        clip = tmp / "slide.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=0x101418:s=1280x720:d=30:r=10",
                        "-vf", "drawbox=x=200:y=300:w=400:h=40:color=white:t=fill:enable='gte(t,15)'",
                        "-pix_fmt", "yuv420p", str(clip)], check=True)
        rc = wv.main([str(clip), "--out", str(tmp / "o"), "--no-transcript", "--scene", "0.9"])
        self.assertEqual(rc, 0)
        idx = json.loads((tmp / "o" / "index.json").read_text())
        ts_ = [f["t"] for f in idx["frames"]]
        self.assertTrue(any(t >= 15 for t in ts_), ts_)     # caught by the 20 s sampler, kept by dedupe
        self.assertEqual(len(ts_), 2, ts_)                   # 0 s and the frame with the line; the 20 s repeat dropped

    def test_missing_file(self):
        self.assertEqual(wv.main(["/nonexistent/x.mp4", "--out", tempfile.mkdtemp()]), 2)


if __name__ == "__main__":
    unittest.main()
