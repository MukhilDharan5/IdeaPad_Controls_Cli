using System.Net;
using System.Net.Http.Headers;
using System.Net.Sockets;
using System.Text;
using System.Text.Json;
using System.Security.AccessControl;
using System.Security.Principal;
using System.IO.Pipes;
using Singularity.Client;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Buffers.Binary;

if (args.Length == 2 && args[0] == "--lifecycle-fixture" && Guid.TryParseExact(args[1], "N", out _))
{
    string instance = args[1];
    var fixtureDisplay = new FakeDisplay();
    var fixtureKeyboard = new FakeFnLock { State = true };
    var fixturePreferences = new FakePreferences();
    var fixtureControls = new ControlService(fixtureKeyboard, new DisplayControl(fixtureDisplay), fixturePreferences);
    await fixtureControls.UpdateModifierAsync(true, true);
    await PowerAutomation.RunAsync(new PowerAutomation.RunOptions($@"Local\SingularityFixtureMutex-{instance}",
        $@"Local\SingularityFixtureStop-{instance}", "SingularityFixturePipe-" + instance, fixtureControls, fixturePreferences.Load));
    if (fixtureDisplay.Frequency != 120) throw new Exception("Shutdown did not revert the pending display change.");
    if (!fixtureKeyboard.State) throw new Exception("Shutdown did not restore temporary Fn Lock suspension.");
    return;
}

await TestProcessLifecycleAsync();
await TestTypedClientReadsAsync();
await TestPerformanceModeSafetyAsync();
await TestHelperPipeIdentityAsync();
await TestBackgroundMonitoringAsync();
var driver = new FakeEnergyDriver { Charge = Singularity.Windows.LenovoEnergy.ChargeMode.Rapid };
await Singularity.Windows.LenovoEnergy.SetChargeModeAsync(Singularity.Windows.LenovoEnergy.ChargeMode.Conservation, () => Task.CompletedTask, driver.Send, _ => Task.CompletedTask);
Check(driver.Commands.SequenceEqual(new uint[] { 8, 3 }) && driver.Charge == Singularity.Windows.LenovoEnergy.ChargeMode.Conservation,
    "Rapid to conservation must disable rapid charge before enabling conservation.");
driver.Commands.Clear();
await Singularity.Windows.LenovoEnergy.SetChargeModeAsync(Singularity.Windows.LenovoEnergy.ChargeMode.Rapid, () => Task.CompletedTask, driver.Send, _ => Task.CompletedTask);
Check(driver.Commands.SequenceEqual(new uint[] { 5, 7 }) && driver.Charge == Singularity.Windows.LenovoEnergy.ChargeMode.Rapid,
    "Conservation to rapid must disable conservation before enabling rapid charge.");
driver.Commands.Clear();
await Singularity.Windows.LenovoEnergy.SetChargeModeAsync(Singularity.Windows.LenovoEnergy.ChargeMode.Rapid, () => Task.CompletedTask, driver.Send, _ => Task.CompletedTask);
Check(driver.Commands.Count == 0, "Selecting the current charging mode must not write the driver.");
var interruptedCharge = new FakeEnergyDriver { Charge = Singularity.Windows.LenovoEnergy.ChargeMode.Rapid };
interruptedCharge.FailCommands.Add(3);
try
{
    await Singularity.Windows.LenovoEnergy.SetChargeModeAsync(Singularity.Windows.LenovoEnergy.ChargeMode.Conservation, () => Task.CompletedTask, interruptedCharge.Send, _ => Task.CompletedTask);
    throw new Exception("A failed charging transition was accepted.");
}
catch (InvalidOperationException ex) when (ex.Message == "Simulated driver failure.") { }
Check(interruptedCharge.Charge == Singularity.Windows.LenovoEnergy.ChargeMode.Rapid && interruptedCharge.Commands.SequenceEqual(new uint[] { 8, 3, 7 }),
    "A failed two-step charging transition must restore its original mode.");
var failedRestore = new FakeEnergyDriver { Charge = Singularity.Windows.LenovoEnergy.ChargeMode.Rapid };
failedRestore.FailCommands.UnionWith([3u, 7u]);
try
{
    await Singularity.Windows.LenovoEnergy.SetChargeModeAsync(Singularity.Windows.LenovoEnergy.ChargeMode.Conservation, () => Task.CompletedTask, failedRestore.Send, _ => Task.CompletedTask);
    throw new Exception("A failed charging restoration was ignored.");
}
catch (InvalidOperationException ex) when (ex.Message.Contains("could not be restored", StringComparison.Ordinal)) { }
var externalCharge = new FakeEnergyDriver { Charge = Singularity.Windows.LenovoEnergy.ChargeMode.Normal, ChargeOnFailure = Singularity.Windows.LenovoEnergy.ChargeMode.Rapid };
externalCharge.FailCommands.Add(3);
try
{
    await Singularity.Windows.LenovoEnergy.SetChargeModeAsync(Singularity.Windows.LenovoEnergy.ChargeMode.Conservation, () => Task.CompletedTask, externalCharge.Send, _ => Task.CompletedTask);
    throw new Exception("An external charging change was ignored.");
}
catch (InvalidOperationException ex) when (ex.Message.Contains("could not be restored", StringComparison.Ordinal)) { }
Check(externalCharge.Charge == Singularity.Windows.LenovoEnergy.ChargeMode.Rapid && externalCharge.Commands.SequenceEqual(new uint[] { 3 }),
    "A failed operation must not overwrite an unrelated external charging change.");
try
{
    await Singularity.Windows.LenovoEnergy.SetFnLockAsync(true, () => throw new InvalidOperationException("model rejected"), driver.Send, _ => Task.CompletedTask);
    throw new Exception("An unsupported model was accepted.");
}
catch (InvalidOperationException ex) when (ex.Message == "model rejected") { }
Check(driver.Commands.Count == 0, "A rejected model must never receive a driver write.");
driver.IgnoreWrites = true;
try
{
    await Singularity.Windows.LenovoEnergy.SetFnLockAsync(true, () => Task.CompletedTask, driver.Send, _ => Task.CompletedTask);
    throw new Exception("Unconfirmed Fn Lock was accepted.");
}
catch (InvalidOperationException ex) when (ex.Message.Contains("not confirmed", StringComparison.Ordinal)) { }

