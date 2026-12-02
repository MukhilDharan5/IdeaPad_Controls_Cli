using System.IO.Pipes;
using System.Text.Json;
using System.Text;
using Singularity.Windows;
using Singularity.Client;

internal static class AgentConnection
{
    private static readonly string PipeName = $"SingularityControlCenter-{Environment.UserName}";
    internal sealed record Request(string Command, string? Value = null, bool? Ac = null, bool? Enabled = null, Guid? Plan = null,
        Guid? AcPlan = null, Guid? BatteryPlan = null, bool? ApiEnabled = null, int? ApiPort = null, bool? LaunchOnLogin = null, bool? ModifierOverride = null,
        uint? RefreshRate = null, Guid? ChangeId = null, uint? AcRefresh = null, uint? BatteryRefresh = null, bool? ApplyStartup = null, bool? AutoFnLock = null,
        bool? AdvancedMode = null, string? Theme = null, uint? RefreshSeconds = null, string? Page = null, int Version = 1, bool? RememberPage = null, string? LastPage = null,
        bool? MonitorCpu = null, bool? MonitorGpu = null, bool? MonitorBattery = null, bool? MonitorThermal = null,
        bool? IncludeCpuSensors = null, bool? IncludeGpuSensors = null, bool? IncludeBattery = null, bool? IncludeThermalSensors = null, bool? BackgroundMonitoring = null);
    private sealed record Response(bool Success, string? Error = null, bool? FnLock = null, bool? ModifierSuspended = null, DisplayControl.Change? DisplayChange = null, bool? AutoFnActive = null,
        string? Charge = null, LenovoHardware.Snapshot? Lenovo = null, uint? Boost = null, bool? Admin = null, OperationalLog.Entry[]? Logs = null, AgentSnapshot? Snapshot = null,
        AgentTelemetry? Telemetry = null, AgentMetric? Metric = null, AgentPowerState? PowerState = null, AgentDisplayState? DisplayState = null, AgentPreferences? Preferences = null, AgentHardware? Hardware = null,
        AgentCapability[]? Capabilities = null, AgentBackgroundTelemetry? BackgroundTelemetry = null);

    internal static async Task SendAsync(Request request, TimeSpan? limit = null)
    {
        _ = await ExchangeAsync(request, limit);
    }

    internal static async Task<(bool Logical, bool Suspended, bool AutoActive)> ReadFnStateAsync()
    {
        var response = await ExchangeAsync(new Request("fn-state"), TimeSpan.FromSeconds(20));
        return (response.FnLock ?? throw new InvalidOperationException("Fn Lock state unavailable."), response.ModifierSuspended ?? false, response.AutoFnActive ?? false);
    }

    internal static async Task<DisplayControl.Change> ApplyDisplayAsync(uint rate)
    {
        var response = await ExchangeAsync(new Request("display-apply", RefreshRate: rate));
        return response.DisplayChange ?? throw new InvalidOperationException("The display change returned no confirmation details.");
    }

    internal static async Task<string> ReadChargeAsync() => (await ExchangeAsync(new Request("charge-state"), TimeSpan.FromSeconds(20))).Charge ?? throw new InvalidOperationException("Charging state unavailable.");
    internal static async Task<LenovoHardware.Snapshot> ReadLenovoAsync() => (await ExchangeAsync(new Request("lenovo-state"), TimeSpan.FromSeconds(20))).Lenovo ?? throw new InvalidOperationException("Lenovo state unavailable.");
    internal static async Task<uint> ReadBoostAsync(Guid plan, bool ac) => (await ExchangeAsync(new Request("boost-state", Plan: plan, Ac: ac), TimeSpan.FromSeconds(20))).Boost ?? throw new InvalidOperationException("CPU boost state unavailable.");
    internal static async Task<OperationalLog.Entry[]> ReadLogsAsync() => (await ExchangeAsync(new Request("logs-state"), TimeSpan.FromSeconds(20))).Logs ?? [];

