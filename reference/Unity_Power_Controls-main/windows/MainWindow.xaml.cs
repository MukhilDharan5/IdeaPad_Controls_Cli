using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text.Json;
using System.Text.RegularExpressions;
using System.Windows;
using System.Windows.Threading;

namespace Singularity.Windows;

public partial class MainWindow : Window
{
    [StructLayout(LayoutKind.Sequential)]
    private struct PowerStatus
    {
        public byte ACLineStatus, BatteryFlag, BatteryLifePercent, SystemStatusFlag;
        public uint BatteryLifeTime, BatteryFullLifeTime;
    }
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool GetSystemPowerStatus(out PowerStatus status);
    private readonly DispatcherTimer timer = new() { Interval = TimeSpan.FromSeconds(10) };
    private sealed record Plan(Guid Id, string Name);
    private sealed record AutomationSettings(bool Enabled, Guid? AcPlan, Guid? BatteryPlan);
    private static readonly string SettingsPath = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "SingularityControlCenter", "windows-settings.json");
    private AutomationSettings automation = new(false, null, null);
    private byte? previousSource;
    private bool loadingSettings = true;
    private bool automationRunning;
    private static readonly Regex PlanPattern = new(@"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})\s+\((.+)\)", RegexOptions.Compiled);

    public MainWindow()
    {
        InitializeComponent();
        timer.Tick += async (_, _) => { RefreshBattery(); await CheckPowerSourceAsync(); };
        Loaded += async (_, _) => { LoadAutomationSettings(); RefreshBattery(); timer.Start(); await Task.WhenAll(LoadPlansAsync(), RefreshLenovoAsync()); await RefreshEnergyAsync(); };
        Closed += (_, _) => timer.Stop();
    }

    private void RefreshBattery()
    {
        if (!GetSystemPowerStatus(out var s)) { BatteryText.Text = "Battery status unavailable"; return; }
        var charge = s.BatteryLifePercent <= 100 ? $"{s.BatteryLifePercent}%" : "Charge unavailable";
        var source = s.ACLineStatus switch { 0 => "On battery", 1 => "Plugged in", _ => "Power source unavailable" };
        BatteryText.Text = (s.BatteryFlag != 255 && (s.BatteryFlag & 128) != 0) ? "No battery detected" : $"{charge} · {source}";
    }

    private async Task RefreshPlanAsync()
    {
        try
        {
            var result = await RunPowerCfgAsync("/getactivescheme");
            PlanText.Text = result.Code == 0 && !string.IsNullOrWhiteSpace(result.Output) ? result.Output.Trim() : "Power plan unavailable";
            var match = PlanPattern.Match(result.Output);
            if (match.Success && Guid.TryParse(match.Groups[1].Value, out var active))
                Plans.SelectedItem = (Plans.ItemsSource as IEnumerable<Plan>)?.FirstOrDefault(plan => plan.Id == active);
        }
        catch (Exception) { PlanText.Text = "Power plan unavailable"; }
    }

    private static async Task<(int Code, string Output)> RunPowerCfgAsync(string arguments)
    {
        using var process = Process.Start(new ProcessStartInfo("powercfg.exe", arguments) { RedirectStandardOutput = true, RedirectStandardError = true, UseShellExecute = false, CreateNoWindow = true }) ?? throw new InvalidOperationException("Could not start powercfg.");
        var stdout = process.StandardOutput.ReadToEndAsync();
        var stderr = process.StandardError.ReadToEndAsync();
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(15));
        try { await process.WaitForExitAsync(timeout.Token); }
        catch (OperationCanceledException) { process.Kill(true); throw new TimeoutException("Windows power plan query timed out."); }
        return (process.ExitCode, (await stdout) + (await stderr));
    }

    private async Task LoadPlansAsync()
    {
        try
        {
            var result = await RunPowerCfgAsync("/list");
            if (result.Code != 0) throw new InvalidOperationException(result.Output.Trim());
            var plans = PlanPattern.Matches(result.Output).Select(m => new Plan(Guid.Parse(m.Groups[1].Value), m.Groups[2].Value)).ToList();
            Plans.ItemsSource = plans;
            AcPlan.ItemsSource = plans;
            BatteryPlan.ItemsSource = plans;
            AcPlan.SelectedItem = plans.FirstOrDefault(plan => plan.Id == automation.AcPlan);
            BatteryPlan.SelectedItem = plans.FirstOrDefault(plan => plan.Id == automation.BatteryPlan);
            AutomationEnabled.IsChecked = automation.Enabled;
            loadingSettings = false;
            AutomationStatus.Text = automation.Enabled ? "Waiting for a power source change." : "Automation is off.";
            ApplyPlan.IsEnabled = plans.Count > 0;
            if (plans.Count == 0) PlanError.Text = "No power plans could be read.";
            await RefreshPlanAsync();
        }
        catch (Exception ex) { ApplyPlan.IsEnabled = false; PlanError.Text = ex.Message; }
    }

    private void LoadAutomationSettings()
    {
        try
        {
            if (File.Exists(SettingsPath))
                automation = JsonSerializer.Deserialize<AutomationSettings>(File.ReadAllText(SettingsPath)) ?? automation;
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException)
        {
            AutomationStatus.Text = $"Could not load automation settings: {ex.Message}";
        }
    }

    private void AutomationChanged(object sender, RoutedEventArgs e)
    {
        if (loadingSettings) return;
        automation = new(AutomationEnabled.IsChecked == true, (AcPlan.SelectedItem as Plan)?.Id, (BatteryPlan.SelectedItem as Plan)?.Id);
        previousSource = null;
        try
        {
            Directory.CreateDirectory(Path.GetDirectoryName(SettingsPath)!);
            File.WriteAllText(SettingsPath, JsonSerializer.Serialize(automation));
            AutomationStatus.Text = automation.Enabled ? "Waiting for a power source change." : "Automation is off.";
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            AutomationStatus.Text = $"Could not save automation settings: {ex.Message}";
        }
    }

    private async Task CheckPowerSourceAsync()
    {
        if (!automation.Enabled || automationRunning || !GetSystemPowerStatus(out var status)) return;
        var oldSource = previousSource;
        var (source, target) = PowerSourceRules.Evaluate(oldSource, status.ACLineStatus, automation.AcPlan, automation.BatteryPlan);
        previousSource = source;
        if (source is null || oldSource is null || oldSource == source) return;
        if (target is null) { AutomationStatus.Text = "No plan selected for this power source; keeping the current plan."; return; }
        automationRunning = true;
        try
        {
            var result = await RunPowerCfgAsync($"/setactive {target.Value:D}");
            if (result.Code != 0) throw new InvalidOperationException(result.Output.Trim());
            var active = await RunPowerCfgAsync("/getactivescheme");
            if (active.Code != 0 || !active.Output.Contains(target.Value.ToString(), StringComparison.OrdinalIgnoreCase))
                throw new InvalidOperationException("Windows did not confirm the selected plan.");
            AutomationStatus.Text = "Power source changed; selected plan applied.";
            await RefreshPlanAsync();
        }
        catch (Exception ex) { AutomationStatus.Text = $"Could not apply the power source rule: {ex.Message}"; }
        finally { automationRunning = false; }
    }

    private async void ApplyPlan_Click(object sender, RoutedEventArgs e)
    {
        if (Plans.SelectedItem is not Plan plan) return;
        ApplyPlan.IsEnabled = false;
        PlanError.Text = "";
        try
        {
            var result = await RunPowerCfgAsync($"/setactive {plan.Id:D}");
            if (result.Code != 0) throw new InvalidOperationException(result.Output.Trim());
            var active = await RunPowerCfgAsync("/getactivescheme");
            if (active.Code != 0 || !active.Output.Contains(plan.Id.ToString(), StringComparison.OrdinalIgnoreCase)) throw new InvalidOperationException("Windows did not confirm the selected plan.");
            await RefreshPlanAsync();
        }
        catch (Exception ex) { PlanError.Text = ex.Message; }
        finally { ApplyPlan.IsEnabled = true; }
    }

    private async Task RefreshLenovoAsync()
    {
        try
        {
            var s = await LenovoHardware.ReadAsync();
            var name = s.Mode switch { 1 => "Quiet", 2 => "Balanced", 3 => "Performance", _ => $"Unknown ({s.Mode})" };
            LenovoStatus.Text = $"{s.Model} · {name}";
            ApplyLenovo.IsEnabled = s.Model == "82K2" && s.Support > 0 && s.Mode is >= 1 and <= 3;
            if (s.Mode is >= 1 and <= 3) LenovoModes.SelectedIndex = s.Mode - 1;
            LenovoError.Text = ApplyLenovo.IsEnabled ? "" : "This Lenovo interface is unavailable or the model is unsupported.";
        }
        catch (Exception ex) { ApplyLenovo.IsEnabled = false; LenovoStatus.Text = "Lenovo interface unavailable"; LenovoError.Text = ex.Message; }
    }

    private async void ApplyLenovo_Click(object sender, RoutedEventArgs e)
    {
        var mode = LenovoModes.SelectedIndex + 1;
        if (mode == 3 && (!GetSystemPowerStatus(out var status) || status.ACLineStatus != 1)) { LenovoError.Text = "Connect AC power before selecting Performance mode."; return; }
        ApplyLenovo.IsEnabled = false;
        LenovoError.Text = "";
        try { await LenovoHardware.SetModeAsync(mode); await RefreshLenovoAsync(); }
        catch (Exception ex) { await RefreshLenovoAsync(); LenovoError.Text = ex.Message; }
    }

    private async Task RefreshEnergyAsync()
    {
        try
        {
            if (await LenovoHardware.ReadModelAsync() != "82K2") throw new InvalidOperationException("This model is not supported.");
            var charge = await Task.Run(LenovoEnergy.ReadChargeMode);
            ChargeStatus.Text = $"Current charging mode: {charge}";
            ChargeModes.SelectedIndex = (int)charge;
            ApplyCharge.IsEnabled = true;
            ChargeError.Text = "";
        }
        catch (Exception ex) { ChargeStatus.Text = "Charging mode unavailable"; ChargeError.Text = ex.Message; ApplyCharge.IsEnabled = false; }
        try
        {
            if (await LenovoHardware.ReadModelAsync() != "82K2") throw new InvalidOperationException("This model is not supported.");
            var enabled = await Task.Run(LenovoEnergy.ReadFnLock);
            FnStatus.Text = enabled ? "Fn Lock is on" : "Fn Lock is off";
            ToggleFn.Tag = enabled;
            ToggleFn.IsEnabled = true;
            FnError.Text = "";
        }
        catch (Exception ex) { FnStatus.Text = "Fn Lock unavailable"; FnError.Text = ex.Message; ToggleFn.IsEnabled = false; }
    }
    private async void ApplyCharge_Click(object sender, RoutedEventArgs e)
    {
        ApplyCharge.IsEnabled = false; ChargeError.Text = "";
        string? error = null;
        try { await LenovoEnergy.SetChargeModeAsync((LenovoEnergy.ChargeMode)ChargeModes.SelectedIndex); }
        catch (Exception ex) { error = ex.Message; }
        await RefreshEnergyAsync();
        if (error is not null) ChargeError.Text = error;
    }
    private async void ToggleFn_Click(object sender, RoutedEventArgs e)
    {
        ToggleFn.IsEnabled = false; FnError.Text = "";
        string? error = null;
        try { await LenovoEnergy.SetFnLockAsync(!await Task.Run(LenovoEnergy.ReadFnLock)); }
        catch (Exception ex) { error = ex.Message; }
        await RefreshEnergyAsync();
        if (error is not null) FnError.Text = error;
    }
}
