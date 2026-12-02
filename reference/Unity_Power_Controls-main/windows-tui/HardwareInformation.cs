using System.Diagnostics;
using System.Text;
using System.Text.Json;
using Singularity.Client;

internal static class HardwareInformation
{
    private const string SystemInfoScript = """
        $result = @{manufacturer=$null; model=$null; bios=$null; cpu=$null; cpuFrequencyMhz=$null; graphics=@(); thermalZonesC=@()}
        try { $c=Get-CimInstance Win32_ComputerSystem -ErrorAction Stop; $result.manufacturer=$c.Manufacturer; $result.model=$c.Model } catch { }
        try { $result.bios=(Get-CimInstance Win32_BIOS -ErrorAction Stop).SMBIOSBIOSVersion } catch { }
        try { if ($includeCpuSensors) { $p=Get-CimInstance Win32_Processor -ErrorAction Stop | Select-Object -First 1; if ($p.CurrentClockSpeed -gt 0) { $result.cpuFrequencyMhz=[double]$p.CurrentClockSpeed } } else { $p=Get-CimInstance Win32_Processor -Property Name -ErrorAction Stop | Select-Object -First 1 }; $result.cpu=$p.Name } catch { }
        try { $result.graphics=@(Get-CimInstance Win32_PnPEntity -Filter "PNPClass = 'Display'" -ErrorAction Stop | Where-Object { $_.Present -and $_.Name } | ForEach-Object { [string]$_.Name }) } catch { }
        if ($includeThermalSensors) { try { $result.thermalZonesC=@(Get-CimInstance -Namespace root/wmi -ClassName MSAcpi_ThermalZoneTemperature -ErrorAction Stop | Where-Object { $_.CurrentTemperature -gt 0 -and $_.CurrentTemperature -lt 5000 } | ForEach-Object { [math]::Round(($_.CurrentTemperature / 10.0) - 273.15, 1) }) } catch { } }
        $result | ConvertTo-Json -Compress -Depth 4
        """;
    internal sealed record SystemHardware(string? Manufacturer, string? Model, string? Bios, string? Cpu, double? CpuFrequencyMhz, string[]? Graphics, double[]? ThermalZonesC);
    private const string Script = """
        $ErrorActionPreference = 'Stop'
        $computer = Get-CimInstance Win32_ComputerSystem
        $bios = Get-CimInstance Win32_BIOS
        $cpu = Get-CimInstance Win32_Processor | Select-Object -First 1
        $gpus = Get-CimInstance Win32_PnPEntity -Filter "PNPClass = 'Display'" | Where-Object { $_.Present }
        Write-Output ('Manufacturer: ' + $computer.Manufacturer)
        Write-Output ('Model: ' + $computer.Model)
        Write-Output ('BIOS: ' + $bios.SMBIOSBIOSVersion)
        Write-Output ('CPU: ' + $cpu.Name)
        if ($null -ne $cpu.CurrentClockSpeed) {
            Write-Output ('Reported CPU frequency: ' + $cpu.CurrentClockSpeed + ' MHz (WMI)')
        }
        foreach ($gpu in $gpus) { Write-Output ('Graphics: ' + $gpu.Name) }
        try {
            $zones = @(Get-CimInstance -Namespace root/wmi -ClassName MSAcpi_ThermalZoneTemperature -ErrorAction Stop)
            if ($zones.Count -eq 0) { Write-Output 'Thermal zones: unavailable' }
            foreach ($zone in $zones) {
                if ($zone.CurrentTemperature -gt 0) {
                    Write-Output ('Thermal zone: ' + [math]::Round(($zone.CurrentTemperature / 10.0) - 273.15, 1) + ' C (ACPI WMI)')
                }
            }
        } catch { Write-Output 'Thermal zones: unavailable' }
        """;

    private const string SensorsScript = """
        $ErrorActionPreference = 'Stop'
        $cpu = @{value=$null; unit='MHz'; source='Win32_Processor WMI'; reason='CPU frequency unavailable'}
        $thermal = @{value=$null; unit='C'; source='ACPI thermal zone WMI'; reason='Thermal sensor unavailable'}
        if ($includeCpuSensors) { try {
            $processor = Get-CimInstance Win32_Processor | Select-Object -First 1
            if ($processor.CurrentClockSpeed -gt 0) { $cpu.value = [double]$processor.CurrentClockSpeed; $cpu.reason = $null }
        } catch { } } else { $cpu.reason='CPU monitoring disabled' }
        if ($includeThermalSensors) { try {
            $zone = Get-CimInstance -Namespace root/wmi -ClassName MSAcpi_ThermalZoneTemperature | Where-Object { $_.CurrentTemperature -gt 0 -and $_.CurrentTemperature -lt 5000 } | Select-Object -First 1
            if ($zone) { $thermal.value = [math]::Round(($zone.CurrentTemperature / 10.0) - 273.15, 1); $thermal.reason = $null }
        } catch { } } else { $thermal.reason='Thermal monitoring disabled' }
        @{cpu=$cpu; thermal=$thermal} | ConvertTo-Json -Compress -Depth 3
        """;

    internal sealed record Metric(double? Value, string Unit, string Source, string? Reason);
    internal sealed record Sensors(Metric Cpu, Metric Thermal);
    private static readonly JsonSerializerOptions Json = new() { PropertyNameCaseInsensitive = true };

