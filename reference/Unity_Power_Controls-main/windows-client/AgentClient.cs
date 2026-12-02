using System.IO.Pipes;
using System.Text;
using System.Text.Json;
using System.Runtime.CompilerServices;

namespace Singularity.Client;

// This contract contains no terminal or driver types and can be used by another UI.
public sealed record AgentCommand(string Command, string? Value = null, bool? Ac = null, bool? Enabled = null, Guid? Plan = null,
    Guid? AcPlan = null, Guid? BatteryPlan = null, bool? ApiEnabled = null, int? ApiPort = null, bool? LaunchOnLogin = null,
    bool? ModifierOverride = null, uint? RefreshRate = null, Guid? ChangeId = null, uint? AcRefresh = null,
    uint? BatteryRefresh = null, bool? ApplyStartup = null, bool? AutoFnLock = null, bool? AdvancedMode = null,
    string? Theme = null, uint? RefreshSeconds = null, string? Page = null, int Version = 1, bool? RememberPage = null, string? LastPage = null,
    bool? MonitorCpu = null, bool? MonitorGpu = null, bool? MonitorBattery = null, bool? MonitorThermal = null,
    bool? IncludeCpuSensors = null, bool? IncludeGpuSensors = null, bool? IncludeBattery = null, bool? IncludeThermalSensors = null, bool? BackgroundMonitoring = null);

public sealed record AgentSnapshot(bool AdministratorUnlocked, bool PowerRulesEnabled, bool ApplyAtStartup,
    bool ModifierOverride, bool AutoFnLock, bool AdvancedMode, string Theme, uint RefreshSeconds, bool LoginEnabled,
    int? PowerSource, int? BatteryPercent, int? BatteryFlags, bool? FnLock, bool ModifierSuspended, bool AutoFnActive, string? FnLockError);

public sealed record AgentMetric(double? Value, string Unit, string Source, string? UnavailableReason);
public sealed record AgentTelemetry(DateTimeOffset Timestamp, AgentMetric BatteryPower, AgentMetric CpuFrequency,
    AgentMetric ThermalZone, AgentMetric Gpu);
public sealed record AgentBackgroundTelemetry(bool Enabled, AgentTelemetry? Sample, string? Error);
public sealed record AgentPowerPlan(Guid Id, string Name);
public sealed record AgentPowerMode(Guid Id, string Name);
public sealed record AgentPowerState(AgentPowerPlan[] Plans, Guid? ActivePlan, string? PlansError, string? ActivePlanError,
    AgentPowerMode? ConfiguredMode, AgentPowerMode? EffectiveMode, string? ModeError);
public sealed record AgentDisplayMode(string Name, uint Width, uint Height, uint Frequency, uint[] Rates, bool RegistryMatches, bool Internal);
public sealed record AgentDisplayChange(Guid Id, uint Rate, DateTimeOffset ExpiresAt);
public sealed record AgentDisplayState(AgentDisplayMode? Mode, AgentDisplayChange? Pending, string? UnavailableReason, string? Summary = null);
public sealed record AgentPreferences(bool Enabled, Guid? AcPlan, Guid? BatteryPlan, bool ApiEnabled, int ApiPort, bool ModifierOverride,
    uint? AcRefresh, uint? BatteryRefresh, bool ApplyStartup, bool AutoFnLock, bool AdvancedMode, string Theme, uint RefreshSeconds, bool LoginEnabled,
    bool RememberPage = true, string LastPage = "Performance", bool MonitorCpu = true, bool MonitorGpu = true, bool MonitorBattery = true, bool MonitorThermal = true, bool BackgroundMonitoring = false);
public sealed record AgentBatteryDetails(uint? Design, uint? Full, uint? Cycles, bool Relative, double? HealthPercent, double? PowerWatts);
public sealed record AgentHardware(string? Manufacturer, string? Model, string? Bios, string? Cpu, double? CpuFrequencyMhz,
    string[] Graphics, double[] ThermalZonesC, AgentBatteryDetails? Battery, string? SystemError, string? BatteryError,
    string? CpuFrequencyError = null, string? ThermalError = null, bool GpuMonitoringEnabled = true);
