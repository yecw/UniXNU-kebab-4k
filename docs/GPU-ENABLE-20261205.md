# kebab-4k Adreno650 接线（2026-12-05）

参考（禁止自研）：

- gts7xlwifi `board.toml`：`archives` → `build-adreno650.py`；`pipa-gpu=12`、`gpu-addon=1`、`fb-gpu=1`；prelink 含 `IOGPUFamily`
- alioth `board.toml:130` `component:Adreno650`；`pipa-gpu=12`、`pipa-gpu-zap=1`、`fb-gpu=1`（`:769-770,:1018`）；roots `IOGPUFamily`（`:205`）
- 本仓库已有：`drivers/Adreno650`、`package/GpuProbe.cpp`、`package/pipa/A650Gmu.c`、`scripts/build-adreno650.py`、`kebab-test.sh` 的 `ADRENO650_*`

本轮改动：

1. `configs/kebab_defconfig`：`CONFIG_XNU_NATIVE_ADRENO=y`
2. `board.toml` archives：加入 `build-adreno650.py`
3. `board.toml` kernel_args：`pipa-gpu=12`、`pipa-gpu-zap=1`、`gpu-addon=1`、`fb-gpu=1`
4. `board.toml` prelink roots：加入 `com.apple.iokit.IOGPUFamily`

未做：编内核 / 刷机 / 做 gpuaddon 卷（`gpu-addon=1` 要 addon 才有用户态 Metal；KMD 探针不依赖 addon）。

构建入口：`UniXNU/unixnu.local.toml` 已指向本仓库 + 21H461 IPSW；用 `scripts/kebab-test.sh` 或 `./unixnu defconfig` + `build kernel`。
