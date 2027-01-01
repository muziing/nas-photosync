# Sound and Desktop Notifications

> Document type: Usage guide
> Status: Current
> Platforms: Linux / Windows
> Last updated: 2027-01-01

NAS PhotoSync reports sync results through sound and desktop notifications. Both
are auxiliary feedback: even when the audio service or notification daemon is
unavailable, the sync still completes normally and only the degradation reason is
logged. Use this page when configuring or troubleshooting sound, desktop
notifications, and external command hooks; you can skip audio and notification
setup during a first quick sync.

See section 9.2 of [`configuration.en.md`](configuration.en.md) for the
configuration fields, defaults and value ranges. Notification titles and bodies
follow the interface language (`language`, `--lang` or the environment); the
examples below use English titles.

---

## 1. Sound

### 1.1 When it plays

| Event | Behavior |
|---|---|
| All uploads succeeded | Plays the success chime |
| An upload failed or the sync errored | Plays the failure chime |
| Benign skip such as an ordinary USB drive | No sound |
| Empty card / no photos | No guaranteed success chime; rely on the notification |

### 1.2 Chime patterns

| Pattern | Tones |
|---|---|
| `rising` | 800 → 1000 → 1200 → 1500 Hz |
| `falling` | 1200 → 1000 → 800 → 600 Hz |
| `double` | Two short beeps |
| `none` | No sound |

### 1.3 Backend selection

| `feedback.sound.mode` | Linux | Windows |
|---|---|---|
| `auto` | Desktop audio when a desktop session exists, falling back to the buzzer | `winsound.Beep` |
| `desktop` | Desktop audio only; silent when unavailable | No sound |
| `buzzer` | `beep` / `/dev/console` only | `winsound.Beep` |
| `off` | Silent | Silent |

Linux desktop audio commands are tried in this order:

```text
pw-play → paplay → aplay
```

Fallbacks when there is no desktop or a command is missing:

```text
beep → /dev/console
```

### 1.4 Linux buzzer (`beep`) and system dependencies

The motherboard buzzer (PC speaker / buzzer) is a different device from desktop
speakers and headphones. NAS PhotoSync does not access the sound card or kernel
buzzer interface directly; it invokes an existing external command or console
device. You therefore need to make sure your Linux distribution provides one of
these backends before expecting sound:

| Backend | What the program uses | Capability | Requirements |
|---|---|---|---|
| `buzzer:beep` (recommended) | Runs `beep -f <Hz> -l <ms>` for each tone | Supports all `rising` / `falling` / `double` patterns | `beep` is executable in `PATH`, and the user running NAS PhotoSync can access the PC Speaker device |
| `buzzer:console` (fallback) | Writes one BEL character `\a` to `/dev/console` | Single beep only; cannot vary pitch or duration | `/dev/console` exists and is writable by the service user; console/terminal settings can also affect audibility |

The program does not install `beep`, change kernel module blacklists, or adjust
permissions for `/dev/console` or input devices; those are operating-system and
infrastructure setup steps for you. With `feedback.sound.mode` set to `auto` or
`buzzer`, the program uses the buzzer; `auto` falls back to it when there is no
desktop session, `buzzer` uses the buzzer only, and `off` is completely silent.

The udev / systemd trigger service runs as the ordinary user selected at install
time (usually the same as your login user; see
[`install-linux-headless.en.md`](install-linux-headless.en.md)), so the
**service user running NAS PhotoSync** must have the required access, not just
root.

#### 1.4.1 Check the current state

Run these commands as the user that runs NAS PhotoSync:

```bash
# Check whether beep is on PATH; no error line means it was found
command -v beep || echo "beep not found"
# Show owner and permissions of /dev/console
ls -l /dev/console
# Check whether the service user can write /dev/console (fallback path only)
test -w /dev/console && echo "/dev/console writable" || echo "/dev/console not writable"
```

Set `feedback.sound.mode` to `"buzzer"` (or `"auto"` on a desktop), then run:

```bash
# Probe config, desktop session, and beep/console availability without making sound
nasphotosync feedback-test --sound --check-only --json
```

Inspect the sound channel's `backend` and `detail`:

- `backend: "buzzer:beep"`: the `beep` command was found, but the probe only
  checks command existence and cannot guarantee that the current user can access
  the buzzer hardware; follow sections 1.4.2–1.4.3 to test it for real;
- `backend: "buzzer:console"`: `beep` was not found, but `/dev/console` is
  writable and only the single-beep fallback is available;
- `status: "unavailable"`, `detail: "no buzzer backend available"`: neither
  backend is usable; install `beep` or configure write access to `/dev/console`.

#### 1.4.2 Install `beep` (generic distribution guidance)

`beep` is a system tool provided separately by most Linux distributions; it is
not a Python dependency of NAS PhotoSync. Install it with your distribution's
package manager; the package name is normally `beep`. The examples below cover
common package managers and do not mean the program depends on one specific
distribution.

Debian / Ubuntu and other APT-based systems:

```bash
# Debian / Ubuntu: refresh the package index, then install beep (apt search beep also works)
sudo apt update
sudo apt install beep
```

Fedora / RHEL / Rocky / Alma and other RPM-based systems (older releases may use
`yum`):

```bash
# Fedora / RHEL / Rocky / Alma: install beep; older releases can use yum instead of dnf
sudo dnf install beep
```

If no package is found, make sure the repositories providing `beep` are enabled
(RPM-based systems may need an additional repository such as EPEL), or build it
from source according to the upstream project's instructions. On other
distributions, use your package manager to search for the package name `beep`.

After installing it, test as the **ordinary user that runs NAS PhotoSync** (not
root):

```bash
# Test as the actual service user: 1000 Hz for 200 ms; do not use sudo
beep -f 1000 -l 200
```

Do not run `beep` through `sudo` or install it setuid-root; newer `beep`
releases intentionally refuse to run as root, and granting access only to the
required device is the correct approach.

#### 1.4.3 Grant the service user access to the PC Speaker device

Modern `beep` drives the PC Speaker through the kernel input subsystem, usually
exposed as a node like `/dev/input/by-path/platform-pcspkr-event-spkr`. Installing
`beep` alone may not be enough:

- some distributions ship a `beep` udev rule that grants access only to the user
  currently logged in on the active local virtual console (`uaccess`); SSH
  users and background systemd services are not automatically covered;
- if it works on the local console but not over SSH or in the udev service, this
  is usually a device-permission problem.

Do not add the service user to the `input` group: that also exposes keyboards,
mice and all other input devices and is a security risk. Instead, create a
dedicated `beep` group and use a udev rule that opens only the PC Speaker device
(the following assumes a systemd/udev-based distribution):

```bash
# Create a dedicated beep group (skip if it exists); do not add the service user to input
getent group beep >/dev/null || sudo groupadd --system beep
# Replace "$USER" with the actual service user running NAS PhotoSync, e.g. alice
sudo usermod -aG beep "$USER"

# Add a udev rule granting only the PC Speaker device root:beep 0620 permissions
sudo tee /etc/udev/rules.d/90-pcspkr-beep.rules >/dev/null <<'EOF'
ACTION=="add", SUBSYSTEM=="input", ATTRS{name}=="PC Speaker", ENV{DEVNAME}!="", GROUP="beep", MODE="0620"
EOF

# Reload udev rules and trigger the input subsystem to apply permissions
sudo udevadm control --reload-rules
sudo udevadm trigger --subsystem-match=input --action=add
```

Log out and log in again (or reboot) afterwards so the group change takes
effect; if only udev rules changed, replug the device or run the `udevadm
trigger` command above. Then verify again as the service user:

```bash
# Show PC Speaker device nodes and permissions; expect root:beep 0620
ls -l /dev/input/by-path/*spkr* 2>/dev/null
# Make one beep as the service user; audible output with exit 0 means the hardware path works
beep -f 1000 -l 200
# Play the diagnostic tone through the program and print JSON
nasphotosync feedback-test --sound --json
```

If there is no `*spkr*` device or `beep` still reports a permission/device
error, check the following:

1. **The PC Speaker driver module is not loaded**: many distributions blacklist
   `pcspkr` by default (for example the Ubuntu/Debian `kmod` package sets
   `blacklist pcspkr` in `/etc/modprobe.d/blacklist.conf`). If the hardware
   really has a buzzer, first try `sudo modprobe pcspkr` to verify it only for
   the current boot; make loading persistent as described in section 1.4.4 only
   after confirming that it really drives the motherboard buzzer and that you
   want those sounds. Adding only a `/etc/modules-load.d/` file is often still
   rejected as deny-listed by kmod (check
   `journalctl -u systemd-modules-load.service`) and does not actually load the
   module at boot. Do not delete the whole blacklist file or touch `snd_pcsp`
   (a separate sound-card driver with known compatibility issues).
2. **The permission rule did not match**: `udevadm info --query=all --name=<device-path>`
   and the distribution notes under `/usr/share/doc/beep/` can help identify the
   device name and existing rules. Some distributions already create a `beep`
   group or udev rules; avoid conflicting duplicate configuration.
3. **Hardware or environment has no buzzer**: some virtual machines,
   containers, laptops or BIOS settings do not expose a PC Speaker. In that case
   the program cannot drive it through `beep`; use external command hooks (see
   section 3) or turn sound off.

#### 1.4.4 Load `pcspkr` automatically at boot (persistence)

If `sudo modprobe pcspkr` and `beep` have been verified in the current boot,
use the following approach to make the buzzer available after every reboot.

For a headless server, the recommended method is to **leave the distribution
blacklist file untouched** and add a dedicated systemd oneshot service that
explicitly loads `pcspkr` at boot:

- it does not modify the `kmod` package-managed
  `/etc/modprobe.d/blacklist.conf`, avoiding conffile conflicts or overwrites
  during system upgrades;
- it affects only the `pcspkr` module, leaves other blacklist entries alone and
  does not touch `snd_pcsp`;
- disabling or removing the service restores the system default behavior.

Create and enable the service (requires sudo):

```ini
# /etc/systemd/system/nas-photosync-pcspkr.service
# Load pcspkr at boot for beep; does not modify the distribution blacklist file
[Unit]
Description=Load PC Speaker driver for NAS PhotoSync buzzer
# Run after module loading and udev start
After=systemd-modules-load.service systemd-udevd.service
# Run only when the pcspkr platform device exists in the hardware
ConditionPathExists=/sys/bus/platform/devices/pcspkr

[Service]
# Run once and exit, keeping the successful state
Type=oneshot
# Explicitly load pcspkr; confirm the path for your distribution (usually /usr/sbin)
ExecStart=/usr/sbin/modprobe pcspkr
RemainAfterExit=yes

[Install]
# Enable when the multi-user target starts
WantedBy=multi-user.target
```

```bash
# Write the service file above (overwrites a managed file of the same name; back up first if needed)
sudo tee /etc/systemd/system/nas-photosync-pcspkr.service >/dev/null <<'EOF'
[Unit]
Description=Load PC Speaker driver for NAS PhotoSync buzzer
After=systemd-modules-load.service systemd-udevd.service
ConditionPathExists=/sys/bus/platform/devices/pcspkr

[Service]
Type=oneshot
ExecStart=/usr/sbin/modprobe pcspkr
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
EOF

# Reload systemd units and enable/start now (also starts at boot)
sudo systemctl daemon-reload
sudo systemctl enable --now nas-photosync-pcspkr.service
```

If you previously created `/etc/modules-load.d/nas-photosync-pcspkr.conf` based
on an incorrect example, it will be rejected by the blacklist and produce a
`deny-listed` message in the boot log; remove or rename that file and keep the
distribution's `blacklist.conf` unchanged.

Verify the service state, and reboot once to confirm automatic loading at boot:

```bash
# Expect enabled / active; if disabled or inactive, check systemctl status and journal
systemctl is-enabled nas-photosync-pcspkr.service
systemctl is-active nas-photosync-pcspkr.service
# Confirm the pcspkr kernel module is loaded; no output means it is not
lsmod | grep '^pcspkr'
# Confirm device permissions are root:beep 0620
ls -l /dev/input/by-path/*spkr* 2>/dev/null
# Make one beep as the service user; audible output with exit 0 passes
beep -f 1000 -l 200
# Play the diagnostic tone through the program and print JSON
nasphotosync feedback-test --sound --json
```

