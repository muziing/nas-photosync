# NAS PhotoSync Sound and Desktop Notification Design

> Document type: Functional design
> Status: Current
> Last updated: 2027-01-01
> Platforms: Linux desktop, headless Linux, Windows (sound and watch notifications)
> Audience: Maintainers, contributors, developers who need to understand feedback degradation chains and failure isolation
>
> Related documentation:
> [`watch-mode-design.md`](watch-mode-design.en.md) (`watch` lifecycle),
> [`card-detection-design.md`](card-detection-design.en.md) (camera card recognition and udev),
> [`command-hooks-design.md`](command-hooks-design.en.md) (external command hook),
> [`../../user/notifications.md`](../../user/notifications.en.md) (user-visible sound/notification behavior),
> [`../../user/configuration.md`](../../user/configuration.en.md) (configuration fields and default values)

---

## 1. Background and Issues

Before the overhaul, the beep-based notification pipeline was designed for headless Ubuntu servers: the motherboard speaker does not depend on an audio session, allowing beeps even without a sound card or user login. However, this approach could fail on desktop systems and typical headless machines: during testing on development machines, the beep module was blacklisted, `/dev/console` write access was denied for regular users, `beep` was not installed, and no PC Speaker device was present; although the udev service ran under the executing user, it lacked desktop session environment variables, preventing notifications from connecting to the desktop audio session. The failure branch only logged debug messages, leaving users with a "silent completion" and no clear warnings in the logs.

Design goals: By default, desktop users should receive audible success/failure prompts and see textual results; when a desktop is unavailable, there is no audio session, or the notification daemon is missing, the system should automatically degrade without altering synchronization outcomes or exit codes; retain the motherboard speaker as a final fallback for headless servers and silent desktops; configuration fields should reflect user semantics rather than implementation details.

Non-goals: No tray icons, persistent GUIs, or autostart on boot; no AUMID registration or custom app icons like Windows Toast—use system defaults and fall back to balloon notifications when unavailable; no TTS voice broadcasts; no modifications to system-level configurations such as the system beep blacklist or `/dev/console` permissions; no introduction of new Python runtime dependencies.

---

## 2. Solution Selection

| Solution | Feasibility | Conclusion |
|---|---|---|
| Modify Ubuntu beep configuration | Low: Requires unblacklisting, installing beep, and granting /dev/console access, while many machines lack a beep speaker | Retain only as a fallback, not as the primary solution |
| Desktop audio playback | High: Common desktop audio tools are available, providing instant sound | Adopt |
| Desktop system notifications | High: Freedesktop standard notifications can include text and reasons | Adopt |
| Terminal bell | Low: Common terminals have bells disabled by default, and there is no TTY under systemd | Retained only as a potential fallback; not implemented separately |
| wall broadcast | Would pollute all logged-in terminals | Not adopted |
| zenity dialog boxes | Modal blocking; unattended use would stall the process | Not adopted |
| ntfy / Webhook / Email | Introduces network dependencies and privacy configuration | Accessed via independent external command hooks; no built-in adaptation |

Ultimately adopts layered feedback: result notifications (text) use desktop notifications; instant sounds prioritize desktop audio, with buzzers as a fallback. Sounds and notifications have independent switches: you can mute sounds but keep notifications, or disable notifications while retaining sounds.

---

## 3. Configuration model boundaries

The current configuration is located at `feedback.sound` and `feedback.notifications`. The complete fields, default values, allowed values, validation fallbacks, and user examples follow [`../../user/configuration.md`](../../user/configuration.en.md); the user-visible notification text, trigger results, and toggle behaviors follow [`../../user/notifications.md`](../../user/notifications.en.md). Design semantics to remember:

- `feedback.sound.mode`: `auto` desktop-first, buzzer as fallback; `desktop` uses only desktop audio; `buzzer` uses only the buzzer; `off` completely silent. The same event will not trigger twice simultaneously.
- `feedback.sound.volume` affects only desktop audio: amplitude scaling during WAV synthesis, independent of player volume settings; the buzzer has no concept of volume and ignores this field.
- Tone modes support ascending, descending, double short tone, and silence; success/failure can be muted separately without requiring an additional enabled toggle.
- `feedback.notifications.mode`: `auto` sends only when a desktop session and notification tool are detected (Windows directly attempts PowerShell, degrades if unavailable); `always` forces attempt, logs failures only; `off` does not send.
- Notification toggles include start sync, no new photos, auto-unmount, and mount point display in body text; dwell time is an approximate value. Benign skips (e.g., regular USB drives) never trigger notifications; this is not made a configurable option to avoid pop-ups every time a USB drive is inserted due to misconfiguration.
- Historical `audio` segments have been deleted; v1 top-level `sound` / `notifications` will migrate to `feedback.*` in memory, writing back using `config migrate`. See the user configuration documentation for migration mappings.