var keyboard = new FakeFnLock { State = true };
await using (var lockedHelper = new PrivilegedHelper())
{
    var lockedFn = new LenovoFnLock(lockedHelper);
    try { await lockedFn.SetAsync(true); throw new Exception("A locked helper accepted an Fn Lock write."); }
    catch (InvalidOperationException ex) when (ex.Message.Contains("Unlock", StringComparison.Ordinal)) { }
}
var lockedControls = new ControlService(keyboard);
var lockedRealControls = new ControlService();
try { await lockedRealControls.ToggleFnLockAsync(); throw new Exception("A locked helper accepted a toggle."); }
catch (InvalidOperationException ex) when (ex.Message.Contains("Unlock", StringComparison.Ordinal)) { }
try { await lockedControls.SetChargeAsync(Singularity.Windows.LenovoEnergy.ChargeMode.Normal); throw new Exception("A locked helper accepted a charging write."); }
catch (InvalidOperationException ex) when (ex.Message.Contains("Unlock", StringComparison.Ordinal)) { }
try { await lockedControls.SetModeAsync(1); throw new Exception("A locked helper accepted a performance mode write."); }
catch (InvalidOperationException ex) when (ex.Message.Contains("Unlock", StringComparison.Ordinal)) { }
Check(!Navigation.Search("thermal", false).Any(), "Basic search must hide Advanced pages.");
Check(Navigation.Search("thermal", true).Any(page => page.Name == "Thermal"), "Advanced search must include Advanced pages.");
Check(Navigation.SearchControls("rapid charge", false).Any(item => item.Id == "charge"), "Search must match multiple control terms.");
Check(!Navigation.SearchControls("gpu", false).Any(item => item.Id == "graphics"), "Basic search must hide advanced controls.");
Check(Navigation.SearchControls("gpu", true).Any(item => item.Id == "graphics"), "Advanced search must include graphics details.");
Check(Navigation.SearchControls("cooling", true).Any(item => item.Id == "cooling") && !Navigation.SearchControls("cooling", false).Any(item => item.Id == "cooling"), "Cooling controls must follow Advanced visibility.");
Check(!Navigation.SearchControls("", true).Any(), "Empty control searches must not produce all controls.");
Check(Navigation.ResolveInitialPage(null, true, "battery", false) == "Battery", "Remembered pages must restore with canonical names.");
Check(Navigation.ResolveInitialPage("Display", true, "Battery", false) == "Display", "An explicit page must override the remembered page.");
Check(Navigation.ResolveInitialPage(null, false, "Battery", false) == "Performance", "Disabled page remembering must open Performance.");
Check(Navigation.ResolveInitialPage(null, true, "Thermal", false) == "Performance" && Navigation.ResolveInitialPage(null, true, "Thermal", true) == "Thermal", "Hidden Advanced pages must safely fall back in Basic mode.");
var displayCapability = new AgentDisplayState(new("Panel", 1920, 1080, 120, [60, 120], true, true), null, null);
var supportedLenovo = new Singularity.Windows.LenovoHardware.Snapshot("82K2", 1, 2);
var lockedCapabilities = CapabilityDiscovery.Evaluate("82K2", false, true, true, supportedLenovo, displayCapability);
Check(lockedCapabilities.Single(item => item.Id == "fn") is { Readable: true, Writable: false } && lockedCapabilities.Single(item => item.Id == "display").Writable,
    "A locked Lenovo control must remain readable without being advertised as writable.");
var unlockedCapabilities = CapabilityDiscovery.Evaluate("82K2", true, true, false, supportedLenovo, displayCapability);
Check(unlockedCapabilities.Single(item => item.Id == "fn").Writable && !unlockedCapabilities.Single(item => item.Id == "charge").Writable,
    "Unlock must not make an unreadable driver writable.");
var wrongModelCapabilities = CapabilityDiscovery.Evaluate("other", true, true, true, supportedLenovo, displayCapability);
Check(wrongModelCapabilities.Where(item => item.Id != "display").All(item => !item.Writable), "Unverified models must not advertise Lenovo writes.");
var pendingDisplay = displayCapability with { Pending = new AgentDisplayChange(Guid.NewGuid(), 60, DateTimeOffset.UtcNow) };
Check(!CapabilityDiscovery.Evaluate("82K2", true, true, true, supportedLenovo, pendingDisplay).Single(item => item.Id == "display").Writable,
    "A display with a pending change must not advertise another change.");
var refreshCoordinator = new RefreshCoordinator();
Check(refreshCoordinator.TryBegin(true), "The first refresh must start.");
Check(!refreshCoordinator.TryBegin(false), "A timer tick must not start a concurrent refresh.");
Check(!refreshCoordinator.Complete(), "Timer ticks alone must not queue another refresh.");
Check(refreshCoordinator.TryBegin(true), "A completed refresh must allow another refresh.");
Check(!refreshCoordinator.TryBegin(true) && !refreshCoordinator.TryBegin(true), "Concurrent user requests must be coalesced.");
Check(refreshCoordinator.Complete(), "A user request during refresh must trigger a follow-up.");
Check(refreshCoordinator.TryBegin(true) && !refreshCoordinator.Complete(), "The queued refresh must not repeat indefinitely.");
string installDirectory = Path.Combine(Path.GetTempPath(), "Singularity install");
string oldStartup = $"\"{Path.Combine(installDirectory, "Singularity.Tui.exe")}\" --agent";
string newStartup = $"\"{Path.Combine(installDirectory, "Singularity.Agent.exe")}\" --agent";
Check(PowerAutomation.MigrateLoginCommand(oldStartup, installDirectory) == newStartup, "A legacy startup entry must migrate to the background executable.");
Check(PowerAutomation.MigrateLoginCommand("unrelated command", installDirectory) is null, "Migration must not overwrite unrelated startup entries.");
var defaultSettings = new PowerAutomation.Settings();
Check(!defaultSettings.Enabled && !defaultSettings.ApplyStartup && !defaultSettings.ModifierOverride && !defaultSettings.AutoFnLock && !defaultSettings.ApiEnabled && !defaultSettings.BackgroundMonitoring,
    "Automation and the API must be disabled by default.");
var legacySettings = JsonSerializer.Deserialize<PowerAutomation.Settings>("{\"Enabled\":true,\"AdvancedMode\":true}")!;
Check(legacySettings.Enabled && legacySettings.AdvancedMode && !legacySettings.ModifierOverride && !legacySettings.AutoFnLock && legacySettings.RefreshSeconds == 5 && legacySettings.RememberPage && legacySettings.LastPage == "Performance" && legacySettings.MonitorCpu && legacySettings.MonitorGpu && legacySettings.MonitorBattery && legacySettings.MonitorThermal,
    "Missing fields in older preference files must retain safe defaults.");
var testPlan = Guid.NewGuid();
var partialPower = await AgentConnection.ReadPowerStateAsync(
    () => throw new InvalidOperationException("simulated unavailable plans"), () => Task.FromResult(testPlan),
    () => Guid.Empty, () => Guid.Empty);
Check(partialPower.Plans.Length == 0 && partialPower.PlansError is not null && partialPower.ActivePlan == testPlan && partialPower.ConfiguredMode?.Name == "Balanced",
    "Power state must preserve available values when plan discovery fails.");
var report = await HardwareInformation.ReadReportAsync(
    () => Task.FromResult(new HardwareInformation.SystemHardware("Lenovo", "82K2", "test BIOS", "test CPU", 2400, ["test GPU"], [42.5])),
    () => new BatteryInformation.Reading(60000, 48000, 100, false, -12000));
Check(report.Model == "82K2" && report.Battery is { HealthPercent: 80, PowerWatts: -12 } && report.Graphics.SequenceEqual(["test GPU"]),
    "Hardware report must preserve device values, capacity health and signed power.");