    private static async Task<Response> ExchangeAsync(Request request, TimeSpan? limit = null, string? pipeName = null)
    {
        using var pipe = new NamedPipeClientStream(".", pipeName ?? PipeName, PipeDirection.InOut, PipeOptions.Asynchronous | PipeOptions.CurrentUserOnly);
        using var timeout = new CancellationTokenSource(limit ?? TimeSpan.FromSeconds(150));
        await pipe.ConnectAsync(timeout.Token);
        var utf8 = new UTF8Encoding(false);
        using var writer = new StreamWriter(pipe, utf8, 1024, leaveOpen: true) { AutoFlush = true };
        using var reader = new StreamReader(pipe, utf8, false, 1024, leaveOpen: true);
        await writer.WriteLineAsync(JsonSerializer.Serialize(request).AsMemory(), timeout.Token);
        var line = await ReadBoundedLineAsync(reader, timeout.Token, 524288);
        var response = line is null ? null : JsonSerializer.Deserialize<Response>(line);
        if (response is null) throw new InvalidOperationException("The background agent returned no response.");
        if (!response.Success) throw new InvalidOperationException(response.Error ?? "The operation failed.");
        return response;
    }

    internal static async Task PingAsync(string pipeName) => _ = await ExchangeAsync(new Request("ping"), TimeSpan.FromSeconds(5), pipeName);

    internal static async Task ServeAsync(ControlService controls, CancellationToken cancellation, string? pipeName = null, BackgroundMonitor? background = null)
    {
        using var slots = new SemaphoreSlim(16);
        var active = new HashSet<Task>();
        try
        {
            while (!cancellation.IsCancellationRequested)
            {
                await slots.WaitAsync(cancellation);
                NamedPipeServerStream? pipe = null;
                try
                {
                    pipe = new NamedPipeServerStream(pipeName ?? PipeName, PipeDirection.InOut, 16, PipeTransmissionMode.Byte, PipeOptions.Asynchronous | PipeOptions.CurrentUserOnly);
                    await pipe.WaitForConnectionAsync(cancellation);
                    var task = HandleAndReleaseAsync(pipe, controls, cancellation, slots, background);
                    pipe = null;
                    active.RemoveWhere(completed => completed.IsCompleted);
                    active.Add(task);
                }
                catch
                {
                    pipe?.Dispose();
                    slots.Release();
                    throw;
                }
            }
        }
        catch (OperationCanceledException) when (cancellation.IsCancellationRequested) { }
        finally { await Task.WhenAll(active); }
    }

    private static async Task HandleAndReleaseAsync(NamedPipeServerStream pipe, ControlService controls, CancellationToken cancellation, SemaphoreSlim slots, BackgroundMonitor? background)
    {
        try { await HandleClientAsync(pipe, controls, cancellation, background); }
        finally { slots.Release(); }
    }

