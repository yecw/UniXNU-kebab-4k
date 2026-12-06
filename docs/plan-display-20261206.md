# 显示/UI 详细计划（2026-12-06）

## 一、已确认的事实（不要再重复验证）

| 事实 | 证据 |
| --- | --- |
| 内核能稳定进用户态（SpringBoard exec、exec count 0x1c0+，无循环） | 镜像 `16cdf322` 的启动日志 |
| 面板能出图、GOP 扫描正常 | 屏幕顶部**红条**可见（`native_legacy_paint_*_band` 画的） |
| ADT 里有 `/arm-io` 的 `display-subsystem` 节点 | payload 镜像里 `display-subsystem` ×3、`kebab-display` ×1 |
| DSI0（0xAE94000）的 DCS 通道可用 | `bl: dcs` 写 0x51=2047 后 0x52 读回 `0x7ff`，error=0 |
| DCS 0x11/0x29（sleep out/display on）也能写成功 | `bl: wake` 标记 error=0 |
| 但写 DCS/唤醒后屏幕无变化 | 用户确认"无画面" |
| 直接填 GOP framebuffer（白色）会导致自动重启 | 不可再这样测 |
| quiet-probes 有白名单（243/258…/299），其它编号 mark 被丢弃 | `10063-kebab-quiet-probes.patch`；探针改用 297/299/270 后可见 |

## 二、参考结论（16K / 三星 / sheng）

1. **16K 0436/0437**（`GFander-kebab/docs/GOP-DISPLAY-ENUMERATION-20261031.md`）：
   - backboardd 原本就在跑（PID57），缺的是 `/arm-io` 下 `device_type=display-subsystem` 的节点；
   - 补上节点后 backboardd 真实打开 framebuffer，调用 selector **57/15/22/8/28/29/33/79/74**；
   - 我们的 ADT 节点已在，但**尚未观察到 backboardd 的 FB 调用**。
2. **16K 0544**（`docs/NATIVE-DISPLAY-START-0544.md`）：kebab 面板是 **AMB655X**，双 DSI：
   - DISP_CC 0x0AF00000/0x20000；MDP 0x0AE00000/0x84208；
   - **DSI0 0x0AE94000/0x400；DSI1 0x0AE96000/0x400**；DSI0/1 PHY 0x0AE94400/0x0AE96400；
   - 双路是否都活动必须实际读回确认，不能假设。
3. **16K `BRING-UP-STATE.md` §11**：backboardd 需要的 IOMFB 选择器集合（12/15/17/22/27/29/33/50/55/57/68/74/79/84；`SwapWait`=6；逻辑 1125×2436；`GetGammaTable` unsupported）。4K 的 legacy 驱动是 1230 行版本，需逐项核对。
4. **gts7xlwifi**（同 SM8250、同 21H461）：UI 用 GOP legacy + DPU 直出 + Adreno650 + BGRA 格式策略；参数含 `fb-gpu=1 fb-bgra=1 dpu-scanout=2 vsync=120 backlight=1 gpu-power=9`。
5. **sheng**（`build-gop-legacy-display-27.py`）：ABI fixture 绑定原版 IOMobileFramebufferLegacy + `text_fixups` 强制 BGRA。
6. **官方 `UniXNU/docs/porting/display.md`**：步骤 1 固件扫描（已完成）→ 2 适配 XNU 后端（GopFramebuffer/NativeGOPWire）→ 3 像素/stride/缓存 + **确认已知帧到达显示**（红条证明部分成立）→ 4 swap 完成与 IOSurface 生命周期 → 5 timing。

## 三、当前缺口（按概率排序）

