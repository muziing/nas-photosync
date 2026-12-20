# Preparing the NAS and SSH

> Document type: Installation prerequisites
> Status: Current
> Platforms: Linux / Windows
> Last updated: 2026-12-20

This page covers NAS-side preparation for `backend: sftp` (SSH/SFTP). NAS PhotoSync
installs no Python or agent on the NAS. `backend: local` writes directly to
local or already-mounted directories; see section 2.2 of
[`configuration.en.md`](configuration.en.md) for its configuration. `backend: webdav`
requires the optional `nas-photosync[webdav]` extra and is configured in section
4.3 of the same document; neither needs SSH.

Whether you upload over SSH from a Linux desktop, headless Linux host, or Windows,
complete this page first.

---

## 1. Check the NAS-side requirements

You need:

- a NAS reachable over the network with SSH enabled;
- a working NAS user (referred to below as `YOUR_NAS_USER`);
- write permission on the photo directory for that user;
- a persistent directory for the ledger, also writable by that user;
- a stable network between the NAS and your machine, able to sustain long
  uploads.

Tool prerequisites: NAS PhotoSync installs no Python or agent on the NAS, but
the SFTP backend relies on standard NAS commands:

- normal SFTP sync needs basic commands such as `ssh`, `sftp`, `find`, `mkdir`,
  `cat`, and `mv`;
- SFTP `reconcile` / `audit --hash` need GNU `find` and `sha256sum` (optional
  `nice`, `ionice`);
- SFTP `ledger import --from-nas` / `audit --hash --adopt` additionally need
  `exiftool`.

After completing this page, follow [`quickstart.en.md`](quickstart.en.md) and run
the interactive wizard for host, username, private key, photo directory, and
ledger directory; see section 4.2 of [`configuration.en.md`](configuration.en.md)
for fields and directory conventions.

---

## 2. Prepare SSH keys

The SFTP backend only uses key authentication and never stores passwords. Ed25519
keys are recommended.

### Linux / macOS

```bash
# Skip if ~/.ssh/id_ed25519 already exists
ssh-keygen -t ed25519 -f ~/.ssh/id_ed25519

# Append the public key for the NAS user
ssh-copy-id -i ~/.ssh/id_ed25519.pub -p 22 YOUR_NAS_USER@YOUR_NAS_HOST
```

If your NAS SSH port is not 22, pass it to `ssh-copy-id` with `-p`:

```bash
ssh-copy-id -i ~/.ssh/id_ed25519.pub -p 2222 YOUR_NAS_USER@YOUR_NAS_HOST
```

### Windows PowerShell

```powershell
# Skip if the key already exists
ssh-keygen -t ed25519 -f "$env:USERPROFILE\.ssh\id_ed25519"

# Print the public key, then append it manually to ~/.ssh/authorized_keys on the NAS
Get-Content "$env:USERPROFILE\.ssh\id_ed25519.pub"
```

Or append it directly from PowerShell:

```powershell
type "$env:USERPROFILE\.ssh\id_ed25519.pub" |
  ssh -p 22 YOUR_NAS_USER@YOUR_NAS_HOST "mkdir -p ~/.ssh && cat >> ~/.ssh/authorized_keys"
```

Recommended permissions on the NAS side:

```bash
chmod 700 ~/.ssh
chmod 600 ~/.ssh/authorized_keys
```

---

## 3. Populate known_hosts

NAS PhotoSync always verifies the NAS host key and never disables
`StrictHostKeyChecking`. Setting `strict_host_key_checking: false` or
`batch_mode: false` is rejected by configuration validation; non-boolean or
empty values fall back to `true` with a warning. The first connection therefore
has to be made by hand so you can check the fingerprint and write it into
`known_hosts`.

```bash
# Default port: use the host name directly
ssh -p 22 YOUR_NAS_USER@YOUR_NAS_HOST

# The first connection prints the host fingerprint; type yes after verifying it
```

For non-default ports, `known_hosts` uses the `[host]:port` form:

```bash
ssh -p 2222 YOUR_NAS_USER@YOUR_NAS_HOST
ssh-keygen -F "[YOUR_NAS_HOST]:2222"
```

Checking the default port:

```bash
ssh-keygen -F "YOUR_NAS_HOST"
```

If the file is missing or the host key cannot be found, complete the first `ssh`
login above first, or check the host fingerprint on the NAS console and add it
manually. Do not disable host key verification just to save effort.

---

## 4. Verify connectivity

Run these on the machine that will run NAS PhotoSync:

```bash
# 1. Key-based login
ssh -p 22 -i ~/.ssh/id_ed25519 YOUR_NAS_USER@YOUR_NAS_HOST "echo ok"

# 2. Confirm the photo directory is writable
ssh -p 22 -i ~/.ssh/id_ed25519 YOUR_NAS_USER@YOUR_NAS_HOST \
  "mkdir -p /volume1/Photos && touch /volume1/Photos/.nas-photosync-write-test && rm /volume1/Photos/.nas-photosync-write-test"

# 3. Confirm the ledger directory is writable
ssh -p 22 -i ~/.ssh/id_ed25519 YOUR_NAS_USER@YOUR_NAS_HOST \
  "mkdir -p /volume1/.nas-photosync/ledger && touch /volume1/.nas-photosync/ledger/.nas-photosync-write-test && rm /volume1/.nas-photosync/ledger/.nas-photosync-write-test"
```

On Windows, replace `~` in paths with the actual path, for example:

```powershell
ssh -p 22 -i "$env:USERPROFILE\.ssh\id_ed25519" YOUR_NAS_USER@YOUR_NAS_HOST "echo ok"
```

If this step fails, do not continue with the platform installation. Fix SSH,
permissions or paths first.

---

## 5. Security notes

- Never put passwords in the configuration file; the SFTP backend does not read
  any password field (WebDAV passwords live in a separate `password_file`);
- Keep the private key readable by the current user only (usually `600` on
  Linux);
- Use a dedicated or restricted account on the NAS; do not use `root`;
- Keep `strict_host_key_checking: true` and `batch_mode: true` (explicit `false`
  is rejected and reported by `doctor` and `watch` preflight);
- Never commit `config.yaml`, private keys or files containing sensitive paths.

---

## Next steps

- Linux desktop: [`install-linux-desktop.en.md`](install-linux-desktop.en.md)
- Headless Linux: [`install-linux-headless.en.md`](install-linux-headless.en.md)
- Windows: [`install-windows.en.md`](install-windows.en.md)
- Docker on a NAS with USB: [`install-nas-docker.en.md`](install-nas-docker.en.md) (no SSH needed)

---

**Related**: [User guide](README.en.md) · [Command reference](commands.en.md) · [Configuration](configuration.en.md) · [Troubleshooting](troubleshooting.en.md)