---

## 4. Architecture and Modules

The feedback module is located at `platforms/` and depends only on `core/`, without importing `app/` or `sync/`:

```text
core/results.py: SyncResult
core/feedback.py: FeedbackTestResult / FeedbackChannelResult / Status enumeration
        ↑
platforms/
  ├─ session.py           # Desktop session detection
  ├─ sound.py             # WAV synthesis, playback command chain, buzzer fallback, detection/result-based testing
  ├─ notify.py            # Desktop notification backend, detection/result-based testing
  └─ feedback.py          # Composite facade: sound and notification, diagnostic orchestration
        ↑
sync/pipeline.py          # Instant sound
app/runner.py             # Result notification
app/watch*.py             # watch control flow notifications
app/services.py           # feedback_test service facade
cli/commands/feedback.py  # feedback-test command
```

The composite facade serves as the unified entry point for sounds and notifications: success/failure sounds are invoked by the pipeline; start sync notifications are triggered upon camera card detection, before scanning; result notifications are called once by the runner after the pipeline completes; uninstall notifications occur only after the program has been successfully uninstalled. Notifications are not redundantly sent across the pipeline's dozen failure branches. Assembly is performed by `app/runtime.py`; desktop sessions are detected only once; watch control flow notifications remain testable via injection points. The explicit diagnostic command `feedback-test` reuses the same backend build and degradation chain but returns structured status through outcome-based probing/testing methods, without altering abnormal behavior along the sync path.

### 4.1 Session Detection

Session detection prioritizes using the D-Bus session address and XDG runtime directory from the process environment; the socket pointed to by `unix:path=...` must actually exist. Udev-injected paths may become invalid after user logout, at which point environment variables are ignored to avoid falsely detecting a desktop session. If missing, check whether `/run/user/<uid>/bus` exists; if so, construct the corresponding environment variables. No reliance on `DISPLAY` (non-existent under Wayland). Detection occurs only once per process. This is key to enabling notification/sound playback even when the udev service runs with a user but lacks session environment variables; degradation still applies when the user is not logged in or the runtime directory does not exist.

### 4.2 Sound Backend

WAV synthesis uses the standard library: fixed sample rate/bit depth/mono channel; each tone features short fade-in/out to prevent clipping; amplitude scales with volume; cached to the user cache directory; filenames include parameter hashes; temporary files + atomic replacement are used. Playback command chain: Linux desktop audio tools preferred, fallback to buzzer commands/console; Windows uses the system beep API. The buzzer backend is only enabled when permitted; `desktop` mode is disabled. Playback synchronizes waiting because the udev service is a one-time task; systemd reaps residual processes within the cgroup after the main process exits, so asynchronous playback might be truncated. Individual alert durations are under 1 second, making synchronous playback cost-effective. All exceptions are logged only, never affecting the main sync flow or exit code.

### 4.3 Notification Backend

Linux prefers standard notification commands; fallback to D-Bus notification interfaces if unavailable. Command parameters use option terminators to prevent titles/bodies starting with `-` from being misinterpreted as options. Audio player parameters likewise use option terminators and pass absolute paths. Windows does not require Linux D-Bus sessions: directly uses PowerShell WinRT Toasts; fallback to WinForms bubble notifications on failure. Prioritize Windows PowerShell 5.1, then PowerShell 7; WinRT type loading in PowerShell 7 may fail, causing Toasts to fall back to bubbles, but Start Menu app enumeration and WinForms remain available, leaving exit codes unaffected. Toasts transmit encoded commands; titles/bodies are embedded in UTF-8 Base64 to avoid quotation marks and multi-line text breaking PowerShell syntax.

Windows 11 silently discards Toasts without registered AUMIDs: calls succeed but neither banners nor the Action Center appear. Therefore, confirm app presence in the Start Menu apps list before sending; trigger bubble fallback with non-zero exit on unregistered cases. Determine notification visibility based on actual screen/Action Center display, not just exit codes. Do not send sound hints to avoid double alerts from notification daemons playing again. Title/body truncation prevents oversize; no sensitive info like GPS or full photo paths is written. Notification commands exit after handing messages to the system notification center, unaffected by one-time service recycling.

