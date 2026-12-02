using System.Diagnostics;
using System.Runtime.InteropServices;

internal static class AgentLauncher
{
    internal static readonly string UiMutexName = $@"Local\SingularityTerminal-{Environment.UserName}";
    internal static void Start()
    {
        string executable = Path.Combine(AppContext.BaseDirectory, "Singularity.Agent.exe");
        if (!File.Exists(executable)) throw new InvalidOperationException("The background application is missing. Reinstall Singularity.");
        var start = new ProcessStartInfo(executable) { UseShellExecute = false, CreateNoWindow = true };
        var runtimeRoot = new DirectoryInfo(RuntimeEnvironment.GetRuntimeDirectory()).Parent?.Parent?.Parent?.FullName;
        if (runtimeRoot is not null && File.Exists(Path.Combine(runtimeRoot, "dotnet.exe"))) start.Environment["DOTNET_ROOT"] = runtimeRoot;
        start.ArgumentList.Add("--agent");
        using var process = Process.Start(start) ?? throw new InvalidOperationException("Could not start the background agent.");
    }

    internal static async Task<int> RunReadOnlyAsync(string argument)
    {
        if (argument is not ("--battery-check" or "--display-check" or "--displays")) throw new ArgumentException("Unknown read-only agent command.");
        string executable = Path.Combine(AppContext.BaseDirectory, "Singularity.Agent.exe");
        if (!File.Exists(executable)) throw new InvalidOperationException("The background application is missing. Reinstall Singularity.");
        var start = new ProcessStartInfo(executable) { UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, RedirectStandardError = true };
        var runtimeRoot = new DirectoryInfo(RuntimeEnvironment.GetRuntimeDirectory()).Parent?.Parent?.Parent?.FullName;
        if (runtimeRoot is not null && File.Exists(Path.Combine(runtimeRoot, "dotnet.exe"))) start.Environment["DOTNET_ROOT"] = runtimeRoot;
        start.ArgumentList.Add(argument);
        using var process = Process.Start(start) ?? throw new InvalidOperationException("Could not start the background application.");
        var output = process.StandardOutput.ReadToEndAsync();
        var error = process.StandardError.ReadToEndAsync();
        await process.WaitForExitAsync();
        Console.Write(await output);
        Console.Error.Write(await error);
        return process.ExitCode;
    }
}
