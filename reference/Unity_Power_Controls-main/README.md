# Singularity Control Center

> **Work in progress (WIP).** This app works only on Lenovo laptops and has been tested only on the **Lenovo IdeaPad Gaming 3 15ACH6 (82K2)**. Compatibility with other Lenovo models is unverified.

A native Python / GTK4 / Libadwaita hardware settings application for **Lenovo IdeaPad Gaming 3 15ACH6 (82K2)** on Fedora GNOME and KDE Plasma. Application ID: `io.github.ideapadcontrolcenter.IdeapadControlCenter`.

Testing has been performed on Fedora 44 with KDE Plasma on Wayland. Live GNOME/Mutter operation has not been tested. The hardware helper currently requires the exact Lenovo `82K2` model identity before enabling hardware writes. See [validation results](docs/validation.md) for the checks performed and remaining gaps.

The adaptive sidebar, header bars, preference groups, global search, theme selection and narrow-window navigation use native toolkit widgets. Hardware discovery and polling run in workers; suspended GPUs are skipped. No web runtime, Qt UI, GNOME Shell requirement, or LenovoLegionLinux dependency.

## Run from this directory

```bash
./run-dev
```

Dependencies on Fedora:

```bash
sudo dnf install python3 python3-gobject python3-evdev gtk4 libadwaita glib2 polkit
# KDE display integration (usually already installed):
sudo dnf install libkscreen
```

GTK 4.12+ and Libadwaita 1.5+ are required. The development launcher compiles the GSettings schema locally. The GUI must run as an ordinary user. System power profiles work through the installed Fedora service. CPU boost, Fn Lock and charging controls require the system helper from the matching RPM.

## Implemented features

- Basic mode is the default: Performance, Battery, Display, Utility, Automation and Settings show controls, plus battery power and charging status. Other informational rows and empty groups are hidden. The application opens on Performance.
- Larger sidebar categories and slightly enlarged tab content improve readability. Search sits to the left of the tab heading in the content header and is also available with Ctrl+F.
- Enable **Settings → Interface → Advanced mode** to show all hardware information, sensor readings, monitoring preferences and diagnostics, plus Graphics, Thermal, Hardware and About pages. The mode is saved between launches and search includes only visible settings. The Overview tab has been removed.
- Real DMI, sysfs, hwmon, power_supply and PCI runtime power discovery. Every unavailable reading has an explicit state; no sample telemetry is shipped.
- Power modes through the modern or legacy PowerProfiles D-Bus API, including Fedora `tuned-ppd`. A validated kernel platform-profile fallback is available only when no competing service owns the setting.
- Polkit-authorized CPU boost, battery charging mode and legacy conservation control for model 82K2. Charging uses the verified `ideapad_laptop` `charge_types` extension when available; the kernel makes Standard, Rapid Charge and Conservation mutually exclusive.
- **Utility → Keyboard → Fn Lock** switches the F1–F12 key behavior using the same `ideapad_laptop` sysfs interface as LenovoLegionLinux. It is available in Basic and Advanced modes and global search. The switch reads the current hardware state, including changes made with Fn+Esc; **Restore Fn Lock** restores the original value saved for this session. A readable interface and the updated RPM helper are required.
- **Utility → Use function keys with modifiers** optionally turns Fn Lock off while any Ctrl, Shift or Alt key is held and restores it after the last modifier is released. Hold Alt before F4 to use Alt+F4 with Fn Lock enabled. It works across apps on Wayland, keeps running with the window closed, and stops on **Quit**. The option is off by default and remembered between launches; open the app and authenticate to resume it.
- Read-only battery capacity, cycles, power, and calculated health. CPU frequency, thermal readings and passive GPU sensors where exposed.
- KScreen on Plasma and Mutter DisplayConfig on GNOME. Manual refresh changes retain resolution and scaling, with a 15-second confirmation and automatic revert. Mirrored or leased GNOME layouts and unverified custom RGB settings are explicitly rejected.
- Optional power source rules that run once per transition, respect profile holds and known service conflicts, and use supported system services. Rules are off by default. Power source rules do not automate direct firmware or sysfs controls.
- GSettings preferences, login autostart, diagnostic exports, bounded in-memory logs and preference reset.
- A token-authenticated local HTTP/JSON API exposes all monitoring, controls, preferences, utilities, automation, exports and window actions. Enable **Settings → Local API**, or run `ideapad-control-center --api`. The [API guide](docs/api.md) includes CLI, Python and curl examples; [OpenAPI 3.1](docs/openapi.json) and an interactive request explorer are served at `/openapi.json` and `/docs`.

