# 修复"不显示 UI"的详细计划（2026-12-06 晚）

## 0. 目标与验收

目标：面板上出现 **SpringBoard 的 UI 首帧**（不是内核 band、不是固件残留画面）。
验收（按顺序全部满足）：
1. `startHardware()` 被调用且返回成功（band 5 橙或 `native_legacy_start_result=1`）；
2. `backboardd` 打开 framebuffer（band 8 紫/客户端计数增长）；
3. DSPP/DPU 正在扫描的地址等于内核写入的 GOP 缓冲（SSPP `SRC0 == gop_base`）；
4. 屏幕出现 WindowServer 内容（颜色/UI，而非静态帧）。

## 1. 已确认的事实（有日志/实测，不再重复验证）

| # | 事实 | 证据 |
| --- | --- | --- |
| F1 | 内核稳定进用户态，SpringBoard/backboardd 已 exec | `347 : exec: SpringBoard/backboardd`、`348 exec count` |
| F2 | 面板 DCS 通道可用：0x51=2047 写入、0x52 读回 `0x7ff`；亮度会真实变化 | `bl: dcs` 标记 + 用户确认变亮 |
| F3 | 显示电源域**已开**：GDSCR=`0xf822f000`（bit31=1, bit0=0） | `gdscr` 标记 |
| F4 | DISP_CC 时钟已开：`ahb=1`、`mdp=0x221`（bit0=1,bit1=0） | `disp clk` 标记 |
| F5 | MDP 硬件版本 `0x60000000` = SM8250 DPU6，可安全读（映射页大小正确时） | `mdp ver` 标记 |
| F6 | 面板显示的是**静态帧**：内核写 GOP 缓冲的 band/白填充都不可见，但背光可控 | band 阶梯无输出 + 白填充可见性失败 |
| F7 | ADT 有 `/arm-io` 的 `display-subsystem` 节点（`kebab-display`） | payload 字符串 + DTS `dts/kebab.dts:3046` |
| F8 | prelink roots 含 `IOMobileGraphicsFamily`、`IOSurface`、`IOGPUFamily` | `board.toml` `[kernel.prelink] roots` |
| F9 | `IOCoreSurfaceRoot` personality 不存在时 late probe 会提前返回（曾发生） | 已补 `10063-kebab-surface-root-personality.patch` |
| F10 | 色带阶梯被 `offline-legacy-reached=1` 门控；painter 需要 `vinfo` 或 `PE_current_console` | `LegacyDisplayProbe.cpp:953-1014`；已加参数与回退 |
| F11 | MMIO 安全规则：整窗映射（DISP_CC≥0x4000）、先读 GDSCR、MDP/SSPP 单页映射；越界读会挂总线 | 两次挂死 + alioth `DpuProbe.cpp:61-92` |
| F12 | 每次实测必须带"下一轮探针"；探针编号用白名单 243/258/262/270/297/299 | `10063-kebab-quiet-probes.patch` |

## 2. 未知点（修复要逐一定位）

| # | 未知 | 判定方法 |
| --- | --- | --- |
| U1 | `startHardware()` 是否被调用/成功 | band 6(入口)/5(成功)/4(失败) 或 `native_legacy_start_result` |
| U2 | display 服务是否发布、backboardd 是否连上 | band 8 紫 / `native_legacy_client_calls` |
| U3 | DPU 是否在扫描、扫描地址是否 GOP 缓冲 | SSPP `SRC0` vs `PE_current_console().v_baseAddr` |
| U4 | present/swap 是否被调用与接受 | `native_legacy_swapstat`、band 9 白 |

## 3. 分阶段计划（每阶段一次刷机，含预埋探针）

