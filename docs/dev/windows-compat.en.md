# Windows Compatibility and Encoding Conventions

> Document type: Development Document / Platform Compatibility Convention
> Status: Current
> Last updated: 2027-01-01
> Audience: Maintainers and contributors modifying platform-related code, tests, or scripts
>
> Related documentation:
> [`development.md`](development.en.md) (development environment, commands, and quality gate),
> [`testing.md`](testing.en.md) (test layering and real-device acceptance entry),
> [`design/platform-support.md`](design/platform-support.en.md) (platform matrix and mounting strategy),
> [`design/audio-notification-design.md`](design/audio-notification-design.en.md) (notifications and text sanitization),
> [`design/command-hooks-design.md`](design/command-hooks-design.en.md) (hook input payload contract),
> [`test-plans/windows-test-plan.md`](test-plans/windows-test-plan.en.md) (Windows real-device regression),
> [`../user/install-windows.md`](../user/install-windows.en.md) (user installation steps),
> [`../user/troubleshooting.md`](../user/troubleshooting.en.md) (user troubleshooting)

---

## 1. Implementation conventions: encoding and standard streams

The encoding implementation conventions under the Chinese Windows environment (CP936 by default for console/pipes) are summarized here:

- **Standard stream protection**: `cli/__init__.py` and each independent Python script entry under `devtools/` perform `reconfigure(errors="replace")` on stdout/stderr without forcibly modifying the actual terminal encoding; `scripts/*.cmd` should preferably remain pure ASCII and not execute `chcp`, avoiding changes to the caller's session code page; when non-ASCII output is truly required, `chcp 65001` must be executed before the first non-ASCII line (checked by the checker and tests).
- **Configuration files**: `read_config_file()` consistently uses `encoding="utf-8-sig"` (BOM-compatible), without guessing ANSI/GBK/UTF-16; decoding, YAML, and IO error wrapping are handled via `ConfigLoadError`, with the CLI uniformly outputting localized errors and returning exit code 2.
- **External hooks**: stdin JSON uses `ensure_ascii=True` + LF line breaks to ensure a pure ASCII byte stream, compatible with Windows PowerShell 5.1 reading pipes according to OEM code page; `run_hook_command()` writes to stdin in UTF-8 bytes and decodes captured output (`errors="replace"`), preventing Windows text mode from converting LF to CRLF. The complete contract is detailed in [`design/command-hooks-design.md`](design/command-hooks-design.en.md).
- **Windows notifications**: PowerShell scripts are transmitted via `-EncodedCommand` (UTF-16LE + base64), with Toast/bubble titles and bodies embedded as UTF-8 base64; `_sanitize_text()` removes XML 1.0 illegal C0 control characters (retaining `\t`/`\n`/`\r`), DEL/C1 controls, replaces isolated surrogate pairs with U+FFFD, and converts U+2028/U+2029 to line breaks; `_xml_text()` escapes `\r`/`\n`/`\t`, with final encoding backed up by `errors="replace"`. Details can be found in [`design/audio-notification-design.md`](design/audio-notification-design.en.md).
- **Line break consistency**: journal, SFTP batch temporary files, and log files consistently use `newline="\n"`; ledger read/write consistently use `newline=""` to preserve original bytes; when `SSHBackend._run()` includes `input_text`, switch to UTF-8 byte input and manually decode output to prevent Windows `subprocess` text mode from converting remote ledger LF to CRLF.

User-facing operation instructions are provided in [`../user/install-windows.md`](../user/install-windows.en.md) and [`../user/troubleshooting.md`](../user/troubleshooting.en.md).

---

## 2. Testing and CI conventions

A Linux development machine passing tests does not imply that Windows CI will pass; security hardening and filename handling tests have repeatedly failed during Windows collection/execution phases. When modifying `tests/` or platform-related code, the following rules must be observed:

