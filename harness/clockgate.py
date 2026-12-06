#!/usr/bin/env python3
"""siliconref clock gate — GB10 GPU-latch detector (after @christopherowen, 2026-12-05).

A GB10 can silently latch at ~611 MHz / 12.5 W after a kernel RTC write
(systemd-timesyncd rtcsync path); nvidia-smi reports max clocks and no
throttle reason, so benchmarks on a latched node look "honest" at 45% of
real speed. This gate samples clocks under GPU load and returns a verdict
that goes INSIDE every receipt:

  PASS    util>50% and sm clock >= 1500 MHz  -> node healthy, measure
  LATCHED util>50% and sm clock <  1500 MHz  -> refuse to publish numbers
  SKIPPED util<=50% during all samples       -> no load observed, note in receipt

Fix for vulnerable hosts (chrony + rtcsync off): see
github.com/christopherowen/spark-ds41f docs/recovery.md
"""
from __future__ import annotations

import json
import subprocess
import time


def sample(n=6, interval=2.5):
    """Return list of {sm_mhz, power_w, util_pct} via nvidia-smi."""
    out = subprocess.run(
        ["nvidia-smi", "--query-gpu=clocks.sm,power.draw,utilization.gpu",
         "--format=csv,noheader,nounits"],
        capture_output=True, text=True, timeout=30).stdout
    rows = []
    for _ in range(n):
        try:
            a, b, c = [float(x) for x in out.strip().split(",")[:3]]
            rows.append({"sm_mhz": a, "power_w": b, "util_pct": c})
        except (ValueError, IndexError):
            pass
        time.sleep(interval)
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=clocks.sm,power.draw,utilization.gpu",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=30).stdout
    return rows


def clock_gate(threshold_mhz=1500, min_util=50.0, samples=6):
    rows = sample(n=samples)
    if not rows:
        return {"verdict": "SKIPPED", "reason": "nvidia-smi unreadable", "samples": []}
    loaded = [r for r in rows if r["util_pct"] > min_util]
    if not loaded:
        return {"verdict": "SKIPPED", "reason": "no GPU load observed during sampling",
                "samples": rows}
    worst = min(loaded, key=lambda r: r["sm_mhz"])
    if worst["sm_mhz"] < threshold_mhz:
        return {"verdict": "LATCHED",
                "reason": f"sm clock {worst['sm_mhz']:.0f} MHz under {worst['util_pct']:.0f}% load "
                          f"(power {worst['power_w']:.1f} W) — node suspected latched; "
                          f"pull AC 1-5 min, see recovery.md",
                "samples": rows}
    return {"verdict": "PASS", "samples": rows}


if __name__ == "__main__":
    import sys
    g = clock_gate()
    print(json.dumps(g, indent=1))
    sys.exit(0 if g["verdict"] != "LATCHED" else 2)
