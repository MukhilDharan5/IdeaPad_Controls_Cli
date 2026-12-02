# Singularity Control Center for Windows

A Windows terminal interface and separate per-user background agent for power, Lenovo firmware controls, display refresh, and optional automation. The terminal uses a shared client library to communicate with the agent over a same-user named pipe; the agent owns the hardware-control core. The Lenovo firmware operations are restricted to the supported Lenovo 82K2 model and require the appropriate Lenovo drivers. Other PCs can use the Windows features that their hardware and Windows installation expose.

## Build and run

Install the .NET 10 SDK, then from the repository root run:

```powershell
dotnet restore windows-tui/Singularity.Tui.csproj
dotnet run --project windows-tui/Singularity.Tui.csproj
```

Use a Windows terminal with a reasonably sized window. Tab and arrow keys navigate controls; Ctrl+F focuses search, and Enter opens matching settings. Settings > Interface selects Advanced mode, theme, and refresh interval. Settings > Unlock explicitly requests UAC elevation for protected operations. The elevated helper is available when installed under `Program Files\Singularity Control Center`; it accepts only the application's supported operations and checks the connecting process. The terminal and background agent normally run as the signed-in user.

Settings > Interface also controls whether the last page is remembered. It is enabled by default; an explicit `--page` takes precedence, and an Advanced page falls back to Performance when Basic mode is active.

In Advanced mode, Settings > Interface > Monitoring controls CPU-frequency, graphics, battery and thermal sampling for the dashboard. Disabled categories show their disabled state; hardware identity and control availability can still be read. Explicit diagnostic and API requests may request fresh readings independently of these dashboard preferences. GPU telemetry is currently unavailable regardless of its monitoring setting.

The same menu offers optional background monitoring, disabled by default. While it and Advanced mode are enabled, the agent samples enabled CPU, battery and thermal categories every 30 seconds, including while the terminal is closed or open. It does not sample GPU sensors. Disabling the option or Advanced mode clears the cached background sample; an already running read may finish, but its result is discarded. The shared client can read the latest background sample.

`--console` opens a line-oriented fallback that connects to the same background agent. It includes an Unlock action for protected controls; closing that fallback leaves the agent running.

Exit offers Close, which leaves the background agent running even when automation is disabled, or Quit, which stops the agent. Reopening the terminal connects to the running agent. No login startup or automation is enabled by default. Use Settings > Services to configure power-source rules, login startup, the local API, and keyboard automation.

An existing login entry for the previous terminal-hosted agent is migrated to the separate agent when the application starts. Other startup entries are left alone. Existing preference files are retained.

## Controls

The dashboard supports Windows power plans and power modes, per-plan AC and battery CPU boost, and supported Lenovo performance mode, charging mode, and Fn Lock controls. Restore returns controls changed during the current agent session to their recorded original values. Windows or firmware may reject an operation, and available controls depend on the machine and driver.

If a charging-mode change fails after a partial transition, the application attempts to restore the original mode and verifies it. If restoration cannot be confirmed, the error asks you to check the current charging mode. A change detected outside the operation is not overwritten.

The display page only offers modes at the current resolution and color depth when exactly one display path is active. Manual refresh changes must be confirmed within 15 seconds or the agent attempts to restore the original mode. It also attempts restoration when the terminal or agent closes normally. A sudden process or system crash can interrupt that restoration. Automatic refresh rules are limited to a single internal panel and validated modes.

Optional rules react to AC/battery transitions and can select a power plan and internal display refresh rate. They can optionally apply at startup and skip unsupported or unknown conditions. Optional keyboard automation temporarily adjusts Fn Lock while modifier keys are held or while a matching media session is fullscreen. The latter uses Windows media session identity and foreground-window state; applications whose identity cannot be matched are skipped.

Hardware information comes from Windows hardware and battery interfaces. Some sensors are unavailable on some devices. Battery health is calculated from reported full and design capacity; relative battery units are labeled accordingly. Diagnostic export omits serial numbers, usernames, hostnames, and display identifiers.

## Local API

The API is disabled by default. Enable it in Settings > Services > Local API. It listens only on `127.0.0.1` (default port 8765), requires a bearer token, and checks the request host and origin. Its per-user discovery file is `%LOCALAPPDATA%\SingularityControlCenter\api\discovery.json`; its token changes when the API starts. Treat the file and token as credentials. Open `http://127.0.0.1:8765/docs` for the local explorer and `/openapi.json` for the available endpoints and command schema. The explorer asks for the token locally. API commands run through the same agent and protected operations still require explicit administrator unlock.

## Packaging

Build a self-contained x64 application and MSI from the repository root:

```powershell
dotnet publish windows-tui/Singularity.Tui.csproj -c Release -r win-x64 --self-contained true -o windows-tui/publish
dotnet build windows-installer/Singularity.Installer.wixproj -c Release
```

The MSI uses WiX 5 and installs under Program Files with a Start menu shortcut. Installation requires administrator privileges. The installer does not automatically enable startup or background automation. Disable login startup in Settings before uninstalling; preferences are stored per user and retained after uninstall.
Publishing the TUI also publishes `Singularity.Agent.exe` and its runtime files into the same directory. Both executables are required.

## Tests

```powershell
dotnet run --project windows-tui-tests/Singularity.Windows.Tests.csproj
dotnet run --project windows-tests/WindowsRules.Tests.csproj
dotnet run --project windows-tui/Singularity.Tui.csproj -- --ui-smoke
```

The TUI tests exercise local API authentication, command handling, automation, and display rollback using test doubles. The UI smoke test requires a terminal at least 80 by 24; it injects keyboard events and tests search, navigation, mode visibility and compact layouts without starting the agent or changing hardware. Some local API and ACL tests can require a Windows session with permission to bind loopback and set user ACLs. These tests do not validate a particular firmware or display driver. Read-only hardware checks are available with `--battery-check` and `--display-check`.

Lenovo driver protocol code is based on Lenovo Legion Toolkit, Copyright 2024 Bartosz Cichecki and contributors, licensed under GPL-3.0. This project is GPL-3.0-or-later; see the repository license.

