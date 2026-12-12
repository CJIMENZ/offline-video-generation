"""Integration tests using generated media and no project assets."""

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import caption_scan
import video_qc


def synthetic_rows(hidden):
    # White stems on a dark field. A translucent rectangle dims their bottom
    # three pixels. In the control the stems stop at a clean baseline.
    frame = bytearray([18]) * (540 * 480)
    for x in range(120, 320, 20):
        for y in [*range(160, 180), *range(196, 218)]:
            frame[y * 540 + x:y * 540 + x + 5] = bytes([240]) * 5
        if hidden:
            for y in range(180, 183):
                frame[y * 540 + x:y * 540 + x + 5] = bytes([44]) * 5
    return frame


class Pixels(unittest.TestCase):
    def test_media_tags_are_not_findings(self):
        self.assertEqual(list(video_qc.segments("comment: black_start:0 black_end:2")), [])

    def test_clean_stacked_text(self):
        self.assertIsNone(caption_scan.suspect_boundary(synthetic_rows(False)))

    def test_obscured_strokes(self):
        self.assertEqual(caption_scan.suspect_boundary(synthetic_rows(True)), 660)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg")
class CLI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        scratch = tempfile.TemporaryDirectory()
        cls.addClassCleanup(scratch.cleanup)
        cls.folder = Path(scratch.name)
        cls.silent = cls.folder / "-test movie.mkv"
        cls.quiet = cls.folder / "quiet.mkv"
        cls.covered = cls.folder / "covered.mkv"
        command = ["ffmpeg", "-v", "error", "-nostdin"]
        subprocess.run(command + [
            "-f", "lavfi", "-i", "color=red:s=108x192:r=8:d=2",
            "-c:v", "ffv1", str(cls.silent),
        ], check=True)
        subprocess.run(command + [
            "-f", "lavfi", "-i", "color=black:s=192x108:r=8:d=2",
            "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono:d=2",
            "-c:v", "ffv1", "-c:a", "pcm_s16le", str(cls.quiet),
        ], check=True)
        frames = b"".join(bytes(540 * 480) + synthetic_rows(flag)
                          for flag in [False, True, True, True, False, True, False, False])
        subprocess.run(command + [
            "-f", "rawvideo", "-pixel_format", "gray", "-video_size", "540x960",
            "-framerate", "4", "-i", "pipe:0", "-c:v", "ffv1", str(cls.covered)
        ], input=frames, check=True)
        cls.checksum = hashlib.sha256(cls.silent.read_bytes()).hexdigest()

    def run_qc(self, path, *options, rc=0):
        result = subprocess.run([sys.executable, str(SCRIPTS / "video_qc.py"), path, *options],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, rc, result.stderr or result.stdout)
        self.assertNotIn(str(self.folder), result.stdout)
        return json.loads(result.stdout)

    def layout(self, boxes, sha=None):
        path = self.folder / "layout.json"
        path.write_text(json.dumps({"cutSha256": sha or self.checksum, "boxes": boxes}))
        return path

    def test_optional_audio_and_hash(self):
        before = self.silent.stat().st_mtime_ns
        report = self.run_qc(self.silent, "--scan-captions")
        self.assertEqual(report["status"], "pass")
        self.assertEqual(report["cutSha256"], self.checksum)
        self.assertEqual(report["media"]["durationMs"], 2000)
        self.assertTrue(report["checks"]["captionScan"])
        self.assertEqual(self.silent.stat().st_mtime_ns, before)

    def test_audio_required(self):
        report = self.run_qc(self.silent, "--require-audio", rc=1)
        self.assertEqual(report["status"], "fail")
        self.assertEqual(report["findings"][0]["code"], "audio_missing")

    def test_silence_and_black_are_review_only(self):
        report = self.run_qc(self.quiet, "--require-audio")
        self.assertEqual(report["status"], "review")
        self.assertEqual([f["code"] for f in report["findings"]], ["black", "silence"])
        for f in report["findings"]:
            self.assertEqual(f["startMs"], 0)
            self.assertTrue(1750 <= f["endMs"] <= 2000)
            self.assertLessEqual(len(f["evidence"]), 360)
            self.assertLessEqual(len(f["note"]), 600)

    def test_sampled_interval_and_ignore_flash(self):
        result = self.run_qc(self.covered, "--scan-captions")
        found = [f for f in result["findings"] if f["code"] == "caption_occlusion_candidate"]
        self.assertEqual([(f["startMs"], f["endMs"]) for f in found], [(250, 1000)])

    def test_layout_collision_and_bounds(self):
        base = dict(startMs=0, endMs=1400, x=0, y=32, width=60, height=40)
        path = self.layout([dict(base, startMs=750, endMs=2000, y=60), base,
                            dict(base, startMs=1500, endMs=1600, x=80)])
        report = self.run_qc(self.silent, "--layout", path, rc=1)
        self.assertEqual([f["code"] for f in report["findings"]], ["caption_overlap", "caption_bounds"])
        collision = report["findings"][0]
        self.assertEqual((collision["startMs"], collision["endMs"]), (750, 1400))
        self.assertIn("60 × 12", collision["evidence"])

    def test_touching_boundaries(self):
        base = dict(startMs=0, endMs=1000, x=0, y=32, width=40, height=40)
        path = self.layout([base, dict(base, startMs=1000, endMs=1800), dict(base, x=40)])
        self.assertEqual(self.run_qc(self.silent, "--layout", path)["status"], "pass")

    def test_bad_or_stale_layout(self):
        for boxes, sha, message in [([], "a" * 64, "SHA-256"), ([{"width": -1}], None, "integer")]:
            report = self.run_qc(self.silent, "--layout", self.layout(boxes, sha), rc=2)
            self.assertEqual(report["status"], "incomplete")
            self.assertIn(message, report["error"])

    def test_audio_only_file(self):
        audio = self.folder / "tone.wav"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=d=1", str(audio)],
                       check=True)
        report = self.run_qc(audio, rc=2)
        self.assertIn("video stream", report["error"])

    def test_missing_and_unreadable(self):
        self.assertEqual(self.run_qc(self.folder / "missing.mp4", rc=2)["status"], "incomplete")
        bad = self.folder / "bad.mp4"
        bad.write_bytes(b"not a movie")
        self.assertEqual(self.run_qc(bad, rc=2)["status"], "incomplete")

    def test_replaced_clip(self):
        args = SimpleNamespace(clip=self.silent, require_audio=False, layout=None, scan_captions=False)
        with patch.object(video_qc, "revision", side_effect=[1, 2]):
            with self.assertRaisesRegex(ValueError, "changed"):
                video_qc.inspect(args)


if __name__ == "__main__":
    unittest.main()
