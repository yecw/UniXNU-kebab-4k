# 显示出图：诊断与实施计划

状态：内核显示栈已启动、backboardd 已连接并完成 swap，但面板仍停在启动图。
本文件记录**已经证实的事实**、**待判定的分叉**、以及每个分叉的处理顺序。
每步都用 USB 串口（`/dev/cu.usbmodem*`）验证，不靠拍照猜。

## 1. 已证实的事实（按证据）

| 事实 | 证据（日志/代码） |
| --- | --- |
| 显示服务创建成功 | `349 fb: start` → `353` → `354` → `350 fb: started` |
| backboardd 打开 framebuffer | `352 fb: newUserClient` ret `0x0` |
| client 契约通过 | selector 57/8/28/15/22/29/33 全部 ret `0x0`；74 修好后 ret `0x0` |
| swap 流程完整 | `4 SwapBegin` → `5 SwapEnd`（1288 字节记录）→ `3 GetLayerDefaultSurface`，全部 ret `0x0` |
| 帧确实排队 | `362 fb: swap queued` id 1..6 |
| present 确实执行 | `358 fb: present` 5 次 |
| 面板内存就是 surface | `fSurface = kebab_surface_create_physical(fPhys, ...)`（KebabFramebuffer.cpp:403） |
| 21H461 的 swap 记录是 **1288** 字节 | `356` 里 sel 5 的 `struct_in=1288`；已把 `KEBAB_FB_SWAP_REC_SIZE` 改为 0x508 |
| **记录里没有层信息** | 全量 dump（`359`，322 words）只有 `0x98=2`（swap id）与几个时间戳，mask=0、无 surface id |

**推论**：客户端不是"交一个层给驱动"，而是**直接画进 selector 3 拿到的默认 surface**，
`SwapEnd` 只是"这一帧画完了"。因此 `present` 里没有层可拷，画面应当已经在面板内存里。

面板却没变 → 二选一：

- **A**：这块内存不是面板扫描的那块（地址/映射错）；
- **B**：内存对，但 CA 根本没往里画（渲染器没跑）。

## 2. 分叉判定（一次刷机即可）

镜像：`unixnu-kebab-7812f46f9f2354e2` + `363` 测试图案（当前正在构建的版本）

在 `present` 第 3 次时，内核**直接往面板内存写一块 240×120 的红色方块**并打 `363`。

| 观察 | 结论 | 下一步 |
| --- | --- | --- |
| 屏幕出现红块 | 内存正确（A 排除）→ CA 没画 | 走第 3 节 B 分支 |
| 屏幕无红块 | 内存不对（A 成立）| 走第 4 节 A 分支 |

## 3. 分支 B：CA 没画

按 GFander 的顺序（每个都有明确触发条件，不跳步）：

1. **0377（已移植，`kebabcf=1`）**：`CA_DISABLE_FRAMEBUFFER_COMPRESSION=1`。
   本轮 `361` 出现 0 次，需要先确认注入是否生效（可能 exec 时机/参数没生效）。
2. **0394**：给原版 CA 选 **SDR8** 偏好（改 `kern_exec`，与 0377 同点位）。
3. **0395/0396/0397**：w40a→SDR 的 GOP 转换、XR 布局、alpha/CPU copy 语义。
4. **0378/0379**：软件缩放器（1125×2436 → 1080×2400），画面比例不对时才需要。
5. 若以上都无效：查 CA 是否被 `backboardd` 的渲染器选择逻辑挡掉（0398–0400 的偏好审计）。

## 4. 分支 A：内存不对

1. 打印 `fPhys`、`fWidth/fHeight/fRowBytes`、`fSurface->id`，与 ADT `/chosen/video` 对比；
2. 对照我们早期控制台用的 `early_fb` 地址（`kebab_early.c` 里的 GPA），确认两者是否同一块；
3. 若不同：改成用控制台那块地址（它已被证明能上屏）；
4. 复测 `363`。

## 5. 判定通过的标准

- `363` 红块出现在屏幕上（A 排除）；
- 之后 CA 自绘内容出现在屏幕上（B 解决）；
- `358` 的 present 次数随 UI 刷新持续增长。

## 6. 纪律

- 每次改动一个变量，改完先跑 `scripts/check-patch-series.py`；
- 每次刷机后用 `scripts/parse-boot-log.py` 出摘要，不手抄日志；
- 任何"自创"做法先在 HANDOFF 标注，并优先找 GFander 对应编号的补丁。

## 7. 判定结果（2026-11-28 14:40）

**分支 A 排除**：`363` 出现 1 次，屏幕上出现测试色块（写 `0xffff0000` 在 BGRA 面板上呈**蓝色**）。
→ 面板内存地址正确，`fSurface` 就是扫描那块内存。

**分支 B 成立**：CA 没画。原因查到一条**明确**的：`361`（CA 环境注入）出现 **0 次**。
GFander 用 `cn_namelen == strlen("backboardd")` 精确匹配，而 launchd 这次用完整路径 exec，
长度不符 → 注入被跳过。已改为**取 basename 匹配**（`10063-kebab-caenv-basename.patch`）。

**下一步**：刷 `aed7c395` 后确认 `361` 出现；若出现仍不出图，按顺序接 0394（SDR8 偏好）
→ 0395/0396/0397（w40a→SDR、XR 布局、alpha 语义）。

**颜色约定**：测试图案统一用**屏幕中央的品红方块**（BGRA 里 `0xffff00ff`），不要再用左上角，
避免与固件启动图的红色条带混淆。
