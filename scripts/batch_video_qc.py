#!/usr/bin/env python3
"""Run offline cut preflight on every movie in a local folder."""

import argparse
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from zipfile import ZIP_DEFLATED, ZipFile

from video_qc import digest, inspect, revision

EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}
REPORT_PATH = re.compile(r"reports/[0-9]+-[a-zA-Z0-9_-]+\.json")
DURATION_CODE = "duration_mismatch"
KIND = "cut-preflight-batch"


def read_json(path):
    with path.open(encoding="utf-8") as source:
        return json.load(source)


def write_json(path, value):
    with path.open("x", encoding="utf-8") as target:
        json.dump(value, target, ensure_ascii=False, allow_nan=False, indent=2)
        target.write("\n")


def engine():
    """Invalidate saved results when scanner code or FFmpeg version changes."""
    fingerprint = sha256()
    for script in ("video_qc.py", "caption_scan.py", "motion_scan.py", "batch_video_qc.py"):
        fingerprint.update(Path(__file__).with_name(script).read_bytes())
    for program in ("ffmpeg", "ffprobe"):
        version = subprocess.run([program, "-version"], capture_output=True, check=True)
        fingerprint.update(version.stdout)
    return fingerprint.hexdigest()


def previous_reports(folder, scanner, checks):
    if folder is None:
        return {}
    manifest = read_json(folder / "manifest.json")
    if not isinstance(manifest, dict) or manifest.get("kind") != KIND or manifest.get("schemaVersion") != 1:
        raise ValueError("The reusable folder requires a cut preflight batch manifest.")
    if manifest.get("engineSha256") != scanner or manifest.get("options") != checks:
        return {}
    reused = {}
    for entry in manifest["cuts"]:
        try:
            report_path, sha = entry["reportPath"], entry["sha256"]
            if not REPORT_PATH.fullmatch(report_path) or not re.fullmatch("[a-f0-9]{64}", sha):
                continue
            if (folder / "reports").is_symlink() or (folder / report_path).is_symlink():
                continue
            report = read_json(folder / report_path)
            media = report["media"]
            duration = media["durationMs"]
            if (report["schemaVersion"] != 1 or report["cutSha256"] != sha
                    or not report["checks"]["decode"] or not report["checks"]["motion"]
                    or report["status"] not in {"pass", "review", "fail"}
                    or any(type(media[key]) is not int or media[key] <= 0
                           for key in ("durationMs", "width", "height"))):
                continue
            findings = report["findings"]
            if not isinstance(findings, list) or any(
                type(item["startMs"]) is not int or type(item["endMs"]) is not int
                or not 0 <= item["startMs"] < item["endMs"] <= duration
                or item["severity"] not in {"review", "error"}
                or any(not isinstance(item[key], str) for key in ("code", "evidence", "note"))
                for item in findings
            ):
                continue
            report["findings"] = [item for item in findings if item["code"] != DURATION_CODE]
        except (OSError, ValueError, TypeError, KeyError):
            continue
        reused[sha] = report
    return reused


def expected_durations(path, names):
    if path is None:
        return {}
    values = read_json(path)
    if not isinstance(values, dict) or any(name not in names for name in values):
        raise ValueError("Expected durations must map exact input filenames to seconds.")
    if any(type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds <= 0
           for seconds in values.values()):
        raise ValueError("Expected durations must be finite positive numbers in seconds.")
    return values


def incomplete(error):
    return {"schemaVersion": 1, "status": "incomplete", "error": error}


def inspect_cut(path, checks, reports):
    sha, cached = None, False
    try:
        initial = revision(path)
        sha = digest(path)
        if sha in reports:
            report, cached = reports[sha], True
        else:
            report = inspect(SimpleNamespace(clip=path, require_audio=checks["requireAudio"],
                                             scan_captions=checks["scanCaptions"], layout=None,
                                             scan_motion=True, skip_nonportrait_captions=True),
                             fingerprint=(initial, sha))
        if revision(path) != initial:
            return incomplete("The cut changed during inspection."), None, False
    except subprocess.CalledProcessError as exc:
        error = "Probe failed." if exc.cmd[0] == "ffprobe" else "Media decode failed."
        return incomplete(error), sha, False
    except (OSError, ValueError, KeyError, OverflowError):
        return incomplete("The cut could not be assessed. Check the local file and FFmpeg decode."), sha, False
    reports[sha] = report
    return deepcopy(report), sha, cached


def record_duration(report, expected, tolerance):
    actual = report.get("media", {}).get("durationMs")
    if actual is None:
        return {"status": "unavailable", "actualSeconds": None}
    receipt = {"actualSeconds": actual / 1000}
    if expected is None:
        return {"status": "unmeasured", **receipt}
    delta = round(actual / 1000 - expected, 6)
    match = abs(delta) <= tolerance
    if not match:
        report["findings"].append({
            "code": DURATION_CODE, "severity": "review", "startMs": 0, "endMs": actual,
            "evidence": f"Expected {expected:.3f} seconds. Container reports {actual / 1000:.3f} seconds.",
            "note": "Compare the exported cut against the intended timeline and playback speed.",
        })
    return {"status": "match" if match else "mismatch", "expectedSeconds": expected,
            "deltaSeconds": delta, "toleranceSeconds": tolerance, **receipt}