Repeat these checks after the reboot: `pcspkr` should still be loaded, the
device permissions should be `root:beep 0620`, and the live test should exit
with code 0. If you no longer need the buzzer, run:

```bash
# Stop and disable at boot, remove the service file, then reload systemd
sudo systemctl disable --now nas-photosync-pcspkr.service
sudo rm /etc/systemd/system/nas-photosync-pcspkr.service
sudo systemctl daemon-reload
```

The module loaded in the current boot remains active until the next reboot;
after rebooting, the distribution's default blacklist behavior is restored.

Alternatively, commenting out `blacklist pcspkr` in
`/etc/modprobe.d/blacklist.conf` also enables automatic loading at boot, but
that file is managed by a distribution package and may prompt for configuration
changes or be overwritten during upgrades. Keep a backup, change only the
`pcspkr` line, do not touch `snd_pcsp`, and verify after upgrades that the
module still loads.

#### 1.4.5 Without `beep`: using the `/dev/console` fallback

When `beep` is unavailable, the program tries writing a BEL character to
`/dev/console`. This path can only produce a single beep and cannot play the
`rising` / `falling` / `double` tone sequences. On most systems `/dev/console`
is owned by `root:tty` with owner-only write permission, so an ordinary service
user has no access; the program does not change that permission. If you really
want this fallback, grant write access only to the service user through your
distribution's udev/ACL mechanism. Do not use `chmod 666` to open it to all
users, and do not run the service as root just to make sound work. If you need
distinct success/failure tones, install `beep` instead.

#### 1.4.6 Configuration and verification

Recommended configuration for a headless server:

```yaml
feedback:
  sound:
    mode: "buzzer"               # Motherboard buzzer only; falls back to single-beep /dev/console
    success_pattern: "rising"    # Success chime; use falling / double / none
    failure_pattern: "falling"   # Failure chime
  notifications:
    mode: "off"                  # Disable desktop notifications on a headless server; auto / always also work
```

On a desktop where desktop audio should be preferred, keep
`feedback.sound.mode: "auto"`; `auto` tries the buzzer when desktop audio fails
or there is no desktop session. Then run:

```bash
# Check config and beep/console availability without making sound
nasphotosync feedback-test --sound --check-only --json
# Actually play a test tone and print the JSON result and exit code
nasphotosync feedback-test --sound --json
```

Expected `check-only` output is `"status": "ok"` and `"backend": "buzzer:beep"`;
the live test should be audible and exit with code 0. For the systemd service,
make sure `beep` is available on the service `PATH` (a standard package install
to `/usr/bin/beep` is normally included); after changing permissions, groups or
kernel modules, log out/in or reboot, then insert a card and test once.

---

## 2. Desktop notifications

### 2.1 Notification events

| Event | Title | Notes |
|---|---|---|
| Camera card detected | `NAS PhotoSync: sync started` | Controlled by `notify_started`, sent before processing |
| Upload succeeded | `NAS PhotoSync: sync complete` | Shows the upload count |
| No new photos | `NAS PhotoSync: no new photos` | Controlled by `notify_no_photos` |
| Sync failed | `NAS PhotoSync: sync failed` | Uses `critical` urgency, carries the reason and log path |
| Card ejected automatically | `NAS PhotoSync: SD card ejected` | Only after the program actually ejects via `source.eject`, controlled by `notify_ejected`; headless `--automount` cleans up after the process exits and does not send this notification |
| `watch` preflight failed | `NAS PhotoSync: watch preflight failed` | OpenSSH missing or environment incomplete |
| `watch` configuration error | `NAS PhotoSync: watch configuration error` | `config.watch_settings()` validation failed (for example invalid seconds); uses `critical` urgency and is controlled by `feedback.notifications.mode` |
| `watch` argument error | `NAS PhotoSync: watch argument error` | Invalid CLI arguments (for example `--timeout` / `--interval` / `--no-eject` combinations); uses `critical` urgency and is controlled by `feedback.notifications.mode` |
| `watch` wait timed out | `NAS PhotoSync: wait timed out` | `--timeout` expired |
| `dry-run` finished | `NAS PhotoSync: [dry-run] scan complete` | `sync/watch --dry-run` online read-only rehearsal finished; `preview` sends no notification and plays no sound |

