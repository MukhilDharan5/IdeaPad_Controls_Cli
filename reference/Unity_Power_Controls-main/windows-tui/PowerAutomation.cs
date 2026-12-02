using System.Text.Json;
using Microsoft.Win32;

internal static class PowerAutomation
{
    internal sealed record Settings(bool Enabled = false, Guid? AcPlan = null, Guid? BatteryPlan = null, bool ApiEnabled = false, int ApiPort = 8765, bool ModifierOverride = false,
        uint? AcRefresh = null, uint? BatteryRefresh = null, bool ApplyStartup = false, bool AutoFnLock = false,
        bool AdvancedMode = false, string Theme = "", uint RefreshSeconds = 5, bool RememberPage = true, string LastPage = "Performance",
        bool MonitorCpu = true, bool MonitorGpu = true, bool MonitorBattery = true, bool MonitorThermal = true, bool BackgroundMonitoring = false);
    internal sealed record RunOptions(string SemaphoreName, string StopName, string PipeName, ControlService Controls, Func<Settings> ReadSettings);
    private static readonly string DirectoryPath = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "SingularityControlCenter");
    private static readonly string SettingsPath = Path.Combine(DirectoryPath, "tui-automation.json");
    private static readonly string StopEventName = $@"Local\SingularityStopAutomation-{Environment.UserName}";

    internal static Settings Load()
    {
        if (!File.Exists(SettingsPath)) return new Settings();
        return JsonSerializer.Deserialize<Settings>(File.ReadAllText(SettingsPath)) ?? new Settings();
    }

    internal static void Save(Settings settings)
    {
        Directory.CreateDirectory(DirectoryPath);
        var temporary = SettingsPath + ".tmp";
        File.WriteAllText(temporary, JsonSerializer.Serialize(settings));
        File.Move(temporary, SettingsPath, true);
    }

    internal static bool LoginEnabled()
    {
        using var key = Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Run", false);
        return key?.GetValue("SingularityControlCenter") is string;
    }

    internal static void SetLoginEnabled(bool enabled)
    {
        using var key = Registry.CurrentUser.CreateSubKey(@"Software\Microsoft\Windows\CurrentVersion\Run")
            ?? throw new InvalidOperationException("Could not open Windows startup settings.");
        if (!enabled)
        {
            key.DeleteValue("SingularityControlCenter", false);
            return;
        }
        string executable = Path.Combine(AppContext.BaseDirectory, "Singularity.Agent.exe");
        if (!File.Exists(executable)) throw new InvalidOperationException("The background application is missing. Reinstall Singularity.");
        key.SetValue("SingularityControlCenter", $"\"{executable}\" --agent");
    }

    internal static string? MigrateLoginCommand(string existing, string directory)
    {
        string oldCommand = $"\"{Path.Combine(directory, "Singularity.Tui.exe")}\" --agent";
        if (!string.Equals(existing.Trim(), oldCommand, StringComparison.OrdinalIgnoreCase)) return null;
        return $"\"{Path.Combine(directory, "Singularity.Agent.exe")}\" --agent";
    }

    private static void MigrateLoginStartup()
    {
        using var key = Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Run", true);
        if (key?.GetValue("SingularityControlCenter") is not string command) return;
        string? updated = MigrateLoginCommand(command, AppContext.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar));
        if (updated is not null && File.Exists(Path.Combine(AppContext.BaseDirectory, "Singularity.Agent.exe")))
            key.SetValue("SingularityControlCenter", updated);
    }

    internal static async Task RunAsync(RunOptions? options = null)
    {
        using var semaphore = new Semaphore(1, 1, options?.SemaphoreName ?? $@"Local\SingularityPowerAutomation-{Environment.UserName}");
        if (!semaphore.WaitOne(0)) return;
        if (options is null) try { MigrateLoginStartup(); } catch (Exception ex) { WriteError(ex); }
        using var stop = new EventWaitHandle(false, EventResetMode.AutoReset, options?.StopName ?? StopEventName);
        using var cancellation = new CancellationTokenSource();
        var controls = options?.Controls ?? new ControlService();
        var background = new BackgroundMonitor(options?.ReadSettings ?? Load);
        controls.BackgroundMonitoringChanged = background.SettingsChanged;
        var backgroundTask = background.RunAsync(cancellation.Token);
        var server = AgentConnection.ServeAsync(controls, cancellation.Token, options?.PipeName, background);
        var modifier = new ModifierMonitor(controls);
        controls.ModifierChanged = enabled => modifier.Enabled = enabled;
        var modifierTask = modifier.RunAsync(cancellation.Token);
        var media = new MediaMonitor(controls);
        controls.AutoFnChanged = enabled => media.Enabled = enabled;
        var mediaTask = media.RunAsync(cancellation.Token);
        LocalApi? api = null;
        try
        {
            byte? previous = null;
            Settings? previousSettings = null;
            while (true)
            {
                try
                {
                    if (server.IsCompleted)
                    {
                        try { await server; } catch (Exception ex) { WriteError(ex); }
                        server = AgentConnection.ServeAsync(controls, cancellation.Token, options?.PipeName, background);
                    }
                    var settings = options?.ReadSettings() ?? Load();
                    if (api is not null && (!settings.ApiEnabled || api.Port != settings.ApiPort))
                    {
                        await api.DisposeAsync();
                        api = null;
                    }
                    if (api is not null && !api.IsRunning)
                    {
                        await api.DisposeAsync();
                        api = null;
                    }
                    if (settings.ApiEnabled && api is null)
                    {
                        try { api = LocalApi.Start(settings.ApiPort, controls); }
                        catch (Exception ex) { WriteError(ex); }
                    }
                    if (settings != previousSettings)
                    {
                        if (previousSettings is null || settings.Enabled != previousSettings.Enabled || settings.AcPlan != previousSettings.AcPlan || settings.BatteryPlan != previousSettings.BatteryPlan || settings.AcRefresh != previousSettings.AcRefresh || settings.BatteryRefresh != previousSettings.BatteryRefresh || settings.ApplyStartup != previousSettings.ApplyStartup)
                            previous = null;
                        if (previousSettings is null || settings.ModifierOverride != previousSettings.ModifierOverride)
                            modifier.Enabled = settings.ModifierOverride;
                        if (previousSettings is null || settings.AutoFnLock != previousSettings.AutoFnLock)
                            media.Enabled = settings.AutoFnLock;
                        previousSettings = settings;
                    }
                    var status = settings.Enabled ? ControlService.GetPowerStatus() : null;
                    if (status is { } power)
                    {
                        var action = PowerRuleEvaluator.Evaluate(previous, power.Source, settings);
                        previous = action.Source;
                        if (action.Triggered && power.SystemStatus == 0)
                        {
                            if (action.Plan is Guid plan)
                            {
                                try { await controls.SetAutomaticPlanAsync(plan); }
                                catch (Exception ex) { WriteError(ex); }
                            }
                            if (action.Refresh is uint refresh)
                            {
                                try { await controls.Display.ApplyAutomaticAsync(refresh); }
                                catch (Exception ex) { WriteError(ex); }
                            }
                        }
                        else if (action.Triggered) WriteError(new InvalidOperationException("Power source rules were skipped because Windows Energy Saver is active or its state is unknown."));
                    }
                }
                catch (Exception ex)
                {
                    WriteError(ex);
                }
                if (await Task.Run(() => stop.WaitOne(TimeSpan.FromSeconds(5)))) return;
            }
        }
        finally
        {
            cancellation.Cancel();
            await backgroundTask;
            await modifierTask;
            await mediaTask;
            if (api is not null) await api.DisposeAsync();
            try { await server; }
            catch (OperationCanceledException) { }
            catch (Exception ex) { WriteError(ex); }
            await controls.Display.DisposeAsync();
            await controls.DisposeHelperAsync();
            semaphore.Release();
        }
    }

    internal static void WriteError(Exception error)
    {
        OperationalLog.Add("error", ErrorText.Format(error));
    }

    internal static void Stop(string? eventName = null)
    {
        try
        {
            using var stop = EventWaitHandle.OpenExisting(eventName ?? StopEventName);
            stop.Set();
        }
        catch (WaitHandleCannotBeOpenedException) { }
    }
}
