---
name: unixnu
description: Use when working on the UniXNU port for the OnePlus 8T (kebab / KB2000 / SM8250): building the kernel, patches, payload or boot image, flashing the phone, reading the boot log, or debugging why the port stops at a boot stage. Covers the hard constraints, the verification loop, and the mistakes that cost whole nights.
---

# UniXNU kebab porting

Apple XNU `10063.141.1` (iPadOS 17.7.11, 21H461) running on a OnePlus 8T:
4 KiB kernel, prelinked kexts, Mu-Silicium UEFI as the bootloader. The port
already reaches userspace and SpringBoard; the open problem is display.

## Hard constraints

- **Never flash without asking the user first, every time.** Confirm which image
  and which slot in the message before running `fastboot`.
- Only `boot_b` unless the user says otherwise. Never touch `vbmeta` unless asked.
- Never print or write `unique_chip_id`.
- Builds need `UNIXNU_NO_PRAM=1` and `UNIXNU_GITHUB_PROXY=https://gh-proxy.com/`.
- The boot image must stay ≤ 96 MiB (`0x6000000`).
- Every change must cite an official/reference implementation (`refs/alioth`,
  `refs/UniXNU-sheng`, `refs/UniXNU-kebab`, `refs/picasso`, `GFander-kebab`).
  Label anything self-invented and get approval before implementing it.
- Commit to `yecw/UniXNU-kebab-4k` (renamed from `yecw/UniXNU-kebab`; GitHub redirects the old URL); the workspace is `/Users/luminzhi/UniXNU`.

## The loop that works

1. Edit, then **verify the patch series** before building:
   `python3 scripts/check-patch-series.py` — it must print `总计: N 个补丁 — 通过 N`.
   A broken hunk header wastes a 12-minute build.
2. `scripts/kebab-test.sh` builds kernel + payload + image (image named after the
   kernel digest), optionally flashes, optionally reads the console.
3. Read the USB console (see below) — **never diagnose from photographs** unless
   the log channel is down.

## The USB console is the observation channel

`/dev/cu.usbmodem00011` on the host, ioreg name `UniXNU kebab console`.
Kernel side: `bsd/dev/kebab_usb.c` (DWC3 CDC-ACM, ported from GFander), started
from `kernel_bootstrap` when `kebabusb_early=1` and again from `bsd_init`
(`kebabusb=1`). `_cnputc` tees every character into `kebab_usb_log()`.

The driver writes `QSCRATCH` `UTMI_OTG_VBUS_VALID | SW_SESSVLD_SEL` — this board
does not wire OTG VBUS, and **without that write the host never enumerates the
device**, which is why USB "did not work" for a long time.

Read it with a bounded, non-blocking loop; `timeout(1)` does not exist on macOS:

```python
fd = os.open(port, os.O_RDONLY | os.O_NONBLOCK)
select.select([fd], [], [], 0.4); os.read(fd, 65536)
```

## Boot markers

`kebab_early_mark(stage, label)` paints the panel **and** mirrors to USB.
`kebab_mark_kept()` is a whitelist: a stage not listed prints nothing, and
`kebab_early_hex()` also prints nothing after a suppressed mark. Add the case to
the whitelist in the same patch that adds the marker.

Marker meanings that matter: `258` panic text, `297/299` root verification,
`324` cache registration (packed: `registered<<8|failed`, `0x3500` = 53/0),
`335/336` code-signature blob and MACF verdict, `347` one exec (next line is the
name), `348` exec counter every 64 execs, `349/350` display start, `351`
platform expert top level, `352-354` framebuffer user client.

Console hygiene rules learned the hard way: give every kept marker a bounded hex
budget and character budget, never let free-standing `putc` callers print, and
clamp the row cursor — otherwise a stray loop paints megabytes of hex over the
panel and the boot looks hung when it is not.

## Patch discipline

The build tree is recreated from `patches/xnu/series` on every build, and
`git diff` inside it is meaningless (115 pre-patched files). To author a patch:

1. copy the file, edit it, `diff -u` against the copy, rewrite the `---`/`+++`
   headers to `a/<path>` and `b/<path>`;
2. `git apply --check` it in `.cache/xnu-work`, restore the file, then append the
   patch to `series`;
3. run the checker.

`extern "C"` may not appear inside a function body in XNU's C++ files (clang:
`expected unqualified-id`); declare at file scope. C files cannot use it at all —
expose a C-linkage entry point from the C++ file instead.

## Boot arguments that matter

`kebabusb=1 kebabusb_early=1` USB console, `kebab_dsc=1` dyld shared cache,
`no-lc=1`, `kebab_cs=15`, `kebab-disable-watchdogd=1`, `kebab_verify_root=1`.
Do **not** add `debug=0x14e` (its `DB_KPRT` bit routes every printf to the panel),
and disable `CONFIG_XNU_BOOT_PROGRESS_ANY` for the same reason.

## Display

Two mutually exclusive routes exist. Do not mix them:

- **sheng/legacy**: bind the original `IOMobileFramebuffer` Legacy lifecycle;
  needs `com.apple.iokit.IOMobileGraphicsFamily` in the prelink roots.
- **GFander built-in**: `KebabSurface` + `KebabFramebuffer` (AppleCLCD) inside
  the kernel, our own `IOCoreSurfaceRoot` personality. If
  `IOMobileGraphicsFamily` stays in the roots it drags in
  `com.apple.iokit.IOSurface`, whose `IOSurfaceRootUserClient` collides with the
  built-in class and panics with `OSMetaClass ... is a duplicate`.

With the built-in route the display service starts (`350`), but
`IOMobileFramebuffer.framework` only enumerates displays whose `/arm-io` child
declares `device_type = "display-subsystem"`. Without that node `Ref_FB` stays 0
and no client ever connects. The ADT comes from the official
`devicetree.generate()` over `dts/kebab.dts` — `[payload.adt] tool` is ignored
under board schema v2, so the node belongs in the DTS, not in
`scripts/make-kebab-adt.py`.

## Recognising a healthy boot

`324 = 0x3500`, `349/350`, then `347` naming `launchd`, `fsck`, `mount`,
`keybagd`, `usermanagerd`, ... `SpringBoard`, with `348` climbing past `0x200`.
Repeating names mean a crash-restart loop; distinct names mean normal
progression. `backboardd` running before SpringBoard and opening the framebuffer
is the next milestone.
