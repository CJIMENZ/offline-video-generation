"""Exercise batch and motion checks with generated picture and timing controls."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg")
class Batch(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.cuts = self.root / "cuts"
        self.cuts.mkdir()

    def create_cut(self, name, colors, timestamps=None):
        timing = [] if timestamps is None else ["-vf", f"setpts={timestamps}"]
        pixels = b"".join(bytes(color) * (96 * 54) for color in colors)
        command = [
            "ffmpeg", "-v", "error", "-nostdin", "-f", "rawvideo", "-pixel_format", "rgb24",
            "-video_size", "96x54", "-framerate", "24", "-i", "pipe:0",
            *timing, "-fps_mode", "passthrough", "-c:v", "ffv1", str(self.cuts / name),
        ]
        subprocess.run(command, input=pixels, check=True)

    def run_batch(self, output, *flags, status=0):
        result = subprocess.run(
            [sys.executable, str(SCRIPTS / "batch_video_qc.py"), self.cuts, "--out", output, *flags],
            text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, status, result.stderr or result.stdout)
        self.assertNotIn(str(self.root), result.stdout + result.stderr)
        return read_json(output / "manifest.json")

    def test_flash_flicker_freeze_vfr_and_controls(self):
        control = [(65 + i * 2,) * 3 for i in range(36)]
        flash = control.copy()
        flash[12] = (0, 138, 70)  # Similar luma to the gray control, different chroma.
        flicker = control.copy()
        for index in (6, 12, 18):
            flicker[index] = (255, 255, 255)
        self.create_cut("control.mkv", control)
        self.create_cut("flash.mkv", flash)
        self.create_cut("flicker.mkv", flicker)
        self.create_cut("freeze.mkv", control[:12] + [control[11]] * 15 + control[12:])
        self.create_cut("still.mkv", [(80, 80, 80)] * 36)
        self.create_cut("gap.mkv", control, "N+if(gte(N\\,12)\\,12\\,0)")
        output = self.root / "motion"
        manifest = self.run_batch(output, "--zip")

        by_name = {}
        self.assertTrue(all(cut["timing"]["status"] == "unmeasured" for cut in manifest["cuts"]))
        for cut in manifest["cuts"]:
            report = read_json(output / cut["reportPath"])
            self.assertTrue(report["checks"]["motion"])
            by_name[cut["fileName"]] = report["findings"]
        self.assertEqual(by_name["control.mkv"], [])
        self.assertEqual(self.interval(by_name["flash.mkv"], "flash_candidate"), (500, 542))
        self.assertEqual(self.interval(by_name["flicker.mkv"], "flicker_candidate"), (250, 792))
        self.assertEqual(self.interval(by_name["freeze.mkv"], "freeze_candidate"), (458, 1125))
        self.assertEqual(self.interval(by_name["still.mkv"], "freeze_candidate"), (0, 1500))
        self.assertEqual(self.interval(by_name["gap.mkv"], "frame_gap_candidate"), (458, 1000))
        with ZipFile(output.with_suffix(".zip")) as bundle:
            self.assertIsNone(bundle.testzip())
            self.assertEqual(set(bundle.namelist()),
                             {"manifest.json", *(cut["reportPath"] for cut in manifest["cuts"])})

    def test_duplicates_bad_input_and_timing_receipts(self):
        original = self.cuts / "A.mkv"
        duplicate = self.cuts / "B.mkv"
        self.create_cut(original.name, [(65 + i * 2,) * 3 for i in range(24)])
        shutil.copyfile(original, duplicate)
        (self.cuts / "C.mp4").write_bytes(b"invalid video")
        (self.cuts / "Skip.mp4").symlink_to(original)
        expected = self.root / "expected.json"
        expected.write_text(json.dumps({original.name: 2, duplicate.name: 1}), encoding="utf-8")
        output = self.root / "batch"
        manifest = self.run_batch(output, "--expect", expected, status=2)
        self.assertEqual(manifest["summary"], dict(total=3, cached=1, warn=1, fail=1,
                                                   incomplete=1, **{"pass": 1}))
        first, second, broken = manifest["cuts"]
        self.assertEqual(first["timing"]["deltaSeconds"], -1)
        self.assertEqual(second["duplicateOf"], original.name)
        self.assertEqual(second["timing"]["status"], "match")
        self.assertEqual(read_json(output / broken["reportPath"])["status"], "incomplete")

        expected.write_text(json.dumps({original.name: 1, duplicate.name: 2}), encoding="utf-8")
        new_output = self.root / "reuse"
        again = self.run_batch(new_output, "--expect", expected, "--reuse", output, status=2)
        self.assertEqual(again["summary"]["cached"], 2)
        self.assertEqual([cut["status"] for cut in again["cuts"]], ["pass", "warn", "fail"])
        self.run_batch(new_output, "--expect", expected, status=2)
        self.assertEqual(read_json(new_output / "manifest.json"), again)

        stale_report = output / first["reportPath"]
        stale = read_json(stale_report)
        del stale["media"]
        stale_report.write_text(json.dumps(stale), encoding="utf-8")
        other_report = output / second["reportPath"]
        valid_duplicate = other_report.read_text(encoding="utf-8")
        other_report.write_text("{}", encoding="utf-8")
        repaired = self.run_batch(self.root / "repaired", "--reuse", output, status=2)
        self.assertFalse(repaired["cuts"][0]["cached"])
        self.assertEqual(repaired["cuts"][0]["durationSeconds"], 1)
        other_report.write_text(valid_duplicate, encoding="utf-8")

        duplicate.unlink()
        self.create_cut(duplicate.name, [(65 + i * 2,) * 3 for i in range(48)])
        changed = self.run_batch(self.root / "changed", "--expect", expected, "--reuse", output, status=2)
        self.assertTrue(changed["cuts"][0]["cached"])
        self.assertFalse(changed["cuts"][1]["cached"])
        self.assertNotEqual(changed["cuts"][1]["sha256"], second["sha256"])
        self.assertEqual(changed["cuts"][1]["timing"]["status"], "match")

    def interval(self, findings, code):
        matching = [finding for finding in findings if finding["code"] == code]
        self.assertEqual(len(matching), 1, findings)
        return matching[0]["startMs"], matching[0]["endMs"]


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
