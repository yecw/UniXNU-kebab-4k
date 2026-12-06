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
