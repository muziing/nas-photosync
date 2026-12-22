# Sound and Desktop Notifications

> Document type: Usage guide
> Status: Current
> Platforms: Linux / Windows
> Last updated: 2026-12-22

NAS PhotoSync reports sync results through sound and desktop notifications. Both
are auxiliary feedback: even when the audio service or notification daemon is
unavailable, the sync still completes normally and only the degradation reason is
logged.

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
[`../dev/design/command-hooks-design.md`](../dev/design/command-hooks-design.md)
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
[`../dev/design/command-hooks-design.md`](../dev/design/command-hooks-design.md)
for event conditions, full payload fields, the environment variable list and
execution semantics.

### 3.2 ntfy example

Install the ntfy app on the phone and subscribe to a **long random topic** (on
the public `ntfy.sh`, the topic acts as a credential; you can also self-host
ntfy in Docker on the NAS and replace the URL).

Create a wrapper script such as `/usr/local/bin/nas-photosync-notify`:

```sh
#!/bin/sh
set -eu
topic="${NTFY_TOPIC:?set NTFY_TOPIC}"
level="default"
[ "$NASPHOTOSYNC_EVENT" = "failure" ] && level="high"
body="event=$NASPHOTOSYNC_EVENT status=$NASPHOTOSYNC_STATUS \
uploaded=$NASPHOTOSYNC_UPLOADED failed=$NASPHOTOSYNC_FAILED"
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
[Service]
EnvironmentFile=/etc/nas-photosync/notify.env
```

```bash
sudo install -d -m 700 /etc/nas-photosync
(umask 077; printf 'NTFY_TOPIC=%s\n' 'replace-with-a-long-random-topic' | sudo tee /etc/nas-photosync/notify.env >/dev/null)
sudo chown root:root /etc/nas-photosync/notify.env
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
    mode: "auto"
  notifications:
    mode: "auto"
    notify_started: false
    notify_ejected: false
    notify_no_photos: false
```

### Failure chime only

```yaml
feedback:
  sound:
    mode: "auto"
    success_pattern: "none"
    failure_pattern: "falling"
```

### Headless server: buzzer only, no desktop notifications

```yaml
feedback:
  sound:
    mode: "buzzer"
  notifications:
    mode: "off"
```

### Completely silent

```yaml
feedback:
  sound:
    mode: "off"
  notifications:
    mode: "off"
```

---

## 5. Troubleshooting

When sound or notifications do nothing, start with the local diagnostic command
(no NAS access, ledger reads/writes, card scan, operation lock, or external
hooks):

```bash
nasphotosync feedback-test                # live test of sound and desktop notifications
nasphotosync feedback-test --check-only   # check config, session, and backend availability only
nasphotosync feedback-test --sound --json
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

1. run `nasphotosync feedback-test --sound` and check the sound channel's
   `mode`, `status`, `backend`, and `detail` (`disabled` means `mode: off` or
   `success_pattern: none`);
2. check whether `feedback.sound.mode` is set to `"off"` or `"desktop"`;
   `desktop` mode does not fall back to the buzzer when no desktop session or
   player is available;
3. on a Linux desktop, confirm the commands exist:
   `command -v pw-play paplay aplay beep`; without a desktop or after desktop
   playback failure, confirm `beep` is usable or `/dev/console` is writable;
4. on Windows, use `auto` or `buzzer`; `desktop` never plays on Windows, and
   confirm `winsound` is available;
5. check the log for audio command failures or degradation messages.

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