def run(args):
    folder = args.folder.resolve()
    movies = sorted((path for path in folder.iterdir()
                     if path.suffix.lower() in EXTENSIONS and not path.is_symlink() and path.is_file()),
                    key=lambda path: (path.name.casefold(), path.name))
    if not movies:
        raise ValueError("The folder contains no supported local movies.")
    if not math.isfinite(args.duration_tolerance) or args.duration_tolerance < 0:
        raise ValueError("Duration tolerance must be a finite nonnegative number in seconds.")
    expected = expected_durations(args.expect, {path.name for path in movies})
    scanner = engine()
    options = {"scanCaptions": args.scan_captions, "requireAudio": args.require_audio}
    reused = previous_reports(args.reuse, scanner, options)

    if args.out is None:
        output = Path(tempfile.mkdtemp(prefix="cut-preflight-", dir=folder.parent))
    else:
        output = args.out.absolute()
        output.mkdir()
    archive = None
    if args.zip:
        archive = output.with_name(output.name + ".zip")
        if archive.exists() or archive.is_symlink():
            raise ValueError("The ZIP output already exists.")
    (output / "reports").mkdir()

    cuts, duplicates = [], {}
    summary = {"total": len(movies), "pass": 0, "warn": 0, "fail": 0, "cached": 0, "incomplete": 0}
    for index, movie in enumerate(movies, start=1):
        report, sha, cached = inspect_cut(movie, options, reused)
        receipt = record_duration(report, expected.get(movie.name), args.duration_tolerance)
        if report["status"] != "incomplete":
            report["findings"].sort(key=lambda finding: (finding["startMs"], finding["code"]))
            if report["status"] != "fail":
                report["status"] = "review" if report["findings"] else "pass"
        status = {"pass": "pass", "review": "warn", "fail": "fail", "incomplete": "fail"}[report["status"]]
        stem = re.sub(r"[^a-zA-Z0-9_-]+", "-", movie.stem).strip("-")[:80] or "cut"
        report_path = f"reports/{index:04d}-{stem}.json"
        write_json(output / report_path, report)
        cut = {"fileName": movie.name, "reportPath": report_path, "status": status,
               "sha256": sha, "durationSeconds": receipt["actualSeconds"],
               "timing": receipt, "cached": cached}
        if movie.name in expected:
            cut["expectedDurationSeconds"] = expected[movie.name]
        if sha is not None:
            first = duplicates.setdefault(sha, movie.name)
            if first != movie.name:
                cut["duplicateOf"] = first
        cuts.append(cut)
        summary[status] += 1
        summary["cached"] += cached
        summary["incomplete"] += report["status"] == "incomplete"

    manifest = {"schemaVersion": 1, "kind": KIND,
                "generatedAt": datetime.now(timezone.utc).isoformat(),
                "engineSha256": scanner, "options": options, "summary": summary, "cuts": cuts}
    write_json(output / "manifest.json", manifest)
    if archive is not None:
        with ZipFile(archive, "x", compression=ZIP_DEFLATED) as bundle:
            bundle.write(output / "manifest.json", "manifest.json")
            for cut in cuts:
                bundle.write(output / cut["reportPath"], cut["reportPath"])
    print(json.dumps({"folder": output.name, "zip": archive.name if archive else None, **summary}))
    return 2 if summary["incomplete"] else int(summary["fail"] > 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--out", type=Path, help="New output folder (default: create beside the input folder)")
    parser.add_argument("--zip", action="store_true", help="Also create a ZIP of the manifest and reports")
    parser.add_argument("--require-audio", action="store_true", help="Fail files without an audio stream")
    parser.add_argument("--scan-captions", action="store_true", help="Sample captions in portrait cuts")
    parser.add_argument("--expect", type=Path, help="JSON object mapping input filenames to expected seconds")
    parser.add_argument("--duration-tolerance", type=float, default=0.1, help="Allowed timing difference in seconds")
    parser.add_argument("--reuse", type=Path, help="Reuse matching checks from a trusted previous output folder")
    try:
        return run(parser.parse_args())
    except (OSError, subprocess.CalledProcessError):
        message = "Cannot read inputs, run FFmpeg, or create fresh outputs."
    except (json.JSONDecodeError, KeyError, TypeError, OverflowError):
        message = "Cannot read the expected durations or previous batch manifest."
    except ValueError as exc:
        message = str(exc)
    print(json.dumps({"status": "incomplete", "error": message}), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