    internal static async Task<AgentHardware> ReadReportAsync(Func<Task<SystemHardware>>? systemReader = null, Func<BatteryInformation.Reading?>? batteryReader = null,
        bool includeCpuSensors = true, bool includeGpuSensors = true, bool includeBattery = true, bool includeThermalSensors = true)
    {
        SystemHardware? system = null;
        AgentBatteryDetails? battery = null;
        string? systemError = null, batteryError = null;
        try { system = systemReader is null ? await ReadSystemAsync(includeCpuSensors, includeThermalSensors) : await systemReader(); }
        catch (Exception) { systemError = "Windows hardware information unavailable"; }
        try
        {
            var value = includeBattery ? (batteryReader ?? BatteryInformation.Read)() : null;
            if (value is null) batteryError = includeBattery ? "Battery details unavailable" : "Battery monitoring disabled";
            else
            {
                double? health = value.Design is > 0 && value.Full is > 0 ? 100.0 * value.Full.Value / value.Design.Value : null;
                double? power = !value.Relative && value.Rate is int rate ? rate / 1000.0 : null;
                battery = new(value.Design, value.Full, value.Cycles, value.Relative, health, power);
            }
        }
        catch (Exception) { batteryError = "Battery details unavailable"; }
        double? frequency = includeCpuSensors ? system?.CpuFrequencyMhz : null;
        var thermal = includeThermalSensors ? system?.ThermalZonesC ?? [] : [];
        return new(system?.Manufacturer, system?.Model, system?.Bios, system?.Cpu, frequency,
            system?.Graphics ?? [], thermal, battery, systemError, batteryError,
            includeCpuSensors ? frequency is null ? "CPU frequency unavailable" : null : "CPU monitoring disabled",
            includeThermalSensors ? thermal.Length == 0 ? "Thermal sensors unavailable" : null : "Thermal monitoring disabled", includeGpuSensors);
    }

    private static async Task<SystemHardware> ReadSystemAsync(bool includeCpu, bool includeThermal)
    {
        string options = $"$includeCpuSensors=${(includeCpu ? "true" : "false")}; $includeThermalSensors=${(includeThermal ? "true" : "false")};\n";
        return JsonSerializer.Deserialize<SystemHardware>(await RunAsync(options + SystemInfoScript), Json) ?? throw new InvalidOperationException("Invalid hardware report.");
    }

    internal static async Task ShowAsync()
    {
        Console.Clear();
        Console.WriteLine("HARDWARE INFORMATION\n");
        try { Console.WriteLine(await ReadAsync()); }
        catch (Exception ex) { Console.WriteLine($"Hardware information unavailable: {ex.Message}"); }
        Console.WriteLine("Press any key to return.");
        Console.ReadKey(true);
    }

    internal static async Task<string> ReadAsync()
    {
        var text = await RunAsync(Script);
        var battery = BatteryInformation.Read();
        if (battery is null) return text + "Battery details: unavailable\n";
        var unit = battery.Relative ? "relative units" : "mWh";
        if (battery.Design is uint design && battery.Full is uint full && design > 0 && full > 0)
            text += $"Battery design capacity: {design} {unit}\nBattery full capacity: {full} {unit}\nBattery health: {100.0 * full / design:0.0}% (calculated)\n";
        if (battery.Cycles is uint cycles) text += $"Battery cycles: {cycles}\n";
        return text + await ReadBatteryPowerAsync() + "\n";
    }
    internal static Task<Metric> ReadBatteryPowerMetricAsync()
    {
        var battery = BatteryInformation.Read();
        var value = battery is { Relative: false, Rate: int rate } ? rate / 1000.0 : (double?)null;
        return Task.FromResult(new Metric(value, "W", "Windows battery class driver", value.HasValue ? null : "Battery power unavailable"));
    }
    internal static async Task<Sensors> ReadSensorsAsync(bool includeCpu = true, bool includeThermal = true)
    {
        if (!includeCpu && !includeThermal) return new(new(null, "MHz", "Win32_Processor WMI", "CPU monitoring disabled"), new(null, "C", "ACPI thermal zone WMI", "Thermal monitoring disabled"));
        string options = $"$includeCpuSensors=${(includeCpu ? "true" : "false")}; $includeThermalSensors=${(includeThermal ? "true" : "false")};\n";
        return JsonSerializer.Deserialize<Sensors>(await RunAsync(options + SensorsScript), Json) ?? throw new InvalidOperationException("Sensor readings unavailable.");
    }
    internal static async Task<string> ReadBatteryPowerAsync()
    {
        var metric = await ReadBatteryPowerMetricAsync();
        return metric.Value is double watts ? $"Battery power: {watts:0.##} W (battery class driver)" : $"Battery power: {metric.Reason}";
    }

    private static async Task<string> RunAsync(string script)
    {
        try
        {
            var start = new ProcessStartInfo(Path.Combine(Environment.SystemDirectory, "WindowsPowerShell", "v1.0", "powershell.exe"))
            {
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                UseShellExecute = false,
                CreateNoWindow = true
            };
            start.ArgumentList.Add("-NoProfile");
            start.ArgumentList.Add("-NonInteractive");
            start.ArgumentList.Add("-EncodedCommand");
            start.ArgumentList.Add(Convert.ToBase64String(Encoding.Unicode.GetBytes(script)));
            start.Environment["PSModulePath"] = Path.Combine(Environment.SystemDirectory, "WindowsPowerShell", "v1.0", "Modules");
            using var process = Process.Start(start) ?? throw new InvalidOperationException("Could not start PowerShell.");
            var output = process.StandardOutput.ReadToEndAsync();
            var error = process.StandardError.ReadToEndAsync();
            using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(15));
            try { await process.WaitForExitAsync(timeout.Token); }
            catch (OperationCanceledException) { process.Kill(true); throw new TimeoutException("Hardware query timed out."); }
            if (process.ExitCode != 0) throw new InvalidOperationException((await error).Trim());
            return await output;
        }
        catch (Exception ex) { throw new InvalidOperationException("Could not read Windows hardware information.", ex); }
    }
}