- **H1（高）**：主面板 DCS/背光不在 DSI0。16K 只映射了 DSI0；kebab 是双 DSI 的 AMB655X，主面板可能由 DSI1（0xAE96000）或双路共同驱动。我们写到 DSI0 的 0x51 读回成功，但可能只是回环/未被面板消费。
- **H2（高）**：backboardd 没有打开 legacy framebuffer（缺少 selector 或 `IOCoreSurfaceRoot`/`IOSurface` 依赖），因此从来没有 present；红条是内核自己画的。
- **H3（中）**：present 路径被验证拒绝（`native_legacy_swapstat` 的拒绝计数），或 NGP wire 的 buffer/stride 校验失败。
- **H4（中）**：21H461 显示格式策略（XR10/BGRA）未生效，WindowServer 拿不到可用格式（需要 text-fixup 机制，4K 无 10063 版本）。
- **H5（低）**：GPU 未起（Adreno650），但 16K/gts7xlwifi 的 GUI 都要求 GPU；这是 UI 出现之后的依赖。

## 四、执行计划（每轮一次刷机，多探针合并）

### P1 显示资源身份（只读，一次刷机）
目标：确定 GOP 实际使用哪个 DSI/INTF、双路是否活动。
- 只读 DSI0/DSI1 的 `DSI_CMD_DMA_CTRL(0x3c)`、`DSI_TPG(0x15c)`、`DSI_VIDEO_MODE_CTRL`、INTF/CTL 相关寄存器；
- 读 DSI PHY 的 PLL lock 位；
- 输出用 297/299 白名单 mark（每次 8 字节 hex）。
参考：`NATIVE-DISPLAY-START-0544.md` 的资源表；只读、不写、不复位。

### P2 背光落在正确的 DSI
- 把 DCS 0x51 同时写到 DSI0 和 DSI1（先读回各自 0x52 判断哪路有真实面板）；
- 观察屏幕；成功标准：面板亮度变化。
参考：16K `KebabNativeDsiProbe.h` 的 map/read/write 白名单（只改 DSI 基址）。

### P3 backboardd 是否打开 framebuffer
- 在 `native_legacy_client_enter()`（newUserClient）里画一条**绿色**短带（现有 `paint_userspace_band`，只画一次、几个像素行）；
- 在 swap 验证接受/拒绝处各画不同颜色的带（现有代码已调用 `paint_userspace_band(8)`，扩展颜色）；
- 一次刷机同时回答：backboardd 是否连接、swap 是否被接受、拒绝原因编号。
参考：16K 0437 的 selector 57/15/22/8/28/29/33/79/74 调用记录。

### P4 补 selector / present
- 按 16K `BRING-UP-STATUS §11` 表逐项核对 4K 驱动：12/15/17/22/27/29/33/50/55/57/68/74/79/84、SwapWait=6、逻辑 1125×2436；
- 对照 gts7xlwifi 的 `NativeLegacyDisplay.cpp`（1014 行，同 IPSW）补齐缺失实现；
- 验证：`native_legacy_swapstat` 接受数增长、屏幕出现 WindowServer 内容。

### P5 显示格式与 GPU
- 移植 `native-text-fixup.patch` 到 10063（当前只有 8796/12377 版本），加 21H461 `text_fixups` + `fb-bgra=1`；
- 按 gts7xlwifi 接 Adreno650（`CONFIG_XNU_NATIVE_ADRENO=y` + `pipa-gpu=12 gpu-addon=1 fb-gpu=1`）；
- **注意**：ADRENO=y 时至少要让 GPU probe 在 USB 之后运行（历史现象：GPU 参数会把启动卡在 USB 前，需按 16K 的 probe 顺序核对）。

### P6 收尾
- 去掉所有临时探针/白填充/唤醒试验；
- 回归 USB 四场景复位；
- 更新 porting.toml 与文档。

## 五、禁止/风险

- 不再直接大面积写 GOP framebuffer（会导致复位循环）。
- 不再改 `kebab_mark_kept` 白名单（与后续补丁上下文冲突）；探针用 243/258/262/270/297/299。
- DSI 只读阶段不写 PHY/PLL/DSC 配置，不 reset 面板。
- 每轮刷机前确认 boot_b 槽位与镜像 sha。

