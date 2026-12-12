"""Review short whole-frame color changes, holds and irregular frame timing."""

import re
import statistics
import subprocess
from collections import deque

FILTER = ("freezedetect=n=0.0007:d=0.5,scale=96:54,format=yuv444p,"
          "signalstats,metadata=mode=print:file=-")
STATS = ("YLOW", "YAVG", "YHIGH", "ULOW", "UAVG", "UHIGH", "VLOW", "VAVG", "VHIGH")
DIFFERENCE = ("YDIF", "UDIF", "VDIF")
FRAME = re.compile(r"^frame:\d+\s+pts:\S+\s+pts_time:([\d.+e-]+)")
PREFIX = "lavfi.signalstats."
START = "lavfi.freezedetect.freeze_start"
END = "lavfi.freezedetect.freeze_end"


def frames(lines):
    timestamp, values = None, {}
    for line in lines:
        header = FRAME.match(line)
        if header:
            if timestamp is not None:
                yield timestamp, values
            timestamp, values = float(header[1]), {}
        else:
            key, _, value = line.strip().partition("=")
            if key.startswith(PREFIX):
                key = key[len(PREFIX):]
            if key in STATS or key in DIFFERENCE or key in (START, END):
                values[key] = float(value)
    if timestamp is not None:
        yield timestamp, values


def abrupt(values):
    return (values["YDIF"] >= 22 or values["UDIF"] >= 16 or values["VDIF"] >= 16)


def similar(before, after):
    # Compare three points per channel so a change in the distribution still
    # registers when the channel averages happen to match.
    return all(abs(before[key] - after[key]) <= 9 for key in STATS)


def excursions(points):
    candidates = deque()
    previous = None
    for time, values in points:
        while candidates and time - candidates[0][0] > 0.20:
            candidates.popleft()
        if previous is not None and time > previous[0] and abrupt(values):
            for first, baseline in candidates:
                if similar(baseline, values):
                    yield first, time
                    candidates.clear()
                    break
            candidates.append((time, previous[1]))
        previous = time, values


def flash_groups(intervals):
    group = []
    for interval in intervals:
        if group and interval[0] - group[-1][1] > 0.75:
            yield group
            group = []
        group.append(interval)
    if group:
        yield group


def scan(command, duration, add):
    freeze = None
    holds = []
    last = None
    steps = deque(maxlen=12)

    def inspect_timing(points):
        nonlocal freeze, last
        for time, values in points:
            if last is not None and time > last:
                step = time - last
                if len(steps) >= 4 and step >= max(0.25, statistics.median(steps) * 6):
                    add("frame_gap_candidate", round(last * 1000), round(time * 1000),
                        "Consecutive displayed frames are separated by an unusually long timestamp gap.",
                        "Check the hold at this point against the intended pacing.")
                else:
                    steps.append(step)
            last = time
            if END in values:
                if freeze is not None:
                    holds.append((freeze, values[END]))
                freeze = None
            if START in values:
                freeze = values[START]
            yield time, values

    motion = command + ["-map", "0:V:0", "-an", "-vf", FILTER,
                        "-fps_mode", "passthrough", "-f", "null", "-"]
    with subprocess.Popen(motion, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          text=True, encoding="utf-8", errors="replace") as process:
        try:
            intervals = excursions(inspect_timing(frames(process.stdout)))
            for group in flash_groups(intervals):
                if len(group) >= 3:
                    add("flicker_candidate", round(group[0][0] * 1000), round(group[-1][1] * 1000),
                        f"{len(group)} brief whole-frame color or brightness changes occurred close together.",
                        "Check playback for unintended flicker or repeated flashes.")
                else:
                    for start, end in group:
                        add("flash_candidate", round(start * 1000), round(end * 1000),
                            "The downscaled frame changes abruptly and returns to a similar color and brightness distribution within 200 ms.",
                            "Step through the original frames and check for a bad frame or deliberate flash.")
        except (KeyError, ValueError):
            process.kill()
            raise ValueError("Motion analysis returned invalid frame statistics.") from None
        if process.wait() or last is None:
            raise ValueError("Motion analysis could not read the displayed frames.")
    if freeze is not None:
        end = min(duration / 1000, last + (statistics.median(steps) if steps else 0))
        holds.append((freeze, end))
    # Coalesce touching holds to keep small changes within a largely still
    # picture from creating several review items.
    merged = []
    for start, end in holds:
        if merged and merged[-1][1] == start:
            merged[-1] = merged[-1][0], end
        else:
            merged.append((start, end))
    for start, end in merged:
        if start <= 0.025 and end >= last:
            evidence = "The picture stays nearly unchanged throughout the decoded video."
            note = "Confirm this was intended to be a still-image export."
        else:
            evidence = "The decoded picture stays nearly unchanged for at least half a second."
            note = "Check whether this hold or still shot is intentional."
        add("freeze_candidate", round(start * 1000), round(end * 1000), evidence, note)