    private static async Task HandleClientAsync(NamedPipeServerStream pipe, ControlService controls, CancellationToken cancellation, BackgroundMonitor? background)
    {
        using (pipe)
        {
            var utf8 = new UTF8Encoding(false);
            using var reader = new StreamReader(pipe, utf8, false, 1024, leaveOpen: true);
            using var writer = new StreamWriter(pipe, utf8, 1024, leaveOpen: true) { AutoFlush = true };
            try
            {
                using var timeout = CancellationTokenSource.CreateLinkedTokenSource(cancellation);
                timeout.CancelAfter(TimeSpan.FromSeconds(180));
                var line = await ReadBoundedLineAsync(reader, timeout.Token);
                if (line is null) throw new InvalidOperationException("Invalid request.");
                var request = JsonSerializer.Deserialize<Request>(line) ?? throw new InvalidOperationException("Invalid request.");
                if (request.Version != 1) throw new InvalidOperationException("Unsupported application protocol version.");
                Response response;
                if (request.Command == "snapshot") response = new Response(true, Snapshot: await ReadSnapshotAsync(controls));
                else if (request.Command == "telemetry") response = new Response(true, Telemetry: await ReadTelemetryAsync());
                else if (request.Command == "background-telemetry") response = new Response(true, BackgroundTelemetry: background?.Read() ?? new(false, null, "Background monitoring is unavailable"));
                else if (request.Command == "battery-power") response = new Response(true, Metric: await ReadBatteryMetricAsync());
                else if (request.Command == "power-state") response = new Response(true, PowerState: await ReadPowerStateAsync());
                else if (request.Command == "preferences-state") response = new Response(true, Preferences: await ReadPreferencesAsync(controls));
                else if (request.Command == "hardware-state") response = new Response(true, Hardware: await HardwareInformation.ReadReportAsync(includeCpuSensors: request.IncludeCpuSensors ?? true, includeGpuSensors: request.IncludeGpuSensors ?? true, includeBattery: request.IncludeBattery ?? true, includeThermalSensors: request.IncludeThermalSensors ?? true));
                else if (request.Command == "capabilities") response = new Response(true, Capabilities: await CapabilityDiscovery.ReadAsync(controls));
                else if (request.Command == "display-state")
                {
                    var display = await controls.Display.ReadStateAsync();
                    try { display = display with { Summary = DisplayInformation.Read() }; } catch (Exception) { }
                    response = new Response(true, DisplayState: display);
                }
                else if (request.Command == "fn-state")
                {
                    var state = await controls.ReadFnStateAsync();
                    response = new Response(true, FnLock: state.Logical, ModifierSuspended: state.ModifierSuspended, AutoFnActive: state.AutoActive);
                }
                else if (request.Command == "charge-state") response = new Response(true, Charge: (await controls.ReadChargeAsync()).ToString());
                else if (request.Command == "lenovo-state") response = new Response(true, Lenovo: await controls.ReadLenovoAsync());
                else if (request.Command == "boost-state" && request.Plan is Guid boostPlan && request.Ac is bool boostAc) response = new Response(true, Boost: await controls.ReadBoostAsync(boostPlan, boostAc));
                else if (request.Command == "admin-state") response = new Response(true, Admin: controls.AdministratorUnlocked);
                else if (request.Command == "logs-state") response = new Response(true, Logs: OperationalLog.Snapshot());
                else
                {
                    var result = await ExecuteAsync(controls, request);
                    if (request.Command is not "ping" and not "clear-logs") OperationalLog.Add("info", $"{request.Command} completed.");
                    response = new Response(true, DisplayChange: result);
                }
                await writer.WriteLineAsync(JsonSerializer.Serialize(response).AsMemory(), timeout.Token);
            }
            catch (OperationCanceledException) when (!cancellation.IsCancellationRequested) { }
            catch (OperationCanceledException) when (cancellation.IsCancellationRequested) { }
            catch (IOException) { }
            catch (Exception ex) when (ex is not OperationCanceledException)
            {
                OperationalLog.Add("error", ErrorText.Format(ex));
                try { if (pipe.IsConnected) await writer.WriteLineAsync(JsonSerializer.Serialize(new Response(false, ErrorText.Format(ex)))); }
                catch (IOException) { }
            }
        }
    }

    private static async Task<AgentSnapshot> ReadSnapshotAsync(ControlService controls)
    {
        var preferences = await controls.ReadPreferencesAsync();
        var settings = preferences.Settings;
        var power = ControlService.GetPowerStatus();
        bool? fn = null;
        bool suspended = false, automatic = false;
        string? error = null;
        try
        {
            var state = await controls.ReadFnStateAsync();
            fn = state.Logical;
            suspended = state.ModifierSuspended;
            automatic = state.AutoActive;
        }
        catch (Exception ex) { error = ErrorText.Format(ex); }
        return new AgentSnapshot(controls.AdministratorUnlocked, settings.Enabled, settings.ApplyStartup, settings.ModifierOverride,
            settings.AutoFnLock, settings.AdvancedMode, settings.Theme, settings.RefreshSeconds, preferences.Login,
            power?.Source, power is { Percent: <= 100 } p ? p.Percent : null, power?.Flags, fn, suspended, automatic, error);
    }

