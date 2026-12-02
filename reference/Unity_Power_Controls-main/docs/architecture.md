# Architecture and security

Singularity Control Center is **work in progress (WIP)** and works only on Lenovo laptops. It has been tested only on the **Lenovo IdeaPad Gaming 3 15ACH6 (82K2)**. Compatibility with other Lenovo models is unverified; the privileged helper currently requires the exact Lenovo `82K2` identity for hardware writes.

## Modules

`app.py` owns the application lifecycle and orchestrates workers. `ui/window.py` owns adaptive navigation, content-header search and keyboard shortcuts; `ui/style.py` sizes the category list and tab content. Basic mode shows controls plus battery power and charging status; the saved Advanced mode preference restores other informational rows and pages. Search indexes visible, explicitly registered preference rows. The Overview page is removed and saved references to it fall back to Performance. Every page has a separate module under `ui/pages/`; common preferences widgets are in `ui/widgets.py`. GTK widgets stay on the GLib main thread.

`hardware/discovery.py` identifies hardware and verified capabilities; `hardware/monitor.py` reads values and records provenance. `hardware/sysfs.py` handles missing or unreadable files. Values are typed metrics with availability, unit, source and calculated/report status.

`integrations/power.py` uses PowerProfiles D-Bus APIs. `integrations/display.py` adapts KScreen and Mutter. All subprocess invocations use argument arrays, explicit timeouts, and no shell. The application invokes no NVIDIA tools, PCI configuration reads, or GPU device ioctls.

`automation.py` is an independently testable transition engine. `settings.py` supplies GSettings and the application-owned autostart entry. `diagnostics.py` provides allowlisted JSON and an in-memory log capped at 200 events.

## Concurrency and scheduling

One worker handles discovery and polling; a second worker handles controls and possible authorization prompts. Polls do not accumulate. The main thread only receives immutable telemetry results and changes existing labels/models. Expensive IO never runs in GTK signal handlers.

Advanced mode uses the visible page to determine sensor categories. Basic mode reads only battery power and charging status on the Battery page, skipping capacity, health, cycle counts and unrelated sensors; the battery monitoring preference also controls these reads. Automation can read just AC online state independently of disabled battery telemetry. Hidden/minimized windows stop polling unless monitoring or automation is explicitly enabled. No standalone user daemon is installed. Opted-in automation and modifier shortcuts use the existing application lifecycle and holds it open.

Utility keeps polling cached control state when the Fn Lock interface is present, so Fn+Esc changes appear within the thirty-second control refresh period. Fn Lock is synchronized without writing at startup or while updating widgets; manual changes use the existing action worker and force a fresh read after completion.

## Privileged boundary

The GUI runs in the ordinary desktop session. A separate root service is D-Bus activated and exposes `Unlock(interactive)`, `SetControl(control, value, interactive)`, `RestoreControl(control, interactive)`, `SetModifierOverride(enabled, interactive)`, `SetMediaFnLock(active)` and read-only `GetModifierOverride()`. Allowed keys are CPU boost, battery conservation, charging type, Fn Lock and platform profile. Fn Lock accepts only `0` or `1` at the discovered `ideapad_acpi/VPC2004:*/fn_lock` attribute.

On visible startup, the application requests `Unlock` through the action worker. Polkit checks the **unique D-Bus sender name** against the single `manage-hardware` action. Its reply has one structured output argument, unpacked as `((authorized, challenge, details),)`. The helper verifies the connection's UID before and after authorization, then stores an in-memory grant for that sender and UID. Each subsequent write or restore requires that same live connection, validates the key and value, and reuses the grant. Other connections require their own authentication. Disconnect and helper restart discard grants; they are never persisted. Noninteractive requests never request a dialog, and the initial policy denies inactive and remote callers while requiring administrator authentication for active local users.

Cancelling startup authorization leaves the app available for monitoring, with an explicit Unlock retry under Settings. Background autostart does not request authorization until the user opens a window. The GUI remains compatible with the user's Wayland session and user-owned preferences; only the narrowly scoped helper performs root operations.

The helper rediscovers the machine and requires the exact Lenovo `82K2` identity. It constructs paths from fixed known interfaces, checks each value against supported choices, resolves symlinks inside `/sys`, and verifies the read-back state. It accepts no caller path, script, ACPI method, arbitrary number or command. Charging mode requires the `ideapad_laptop` battery extension. The helper refuses direct profile writes when PowerProfiles, tuned or TLP manages the machine.

On write failure, it attempts to restore the immediately previous value and reports failure. The first original value is scoped to the calling bus connection; disconnect cleanup prevents later connections from restoring someone else's settings. Restore checks the live authorized connection and repeats interface/value validation. Original values are not persisted across service or application restarts.

The helper's isolated Python launcher imports only root-installed project files. Its systemd unit has no network sockets, capabilities or privilege escalation, hides home directories, and protects normal system files. SELinux remains enabled; no permissive policy is installed. If local SELinux policy denies an operation, the UI reports the failure instead of bypassing it.

## Modifier shortcuts

Utility includes the regular Fn Lock control and an opt-in modifier override, saved as `fn-lock-modifier-override` (default false). After visible startup Unlock succeeds, a saved opt-in reattaches to the current helper connection. Keeping the application alive preserves this owner even with the window closed. Preference reset disables the listener; Quit disconnects and restores any temporary suspension.

