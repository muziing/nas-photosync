# External command hook design

> Document type: Functional design
> Status: Implemented
> Last updated: 2026-12-23
> Audience: Maintainers, contributors, and developers who need to integrate notifications or album scanning via scripts
>
> Related documentation:
> [`../../user/configuration.md`](../../user/configuration.en.md) (configuration fields),
> [`../../user/notifications.md`](../../user/notifications.en.md) (sounds and notifications, headless push example),
> [`project-positioning.md`](project-positioning.en.md) (album integration boundaries),
> [`audio-notification-design.md`](audio-notification-design.en.md) (desktop feedback),
> [`../roadmap.md`](../roadmap.en.md) (roadmap)

---

## 1. Goals and Background

NAS PhotoSync requires a unified external command mechanism that addresses two types of needs: headless notifications (pushing sync results to mobile phones, chat tools, or monitoring systems when no desktop session is active) and post-sync integration (triggering album scans, external scripts, or other automation after synchronization). Previous drafts used separate "notification command" and "post-sync command" fields, but these differed only in default events while sharing identical execution semantics. This design consolidates everything into a top-level `hooks.commands` list without built-in third-party service adapters.

Non-goals: No built-in ntfy, Home Assistant, Discord, or Webhook adapters; no message templates, retry queues, or persistent task queues; no passing file-by-file paths, filenames, or GPS data to scripts; no asynchronous background execution. Album application integration boundaries are detailed in [`project-positioning.md`](project-positioning.en.md): this tool only uploads raw files to NAS directories; albums discover files via external library/index and require hooks for automatic scan triggers, rather than built-in album API adapters.

---

## 2. Configuring the Model Boundary

Complete fields, default values, examples, and handling of invalid values are subject to [`../../user/configuration.md`](../../user/configuration.en.md). Rules to remember during design:

- `hooks.commands` is a list; by default, an empty list indicates it is disabled.
- Each command includes the command itself, a list of subscribed events, and an optional timeout. Commands are recommended as argv lists; string commands are split in shell style but do not pass through the shell by default.
- Prefer argv lists when pipes/redirection are not needed; lists are especially recommended on Windows. The first version does not support shell expansion, wildcards, or command substitution; write wrapper scripts for complex logic.
- Any entry with an invalid field is entirely disabled, and a WARNING is logged; invalid events do not revert to default events to prevent commands from running on unexpected user-triggered events.
- All entries are executed serially in configuration order, each with its own independent timeout.

---

## 3. Event Model

### 3.1 Sync Result Events

| event | Trigger Conditions |
|---|---|
| `success` | Synchronization completes successfully, `uploaded > 0` and without failures |
| `no_photos` | Empty card or no new photos, `uploaded == 0` and without failures |
| `partial` | Partial success: `uploaded > 0` and failures exist |
| `failure` | Non-fatal failure with no successfully uploaded content |
| `dry_run` | `sync --dry-run` / `watch --dry-run` finishes execution; `preview` does not trigger any hooks |

Evaluation Order:

1. `result.benign == true`: Does not trigger any events.
2. `dry_run == true`: The event is fixed as `dry_run`, regardless of the internal Status.
3. `SUCCESS` / `NO_PHOTOS` and `uploaded > 0`: `success`.
4. `SUCCESS` / `NO_PHOTOS` and `uploaded == 0`: `no_photos`.
5. Other statuses and `uploaded > 0`: `partial`.
6. Others: `failure`.

Additional constraints: Benign skips such as ordinary USB drives do not trigger any hooks; operation lock conflicts do not trigger hooks; `dry_run` will not be received by commands subscribed to success/failure/partial, and must be explicitly subscribed; `started` and `ejected` will not be triggered by dry-run or benign skips; see Section 3.2 for the rules.

### 3.2 Lifecycle Events

| event | Trigger Conditions | Triggering Conditions |
|---|---|---|
| `started` | After the camera card is identified and synchronization execution rights are obtained, before scanning/synchronization begins; empty cards, `sync --udev`, `watch` and `watch --loop` also trigger | dry-run, non-camera cards, mount point not found, benign skips of ordinary USB drives, operation lock conflicts, watch configuration/preflight/wait control flow failure |
| `ejected` | After the program actually successfully automatically unmounts the camera card (`SyncResult.ejected` is true) | `source.eject: never` / `--no-eject`, dry-run, unmount failure, Windows (does not auto-unmount), headless `--automount` cleanup after service exit |

