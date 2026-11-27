# 显示接入计划（GopFramebuffer / IOMobileFramebuffer）

目标：把硬编码的早期控制台换成真正的显示驱动，让 `backboardd`/SpringBoard 有 framebuffer 可用。

## 现有资产

| 资产 | 位置 | 说明 |
| --- | --- | --- |
| `GopFramebuffer` kit | `UniXNU/drivers/GopFramebuffer` | 在 `components.toml` 注册（`revision e47c1b8`，`os_abi` 含 `ipados-17.7.11-21H461`） |
| 审计脚本 | `UniXNU/scripts/audit-mobile-graphics-legacy.py` | 结构化识别原版 `IOMobileGraphicsFamily` 的 vtable/抽象槽位 |
| 构建脚本 | `UniXNU-kebab-stevedang/scripts/build-gop-legacy-display.py`（已拷入） | 生成 `NativeLegacyDisplay` 并绑定原版地址 |
| 参考配置 | `refs/UniXNU-sheng/board.toml` / `configs/sheng_defconfig` | include、archives、启动参数 |

## 缺口

1. **prelink 候选产物**：审计脚本要求
   `build/xnu-prelink/native-owner-mobile-graphics-candidate.macho` **和同名 `.json`（plan）**，
   其中 plan 需含 `candidate_sha256`、`extents[]`、`original_executable_sha256{}`。
   我们的 `emit_prelink.py` 只产出 `.prelink-*/kernel.macho` + `report.json`，字段名不同。
   → 需要写一个转换脚本（或给 emit_prelink 加 `--plan-out` 输出该 schema）。
2. **`kernel_target.py`**：`build-gop-legacy-display.py` 依赖它（`ARCH`/`IOS_VERSION`/`TRIPLE`），
   sheng 的脚本目录里有；我们需拷入或内联。
3. **固定地址表**：审计脚本里硬编码了 iOS 17 的地址
   （`0xfffffff00577b324` 等），必须确认它们来自 **21H461 这颗 kernelcache**；
   否则要先按 `recover-kext-symbols.py` 的方式重新测量。
4. **内核配置/参数**：
   `CONFIG_XNU_NATIVE_LEGACY_DISPLAY=y`、`CONFIG_XNU_NATIVE_MOBILE_DISPLAY=n`；
   启动参数 `offline-legacy-register/gop/unit-scale/pm/validate/transfer/cpu-present/phase=4`。
5. **board.toml**：`include += "GopFramebuffer"`；`archives += "build-gop-legacy-display.py"`。

## 步骤

1. 给 `emit_prelink.py` 增加可选 `--plan-out`，输出审计需要的 plan schema（extents/module/segment/va/size、
   `original_executable_sha256`、`candidate_sha256`）；
2. 产出 `build/xnu-prelink/native-owner-mobile-graphics-candidate.macho`（可直接复制 prelink 输出）；
3. 跑 `audit-mobile-graphics-legacy.py`，确认对 21H461 通过（地址不匹配就重新测量）；
4. 拷入 `kernel_target.py`，跑 `build-gop-legacy-display.py`；
5. 打开配置与参数，构建内核 + payload，刷机；
6. 验收：`IOMobileFramebuffer` 设备出现在 IORegistry，`backboardd` 不再因缺显示退出。

## 风险

- 固定地址若来自别的 17.7.11 构建（非 21H461），前 3 步会失败，需要先重测；
- 显示驱动会接管面板，早期控制台可能失效——需要保留 panic 屏幕的观察通道；
- 这套改动会影响 `bsd_init` 之后的内存布局，需重新确认 physmap/别名不再越界。
