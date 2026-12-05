#!/bin/sh
# Build, pack, optionally flash, then read the USB console.
#
#   kebab-test.sh                 build + pack only
#   kebab-test.sh --flash         also flash boot_b (needs the phone in fastboot)
#   kebab-test.sh --capture N     read the CDC-ACM console for N seconds first
#   kebab-test.sh --flash --capture 60
#
# The image is named after the kernel digest, so a boot log can always be traced
# back to the exact kernel that produced it. Everything runs from this repository;
# pass UNIXNU=/path if the UniXNU checkout lives elsewhere.
set -eu

ROOT=$(cd "$(dirname "$0")/.." && pwd)
UNIXNU=${UNIXNU:-$(cd "$ROOT/../UniXNU" && pwd)}
OS_NAME=${OS_NAME:-ipados-17.7.11-21H461}
IPSW=${IPSW:-$ROOT/../ipsw/iPad_Pro_HFR_17.7.11_21H461_Restore.ipsw}
UEFI=${UEFI:-$ROOT/../Mu-Silicium}
EDK2=${EDK2:-$UEFI/Mu_Basecore}
WORK=${WORK:-$ROOT/../kebabwork}
# A650 GPU sources: the driver recipe (scripts/build-adreno650.py) takes them from
# this repository instead of the base catalog, which has no Adreno650 component.
export ADRENO650_DRIVER="$ROOT/drivers/Adreno650"
export ADRENO650_KITS="$ROOT/kits"
export ADRENO650_PACKAGE="$ROOT/package"

# Two unmodified modules: the static cache (2478) and the SystemOS cryptex cache
# (76). DarwinBoot and the kernel expect each module to be byte-identical to the
# IPSW with entries in ascending hash order; an ad-hoc merged single module was
# rejected and left every SystemOS binary classified as non-platform.
# Three modules like the reference (sheng: Static + SystemTrustCache +
# AppTrustCache). Module 0 loads as the static cache, module 1 as the second
# static cache (SystemOS platform status), module 2 as an engineering cache.
TRUSTCACHE=${TRUSTCACHE:-$WORK/trustcache/kebab-static-system-app.bundle}
# Data seed: 1 GiB sparse APFS container (seed-data-grow.py --gib 1), packed to
# ~1.2 MB, matching the reference's 1024 MiB. The 32 MiB seed filled up and every
# pageout returned ENOSPC, which marked pages in error and killed the daemons.
# Above 2 GiB RamBlock switches to its big-disk form, which needs the persistent
# store before writes are accepted, so 1 GiB is the volatile limit that works.
DATA_RAMDISK=${DATA_RAMDISK:-$UNIXNU/build/owner-data-fixture/owner-data-skip-1g.dbr}
OUT=${OUT:-$ROOT/build/kebab-test}

FLASH=0
CAPTURE=0
PAYLOAD_ONLY=0
while [ $# -gt 0 ]; do
	case $1 in
	--flash) FLASH=1 ;;
	--payload-only) PAYLOAD_ONLY=1 ;;
	--capture) CAPTURE=$2; shift ;;
	*) echo "unknown argument: $1" >&2; exit 2 ;;
	esac
	shift
done

export PATH="/opt/homebrew/bin:/opt/homebrew/opt/llvm/bin:$PATH"
export UNIXNU_NO_PRAM=1
export UNIXNU_GITHUB_PROXY=https://gh-proxy.com/
if [ -z "${UNIXNU_UNIQUE_CHIP_ID:-}" ] && [ -f "$ROOT/../secrets/UNIXNU_UNIQUE_CHIP_ID" ]; then
	UNIXNU_UNIQUE_CHIP_ID=$(cat "$ROOT/../secrets/UNIXNU_UNIQUE_CHIP_ID")
	export UNIXNU_UNIQUE_CHIP_ID
fi

mkdir -p "$OUT"

echo "=== patch series ==="
"$UNIXNU"/../UniXNU-kebab-4k/scripts/check-patch-series.py 2>/dev/null |
	tail -1 || python3 "$ROOT/scripts/check-patch-series.py" | tail -1

# The kernel step reuses the generated config and tree unless they are refreshed, so a
# defconfig change (CONFIG_XNU_NATIVE_ADRENO, archive paths) would silently not apply.
# refs/alioth/scripts/archive/build-bt1-round.sh:70-78 runs defconfig and tree first for
# exactly this reason.
if [ "${PAYLOAD_ONLY:-0}" -eq 0 ]; then
	if ! ( cd "$UNIXNU" && ./unixnu defconfig kebab_defconfig -D "$ROOT" > "$OUT/defconfig.log" 2>&1 ); then
		tail -5 "$OUT/defconfig.log" >&2; echo "defconfig failed" >&2; exit 1
	fi
	if ! ( cd "$UNIXNU" && ./unixnu tree -D "$ROOT" > "$OUT/tree.log" 2>&1 ); then
		tail -5 "$OUT/tree.log" >&2; echo "tree failed" >&2; exit 1
	fi
