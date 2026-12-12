"""Optional, conservative visual hint for stacked white-on-dark portrait captions."""

import re
import statistics
import subprocess

WIDTH, HEIGHT = 540, 480
STEP_MS = 250
# Look for distinct narrow bright strokes (exclude large background regions).
STROKE = re.compile(rb"[\xbe-\xff]{2,}")


def suspect_boundary(frame):
    """Find bright strokes that continue faintly underneath a dark horizontal edge.

    A normal baseline ends cleanly. Under a second translucent caption plate,
    several glyphs instead turn dark at the same row, with their outlines still
    visible in the next few rows. Require another line of strokes below.
    """
    rows = [frame[i:i + WIDTH] for i in range(0, len(frame), WIDTH)]
    for y in range(1, len(rows) - 8):
        above = rows[y - 1]
        strokes = [m.span() for m in STROKE.finditer(above) if m.end() - m.start() <= 18]
        if len(strokes) < 6:
            continue
        contrast = []
        for left, right in strokes:
            center = (left + right) // 2
            if rows[y][center] > 80:
                continue
            # Compare with dark background on either side of this stroke.
            sides = [x for x in (left - 2, right + 1) if 0 <= x < WIDTH and above[x] < 70]
            if sides:
                for row in rows[y:y + 3]:
                    contrast.append(row[center] - sum(row[x] for x in sides) / len(sides))
        if len(contrast) < 3 * max(6, len(strokes) * 0.25):
            continue
        if statistics.median(contrast) < 7:
            continue
        if any(len(STROKE.findall(row)) >= 5 for row in rows[y + 8:y + 48]):
            return y + HEIGHT
    return None


def scan(command, duration_ms):
    """Stream a bounded frame at a time. Return approximate, contiguous ranges."""
    filters = "fps=4:start_time=0,scale=540:960,format=gray,crop=540:480:0:480"
    args = command + ["-map", "0:V:0", "-vf", filters, "-f", "rawvideo", "pipe:1"]
    hits = []
    with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
        index = 0
        while True:
            data = process.stdout.read(WIDTH * HEIGHT)
            if not data:
                break
            if len(data) != WIDTH * HEIGHT:
                raise ValueError("Caption sampling returned a partial frame.")
            row = suspect_boundary(data)
            start = index * STEP_MS
            if row and start < duration_ms:
                end = min(duration_ms, start + STEP_MS)
                if hits and start == hits[-1][1] and abs(hits[-1][2] - row) <= 3:
                    hits[-1][1] = end
                else:
                    hits.append([start, end, row])
            index += 1
        if process.wait() or not index:
            raise ValueError("Caption sampling failed or produced no frames.")
    # Ignore isolated flashes. Return suggestions only, never assert text loss.
    return [hit for hit in hits if hit[1] - hit[0] >= 2 * STEP_MS]