No notification is sent for:

- benign skips such as ordinary USB drives;
- interruption with Ctrl+C;
- an unavailable notification backend or a failed send (only logged).

### 2.2 Modes

| `feedback.notifications.mode` | Behavior |
|---|---|
| `auto` | Linux: only with a desktop session; Windows: send through PowerShell |
| `always` | Force an attempt |
| `off` | Never send |

### 2.3 Platform differences

**Linux**:

- prefers `notify-send`, falling back to `gdbus`;
- without a desktop session, `auto` skips;
- failure notifications use `critical` urgency.

**Windows**:

- sends WinRT toasts through PowerShell, preferring Windows PowerShell 5.1 and
  trying `pwsh` if it is not found; under PowerShell 7 the WinRT toast types may
  be unavailable, in which case the program falls back to a balloon
  notification;
- Chinese text, multiple lines, and emoji in titles/bodies are supported
  independently of the console code page; abnormal control characters are
  cleaned safely and do not cause notifications to be lost; garbled terminal
  text does not mean the notification text is corrupted;
- if the NAS PhotoSync AUMID is not registered (for example, no Start menu
  shortcut), Windows 11 silently drops the toast and the program falls back to a
  balloon notification, which may appear as "Windows PowerShell 5.1";
- does not depend on D-Bus;
- Windows never ejects the card, so there is never an eject notification;
- headless Linux `--automount` lets the systemd service unmount after the
  program exits, so no eject notification is sent.

For fewer or no notifications, see the common combinations in section 4; see
section 9.2 of [`configuration.en.md`](configuration.en.md) for field defaults.

---

## 3. External command hooks (headless notifications)

When there is no desktop session, or when results should be pushed to a phone or
another system, use the top-level `hooks.commands` to run external commands.
Hooks are independent of sound and desktop notifications; turning desktop
notifications off does not disable hooks. Add the wrapper script as an argv-list
entry under `hooks.commands` and subscribe it to the events you need; see section
9.3 of [`configuration.en.md`](configuration.en.md) for the configuration block,
field values, validation rules and command execution semantics, and
[`../dev/design/command-hooks-design.md`](../dev/design/command-hooks-design.en.md)
for the full JSON contract.

### 3.1 Events and payload

`hooks.commands` supports the sync-result events `success`, `no_photos`,
`partial`, `failure`, the online dry-run event `dry_run`, and the lifecycle
events `started` (after a camera card is detected, before scanning starts) and
`ejected` (only after the program actually ejects the card successfully).
`started` also applies to empty cards, `sync --udev`, `watch` and
`watch --loop`; dry-run, non-camera cards, ordinary USB drive benign skips, lock
conflicts, `source.eject: never` / `--no-eject`, eject failure, Windows and
headless `--automount` cleanup after service exit do not trigger the
corresponding lifecycle events. `preview` triggers no hooks. Each matching
command receives a UTF-8 JSON object on stdin and carries `NASPHOTOSYNC_*`
environment variables; event names, JSON keys and environment variable names
are never translated, so scripts can parse them reliably. Within one sync the
hook order is `started` → sync result event → `ejected` (only when the card was
actually ejected); `started` hooks run while holding the lock, so slow scripts
delay the start of scanning. See section 9.3 of
[`configuration.en.md`](configuration.en.md) and
[`../dev/design/command-hooks-design.md`](../dev/design/command-hooks-design.en.md)
for event conditions, full payload fields, the environment variable list and
execution semantics.

### 3.2 ntfy example

Install the ntfy app on the phone and subscribe to a **long random topic** (on
the public `ntfy.sh`, the topic acts as a credential; you can also self-host
ntfy in Docker on the NAS and replace the URL).

Create a wrapper script such as `/usr/local/bin/nas-photosync-notify`:

```sh
#!/bin/sh
# Read the configured hook event and push it to ntfy; supply the topic via NTFY_TOPIC
set -eu
# Fail immediately when NTFY_TOPIC is unset; never hard-code the topic in the script
topic="${NTFY_TOPIC:?set NTFY_TOPIC}"
# Use high priority for failure events and default otherwise
level="default"
[ "$NASPHOTOSYNC_EVENT" = "failure" ] && level="high"
# Build a short body; avoid including mount points or other sensitive data
body="event=$NASPHOTOSYNC_EVENT status=$NASPHOTOSYNC_STATUS \
uploaded=$NASPHOTOSYNC_UPLOADED failed=$NASPHOTOSYNC_FAILED"
# -f fails on HTTP errors, -sS hides progress but keeps errors, -X POST sends text
curl -fsS \
  -H "Priority: $level" \
  -H "Title: NAS PhotoSync $NASPHOTOSYNC_EVENT" \
  -d "$body" \
  "https://ntfy.sh/$topic"
```

```bash
# Make sure the script is owned by the service user and executable (for example 700)
sudo chown "$USER:$(id -gn)" /usr/local/bin/nas-photosync-notify
chmod 700 /usr/local/bin/nas-photosync-notify
```

For an interactive shell test you can
`export NTFY_TOPIC='replace-with-a-long-random-topic'`; however the udev trigger
service does not inherit shell configuration, so for service use write the
variable into a protected environment file and reference it from a drop-in:

```ini
# /etc/systemd/system/nas-photosync-trigger@.service.d/10-notify-env.conf
# Let the udev trigger service read NTFY_TOPIC from the protected environment file
[Service]
EnvironmentFile=/etc/nas-photosync/notify.env
```

```bash
# Create a root-only environment directory
sudo install -d -m 700 /etc/nas-photosync
# Write the topic with mode 600; replace with your long random topic
(umask 077; printf 'NTFY_TOPIC=%s\n' 'replace-with-a-long-random-topic' | sudo tee /etc/nas-photosync/notify.env >/dev/null)
# Confirm root ownership so ordinary users cannot read the topic
sudo chown root:root /etc/nas-photosync/notify.env
# Reload systemd so the drop-in takes effect
sudo systemctl daemon-reload
```

**Do not** put tokens/topics directly in `hooks.commands[].command`, where they
would appear in process lists and logs. The script can send only what it needs;
if the external service should not see the mount path, omit
`NASPHOTOSYNC_MOUNT_POINT`.

For self-hosted ntfy, replace `https://ntfy.sh` with your own URL and configure
access tokens through environment variables or a protected config file for the
script.

Other services (Home Assistant webhooks, Discord webhooks, Bark, email, etc.)
can use the same wrapper-script pattern; NAS PhotoSync does not bundle
third-party service adapters.

---

## 4. Common combinations

### Desktop: sound and notifications, but only on success and failure

```yaml
feedback:
  sound:
    mode: "auto"              # Prefer desktop audio in a desktop session; fall back to the buzzer
  notifications:
    mode: "auto"              # Send desktop notifications when a desktop session exists
    notify_started: false     # No notification when sync starts
    notify_ejected: false     # No notification after automatic eject
    notify_no_photos: false   # No notification when there are no new photos
```

### Failure chime only

```yaml
feedback:
  sound:
    mode: "auto"              # Use whichever sound backend is available
    success_pattern: "none"   # Silent on success
    failure_pattern: "falling" # Play the descending chime on failure
```

### Headless server: buzzer only, no desktop notifications

```yaml
feedback:
  sound:
    mode: "buzzer"            # Motherboard buzzer only
  notifications:
    mode: "off"               # No desktop session; disable desktop notifications
```

### Completely silent

```yaml
feedback:
  sound:
    mode: "off"               # Completely silent
  notifications:
    mode: "off"               # No desktop notifications
```

---

## 5. Troubleshooting

When sound or notifications do nothing, start with the local diagnostic command
(no NAS access, ledger reads/writes, card scan, operation lock, or external
hooks):

```bash
# Actually test sound and desktop notifications; without a channel flag both are tested
nasphotosync feedback-test
# Check config, session, and backend availability only; no sound and no send
nasphotosync feedback-test --check-only
# Test the sound channel only with machine-readable output
nasphotosync feedback-test --sound --json
# Test the notification channel only with machine-readable output
nasphotosync feedback-test --notification --json
```