    private static async Task<AgentPreferences> ReadPreferencesAsync(ControlService controls)
    {
        var (s, login) = await controls.ReadPreferencesAsync();
        return new(s.Enabled, s.AcPlan, s.BatteryPlan, s.ApiEnabled, s.ApiPort, s.ModifierOverride, s.AcRefresh, s.BatteryRefresh,
            s.ApplyStartup, s.AutoFnLock, s.AdvancedMode, s.Theme, s.RefreshSeconds, login, s.RememberPage, s.LastPage, s.MonitorCpu, s.MonitorGpu, s.MonitorBattery, s.MonitorThermal, s.BackgroundMonitoring);
    }

    private static AgentMetric ConvertMetric(HardwareInformation.Metric metric) => new(metric.Value, metric.Unit, metric.Source, metric.Reason);

    private static async Task<AgentMetric> ReadBatteryMetricAsync()
    {
        try { return ConvertMetric(await HardwareInformation.ReadBatteryPowerMetricAsync()); }
        catch (Exception) { return new(null, "W", "Windows battery class driver", "Battery power unavailable"); }
    }

    internal static async Task<AgentPowerState> ReadPowerStateAsync(
        Func<Task<IReadOnlyList<WindowsPower.Plan>>>? listPlans = null, Func<Task<Guid>>? activePlan = null,
        Func<Guid>? configuredMode = null, Func<Guid>? effectiveMode = null)
    {
        AgentPowerPlan[] plans = [];
        Guid? active = null;
        string? plansError = null, activeError = null, modeError = null;
        AgentPowerMode? configured = null, effective = null;
        try { plans = (await (listPlans ?? WindowsPower.ListPlansAsync)()).Select(p => new AgentPowerPlan(p.Id, p.Name)).ToArray(); }
        catch (Exception) { plansError = "Power plans unavailable"; }
        try { active = await (activePlan ?? WindowsPower.ActivePlanIdAsync)(); }
        catch (Exception) { activeError = "Active power plan unavailable"; }
        try
        {
            var id = (configuredMode ?? WindowsPower.ReadOverlay)();
            configured = new(id, WindowsPower.OverlayName(id));
            id = (effectiveMode ?? WindowsPower.ReadEffectiveOverlay)();
            effective = new(id, WindowsPower.OverlayName(id));
        }
        catch (Exception) { modeError = "Windows power mode unavailable"; }
        return new(plans, active, plansError, activeError, configured, effective, modeError);
    }

    internal static async Task<AgentTelemetry> ReadTelemetryAsync(bool includeCpu = true, bool includeBattery = true, bool includeThermal = true)
    {
        var battery = includeBattery ? await ReadBatteryMetricAsync() : new AgentMetric(null, "W", "Windows battery class driver", "Battery monitoring disabled");
        AgentMetric cpu, thermal;
        try
        {
            var sensors = await HardwareInformation.ReadSensorsAsync(includeCpu, includeThermal);
            cpu = ConvertMetric(sensors.Cpu);
            thermal = ConvertMetric(sensors.Thermal);
        }
        catch (Exception)
        {
            cpu = new(null, "MHz", "Win32_Processor WMI", includeCpu ? "CPU frequency unavailable" : "CPU monitoring disabled");
            thermal = new(null, "C", "ACPI thermal zone WMI", includeThermal ? "Thermal sensor unavailable" : "Thermal monitoring disabled");
        }
        return new(DateTimeOffset.UtcNow, battery, cpu, thermal, new(null, "", "Windows", "Passive GPU sensor unavailable"));
    }

    internal static async Task<string?> ReadBoundedLineAsync(StreamReader reader, CancellationToken cancellation, int limit = 4096)
    {
        var line = new StringBuilder();
        var character = new char[1];
        while (true)
        {
            int count = await reader.ReadAsync(character.AsMemory(), cancellation);
            if (count == 0) return line.Length == 0 ? null : throw new InvalidOperationException("Incomplete request.");
            if (character[0] == '\n') return line.ToString().TrimEnd('\r');
            if (line.Length >= limit) throw new InvalidOperationException("Message is too large.");
            line.Append(character[0]);
        }
    }