string graphicsSummary = Dashboard.FormatGraphics(report);
string thermalSummary = Dashboard.FormatThermal(report);
Check(graphicsSummary.Contains("test GPU", StringComparison.Ordinal) && graphicsSummary.Contains("GPU temperature, power and activity: unavailable", StringComparison.Ordinal),
    "Graphics details must distinguish a detected device from unavailable telemetry.");
Check(thermalSummary.Contains("ACPI thermal zone:", StringComparison.Ordinal) && thermalSummary.Contains("sensor location unknown", StringComparison.Ordinal) && thermalSummary.Contains("Fan speed: unavailable", StringComparison.Ordinal),
    "Thermal details must not mislabel an ACPI zone or invent fan readings.");
var partialReport = await HardwareInformation.ReadReportAsync(() => throw new InvalidOperationException("simulated failure"), () => null);
Check(partialReport.SystemError is not null && partialReport.BatteryError is not null && partialReport.Graphics.Length == 0,
    "Unavailable hardware inputs must be reported without inventing values.");
var relativeReport = await HardwareInformation.ReadReportAsync(
    () => Task.FromResult(new HardwareInformation.SystemHardware(null, null, null, null, null, [], [])),
    () => new BatteryInformation.Reading(100, 80, null, true, 10));
Check(relativeReport.Battery is { HealthPercent: 80, PowerWatts: null, Relative: true }, "Relative battery units must not be reported as watts.");
var skippedReport = await HardwareInformation.ReadReportAsync(
    () => Task.FromResult(new HardwareInformation.SystemHardware("Lenovo", "82K2", null, "CPU", 2400, ["GPU"], [42.5])),
    () => throw new Exception("Disabled battery monitoring sampled the battery."),
    includeCpuSensors: false, includeGpuSensors: false, includeBattery: false, includeThermalSensors: false);
Check(skippedReport.CpuFrequencyMhz is null && skippedReport.CpuFrequencyError == "CPU monitoring disabled" && skippedReport.ThermalZonesC.Length == 0 &&
    skippedReport.ThermalError == "Thermal monitoring disabled" && skippedReport.Battery is null && skippedReport.BatteryError == "Battery monitoring disabled" && !skippedReport.GpuMonitoringEnabled,
    "Disabled categories must not expose sampled values or call the battery reader.");
