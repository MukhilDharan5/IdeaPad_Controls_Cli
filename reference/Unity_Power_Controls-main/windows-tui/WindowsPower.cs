using System.Diagnostics;
using System.Text.RegularExpressions;
using System.Runtime.InteropServices;

internal static class WindowsPower
{
    private static readonly Regex PlanPattern = new(@"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})\s+\((.+)\)", RegexOptions.Compiled);
    internal sealed record Plan(Guid Id, string Name);
    private static readonly Guid Efficiency = Guid.Parse("961cc777-2547-4f9d-8174-7d86181b8a7a");
    private static readonly Guid Performance = Guid.Parse("ded574b5-45a0-4f42-8737-46345c09c238");

    [DllImport("powrprof.dll")]
    private static extern uint PowerGetActualOverlayScheme(out Guid scheme);
    [DllImport("powrprof.dll")]
    private static extern uint PowerGetEffectiveOverlayScheme(out Guid scheme);
    [DllImport("powrprof.dll")]
    private static extern uint PowerSetActiveOverlayScheme(Guid scheme);
    [DllImport("powrprof.dll")]
    private static extern uint PowerGetUserConfiguredACPowerMode(out Guid scheme);
    [DllImport("powrprof.dll")]
    private static extern uint PowerGetUserConfiguredDCPowerMode(out Guid scheme);
    [DllImport("powrprof.dll")]
    private static extern uint PowerSetUserConfiguredACPowerMode(in Guid scheme);
    [DllImport("powrprof.dll")]
    private static extern uint PowerSetUserConfiguredDCPowerMode(in Guid scheme);

    private static readonly Lazy<bool> UserModesAvailable = new(() =>
    {
        if (!OperatingSystem.IsWindowsVersionAtLeast(10, 0, 22000) || !NativeLibrary.TryLoad(Path.Combine(Environment.SystemDirectory, "powrprof.dll"), out var library)) return false;
        try
        {
            return NativeLibrary.TryGetExport(library, "PowerGetUserConfiguredACPowerMode", out _) &&
                   NativeLibrary.TryGetExport(library, "PowerGetUserConfiguredDCPowerMode", out _) &&
                   NativeLibrary.TryGetExport(library, "PowerSetUserConfiguredACPowerMode", out _) &&
                   NativeLibrary.TryGetExport(library, "PowerSetUserConfiguredDCPowerMode", out _);
        }
        finally { NativeLibrary.Free(library); }
    });

    internal static byte CurrentSource()
    {
        byte? source = ControlService.GetPowerStatus()?.Source;
        if (source is not (0 or 1)) throw new InvalidOperationException("The Windows power source is unavailable.");
        return source.Value;
    }

    internal static Guid ReadOverlay() => ReadOverlayForSource(CurrentSource());

    internal static Guid ReadOverlayForSource(byte source)
    {
        if (source > 1) throw new ArgumentOutOfRangeException(nameof(source));
        Guid scheme;
        uint result;
        if (UserModesAvailable.Value)
            result = source == 1 ? PowerGetUserConfiguredACPowerMode(out scheme) : PowerGetUserConfiguredDCPowerMode(out scheme);
        else
        {
            if (CurrentSource() != source) throw new InvalidOperationException("Reconnect the original power source to restore its Windows power mode.");
            result = PowerGetActualOverlayScheme(out scheme);
        }
        if (result != 0) throw new System.ComponentModel.Win32Exception((int)result);
        return scheme;
    }

    internal static string OverlayName(Guid scheme) => scheme == Guid.Empty ? "Balanced" :
        scheme == Efficiency ? "Best efficiency" : scheme == Performance ? "Best performance" : scheme.ToString();

    internal static Guid ReadEffectiveOverlay()
    {
        uint result = PowerGetEffectiveOverlayScheme(out var scheme);
        if (result != 0) throw new System.ComponentModel.Win32Exception((int)result);
        return scheme;
    }

    internal static void SetOverlayForSource(byte source, Guid scheme)
    {
        if (source > 1) throw new ArgumentOutOfRangeException(nameof(source));
        uint result;
        if (UserModesAvailable.Value)
            result = source == 1 ? PowerSetUserConfiguredACPowerMode(scheme) : PowerSetUserConfiguredDCPowerMode(scheme);
        else
        {
            if (CurrentSource() != source) throw new InvalidOperationException("Reconnect the original power source to restore its Windows power mode.");
            result = PowerSetActiveOverlayScheme(scheme);
        }
        if (result != 0) throw new System.ComponentModel.Win32Exception((int)result);
        if (ReadOverlayForSource(source) != scheme) throw new InvalidOperationException("Windows did not confirm the requested power mode.");
    }

    internal static Guid? ChooseOverlay()
    {
        Console.Write("\nChoose 1 Best efficiency, 2 Balanced, 3 Best performance: ");
        if (!int.TryParse(Console.ReadLine(), out int choice) || choice is < 1 or > 3) return null;
        return choice switch { 1 => Efficiency, 2 => Guid.Empty, _ => Performance };
    }

    private static async Task<string> RunAsync(params string[] arguments)
    {
        var start = new ProcessStartInfo(Path.Combine(Environment.SystemDirectory, "powercfg.exe")) { RedirectStandardOutput = true, RedirectStandardError = true, UseShellExecute = false, CreateNoWindow = true };
        foreach (var argument in arguments) start.ArgumentList.Add(argument);
        using var process = Process.Start(start) ?? throw new InvalidOperationException("Could not start powercfg.");
        var output = process.StandardOutput.ReadToEndAsync();
        var error = process.StandardError.ReadToEndAsync();
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(15));
        try { await process.WaitForExitAsync(timeout.Token); }
        catch (OperationCanceledException) { process.Kill(true); throw new TimeoutException("Power plan query timed out."); }
        if (process.ExitCode != 0) throw new InvalidOperationException((await error).Trim());
        return await output;
    }

    internal static async Task<string> ActivePlanAsync() => (await RunAsync("/getactivescheme")).Trim();

    internal static async Task<IReadOnlyList<Plan>> ListPlansAsync()
    {
        var matches = PlanPattern.Matches(await RunAsync("/list"));
        return matches.Select(match => new Plan(Guid.Parse(match.Groups[1].Value), match.Groups[2].Value)).ToArray();
    }

    internal static async Task<Guid> ActivePlanIdAsync()
    {
        var match = PlanPattern.Match(await ActivePlanAsync());
        if (!match.Success) throw new InvalidOperationException("Windows did not return a valid active power plan.");
        return Guid.Parse(match.Groups[1].Value);
    }

    internal static async Task SetPlanAsync(Guid id)
    {
        if (!(await ListPlansAsync()).Any(plan => plan.Id == id))
            throw new InvalidOperationException("The selected power plan is unavailable.");
        await RunAsync("/setactive", id.ToString("D"));
        if (await ActivePlanIdAsync() != id)
            throw new InvalidOperationException("Windows did not confirm the power plan change.");
    }

    internal static async Task<Guid?> ChoosePlanAsync()
    {
        var plans = await ListPlansAsync();
        if (plans.Count == 0) throw new InvalidOperationException("No Windows power plans were found.");
        for (int i = 0; i < plans.Count; i++) Console.WriteLine($"{i + 1}. {plans[i].Name}");
        Console.Write("Choose a plan: ");
        if (!int.TryParse(Console.ReadLine(), out int choice) || choice < 1 || choice > plans.Count) return null;
        return plans[choice - 1].Id;
    }
}