`helper/modifiers.py` opens modifier-capable evdev devices only after authorization and verified Fn Lock capability checks. GLib input watches process key press/release events directly, independently of UI focus and sensor polling. There is no per-key D-Bus request or Polkit prompt. The listener does not grab devices, inject events, or retain nonmodifier key codes. A two-second scan handles keyboard hotplug; `SYN_DROPPED` triggers resynchronization from active modifier keys. Multiple keyboards and overlapping Ctrl/Shift/Alt presses share one override that ends after the last release.

A reentrant writer lock serializes events and manual Fn Lock changes. The override remembers the logical On state while the physical attribute is temporarily Off; UI snapshots show the logical selection. A manual Off during a held modifier cancels restoration, while a manual On remains suspended until release. Automatic changes never enter the user's Restore history. Disabling the last owner, owner disconnect, and normal SIGTERM/SIGINT shutdown restore the temporary state. A forced kill or crash can interrupt userspace restoration. Keyboard firmware may process a nearly simultaneous modifier/function-key press before userspace has applied the temporary change; users should hold the modifier before the function key.

## Fullscreen media Fn Lock

The opt-in `auto-fn-lock` preference runs an independent one-second media worker without enabling sensor telemetry. `integrations/media.py` queries only MPRIS `PlaybackStatus`, `DesktopEntry` and `Fullscreen`. On KDE, a temporary KWin script reports the active window's fullscreen state and application identifiers to a session-bus object that accepts only KWin's unique sender. The script is unloaded on disable and normal shutdown. Player metadata, captions and URLs are never requested. Other desktops use explicit MPRIS fullscreen reporting. Playing and paused media qualify; a different active fullscreen application does not. MPRIS does not distinguish multiple browser windows.

`SetMediaFnLock(active)` is a noninteractive, authorized helper operation. `helper/media.py` tracks temporary activation by D-Bus owner under the existing writer lock and restores Off only if it enabled Fn Lock. Temporary writes share modifier logical/effective handling and never alter Restore history. Explicit control writes cancel automatic restoration, including a manual On that matches the temporary state. Disconnect and normal helper shutdown restore temporary activation; failed disconnect restoration is retried. Forced service termination or a system crash can interrupt restoration. Background startup waits for explicit administrator Unlock. The setting holds the app open independently of power rules, and remains visible while enabled even when Fn Lock is temporarily On.

## Display safety

Manual refresh selection uses a fresh compositor configuration and offers modes only at the active resolution. Mutter preserves logical positions, scaling, rotation, primary display and supported color properties, verifies before temporary application, and rejects mirrored, leased or unverified custom RGB configurations. KScreen changes only the selected output's mode.

A native confirmation dialog restores the old rate after fifteen seconds or when dismissed. Closing or quitting the GUI requests a revert. A process crash or compositor crash can interrupt any userspace revert; configure recovery modes with the compositor's own display settings if necessary. Optional automated changes use only configured, currently available panel rates.

## Deliberate boundaries

No direct ACPI execution, BIOS changes, custom fan control, graphics mux switching, GPU runtime-PM writes, charge threshold guessing or arbitrary power limits. Private Legion firmware controls are excluded. No external installation or privileged write is performed merely to validate this project.

## Local HTTP API

`api/server.py` is a Python standard-library loopback-only HTTP server, embedded in the ordinary-user GTK application. `api/backend.py` adapts the same hardware reader, validated helper calls, power/display services, preferences and automation state used by the GUI. HTTP worker threads dispatch short requests to GLib through a bounded wait; a timed-out queued request cannot execute later. Hardware, authorization and discovery work runs on the existing action/monitor workers. A serial queue tracks asynchronous jobs and keeps the app alive until each accepted operation completes. Recent jobs are bounded to 128 and pending jobs to 32; HTTP threads are bounded to 16 and request bodies to 64 KiB.

All `/v1` requests require a random Bearer token stored in an owner-only runtime directory/file. Listener restart rotates it; shutdown removes it. Token checking uses constant-time comparison. The server validates the exact Host and Origin, supplies no CORS permission, logs no HTTP headers/bodies and serves documentation without external assets or an embedded token. It accepts no arbitrary filesystem path or command. The included Python client disables proxies so environment configuration cannot send credentials to another host. The API token and Polkit are separate authorization boundaries; authenticated API users can use every function of the current app session.

GET responses use cached snapshots. Explicit telemetry jobs preserve suspended-GPU handling and request selected categories even when the UI is in Basic mode. Unsupported capabilities still report reasons. API Fn Lock changes share the app's unique system-bus connection and restore originals with GUI changes; modifier overrides call the same app lifecycle code. Preferences cannot bypass the modifier helper by changing its saved key directly.

GUI and API display selection share one pending change, app hold and 15-second GLib rollback timer. API callers receive a separate change ID and must confirm it before expiry; stale IDs cannot confirm a newer operation. A window is not required for the API timer, and closing an existing window or quitting still reverts. The public route catalog generates OpenAPI 3.1 and the browser explorer. See [API documentation](api.md) for lifecycle and client examples.
