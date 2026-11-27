#!/usr/bin/env python3
"""Build only the display: the original IOMobileFramebufferLegacy lifecycle on the GOP backend.

This is the display-only subset of scripts/build-gop-legacy-display.py. That builder is sheng's
whole bring-up kit: beside the display it compiles LegacyDisplayProbe, HidInputProbe,
KeyStoreProbe, BootProcessProbe, BootUiTraceProbe, BootLog, BootReset, TouchProbe, CpuFreqProbe,
GpuPowerProbe, WifiProbe/WifiNet, AdspProbe, AudioProbe, ButtonProbe, BacklightProbe,
BatteryProbe and DisplayTimingProbe, and depends on kits/sheng/*, the Ath12kWifi module and the
audio/touch drivers. None of those objects are built here; what remains is exactly the display:

  drivers/GopFramebuffer/NativeLegacyDisplay.cpp   the owned backend under the original class
  OriginalLegacyFramebufferABI.h                   generated opaque ABI storage for that class
  original-bindings.S                              the original constructor/destructor/vtable and
                                                   IOSurface/vsync/refresh addresses it binds
  kits/kebab/LegacyDisplayProbe.cpp (kit source)   the lifecycle bootstrap the XNU patch calls
                                                   (native_legacy_display_probe/late_probe), which
                                                   creates the display and the GOP presenter
  drivers/GopFramebuffer/NativeGOPPresenter.cpp    the GOP scanout presenter

Order of the original calls, the slot numbers and the byte checks below are taken from
scripts/build-gop-legacy-display.py (the qualified builder); the tree/board path resolution follows
scripts/make-display-plan.py. Run it inside a build tree (the directory holding components.toml,
kits/ and drivers/GopFramebuffer) so build-arm-driver.py and the XNU compile records are found.
"""
import argparse
import hashlib
import json
import os
import struct
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
BOARD = HERE.parents[1]
# The bootstrap's late entry (native_legacy_display_late_probe) calls these unguarded before it
# reaches the display, and they come from the kit sources this display-only build excludes:
# hid/keystore/touch/cpu-freq/gpu-power. They are listed, not built: building them is what sheng's
# full builder does, and supplying them is a separate decision from binding the display.
CROSS_KIT_ENTRIES = {
    '_native_hid_input_probe': 'HidInputProbe.cpp',
    '_native_keystore_probe': 'KeyStoreProbe.cpp',
    '_native_touch_probe': 'TouchProbe.cpp',
    '_sheng_cpufreq_probe': 'CpuFreqProbe.cpp',
    '_sheng_gpu_power_probe': 'GpuPowerProbe.cpp',
}


def is_tree(path):
    """A build tree is what build-arm-driver.py needs: components.toml and the kit's driver sources."""
    return (path / 'components.toml').is_file() and (path / 'drivers/GopFramebuffer').is_dir()


def locate_tree(explicit):
    """The tree of this build; cwd (the archive step runs there) beats the checkout of this script."""
    candidates = [explicit, os.environ.get('UNIXNU_TREE'), Path.cwd(), BOARD]
    for candidate in candidates:
        if candidate and is_tree(Path(candidate).resolve()):
            return Path(candidate).resolve()
    # Device-repo fallback: the tree the last 'unixnu tree' produced beside the UniXNU checkout.
    out = BOARD.parent / 'UniXNU/out'
    if out.is_dir():
        for candidate in sorted(out.glob('*/*/*/tree'), key=lambda p: p.stat().st_mtime, reverse=True):
            if is_tree(candidate):
                return candidate.resolve()
    raise SystemExit('display: no build tree found; run this inside the tree that holds components.toml, '
                     'kits/ and drivers/GopFramebuffer (or pass --tree / set UNIXNU_TREE). Looked at:\n  '
                     + '\n  '.join(str(c) for c in candidates if c))


def first(candidates, what):
    """The first existing path, or an explanation of everything that was looked for."""
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return Path(candidate).resolve()
    raise SystemExit(f'display: {what} missing; looked for:\n  '
                     + '\n  '.join(str(c) for c in candidates if c))


