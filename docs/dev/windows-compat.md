# Windows 兼容性与编码约定

> 文档类型：开发文档 / 平台兼容约定
> 状态：当前
> 最后更新：2027-01-01
> 读者：修改平台相关代码、测试或脚本的维护者与贡献者
>
> 相关文档：
> [`development.md`](development.md)（开发环境、命令与质量门禁）、
> [`testing.md`](testing.md)（测试分层与实机验收入口）、
> [`design/platform-support.md`](design/platform-support.md)（平台矩阵与挂载策略）、
> [`design/audio-notification-design.md`](design/audio-notification-design.md)（通知与文本清洗）、
> [`design/command-hooks-design.md`](design/command-hooks-design.md)（钩子输入载荷契约）、
> [`test-plans/windows-test-plan.md`](test-plans/windows-test-plan.md)（Windows 实机回归）、
> [`../user/install-windows.md`](../user/install-windows.md)（用户安装步骤）、
> [`../user/troubleshooting.md`](../user/troubleshooting.md)（用户排障）

---

## 1. 实现约定：编码与标准流

Windows 中文环境（控制台/管道默认 CP936）下的编码实现约定集中于此：

- **标准流保护**：`cli/__init__.py` 与 `devtools/` 下各独立 Python 脚本入口对 stdout/stderr 做 `reconfigure(errors="replace")`，不强制修改真实终端编码；`scripts/*.cmd` 优先保持纯 ASCII 且不执行 `chcp`，避免改变调用者会话代码页；确需非 ASCII 输出时，必须在首条非 ASCII 行之前执行 `chcp 65001`（检查脚本与测试会校验）。
- **配置文件**：`read_config_file()` 固定使用 `encoding="utf-8-sig"`（兼容 BOM），不猜测 ANSI/GBK/UTF-16；解码、YAML 与 IO 错误包装为 `ConfigLoadError`，由 CLI 统一输出本地化错误并返回退出码 2。
- **外部钩子**：stdin JSON 使用 `ensure_ascii=True` + LF 换行，保证纯 ASCII 字节流，兼容 Windows PowerShell 5.1 按 OEM 代码页读取管道；`run_hook_command()` 以 UTF-8 字节写入 stdin 并解码捕获输出（`errors="replace"`），避免 Windows 文本模式把 LF 改为 CRLF。完整契约见 [`design/command-hooks-design.md`](design/command-hooks-design.md)。
- **Windows 通知**：PowerShell 脚本通过 `-EncodedCommand`（UTF-16LE + base64）传递，Toast/气泡标题与正文以 UTF-8 base64 嵌入；`_sanitize_text()` 移除 XML 1.0 非法 C0 控制符（保留 `\t`/`\n`/`\r`）与 DEL/C1 控制符、把孤立代理项替换为 U+FFFD、把 U+2028/U+2029 转为换行；`_xml_text()` 转义 `\r`/`\n`/`\t`，最终编码以 `errors="replace"` 兜底。细节见 [`design/audio-notification-design.md`](design/audio-notification-design.md)。
- **换行一致**：journal、SFTP 批处理临时文件与日志文件固定 `newline="\n"`；账本读写固定 `newline=""` 保留原始字节；`SSHBackend._run()` 带 `input_text` 时改用 UTF-8 字节输入并手动解码输出，避免 Windows `subprocess` 文本模式把远端账本 LF 转成 CRLF。

面向用户的操作说明见 [`../user/install-windows.md`](../user/install-windows.md) 与 [`../user/troubleshooting.md`](../user/troubleshooting.md)。

---

## 2. 测试与 CI 约定

Linux 开发机通过不代表 Windows CI 通过；安全加固与文件名处理测试曾多次在 Windows 收集/运行阶段失败，修改 `tests/` 或平台相关代码时必须遵守以下规则：