## 六、2026-12-06 下午的新实证（已修正假设）

1. **色带阶梯被 `offline-legacy-reached=1` 门控**：`native_legacy_paint_userspace_band()` 未带该参数时直接 return（`package/LegacyDisplayProbe.cpp:1012-1014`）。E 系列当初正是带它才看到色带。当前镜像已启用该参数。
2. **色带仍不出现的原因**：绘制函数用 `vinfo.v_baseaddr`（`package/LegacyDisplayProbe.cpp:953-961`，XNU `video_console` 的全局）。当前配置下 `vinfo` 很可能未初始化（视频控制台没有用 GOP framebuffer 初始化），所以所有 band 都是空操作；屏幕顶部的红条来自入口探针，不是这套 band。
   - 参考做法：16K `0034-early-framebuffer-console` 与 4K `10063-kebab-kprintf-fb.patch` 用 GOP 初始化 vc；需确认 `PE_initialize_console`/vc 初始化真的执行，`vinfo` 才有值。
3. **late probe 在 phase=4 下提前返回**：它先要求 `com.apple.iokit.IOSurface` 加载成功 + `IOCoreSurfaceRoot` 服务存在（`LegacyDisplayProbe.cpp:1755-1770` 附近），然后才建 nub。
   - `IOCoreSurfaceRoot` 的 personality 原本由 `10063-kebab-display-stack.patch` 的 `KernelConfigTables.cpp` 提供；display-stack 被移除后该服务不存在 → 提前 return → `startHardware()` 从未被调用（无橙/青 band 可解释）。
   - 已新增最小补丁 `10063-kebab-surface-root-personality.patch`（只保留那条 personality，不带内置显示文件），已加入 series。
4. **下一步（按顺序）**：
   - P4a 让 `vinfo` 有效（视频控制台用 GOP 初始化），验证 band 3 黄带出现；
   - P4b 验证 `startHardware()` 被调用并成功（橙 5 / 青 4）；
   - P4c 若 start 成功，验证 backboardd 连接（band 8 紫）与首帧（band 9 白）；
   - P4d 按 16K selector 表补 present 路径。

## 七、2026-12-06 傍晚的结论：面板停在静态帧

- band painter 已改成 `vinfo` 为空时回退 `PE_current_console()`（与驱动同源），但屏幕上仍只有顶部红条。
- 顶部红条来自 `10063-kebab-panic-vinfo` 的入口检查点（顶部 1/8），不是 band 阶梯。
- 结论：**交接后面板显示的是静态帧（DarwinBoot 的最后一帧），内核写入 GOP 缓冲的像素不会被扫描出来**。这解释了为什么所有内核侧 band/白填充都"无变化"，而 DCS 背光/亮度却真实生效。
- 参考的解法在 DPU/DSI 扫描路径：
  - sheng `package/DisplayTimingProbe.cpp`（`dpu=2/3` 只读/重写 pipe 地址并 timing）；
  - gts7xlwifi `dpu-scanout=2` 的 DPU 直出实现；
  - 16K `NATIVE-DISPLAY-START-0544.md` 的 DPU/DSI 资源表（DISP_CC 0x0AF00000、MDP 0x0AE00000、DSI0 0x0AE94000、DSI1 0x0AE96000）。
- 下一步（P2'）：把 sheng 的 `DisplayTimingProbe.cpp` 只读阶段（dpu=2：VIG/CTL/INTF/TE 与 scanout 地址）移植到 4K，用 297/299 白名单 mark 输出状态：
  1. 确认 CTL/INTF 是否 enable、当前 fetch 地址是否就是 GOP 缓冲；
  2. 若未 enable → 需要参考的 DPU 接管（gts7xlwifi `dpu-scanout` / 16K 0545 单管线扫描）；
  3. 若 fetch 地址不同 → presenter 的 present 目标地址需按 NGP wire 改写。
- 在这一步完成前，不要再用 band/白填充做判据（面板不刷新）。
