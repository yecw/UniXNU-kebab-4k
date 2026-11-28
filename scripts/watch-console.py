#!/usr/bin/env python3
"""Continuously record the UniXNU kebab USB console.

The device re-enumerates on every boot, so a single open() goes stale and the
next boot's first lines are lost - which is exactly the part that carries the
display initialisation. This keeps reopening the port, inserts a marker per
reopen, and appends everything to one file so a reboot can be read end to end.

    python3 scripts/watch-console.py logs/console.log 3600
"""
import glob
import os
import select
import sys
import time

IDLE_REOPEN_S = 20


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else "logs/console.log"
    seconds = int(sys.argv[2]) if len(sys.argv) > 2 else 3600
    deadline = time.time() + seconds
    fd = None
    last_data = time.time()

    with open(path, "ab") as out:
        out.write(b"\n=== recorder start ===\n")
        out.flush()
        while time.time() < deadline:
            if fd is None:
                for cand in sorted(glob.glob("/dev/cu.usbmodem*")):
                    try:
                        fd = os.open(cand, os.O_RDONLY | os.O_NONBLOCK)
                    except OSError:
                        continue
                    out.write(f"\n=== boot: {cand} {time.strftime('%H:%M:%S')} ===\n".encode())
                    out.flush()
                    last_data = time.time()
                    break
            if fd is None:
                time.sleep(0.3)
                continue
            try:
                ready, _, _ = select.select([fd], [], [], 0.3)
            except OSError:
                ready = []
            if ready:
                try:
                    chunk = os.read(fd, 65536)
                except OSError:
                    chunk = b""
                if chunk:
                    out.write(chunk)
                    out.flush()
                    last_data = time.time()
            if time.time() - last_data > IDLE_REOPEN_S:
                # the port may be the same device but a new boot; reopen to be sure
                try:
                    os.close(fd)
                except OSError:
                    pass
                fd = None
                last_data = time.time()
        if fd is not None:
            os.close(fd)


if __name__ == "__main__":
    main()