- Each synchronization triggers at most one `started` and at most one `ejected`.
- The order observed by subscribers is fixed as: `started` → synchronization result event (`success` / `partial` / `failure` / `no_photos`) → `ejected` (only when actual unmounting succeeds); dry-run only triggers `dry_run`; commands subscribed to `started` / `ejected` will not receive it.
- `preview`, maintenance/diagnostic commands, benign skips of ordinary USB drives, and operation lock conflicts do not trigger any lifecycle events.
- An empty camera card will also trigger `started` after recognition, followed by a `no_photos` result event; if unloading succeeds, `ejected` is triggered.

### 3.3 watch Control Flow Events

Configuration errors for `watch` / `watch --loop`, preflight failures, and wait timeouts are grouped under `failure`; use `status` to distinguish:

| Scenario | event | status | exit_code |
|---|---|---|---:|
| Invalid watch configuration or parameters | failure | watch_config_error | 2 |
| Environment preflight failure | failure | watch_preflight_failed | 2 |
| Wait timeout | failure | watch_timeout | 3 |

If configuration loading itself fails, the hooks configuration cannot be read, so no hooks are triggered. External hooks are independent of desktop notification settings; disabling desktop notifications does not disable hooks.

---

## 4. Input Payload Contract

### 4.1 stdin JSON

When matching events, always write a UTF-8 JSON object to command stdin (ending with an LF newline; Windows does not convert to CRLF), using ASCII-safe serialization (`ensure_ascii=True`, non-ASCII fields escaped with `\uXXXX`). This ensures that hosts like Windows PowerShell 5.1 that read pipes based on OEM code pages can correctly deserialize Chinese using standard JSON parsers. Scripts must parse using `ConvertFrom-Json` / `json.load` and must not manually slice the data. stdout/stderr are decoded as UTF-8 and tolerate errors with replacement characters; hook scripts should output diagnostics in UTF-8. Field contracts:

| Field | Description |
|---|---|
| `event` | Event Name |
| `status` | Synchronization results use `SyncStatus.value`; watch control flow uses watch_config_error / watch_preflight_failed / watch_timeout; lifecycle events use `started` / `ejected` |
| `exit_code` | Process Exit Code |
| `dry_run` / `benign` | Boolean Flag |
| `uploaded` / `failed` / `verified` / `size_only` | Count |
| `verification_mode` | Current Validation Mode |
| `mount_point` / `device` | May be null |
| `detail` | English technical details, may be empty |
| `host_id` | Ledger host identifier |
| `version` | Project version |
| `time` | UTC event time |

Lifecycle events (`started` / `ejected`) follow the above complete field set and do not create a second schema: `event` and `status` are both `started` or `ejected`; `exit_code` is 0; `dry_run` / `benign` are false; `uploaded` / `failed` / `verified` / `size_only` are 0; `verification_mode` is `off`; `detail` is an empty string; `mount_point` is the actual mount point; `device` is the device name provided explicitly in the request, otherwise null; `host_id` still comes from ledger host identifier resolution and is resolved/generated only when valid hooks are configured. Environment variables are automatically generated from the same field set.

Event names and JSON keys are stable contracts, never translated, with only additions over time. They do not include per-file path, filename, GPS, or full exception stacks.

### 4.2 Environment Variables

Environment variables with prefixes are also provided: event, status, exit code, dry-run, benign, uploaded, failed, mount point, host ID, version. The command inherits the original environment variables of the parent process; boolean values are lowercase strings, numeric values are decimal strings; when there is no mount point, the mount point environment variable is an empty string.

---

## 5. Execution Semantics