    internal static async Task<DisplayControl.Change?> ExecuteAsync(ControlService controls, Request request)
    {
        if (request.Version != 1) throw new InvalidOperationException("Unsupported application protocol version.");
        if (request.Command == "display-apply" && request.RefreshRate is uint rate)
            return await controls.Display.ApplyAsync(rate);
        Task operation = request.Command switch
        {
            "ping" => Task.CompletedTask,
            "unlock" => controls.UnlockAsync(),
            "plan" when Guid.TryParse(request.Value, out var plan) => controls.SetPlanAsync(plan),
            "overlay" when Guid.TryParse(request.Value, out var overlay) => controls.SetOverlayAsync(overlay),
            "mode" when int.TryParse(request.Value, out var mode) && mode is >= 1 and <= 3 => controls.SetModeAsync(mode),
            "charge" when Enum.TryParse<LenovoEnergy.ChargeMode>(request.Value, out var charge) && Enum.IsDefined(charge) => controls.SetChargeAsync(charge),
            "fn" when request.Enabled is bool fn => controls.SetFnLockAsync(fn),
            "toggle-fn" => controls.ToggleFnLockAsync(),
            "boost" when request.Plan is Guid scheme && request.Ac is bool ac && request.Enabled is bool boost => controls.SetBoostAsync(scheme, ac, boost),
            "automation" when request.Enabled is bool enabled => controls.SetAutomationAsync(enabled, request.AcPlan, request.BatteryPlan, request.AcRefresh, request.BatteryRefresh, request.ApplyStartup),
            "automation-disable" => controls.DisableAutomationAsync(),
            "preferences" when request.ApiEnabled is not null || request.ApiPort is not null || request.LaunchOnLogin is not null || request.ModifierOverride is not null || request.AutoFnLock is not null || request.AdvancedMode is not null || request.Theme is not null || request.RefreshSeconds is not null || request.RememberPage is not null || request.LastPage is not null || request.MonitorCpu is not null || request.MonitorGpu is not null || request.MonitorBattery is not null || request.MonitorThermal is not null || request.BackgroundMonitoring is not null => controls.SetPreferencesAsync(request.ApiEnabled, request.ApiPort, request.LaunchOnLogin, request.ModifierOverride, request.AutoFnLock, request.AdvancedMode, request.Theme, request.RefreshSeconds, request.RememberPage, request.LastPage, request.MonitorCpu, request.MonitorGpu, request.MonitorBattery, request.MonitorThermal, request.BackgroundMonitoring),
            "display-confirm" when request.ChangeId is Guid id => controls.Display.ConfirmAsync(id),
            "display-revert" => controls.Display.RevertAsync(request.ChangeId),
            "clear-logs" => ClearLogs(),
            "ui" when request.Value is "show" or "hide" or "navigate" => ControlUiAsync(controls, request.Value, request.Page),
            "quit" => QuitAsync(),
            "reset-preferences" => controls.ResetPreferencesAsync(),
            "restore" => controls.RestoreAsync(),
            _ => throw new InvalidOperationException("Unknown or invalid control request.")
        };
        await operation;
        return null;
    }

    private static Task ClearLogs() { OperationalLog.Clear(); return Task.CompletedTask; }

    private static async Task ControlUiAsync(ControlService controls, string action, string? page)
    {
        if (action == "navigate")
        {
            var settings = (await controls.ReadPreferencesAsync()).Settings;
            if (string.IsNullOrWhiteSpace(page) || !Navigation.Search("", settings.AdvancedMode).Any(item => string.Equals(item.Name, page, StringComparison.OrdinalIgnoreCase)))
                throw new InvalidOperationException("The requested page is not visible.");
        }
        else if (page is not null) throw new InvalidOperationException("A page is only valid for navigation.");
        await UiEndpoint.ControlAsync(action, page);
    }

    private static async Task QuitAsync()
    {
        _ = await UiEndpoint.TrySendAsync(new UiEndpoint.Request("hide"), TimeSpan.FromSeconds(2));
        _ = Task.Run(async () => { await Task.Delay(500); PowerAutomation.Stop(); });
    }
}