- **禁止用 `os.fsdecode`/`os.fsencode` 处理非法 UTF-8 字节**：Windows 不会产生 POSIX 的 surrogateescape 代理项，`os.fsdecode(b"bad\xff.JPG")` 在模块导入或 `parametrize` 收集阶段直接抛 `UnicodeDecodeError`。测试代理项直接使用 `"bad\udcff.JPG"` 字符串，或放在 `os.name == "posix"` 分支 / `@posix_only` 测试中；
- **Windows 文件系统不能创建非法文件名**：换行/ESC 等控制字符、`< > : " / \ | ? *`、尾随空格/点与保留设备名（`CON`、`NUL` 等）只能在纯函数测试或 fake 目录项中测试；确实需要在临时目录创建此类文件时，用 `@pytest.mark.skipif(os.name != "posix", ...)` 跳过 Windows；
- **POSIX 特殊能力必须显式跳过**：`symlink_to`、`os.symlink`、`os.mkfifo`、`chmod`/`umask`/属主检查等测试必须带 `posix_only`/`skipif` 或运行时 `pytest.skip`（Windows 普通会话通常没有创建符号链接的权限）；
- **不要假设路径分隔符与大小写**：优先 `Path` 比较或 `.as_posix()`，不要硬编码 `/` 拼接/断言；比较大小写不敏感路径时按平台处理；systemd/udev 等 POSIX 文本路径在比较或渲染前使用 `.as_posix()`；
- **不要把 `/...` 当作本地绝对路径**：Windows 下 `Path("/x")` 或字符串 `"/x"` 不是绝对路径（缺少盘符），本地路径存在性/绝对性/可写性校验必须用 `tmp_path` 构造，或在 `posix_only`/`skipif` 保护下测试 POSIX 语义；远端 SFTP/WebDAV/账本 POSIX 路径不受此限；
- **文件身份快照**：Windows 的 `DirEntry.stat()` 可能返回 `st_ino`/`st_dev` 为 0，与 `Path.lstat()`/`os.fstat()` 的真实值不一致；需要 inode/device 快照时必须回退 `lstat()` 或显式按平台处理，避免被误判为“扫描期间文件变化”；
- **编码与输出**：CI 设置 `PYTHONUTF8=1`，但测试不得依赖它：子进程与文件读写显式指定 `encoding="utf-8"` / `newline=""`，JSON/机器输出保持 ASCII 安全或显式转义，避免 cp1252/终端编码导致 `UnicodeEncodeError`；日志与断言不要直接输出原始代理项/控制字符；
- **PowerShell 子进程测试**：不要在测试中直接 `subprocess.run([powershell/pwsh/cmd...])`；统一用 `tests/integration/test_scripts.py` 的 `_run_powershell()`，在 `-Command` 前注入 `[Console]::OutputEncoding` / `[Console]::InputEncoding` / `$OutputEncoding = New-Object System.Text.UTF8Encoding($false)`，并按可用性同时覆盖 Windows PowerShell 5.1 与 pwsh 7；只设置 `PYTHONUTF8` 不影响 PowerShell 输出解码；
- **Python 子进程测试**：由 `sys.executable` 启动并读取输出的子进程统一加 `"-X", "utf8"`（或显式 UTF-8 环境），不依赖父进程 `PYTHONUTF8`；本地验证时清除 `PYTHONUTF8`/`PYTHONIOENCODING`，CI 的 Windows 测试作业整体在 `PYTHONUTF8=0` 下运行完整测试套件并确保 `openssl` 可用；
- **Windows 脚本与日志编码**：`devtools/smoke/windows/*.ps1` 必须 UTF-8 带 BOM；冒烟日志统一用单一 UTF-8 无 BOM、LF 行尾写入函数（`[System.IO.File]::AppendAllText` + `UTF8Encoding($false)`），不要混用 `Add-Content` 与 `Tee-Object -Append`；`scripts/*.cmd` 优先保持纯 ASCII 且不执行 `chcp` 改变调用者代码页；如包含非 ASCII 输出，必须在前置行执行 `chcp 65001`；`devtools/` 下各独立 Python 脚本入口做标准流 `reconfigure(errors="replace")`；
- **测试约定**：PowerShell 子进程统一走 `tests/integration/test_scripts.py::_run_powershell()`，注入 `UTF8Encoding($false)` 设置控制台/管道编码，并覆盖可用 PowerShell 5.1 与 pwsh 7；凭据与真实主机信息不得写入测试配置。

---

## 3. 本地检查

修改测试或平台相关代码后运行静态兼容性检查（完整质量门禁命令见 [`development.md`](development.md) §2.3）：

```bash
uv run python devtools/checks/check-windows-compat.py
```

该脚本已接入 pre-commit 与 CI quality job，可拦截非法 UTF-8 `fsdecode`、未保护的符号链接/FIFO 调用、控制字符路径拼接、把 POSIX 根路径字面量传给本地路径校验函数或 `is_absolute()`/`isabs()` 的写法，以及测试直接调用 PowerShell/cmd、Python 子进程缺少 `-X utf8`、PowerShell 混用日志写入和 `.cmd` 编码约定违规；最终仍以 Windows CI 实跑为准。

Windows 实机验收步骤、判定标准与已知缺口见 [`test-plans/windows-test-plan.md`](test-plans/windows-test-plan.md) 与 [`roadmap.md`](roadmap.md)。