- `sync` / No subcommands / `sync --udev` triggers a result event once after obtaining the synchronization result; it triggers `ejected` again upon successful actual unmounting.
- The synchronization result of `watch` / `watch --loop` is still triggered by runner, with lifecycle events identical to `sync`; control flow failures are triggered by watch processes.
- `started` is triggered before scanning after recognizing the camera card and acquiring the synchronization execution lock; the command continues to execute serially within the synchronization operation lock, with worst-case latency equal to the sum of matching command timeouts, delaying the start of scanning. Commands subscribing to `started` are advised to use shorter `timeout_sec` or fast scripts.
- Result events precede `ejected`; exceptions, timeouts, or non-zero exits in result hooks do not affect subsequent `ejected` triggering, nor do they affect synchronization results, exit codes, ledger writes, or unmounting.
- Maintenance/diagnostic commands such as `status` / `audit` / `reconcile` / `ledger` / `verify-card` / `preview` do not trigger.
- The command uses child processes for synchronous execution, bypassing the shell.
- Commands matching events are executed serially in configuration order, holding the sync operation lock during execution.
- Each command times out independently; the worst-case latency for multiple commands is the sum of their timeouts.
- Timeouts, non-zero exit codes, command not found, permission errors, or unexpected exceptions are logged only as WARNING and do not affect the sync result, exit code, or ledger writes.
- stdout/stderr are always captured and do not inherit the main process's stdout, ensuring clean machine output.
- Logs record only hook numbers, events, exit codes/timeouts/startup failures, and truncated debug output, but not full command-line arguments or complete JSON payloads, to prevent token/URL leaks.
- The first version used subprocess timeout termination to directly kill child processes, with documentation noting potential risks of orphaned descendant processes.

---

## 6. Architectural Implementation

```text
platforms/command.py       # No shell subprocess executor, stdin text, environment variables, timeouts, or captured output
        ↑
app/hooks.py               # Event classification, payload construction, scheduler, and configuration building; emit_started / emit_ejected
        ↑
sync/pipeline.py           # Define the LifecycleEventSink protocol, triggering started before scanning and marking ejected after unmounting
app/runtime.py             # build_sync_deps parses host_id and then injects the lifecycle_hooks scheduler
app/runner.py              # Sync result events, followed by ejecting triggered by result.ejected
app/watch.py               # watch encapsulates control flow events and public notifications
app/watch_loop.py          # watch --loop handles control flow events
```

`platforms/command.py` depends only on the standard library; `sync/` cannot import `app/`, so `sync/pipeline.py` depends only on the minimal `LifecycleEventSink` protocol (only `emit_started`) and `SyncDeps.lifecycle_hooks` optional injection, without directly importing `app/hooks.py`. `app/runtime.py::build_sync_deps` uses parsed `host_id` to build and inject the scheduler; `app/hooks.py`'s `HookDispatcher` provides `emit_started` / `emit_ejected`, and exports `emit_ejected_hooks` helper functions; `app/runner.py` triggers `ejected` via an independent scheduler after result events, based on internal field `SyncResult.ejected` (without adding `sync --json`). `started` hook exceptions are caught by the pipeline, while result and `ejected` hook exceptions are caught separately by the runner, both logged only as WARNING. Desktop feedback and external command hooks are mutually independent; `doctor` checks if hook configurations are valid and if commands can be found in PATH, alerting without executing.

---

## 7. Failure Handling and Safety Boundaries

| Failure points | Behavior |
|---|---|
| Invalid configuration entry | Disable the entry and log WARNING |
| Command does not exist/Permission error | Log WARNING; does not affect synchronization |
| Non-zero command exit | Log WARNING; does not affect synchronization |
| Command timeout | Log WARNING; does not affect synchronization |
| stderr output | Log DEBUG only and truncate |
| Hook scheduling exception | Outer layer catches and logs WARNING; does not affect result |

Security boundaries: Do not place tokens in command-line arguments; use wrapper scripts to read environment variables or permission-restricted configuration files; logs and machine output do not disclose full command arguments, full payloads, or external command stdout; do not pass individual file paths, filenames, or GPS data; user scripts trim notification content themselves. The complete ntfy wrapper script, configuration examples, and security notes are centrally maintained at [`../../user/notifications.md`](../../user/notifications.en.md); design documents do not retain a second copy of the script to prevent example drift.

---

## 8. Testing and Future Extensions

Automated tests cover no shell execution, stdin/env passing, non-zero exits, timeouts, and OSError; event classification, payloads, sequential execution, failure logging, watch failure events, and the trigger matrix for `started` / `ejected` lifecycle events along with post-result sequencing; default configuration values and disabled invalid entries; doctor hook checks; runner/watch exception isolation. See [`../testing.md`](../testing.en.md) for test entry points; this document does not maintain a test file inventory.

Lifecyle events `started` / `ejected` have been implemented; see Sections 3 and 5 for event sequencing, dry-run/benign skip/lock conflict exclusion, and lock delay constraints. Whether to add more control-flow events or asynchronous execution modes requires prior assessment of lock-holding times, failure isolation, and log security; currently, synchronization remains serial, and failures do not affect the main result.
