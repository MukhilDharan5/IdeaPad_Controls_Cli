# Validation results

Singularity Control Center is **work in progress (WIP)** and works only on Lenovo laptops. All real-machine testing documented here is limited to the **Lenovo IdeaPad Gaming 3 15ACH6 (82K2)**. Other Lenovo models have not been tested, and compatibility is unverified. Passing automated checks does not establish complete hardware or firmware validation.

Performed on **12 October 2026** on the user's Fedora 44 KDE Plasma Wayland laptop, Lenovo IdeaPad Gaming 3 15ACH6 / 82K2. The panel is running at 125% scaling. Hardware and display checks were read-only.

## Executed checks

| Check | Result |
| --- | --- |
| `make check` | Passed: 115 unittest cases, including real loopback HTTP and private D-Bus integration tests; Python compilation, strict GSettings compilation, desktop-entry validation, AppStream validation |
| Local API transport | Passed: private token discovery, authentication, Host/Origin checks, JSON/body limits, duplicate fields, hidden raw errors, proxy-free client, public documentation without tokens and shutdown cleanup |
| API adapters and jobs | Passed: all read endpoints, control/restore routing, explicit telemetry, unsupported controls, preference schema and range checks, modifier reset, authorization failure, job serialization/retention/limits and OpenAPI/source consistency |
| API application integration | Passed: actual GLib bridge and local HTTP, Python and CLI clients, all control families with fake writes, single authorization grant, window navigation/close, diagnostics, reset, real 15-second headless display timeout and explicit confirm/revert |
| Native launch on current Wayland desktop | Passed |
| Live GTK rendering of all ten pages | Passed; 22 rendered captures across Basic/Advanced modes |
| Basic/Advanced mode and removed Overview tab | Passed: Basic default, toggle binding, informational row/page visibility, empty groups, fallback from hidden pages and migration of saved Overview preference |
| Global search and search result activation | Passed, including mode filtering, hidden readings, actionable charging controls and empty results |
| Fn Lock UI with fake writes | Passed: Basic mode/search visibility, hardware state synchronization without writes, both toggle directions, pending operation, denied operation, restore routing, unavailable interface and missing helper |
| Modifier shortcuts | Passed: all six Ctrl/Shift/Alt keys, overlapping modifiers, repeat filtering, nonmodifier filtering, multiple keyboards and owners, startup with a modifier held, manual Fn Lock changes, restore history, keyboard removal/hotplug, SYN_DROPPED resynchronization, failed writes, failed-restoration retry and unavailable keyboards/models. Fake keyboards and temporary sysfs only. |
| Modifier shortcuts UI | Passed: Utility in Basic/Advanced modes and search, default off, pending/denied toggle, saved startup opt-in, preference reset, background app lifetime, logical Fn state and stale status protection. Fake helper only. |
| Fn Lock backend | Passed: binary state discovery, model validation, periodic/forced state refresh, Polkit action, allowlisted values, symlink containment, read-back failure rollback and per-connection restore |
| Administrator session over private D-Bus | Passed: actual nested Polkit reply, Unlock followed by multiple controls/restore with one authorization, denied second connection, independent grants, modifier enable/status reply signatures, temporary Fn suppression, forbidden operation and restoration on disconnect. Fake Polkit and temporary sysfs only. Restricted environments skip this test when private sockets are denied; the desktop run executed it successfully. |
| Installed keyboard helper | Passed: production root helper opened real keyboard inputs and enabled/reported/disabled modifier shortcuts through the same authorized app connection. Original Fn Lock state and the default-off preference were preserved. Physical Alt+F4 timing remains untested. |
| Administrator session UI | Passed: exactly one startup authorization request, pending state, successful access state, no repeat request after success, cancellation and manual Unlock retry. Authorization was simulated. |
| Light/dark appearance | Passed with actual StyleManager changes and rendered captures |
| Wide window 1020×760 and narrow window 440×760 | Passed; narrow NavigationSplitView collapsed and back navigation rendered |
| Current desktop fractional scaling | Rendered in the actual KDE session configured at 125%; Fn Lock wide/light and narrow/dark captures inspected with no clipped content. GTK emitted transient GtkStack minimum-width warnings during page transitions; all assertions passed with no tracebacks. |
| Hidden-window monitoring and independent power-source sampling | Passed live assertions; Basic mode skips hidden sensors and automation samples AC state independently |
| Display confirmation with a fake writer | Passed: Keep, actual 15-second timeout, close during pending apply, and quit during pending apply |
| Polkit boundary tests | Passed: authorization denial, sender identity, silent requests, disconnected sender, rejected operations and protected restore |
| Writer boundary tests on temporary filesystem | Passed: allowlists, exact model, symlink containment, service conflicts, read-back failure rollback, charging mode restore and per-connection originals |
| Suspended NVIDIA monitoring | Skips hwmon reads in tests; current machine reports suspended before/after live monitoring |
| Diagnostic privacy | Passed allowlist tests; real report excludes serials, account names and network data |
| Installation staging | Passed, including executable mode 0755 on a native temporary filesystem |
| Systemd unit syntax and dependencies | Passed `systemd-analyze verify` with only ExecStart redirected to the staged helper; service was not started |
| RPM build | Passed `rpmbuild -ba` including `%check`; binary and source RPM generated |
| Installed update and restart | Passed: upgraded the installed RPM from `0.1.0-4.fc44` to `0.1.0-5.fc44`, verified the installed Utility page and modifier helper methods, and gracefully restarted the application. Installation used the desktop's Polkit authentication. |
| Installed API update | Passed: upgraded to `0.1.0-6.fc44`, enabled the loopback API on port 8765, verified all read endpoints, a fresh telemetry job (25 metrics), the installed CLI, private token discovery, unauthenticated 401 response and public docs/OpenAPI. Reopened the normal application. No hardware settings were written. |
| Application rename | Passed: built and installed `0.1.0-7.fc44`, updated the launcher and existing login entry, and gracefully reopened the visible app. The running API reports Singularity Control Center. Build checks passed with 9 socket-dependent tests skipped in the sandbox; live GTK validation passed, and the renamed sidebar and About page were visually inspected. |
| Browser API documentation | Passed: route catalog rendered and the request explorer returned the expected structured 401 when no token was entered. |
| Metadata XML | Schema, AppStream, Polkit and D-Bus configuration parsed successfully |