using (var uiCancellation = new CancellationTokenSource())
{
    string uiPipe = "SingularityUi-Test-" + Guid.NewGuid().ToString("N");
    var uiServer = UiEndpoint.ServeAsync((request, _) => Task.FromResult(new UiEndpoint.Response(true, Page: request.Page)), uiCancellation.Token, uiPipe);
    var uiResponse = await UiEndpoint.TrySendAsync(new UiEndpoint.Request("navigate", "Battery"), TimeSpan.FromSeconds(5), uiPipe);
    Check(uiResponse is { Success: true, Page: "Battery" }, "UI requests must reach the same-user terminal endpoint.");
    uiCancellation.Cancel();
    await uiServer;
}
using (var uiCancellation = new CancellationTokenSource())
{
    string uiPipe = "SingularityTerminal-Test-" + Guid.NewGuid().ToString("N");
    var terminalServer = TerminalUiEndpoint.ServeAsync((request, _) => Task.FromResult(new TerminalUiEndpoint.Response(true, Page: request.Page)), uiCancellation.Token, uiPipe);
    var uiResponse = await UiEndpoint.TrySendAsync(new UiEndpoint.Request("navigate", "Battery"), TimeSpan.FromSeconds(5), uiPipe);
    Check(uiResponse is { Success: true, Page: "Battery" }, "The agent must interoperate with the independent terminal endpoint.");
    uiCancellation.Cancel();
    await terminalServer;
}
var acPlan = Guid.NewGuid();
var batteryPlan = Guid.NewGuid();
var rules = new PowerAutomation.Settings(Enabled: true, AcPlan: acPlan, BatteryPlan: batteryPlan, AcRefresh: 120, BatteryRefresh: 60);
Check(!PowerRuleEvaluator.Evaluate(null, 1, rules).Triggered, "Rules must not apply at startup by default.");
var startup = PowerRuleEvaluator.Evaluate(null, 1, rules with { ApplyStartup = true });
Check(startup.Triggered && startup.Plan == acPlan && startup.Refresh == 120, "Startup rules must use the current source when enabled.");
var transition = PowerRuleEvaluator.Evaluate(1, 0, rules);
Check(transition.Triggered && transition.Plan == batteryPlan && transition.Refresh == 60, "A battery transition must select battery settings.");
Check(!PowerRuleEvaluator.Evaluate(0, 0, rules).Triggered, "An unchanged source must not repeat a rule.");
var unknown = PowerRuleEvaluator.Evaluate(1, 255, rules);
Check(!unknown.Triggered && unknown.Source == 1, "Unknown power must preserve the previous source.");
var controls = new ControlService(keyboard);
using (var agentCancellation = new CancellationTokenSource())
{
    string agentPipe = "SingularityAgent-Test-" + Guid.NewGuid().ToString("N");
    var agentServer = AgentConnection.ServeAsync(controls, agentCancellation.Token, agentPipe);
    await AgentConnection.PingAsync(agentPipe);
    await AgentConnection.PingAsync(agentPipe);
    var client = new AgentClient(agentPipe);
    using var clientTimeout = new CancellationTokenSource(TimeSpan.FromSeconds(90));
    var snapshot = await client.ReadSnapshotAsync(clientTimeout.Token);
    Check(snapshot.FnLock == true, "The client-neutral snapshot must report the shared control state.");
    Check(!(await client.ReadBackgroundTelemetryAsync(clientTimeout.Token)).Enabled, "Background monitoring must be unavailable when no monitor is attached.");
    using (var capabilityTimeout = new CancellationTokenSource(TimeSpan.FromSeconds(45)))
    {
        var capabilities = await client.ReadCapabilitiesAsync(capabilityTimeout.Token);
        Check(capabilities.Select(item => item.Id).Order().SequenceEqual(new[] { "charge", "display", "fn", "mode" }) && capabilities.All(item => !string.IsNullOrWhiteSpace(item.Reason)),
            "The agent must return all capabilities with explanations even when hardware interfaces are unavailable.");
    }
    var batteryMetric = await client.ReadBatteryPowerAsync(clientTimeout.Token);
    Check(batteryMetric.Unit == "W" && !string.IsNullOrEmpty(batteryMetric.Source) && (batteryMetric.Value is not null || !string.IsNullOrEmpty(batteryMetric.UnavailableReason)),
        "A battery metric must include units, provenance and an explicit unavailable state.");
    var powerState = await client.ReadPowerStateAsync(clientTimeout.Token);
    Check(powerState.Plans is not null && (powerState.ActivePlan is not null || powerState.ActivePlanError is not null),
        "The shared power state must return an active plan or an explicit error.");
    using (var hardwareTimeout = new CancellationTokenSource(TimeSpan.FromSeconds(25)))
    {
        var hardware = await client.ReadHardwareAsync(hardwareTimeout.Token);
        Check(hardware.Graphics is not null && hardware.ThermalZonesC is not null && (hardware.Battery is not null || hardware.BatteryError is not null),
            "The shared hardware report must include explicit battery availability and initialized collections.");
        string reportJson = JsonSerializer.Serialize(hardware);
        Check(!reportJson.Contains("SerialNumber", StringComparison.OrdinalIgnoreCase) && !reportJson.Contains("DeviceId", StringComparison.OrdinalIgnoreCase),
            "The hardware report must not expose serial or device identifiers.");
        var skipped = await client.ReadHardwareAsync(hardwareTimeout.Token, false, false, false, false);
        Check(skipped.CpuFrequencyMhz is null && skipped.ThermalZonesC.Length == 0 && skipped.Battery is null && !skipped.GpuMonitoringEnabled,
            "The hardware request must propagate selected sensor categories across the pipe.");
    }
    using (var telemetryTimeout = new CancellationTokenSource(TimeSpan.FromSeconds(30)))
    {
        var telemetry = await client.ReadTelemetryAsync(telemetryTimeout.Token);
        Check(telemetry.Timestamp <= DateTimeOffset.UtcNow && telemetry.CpuFrequency.Unit == "MHz" && telemetry.ThermalZone.Unit == "C" &&
            (telemetry.CpuFrequency.Value is not null || !string.IsNullOrEmpty(telemetry.CpuFrequency.UnavailableReason)) &&
            telemetry.Gpu.Value is null && !string.IsNullOrEmpty(telemetry.Gpu.UnavailableReason),
            "Telemetry must include provenance and explicit unavailable states without fabricated GPU readings.");
    }
    await client.SendAsync(new AgentCommand("fn", Enabled: false), clientTimeout.Token);
    Check(!(await client.ReadSnapshotAsync(clientTimeout.Token)).FnLock!.Value, "A client-neutral command must update the shared state.");
    await client.SendAsync(new AgentCommand("fn", Enabled: true), clientTimeout.Token);
    await using (var updates = client.WatchSnapshotsAsync(TimeSpan.FromMilliseconds(250), clientTimeout.Token).GetAsyncEnumerator())
    {
        Check(await updates.MoveNextAsync() && updates.Current.FnLock == true, "State watch must report the initial snapshot.");
        await client.SendAsync(new AgentCommand("fn", Enabled: false), clientTimeout.Token);
        Check(await updates.MoveNextAsync() && updates.Current.FnLock == false, "State watch must report a changed snapshot.");
        await client.SendAsync(new AgentCommand("fn", Enabled: true), clientTimeout.Token);
    }
    try { await client.SendAsync(new AgentCommand("ping", Version: 2), clientTimeout.Token); throw new Exception("Unsupported protocol version was accepted."); }
    catch (InvalidOperationException ex) when (ex.Message.Contains("version", StringComparison.OrdinalIgnoreCase)) { }
    using var stalledClient = new NamedPipeClientStream(".", agentPipe, PipeDirection.InOut, PipeOptions.Asynchronous | PipeOptions.CurrentUserOnly);
    await stalledClient.ConnectAsync(5000);
    await AgentConnection.PingAsync(agentPipe);
    agentCancellation.Cancel();
    await agentServer;
}
await controls.UpdateModifierAsync(true, true);
Check(!keyboard.State, "Holding a modifier must temporarily disable Fn Lock.");
await controls.UpdateModifierAsync(false, true);
Check(keyboard.State, "Releasing the modifier must restore Fn Lock.");
await controls.UpdateModifierAsync(true, true);
await controls.ToggleFnLockAsync();
await controls.UpdateModifierAsync(false, true);
Check(!keyboard.State, "An explicit choice must take precedence over automatic restoration.");
await controls.RestoreAsync();
Check(keyboard.State, "Restore must recover the original logical Fn Lock state.");
keyboard.FailAfterWrite = true;
try { await controls.UpdateModifierAsync(true, true); throw new Exception("A simulated failure was ignored."); }
catch (InvalidOperationException) { }
await controls.UpdateModifierAsync(false, true);
Check(keyboard.State, "A partial automatic write must still be restored on release.");
var mediaKeyboard = new FakeFnLock();
var mediaControls = new ControlService(mediaKeyboard);
await mediaControls.UpdateMediaAsync(true, true);
Check(mediaKeyboard.State, "Fullscreen media must enable Fn Lock when it was off.");
await mediaControls.UpdateMediaAsync(false, true);
Check(!mediaKeyboard.State, "Ending fullscreen media must restore the original Fn Lock state.");
mediaKeyboard.State = true;
await mediaControls.UpdateMediaAsync(true, true);
await mediaControls.UpdateMediaAsync(false, true);
Check(mediaKeyboard.State, "Fullscreen media must preserve an already enabled Fn Lock.");
mediaKeyboard.State = false;
await mediaControls.UpdateMediaAsync(true, true);
await mediaControls.SetFnLockAsync(false);
await mediaControls.UpdateMediaAsync(true, true);
Check(!mediaKeyboard.State, "An explicit Fn Lock choice must take precedence during fullscreen media.");
await mediaControls.UpdateMediaAsync(false, true);
await mediaControls.UpdateMediaAsync(true, true);
await mediaControls.UpdateModifierAsync(true, true);
Check(!mediaKeyboard.State, "Modifiers must suspend automatic Fn Lock.");
await mediaControls.UpdateMediaAsync(false, true);
await mediaControls.UpdateModifierAsync(false, true);
Check(!mediaKeyboard.State, "Ending media while a modifier is held must restore the original state.");
var resetKeyboard = new FakeFnLock();
var resetPreferences = new FakePreferences { Settings = new PowerAutomation.Settings(ApiEnabled: true, ApiPort: 9876, ModifierOverride: true, AutoFnLock: true, AdvancedMode: true), Login = true };
var resetControls = new ControlService(resetKeyboard, preferences: resetPreferences);
await resetControls.UpdateMediaAsync(true, true);
await resetControls.UpdateModifierAsync(true, true);
await resetControls.ResetPreferencesAsync();
Check(!resetKeyboard.State && !resetPreferences.Login, "Reset must restore temporary keyboard changes and disable login startup.");
Check(resetPreferences.Settings.ApiEnabled && resetPreferences.Settings.ApiPort == 9876 && !resetPreferences.Settings.ModifierOverride && !resetPreferences.Settings.AutoFnLock && !resetPreferences.Settings.AdvancedMode, "Reset must preserve API access and restore other defaults.");
var display = new FakeDisplay();
await using (var displayControl = new DisplayControl(display, TimeSpan.FromMilliseconds(150)))
{
    await displayControl.ApplyAsync(60);
    Check(display.Frequency == 60 && display.SavedFrequency == 120, "A display change must be temporary until confirmed.");
    await Task.Delay(300);
    Check(display.Frequency == 120, "An unconfirmed display change must be reverted.");
    var keep = await displayControl.ApplyAsync(60);
    await displayControl.ConfirmAsync(keep.Id);
    Check(display.Frequency == 60 && display.SavedFrequency == 60, "Confirmation must persist the new refresh rate.");
    var external = await displayControl.ApplyAsync(120);
    display.Frequency = 90;
    try { await displayControl.RevertAsync(external.Id); throw new Exception("An external display change was overwritten."); }
    catch (InvalidOperationException) { }
    Check(display.Frequency == 90, "An external display change must be preserved.");
}
var automaticDisplay = new FakeDisplay();
await using (var automatic = new DisplayControl(automaticDisplay))
{
    await automatic.ApplyAutomaticAsync(60);
    Check(automaticDisplay.Frequency == 60 && automaticDisplay.SavedFrequency == 60, "An automatic refresh rule must persist its selected mode.");
}
using (var displayCancellation = new CancellationTokenSource())
{
    string displayPipe = "SingularityDisplay-Test-" + Guid.NewGuid().ToString("N");
    var backend = new FakeDisplay();
    var fakePreferences = new FakePreferences { Login = true, Settings = new PowerAutomation.Settings(Enabled: true, AcPlan: acPlan, BatteryPlan: batteryPlan, ApplyStartup: true, AdvancedMode: true) };
    await using var displayControl = new DisplayControl(backend);
    var server = AgentConnection.ServeAsync(new ControlService(new FakeFnLock(), displayControl, fakePreferences), displayCancellation.Token, displayPipe);
    var client = new AgentClient(displayPipe);
    using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(10));
    var preferences = await client.ReadPreferencesAsync(timeout.Token);
    Check(preferences.LoginEnabled && preferences.Enabled && preferences.AcPlan == acPlan && preferences.AdvancedMode, "Client preferences must match the agent's stored settings.");
    await client.SendAsync(new AgentCommand("preferences", RememberPage: true, LastPage: "battery"), timeout.Token);
    preferences = await client.ReadPreferencesAsync(timeout.Token);
    Check(preferences.RememberPage && preferences.LastPage == "Battery", "Page preferences must be persisted using the canonical page name.");
    await client.SendAsync(new AgentCommand("preferences", RememberPage: false), timeout.Token);
    await client.SendAsync(new AgentCommand("preferences", LastPage: "Display"), timeout.Token);
    preferences = await client.ReadPreferencesAsync(timeout.Token);
    Check(!preferences.RememberPage && preferences.LastPage == "Battery", "A late page update must not overwrite the saved page after remembering is disabled.");
    await client.SendAsync(new AgentCommand("preferences", MonitorCpu: false, MonitorBattery: false), timeout.Token);
    preferences = await client.ReadPreferencesAsync(timeout.Token);
    Check(!preferences.MonitorCpu && !preferences.MonitorBattery && preferences.MonitorGpu && preferences.MonitorThermal,
        "Monitoring preference updates must preserve unspecified categories.");
    try { await client.SendAsync(new AgentCommand("preferences", LastPage: "not-a-page"), timeout.Token); throw new Exception("An invalid page was accepted."); }
    catch (InvalidOperationException ex) when (ex.Message.Contains("Unknown page", StringComparison.Ordinal)) { }
    await client.SendAsync(new AgentCommand("automation-disable"), timeout.Token);
    preferences = await client.ReadPreferencesAsync(timeout.Token);
    Check(!preferences.Enabled && preferences.AcPlan == acPlan && preferences.BatteryPlan == batteryPlan && preferences.ApplyStartup,
        "Disabling rules must preserve their configuration.");
    var state = await client.ReadDisplayStateAsync(timeout.Token);
    Check(state.Mode is { Frequency: 120, Internal: true } && state.Mode.Rates.Contains(60u) && state.Pending is null,
        "The shared display state must describe the active mode and safe rates.");
    var change = await client.ApplyDisplayAsync(60, timeout.Token);
    state = await client.ReadDisplayStateAsync(timeout.Token);
    Check(state.Mode?.Frequency == 60 && state.Pending?.Id == change.Id, "The shared display state must expose pending confirmation.");
    try
    {
        await new AgentClient(displayPipe).SendAsync(new AgentCommand("display-revert", ChangeId: Guid.NewGuid()), timeout.Token);
        throw new Exception("An unrelated display change ID was accepted.");
    }
    catch (InvalidOperationException ex) when (ex.Message.Contains("no longer pending", StringComparison.Ordinal)) { }
    Check(backend.Frequency == 60 && (await client.ReadDisplayStateAsync(timeout.Token)).Pending?.Id == change.Id,
        "An unrelated client must not revert a pending change with a different ID.");
    await client.SendAsync(new AgentCommand("display-revert", ChangeId: change.Id), timeout.Token);
    Check(backend.Frequency == 120 && (await client.ReadDisplayStateAsync(timeout.Token)).Pending is null,
        "Reverting through the shared client must restore the original mode and clear the pending change.");
    displayCancellation.Cancel();
    await server;
}

