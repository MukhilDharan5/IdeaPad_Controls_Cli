using System.Runtime.InteropServices;
using Singularity.Windows;

internal sealed class ControlService
{
    private readonly IFnLock fnLock;
    private readonly PrivilegedHelper helper = new();
    private readonly IUserPreferences preferences;
    private readonly SemaphoreSlim changes = new(1, 1);
    private bool? originalFn;
    private LenovoEnergy.ChargeMode? originalCharge;
    private int? originalMode;
    private readonly Dictionary<byte, Guid> originalOverlays = new();
    private Guid? originalPlan;
    private readonly Dictionary<(Guid Plan, bool Ac), uint> originalBoost = new();
    private bool modifierSuspended;
    private bool modifierSuppressUntilRelease;
    private bool autoFnActive;
    private bool autoFnSuppressed;
    private bool mediaDetected;
    internal Action<bool>? ModifierChanged { get; set; }
    internal Action<bool>? AutoFnChanged { get; set; }
    internal Action? BackgroundMonitoringChanged { get; set; }
    internal DisplayControl Display { get; }

    internal ControlService(IFnLock? fnLock = null, DisplayControl? display = null, IUserPreferences? preferences = null)
    {
        this.fnLock = fnLock ?? new LenovoFnLock(helper);
        Display = display ?? new DisplayControl();
        this.preferences = preferences ?? new WindowsUserPreferences();
    }

    [StructLayout(LayoutKind.Sequential)]
    internal struct PowerStatus
    {
        public byte Source, Flags, Percent, SystemStatus;
        public uint LifeTime, FullLifeTime;
    }

