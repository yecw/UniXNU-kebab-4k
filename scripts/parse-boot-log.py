#!/usr/bin/env python3
"""Summarise a UniXNU kebab USB-console capture.

The port emits markers as `NNN : label` followed by hex values on their own
lines, and the display probes interleave a process name with the first value, so
a raw grep hides the interesting parts. This prints the boot timeline, the exec
sequence, and every framebuffer selector with its return code and call shape.

    python3 scripts/parse-boot-log.py logs/cap15.log
"""
import re
import sys
from pathlib import Path

HEX = re.compile(r"^(?:([A-Za-z_.\-]+))?(0x[0-9a-fA-F]+)$")
MARK = re.compile(r"^(\d+)\s*:\s*(.*)$")
SKIP_LABELS = {"cs blob add entry", "cs blob: macf verdict", "fb: selector"}


def read(path):
    lines = Path(path).read_text(errors="replace").splitlines()
    out = []
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        m = MARK.match(line)
        if not m:
            i += 1
            continue
        stage, label = int(m.group(1)), m.group(2).strip()
        name, values = "", []
        j = i + 1
        while j < len(lines):
            raw = lines[j].strip()
            if not raw:
                j += 1
                continue
            hm = HEX.match(raw)
            if hm:
                if hm.group(1):
                    name = hm.group(1)
                values.append(int(hm.group(2), 16))
                j += 1
                continue
            if MARK.match(raw):
                break
            # free text after a marker is the value (panic text, exec name)
            name = name or raw
            j += 1
        out.append((stage, label, name, values))
        i = j
    return out


def main():
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    entries = read(sys.argv[1])

    timeline = [e for e in entries if e[1] not in SKIP_LABELS]
    print("=== timeline ===")
    for stage, label, name, values in timeline:
        extra = " ".join(f"0x{v:x}" for v in values[:6])
        who = f" {name}" if name else ""
        print(f"{stage:3d} {label}{who} {extra}".rstrip())

    execs = [e for e in entries if e[0] == 347]
    if execs:
        print("\n=== exec order ===")
        print(" ".join((e[2] or "?").strip() for e in execs))

    calls = [e for e in entries if e[0] == 356]
    if calls:
        print("\n=== framebuffer selectors ===")
        for _stage, _label, name, v in calls:
            if len(v) >= 2:
                shape = f"in {v[2]}/{v[3]} out {v[4]}/{v[5]}" if len(v) >= 6 else ""
                print(f"{name or '?':16s} sel {v[0]:3d} ret 0x{v[1]:08x} {shape}")

    presents = [e for e in entries if e[0] == 358]
    if presents:
        print("\n=== presents ===")
        for _stage, _label, _name, v in presents:
            print(" ".join(f"0x{x:x}" for x in v))

    counts = {}
    for stage, _label, _name, _values in entries:
        counts[stage] = counts.get(stage, 0) + 1
    print("\n=== marker counts ===")
    print(" ".join(f"{k}:{counts[k]}" for k in sorted(counts)))


if __name__ == "__main__":
    main()