CPU package power, NVIDIA telemetry and fan RPM may be unavailable. Private Legion EC sensors and fan controls are deliberately excluded. `d3cold_allowed` is displayed as permission, never as proof of the current D-state.

On older kernels exposing only legacy conservation, its state is readable and it can be disabled. Enabling it is unavailable when rapid-charge state cannot be verified; this avoids accidentally combining mutually exclusive charging modes. This machine's verified charging extension supports all three modes.

## Screenshots

Captured during UI validation on a Lenovo IdeaPad Gaming 3 15ACH6 (82K2), running Fedora 44 with KDE Plasma on Wayland. Advanced mode is enabled so all ten tabs are visible. These screenshots show the current WIP interface; available controls and readings depend on the hardware and system configuration.

### Performance

![Performance tab in Singularity Control Center](docs/screenshots/performance.png)

### Battery

![Battery tab in Singularity Control Center](docs/screenshots/battery.png)

### Graphics

![Graphics tab in Singularity Control Center](docs/screenshots/graphics.png)

### Thermal

![Thermal tab in Singularity Control Center](docs/screenshots/thermal.png)

### Display

![Display tab in Singularity Control Center](docs/screenshots/display.png)

### Utility

![Utility tab in Singularity Control Center](docs/screenshots/utility.png)

### Automation

![Automation tab in Singularity Control Center](docs/screenshots/automation.png)

### Hardware

![Hardware tab in Singularity Control Center](docs/screenshots/hardware.png)

### Settings

![Settings tab in Singularity Control Center](docs/screenshots/settings.png)

### About

![About tab in Singularity Control Center](docs/screenshots/about.png)

## Build and install an RPM

```bash
sudo dnf install rpm-build make python3-gobject python3-evdev gtk4 libadwaita glib2 \
  desktop-file-utils appstream systemd-rpm-macros
make check
python3 tools/build_rpm.py
sudo dnf install build/packages/ideapad-control-center-*.noarch.rpm
ideapad-control-center
```

The helper is **D-Bus activated**, not enabled at boot. RPM installation provides its systemd service, D-Bus policy and Polkit action. Launch the application normally and authenticate once in the administrator dialog at startup. Fn Lock, charging, CPU boost and supported platform-profile writes then reuse that authorization until you quit the application. The helper performs the hardware changes as root while the GTK window runs in your desktop session.

If you cancel the startup dialog, use **Settings → Administrator access → Unlock** to retry. Background autostart waits until you open the window before requesting authorization. Access is tied to this app's unique D-Bus connection and is dropped when it disconnects or the helper restarts. Source code and helper launchers are installed into root-owned system locations; the helper starts Python in isolated mode and accepts no file paths or command strings.

The RPM build tool uses a temporary native filesystem, so file permissions are preserved even when the source checkout is on NTFS. It copies the binary and source RPMs into `build/packages` and retains a full log in `build/rpm-build.log`.

To stage an installation without touching system files:

```bash
make install DESTDIR="$PWD/build/stage"
```

An application homepage has not been published, so AppStream validation downgrades only the missing-homepage warning to information. No project URL is fabricated. RPM system triggers compile installed GSettings schemas and refresh desktop/icon caches on Fedora.

## Validation

```bash
make check
# Run on a desktop session; opens and closes a validation window:
python3 tools/ui_smoke.py
# KDE fullscreen detection with a simulated media player; no hardware writes:
python3 tools/media_smoke.py
# Test display confirmation without display writes (fake writer in the test):
python3 tools/display_lifecycle_smoke.py --case timeout
python3 tools/display_lifecycle_smoke.py --case close
python3 tools/display_lifecycle_smoke.py --case quit
python3 tools/display_lifecycle_smoke.py --case keep
# Real HTTP and application integration, with fake hardware/display writes:
python3 tools/api_smoke.py
# Read-only current-machine report (never changes hardware):
python3 tools/diagnose.py --output build/hardware-report.json
```

Unit tests use an isolated filesystem for write validation, missing sensors, model checks, power rules, privacy and display configuration. The live GTK smoke test uses in-memory preferences and never changes hardware settings; it exercises Basic/Advanced mode visibility, all pages, search, light/dark styles and wide/narrow layouts and saves rendered PNGs under `build/ui-validation`.