### 阶段 A：内核显示路径（先本地图）
**A1（只读，1 次刷机）DPU 扫描状态**
- 变更：SSPP 探测只读 4 个候选 pipe（0x4000/0x6000/0x3000/0x5000），每 pipe 单页映射 0xae01000+base，读 `SRC_SIZE(0x00)`、`SRC0(0x14)`、`YSTRIDE0(0x24)`、`FORMAT(0x30)`；同时输出 `PE_current_console().v_baseAddr`。
- 参考：`refs/alioth/package/DpuProbe.cpp:33-52`（寄存器表）；`refs/alioth/package/DpuProbe.cpp:91-92`（GDSCR）。
- 判据：
  - `SRC0 == gop_base` → DPU 正在扫描内核缓冲，问题在"没人往缓冲写帧"→ 转阶段 B；
  - `SRC0 != gop_base` → 需要把扫描目标改为 GOP 缓冲（A2）；
  - `SRC0 == 0`（无 pipe 活动）→ DPU 没有在扫描，需要接管扫描（A2）。
- 风险：已用整窗+GDSCR 前置，保持单页映射；若仍挂死则停止 MMIO，改用固件/参考的扫描接管方案。

**A2（修复）让扫描指向内核缓冲**
- 参考：gts7xlwifi `dpu-scanout=2` 与 `refs/alioth/package/DpuProbe.cpp`（CTL/INTF 基址 `0x1000/0x1200`、`CTL_FLUSH 0x18`、`CTL_TOP 0x14`）。
- 变更：按参考写 CTL/INTF 的 scanout 地址与 flush（只在 A1 证明需要时做）。
- 判据：band 9 白出现 / 屏幕出现内核画的内容（可用"顶部 1/8 红"是否被覆盖验证）。

### 阶段 B：用户态客户端（backboardd/CA）
**B1（探针）确认客户端与 swap**
- 变更：`native_legacy_client_enter` 画 band 5 橙；swap 验证接受/拒绝画 band 8/4；两者都只在 `offline-legacy-reached=1` 下生效。
- 判据：
  - 橙出现 → backboardd 连上 framebuffer；
  - 紫出现 → 有 swap 提交（合成器在出帧）；
  - 均无 → 服务没发布或没被枚举（转 B2）。

**B2（修复）显示服务发布与枚举**
- 检查 `native_legacy_start_result` 与 `native_legacy_probe_match`（panic 或 band 编码）；
- 按 16K §11 核对 IOMFB 选择器集合：12/15/17/22/27/29/33/50/55/57/68/74/79/84、`SwapWait=6`、逻辑 1125×2436；
- 参考：`GFander-kebab/docs/BRING-UP-STATE.md` §11、`refs/gts7xlwifi/drivers/GopFramebuffer/NativeLegacyDisplay.cpp`（同 IPSW 的可工作实现）。

### 阶段 C：显示格式与 GPU
**C1** 移植官方 `native-text-fixup.patch` 到 10063（当前无 10063 版本），启用 21H461 `text_fixups`（参考 `refs/gts7xlwifi/board.toml` 的 12 条）与 `fb-bgra=1`；
**C2** 显示通路确认后，再开 `CONFIG_XNU_NATIVE_ADRENO=y` + `pipa-gpu=12 gpu-addon=1 fb-gpu=1`，接 Adreno650；
**C3** WindowServer/CA 完整回归。

## 4. 探针与纪律

- 探针只放在安全上下文：块读/帧提交/线程；不在 IOKit `start()` 或 bsd_init 早期写日志。
- 用 band 或白名单 mark（243/258/262/270/297/299），自定义编号会被 quiet-probes 丢弃。
- 每次刷机一个镜像回答 1 个主问题 + 预埋 2 个后续探针。
- 未修好不刷"稳定镜像"；设备停在 fastboot 等待（2026-12-06 规则）。

## 5. 参考索引