string root = Path.Combine(Path.GetTempPath(), "singularity-api-test-" + Guid.NewGuid().ToString("N"));
Directory.CreateDirectory(root);
try
{
    using var portProbe = new TcpListener(IPAddress.Loopback, 0);
    portProbe.Start();
    int port = ((IPEndPoint)portProbe.LocalEndpoint).Port;
    portProbe.Stop();
    var apiDisplay = new FakeDisplay();
    var apiKeyboard = new FakeFnLock();
    var apiPreferences = new FakePreferences { Settings = new PowerAutomation.Settings(ApiEnabled: true, ApiPort: port) };
    await using var apiDisplayControl = new DisplayControl(apiDisplay, TimeSpan.FromSeconds(3));
    await using var api = LocalApi.Start(port, new ControlService(apiKeyboard, apiDisplayControl, apiPreferences), root);
    string discoveryPath = Path.Combine(root, "api", "discovery.json");
    using var discovery = JsonDocument.Parse(await File.ReadAllTextAsync(discoveryPath));
    string token = discovery.RootElement.GetProperty("token").GetString()!;
    var currentUser = WindowsIdentity.GetCurrent().User!;
    var access = new DirectoryInfo(Path.Combine(root, "api")).GetAccessControl().GetAccessRules(true, true, typeof(SecurityIdentifier)).Cast<FileSystemAccessRule>();
    Check(access.Where(rule => rule.AccessControlType == AccessControlType.Allow).All(rule => rule.IdentityReference.Equals(currentUser)), "The discovery directory must grant access only to the current user.");
    using var handler = new HttpClientHandler { UseProxy = false };
    using var client = new HttpClient(handler) { BaseAddress = new Uri($"http://127.0.0.1:{port}"), Timeout = TimeSpan.FromSeconds(10) };

    Check((await client.GetAsync("/api/v1/state")).StatusCode == HttpStatusCode.Unauthorized, "Anonymous API requests must fail.");
    client.DefaultRequestHeaders.Authorization = new AuthenticationHeaderValue("Bearer", "incorrect");
    Check((await client.GetAsync("/api/v1/state")).StatusCode == HttpStatusCode.Unauthorized, "Incorrect tokens must fail.");
    using var forbidden = new HttpRequestMessage(HttpMethod.Get, "/api/v1/state");
    forbidden.Headers.Add("Origin", "https://example.com");
    Check((await client.SendAsync(forbidden)).StatusCode == HttpStatusCode.Forbidden, "Cross-origin requests must fail.");
    using var openApi = JsonDocument.Parse(await client.GetStringAsync("/openapi.json"));
    Check(openApi.RootElement.GetProperty("paths").GetProperty("/api/v1/state").GetProperty("get").GetProperty("responses").TryGetProperty("200", out _), "OpenAPI must contain valid status codes.");
    var commandProperties = openApi.RootElement.GetProperty("paths").GetProperty("/api/v1/commands").GetProperty("post").GetProperty("requestBody").GetProperty("content").GetProperty("application/json").GetProperty("schema").GetProperty("properties");
    Check(commandProperties.TryGetProperty("rememberPage", out _) && commandProperties.TryGetProperty("lastPage", out _), "OpenAPI must describe page preferences.");
    client.DefaultRequestHeaders.Authorization = new AuthenticationHeaderValue("Bearer", token);
    Check((await client.GetAsync("/api/v1/state")).IsSuccessStatusCode, "A valid token must allow state reads.");
    using var malformed = new StringContent("{\"command\":\"fn\",\"unexpected\":true}", Encoding.UTF8, "application/json");
    Check((await client.PostAsync("/api/v1/commands", malformed)).StatusCode == HttpStatusCode.BadRequest, "Unknown request fields must fail.");
    using var request = new StringContent("{\"command\":\"unknown\"}", Encoding.UTF8, "application/json");
    using var response = await client.PostAsync("/api/v1/commands", request);
    Check(response.StatusCode == HttpStatusCode.Accepted, "Commands must return a job.");
    using var body = JsonDocument.Parse(await response.Content.ReadAsStringAsync());
    string id = body.RootElement.GetProperty("id").GetString()!;
    string status = await WaitForJobAsync(client, id);
    Check(status == "failed", "An unknown command must fail.");
    using var fnRequest = new StringContent("{\"command\":\"fn\",\"enabled\":true}", Encoding.UTF8, "application/json");
    using var fnResponse = await client.PostAsync("/api/v1/commands", fnRequest);
    using var fnBody = JsonDocument.Parse(await fnResponse.Content.ReadAsStringAsync());
    Check(await WaitForJobAsync(client, fnBody.RootElement.GetProperty("id").GetString()!) == "succeeded" && apiKeyboard.State, "The API must use the shared control service.");
    using var preferenceRequest = new StringContent("{\"command\":\"preferences\",\"advancedMode\":true,\"refreshSeconds\":10,\"rememberPage\":true,\"lastPage\":\"Battery\"}", Encoding.UTF8, "application/json");
    using var preferenceResponse = await client.PostAsync("/api/v1/commands", preferenceRequest);
    using var preferenceBody = JsonDocument.Parse(await preferenceResponse.Content.ReadAsStringAsync());
    Check(await WaitForJobAsync(client, preferenceBody.RootElement.GetProperty("id").GetString()!) == "succeeded", "Preference commands must succeed.");
    using var preferenceState = JsonDocument.Parse(await client.GetStringAsync("/api/v1/preferences"));
    Check(preferenceState.RootElement.GetProperty("settings").GetProperty("advancedMode").GetBoolean() && preferenceState.RootElement.GetProperty("settings").GetProperty("refreshSeconds").GetUInt32() == 10 && preferenceState.RootElement.GetProperty("settings").GetProperty("lastPage").GetString() == "Battery", "Preference reads must reflect accepted changes.");
    using var search = JsonDocument.Parse(await client.GetStringAsync("/api/v1/search?q=thermal"));
    Check(search.RootElement.GetProperty("results").EnumerateArray().Any(item => item.GetString() == "Thermal"), "API search must honor Advanced mode.");
    using var apply = new StringContent("{\"command\":\"display-apply\",\"refreshRate\":60}", Encoding.UTF8, "application/json");
    using var applyResponse = await client.PostAsync("/api/v1/commands", apply);
    using var applyBody = JsonDocument.Parse(await applyResponse.Content.ReadAsStringAsync());
    string applyId = applyBody.RootElement.GetProperty("id").GetString()!;
    using var applied = await WaitForJobDocumentAsync(client, applyId);
    Check(applied.RootElement.GetProperty("status").GetString() == "succeeded", "Display command must succeed with the fake backend.");
    string changeId = applied.RootElement.GetProperty("result").GetProperty("id").GetString()!;
    using var confirm = new StringContent("{\"command\":\"display-confirm\",\"changeId\":\"" + changeId + "\"}", Encoding.UTF8, "application/json");
    using var confirmResponse = await client.PostAsync("/api/v1/commands", confirm);
    using var confirmBody = JsonDocument.Parse(await confirmResponse.Content.ReadAsStringAsync());
    Check(await WaitForJobAsync(client, confirmBody.RootElement.GetProperty("id").GetString()!) == "succeeded", "The display confirmation job must succeed.");
    Check(apiDisplay.SavedFrequency == 60, "The display confirmation must persist the selected rate.");
    Console.WriteLine("Local API, Fn Lock, and display checks passed.");
}
finally
{
    string apiDirectory = Path.Combine(root, "api");
    File.Delete(Path.Combine(apiDirectory, "discovery.json"));
    if (Directory.Exists(apiDirectory)) Directory.Delete(apiDirectory);
    Directory.Delete(root);
}