fi

echo "=== kernel ==="
# Run in a file so a failed build stops the script: piping into tail would mask
# the exit status and ship the previous kernel under a new name.
if [ "$PAYLOAD_ONLY" -eq 1 ]; then
	echo "skipped (--payload-only)"
else
	if ! ( cd "$UNIXNU" && ./unixnu kernel -D "$ROOT" --uefi "$UEFI" --edk2 "$EDK2" \
		--os "$OS_NAME" --ipsw "$IPSW" --target DEBUG -j 10 > "$OUT/kernel.log" 2>&1 ); then
		tail -5 "$OUT/kernel.log" >&2
		echo "kernel build failed (see $OUT/kernel.log)" >&2
		exit 1
	fi
	tail -2 "$OUT/kernel.log"
fi
KERNEL=$UNIXNU/out/kebab/$OS_NAME/kebab/kernel/kernel.macho
SHA=$(shasum -a 256 "$KERNEL" | cut -c1-16)
echo "kernel $SHA"

# VerifiedRoot signed headers: build-kebab-storage.py reads the 544-byte
# manifest headers and the trusted key from the build tree. Without them it
# silently links zero-length manifests and every owner window fails EAUTH.
POLICY_SRC="$UNIXNU/build/policies/$OS_NAME"
POLICY_DST="$UNIXNU/out/kebab/$OS_NAME/kebab/tree/build"
if [ -d "$POLICY_SRC" ]; then
	mkdir -p "$POLICY_DST/verified-root-OS" "$POLICY_DST/verified-root-SystemOS"
	cp -f "$POLICY_SRC/OS/manifest.header.bin" "$POLICY_SRC/OS/trusted-key.bin" "$POLICY_DST/verified-root-OS/"
	cp -f "$POLICY_SRC/SystemOS/manifest.header.bin" "$POLICY_SRC/SystemOS/trusted-key.bin" "$POLICY_DST/verified-root-SystemOS/"
fi

echo "=== payload ==="
( cd "$UNIXNU" && ./unixnu payload -D "$ROOT" --uefi "$UEFI" --os "$OS_NAME" --ipsw "$IPSW" \
	--target DEBUG -j 10 --owner-trust-cache "$TRUSTCACHE" --data-ramdisk "$DATA_RAMDISK" \
	--kernel-arg kebabbuild=$SHA ) | tail -1

echo "=== image ==="
cp "$WORK/SILICIUM_UEFI-good.fd" "$OUT/fd.bin"
dd if="$UNIXNU/out/kebab/$OS_NAME/kebab/payload/payload.img" of="$OUT/fd.bin" \
	bs=4096 seek=$((0x300000 / 4096)) conv=notrunc status=none
IMG=$WORK/unixnu-kebab-$SHA.img
sh "$ROOT/scripts/pack-bootimg.sh" "$OUT/fd.bin" "$ROOT/../prep/dtb/kebab-live.dtb" "$IMG" | tail -1
echo "image $IMG"

if [ "$CAPTURE" -gt 0 ]; then
	echo "=== console ($CAPTURE s) ==="
	python3 - "$CAPTURE" <<'PY'
import glob, os, select, sys, time

seconds = int(sys.argv[1])
fd = None
data = b""
end = time.time() + seconds
while time.time() < end:
    if fd is None:
        ports = glob.glob("/dev/cu.usbmodem*")
        if ports:
            try:
                fd = os.open(ports[0], os.O_RDONLY | os.O_NONBLOCK)
            except OSError:
                fd = None
    if fd is not None:
        try:
            ready, _, _ = select.select([fd], [], [], 0.3)
        except OSError:
            fd = None
            continue
        if ready:
            try:
                chunk = os.read(fd, 65536)
            except OSError:
                chunk = b""
            if chunk:
                data += chunk
if fd is not None:
    os.close(fd)
text = data.decode("utf-8", "replace")
interesting = [l for l in text.splitlines()
               if not l.startswith("0x") and l.strip() and not l.startswith("335")
               and not l.startswith("336")]
print("\n".join(interesting[-60:]))
PY
fi

if [ "$FLASH" -eq 1 ]; then
	echo "=== flash ==="
	fastboot devices | head -1
	fastboot flash boot_b "$IMG" | tail -2
	fastboot --set-active=b | tail -1
	fastboot reboot | tail -1
fi