public sealed record AgentLenovoState(string Model, int Support, int Mode);
public sealed record AgentLogEntry(DateTimeOffset Timestamp, string Level, string Message);
public sealed record AgentCapability(string Id, string Name, bool Readable, bool Writable, string Reason);

public sealed class AgentClient(string? pipeName = null)
{
    private readonly string name = pipeName ?? $"SingularityControlCenter-{Environment.UserName}";

    public async Task<JsonElement> SendAsync(AgentCommand command, CancellationToken cancellation = default)
    {
        using var pipe = new NamedPipeClientStream(".", name, PipeDirection.InOut, PipeOptions.Asynchronous | PipeOptions.CurrentUserOnly);
        await pipe.ConnectAsync(cancellation);
        using var writer = new StreamWriter(pipe, new UTF8Encoding(false), 1024, leaveOpen: true) { AutoFlush = true };
        using var reader = new StreamReader(pipe, Encoding.UTF8, false, 1024, leaveOpen: true);
        await writer.WriteLineAsync(JsonSerializer.Serialize(command).AsMemory(), cancellation);
        var line = new StringBuilder();
        var buffer = new char[1];
        while (true)
        {
            if (await reader.ReadAsync(buffer.AsMemory(), cancellation) == 0) throw new IOException("The background application disconnected.");
            if (buffer[0] == '\n') break;
            if (line.Length >= 524288) throw new InvalidDataException("The agent response is too large.");
            line.Append(buffer[0]);
        }
        using var document = JsonDocument.Parse(line.ToString());
        var response = document.RootElement;
        if (!response.GetProperty("Success").GetBoolean())
            throw new InvalidOperationException(response.TryGetProperty("Error", out var error) ? error.GetString() ?? "The operation failed." : "The operation failed.");
        return response.Clone();
    }

    public async Task<AgentSnapshot> ReadSnapshotAsync(CancellationToken cancellation = default)
    {
        var response = await SendAsync(new AgentCommand("snapshot"), cancellation);
        return response.GetProperty("Snapshot").Deserialize<AgentSnapshot>() ?? throw new InvalidDataException("The agent returned no snapshot.");
    }

    public async Task<AgentTelemetry> ReadTelemetryAsync(CancellationToken cancellation = default)
    {
        var response = await SendAsync(new AgentCommand("telemetry"), cancellation);
        return response.GetProperty("Telemetry").Deserialize<AgentTelemetry>() ?? throw new InvalidDataException("The agent returned no telemetry.");
    }

    public async Task<AgentBackgroundTelemetry> ReadBackgroundTelemetryAsync(CancellationToken cancellation = default)
    {
        var response = await SendAsync(new AgentCommand("background-telemetry"), cancellation);
        return response.GetProperty("BackgroundTelemetry").Deserialize<AgentBackgroundTelemetry>() ?? throw new InvalidDataException("The agent returned no background status.");
    }

    public async Task<AgentMetric> ReadBatteryPowerAsync(CancellationToken cancellation = default)
    {
        var response = await SendAsync(new AgentCommand("battery-power"), cancellation);
        return response.GetProperty("Metric").Deserialize<AgentMetric>() ?? throw new InvalidDataException("The agent returned no battery metric.");
    }

    public async Task<AgentPowerState> ReadPowerStateAsync(CancellationToken cancellation = default)
    {
        var response = await SendAsync(new AgentCommand("power-state"), cancellation);
        return response.GetProperty("PowerState").Deserialize<AgentPowerState>() ?? throw new InvalidDataException("The agent returned no power state.");
    }

    public async Task<AgentPreferences> ReadPreferencesAsync(CancellationToken cancellation = default)
    {
        var response = await SendAsync(new AgentCommand("preferences-state"), cancellation);
        return response.GetProperty("Preferences").Deserialize<AgentPreferences>() ?? throw new InvalidDataException("The agent returned no preferences.");
    }