`--check-only` plays nothing, sends nothing, and generates no WAV cache; it only
probes configuration, desktop session, and command/device existence. A successful
live test or probe only means the test was handed to the selected backend (or the
backend looks available); **it does not guarantee you actually heard or saw a
notification**, especially with Windows Toast / the notification center. Always
confirm with actual sound/display and logs. Options, exit codes 0/1/2, and the
fixed JSON schema are documented in section 20 of [`commands.en.md`](commands.en.md).

### No sound

1. run `nasphotosync feedback-test --sound --check-only --json` and
   `nasphotosync feedback-test --sound --json`, then check the sound channel's
   `mode`, `status`, `backend`, and `detail` (`disabled` means `mode: off` or
   `success_pattern: none`);
2. check whether `feedback.sound.mode` is set to `"off"` or `"desktop"`;
   `desktop` mode does not fall back to the buzzer when no desktop session or
   player is available;
3. on a Linux desktop, confirm the commands exist:
   `command -v pw-play paplay aplay beep`; without a desktop or after desktop
   playback failure, follow section 1.4 to check `beep`, PC Speaker device
   permissions and the kernel module, or confirm `/dev/console` is writable by
   the service user;
4. if `feedback-test --check-only` reports `buzzer:beep` but there is no actual
   sound, run `beep -f 1000 -l 200` directly as the service user and check
   `/dev/input/by-path/*spkr*` permissions, whether `pcspkr` is loaded, and
   distribution blacklists; `--check-only` checks only command existence, not
   whether the hardware can actually beep;
5. if `printf '\a'` in an SSH terminal makes a sound, that is usually the local
   terminal program's bell, not the remote motherboard buzzer;
   `sudo echo -e '\a' > /dev/console` does not open the device as root either
   because the shell performs the redirection, so use
   `sudo sh -c "printf '\a' > /dev/console"` only for a manual console-fallback
   check;
6. if the backend is only `buzzer:console`, the program used the single-beep
   `/dev/console` fallback; install and authorize `beep` as described in section
   1.4 if you need tone sequences;
7. on Windows, use `auto` or `buzzer`; `desktop` never plays on Windows, and
   confirm `winsound` is available;
8. check the log for audio command failures or degradation messages.

### No notifications

1. run `nasphotosync feedback-test --notification` and check the notification
   channel's `mode`, `status`, `backend`, and `detail` (for example, Linux
   `auto` without a desktop session reports `unavailable` /
   `no desktop session`);
2. check whether `feedback.notifications.mode` is `"off"`;
3. on Linux, confirm the desktop notification daemon is running; test with
   `notify-send "test" "hello"`; when `notify-send` is unavailable the program
   tries `gdbus`;
4. check the per-event switches, such as `notify_started` and
   `notify_no_photos`;
5. on Windows 11 without a registered AUMID, toasts fall back to balloons
   (which may appear as PowerShell); this is known behavior, and even a
   successful `feedback-test` still needs visual confirmation on screen;
6. ordinary USB drives and Ctrl+C never send notifications; this is expected.

### External command hooks do not run

1. run `nasphotosync doctor` and check the `hooks` entry; invalid entries are
   disabled with a warning;
2. confirm the hook subscribes to the event you expect; `dry_run` must be
   subscribed explicitly, and benign skips never trigger hooks; `started` does
   not fire on dry-run, non-camera cards or lock contention, and `ejected` only
   fires after a successful eject;
3. check the log for `Hook #...` warnings (timeout, non-zero exit, missing
   command, and so on);
4. run the wrapper script manually and check permissions; make sure the command
   is on the `PATH` used by the udev/systemd service;
5. set the log level to `DEBUG` temporarily when debugging output is needed,
   but still never print tokens to stdout.

See [`troubleshooting.en.md`](troubleshooting.en.md) for other sync, NAS or card
detection issues.

---

**Related**: [User guide](README.en.md) · [Command reference](commands.en.md) · [Configuration](configuration.en.md) · [Troubleshooting](troubleshooting.en.md)
