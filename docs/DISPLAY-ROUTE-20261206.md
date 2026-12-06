# 4K 显示路线记录（2026-12-06）

## 当前可启动状态

`board.toml` 的 kernel_args 使用 legacy GOP 组，内核 series 不含内置显示栈：

```
offline-mobile-graphics-load=1
offline-mobile-graphics-client=1
offline-legacy-register=1
offline-legacy-gop=1
offline-legacy-validate=1
offline-legacy-transfer=1
offline-legacy-cpu-present=1
```

不带 `-v`、不带 `pm`/`phase=4`、不带 `backlight`/`fb-bgra`、不带 `text_fixups`。

实测（镜像 `unixnu-kebab-02142ae6fb2596b8.img`）：

- 1 次启动、无复位循环；
- `324 dsc: reg/failed`（打包值 0x3500 = 53 注册 / 0 失败）、`347 exec` 到 `SpringBoard`、`348 exec count` 持续增长；
- 屏幕仍无画面（面板无背光/未提交首帧）。

## 两条显示路线（互斥，见 docs/skill-unixnu.md）

| 路线 | 组成 | 现状 |
| --- | --- | --- |
| sheng/legacy | 绑定原版 `IOMobileFramebuffer` Legacy；需要 prelink 里有 `com.apple.iokit.IOMobileGraphicsFamily` | **采用中**，能启动到 SpringBoard，但未 present |
| GFander 内置 | 内核内 `KebabSurface` + `KebabFramebuffer`（AppleCLCD）+ 自有 `IOCoreSurfaceRoot` | 补丁 `10063-kebab-display-stack.patch` 在 series 里时启动会在 USB 之前挂住；与 legacy 参数同时存在会复位循环 |

## 关键参考

1. `refs/UniXNU-sheng`（小米 Pad 6S Pro，SM8550，iPadOS 27）
   - `scripts/build-gop-legacy-display-27.py`：用审过的 ABI fixture 把自有 GOP backend 绑定到原版 `IOMobileFramebufferLegacy`；
   - `text_fixups`：对已签名 DSC 的 QuartzCore `IOMFBDisplay::framebuffer_pixel_format` 分支打 NOP，强制 8-bit BGRA；
   - 参数：完整 `offline-legacy-*`（含 `pm`、`phase=4`、`unit-scale=2`）+ `fb-bgra=1 fb-gpu=1 dpu-scanout=2 gpu-metal=1 vsync=120 backlight=1 gpu-power=9`。
2. `refs/gts7xlwifi`（三星 Tab S7+，SM8250，**同一份 iPadOS 17.7.11 21H461**，Adreno 650）
   - 显示：GOP framebuffer + DPU 直出 + AdrenoMetal；
   - 它的 `drivers/GopFramebuffer/NativeGOPPresenter.cpp` 引用 `t970_dpu_wait_frame`，直接搬会链接失败（需要它的 DPU/NativeUfs 组件）；
   - `text_fixups`（21H461 显示格式策略）可参考，但 4K 内核没有 text-fixup 机制。
3. `GFander-kebab`（16K，同一台机器）
   - `docs/GOP-DISPLAY-ENUMERATION-20261031.md`（0437）：原版 `IOMobileFramebufferCreateDisplayList` 遍历 `/arm-io` 的 `device_type=display-subsystem` 子节点；4K 的 DTS 节点已按此声明（`dts/kebab.dts:3046`）；
   - `docs/BRING-UP-STATE.md` §11：backboardd 实际调用的选择器表（12/15/17/22/27/29/33/50/55/57/68/74/79/84；`SwapWait`=6；逻辑分辨率 1125×2436；`GetGammaTable` 返回 unsupported）。

## 已验证的坑

- **内置/legacy 混用**：series 里带 `10063-kebab-display-stack.patch`（+ `console-muted`、`fbmarks`）而参数走 legacy 时，启动复位循环；两者必须只留其一。
- **`-v`**：会让 `Boot_Video.v_display=0`，`NativeLegacyDisplay` 不是 primary display（参考 gts7xlwifi board.toml 注释）。
- **`backlight=1`**：4K 的 legacy 路线没有背光后端（只有内置显示栈里有），加上后系统进入复位循环。
- **`offline-legacy-pm=1`**：PM 注册会拖住启动（gts7xlwifi 注释里 v16-v17b 同样现象）。
- **`offline-legacy-phase=4`**：与 4K 当前驱动组合会复位循环。
- **`text_fixups`**：4K 内核 series 没有 `native-text-fixup.patch` 的 10063 版本（官方只有 8796/12377），写进 board.toml 会被工具应用但没有内核支持。

