# 用户脚本目录说明

本目录存放随 sdist 分发的面向用户的脚本和公共库，不包含开发或发布验证工具。
udev/systemd 模板的唯一来源是 `src/nas_photosync/udev/` 与
`src/nas_photosync/systemd/`，源码安装脚本直接读取包内模板。
`devtools/` 是仓库根目录下的开发者工具目录，不随 sdist、wheel 或容器镜像分发。

---

## 1. 脚本清单

| 文件 | 作用 |
|---|---|
| `install-udev.sh` | 从源码目录安装 udev 规则与 systemd 触发服务；`--automount` 同时安装 root 所有的受保护挂载 helper 与只读自动挂载 drop-in |
| `uninstall-udev.sh` | 移除 udev 规则、触发服务、automount drop-in 与受保护 helper，不删除数据 |
| `diagnose-udev.sh` | 静态检查 udev/systemd 安装状态，或 `--monitor` 监控设备事件 |
| `install-timers.sh` | 安装每日 reconcile / 每周 audit 的 systemd timer |
| `uninstall-timers.sh` | 移除维护 timer 与单元，不删除账本或照片 |
| `nas-photosync-watch.sh` | Linux 源码目录中的 `watch` 启动脚本 |
| `nas-photosync-watch.cmd` | Windows 源码目录中的 `watch` 启动脚本 |
| `export-image.sh` | 将本地 Docker 镜像导出为离线可导入的 `.tar.gz` |
| `_i18n.sh`、`i18n/*.sh` | 用户脚本公共语言检测与中英文消息目录 |
| `_install-common.sh` | 安装脚本公共 root 检查、用户解析、源文件/模板属主权限校验、受保护 helper 安装与包内模板渲染函数 |

用户已经通过 PyPI 安装时，优先使用 `nasphotosync system install-udev` /
`install-timers`；本目录的安装脚本只为源码运行和兼容旧流程保留。
用户脚本文案必须同时更新 `i18n/en.sh` 与 `i18n/zh-Hans.sh`。

---

## 2. 分发与校验约定

- `pyproject.toml` 的 `source-include` 包含 `scripts/**`，并对
  `devtools/**` 做 `source-exclude`；
- 因此 sdist 只包含面向用户的脚本，wheel 不包含任何 `scripts/` 或
  `devtools/` 文件；
- sdist 同时包含 `src/nas_photosync/`，`scripts/install-*.sh` 从其中直接读取
  udev/systemd 模板，不再在 `scripts/` 保留副本；
- `devtools/check-sdist.py` 会检查必需用户脚本与包内模板存在并拒绝 `devtools/` 内容；
- 安装/卸载/诊断脚本在 `source` 公共脚本前以及渲染模板前校验脚本目录及其
  全部父目录链（直到 `/`）、公共文件、消息目录与模板的所有者/权限；渲染显式
  检查 ASCII/C1 控制字符并用 EXIT trap 清理失败临时文件；特权命令使用
  `/usr/bin/...` 绝对路径并设置干净 `PATH`；
- 不含专用硬件和真实 NAS 的脚本检查由
  `tests/integration/test_scripts.py` 覆盖。