static async Task<JsonDocument> WaitForJobDocumentAsync(HttpClient client, string id)
{
    for (int attempt = 0; attempt < 20; attempt++)
    {
        var result = JsonDocument.Parse(await client.GetStringAsync("/api/v1/jobs/" + id));
        string status = result.RootElement.GetProperty("status").GetString()!;
        if (status is "failed" or "succeeded") return result;
        result.Dispose();
        await Task.Delay(100);
    }
    throw new Exception("The command did not finish.");
}

static async Task TestProcessLifecycleAsync()
{
    string instance = Guid.NewGuid().ToString("N");
    string pipeName = "SingularityFixturePipe-" + instance;
    string eventName = $@"Local\SingularityFixtureStop-{instance}";
    var start = new ProcessStartInfo(Path.Combine(AppContext.BaseDirectory, "Singularity.Windows.Tests.exe"))
    {
        UseShellExecute = false, CreateNoWindow = true, RedirectStandardError = true
    };
    start.ArgumentList.Add("--lifecycle-fixture");
    start.ArgumentList.Add(instance);
    string? runtimeRoot = new DirectoryInfo(RuntimeEnvironment.GetRuntimeDirectory()).Parent?.Parent?.Parent?.FullName;
    if (runtimeRoot is not null) start.Environment["DOTNET_ROOT"] = runtimeRoot;
    using var child = Process.Start(start) ?? throw new Exception("Could not start lifecycle fixture.");
    using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(15));
    try
    {
        var client = new AgentClient(pipeName);
        await client.SendAsync(new AgentCommand("ping"), timeout.Token);
        await client.SendAsync(new AgentCommand("ping"), timeout.Token);
        Check(!child.HasExited, "The background application must survive client disconnects.");
        await client.SendAsync(new AgentCommand("display-apply", RefreshRate: 60), timeout.Token);
        PowerAutomation.Stop(eventName);
        await child.WaitForExitAsync(timeout.Token);
        string error = await child.StandardError.ReadToEndAsync();
        Check(child.ExitCode == 0, "The agent did not shut down cleanly: " + error);
    }
    finally
    {
        if (!child.HasExited) { child.Kill(entireProcessTree: true); await child.WaitForExitAsync(); }
    }
}