Windows notification encoding and text sanitization: PowerShell scripts transmit via `-EncodedCommand` (UTF-16LE + base64), bypassing command line code pages; Toast XML and bubble title/body are separately embedded in UTF-8 base64, restored by PowerShell using `[Text.Encoding]::UTF8.GetString` to avoid console code page issues and quotation/multi-line text breaking scripts. Before sending, `_sanitize_text()` uniformly processes titles/bodies: replaces isolated surrogate pairs with U+FFFD, removes illegal C0 controls from XML 1.0 (retaining `\t`/`\n`/`\r`), DEL/C1 controls, and converts U+2028/U+2029 to newlines; `_xml_text()` escapes XML special chars and writes `\r`/`\n`/`\t` as numeric entities to ensure strict Parseability of Toast XML. Final base64 encoding still uses `errors="replace"` as a safety net.

### 4.4 Feedback Diagnostic Command

`nasphotosync feedback-test [--sound] [--notification] [--check-only] [--json]` is an explicit local diagnostic command run manually by users only; it does not connect to udev/watch/sync automation. It accesses no NAS, reads/writes no ledger, scans no cards, obtains no operation locks, or triggers external hooks. By default, it tests both sound and desktop notification channels; specifying `--sound` or `--notification` tests only the selected channel.

To avoid contaminating the sync feedback constraint that "exceptions are logged only, not propagated externally," the core result model resides in `core/feedback.py`:

- Channel statuses are fixed as `ok` / `disabled` / `unavailable` / `failed` / `not_tested`;
- `FeedbackChannelResult` records channel names (`sound` / `notifications`), `selected`, configuration `mode`, `status`, actual `backend` (such as `desktop:pw-play`, `buzzer:beep`, `buzzer:console`, `windows:winsound`, `notify-send`, `gdbus`, `windows-toast`, `windows-balloon`), and English `detail`;
- `FeedbackTestResult` combines two channels, `check_only` with top-level `status` / `exit_code`; when errors occur, channels maintain a fixed structure, `status: "error"`, `exit_code: 2`.

`platforms/sound.py` and `platforms/notify.py` add result-oriented `probe()` / `test_pattern()` / `test_notification()` paths, reusing their existing player chains, buzzer/console fallback, and Linux `notify-send`→`gdbus` and Windows Toast→bubble fallback logic; existing `play()` / `notify()` retain unchanged synchronization behavior, still only logging without affecting sync results or exit codes. `--check-only` only checks configuration, desktop session, and command/device existence, without playing, sending, or generating WAV cache; successful detection merely indicates the backend appears available, not that users will necessarily hear or see prompts. Under Windows, `--check-only` only confirms PowerShell availability, while Toast still requires a registered AUMID; actual testing may fall back to bubble notifications, so the `detail` of detection results explicitly warns of this potential downgrade.

Exit codes: `0` means no selected channel is in `unavailable`/`failed` (allowing `ok`, `disabled`, `not_tested`); `1` means at least one selected channel is in `unavailable`/`failed`; `2` means parameter errors, configuration load/validation failures, or command-level errors. `--json` uses a fixed schema (`schema_version`, `status`, `exit_code`, `check_only`, `channels`), with unselected channels still outputting as `selected: false` and `status: "not_tested"`; field names, status values, and backend identifiers are never translated, and errors also output fixed-structure JSON while stdout remains clean.

---

## 5. Runtime Behavior Boundaries

Sound selection: When the desktop session is available and playback succeeds, `auto`/`desktop` use desktop audio; if desktop audio is unavailable or playback fails, `auto` falls back to the buzzer; `buzzer` uses only the buzzer; `off` or when tone mode is none, it mutes. Without a desktop session, `auto` attempts the buzzer.

Notification triggers: start of sync, upload successful, no new photos/empty card, failure, automatic unmount, online dry-run completion, watch preflight failure/wait timeout. Specific titles, bodies, urgency levels, switch matrices, and user-visible text follow [`../../user/notifications.md`](../../user/notifications.en.md). Design constraints:

- Benign skips never trigger notifications.
- `sync --dry-run` / `watch --dry-run` belong to success-class notifications, with "dry-run" prefixes in titles; `preview` is an independent local read-only diagnostic command that does not invoke feedback, play sounds, send desktop notifications, or trigger external hooks.
- Automatic unmount notifications are sent only after the program successfully unmounts according to `source.eject`; they are not sent during `never`, dry-run, unmount failure, or automount service-side cleanup.
- Watch control-flow notifications do not add new configuration switches, being uniformly controlled by notification modes; Ctrl+C does not send notifications.

### 5.1 udev Service Environment