def run(cmd, **kw):
    """Run one build command; a missing tool or a failing exit becomes an explained SystemExit."""
    text = kw.pop('text', False)
    timeout = kw.pop('timeout', 900)
    argv = [str(x) for x in cmd]
    try:
        return subprocess.check_output(argv, timeout=timeout, text=text, stderr=subprocess.STDOUT, **kw)
    except FileNotFoundError as error:
        raise SystemExit(f'display: required tool {argv[0]!r} is not available ({error.strerror}); '
                         'install it or fix PATH')
    except subprocess.CalledProcessError as error:
        log = error.output if isinstance(error.output, str) else (error.output or b'').decode('utf-8', 'replace')
        raise SystemExit(f'display: command failed ({error.returncode}): {" ".join(argv)}\n{log[-2000:]}')


def require(value, why):
    if not value:
        raise SystemExit(f'display: {why}')


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def record(path):
    """The first object of an XNU compile record (the files are JSON streams, not one object)."""
    text = Path(path).read_text()
    at = len(text) - len(text.lstrip())
    try:
        return json.JSONDecoder().raw_decode(text, at)[0]
    except ValueError as error:
        raise SystemExit(f'display: {path} is not a readable XNU compile record: {error}')


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--tree', type=Path, default=None,
                        help='build tree holding components.toml, kits/ and drivers/GopFramebuffer')
    parser.add_argument('--archive-name', default='libGopFramebuffer.late.a',
                        help='archive file name; the kernel link script still names '
                             'libNativeLegacyDisplay.late.a in build/native-legacy-display')
    parser.add_argument('--probe', type=Path, default=None,
                        help='kit source of the lifecycle bootstrap (default: LegacyDisplayProbe.cpp)')
    parser.add_argument('--no-probe', action='store_true',
                        help='leave the lifecycle bootstrap out; the archive then only has the driver, '
                             'its original bindings and the GOP presenter')
    args = parser.parse_args()

    ROOT = locate_tree(args.tree)
    # Fixed, because build-arm-driver.py writes the objects here (its aux_dirs entry for
    # NativeLegacyDisplay) and scripts/build-xnu-4k-baseline.sh reads the archive and the report here.
    OUT = ROOT / 'build/native-legacy-display'
    OUT.mkdir(parents=True, exist_ok=True)

    # The fixed original addresses and the 0x18a0 instance extent are iOS 17 arm64 only.
    sys.path.insert(0, str(HERE.parent))
    sys.path.insert(0, str(ROOT / 'scripts'))
    try:
        from kernel_target import ARCH, IOS_VERSION, TRIPLE
    except ImportError:
        raise SystemExit('display: kernel_target.py missing; it lives in the device scripts/ (or the tree scripts/) '
                         f'and supplies ARCH/TRIPLE. Looked in:\n  {HERE.parent}\n  {ROOT / "scripts"}')
    if ARCH != 'arm64' or IOS_VERSION.split('.')[0] != '17':
        raise SystemExit(f'display: the original Legacy ABI is qualified for arm64 iOS 17 only '
                         f'(this tree builds {ARCH} iOS {IOS_VERSION})')

    # Everything this build reads, each with its own explanation when it is absent.
    driver = Path(first((ROOT / 'drivers/GopFramebuffer', BOARD.parent / 'UniXNU/drivers/GopFramebuffer'),
                        'GopFramebuffer kit (NativeLegacyDisplay.cpp, NativeGOPPresenter.cpp)'))
    sources = [driver / name for name in ('NativeLegacyDisplay.cpp', 'NativeGOPPresenter.cpp',
                                          'NativeLegacyRequest.h', 'NativeGOPWire.h',
                                          'NativeHalfCodes.h', 'NativeGpuTrace.h')]
    for source in sources:
        require(source.is_file(), f'kit source {source} missing (GopFramebuffer revision e47c1b8)')
    probe = None if args.no_probe else (Path(args.probe).resolve() if args.probe else first(
        (ROOT / 'kits/kebab/LegacyDisplayProbe.cpp', ROOT / 'kits/sheng/LegacyDisplayProbe.cpp',
         ROOT / 'scripts/LegacyDisplayProbe.cpp', ROOT / 'package/LegacyDisplayProbe.cpp',
         HERE.parent / 'LegacyDisplayProbe.cpp', BOARD / 'package/LegacyDisplayProbe.cpp'),
        'display lifecycle bootstrap (LegacyDisplayProbe.cpp)'))
    if probe:
        require(probe.is_file(), f'--probe {probe} does not exist')
    builder = first((ROOT / 'scripts/build-arm-driver.py',), 'generic driver builder build-arm-driver.py')
    prelink_kit = Path(first((ROOT / 'kits/XnuPrelink', BOARD.parent / 'UniXNU/kits/XnuPrelink'),
                             'XnuPrelink kit (native_prelink.py)'))
    require((prelink_kit / 'native_prelink.py').is_file(), f'native_prelink.py missing in {prelink_kit}')
    audit_json = ROOT / 'build/display-analysis/mobile-graphics-legacy-abi.json'
    candidate = ROOT / 'build/xnu-prelink/native-owner-mobile-graphics-candidate.macho'
    if not audit_json.is_file() or not candidate.is_file():
        raise SystemExit('display: the original-family audit inputs are missing. Run, in this tree:\n'
                         f'  python3 {ROOT / "scripts/make-display-plan.py"}\n'
                         f'  python3 {ROOT / "scripts/audit-mobile-graphics-legacy.py"}\n'
                         f'need {candidate}\n     {audit_json.with_suffix(".json")}')
    recipe = first((ROOT / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT/'
                    'IOPlatformExpert.cpo.json',), 'XNU compile record of IOPlatformExpert.cpp')
    sys.path.insert(0, str(prelink_kit))
    try:
        from native_prelink import macho, backed_offset, exports
    except ImportError as error:
        raise SystemExit(f'display: cannot import native_prelink from {prelink_kit}: {error}')

    audit = json.loads(audit_json.read_text())
    pure = audit['abstract_slots']
    methods = audit['methods']
    print(f'display: tree {ROOT}')
    print(f'display: driver kit {driver} (audit {audit["legacy_virtual_entries"]} slots, '
          f'{len(pure)} abstract leaves)')

    # ---------------------------------------------------------------------------------------
    # 1. Opaque ABI storage for the exact original class (layout in slot order, 168..357).
    #    Same declaration order as the qualified builder: the owned vtable must land slot for slot.
    # ---------------------------------------------------------------------------------------
    header = '''// SPDX-License-Identifier: BSD-2-Clause-Patent
// Opaque ABI storage for the exact original class, not source-level access
// to its private fields. The actual original metadata supplies its full
// Framebuffer/Service/IOService ancestry. Only qualified base prototypes may
// be called from source; opaque entries are original dispatch targets only.
#pragma once
#include <IOKit/IOService.h>
#include <libkern/libkern.h>
struct OriginalLegacySwapRequest;
// Original state request (skip/requested and skip/powered word pairs, then the changed flag) taken by the state setter.
struct OriginalLegacyStateRequest {uint32_t skipRequested,requested,skipPowered,powered;uint8_t changed;uint8_t pad[11];};
// Original field offsets: vsync client queue in the display; rectangles, layer masks (updated, disabled, background),
// options, dimensions and surfaces in a swap request.
static constexpr unsigned kLegacyVsyncClients=5592;
static constexpr unsigned kRequestRect0=17,kRequestRect1=81,kRequestMasks=792,kRequestOptions=804,kRequestDims=816,kRequestSurfaces=2624;
// Backend leaves: pure original slots the owned backend implements only as guards.
#define NATIVE_LEGACY_LEAVES(LEAF) LEAF(211) LEAF(245) LEAF(246) LEAF(306) LEAF(307) LEAF(338) LEAF(345)
class IOMobileFramebufferLegacy : public IOService {
 OSDeclareAbstractStructors(IOMobileFramebufferLegacy)
 unsigned char originalPrivate[0x18a0-sizeof(IOService)];
public:
 // Both fields are qualified by the complete original slot-249 getter.
 // This modifies this object's own mode state, never a vtable or executable.
 void installBootDimensions(uint32_t width,uint32_t height) {
  *reinterpret_cast<uint32_t *>(reinterpret_cast<unsigned char *>(this)+5808)=width;
  *reinterpret_cast<uint32_t *>(reinterpret_cast<unsigned char *>(this)+5812)=height;
 }
 const OriginalLegacySwapRequest *pendingSwapRequest() const {
  const OriginalLegacySwapRequest *request=nullptr;
  memcpy(&request,reinterpret_cast<const unsigned char *>(this)+5480,sizeof(request));return request;
 }
 // The real normal scanout backend removes its pending head before calling
 // slot 295. Slot 312 is a discard path (terminal state 8), not presentation.
 // The queue is a tail queue (head at +5480, tail pointer at +5488, each request's next at +2960 and previous-link at +2968): taking the head
 // moves the next request, if a client already queued one behind it (int-132: swap 3 arrived during swap 2's GPU copy and the old
 // single-entry form refused to retire swap 2, so every wait on it stayed busy), up to the head. The original queue's reference
 // moves to the current-swap slot for the original completion body.
 bool activateOnlyPendingSwap(const OriginalLegacySwapRequest *request) {
  auto self=reinterpret_cast<unsigned char *>(this);
  auto bytes=reinterpret_cast<const unsigned char *>(request);
  const void *current=nullptr,*head=nullptr,*tail=nullptr,*next=nullptr,*previous=nullptr;
  memcpy(&current,self+5472,8);memcpy(&head,self+5480,8);memcpy(&tail,self+5488,8);
  if(!request || current || head!=request)return false;
  memcpy(&next,bytes+2960,8);memcpy(&previous,bytes+2968,8);
  if(previous!=self+5480)return false;
  if(next) {
   const void *link=self+5480;
   memcpy(const_cast<unsigned char *>(reinterpret_cast<const unsigned char *>(next))+2968,&link,8);
  } else if(tail!=bytes+2960)return false;
  memcpy(self+5472,&request,8);
  if(next) {memcpy(self+5480,&next,8);}
  else {const void *empty=nullptr,*emptyTail=self+5480;memcpy(self+5480,&empty,8);memcpy(self+5488,&emptyTail,8);}
  return true;
 }
 void free() override;
 bool init(OSDictionary *properties=nullptr) override;
 IOReturn setProperties(OSObject *) override;
 void systemWillShutdown(IOOptionBits) override;
 IOService *probe(IOService *,SInt32 *) override;
 bool start(IOService *) override;
 void stop(IOService *) override;
 IOWorkLoop *getWorkLoop() const override;
 IOReturn newUserClient(task_t,void *,UInt32,IOUserClient **) override;
 IOReturn setPowerState(unsigned long,IOService *) override;
'''
    for i in range(168, 358):
        if i == 184: header += ' virtual bool isMainDisplay();\n'
        elif i == 188: header += ' virtual IOReturn getDotPitch(uint32_t *);\n'
        elif i == 213: header += ' virtual IOReturn supportedFrameInfo(uint32_t,uint32_t *,char *,uint32_t *)=0;\n'
        elif i == 249: header += ' virtual void getDisplayDimensions(uint32_t *,uint32_t *);\n'
        elif i == 290: header += ' virtual void kickSwapQueue();\n'
        elif i == 296: header += ' virtual bool validateSwap(const OriginalLegacySwapRequest *);\n'
        elif i == 295: header += ' virtual void completeCurrentSwap();\n'
        elif i == 337: header += ' virtual IOReturn collectCompletionReports(uint32_t,void *,uint32_t *,uint32_t)=0;\n'
        elif i == 288: header += ' virtual bool startHardware();\n'
        elif i == 354: header += ' virtual int applyStateRequest(OriginalLegacyStateRequest *,bool);\n'
        elif i == 301: header += ' virtual bool getRefreshAttributes(uint64_t *,bool);\n'
        elif i in pure: header += f' virtual __attribute__((noreturn)) void opaque{i}()=0;\n'
        else: header += f' virtual __attribute__((deprecated("Unclassified ABI: never call from source"))) void opaque{i}();\n'
    header += '};\nstatic_assert(sizeof(IOMobileFramebufferLegacy)==0x18a0,"Actual original instance extent");\n'
    abi_header = OUT / 'OriginalLegacyFramebufferABI.h'
    abi_header.write_text(header)

    # ---------------------------------------------------------------------------------------
    # 2. The owned backend, through the generic driver builder of this tree.
    #    build-arm-driver.py also adds -I build/native-legacy-display, which is where step 1 wrote.
    # ---------------------------------------------------------------------------------------
    print('display: compiling NativeLegacyDisplay')
    print(run([sys.executable, builder, 'NativeLegacyDisplay'], text=True, cwd=ROOT), end='')
    obj = OUT / 'NativeLegacyDisplay.o'
    require(obj.is_file(), f'build-arm-driver.py did not produce {obj}')
    raw = obj.read_bytes()
    image = macho(raw)

    # ---------------------------------------------------------------------------------------
    # 3. The owned vtable against the original slot table: every entry is either an own method,
    #    an inherited native base symbol, or the exact original class target it must bind.
    # ---------------------------------------------------------------------------------------
    strings_at = next(p for c, p, _ in image['commands'] if c == 2)
    symtab, count, strings, _ = struct.unpack_from('<4I', raw, strings_at + 8)
    symbols = []
    for i in range(count):
        index, kind, _, _, va = struct.unpack_from('<IBBHQ', raw, symtab + i * 16)
        symbols.append((raw[strings + index:raw.index(b'\0', strings + index)].decode(), va, kind))
    vtable = next(va for name, va, _ in symbols if name == '__ZTV19NativeLegacyDisplay')
    relocations = {}
    for segment in image['segments']:
        for section in segment['sections']:
            if section['va'] <= vtable < section['va'] + section['size']:
                offset, nreloc = struct.unpack_from('<2I', raw, section['command_offset'] + 56)
                for i in range(nreloc):
                    where, bits = struct.unpack_from('<2I', raw, offset + i * 8)
                    if bits >> 27 & 1 and bits >> 28 == 0 and bits >> 25 & 3 == 3:
                        relocations[section['va'] + where] = symbols[bits & 0xffffff][0]
    compiled = [relocations.get(vtable + 16 + i * 8) for i in range(358)]
    require(all(compiled) and vtable + 16 + 358 * 8 not in relocations, 'owned vtable is not exactly 358 entries')

    old = candidate.read_bytes()
    original_image = macho(old)
    names = {n: v for v, group in exports(old, original_image).items() for n in group}

    def read(va, size):
        at = backed_offset(original_image['segments'], va, size, len(old))
        return old[at:at + size]

    bindings = {'__ZN25IOMobileFramebufferLegacyC2EPK11OSMetaClass': 0xfffffff0057865cc,
                '__ZN25IOMobileFramebufferLegacyD2Ev': 0xfffffff005786618,
                '__ZN25IOMobileFramebufferLegacy10gMetaClassE': 0xfffffff006b35940,
                '__ZTV25IOMobileFramebufferLegacy': int(audit['legacy_vptr'], 16) - 16}
    owned, native = [], []
    for i, name in enumerate(compiled):
        expected = int(methods[i]['address'], 16)
        if name.startswith(('__ZN19NativeLegacyDisplay', '__ZNK19NativeLegacyDisplay')):
            owned.append(i)
            require(i in (0, 1, 7, 14, 84, 86, 87, 141, 155, 184, 188, 288, 290, 296, 301) or i in pure,
                    f'slot {i} is not a qualified own override')
        elif '25IOMobileFramebufferLegacy' in name:
            require(i not in pure, f'abstract backend slot {i} left unresolved')
            bindings[name] = expected
        else:
            require(i < 168 and names.get(name) == expected, f'slot {i} is not the actual inherited native base symbol')
            native.append(i)
    require(owned == sorted([0, 1, 7, 14, 84, 86, 87, 141, 155, 184, 188, 288, 290, 296, 301] + pure),
            'owned method set differs from the qualified one')
    undefined = {n for n, _, k in symbols if k == 1 and 'IOMobileFramebufferLegacy' in n}
    require(undefined == set(bindings), 'the archive imports original-class symbols that are not qualified below')

    # Exact original IOSurface getters, observed through the real original swap request.
    for name, address, field, wide in [
            ('descriptor', 0xfffffff004b9ead0, 48, True), ('width', 0xfffffff004b9ebbc, 88, True),
            ('height', 0xfffffff004b9ebc4, 96, True), ('stride', 0xfffffff004b9ebd4, 104, True),
            ('allocation', 0xfffffff004b9ebfc, 144, True), ('format', 0xfffffff004b9ebac, 128, False),
            ('planes', 0xfffffff004b9ebf4, 152, False)]:
        expected = (0xf9400000 if wide else 0xb9400000) | ((field // (8 if wide else 4)) << 10)
        require(read(address, 8) == struct.pack('<2I', expected, 0xd65f03c0),
                f'original IOSurface getter {name} at {address:#x} is not the expected load-and-return')
        bindings['_native_legacy_surface_' + name] = address
    # The original vsync sender, its +5592 client queue and the six-word drop-allowed async send.
    require(read(0xfffffff005796720, 16) == bytes.fromhex('ff0302d1fd7b07a9fdc30191a0831ff8') and
            read(0xfffffff005796830, 4) == bytes.fromhex('08ed4af9') and
            read(0xfffffff00579685c, 16) == bytes.fromhex('e2230091c3008052240080521684ff97') and
            read(0xfffffff005795fbc, 4) == bytes.fromhex('0ab182d2'),
            'original vsync sender is not the expected function')
    bindings['_native_legacy_vsync_notify'] = 0xfffffff005796720
    # Slot 301 refresh words (1/60 s minimum) and the original setDisplayRefreshProperties publisher.
    require(int(methods[301]['address'], 16) == 0xfffffff00579ea5c and
            read(0xfffffff00579ea68, 8) == bytes.fromhex('888888d28888a0f2') and
            read(0xfffffff00579ec54, 4) == bytes.fromhex('08b544f9'),
            'original slot-301 refresh words are not the expected ones')
    require(read(0xfffffff00579ebb8, 16) == bytes.fromhex('ff0302d1fd7b07a9fdc30191a0031ff8') and
            read(0xfffffff00579ed54, 16) == bytes.fromhex('086540f90173ff90218c0c9100013fd6'),
            'original setDisplayRefreshProperties is not the expected publisher')
    bindings['_native_legacy_set_refresh_properties'] = 0xfffffff00579ebb8

    def branch(pc):
        word = struct.unpack('<I', read(pc, 4))[0]
        require(word & 0xfc000000 == 0x94000000, f'no original base call at {pc:#x}')
        value = word & 0x3ffffff
        return pc + 4 * (value - (1 << 26) if value & (1 << 25) else value)

    require(branch(0xfffffff0057865fc) == 0xfffffff00577b510 and branch(0xfffffff005786630) == 0xfffffff00577b55c,
            'original protected Legacy C2/D2 do not call their original Service bases')
    require(read(0xfffffff005787ef8, 16) == bytes.fromhex('080040f9088144f900013fd6e0000037'),
            'original bool start_hardware() call site differs')
    getter = int(methods[249]['address'], 16)
    for offset, field in [(0x30, 5808), (0x58, 5812)]:
        require(struct.unpack('<I', read(getter + offset, 4))[0] == 0xb9400000 | ((field // 4) << 10) | (8 << 5) | 8,
                f'original getDisplayDimensions field {field} differs')
    require(int(methods[295]['address'], 16) == 0xfffffff005795b88 and
            read(0xfffffff005795b98, 16) == bytes.fromhex('e00740f9280080520101001272d3ff97'),
            'original slot-295 does not pass true to the normal completion body')
    require(read(0xfffffff00578aa7c, 24) == bytes.fromhex('080040f9084545f9030080d2e20303aa0400805200013fd6'),
            'original completion does not call the optional report slot the way expected')
    require(read(0xfffffff005777e9c, 16) == bytes.fromhex('080040f908e142f900013fd6c0000036'),
            'original isMainDisplay dispatch differs')
    print(f'display: owned vtable 358 slots ({len(owned)} own, {len(native)} inherited native), '
          f'{len(bindings)} original bindings verified')

    # ---------------------------------------------------------------------------------------
    # 4. The bindings themselves: absolute `.set` aliases, so no original method or vtable is
    #    patched and no object layout is substituted.
    # ---------------------------------------------------------------------------------------
    asm = OUT / 'original-bindings.S'
    asm.write_text(''.join(f'.globl {name}\n.set {name}, {va:#x}\n' for name, va in sorted(bindings.items())))
    sdk = run(['xcrun', '--sdk', 'iphoneos', '--show-sdk-path'], text=True).strip()
    require(Path(sdk).is_dir(), f'no iphoneos SDK at {sdk}')
    print('display: compiling the original bindings')
    run(['xcrun', 'clang', '-target', TRIPLE, '-isysroot', sdk, '-c', asm, '-o', OUT / 'original-bindings.o'])
    require((OUT / 'original-bindings.o').is_file(), 'the original bindings did not compile')

    # ---------------------------------------------------------------------------------------
    # 5. Late staging: the owned initializer must not run from __mod_init_func, and nothing else
    #    in the object may change.
    # ---------------------------------------------------------------------------------------
    llvm = Path(run(['brew', '--prefix', 'llvm'], text=True).strip()) / 'bin'
    objcopy = llvm / 'llvm-objcopy'
    require(objcopy.is_file(), f'llvm-objcopy missing at {objcopy}; brew install llvm')

    def code(data, info):
        section = next(s for g in info['segments'] for s in g['sections'] if s['name'] == '__text')
        return data[section['fileoff']:section['fileoff'] + section['size']]

    def late_stage(source_object, output_object, initializer):
        run([objcopy, '--remove-section=__DATA,__mod_init_func',
             f'--globalize-symbol={initializer}', source_object, output_object])
        require(output_object.is_file(), f'{output_object} was not staged')
        staged = output_object.read_bytes()
        require(code(source_object.read_bytes(), macho(source_object.read_bytes())) ==
                code(staged, macho(staged)), f'{output_object}: staging changed the compiled instructions')

    late = OUT / 'NativeLegacyDisplay.late.o'
    late_stage(obj, late, '__GLOBAL__sub_I_NativeLegacyDisplay.cpp')

    # ---------------------------------------------------------------------------------------
    # 6. The kit bootstrap the XNU patch calls (native_legacy_display_probe/late_probe); it creates
    #    the display and the GOP presenter. This is the only kit source the display needs, but it is
    #    shared with sheng's other bring-up probes, so its late entry also calls them (see step 8).
    # ---------------------------------------------------------------------------------------
    if args.no_probe:
        print('display: --no-probe: the lifecycle entry (native_legacy_display_probe) is left to another archive')
        probe_object = None
    else:
        record_info = record(recipe)
        working = Path(record_info['directory'])
        require(working.is_dir(), f'the XNU compile record points at {working}, which does not exist; '
                                  'rebuild the tree (unixnu build kernel) or run inside the current one')
        command, arguments, index = [], record_info['arguments'], 0
        while index < len(arguments):
            value = arguments[index]
            if value == record_info['file']:
                command.append(str(probe))
            elif value == '-o':
                command += ['-o', str(OUT / 'LegacyDisplayProbe.o')]
                index += 1
            elif value == '-Xclang' and arguments[index + 1].startswith('-W'):
                index += 1
            elif not value.startswith('-W'):
                command.append(value)
            index += 1
        command += ['-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter', '-Wno-unnecessary-virtual-specifier',
                    '-Wno-c99-designator', '-Wno-reorder-init-list', '-Wno-deprecated-enum-enum-conversion',
                    # The same tolerance build-arm-driver.py:86 grants: the XNU clang of one host lacks
                    # warnings another host's clang has, and -Werror must not turn that into a failure.
                    '-Wno-unknown-warning-option',
                    '-I', str(ROOT / '.cache/xnu-work/osfmk')]
        print(f'display: compiling {probe.name}')
        run(command, cwd=working)
        probe_object = OUT / 'LegacyDisplayProbe.o'
        require(probe_object.is_file(), f'{probe} did not compile')

    # ---------------------------------------------------------------------------------------
    # 7. The GOP presenter: the backend the display hands its frames to.
    # ---------------------------------------------------------------------------------------
    print('display: compiling NativeGOPPresenter')
    print(run([sys.executable, builder, 'NativeGOPPresenter'], text=True, cwd=ROOT), end='')
    gop_dir = ROOT / 'build/native-gop-presenter'
    gop = gop_dir / 'NativeGOPPresenter.o'
    require(gop.is_file(), f'build-arm-driver.py did not produce {gop}')
    gop_late = gop_dir / 'NativeGOPPresenter.late.o'
    late_stage(gop, gop_late, '__GLOBAL__sub_I_NativeGOPPresenter.cpp')

    # ---------------------------------------------------------------------------------------
    # 8. Archive. Member order: the display, the original bindings, the bootstrap, the presenter.
    #    Then name what the archive still imports from outside it: the kernel supplies most of it,
    #    but the bootstrap's late entry calls sheng's other probes, which this build excludes.
    # ---------------------------------------------------------------------------------------
    archive = OUT / args.archive_name
    archive.unlink(missing_ok=True)
    members = [late, OUT / 'original-bindings.o', *([probe_object] if probe_object else []), gop_late]
    for member in members:
        require(member.is_file(), f'archive member {member} missing')
    # ZERO_AR_DATE makes the archive digest reproducible, as scripts/unixnu/kernel.py:188 does for
    # the kernel's own archives; without it ar records each member's mtime.
    run(['xcrun', 'ar', 'rcs', archive, *members], env=dict(os.environ, ZERO_AR_DATE='1'))
    require(archive.is_file(), f'no archive at {archive}')

    def nm(flag):
        names = run([llvm / 'llvm-nm', flag, '--just-symbol-name', archive], text=True).split()
        return {name for name in names if not name.endswith(':')}

    external = sorted(nm('--undefined-only') - nm('--defined-only'))
    cross_kit = {name: source for name, source in CROSS_KIT_ENTRIES.items() if name in external}
    if cross_kit:
        print('display: warning: the bundled bootstrap calls ' + ', '.join(sorted(cross_kit))
              + ' from the excluded kit sources; this archive leaves them for the kernel link')

    def rel(path):
        try:
            return str(Path(path).relative_to(ROOT))
        except ValueError:
            return str(path)

    report = OUT / 'build-report.json'
    report.write_text(json.dumps(dict(
        display_only=True,
        archive=rel(archive), archive_sha256=sha(archive),
        archive_members=[rel(m) for m in members],
        source_sha256={rel(p): sha(p) for p in [*sources, abi_header, asm,
                                                *([probe] if probe_object else []), builder]},
        generated_abi_sha256=sha(abi_header),
        original_candidate_sha256=sha(candidate), original_audit_sha256=sha(audit_json),
        compiled_object_sha256=sha(obj), late_object_sha256=sha(late),
        presenter_object_sha256=sha(gop),
        probe_object_sha256=sha(probe_object) if probe_object else None,
        probe_included=probe_object is not None,
        bindings={n: hex(v) for n, v in bindings.items()},
        virtual_entries=358, owned_entries=owned, inherited_native_entries=native,
        guarded_backend_leaves=[i for i in pure if i not in (213, 337)],
        kit_revision='e47c1b8de169cd2bd0b885c7d85e433010e3cdf2',
        # Not built on purpose: sheng's other bring-up probes (hid, keystore, boot process/trace/
        # log/reset, touch, cpu freq, gpu power, wifi, audio, battery, buttons, backlight, DPU).
        excluded_kit_sources=['HidInputProbe.cpp', 'KeyStoreProbe.cpp', 'BootProcessProbe.c',
                              'BootUiTraceProbe.c', 'BootLog.c', 'BootReset.c', 'TouchProbe.cpp',
                              'CpuFreqProbe.cpp', 'GpuPowerProbe.cpp', 'WifiProbe.cpp', 'WifiNet.cpp',
                              'AdspProbe.cpp', 'AudioProbe.cpp', 'ButtonProbe.cpp', 'BacklightProbe.cpp',
                              'BatteryProbe.cpp', 'DisplayTimingProbe.cpp'],
        # What the kernel link has to satisfy: everything the archive imports and does not define.
        # cross_kit_dependencies is the subset that another kit source provides, i.e. the reason a
        # display-only archive is not yet link-complete with the shared bootstrap.
        external_symbols=external,
        cross_kit_dependencies=cross_kit,
        kernel_link_expects='build/native-legacy-display/libNativeLegacyDisplay.late.a '
                            '(scripts/build-xnu-4k-baseline.sh, XNU_NATIVE_LEGACY_DISPLAY=1)',
        original_instructions_modified=False, driver_initialized=False,
        display_presented=False, desktop=False), indent=2) + '\n')
    print(f'display-only archive {archive} sha256 {sha(archive)}: NativeLegacyDisplay 358 slots '
          f'({len(owned)} owned) + {len(bindings)} original bindings + GOP presenter'
          + (' + LegacyDisplayProbe' if probe_object else ' (no probe)')
          + f'; {len(external)} external symbols, {len(cross_kit)} of them other kits\', report {report}')


if __name__ == '__main__':
    main()
