---
name: watch-video
description: Let Claude "watch" a video. Turns a local video file into timestamped contact sheets (scene cuts plus a frame at least every 20 s, near-duplicates dropped) and a transcript lined up with those frames, so on-screen content (slides, designs, demos, code) is not lost to a transcript-only summary. Use for "watch this video", reviewing a talk, tutorial, competitor or trends video, checking our own render, or pulling ideas out of anything with visuals. Local files only.
---

# watch-video: frames + timeline from a local video (every project)

Lucas 2026-12-11: "can we add a way for you to actually watch the videos". A 43-minute Etsy trends video was
summarised from its transcript and the designs shown on screen were missed (host-tickets #18).

Claude reads text and images, not video. This skill makes the images and lines them up with the words.

## Run

```bash
python3 <this skill>/scripts/watch_video.py VIDEO --out watch-<name> [--subs FILE.srt|.vtt] [--source-url URL]
```

Then read `watch-<name>/timeline.md` and every `sheets/sheet-NN.jpg` it links (Read tool on each image). Open a
full frame (`frames/NNNN-MMSS.jpg`, up to 1280 px wide) when the text on a tile is too small to read. Never claim
what a slide says from a tile you could not read: open the frame.

| Output | What |
|---|---|
| `timeline.md` | per sheet: the image, then each frame's time + file with the lines spoken while it was on screen |
| `sheets/` | 3x3 contact sheets (`--grid`), timestamp + frame number on every tile |
| `frames/` | the kept frames, full size |
| `transcript.json`, `index.json` | the same as data |

Options: `--interval 20` (seconds between guaranteed frames), `--scene 0.2` (cut sensitivity, lower = more),
`--max-frames 300` (even spread above that), `--no-transcript`.

Rough size: a 7-minute slide video → ~30 frames, 4 sheets; a 40-minute talk → ~15-25 sheets. Frames + sheets take
~15 s; transcription is the slow part.

## Transcript (first that works)

1. `--subs FILE` (SRT or VTT; auto-caption rolling repeats are collapsed).
2. A sibling file: `<video>.srt`, `.vtt`, `.en.vtt`, `.en.srt`.
3. `faster-whisper` importable in the running Python (`WATCH_VIDEO_LOCAL_MODEL`, default `medium.en`, CPU).
4. **Host only:** the voice-local image's Whisper (`whisper-medium.en`, CPU, one-off `docker run`, never the GPU or the
   running service). ~3 min for 7 min of audio.
5. None: frames only, and `timeline.md` says so. In a DDEV container (no docker) pass `--subs`, or hand the file to
   the host session.

`timeline.md` names which one was used. English only.

## Where the video comes from

- **Local files only.** Our own renders, a file Lucas gives you, or our own channel's videos via YouTube Studio →
  Download. YouTube's terms restrict downloading and automated access to other people's videos: do not yt-dlp a
  third-party video; ask Lucas for the file. Keep the public link with `--source-url` as the reference.
- Needs `ffmpeg`/`ffprobe` and Pillow (`pip install pillow` if missing).

## How frames are picked

- ffmpeg keeps a frame at every scene cut (`scene > 0.2`) and at least one every `--interval` seconds, so a slide that
  shows for 1.4 s without narration is still caught.
- Near-duplicates are dropped against the last kept frame: under 1% of pixels changed (160x90 grey, >16/255) and no
  colour shift. Measured on The Setup ep 05: one new line of text on a slide changes 3-11%, background animation
  under 2%. It errs toward an extra tile; a missed slide is the failure this exists to stop.

Tests: `python3 -m unittest discover -s watch-video/scripts` (synthetic clips, no network).
