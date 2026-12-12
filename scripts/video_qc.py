#!/usr/bin/env python3
"""Read-only preflight for local rendered cuts. Emits one JSON report on stdout."""

import argparse
import hashlib
import json
import math
import re
import subprocess
import sys
from pathlib import Path

from caption_scan import scan
from motion_scan import scan as scan_motion


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as source:
        for data in iter(lambda: source.read(1024 * 1024), b""):
            value.update(data)
    return value.hexdigest()


def revision(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def probe(path):
    command = [
        "ffprobe", "-v", "error", "-protocol_whitelist", "file", "-show_entries",
        "format=duration:stream=codec_type,codec_name,width,height,avg_frame_rate,channels"
        ":stream_disposition=attached_pic:stream_side_data=rotation", "-of", "json", str(path),
    ]
    result = subprocess.run(command, capture_output=True, check=True)
    source = json.loads(result.stdout)
    streams = source.get("streams", [])
    video = next((s for s in streams if s["codec_type"] == "video"
                  and not s.get("disposition", {}).get("attached_pic")), None)
    if not video:
        raise ValueError("A video stream is required.")
    audio = next((s for s in streams if s["codec_type"] == "audio"), None)
    seconds = float(source.get("format", {}).get("duration", 0))
    if not math.isfinite(seconds) or seconds < 0.001:
        raise ValueError("A finite positive duration is required.")
    width, height = video["width"], video["height"]
    if any(int(s.get("rotation", 0)) % 180 == 90 for s in video.get("side_data_list", [])):
        width, height = height, width
    return {
        "durationMs": round(seconds * 1000), "width": width, "height": height,
        "videoCodec": video.get("codec_name"), "frameRate": video.get("avg_frame_rate"),
        "audioCodec": audio.get("codec_name") if audio else None,
        "audioChannels": audio.get("channels") if audio else 0,
    }


def segments(log):
    """Read machine-observable intervals only. Do not copy input tags or paths."""
    black = r"(?m)^\[(?:Parsed_)?blackdetect[^\]]*\] black_start:([\d.e+-]+) black_end:([\d.e+-]+)"
    quiet = r"(?m)^\[(?:Parsed_)?silencedetect[^\]]*\] silence_(start|end): ([\d.e+-]+)"
    for start, end in re.findall(black, log):
        yield "black", float(start), float(end)
    start = None
    for kind, value in re.findall(quiet, log):
        if kind == "start":
            start = float(value)
        elif start is not None:
            yield "silence", start, float(value)
            start = None


def check_layout(layout, report, add):
    if not isinstance(layout, dict) or layout.get("cutSha256") != report["cutSha256"]:
        raise ValueError("Caption layout does not match this cut's SHA-256.")
    boxes = layout.get("boxes")
    if not isinstance(boxes, list) or not boxes:
        raise ValueError("The caption layout requires a nonempty boxes array.")
    media = report["media"]
    records = []
    for index, box in enumerate(boxes):
        keys = ("startMs", "endMs", "x", "y", "width", "height")
        if not isinstance(box, dict) or any(type(box.get(k)) is not int for k in keys):
            raise ValueError(f"Caption box {index} requires integer times and pixel values.")
        start, end, x, y, w, h = (box[k] for k in keys)
        if not 0 <= start < end <= media["durationMs"] or min(w, h) <= 0:
            raise ValueError(f"Caption box {index} has invalid timing or dimensions.")
        if x < 0 or y < 0 or x + w > media["width"] or y + h > media["height"]:
            add("caption_bounds", start, end, f"Box {index} goes outside the frame.",
                "Reflow this caption into the visible area.", "error")
        records.append((start, end, x, x + w, y, y + h, index))

    active = []
    for record in sorted(records):
        start, end, left, right, top, bottom, index = record
        active = [r for r in active if r[1] > start]
        for _, stop, x0, x1, y0, y1, other in active:
            dx = min(right, x1) - max(left, x0)
            dy = min(bottom, y1) - max(top, y0)
            if dx > 0 and dy > 0:
                add("caption_overlap", start, min(end, stop),
                    f"Boxes {other} and {index} intersect by {dx} × {dy} pixels.",
                    "Separate the caption lines or use one shared text plate.", "error")
        active.append(record)


def inspect(args, *, fingerprint=None):
    path = args.clip.resolve()
    if not path.is_file():
        raise ValueError("The clip is missing or not a local file.")
    if fingerprint is None:
        initial = revision(path)
        sha = digest(path)
    else:
        initial, sha = fingerprint
    media = probe(path)
    duration = media["durationMs"]
    report = {
        "schemaVersion": 1, "cutSha256": sha, "media": media,
        "checks": {"audioRequired": args.require_audio, "captionScan": False,
                   "layout": False, "decode": False}, "findings": [],
    }

    def add(code, start, end, evidence, note, severity="review"):
        start, end = max(0, start), min(duration, end)
        if start < end:
            report["findings"].append({
                "code": code, "severity": severity, "startMs": start, "endMs": end,
                "evidence": evidence, "note": note,
            })

    if args.layout:
        layout = json.loads(args.layout.read_text(encoding="utf-8"))
        check_layout(layout, report, add)
        report["checks"]["layout"] = True

    command = ["ffmpeg", "-nostdin", "-nostats", "-hide_banner", "-xerror",
               "-abort_on", "empty_output_stream", "-protocol_whitelist", "file", "-i", str(path)]
    decode = command + ["-map", "0:V:0", "-vf", "blackdetect=d=0.5:pix_th=0.10:pic_th=0.98"]
    if media["audioCodec"]:
        decode += ["-map", "0:a:0", "-af", "silencedetect=noise=-48dB:duration=1"]
    elif args.require_audio:
        add("audio_missing", 0, duration, "No audio stream was found.",
            "Check the audio export settings and mix.", "error")
    run = subprocess.run(decode + ["-f", "null", "-"], capture_output=True, check=True)
    report["checks"]["decode"] = True
    for kind, first, last in segments(run.stderr.decode("utf-8", "replace")):
        if kind == "black":
            add(kind, round(first * 1000), round(last * 1000),
                "At least 98% of the frame is near black for 0.5 seconds or longer.",
                "Check this transition for an unintended gap.")
        else:
            add(kind, round(first * 1000), round(last * 1000),
                "Audio below -48 dB for at least one second.",
                "Confirm the quiet interval is intentional.")
    if getattr(args, "scan_motion", False):
        scan_motion(command, duration, add)
        report["checks"]["motion"] = True
    portrait = media["width"] < media["height"]
    if args.scan_captions and (portrait or not getattr(args, "skip_nonportrait_captions", False)):
        if not portrait:
            raise ValueError("Pixel caption scanning is for portrait cuts only.")
        for start, end, row in scan(command, duration):
            add("caption_occlusion_candidate", start, end,
                f"Multiple bright strokes fade abruptly around {row / 9.6:.1f}% "
                "down the frame, with another bright line below.",
                "Inspect for a caption plate covering the previous line.")
        report["checks"]["captionScan"] = True
    if revision(path) != initial:
        raise ValueError("The cut changed during inspection. Run again on a stable copy.")
    report["findings"].sort(key=lambda item: (item["startMs"], item["code"]))
    errors = any(f["severity"] == "error" for f in report["findings"])
    report["status"] = "fail" if errors else "review" if report["findings"] else "pass"
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("clip", type=Path)
    parser.add_argument("--require-audio", action="store_true", help="Fail if the cut has no audio stream")
    parser.add_argument("--scan-captions", action="store_true", help="Sample portrait captions at 4 fps")
    parser.add_argument("--scan-motion", action="store_true", help="Review possible flashes and holds")
    parser.add_argument("--layout", type=Path, help="Check renderer-supplied caption box JSON")
    try:
        report = inspect(parser.parse_args())
    except subprocess.CalledProcessError as exc:
        message = "Probe failed." if exc.cmd[0] == "ffprobe" else "Media decode failed."
    except OSError:
        message = "Cannot read input or run FFmpeg tools. Check local paths and installation."
    except (ValueError, KeyError, OverflowError) as exc:
        message = str(exc)
    else:
        print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
        return int(report["status"] == "fail")
    print(json.dumps({"schemaVersion": 1, "status": "incomplete", "error": message}))
    return 2


if __name__ == "__main__":
    sys.exit(main())