static async Task TestHelperPipeIdentityAsync()
{
    string name = "SingularityIdentity-Test-" + Guid.NewGuid().ToString("N");
    using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(5));
    using var server = new NamedPipeServerStream(name, PipeDirection.InOut, 1, PipeTransmissionMode.Byte, PipeOptions.Asynchronous | PipeOptions.CurrentUserOnly);
    var accepting = server.WaitForConnectionAsync(timeout.Token);
    using var client = new NamedPipeClientStream(".", name, PipeDirection.InOut, PipeOptions.Asynchronous | PipeOptions.CurrentUserOnly);
    await client.ConnectAsync(timeout.Token);
    await accepting;
    string executable = Environment.ProcessPath ?? throw new Exception("The test process has no executable path.");
    PrivilegedHelper.VerifyPipeServer(client, executable);
    try
    {
        PrivilegedHelper.VerifyPipeServer(client, Path.Combine(AppContext.BaseDirectory, "not-the-server.exe"));
        throw new Exception("An untrusted helper pipe server was accepted.");
    }
    catch (UnauthorizedAccessException) { }
}

static async Task TestBackgroundMonitoringAsync()
{
    var settings = new PowerAutomation.Settings();
    var called = new TaskCompletionSource<(bool Cpu, bool Battery, bool Thermal)>(TaskCreationOptions.RunContinuationsAsynchronously);
    var release = new TaskCompletionSource<AgentTelemetry>(TaskCreationOptions.RunContinuationsAsynchronously);
    var monitor = new BackgroundMonitor(() => settings, (cpu, battery, thermal) => { called.TrySetResult((cpu, battery, thermal)); return release.Task; }, TimeSpan.FromMinutes(1));
    using var cancellation = new CancellationTokenSource();
    var loop = monitor.RunAsync(cancellation.Token);
    Check(!called.Task.IsCompleted && !monitor.Read().Enabled, "Background monitoring must not sample by default.");
    settings = settings with { AdvancedMode = true, BackgroundMonitoring = true, MonitorCpu = false, MonitorBattery = true, MonitorThermal = false };
    monitor.SettingsChanged();
    var categories = await called.Task.WaitAsync(TimeSpan.FromSeconds(5));
    Check(categories == (false, true, false), "Background sampling must honor the enabled categories.");
    settings = settings with { BackgroundMonitoring = false };
    monitor.SettingsChanged();
    var unavailable = new AgentMetric(null, "", "test", "unavailable");
    release.SetResult(new AgentTelemetry(DateTimeOffset.UtcNow, unavailable, unavailable, unavailable, unavailable));
    await Task.Delay(100);
    Check(!monitor.Read().Enabled && monitor.Read().Sample is null, "A sample completed after disabling must not be retained.");
    cancellation.Cancel();
    await loop;

    var preferences = new FakePreferences { Settings = new PowerAutomation.Settings(AdvancedMode: true) };
    var controls = new ControlService(new FakeFnLock(), preferences: preferences);
    var sampled = new TaskCompletionSource<(bool Cpu, bool Battery, bool Thermal)>(TaskCreationOptions.RunContinuationsAsynchronously);
    var metric = new AgentMetric(10, "W", "test", null);
    var monitor2 = new BackgroundMonitor(preferences.Load, (cpu, battery, thermal) =>
    {
        sampled.TrySetResult((cpu, battery, thermal));
        return Task.FromResult(new AgentTelemetry(DateTimeOffset.UtcNow, metric, metric, metric, new(null, "", "test", "unavailable")));
    }, TimeSpan.FromMinutes(1));
    controls.BackgroundMonitoringChanged = monitor2.SettingsChanged;
    using var cancellation2 = new CancellationTokenSource(TimeSpan.FromSeconds(10));
    string pipeName = "SingularityBackground-Test-" + Guid.NewGuid().ToString("N");
    var monitorLoop = monitor2.RunAsync(cancellation2.Token);
    var server = AgentConnection.ServeAsync(controls, cancellation2.Token, pipeName, monitor2);
    var client = new AgentClient(pipeName);
    await client.SendAsync(new AgentCommand("preferences", BackgroundMonitoring: true, MonitorCpu: false, MonitorThermal: false), cancellation2.Token);
    Check(await sampled.Task.WaitAsync(cancellation2.Token) == (false, true, false), "Agent preference changes must wake the monitor with the chosen categories.");
    AgentBackgroundTelemetry state;
    do
    {
        state = await client.ReadBackgroundTelemetryAsync(cancellation2.Token);
        if (state.Sample is null) await Task.Delay(20, cancellation2.Token);
    } while (state.Sample is null);
    Check(state.Enabled && state.Sample.BatteryPower.Value == 10, "The agent must expose the completed background sample.");
    await client.SendAsync(new AgentCommand("preferences", BackgroundMonitoring: false), cancellation2.Token);
    state = await client.ReadBackgroundTelemetryAsync(cancellation2.Token);
    Check(!state.Enabled && state.Sample is null, "Disabling background monitoring must clear the cached sample.");
    cancellation2.Cancel();
    await monitorLoop;
    await server;
}

