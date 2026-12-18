---
name: local-voice
description: Voice a video in Lucas's own voice with the self-hosted voice service on the host (replaces ElevenLabs, 2026-12-03). Use for any voice-over, narration, "voice this video", a narration.json, a Short's voice, a guide video, a promo or explainer, in any project (Craft Ready, client projects, host tools). Also for previewing one spoken line or adding a word to the pronunciation list.
---

# Local voice (self-hosted, Lucas's voice)

Every voice-over goes through one shared service on the host: `voice-local`. It runs Qwen3-TTS 0.6B (Apache-2.0) with the voice `lucas`, which Lucas chose by ear on 2026-12-03. No quota, no per-character cost, nothing leaves the machine. ElevenLabs is retired: never call it, never top it up.

The owner rules on videos still apply: every video is voiced (never silent, never captions-only), and Lucas watches it before anything is uploaded (uploads go private first).

**Feature how-to videos are go-live work (Lucas 2026-12-08).** Record and voice them only from the final committed build, after the full suite, the commit and `/verify-feature`, never as a task in the middle of a plan: the feature can still change during the build. At the merge to live or uat, `/deploy-check` asks "make video tutorial / video docs?". The list lives in the plan's `_golive.md`. Promo, channel and marketing videos that are not a feature walkthrough are not affected.

## Where it is

| From | URL |
|---|---|
| Inside a DDEV container | `http://host.docker.internal:8811` |
| On the host | `http://127.0.0.1:8811` |

It listens on the host and the Docker bridge only, never the LAN. Check it first:

```bash
curl -s http://host.docker.internal:8811/health
```

`"ok": true` means it is up. `"loaded": false` is normal: the model loads on the first request (a few seconds) and unloads after two idle minutes, so the GPU is free for Graphiti's Ollama. `"busy": true` means another project is voicing; your request queues (up to 15 minutes).

## Voice a whole video (any project, no ffmpeg needed)

The service does the voicing AND the mixing. You need only `python3` (standard library) and the silent video.

```bash
curl -s http://host.docker.internal:8811/client/narrate.py -o /tmp/narrate.py
python3 /tmp/narrate.py specs/my-video.narration.json out/my-video-silent.mp4 out/my-video.mp4
```

Fetch the client fresh each time; it always matches the server. On the host the client finds `127.0.0.1` by itself; `--url` or `$VOICE_LOCAL_URL` overrides.

The narration file (same format pdftovec has always used; extra keys such as `voice_id` are ignored):

```json
{"lines": [
  {"at": 1.5, "text": "Upload your quiet book pattern."},
  {"at": 6.2, "text": "Pick the machine you cut on."}
]}
```

`at` = the second in the finished video where the line starts. Write the lines in Lucas's voice (skill `write_as_lucas`): short sentences, first person, no hype. Allow about 2.4 words per second.

**When it refuses (HTTP 422):** a line runs into the next one or past the end. The client prints which lines and by how much. Move the later line's `at`, shorten the text, or pad the video's end, then run again. `--force` mixes anyway (only when Lucas accepts the overlap).

**Speed:** about 2x real time on the GPU, so a 2.5-minute narration takes about 5 minutes. Lines already voiced are cached on the host, so a re-run after a timing change only voices the changed lines. If Ollama holds the GPU the service falls back to the CPU on its own: same voice, but 10 to 27x real time (up to an hour for a guide video). So don't voice during the Graphiti ingest (02:45 to 05:45 AWST); check `nvidia-smi` or just retry later if `/health` shows `"device": "cpu"`.

**Options:** `--force` mixes even when lines overlap; `--pad-end auto` holds the last frame just long enough for the last line (this re-encodes the picture). A Playwright `.webm` (VP8) goes straight in: the service re-encodes any codec an mp4 can't hold to H.264, no flag needed. `seed` defaults to 7, the seed of the approved voice; leave it.

**Last words (2026-12-17):** the service listens to every clip's ending. A clip whose last word is not heard is re-voiced on its own (up to 2 times). After the save, the client may print `listen to lines 3:weak,7:miss`: the ending is short, quiet, or still missed. Play those lines before you show Lucas. Don't trim, pad or re-cut clips yourself: report a bad line to `host-ops` (`[peer-ask]`) with the line text.

## Whole script in one take

When the picture can follow the voice (slides, screen recordings you cut afterwards), voice the whole script in one pass. Sentence ends come out cleaner than line by line:

```bash
python3 /tmp/narrate.py take specs/my-video.narration.json out/my-video.voice.wav
```

It writes `my-video.voice.wav` plus `my-video.voice.lines.json`: each line's `start`/`end` second in the take. Fit each scene to those times, then mux the wav with the picture yourself (or set each `at` to the line's `start` and run `/narrate`). `at` in the file is ignored here. Lines marked `<- check` were not fully heard: listen to them. A 100-second script takes about 4 minutes on the GPU; the take is cached, so a re-run of the same text is instant.

## Preview one line

```bash
curl -s -X POST http://host.docker.internal:8811/synth -H 'Content-Type: application/json' \
  -d '{"text": "Ok, so this is the Box Maker."}' -o /tmp/line.wav
```

## Names it says wrong

The voice has a shared pronunciation list on the host (today: reCAPTCHA, SVG, JPG/JPEG = "jay-peg"). "Cricut" may come out as "cricket": listen to it. If a name comes out wrong, don't misspell it in your narration file. Ask a live host session (`SendMessage` to `host-ops`, first line `[peer-ask]`) to add it to the `lucas` pronunciation list, with the word and how it sounded. Every project then gets the fix.

**Acronyms, before every take** (Lucas 2026-12-15: "acronyms often get a popular vocal"; saying JPG letter by letter "is not human/normal"). The voice reads an unknown all-caps word letter by letter. Scan your narration for all-caps words and ask of each: do people say it as a word?
- Said as a word (JPG = "jay-peg"): it belongs in the pronunciation list.
- Said as letters (PNG, PDF, DXF, SVG; Lucas confirmed): it belongs in the voice's `spelled.json`, the list of acronyms checked and right as letters.

`narrate.py` does the scan for you: it prints `narrate: acronyms not reviewed for voice lucas: ...` before voicing (it still voices). Don't ignore that line. For each word named, decide which list it goes in and ask `host-ops` (`[peer-ask]`) to add it, then re-run. If you are unsure how people say it, ask Lucas rather than guess.

## Don't

- Don't call ElevenLabs or any other TTS service, and don't install a TTS model in a project. The guard hook blocks ElevenLabs calls.
- Don't publish a video before the voiced file exists and Lucas has seen it.
- Don't change the voice, the model or the service: those are host-owned (`~/workspace/proxiblue/voice-local`, README there).
