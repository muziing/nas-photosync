# Security Policy

[简体中文](SECURITY.md) | **English**

NAS PhotoSync handles SSH private keys, `known_hosts`, NAS paths, and local photo caches. Do not paste real NAS addresses, ports, usernames, private keys, photos, ledgers, or complete logs in public issues.

## Supported Scope

Only the `master` branch and the latest release are currently maintained. The project is in the 0.x stage and does not promise security fixes or backward compatibility for older versions.

## Reporting a Security Issue

Prefer GitHub private vulnerability reporting:

<https://github.com/muziing/nas-photosync/security/advisories/new>

If that entry point is unavailable, you can send an email to:

```text
muzi2001@foxmail.com
```

Please include as much of the following as possible in the report:

- Affected version or commit;
- Reproduction steps;
- Impact scope;
- Minimal PoC or log snippets (redact sensitive data first).

Do not disclose unfixed security issues in public issues, discussions, or PRs.

## Focus Areas

- Command injection or path injection in SSH/SFTP command construction;
- Path traversal in remote photo paths, filenames, or ledger paths;
- Unsafe handling of the local cache, temporary files, outbox, or upload temporary files;
- `known_hosts` verification bypass or host-key handling errors;
- Violations of ledger append-only semantics or ledger segment verification bypass;
- Privilege escalation risks in udev/systemd installation and uninstallation scripts;
- Sensitive information leakage in logs, notifications, or error messages, such as private keys, GPS coordinates, or full photo paths;
- Security issues in Windows notifications, PowerShell invocation, or path handling.

## Out of Scope

- Issues that require an attacker to already have local root, current user privileges, or NAS administrator privileges;
- Vulnerabilities in NAS systems, OpenSSH, or third-party dependencies themselves (report those to the corresponding upstream);
- Social engineering, physical access, or users actively leaking keys;
- Platform combinations explicitly documented as “unsupported”.

## Handling

Maintainers will make a reasonable effort to confirm, evaluate, and fix issues in a timely manner; the project has no bug bounty program. After a fix is released, you may request attribution in the acknowledgements if you wish.
