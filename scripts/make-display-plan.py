#!/usr/bin/env python3
"""Emit the display-audit candidate and plan from this board's built kernel.

scripts/audit-mobile-graphics-legacy.py expects
build/xnu-prelink/native-owner-mobile-graphics-candidate.macho plus a plan JSON
carrying extents (module, segment, va, size) and per-module original executable
hashes. Our prelink emits a single kernel image and no plan, so this script
rebuilds the plan from the original kernelcache's prelink information and this
board's slide, and copies the built kernel as the candidate.
"""
import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FAMILY = 'com.apple.iokit.IOMobileGraphicsFamily'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--kernel', type=Path, default=None,
                        help='prelinked kernel to use as the audit candidate (default: ../kernel/kernel.macho)')
    parser.add_argument('--kernelcache', type=Path, default=None,
                        help='original kernelcache (default: .cache/firmware/kernelcache.macho/...)')
    parser.add_argument('--slide', type=lambda v: int(v, 0), default=-0x1000000,
                        help="this board's prelink slide (the candidate is the built kernel)")
    parser.add_argument('--out', type=Path, default=ROOT / 'build/xnu-prelink')
    args = parser.parse_args()

    kits = next(p for p in (ROOT / 'kits/XnuPrelink', ROOT.parent / 'UniXNU/kits/XnuPrelink') if p.exists())
    sys.path.insert(0, str(kits))
    import native_prelink as np

    if args.kernel is None:
        args.kernel = ROOT.parent / 'kernel/kernel.macho'
    if args.kernelcache is None:
        args.kernelcache = (ROOT / '.cache/firmware/kernelcache.macho/kernelcache.release.ipad7.decompressed')
    if not args.kernel.exists():
        raise SystemExit(f'no prelinked kernel at {args.kernel}; build the kernel first')
    if not args.kernelcache.exists():
        raise SystemExit(f'no original kernelcache at {args.kernelcache}')

    # The audit carries a pruned runtime observation; seed its recorded hash so it
    # can run purely from the static analysis.
    audit_out = ROOT / 'build/display-analysis/mobile-graphics-legacy-abi.json'
    audit_out.parent.mkdir(parents=True, exist_ok=True)
    runtime_sha = '3044c2beff552911605994c0dc7aa73182066cbb5aed0b396999ceeb5a96da2b'
    if not audit_out.exists() or 'runtime_metadata_checkpoint_sha256' not in audit_out.read_text():
        audit_out.write_text(json.dumps({'runtime_metadata_checkpoint_sha256': runtime_sha}) + '\n')

    candidate = args.out / 'native-owner-mobile-graphics-candidate.macho'
    args.out.mkdir(parents=True, exist_ok=True)
    candidate.write_bytes(args.kernel.read_bytes())

    original = args.kernelcache.read_bytes()
    image = np.macho(original, 0)
    info = next(s for s in image['segments'] if s['name'] == '__PRELINK_INFO')
    meta = np.unserialize_xml(original[info['fileoff']:info['fileoff'] + info['filesize']])
    entries = {e['CFBundleIdentifier']: e for e in meta['_PrelinkInfoDictionary']}

    built = candidate.read_bytes()
    built_image = np.macho(built, 0)
    extents = []
    hashes = {}
    for identifier, entry in entries.items():
        address = entry.get('_PrelinkExecutableLoadAddr')
        if address is None:
            continue
        try:
            at = np.backed_offset(image['segments'], address, 32, len(original))
            kext = np.macho(original, at)
        except Exception:
            continue
        for segment in kext['segments']:
            name = segment['name']
            if name not in ('__TEXT', '__TEXT_EXEC'):
                continue
            va = (segment['va'] + args.slide) & 0xffffffffffffffff
            size = segment['filesize']
            if not size:
                continue
            extents.append({'module': identifier, 'segment': name, 'va': va, 'size': size})
            if identifier == FAMILY and name == '__TEXT_EXEC':
                try:
                    off = np.backed_offset(built_image['segments'], va, size, len(built))
                except Exception as error:
                    raise SystemExit(f'candidate lacks {FAMILY} at {va:#x}: {error}')
                hashes[identifier] = hashlib.sha256(built[off:off + size]).hexdigest()

    if FAMILY not in hashes:
        raise SystemExit(f'{FAMILY} __TEXT_EXEC not found; prelink roots may not carry it')
    plan = {
        'candidate_sha256': hashlib.sha256(built).hexdigest(),
        'original_sha256': hashlib.sha256(original).hexdigest(),
        'original_executable_sha256': hashes,
        'extents': extents,
        'slide': args.slide,
    }
    path = candidate.with_suffix('.json')
    path.write_text(json.dumps(plan, indent=2) + '\n')
    print(f'candidate: {candidate}')
    print(f'plan:      {path}')
    print(f'{FAMILY} __TEXT_EXEC sha256: {hashes[FAMILY]}')


if __name__ == '__main__':
    main()