    public async Task<AgentHardware> ReadHardwareAsync(CancellationToken cancellation = default, bool includeCpuSensors = true, bool includeGpuSensors = true, bool includeBattery = true, bool includeThermalSensors = true)
    {
        var response = await SendAsync(new AgentCommand("hardware-state", IncludeCpuSensors: includeCpuSensors, IncludeGpuSensors: includeGpuSensors, IncludeBattery: includeBattery, IncludeThermalSensors: includeThermalSensors), cancellation);
        return response.GetProperty("Hardware").Deserialize<AgentHardware>() ?? throw new InvalidDataException("The agent returned no hardware state.");
    }

    public async Task<AgentCapability[]> ReadCapabilitiesAsync(CancellationToken cancellation = default)
    {
        var response = await SendAsync(new AgentCommand("capabilities"), cancellation);
        return response.GetProperty("Capabilities").Deserialize<AgentCapability[]>() ?? throw new InvalidDataException("The agent returned no capabilities.");
    }

    public async Task<AgentLenovoState> ReadLenovoStateAsync(CancellationToken cancellation = default)
    {
        var response = await SendAsync(new AgentCommand("lenovo-state"), cancellation);
        return response.GetProperty("Lenovo").Deserialize<AgentLenovoState>() ?? throw new InvalidDataException("The agent returned no Lenovo state.");
    }

    public async Task<string> ReadChargeModeAsync(CancellationToken cancellation = default)
    {
        var response = await SendAsync(new AgentCommand("charge-state"), cancellation);
        return response.GetProperty("Charge").GetString() ?? throw new InvalidDataException("The agent returned no charging state.");
    }

    public async Task<uint> ReadBoostAsync(Guid plan, bool ac, CancellationToken cancellation = default)
    {
        var response = await SendAsync(new AgentCommand("boost-state", Plan: plan, Ac: ac), cancellation);
        return response.GetProperty("Boost").GetUInt32();
    }

    public async Task<AgentLogEntry[]> ReadLogsAsync(CancellationToken cancellation = default)
    {
        var response = await SendAsync(new AgentCommand("logs-state"), cancellation);
        return response.GetProperty("Logs").Deserialize<AgentLogEntry[]>() ?? throw new InvalidDataException("The agent returned no log entries.");
    }

    public async Task<AgentDisplayState> ReadDisplayStateAsync(CancellationToken cancellation = default)
    {
        var response = await SendAsync(new AgentCommand("display-state"), cancellation);
        return response.GetProperty("DisplayState").Deserialize<AgentDisplayState>() ?? throw new InvalidDataException("The agent returned no display state.");
    }

    public async Task<AgentDisplayChange> ApplyDisplayAsync(uint rate, CancellationToken cancellation = default)
    {
        var response = await SendAsync(new AgentCommand("display-apply", RefreshRate: rate), cancellation);
        return response.GetProperty("DisplayChange").Deserialize<AgentDisplayChange>() ?? throw new InvalidDataException("The agent returned no display change.");
    }

    // Polling is intentional: each read is a short connection, so a disconnected UI
    // does not leave a subscription or background task in the application process.
    public async IAsyncEnumerable<AgentSnapshot> WatchSnapshotsAsync(TimeSpan? interval = null,
        [EnumeratorCancellation] CancellationToken cancellation = default)
    {
        var delay = interval ?? TimeSpan.FromSeconds(1);
        if (delay < TimeSpan.FromMilliseconds(250) || delay > TimeSpan.FromMinutes(1))
            throw new ArgumentOutOfRangeException(nameof(interval), "The interval must be between 250 milliseconds and one minute.");
        AgentSnapshot? previous = null;
        while (true)
        {
            cancellation.ThrowIfCancellationRequested();
            var current = await ReadSnapshotAsync(cancellation);
            if (current != previous)
            {
                previous = current;
                yield return current;
            }
            await Task.Delay(delay, cancellation);
        }
    }
}
