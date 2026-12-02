# IdeaPad Controls

Run `./ideapad-controls` in a terminal. The TUI uses the terminal's default foreground and background. Use the arrow keys and Enter to select a setting, Esc to go back, and q to quit. The TUI reuses the Linux backend from Singularity Control Center in `reference/` and requires Python 3 with PyGObject.

At launch, the TUI requests administrator access through the desktop Polkit prompt. The helper keeps that authorization for the TUI's connection until it closes. If you cancel the prompt, you can keep using the TUI and press u to retry. Battery mode and Fn Lock writes use the Polkit helper for the Lenovo IdeaPad Gaming 3 15ACH6 (82K2). Smart Fn Lock watches Ctrl, Shift, and Alt while the TUI runs. If needed, hold the modifier before pressing the function key so the helper has time to apply the change.

**Power Profiles Daemon** shows and sets the system service's active profile over D-Bus, including on systems using `tuned-ppd`. **Lenovo GameZone power mode (firmware)** reads the active Fn+Q mode on the 82K2 through ACPI and verifies changes against that same firmware reading. The row shows **(driver)** when the direct reading is unavailable and offers the choices reported by the `lenovo-wmi-gamezone` kernel driver. The system service can still change the firmware mode as part of its power policy. [ArchWiki system performance modes](https://arch-wiki.sarpegilmez.net/en/Lenovo_IdeaPad_Gaming_3.html#System_Performance_Mode)

The helper from the GUI RPM supports battery mode and Fn Lock. The standalone helper supports GameZone driver changes from release 2 and direct firmware access from release 3. To build it on Fedora, install `rpm-build` and `systemd-rpm-macros`, run `./packaging/build-helper-rpm`, and install the resulting RPM under `build/rpm/RPMS/` with `sudo dnf install <rpm-path>`. The helper-only and GUI RPMs share helper files and conflict. The helper activates on demand.

For the direct firmware row, install the `acpi_call` module for the running kernel and load it with `sudo modprobe acpi_call`. To build it from upstream on Fedora, install `gcc`, `make`, `git`, and the matching `kernel-devel`, then run the following in a directory where you can build the module. [acpi_call source](https://github.com/nix-community/acpi_call/tree/v1.2.2)

```bash
git clone --depth 1 --branch v1.2.2 https://github.com/nix-community/acpi_call.git
make -C acpi_call
sudo make -C acpi_call install
sudo modprobe acpi_call
```

**Telemetry** turns off both the battery and NVIDIA monitoring and saves the preference in `$XDG_CONFIG_HOME/ideapad-controls/telemetry` (defaulting to `~/.config`). Enable **Track battery power** to see live watts and charging status directly on that row. Tracking resets when telemetry is turned off or the TUI exits. Battery power and GPU state refresh at most every five seconds. The GPU panel shows the cached PCI power state (such as D0 or D3cold) and runtime status. The RTX 3050 driver does not expose a passive reading for P-state or GPU wattage. Querying the driver for those readings could wake the GPU or delay suspension.

Run `python3 -m unittest discover -s tests` for the terminal tests.