Trigger service templates do not inject XDG runtime directories or D-Bus session addresses: systemd system-level units' `%U` represents the service manager UID (root 0), which does not represent the running user of `User=`. Applications search for `/run/user/<uid>/bus` by current process UID during session detection; sessions can be found when users are logged in or linger is enabled, allowing sound to continue playing, but notification daemons may still be missing—such environments should be judged based on actual logs. When users are not logged in and linger is not enabled, session detection returns "no session," triggering auto-downgrade. SSH control directories revert to isolated 0700 temporary directories by UID when `XDG_RUNTIME_DIR` is missing, no longer generating `/run/user/0` permission warnings. When users are logged in, udev services can also play desktop sounds and send notifications. Synchronized playback avoids sound cutoff after a one-time service exit.

The desktop side also has a mount restriction unrelated to sound: default udev services can only synchronize cards already mounted by the system; login interfaces do not automatically mount removable media, so inserting cards when users are not logged in results in service exit via benign skip after mount-point timeout. Therefore, to use udev mode properly on the desktop, cards must be inserted after user login, or already mounted before logout; headless servers use system-level mounting methods, or employ `--automount` for services to perform read-only mounting before sync, free from login-state restrictions. Automount unmounts are completed by services after process exit, without sending unmount notifications.

---

## 6. Failures and Downgrades

| Failure points | Behavior |
|---|---|
| No desktop session | Skip desktop backend; auto continues attempting buzzer |
| Audio command missing | Fall back by chain; auto falls back to buzzer as a last resort |
| Audio playback timeout/non-zero exit | Log WARNING (only once per backend), try next backend |
| Notification command missing | Attempt D-Bus fallback; if all unavailable, silently skip and log |
| Windows PowerShell missing | Skip notification and log warning |
| Windows Toast failure | Fallback to balloon notification; if still unsuccessful, log warning |
| Notification daemon refused | Log entry, does not affect exit code |
| WAV generation failed | Records WARNING, fallback beep |
| All backend failures | Only affects prompts, does not affect sync results or exit codes |

Constraints: Feedback public methods must not throw exceptions; repeated failures within the same process are logged only once to avoid log flooding; the main sync process must not be blocked for long periods due to prompt operations; failure of notifications and sounds does not change sync results or exit codes. Linux notifications and Windows Toast have short timeouts, and bubble notifications start asynchronously.

---

## 7. Testing and Acceptance Entry Points

Automated tests cover session detection, WAV synthesis/cache/command chaining/timeout fallback, notification commands and D-Bus fallback, Windows Toast/bubble fallback and AUMID detection, text truncation, mode selection, notification suppression, no exception propagation, watch control flow notifications, configuration to disable sounds/notifications, as well as `feedback-test` detection/resultization branches, check-only with no side effects, exit codes, fixed JSON schema and error handling; tests do not rely on real sound cards, notification daemons, or buzzers, using stubs to replace command lookups, subprocesses, and session detection. Test entry points are listed in [`../testing.md`](../testing.en.md); this document does not maintain test file lists or manual acceptance matrices.

Linux desktop and udev login state, and Windows sounds and notifications have completed real-device verification; Windows regression results and BLOCKED items are listed in [`../test-plans/windows-test-plan.md`](../test-plans/windows-test-plan.en.md). Unverified gaps include dedicated hardware buzzers and Toasts with registered AUMIDs; see [`../roadmap.md`](../roadmap.en.md) for details.

---

## 8. Implemented Boundaries and Future Extensions

- Notification dwell time can only be approximately controlled on both Linux and Windows.
- Windows Toast is silently discarded by the system if AUMID is not registered, so check registration status before sending and fall back to bubbles; fallback bubbles appear in the system with a PowerShell name and lack the NAS PhotoSync icon. Do not register AUMID (requires creating a Start Menu shortcut with an app ID); the notification title itself already carries a project prefix sufficient to identify the source.
- Implemented capability boundary: the local feedback diagnostic command `nasphotosync feedback-test` (state model, exit codes, JSON schema, and `--check-only` semantics are described in Section 4.4; user usage is detailed in [`../../user/commands.md`](../../user/commands.en.md) and [`../../user/notifications.md`](../../user/notifications.en.md)). Diagnostic results only indicate that testing has been handed over to the selected backend or that the backend is available; they cannot guarantee that users will actually see or hear prompts, especially Windows Toast/Notification Center; on-site troubleshooting must still rely on screen/sound and logs. If more channels are added or backends audited in the future, JSON fields should remain append-only, and status values should stay stable without translation.
- Remote/headless scenarios access push services via independent external command hooks `hooks.commands`; see [`command-hooks-design.md`](command-hooks-design.en.md); no built-in service adapters are provided, nor is configuration shared with desktop notification switches.
