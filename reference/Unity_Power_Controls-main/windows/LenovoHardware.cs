using System.Diagnostics;
using System.IO;
using System.Text;
using System.Text.Json;

namespace Singularity.Windows;

// Uses fixed PowerShell scripts; no user-provided text is passed to the shell.
internal static class LenovoHardware
{
    internal sealed record Snapshot(string Model, int Support, int Mode);
    private const string ModelScript = "(Get-CimInstance Win32_ComputerSystem -ErrorAction Stop).Model";
    private const string ReadScript = """
        $ErrorActionPreference='Stop'
        $model=(Get-CimInstance Win32_ComputerSystem).Model
        $g=Get-CimInstance -Namespace root/wmi -ClassName LENOVO_GAMEZONE_DATA | Where-Object Active | Select-Object -First 1
        if (-not $g) { throw 'Lenovo Game Zone interface is unavailable.' }
        $support=Invoke-CimMethod -InputObject $g -MethodName IsSupportSmartFan
        $mode=Invoke-CimMethod -InputObject $g -MethodName GetSmartFanMode
        if ($null -eq $support.Data -or $null -eq $mode.Data) { throw 'Lenovo firmware did not return a valid response.' }
        @{Model=$model;Support=[int]$support.Data;Mode=[int]$mode.Data} | ConvertTo-Json -Compress
        """;
    private static async Task<string> RunAsync(string script)
    {
        var encoded = Convert.ToBase64String(Encoding.Unicode.GetBytes(script));
        string powerShell = Path.Combine(Environment.SystemDirectory, "WindowsPowerShell", "v1.0", "powershell.exe");
        var start = new ProcessStartInfo(powerShell) { ArgumentList = { "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded }, RedirectStandardOutput = true, RedirectStandardError = true, UseShellExecute = false, CreateNoWindow = true };
        start.Environment["PSModulePath"] = Path.Combine(Environment.SystemDirectory, "WindowsPowerShell", "v1.0", "Modules");
        using var p = Process.Start(start) ?? throw new InvalidOperationException("Could not start Windows PowerShell.");
        var output = p.StandardOutput.ReadToEndAsync();
        var error = p.StandardError.ReadToEndAsync();
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(15));
        try { await p.WaitForExitAsync(timeout.Token); }
        catch (OperationCanceledException) { p.Kill(true); throw new TimeoutException("Lenovo hardware query timed out."); }
        var text = await output;
        if (p.ExitCode != 0) throw new InvalidOperationException((await error).Trim());
        return text;
    }
    internal static async Task<Snapshot> ReadAsync() => JsonSerializer.Deserialize<Snapshot>(await RunAsync(ReadScript), new JsonSerializerOptions { PropertyNameCaseInsensitive = true }) ?? throw new InvalidOperationException("Invalid Lenovo hardware response.");
    internal static async Task<string> ReadModelAsync() => (await RunAsync(ModelScript)).Trim();
    internal static Task SetModeAsync(int mode) => SetModeAsync(mode, ReadAsync, WriteModeAsync, Task.Delay);

    internal static async Task SetModeAsync(int mode, Func<Task<Snapshot>> read, Func<int, Task> write, Func<int, Task> delay)
    {
        if (mode is < 1 or > 3) throw new ArgumentOutOfRangeException(nameof(mode));
        var current = await read();
        if (!string.Equals(current.Model, "82K2", StringComparison.OrdinalIgnoreCase) || current.Support <= 0 || current.Mode is < 1 or > 3)
            throw new InvalidOperationException("Lenovo performance modes are unavailable on this device.");
        if (current.Mode == mode) return;
        await write(mode);
        for (var i = 0; i < 10; i++)
        {
            await delay(250);
            var confirmed = await read();
            if (!string.Equals(confirmed.Model, "82K2", StringComparison.OrdinalIgnoreCase) || confirmed.Support <= 0)
                throw new InvalidOperationException("Lenovo performance mode availability changed during the operation.");
            if (confirmed.Mode == mode) return;
        }
        throw new InvalidOperationException("The firmware did not confirm the requested mode.");
    }

    private static async Task WriteModeAsync(int mode)
    {
        // These integer values are defined by Lenovo's Game Zone interface.
        var script = """
            $ErrorActionPreference='Stop'
            if ((Get-CimInstance Win32_ComputerSystem).Model -ne '82K2') { throw 'This computer is not the supported 82K2 model.' }
            $g=Get-CimInstance -Namespace root/wmi -ClassName LENOVO_GAMEZONE_DATA | Where-Object Active | Select-Object -First 1
            if (-not $g -or (Invoke-CimMethod -InputObject $g -MethodName IsSupportSmartFan).Data -le 0) { throw 'Lenovo performance modes are unavailable.' }
            """ + $"\n$result=Invoke-CimMethod -InputObject $g -MethodName SetSmartFanMode -Arguments @{{Data=[int]{mode}}}\n" + """
            # The resulting mode is verified below; Lenovo's WMI return value is not a success boolean.
            """;
        await RunAsync(script);
    }
}
