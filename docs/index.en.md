# NAS PhotoSync Documentation

> Document type: Documentation home
> Status: Current
> Audience: Software users and project developers
> Last updated: 2026-12-20

**Insert a camera SD card and securely sync new photos and videos to your NAS.**
The same content is never uploaded twice, and photos deleted in your NAS photo
library do not come back on the next insert.

---

## Choose your entry point

| I am a user | I am a developer |
|---|---|
| I want to install, configure, and use NAS PhotoSync, or troubleshoot a problem | I want to understand the architecture and implementation, or contribute to development, testing, and releases |
| Pick an install path by platform, look up configuration fields and commands, and follow daily-use guides | Development setup, architecture and dependency rules, design documents, testing and release process |
| **→ [User Guide](user/README.en.md)** | **→ [Developer Documentation](dev/README.en.md)** |

---

## Highlights

- **No duplicate uploads**: content is identified by SHA-256;
- **Deletions stay deleted**: an append-only ledger on the NAS records processed content, with explicit restore when needed;
- **Safe retries**: write a temporary file, verify after upload, never overwrite the target;
- **Read-only card handling**: never writes, renames, deletes, or formats the camera card;
- **Regular USB drives are skipped silently**: the NAS is contacted only for camera cards;
- **Multiple platforms**: Linux desktop, headless Linux servers (with optional
  read-only automount/unmount), Windows desktop, and Docker on NAS;
- **Multiple target backends**: SSH/SFTP, local or already-mounted directories,
  and an optional native WebDAV backend.

---

## Documentation entry points

- [Quick Start](user/quickstart.en.md): installation, interactive configuration, preflight, and your first sync;
- [User Guide](user/README.en.md): installation, configuration, commands, daily use, ledger recovery, notifications, and troubleshooting;
- [Developer Documentation](dev/README.en.md): development handbook, architecture, design documents, test plans, and release process;
- [Project overview (GitHub)](https://github.com/muziing/nas-photosync): source repository and issue tracker.
