# Sound and Desktop Notifications

> Document type: Usage guide
> Status: Current
> Platforms: Linux / Windows
> Last updated: 2026-12-18

NAS PhotoSync reports sync results through sound and desktop notifications. Both
are auxiliary feedback: even when the audio service or notification daemon is
unavailable, the sync still completes normally and only the degradation reason is
logged.

See [`configuration.md`](configuration.md) for the configuration fields.

---

## 1. Sound

Default configuration:

```yaml
feedback:
  sound:
    mode: "auto"
    volume: 0.8
    success_pattern: "rising"
    failure_pattern: "falling"
```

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

To keep only the failure chime:

```yaml
feedback:
  sound:
    success_pattern: "none"
    failure_pattern: "falling"
```

---

## 2. Desktop notifications

Default configuration:

```yaml
feedback:
  notifications:
    mode: "auto"
    timeout_sec: 6
    notify_no_photos: true
    notify_started: true
    notify_ejected: true
    show_mount_point: true
```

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

Notification titles and bodies follow the interface language (`language`,
`--lang` or the environment), so English users see the English strings above.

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

- sends WinRT toasts through PowerShell;
- if the NAS PhotoSync AUMID is not registered (for example, no Start menu
  shortcut), Windows 11 silently drops the toast and the program falls back to a
  balloon notification, which may appear as "Windows PowerShell 5.1";
- does not depend on D-Bus;
- Windows never ejects the card, so there is never an eject notification;
- headless Linux `--automount` lets the systemd service unmount after the
  program exits, so no eject notification is sent.

### 2.4 Fewer notifications

To skip the started and ejected notifications on every insert:

```yaml
feedback:
  notifications:
    notify_started: false
    notify_ejected: false
```

To disable notifications completely:

```yaml
feedback:
  notifications:
    mode: "off"
```

---

## 3. External command hooks (headless notifications)

When there is no desktop session, or when results should be pushed to a phone or
another system, use the top-level `hooks.commands` to run external commands.
Hooks are independent of sound and desktop notifications; turning desktop
notifications off does not disable hooks.

See section 9.3 of [`configuration.md`](configuration.md) and
[`../dev/design/command-hooks-design.md`](../dev/design/command-hooks-design.md)
for full configuration and the JSON contract.

### 3.1 Events and payload

| Event | Meaning |
|---|---|
| `success` | Sync completed with uploads and no failures |
| `no_photos` | Empty card or no new photos |
| `partial` | Partial success: some files uploaded, some failed |
| `failure` | Non-benign failure; also `watch` config errors, preflight failures and wait timeouts |
| `dry_run` | `--dry-run` finished (must be subscribed explicitly); `preview` triggers no hooks |

Benign skips such as ordinary USB drives and lock contention never trigger
hooks. Event names, JSON keys and environment variable names are never
translated, so scripts can parse them reliably.

Each matching command receives a UTF-8 JSON object on stdin and environment
variables `NASPHOTOSYNC_EVENT`, `NASPHOTOSYNC_STATUS`, `NASPHOTOSYNC_EXIT_CODE`,
`NASPHOTOSYNC_DRY_RUN`, `NASPHOTOSYNC_BENIGN`, `NASPHOTOSYNC_UPLOADED`,
`NASPHOTOSYNC_FAILED`, `NASPHOTOSYNC_MOUNT_POINT`, `NASPHOTOSYNC_HOST_ID` and
`NASPHOTOSYNC_VERSION`. The JSON also contains `verified`, `size_only`,
`verification_mode`, `device`, `detail`, `host_id`, `version` and `time`; it
never contains per-file paths, filenames or GPS.

### 3.2 Configuration

```yaml
hooks:
  commands:
    - command: ["/usr/local/bin/nas-photosync-notify"]
      events: ["failure", "partial"]
      timeout_sec: 10
```

- argv lists are recommended; string commands are split with `shlex.split`;
- no shell is used by default; write a wrapper script when pipes or redirection
  are needed;
- an entry with any invalid field is disabled as a whole with a warning;
- commands run serially in configuration order; timeouts, non-zero exits and
  missing commands only log a warning and never change the sync result or exit
  code;
- command stdout/stderr are captured and never pollute `sync --json`.

### 3.3 ntfy example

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
chmod 700 /usr/local/bin/nas-photosync-notify
export NTFY_TOPIC='replace-with-a-long-random-topic'
```

Put `NTFY_TOPIC` in the runtime environment (for example a systemd environment
file or shell profile); **do not** put it directly in
`hooks.commands[].command`, where it would appear in process lists and logs.
The script can send only what it needs; if the external service should not see
the mount path, omit `NASPHOTOSYNC_MOUNT_POINT`.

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
    success_pattern: "rising"
    failure_pattern: "falling"
  notifications:
    mode: "auto"
    notify_started: false
    notify_ejected: false
    notify_no_photos: false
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

### No sound

1. check whether `feedback.sound.mode` is set to `"off"` or `"desktop"`;
2. on a Linux desktop, confirm the commands exist:
   `command -v pw-play paplay aplay beep`;
3. confirm a desktop session exists, or that `/dev/console` is writable;
4. on Windows, use `auto` or `buzzer`; `desktop` never plays on Windows.

### No notifications

1. check whether `feedback.notifications.mode` is `"off"`;
2. on Linux, confirm the desktop notification daemon is running; test with
   `notify-send "test" "hello"`;
3. check the per-event switches, such as `notify_started` and
   `notify_no_photos`;
4. on Windows 11 without a registered AUMID, toasts fall back to balloons; this
   is known behavior;
5. ordinary USB drives and Ctrl+C never send notifications; this is expected.

### External command hooks do not run

1. run `nasphotosync doctor` and check the `hooks` entry; invalid entries are
   disabled with a warning;
2. confirm the hook subscribes to the event you expect; `dry_run` must be
   subscribed explicitly, and benign skips never trigger hooks;
3. check the log for `Hook #...` warnings (timeout, non-zero exit, missing
   command, and so on);
4. run the wrapper script manually and check permissions; make sure the command
   is on the `PATH` used by the udev/systemd service;
5. set the log level to `DEBUG` temporarily when debugging output is needed,
   but still never print tokens to stdout.

See [`troubleshooting.md`](troubleshooting.md) for more thorough troubleshooting.

---

**Related**: [user documentation](README.md) · [commands](commands.md) · [configuration](configuration.md) · [troubleshooting](troubleshooting.md)