See [hardware analysis](docs/hardware-reference.md), [architecture and security](docs/architecture.md), and [validation results](docs/validation.md). GNOME compositor operation and authorized real-device writes must be tested separately on the intended desktop; automated checks do not exercise firmware writes.

## Behavior and limitations

This is an unfinished project. Features and interfaces may change, and the existing test results apply only to the Lenovo IdeaPad Gaming 3 15ACH6 (82K2) and the documented test environment.

When Fn Lock is off, **Utility → Auto Fn Lock** can temporarily turn it on for fullscreen media and turn it off again when you leave fullscreen. The option stays visible while enabled and continues with the window closed. It requires administrator access from Settings and the updated system helper. Disabling Auto Fn Lock, resetting preferences, quitting or disconnecting from the helper restores temporary changes. An explicit Fn Lock choice takes precedence; an already enabled Fn Lock is preserved. Modifier shortcuts still temporarily suspend Fn Lock while Ctrl, Shift or Alt is held.

Fullscreen browser detection (including YouTube in browsers exposing MPRIS media controls) uses KDE Plasma's active fullscreen window and matches its application to the media player. Local players must expose MPRIS, such as VLC or an MPRIS-enabled mpv. Pausing keeps Fn Lock on until fullscreen ends. Detection normally updates within a second. On other desktops, detection requires the player's own MPRIS fullscreen report; browser fullscreen detection is unavailable there. Multiple windows belonging to the same browser cannot be distinguished by MPRIS, so background playback in that browser can match its fullscreen window. No video titles, URLs or window contents are read or stored.

Visible sensors refresh every five seconds by default, configurable from three to sixty in Advanced mode. Basic mode samples only battery power and charging status on the Battery page while keeping control state updated. Other sensor telemetry remains exclusive to Advanced mode. Profile service state is cached for fifteen seconds; charging/boost/Fn Lock state for thirty seconds; compositor state for thirty seconds. The Utility page refreshes control state when Fn Lock is available; it reads that state every visible update while modifier shortcuts are enabled. An explicit control operation forces a fresh read. Hardware interfaces can be rescanned on the Hardware page.

Monitoring pauses when minimized unless Advanced mode background monitoring or automation is enabled. Background sampling uses a thirty-second interval and skips GPU sensors. Enabling automation, Auto Fn Lock, modifier shortcuts or the local API holds the application open after the window closes; **Quit** stops it. Autostart runs quietly when any of these are enabled. Background startup waits for visible administrator authentication or explicit API Unlock before resuming keyboard automation. API clients can request fresh telemetry independently of UI mode and visibility. Power source rules can take up to thirty seconds to detect a transition with the window closed.

Startup application of saved preferences is separately opt-in. Manual choices are respected until the next AC/battery transition. Configure a source profile as **Keep current profile** if another desktop service already handles it. Active profile holds, advertised battery-aware management and detected TLP/tuned ownership prevent conflicting direct control. Undeclared scripts cannot be detected; disable overlapping rules yourself.

The helper saves originals only for the calling D-Bus connection and helper lifetime. Restore buttons use those saved originals rather than guessed defaults. Quitting the application or restarting the helper drops the saved originals; hardware settings otherwise remain as last selected. Preference reset stops modifier shortcuts and restores any temporary Fn Lock suspension; other hardware settings use their Restore buttons.

The modifier listener passively reads keyboard input in the authorized helper and retains only the pressed Ctrl/Shift/Alt keys. It never grabs devices or records typing. Temporary Fn Lock changes are restored on release, disabling the option, app disconnect, and normal helper shutdown. Firmware changes take a small amount of time: press and hold the modifier before pressing F1–F12; near-simultaneous presses can reach the keyboard before the change completes. A forced service kill or system crash can interrupt restoration.

The app reports the first present system battery and the first CPU frequency policy. Additional models, multi-battery aggregation, direct fan curves, firmware updates and arbitrary power limits are not implemented.

## License

Application source and icon: GPL-3.0-or-later. AppStream metadata: CC0-1.0. The supplied ArchWiki article remains external reference material under its own license; the project does not redistribute it.

## Relationship to other Unity projects

Singularity Control Center is a standalone Lenovo hardware settings app. [PowerGuardian](https://github.com/MukhilDharan5/Unity_Power_Guardian) is a separate Linux power-management application, and [SimpleScheduler](https://github.com/MukhilDharan5/Unity_Scheduler) can discover application-related scripts. Neither Unity pairing nor the Unity connectivity daemon is required for this app. See the [Unity hub](https://github.com/MukhilDharan5/Unity) for the wider project family.