| 主题 | 参考 |
| --- | --- |
| SM8250 DPU 寄存器/门控 | `refs/alioth/package/DpuProbe.cpp:33-92` |
| SM8250 显示资源表 | `GFander-kebab/docs/NATIVE-DISPLAY-START-0544.md` |
| 显示枚举与 backboardd | `GFander-kebab/docs/GOP-DISPLAY-ENUMERATION-20261031.md`、`BACKBOARDD-USER-WAITS-20261031.md` |
| 选择器表 | `GFander-kebab/docs/BRING-UP-STATE.md` §11 |
| 同 SoC/同 IPSW 可工作实现 | `refs/gts7xlwifi/drivers/GopFramebuffer/NativeLegacyDisplay.cpp`、`refs/gts7xlwifi/board.toml` |
| 官方显示移植指南 | `UniXNU/docs/porting/display.md` |
| 现有计划与实证 | `docs/plan-display-20261206.md` |

## 6. 2026-12-06 夜间突破与当前卡点

### 突破
- **boot-args 按顺序截断**：`offline-legacy-phase=4` 原来在参数列表第 ~590 字节处，第一次 probe 读到的是默认值 1（`dp init=0x101`），实例被释放。把 `offline-legacy-phase=4`、`offline-legacy-reached=1` 挪到列表最前后，`dp init=0x401`（phase=4）→ 实例保留。
- 显示链路全通（实测）：
  `dp init=0x401` → `lp inst=1` → `lp iosurf=0`（IOSurface 加载成功）→ `lp surf` → `lp nub=0x3`（nub attach+start）→ `hw enter` → **`hw result=1`（startHardware 成功）**；
- 面板出现的色带：黄 3、青 4、橙 5、红 6、**白 9**（帧写入 scanout），证明显示/扫描硬件通路工作。

### 当前卡点
- **没有紫带 8**，且延迟探针读数：`cli=0`、`swap a/r=0` —— 没有任何用户态客户端打开 display 服务，backboardd 没发现它。
- 修复方向（阶段 B2）：服务枚举。参考 16K `0437`（`/arm-io` 的 display-subsystem 节点 + 原版枚举）、gts7xlwifi 同 IPSW 的 legacy 驱动注册方式；核对：
  1. nub 的 registry 名称/位置与 `device_type` 属性；
  2. 显示服务的类名/IOService 匹配（`IOMobileFramebufferLegacy`/`IOMobileFramebuffer`）；
  3. `IOCoreSurfaceRoot`/`IOMobileGraphicsFamily` 是否在服务发布后才匹配。
- 触发过一次复位（日志 2~3 次 boot 无 panic 文本），需要继续观察是否与客户端探测/看门狗相关。

## 7. 2026-12-06 深夜修正：registerService 已执行

- 用户确认屏幕上有**灰色 7**（band 7 = `native_legacy_registration_observed`，即 `registerService` 被调用）和黑色带；我之前问颜色时漏了灰/黑，导致误判"服务没注册"。
- 因此当前事实修正为：**显示服务已发布**（灰 7），但 `cli=0`、`swap=0` —— 没有用户态客户端枚举/打开它。
- 问题收窄到"客户端如何发现这个服务"：
  1. ADT `/arm-io` 下 `gop-display` 节点（device_type=display-subsystem）已存在且挂接成功（白 9 = dtAttached）；
  2. 显示实例作为该 nub 的子服务 attach+start+registerService（灰 7 证明）；
  3. 待验证：`IOMobileFramebuffer.framework` 枚举时是走 device-tree plane 还是 service plane、是否要求节点本身是特定类/带特定属性（参考 16K `0437`：其枚举只看 `/arm-io` 子节点的 device_type 计数；我们已满足计数，但客户端仍未连接）。
  4. 下一步对比：gts7xlwifi（同 SoC/同 IPSW、可出 UI）的 ADT 节点形状、nub 名称/类、以及 display 实例的 registry 父链；必要时把显示实例直接挂在 `/arm-io` 节点下（而非 nub 下）验证枚举。
- 日志已按用户要求只保留 ≥474 的 mark（`474 cli`、`475 swap a/r`），其余旧 bring-up mark 全部屏蔽（`10063-kebab-mark-threshold.patch`）。
