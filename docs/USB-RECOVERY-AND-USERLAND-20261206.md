# 4K 线：软 USB 恢复挂死修复与首次进入用户态（2026-12-06）

## 现象

主机在 USB 控制台发送 `FASTBOOT` / `REBOOT`（软恢复指令）后整机卡死；
另外几个镜像连 USB 控制台都不枚举。

## 根因（三个独立问题）

1. **初始化过早**：`kebab_reboot_init()` / `kebab_spmi_init()` 在
   `kebab_usb_start()` 里、端口枚举之前执行。PON/SPMI/PSCI 探测一旦阻塞，
   内核停在 `kernel_bootstrap` 之前，USB 永远不会出现。
   修复：把这两个调用挪到 USB 事件线程启动之后
   （`patches/xnu/10063-kebab-usb-defer-reboot-init.patch`）。
   参考 `GFander-kebab/patches/xnu-8796-kebab/0108-kebab-spmi-readonly.patch:662-667`。

2. **复位路径**：原先从 USB 线程直接 `smc #0` 发 PSCI SYSTEM_RESET，
   其它 CPU 未静止。改为安装 `PE_halt_restart` 后端并调用
   `PEHaltRestart(kPERestartCPU)`（`patches/xnu/10063-kebab-reboot.patch`）。
   参考 `0105-kebab-console-reboot.patch:177-190`、`0196-kebab-reboot-policy-layer.patch`。

3. **DWC3 DMA 不连续**：USB 环用普通 `kmem_alloc`，控制器按单个 TRB 访问整块，
   不连续时枚举失败。按 16K 线改成 `kmem_alloc_contig` + `kebab_dma_fits`
   + 逐页连续性校验（`10063-kebab-usb-contig-dma.patch`，同时带入
   `bsd/dev/kebab_dma_limits.h`）。
   参考 `GFander-kebab/.cache/xnu-work/bsd/dev/kebab_usb.c:2735-2760`。

## Owner-root：签名头必须真正链进内核

`build-kebab-storage.py` 从构建树读取
`build/verified-root-{OS,SystemOS}/manifest.header.bin` 与 `trusted-key.bin`；
文件不存在时它**静默跳过**，内核里 `verified_root_manifest` 是空数组，
所有窗口验证返回 EAUTH，`native_owner_cache_prepare` 在 stage 6 失败并 panic：

```
270 : cache: done stage/error  stage=6 error=0x50 (EAUTH)
258 : panic: offline owner SystemOS mount failed: 80
```

修复：`scripts/kebab-test.sh` 在构建前把
`build/policies/<os>/{OS,SystemOS}/{manifest.header.bin,trusted-key.bin}`
复制到构建树（544 字节头 + 395 字节 key）。判定方法：

```sh
python3 -c "..."   # 读 kernel.macho 里 _verified_root_manifest_bytes 的值 == 544
```

userdata 必须同时带两个 vroot 表对象：

```sh
./unixnu userdata -D <4k 仓库> --os ipados-17.7.11-21H461 \
  --ipsw <21H461 IPSW> \
  --object OS.vroot=.../build/verified-root-os/hashes.bin \
  --object SystemOS.vroot=.../build/verified-root-systemos/hashes.bin
```

## 本机几何

`[userdata] first_lba = 2912800 (0x2c7420)`、`last_lba = 30512634`
（27,599,835 × 4096 = 113,048,924,160 B），来自 UFS 驱动的实测输出，
不是参考机的 4748320。

## 结果

镜像（`kebabwork/unixnu-kebab-69cc0414a5779354.img`，sha `4e59f3e0`）刷入后：

```
297 : vroot: window verified
299 : root: verified query  authorized=1
262 : cache mount: mount() returned 0
347 : exec: seputil / mobile_obliterator / apfs_boot_util / cc_fips_test
347 : exec: usermanagerd / xpcroleaccountd / finish_demo_restore
347 : exec: SpringBoard
348 : exec count 0x100
```

boot 日志存档：`logs/4k-userland-20261206-0240.log`。

## 未完成

- `324 : dsc: reg/failed` 实际打包值是 `0x3500`（registered=0x35，failed=0），
  是命名误导，不是失败；后续需确认 DSC 映射/注册后的 SpringBoard 是否真正存活。
- SpringBoard/UI 的实机画面还需确认；`kebab_disable-watchdogd`、Data 持久化
  （`data-persist`）与 `--init-data` 路线尚未验证。
- 干净构建（无既有 tree）时，policy 材料的复制时机需再确认；当前脚本在
  payload 步骤前复制，增量构建可用。
