# Review a local cut

Use the shell helper for a quick decode. For a review queue, this optional command also hashes the exact file, decodes the first picture and audio streams, and emits a single JSON object. It requires Python 3.9+ and recent FFmpeg and ffprobe on PATH. It reads a trusted, self-contained local movie and never uploads, edits or approves it.

```sh
python3 scripts/video_qc.py clip.mp4 > review.json
python3 scripts/video_qc.py portrait.mp4 --require-audio --scan-captions > portrait-review.json
python3 -m unittest discover -s tests -v
```

Choose a different output name from the input file. Store private reports outside your checkout. The command records no filename, transcript or still image. A file's SHA-256 can still identify a cut.

| Status | Exit | Meaning |
| --- | --- | --- |
| pass | 0 | No findings from the checks requested. |
| review | 0 | A person should check at least one interval. |
| fail | 1 | A required audio stream is missing or declared caption geometry conflicts. |
| incomplete | 2 | Cannot assess this cut. Examples include corrupt input, a changed file, an invalid layout or missing tools. |

Check both the status and the exit code. Invalid CLI syntax prints usage. A completed report contains `schemaVersion`, `cutSha256`, `media`, `checks`, `findings` and `status`. Each finding supplies a code, severity, half-open time range in integer milliseconds, evidence and suggested note. For a review action, verify the target episode's current cut hash still matches, then select only the confirmed finding’s `startMs`, `endMs`, `evidence` and `note` alongside the episode ID and `cutSha256`. The script never submits a request.

## What to review

- **Audio** is optional for silent animatics. Use `--require-audio` to require a stream. Quiet stretches under −48 dB lasting at least a second are review hints, including when audio is required. Listen for speech quality, deliberate pauses and sync.
- **Black frames** trigger a review hint when at least 98% of pixels are near black for half a second. Fades can be intentional. Timestamps come from FFmpeg filters, rounded and clipped to the container duration.
- **Rendered captions** can be sampled with `--scan-captions` on portrait cuts. A second decode checks the bottom half at four samples per second on a 540 × 960 grid. The scanner looks for bright strokes that continue faintly under a dark horizontal edge above another line. Two consecutive samples are required. These approximate ranges are intended for white text on translucent dark backgrounds. Striped graphics can trigger false positives. Brief flashes, opaque occlusions, other styles and text in the top half may go undetected. Inspect the original frames at full resolution.

## Check known line boxes exactly

When the renderer can supply geometry, run `python3 scripts/video_qc.py clip.mp4 --layout boxes.json`. Replace the example hash with the SHA-256 of the matching finished cut. Use one rectangle per independent caption line or text plate, with top-left origin in displayed pixels after rotation. Use integer times from the start of playback, with an exclusive end. Boxes in this contract must fit the frame and remain separate. Omit deliberate layers like shadows and backdrops. For moving captions, supply one box per interval of constant geometry.

```json
{
  "cutSha256": "<64 lowercase hex characters>",
  "boxes": [
    {"startMs": 0, "endMs": 750, "x": 24, "y": 600, "width": 400, "height": 48},
    {"startMs": 250, "endMs": 900, "x": 24, "y": 638, "width": 400, "height": 48}
  ]
}
```

These two boxes overlap by 400 × 10 pixels from 250 to 750 ms. Touching edges or consecutive times are fine. Reported box indices start at zero. The geometry check verifies the supplied coordinates. It cannot infer missing lines or prove that the encoded frame matches the layout.