- **Do not use `os.fsdecode`/`os.fsencode` to handle invalid UTF-8 bytes**: Windows does not generate POSIX surrogateescape surrogates; `os.fsdecode(b"bad\xff.JPG")` directly throws `UnicodeDecodeError` during module import or `parametrize` collection phases. Test surrogates either by using `"bad\udcff.JPG"` strings directly or placing them in `os.name == "posix"` branches / `@posix_only` tests;
- **Windows file systems cannot create illegal filenames**: Control characters such as newline/ESC, `< > : " / \ | ? *`, trailing spaces/dots, and reserved device names (`CON`, `NUL` etc.) can only be tested in pure function tests or fake directory entries; if such files must indeed be created in temporary directories, use `@pytest.mark.skipif(os.name != "posix", ...)` to bypass Windows;
- **POSIX special capabilities must be explicitly bypassed**: Tests for `symlink_to`, `os.symlink`, `os.mkfifo`, `chmod`/`umask`/owner checks, etc., must include `posix_only`/`skipif` or runtime `pytest.skip` (Windows standard sessions typically lack permission to create symbolic links);
- **Do not assume path separators or case sensitivity**: Prefer `Path` comparisons or `.as_posix()`; do not hardcode `/` concatenation/assertions; when comparing case-insensitive paths, handle according to the platform; use `.as_posix()` on POSIX text paths from systemd/udev before comparison or rendering;
- **Do not treat `/...` as a local absolute path**: Under Windows, `Path("/x")` or strings like `"/x"` are not absolute paths (lacking drive letters); verification of local path existence/absoluteness/writability must be constructed using `tmp_path` or tested under `posix_only`/`skipif` protection for POSIX semantics; remote SFTP/WebDAV/ledger POSIX paths are exempt from this restriction;
- **File identity snapshots**: Windows `DirEntry.stat()` may return `st_ino`/`st_dev` as 0, inconsistent with the true values of `Path.lstat()`/`os.fstat()`; when an inode/device snapshot is required, fall back to `lstat()` or handle explicitly by platform to avoid misidentification as "file changes during scanning";
- **Encoding and output**: CI sets `PYTHONUTF8=1` but tests must not rely on it: explicitly specify `encoding="utf-8"` / `newline=""` for child processes and file reads/writes; keep JSON/machine output ASCII-safe or explicitly escape to avoid cp1252/terminal encoding causing `UnicodeEncodeError`; do not directly output raw surrogates/control characters in logs and assertions;
- **PowerShell subprocess testing**: Do not directly `subprocess.run([powershell/pwsh/cmd...])` in tests; uniformly use `tests/integration/test_scripts.py`'s `_run_powershell()` with `[Console]::OutputEncoding` / `[Console]::InputEncoding` / `$OutputEncoding = New-Object System.Text.UTF8Encoding($false)` injected before `-Command`, covering both Windows PowerShell 5.1 and pwsh 7 based on availability; setting only `PYTHONUTF8` does not affect PowerShell output decoding;
- **Python subprocess testing**: Child processes launched by `sys.executable` and reading output must uniformly add `"-X", "utf8"` (or an explicit UTF-8 environment), without relying on parent process `PYTHONUTF8`; clear `PYTHONUTF8`/`PYTHONIOENCODING` during local validation; Windows test jobs in CI run the full test suite under `PYTHONUTF8=0` to ensure `openssl` availability;
- **Windows script and log encoding**: `devtools/smoke/windows/*.ps1` must be UTF-8 with BOM; smoke test logs uniformly use a single UTF-8 no-BOM, LF-line ending write function (`[System.IO.File]::AppendAllText` + `UTF8Encoding($false)`), avoiding mixing `Add-Content` and `Tee-Object -Append`; `scripts/*.cmd` should preferably remain pure ASCII and avoid `chcp` changes to the caller's code page; if non-ASCII output is included, `chcp 65001` must be executed on a preceding line; each independent Python script entry under `devtools/` performs standard stream `reconfigure(errors="replace")`;
- **Testing conventions**: PowerShell subprocesses uniformly follow `tests/integration/test_scripts.py::_run_powershell()` with `UTF8Encoding($false)` injection to set console/pipeline encoding, covering available PowerShell 5.1 and pwsh 7; credentials and actual host information must not be written into test configurations.

---

## 3. Local Checks

After modifying test or platform-related code, run static compatibility checks (see [`development.md`](development.en.md) §2.3 for the complete quality gate command):

```bash
uv run python devtools/checks/check-windows-compat.py
```

This script has been integrated into pre-commit and CI quality jobs, capable of intercepting illegal UTF-8 `fsdecode`; unprotected symbolic link/FIFO calls; control character path concatenation; passing POSIX root path literals to local path validation functions or writing methods involving `is_absolute()`/`isabs()`; as well as tests directly calling PowerShell/cmd, Python subprocesses lacking `-X utf8`; and violations of PowerShell mixed log writing and `.cmd` encoding conventions; ultimately, Windows CI real execution remains the final arbiter.

Windows real-device acceptance steps, criteria, and known gaps can be found in [`test-plans/windows-test-plan.md`](test-plans/windows-test-plan.en.md) and [`roadmap.md`](roadmap.en.md).