    [DllImport("kernel32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool GetSystemPowerStatus(out PowerStatus status);

    internal static PowerStatus? GetPowerStatus() => GetSystemPowerStatus(out var status) ? status : null;
    internal bool AdministratorUnlocked => helper.IsConnected;

    internal async Task UnlockAsync()
    {
        await UpdateMediaAsync(false, false);
        await UpdateModifierAsync(false, false);
        await helper.UnlockAsync();
    }

    private async Task<LenovoEnergy.ChargeMode> ReadChargeCoreAsync()
    {
        if (!helper.IsConnected) return LenovoEnergy.ReadChargeMode();
        return Enum.Parse<LenovoEnergy.ChargeMode>((await helper.SendAsync("read-charge"))!);
    }

    private async Task<LenovoHardware.Snapshot> ReadLenovoCoreAsync()
    {
        if (!helper.IsConnected) return await LenovoHardware.ReadAsync();
        return System.Text.Json.JsonSerializer.Deserialize<LenovoHardware.Snapshot>((await helper.SendAsync("read-mode"))!) ?? throw new InvalidOperationException("Invalid Lenovo hardware response.");
    }

    internal async Task<LenovoEnergy.ChargeMode> ReadChargeAsync()
    {
        await changes.WaitAsync();
        try { return await ReadChargeCoreAsync(); }
        finally { changes.Release(); }
    }

    internal async Task<LenovoHardware.Snapshot> ReadLenovoAsync()
    {
        await changes.WaitAsync();
        try { return await ReadLenovoCoreAsync(); }
        finally { changes.Release(); }
    }

    internal async Task<uint> ReadBoostAsync(Guid plan, bool ac)
    {
        await changes.WaitAsync();
        try { return helper.IsConnected ? uint.Parse((await helper.SendAsync("read-boost", plan: plan, ac: ac))!) : ProcessorBoost.Read(plan, ac); }
        finally { changes.Release(); }
    }

    internal ValueTask DisposeHelperAsync() => helper.DisposeAsync();

    internal async Task<(PowerAutomation.Settings Settings, bool Login)> ReadPreferencesAsync()
    {
        await changes.WaitAsync();
        try { return (preferences.Load(), preferences.LoginEnabled()); }
        finally { changes.Release(); }
    }

    internal async Task<(bool Logical, bool ModifierSuspended, bool AutoActive, bool MediaDetected)> ReadFnStateAsync()
    {
        await changes.WaitAsync();
        try { return (modifierSuspended || fnLock.Read(), modifierSuspended, autoFnActive, mediaDetected); }
        finally { changes.Release(); }
    }

    internal async Task SetFnLockAsync(bool enabled)
    {
        await changes.WaitAsync();
        try
        {
            if (fnLock is LenovoFnLock) RequireAdministrator();
            originalFn ??= autoFnActive ? false : modifierSuspended || fnLock.Read();
            bool wasSuspended = modifierSuspended;
            await fnLock.SetAsync(enabled);
            if (wasSuspended)
            {
                modifierSuspended = false;
                modifierSuppressUntilRelease = true;
            }
            autoFnActive = false;
            if (mediaDetected) autoFnSuppressed = true;
        }
        finally { changes.Release(); }
    }

    internal async Task ToggleFnLockAsync()
    {
        await changes.WaitAsync();
        try
        {
            if (fnLock is LenovoFnLock) RequireAdministrator();
            bool logical = modifierSuspended || fnLock.Read();
            originalFn ??= autoFnActive ? false : logical;
            await fnLock.SetAsync(!logical);
            if (modifierSuspended) { modifierSuspended = false; modifierSuppressUntilRelease = true; }
            autoFnActive = false;
            if (mediaDetected) autoFnSuppressed = true;
        }
        finally { changes.Release(); }
    }

    internal async Task UpdateMediaAsync(bool detected, bool enabled)
    {
        await changes.WaitAsync();
        try
        {
            mediaDetected = detected && enabled;
            if (!mediaDetected)
            {
                await DeactivateAutoFnLockedAsync();
                autoFnSuppressed = false;
                return;
            }
            if (!autoFnActive && !autoFnSuppressed && !modifierSuspended && !fnLock.Read())
            {
                autoFnActive = true;
                await fnLock.SetAsync(true);
            }
        }
        finally { changes.Release(); }
    }

    private async Task DeactivateAutoFnLockedAsync()
    {
        if (!autoFnActive) return;
        if (modifierSuspended)
        {
            modifierSuspended = false;
            modifierSuppressUntilRelease = true;
        }
        else if (fnLock.Read()) await fnLock.SetAsync(false);
        autoFnActive = false;
    }

    internal async Task UpdateModifierAsync(bool held, bool active)
    {
        await changes.WaitAsync();
        try
        {
            if (!held || !active)
            {
                if (modifierSuspended)
                {
                    await fnLock.SetAsync(true);
                    modifierSuspended = false;
                }
                modifierSuppressUntilRelease = false;
                return;
            }
            if (!modifierSuspended && !modifierSuppressUntilRelease && fnLock.Read())
            {
                modifierSuspended = true;
                await fnLock.SetAsync(false);
            }
            else if (modifierSuspended && fnLock.Read())
            {
                modifierSuspended = false;
                modifierSuppressUntilRelease = true;
            }
        }
        finally { changes.Release(); }
    }

    internal async Task SetChargeAsync(LenovoEnergy.ChargeMode mode)
    {
        await changes.WaitAsync();
        try
        {
            RequireAdministrator();
            originalCharge ??= await ReadChargeCoreAsync();
            await helper.SendAsync("set-charge", mode.ToString());
        }
        finally { changes.Release(); }
    }

    internal async Task SetModeAsync(int mode)
    {
        await changes.WaitAsync();
        try
        {
            RequireAdministrator();
            RequirePowerForPerformance(mode);
            if (originalMode is null)
            {
                var current = await ReadLenovoCoreAsync();
                if (current.Model != "82K2" || current.Support <= 0 || current.Mode is < 1 or > 3)
                    throw new InvalidOperationException("The current Lenovo performance mode is unavailable.");
                originalMode = current.Mode;
            }
            await helper.SendAsync("set-mode", mode.ToString());
        }
        finally { changes.Release(); }
    }

    internal async Task SetOverlayAsync(Guid overlay)
    {
        if (overlay != Guid.Empty && overlay != Guid.Parse("961cc777-2547-4f9d-8174-7d86181b8a7a") && overlay != Guid.Parse("ded574b5-45a0-4f42-8737-46345c09c238"))
            throw new InvalidOperationException("Unsupported Windows power mode.");
        await changes.WaitAsync();
        try
        {
            byte source = WindowsPower.CurrentSource();
            if (!originalOverlays.ContainsKey(source)) originalOverlays[source] = WindowsPower.ReadOverlayForSource(source);
            WindowsPower.SetOverlayForSource(source, overlay);
        }
        finally { changes.Release(); }
    }

    internal async Task SetPlanAsync(Guid plan)
    {
        await changes.WaitAsync();
        try
        {
            originalPlan ??= await WindowsPower.ActivePlanIdAsync();
            await WindowsPower.SetPlanAsync(plan);
        }
        finally { changes.Release(); }
    }

    internal async Task SetBoostAsync(Guid expectedPlan, bool ac, bool enabled)
    {
        await changes.WaitAsync();
        try
        {
            Guid plan = await WindowsPower.ActivePlanIdAsync();
            if (plan != expectedPlan) throw new InvalidOperationException("The active power plan changed. Reopen CPU boost to choose a setting.");
            var key = (plan, ac);
            if (!originalBoost.ContainsKey(key)) originalBoost[key] = helper.IsConnected ? uint.Parse((await helper.SendAsync("read-boost", plan: plan, ac: ac))!) : ProcessorBoost.Read(plan, ac);
            if (helper.IsConnected && originalBoost[key] > 6) throw new InvalidOperationException("The current boost policy cannot be restored by the administrator helper.");
            if (helper.IsConnected) await helper.SendAsync("set-boost", enabled ? "1" : "0", plan, ac);
            else await ProcessorBoost.WriteAsync(plan, ac, enabled ? 1u : 0u);
        }
        finally { changes.Release(); }
    }

    internal async Task SetAutomaticPlanAsync(Guid plan)
    {
        await changes.WaitAsync();
        try { await WindowsPower.SetPlanAsync(plan); }
        finally { changes.Release(); }
    }

    internal async Task SetAutomationAsync(bool enabled, Guid? acPlan, Guid? batteryPlan, uint? acRefresh, uint? batteryRefresh, bool? applyStartup)
    {
        await changes.WaitAsync();
        try
        {
            if (enabled)
            {
                var plans = await WindowsPower.ListPlansAsync();
                if ((acPlan is Guid ac && !plans.Any(plan => plan.Id == ac)) || (batteryPlan is Guid battery && !plans.Any(plan => plan.Id == battery)))
                    throw new InvalidOperationException("A selected power plan is unavailable.");
            }
            if (enabled && (acRefresh is not null || batteryRefresh is not null))
            {
                var display = DisplayInformation.WritableSnapshot();
                if (!display.Internal || !display.RegistryMatches || (acRefresh is uint acRate && !display.Rates.Contains(acRate)) || (batteryRefresh is uint batteryRate && !display.Rates.Contains(batteryRate)))
                    throw new InvalidOperationException("A selected internal display refresh rate is unavailable.");
            }
            var settings = preferences.Load();
            preferences.Save(settings with { Enabled = enabled, AcPlan = acPlan, BatteryPlan = batteryPlan, AcRefresh = acRefresh, BatteryRefresh = batteryRefresh, ApplyStartup = applyStartup ?? settings.ApplyStartup });
        }
        finally { changes.Release(); }
    }

    internal async Task DisableAutomationAsync()
    {
        await changes.WaitAsync();
        try { preferences.Save(preferences.Load() with { Enabled = false }); }
        finally { changes.Release(); }
    }

    internal async Task SetPreferencesAsync(bool? apiEnabled, int? apiPort, bool? launchOnLogin, bool? modifierOverride, bool? autoFnLock, bool? advancedMode, string? theme, uint? refreshSeconds, bool? rememberPage = null, string? lastPage = null,
        bool? monitorCpu = null, bool? monitorGpu = null, bool? monitorBattery = null, bool? monitorThermal = null, bool? backgroundMonitoring = null)
    {
        if (apiPort is < 1024 or > 65535) throw new ArgumentOutOfRangeException(nameof(apiPort));
        if (refreshSeconds is < 3 or > 60) throw new ArgumentOutOfRangeException(nameof(refreshSeconds));
        if (theme is { Length: > 64 }) throw new ArgumentOutOfRangeException(nameof(theme));
        if (lastPage is not null)
            lastPage = Navigation.Pages.FirstOrDefault(page => string.Equals(page.Name, lastPage, StringComparison.OrdinalIgnoreCase))?.Name
                ?? throw new ArgumentException("Unknown page.", nameof(lastPage));
        await changes.WaitAsync();
        try
        {
            var settings = preferences.Load();
            if (launchOnLogin is bool login) preferences.SetLoginEnabled(login);
            if (modifierOverride == false && modifierSuspended)
            {
                await fnLock.SetAsync(true);
                modifierSuspended = false;
                modifierSuppressUntilRelease = true;
            }
            if (autoFnLock == false) await DeactivateAutoFnLockedAsync();
            if (apiEnabled is not null || apiPort is not null || modifierOverride is not null || autoFnLock is not null || advancedMode is not null || theme is not null || refreshSeconds is not null || rememberPage is not null || lastPage is not null || monitorCpu is not null || monitorGpu is not null || monitorBattery is not null || monitorThermal is not null || backgroundMonitoring is not null)
                preferences.Save(settings with { ApiEnabled = apiEnabled ?? settings.ApiEnabled, ApiPort = apiPort ?? settings.ApiPort, ModifierOverride = modifierOverride ?? settings.ModifierOverride, AutoFnLock = autoFnLock ?? settings.AutoFnLock, AdvancedMode = advancedMode ?? settings.AdvancedMode, Theme = theme ?? settings.Theme, RefreshSeconds = refreshSeconds ?? settings.RefreshSeconds, RememberPage = rememberPage ?? settings.RememberPage, LastPage = (rememberPage ?? settings.RememberPage) ? lastPage ?? settings.LastPage : settings.LastPage, MonitorCpu = monitorCpu ?? settings.MonitorCpu, MonitorGpu = monitorGpu ?? settings.MonitorGpu, MonitorBattery = monitorBattery ?? settings.MonitorBattery, MonitorThermal = monitorThermal ?? settings.MonitorThermal, BackgroundMonitoring = backgroundMonitoring ?? settings.BackgroundMonitoring });
            if (modifierOverride is bool modifier) ModifierChanged?.Invoke(modifier);
            if (autoFnLock is bool auto) AutoFnChanged?.Invoke(auto);
            if (advancedMode is not null || monitorCpu is not null || monitorGpu is not null || monitorBattery is not null || monitorThermal is not null || backgroundMonitoring is not null) BackgroundMonitoringChanged?.Invoke();
        }
        finally { changes.Release(); }
    }

    internal async Task ResetPreferencesAsync()
    {
        await changes.WaitAsync();
        try
        {
            var settings = preferences.Load();
            await DeactivateAutoFnLockedAsync();
            if (modifierSuspended)
            {
                await fnLock.SetAsync(true);
                modifierSuspended = false;
                modifierSuppressUntilRelease = true;
            }
            preferences.SetLoginEnabled(false);
            preferences.Save(new PowerAutomation.Settings(ApiEnabled: settings.ApiEnabled, ApiPort: settings.ApiPort));
            ModifierChanged?.Invoke(false);
            AutoFnChanged?.Invoke(false);
            BackgroundMonitoringChanged?.Invoke();
        }
        finally { changes.Release(); }
    }

    internal async Task RestoreAsync()
    {
        await changes.WaitAsync();
        try
        {
            if (autoFnActive)
            {
                await DeactivateAutoFnLockedAsync();
                if (mediaDetected) autoFnSuppressed = true;
            }
            if (modifierSuspended)
            {
                await fnLock.SetAsync(true);
                modifierSuspended = false;
                modifierSuppressUntilRelease = true;
            }
            if (originalFn is bool fn) { await fnLock.SetAsync(fn); originalFn = null; }
            if (originalCharge is LenovoEnergy.ChargeMode charge)
            {
                RequireAdministrator();
                await helper.SendAsync("set-charge", charge.ToString());
                originalCharge = null;
            }
            if (originalMode is int mode)
            {
                RequireAdministrator();
                RequirePowerForPerformance(mode);
                await helper.SendAsync("set-mode", mode.ToString());
                originalMode = null;
            }
            foreach (var entry in originalOverlays.ToArray())
            {
                WindowsPower.SetOverlayForSource(entry.Key, entry.Value);
                originalOverlays.Remove(entry.Key);
            }
            if (originalPlan is Guid plan) { await WindowsPower.SetPlanAsync(plan); originalPlan = null; }
            foreach (var entry in originalBoost.ToArray())
            {
                if (helper.IsConnected) await helper.SendAsync("set-boost", entry.Value.ToString(), entry.Key.Plan, entry.Key.Ac);
                else await ProcessorBoost.WriteAsync(entry.Key.Plan, entry.Key.Ac, entry.Value);
                originalBoost.Remove(entry.Key);
            }
        }
        finally { changes.Release(); }
    }

    private static void RequirePowerForPerformance(int mode)
    {
        if (mode == 3 && GetPowerStatus()?.Source != 1)
            throw new InvalidOperationException("Connect AC power before selecting Performance mode.");
    }

    private void RequireAdministrator()
    {
        if (!helper.IsConnected) throw new InvalidOperationException("Unlock administrator access before changing Lenovo controls.");
    }
}

internal interface IFnLock
{
    bool Read();
    Task SetAsync(bool enabled);
}

internal sealed class LenovoFnLock(PrivilegedHelper helper) : IFnLock
{
    public bool Read() => helper.IsConnected ? bool.Parse(helper.SendAsync("read-fn").GetAwaiter().GetResult()!) : LenovoEnergy.ReadFnLock();
    public Task SetAsync(bool enabled) => helper.IsConnected ? helper.SendAsync("set-fn", enabled.ToString()) : throw new InvalidOperationException("Unlock administrator access before changing Fn Lock.");
}
