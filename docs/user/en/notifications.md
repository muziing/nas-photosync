# Sound and Desktop Notifications

> Document type: Usage guide
> Status: Current
> Platforms: Linux / Windows
> Last updated: 2026-12-15

[简体中文](../notifications.md) | **English**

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
| Card ejected automatically | `NAS PhotoSync: SD card ejected` | Only after an actual eject, controlled by `notify_ejected` |
| `watch` preflight failed | `NAS PhotoSync: watch preflight failed` | OpenSSH missing or environment incomplete |
| `watch` wait timed out | `NAS PhotoSync: wait timed out` | `--timeout` expired |
| `dry-run` finished | `NAS PhotoSync: [dry-run] scan complete` | Scan only, no upload |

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
- Windows never ejects the card, so there is never an eject notification.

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

## 3. Common combinations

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

## 4. Troubleshooting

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

See [`troubleshooting.md`](troubleshooting.md) for more thorough troubleshooting.

---

**Related**: [user documentation](README.md) · [commands](commands.md) · [configuration](configuration.md) · [troubleshooting](troubleshooting.md)