static async Task TestTypedClientReadsAsync()
{
    string name = "SingularityTyped-Test-" + Guid.NewGuid().ToString("N");
    Guid plan = Guid.NewGuid();
    using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(10));
    async Task ServeAsync()
    {
        foreach (string expected in new[] { "lenovo-state", "charge-state", "boost-state", "logs-state", "capabilities" })
        {
            using var pipe = new NamedPipeServerStream(name, PipeDirection.InOut, 1, PipeTransmissionMode.Byte, PipeOptions.Asynchronous | PipeOptions.CurrentUserOnly);
            await pipe.WaitForConnectionAsync(timeout.Token);
            using var input = new StreamReader(pipe, new UTF8Encoding(false), false, 1024, true);
            using var output = new StreamWriter(pipe, new UTF8Encoding(false), 1024, true) { AutoFlush = true };
            using var request = JsonDocument.Parse((await input.ReadLineAsync(timeout.Token))!);
            Check(request.RootElement.GetProperty("Command").GetString() == expected, "The typed client sent an unexpected command.");
            if (expected == "boost-state") Check(request.RootElement.GetProperty("Plan").GetGuid() == plan && request.RootElement.GetProperty("Ac").GetBoolean(), "Boost reads must preserve plan and power source.");
            string response = expected switch
            {
                "lenovo-state" => "{\"Success\":true,\"Lenovo\":{\"Model\":\"82K2\",\"Support\":1,\"Mode\":2}}",
                "charge-state" => "{\"Success\":true,\"Charge\":\"Conservation\"}",
                "boost-state" => "{\"Success\":true,\"Boost\":3}",
                "logs-state" => "{\"Success\":true,\"Logs\":[{\"Timestamp\":\"2026-01-01T00:00:00Z\",\"Level\":\"info\",\"Message\":\"ready\"}]}",
                _ => "{\"Success\":true,\"Capabilities\":[{\"Id\":\"fn\",\"Name\":\"Fn Lock\",\"Readable\":true,\"Writable\":false,\"Reason\":\"locked\"}]}"
            };
            await output.WriteLineAsync(response.AsMemory(), timeout.Token);
        }
    }
    var server = ServeAsync();
    var client = new AgentClient(name);
    Check((await client.ReadLenovoStateAsync(timeout.Token)).Model == "82K2", "The client must decode Lenovo state.");
    Check(await client.ReadChargeModeAsync(timeout.Token) == "Conservation", "The client must decode charging state.");
    Check(await client.ReadBoostAsync(plan, true, timeout.Token) == 3, "The client must decode boost policy.");
    Check((await client.ReadLogsAsync(timeout.Token)).Single().Message == "ready", "The client must decode log entries.");
    Check((await client.ReadCapabilitiesAsync(timeout.Token)).Single() is { Id: "fn", Readable: true, Writable: false }, "The client must decode capability state.");
    await server;
}

static async Task TestPerformanceModeSafetyAsync()
{
    int writes = 0;
    int currentMode = 1;
    Task<Singularity.Windows.LenovoHardware.Snapshot> Read() => Task.FromResult(new Singularity.Windows.LenovoHardware.Snapshot("82K2", 1, currentMode));
    Task Write(int value) { writes++; currentMode = value; return Task.CompletedTask; }
    await Singularity.Windows.LenovoHardware.SetModeAsync(2, Read, Write, _ => Task.CompletedTask);
    Check(writes == 1 && currentMode == 2, "Supported performance changes must be confirmed by read-back.");
    await Singularity.Windows.LenovoHardware.SetModeAsync(2, Read, Write, _ => Task.CompletedTask);
    Check(writes == 1, "Selecting the current performance mode must not write firmware.");
    foreach (var state in new[]
    {
        new Singularity.Windows.LenovoHardware.Snapshot("other", 1, 1),
        new Singularity.Windows.LenovoHardware.Snapshot("82K2", 0, 1),
        new Singularity.Windows.LenovoHardware.Snapshot("82K2", 1, 99)
    })
    {
        try
        {
            await Singularity.Windows.LenovoHardware.SetModeAsync(2, () => Task.FromResult(state), Write, _ => Task.CompletedTask);
            throw new Exception("An unavailable performance mode was accepted.");
        }
        catch (InvalidOperationException ex) when (ex.Message.Contains("unavailable", StringComparison.Ordinal)) { }
    }
    Check(writes == 1, "Unsupported models, capability or current mode must not reach a firmware write.");
    try
    {
        await Singularity.Windows.LenovoHardware.SetModeAsync(3, Read, _ => Task.CompletedTask, _ => Task.CompletedTask);
        throw new Exception("Unconfirmed performance mode was accepted.");
    }
    catch (InvalidOperationException ex) when (ex.Message.Contains("did not confirm", StringComparison.Ordinal)) { }
}

static async Task<string> WaitForJobAsync(HttpClient client, string id)
{
    using var result = await WaitForJobDocumentAsync(client, id);
    return result.RootElement.GetProperty("status").GetString()!;
}

static void Check(bool condition, string message)
{
    if (!condition) throw new Exception(message);
}

internal sealed class FakeFnLock : IFnLock
{
    internal bool State;
    internal bool FailAfterWrite;
    public bool Read() => State;
    public Task SetAsync(bool enabled)
    {
        State = enabled;
        if (FailAfterWrite)
        {
            FailAfterWrite = false;
            throw new InvalidOperationException("Simulated write failure.");
        }
        return Task.CompletedTask;
    }
}

internal sealed class FakeEnergyDriver
{
    internal Singularity.Windows.LenovoEnergy.ChargeMode Charge;
    internal bool FnLock;
    internal bool IgnoreWrites;
    internal Singularity.Windows.LenovoEnergy.ChargeMode? ChargeOnFailure;
    internal HashSet<uint> FailCommands { get; } = [];
    internal List<uint> Commands { get; } = [];
    internal uint Send(uint code, uint value)
    {
        if (code == 0x831020E8)
        {
            if (value == 2) return FnLock ? 1u << 10 : 0;
            Commands.Add(value);
            if (!IgnoreWrites) FnLock = value == 14;
            return 0;
        }
        if (code != 0x831020F8) throw new InvalidOperationException("Unexpected driver request.");
        if (value == 255)
        {
            uint bits = Charge switch
            {
                Singularity.Windows.LenovoEnergy.ChargeMode.Normal => 1u << 17,
                Singularity.Windows.LenovoEnergy.ChargeMode.Rapid => (1u << 17) | (1u << 26),
                _ => 1u << 29
            };
            return BinaryPrimitives.ReverseEndianness(bits);
        }
        Commands.Add(value);
        if (FailCommands.Contains(value))
        {
            if (ChargeOnFailure is { } external) Charge = external;
            throw new InvalidOperationException("Simulated driver failure.");
        }
        if (!IgnoreWrites) Charge = value switch
        {
            3 => Singularity.Windows.LenovoEnergy.ChargeMode.Conservation,
            7 => Singularity.Windows.LenovoEnergy.ChargeMode.Rapid,
            _ => Singularity.Windows.LenovoEnergy.ChargeMode.Normal
        };
        return 0;
    }
}

internal sealed class FakeDisplay : IDisplayBackend
{
    internal uint Frequency = 120;
    internal uint SavedFrequency = 120;
    public DisplayInformation.Snapshot Read() => new("display", "Test display", 1920, 1080, Frequency, 0, 0, 0, 32, 0, [60, 90, 120], Frequency == SavedFrequency, true);
    public void SetRate(DisplayInformation.Snapshot original, uint rate, bool persist)
    {
        Frequency = rate;
        if (persist) SavedFrequency = rate;
    }
}

internal sealed class FakePreferences : IUserPreferences
{
    internal PowerAutomation.Settings Settings = new();
    internal bool Login;
    public PowerAutomation.Settings Load() => Settings;
    public void Save(PowerAutomation.Settings settings) => Settings = settings;
    public bool LoginEnabled() => Login;
    public void SetLoginEnabled(bool enabled) => Login = enabled;
}