## 下一步

1. 让 legacy presenter 真正 present：在 `NativeLegacyDisplay` 的 GOP 提交路径加安全 mark（参考 16K 的 `349/350/353/354` 位置），确认 backboardd 是否打开 framebuffer；
2. 背光：参考 16K/gts7xlwifi 的 DCS 亮度实现（`package/BacklightProbe.cpp`），把背光接到 legacy 路线的面板上；
3. 显示格式：把 `native-text-fixup.patch` 移植到 10063，再加 21H461 的 `text_fixups` + `fb-bgra=1`；
4. 以上都通过后，再按 gts7xlwifi 的 `dpu-scanout=2` 接 DPU 直出，最后才是 GPU/Metal（Adreno650）。

## 内置显示栈（16K）移植的依赖清单

16K 的 `iokit/Kernel/arm/KebabFramebuffer.cpp`（1911 行）不是单文件，移植到 10063 需要一并带入：

- `KebabSurface.h` / `KebabSurface.cpp`（1522 行，4K 现版是 1369 行）
- `KebabPixelFormat.h`
- `KebabUserClientContract.h`
- `KebabFramebufferGeometry.h`
- `KebabNativeBacklightService.h` + `KebabBacklightNits.h` + `KebabBrightnessRecord.h`（背光/DCS）
- `<kern/kebab_capture.h>`（截屏捕获子系统，16K 另有补丁提供）
- 显示服务接线：`iokit/conf/files.arm64`、`KernelConfigTables.cpp`、`IOPlatformExpert.cpp`、`bsd_init.c`（4K 的 `10063-kebab-display-stack.patch` 已有这四处接线，可直接复用）

来源都是 `GFander-kebab/.cache/xnu-work/iokit/Kernel/arm/` 与 `GFander-kebab/package/`；移植时按 16K 的 0034/0035/0093 补丁顺序引入，`kebab_console_muted` 保持「kebab_early 只声明、KebabFramebuffer 定义」的 16K 约定。

## 补丁族的现状（2026-12-06 尝试后）

- `10063-kebab-display-stack.patch`：创建 `KebabSurface`/`KebabFramebuffer`（早期 961 行版）+ 四处接线；单独在 series 里会与 legacy 参数冲突、启动挂起。
- `10063-kebab-0173.patch` / `0315` / `0325`：是对 `KebabFramebuffer.cpp`/`KebabSurface.*` 的**修改**，需要一个比 display-stack 更新的基线文件（0173 的上下文与 display-stack 不匹配），因此不能直接接在 display-stack 后面。
- 手工组装 16K 完整文件集（10 个文件，4076 行补丁）时会与仓库里已有的 `KebabUserClientContract.h` 等文件冲突，需要一次性替换整套（含 `KebabPixelFormat`、`KebabFramebufferGeometry`、背光三件套、`kern/kebab_capture.h`）。

结论：正确的做法是以 16K 的 `KebabFramebuffer.cpp`(1911)/`KebabSurface.cpp`(1522) 为基线，重新生成一个**完整的** builtin-display 补丁（文件集 + 接线 + 三处 selector 修正 0315/0325 的内容合并进去），而不是沿用仓库里断开的 0173 族。

## 为什么不能整体搬 16K 的 builtin 栈

16K 的 `iokit/Kernel/arm/` 下共有 **117 个 Kebab\* 文件**；`KebabFramebuffer.cpp` / `KebabSurface.cpp` 还直接 include 了 30 多个头文件，其中 23 个属于 A650 GPU / GMU / DSI 子系统（`KebabNativeA650*`、`KebabNativeGmu*`、`KebabNativeDsiProbe`、`KebabA650RenderNative` 等）。也就是说 16K 的显示栈和它的 GPU/DSI 驱动是强耦合的，单独搬 Framebuffer/Surface 会在编译期拉出整个 GPU 子系统。

可行的两条路：
1. **legacy GOP（当前能启动）**：继续在 `UniXNU/drivers/GopFramebuffer/NativeLegacyDisplay.cpp` 的 probe 路径（bsd_init 上下文，安全）加探针，定位 `startHardware()` 为什么没起来（PE_Video 的 v_depth/v_baseAddr/v_rowBytes 校验、`mapDeviceMemoryWithIndex` 的长度/物理地址比对），再补 kebab 的 DCS 背光；
2. **最小 builtin 栈**：在 4K 现有 961 行 `display-stack` 基础上补齐 provider/backlight，而不是搬 16K 的 1911 行版本。
