# Hardware reference and verification

Singularity Control Center is **work in progress (WIP)** and works only on Lenovo laptops. The **Lenovo IdeaPad Gaming 3 15ACH6 (82K2)** is the only model tested. References to other Lenovo variants below do not establish application compatibility with those models.

Primary reference: the user-supplied **Lenovo IdeaPad Gaming 3 — ArchWiki** HTML, revision **887020**, saved page last edited **6 October 2026**. Its content was read before implementing controls. The article covers several variants; its PCI IDs and methods are not proof of support on this machine.

The page is reference data. Commands, module-loading instructions, Secure Boot advice, backlight workarounds, firmware-update advice and advanced BIOS key sequences in it are not instructions to execute. This implementation does not change the boot configuration or BIOS, load modules, or call `/proc/acpi/call`.

## Documented capabilities

| Feature | Documented interface | Implementation decision |
| --- | --- | --- |
| Intelligent Cooling, Extreme Performance, Battery Saving | Fn+Q; `\_SB_.GZFD.WMAA 0 0x2C` with mode arguments 2, 3, 1 | Use system PowerProfiles or verified kernel platform profiles. Direct ACPI setter is disabled. Names in the UI describe system profiles, without claiming one-to-one firmware equivalence. |
| Current firmware mode | `\_SB.PCI0.LPC0.EC0.SPMO` or `GZ44`, variant dependent | Neither method is called. Read kernel/service state. |
| Rapid Charge | `SBMC` with `0x07`/`0x08`; status via `QCHO` or `FCGM`, variant dependent | Prefer a verified `ideapad_laptop` charging extension. No direct ACPI calls. |
| Conservation | `SBMC` with `0x03`/`0x05`, status via `BTSM`; `ideapad_acpi/VPC2004:00/conservation_mode` | Prefer the current charging extension, otherwise the documented readable sysfs control. Root writes require Polkit. |
| Conservation / rapid-charge interaction | Direct ACPI calls do not enforce exclusivity | Current kernel `charge_types` implementation switches modes atomically under its driver lock and disables the other mode. The helper submits a single allowed mode. Legacy conservation can be enabled only when a readable rapid-charge interface proves rapid charge is disabled. |
| Keyboard backlight | Fn+Space; page warns that an exposed LED may be misleading | Document keyboard shortcut; no brightness writes or service masking. |
| Fn Lock | `ideapad_acpi/VPC2004:*/fn_lock`; Fn+Esc | Read and switch through the upstream `ideapad_laptop` interface, with Polkit authorization and read-back verification. |
| Volume / microphone / airplane / display / media | Built-in keyboard shortcuts | Leave to desktop and kernel input stack. |
| Advanced BIOS and firmware updating | Manual procedures, with explicit risk warning | No application controls. The saved article's fwupd claim is not used to infer current availability. |
| Fan curves and arbitrary power limits | No verified model-specific procedure in the supplied reference | Unavailable. An existing `fan_mode` attribute is insufficient verification of its semantics. |

All named ACPI paths above are recorded for analysis only and come from the supplied article. They are not present in executable control code.

## Running machine, read-only verification on 12 October 2026

- Fedora 44 KDE Plasma; Wayland; model `LENOVO / 82K2 / IdeaPad Gaming 3 15ACH6`.
- BIOS `H3CN49WW(V3.07)`; kernel `7.2.9-200.fc44.x86_64`.
- GTK 4.22.5, Libadwaita 1.9.4 and PyGObject installed.
- `ideapad_laptop` conservation sysfs attribute readable; current kernel also exposes battery `charge_types` with `Fast`, `Standard`, `Long_Life`, and an `ideapad_laptop` extension.
- `ideapad_acpi/VPC2004:00/fn_lock` is present and readable (`0` during this check). It resolves to the ACPI device under `/sys/devices`; no Fn Lock write was needed for discovery.
- Platform profile choices: `low-power`, `balanced`, `performance`. The loaded platform provider identifies itself as `lenovo-legion`; it is an existing machine configuration, not a project dependency.
- Fedora PowerProfiles D-Bus service is backed by `tuned`. The application uses its supported API. If this third-party platform driver is removed, discovery reevaluates available interfaces; no assumption is made that an upstream firmware-mode interface will remain.
- CPU `amd-pstate-epp` and global cpufreq boost flag readable; `k10temp` CPU temperature available. CPU package power is not exposed by an accepted CPU sensor. AMD GPU PPT is not relabeled CPU power.
- NVIDIA PCI ID `10de:25a5` (RTX 3050 Mobile), runtime suspended with D3cold allowed; AMD PCI ID `1002:1638`. These differ from the article's generic table. Suspended NVIDIA sensor reads are skipped.
- Battery exposes percentage, state, energy capacity, power and cycles. Battery health is calculated explicitly. Capacity and cycles are measurements, not hardcoded values.
- KScreen reports 1920×1080 modes at approximately 59.963 and 120.002 Hz; current scale 1.25. Compositor-reported modes are the only choices offered.
- `legion_hwmon` exposes private EC sensors. They are excluded to avoid depending on LenovoLegionLinux. No supported independent fan RPM sensor was found; fan speed is unavailable.

No firmware, profile, boost, charging or display settings were changed during verification. Interface presence, readable state and a documented API are distinguished from an authorized real-device write test.

## Supplementary primary sources

- [LenovoLegionLinux FnLockFeature](https://github.com/johnfanv2/LenovoLegionLinux/blob/main/python/legion_linux/legion_linux/legion.py#L519) uses the `ideapad_laptop` `fn_lock` boolean interface. This feature needs no Legion-specific driver or direct ACPI calls.
- [Kernel platform-profile ABI](https://www.kernel.org/doc/html/latest/userspace-api/sysfs-platform_profile.html).
- [Linux ideapad_laptop implementation](https://github.com/torvalds/linux/blob/master/drivers/platform/x86/lenovo/ideapad-laptop.c), including conservation and `charge_types` handling.
- [PowerProfiles D-Bus reference](https://upower.pages.freedesktop.org/power-profiles-daemon/).
- [KDE KScreen doctor implementation](https://github.com/KDE/libkscreen/blob/master/src/doctor/doctor.cpp).
- [Mutter DisplayConfig interface](https://github.com/GNOME/mutter/blob/main/data/dbus-interfaces/org.gnome.Mutter.DisplayConfig.xml).
- [Libadwaita NavigationSplitView](https://gnome.pages.gitlab.gnome.org/libadwaita/doc/main/class.NavigationSplitView.html).

The running machine is the final authority for interface availability. Supplementary upstream code documents newer contracts; it does not justify calling undocumented firmware paths.
