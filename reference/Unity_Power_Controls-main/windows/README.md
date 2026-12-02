# Singularity for Windows (early work in progress)

This is a WPF work in progress, not a replacement for the Linux application. It displays Windows battery status, selects a Windows power plan, and offers Lenovo performance, charging, and Fn Lock controls on the 82K2. Optional power-source rules can switch Windows power plans when AC power changes while the window is open. Rules default to off and do not apply a plan at startup. The app does not yet implement display settings, the local API, background automation, or the rest of the Linux application's features. Firmware writes require separate live-device testing.

Build with the .NET 8 SDK on Windows: `dotnet build windows/Singularity.Windows.csproj`. Run with `dotnet run --project windows/Singularity.Windows.csproj`.

Run the power-source rule checks with `dotnet run --project windows-tests/WindowsRules.Tests.csproj`. These checks do not exercise Windows power-plan changes or Lenovo firmware.

The intended hardware is Lenovo IdeaPad Gaming 3 15ACH6 (82K2). The Lenovo energy driver protocol and transition logic are based on [Lenovo Legion Toolkit](https://github.com/BartoszCichecki/LenovoLegionToolkit), Copyright © 2024 Bartosz Cichecki and contributors, licensed under GPL-3.0. This project is GPL-3.0-or-later; see the repository LICENSE.