AppStream has an informational missing-homepage notice because the project does not have a published homepage. The validator overrides only that tag's severity; the desktop metadata and schema validation pass. Source files live on NTFS, so RPM staging is done on a native temporary filesystem to ensure correct file permissions.

## Artifacts

- `build/packages/ideapad-control-center-0.1.0-7.fc44.noarch.rpm`
- `build/packages/ideapad-control-center-0.1.0-7.fc44.src.rpm`
- `build/ideapad-control-center-0.1.0.tar.gz`
- `build/rpm-build.log`
- `build/hardware-report.json`
- `build/ui-validation/*.png`
- `build/fn-lock-ui-validation.log`
- `build/admin-session-ui-validation.log`
- `build/utility-check.log`
- `build/utility-ui-validation.log`
- `build/installed-utility-validation.log`
- `build/utility-install.log`
- `build/api-check.log`
- `build/api-integration.log`
- `build/api-ui-validation.log`
- `build/api-display-close.log`
- `build/api-install.log`
- `build/installed-api-validation.log`
- `build/rename-build.log`
- `build/rename-ui-validation.log`
- `build/rename-install.log`
- `build/rename-app.log`
- `docs/api.md` and `docs/openapi.json`

## Not executed

- Privileged Fn Lock, charging, CPU boost and firmware/platform profile writes on the real laptop, including physical modifier/function-key chord timing.
- Real display mode changes or hardware-control authorization followed by a real hardware write. The installation authorization was performed; UI authorization behavior was verified with a fake service.
- Live GNOME / Mutter operation, X11, additional laptop models, or another physical scaling configuration.
- SELinux authorization of installed helper writes. Existing SELinux policy is not disabled or modified.
- Fan control, private Legion EC polling or direct ACPI methods; these are deliberately excluded.

Unit tests and fake-writer lifecycle tests validate software behavior, not real-device firmware behavior. The installed helper must be authorized separately for a user-selected change. In Advanced mode, unavailable fan RPM and CPU package power are shown explicitly, and suspended NVIDIA readings remain unavailable without waking the device.
