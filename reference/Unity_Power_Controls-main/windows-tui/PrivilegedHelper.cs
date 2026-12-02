using System.Diagnostics;
using System.IO.Pipes;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text;
using System.Text.Json;
using Microsoft.Win32.SafeHandles;
using Singularity.Windows;

internal sealed class PrivilegedHelper : IAsyncDisposable
{
    private sealed record Request(string Command, string? Value = null, Guid? Plan = null, bool? Ac = null);
    private sealed record Response(bool Success, string? Value = null, string? Error = null);
    private readonly SemaphoreSlim gate = new(1, 1);
    private NamedPipeServerStream? pipe;
    private StreamReader? reader;
    private StreamWriter? writer;
    private Process? process;
    internal bool IsConnected => pipe?.IsConnected == true && process is { HasExited: false };

    [DllImport("kernel32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool GetNamedPipeClientProcessId(SafePipeHandle pipe, out uint processId);
    [DllImport("kernel32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool GetNamedPipeServerProcessId(SafePipeHandle pipe, out uint processId);

    private static string InstalledAgentPath() => Path.GetFullPath(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "Singularity Control Center", "Singularity.Agent.exe"));

    internal static void VerifyPipeServer(NamedPipeClientStream client, string expectedExecutable)
    {
        if (!GetNamedPipeServerProcessId(client.SafePipeHandle, out uint processId) || processId == 0 || processId > int.MaxValue)
            throw new UnauthorizedAccessException("Could not verify the administrator session's agent.");
        try
        {
            using var server = Process.GetProcessById((int)processId);
            string? executable = server.MainModule?.FileName;
            if (string.IsNullOrWhiteSpace(executable) || !string.Equals(Path.GetFullPath(executable), Path.GetFullPath(expectedExecutable), StringComparison.OrdinalIgnoreCase))
                throw new UnauthorizedAccessException("The administrator session is not connected to the installed agent.");
        }
        catch (Exception ex) when (ex is ArgumentException or InvalidOperationException or System.ComponentModel.Win32Exception or System.IO.IOException)
        {
            throw new UnauthorizedAccessException("Could not verify the administrator session's agent.", ex);
        }
    }

    internal async Task UnlockAsync()
    {
        await gate.WaitAsync();
        try
        {
            if (IsConnected) return;
            Close();
            string installed = InstalledAgentPath();
            string current = Path.GetFullPath(Environment.ProcessPath ?? "");
            if (!string.Equals(installed, current, StringComparison.OrdinalIgnoreCase) || !File.Exists(installed))
                throw new InvalidOperationException("Install Singularity in Program Files before unlocking administrator access.");
            var user = WindowsIdentity.GetCurrent().User ?? throw new InvalidOperationException("Could not identify the current user.");
            var security = new PipeSecurity();
            security.SetAccessRuleProtection(true, false);
            security.AddAccessRule(new PipeAccessRule(user, PipeAccessRights.ReadWrite | PipeAccessRights.CreateNewInstance, AccessControlType.Allow));
            security.AddAccessRule(new PipeAccessRule(new SecurityIdentifier(WellKnownSidType.BuiltinAdministratorsSid, null), PipeAccessRights.ReadWrite, AccessControlType.Allow));
            string name = "SingularityElevated-" + Guid.NewGuid().ToString("N");
            var server = NamedPipeServerStreamAcl.Create(name, PipeDirection.InOut, 1, PipeTransmissionMode.Byte, PipeOptions.Asynchronous, 4096, 4096, security, HandleInheritability.None, 0);
            Process? child = null;
            try
            {
                var start = new ProcessStartInfo(installed) { UseShellExecute = true, Verb = "runas", WindowStyle = ProcessWindowStyle.Hidden };
                start.ArgumentList.Add("--privileged-helper");
                start.ArgumentList.Add(name);
                child = Process.Start(start) ?? throw new InvalidOperationException("Could not start the administrator helper.");
                using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(150));
                while (true)
                {
                    await server.WaitForConnectionAsync(timeout.Token);
                    if (GetNamedPipeClientProcessId(server.SafePipeHandle, out uint id) && id == child.Id) break;
                    server.Disconnect();
                }
                var utf8 = new UTF8Encoding(false);
                pipe = server;
                reader = new StreamReader(server, utf8, false, 1024, leaveOpen: true);
                writer = new StreamWriter(server, utf8, 1024, leaveOpen: true) { AutoFlush = true };
                process = child;
                _ = await SendLockedAsync(new Request("ping"));
            }
            catch
            {
                server.Dispose();
                child?.Dispose();
                Close();
                throw;
            }
        }
        finally { gate.Release(); }
    }

    internal async Task<string?> SendAsync(string command, string? value = null, Guid? plan = null, bool? ac = null)
    {
        await gate.WaitAsync();
        try { return await SendLockedAsync(new Request(command, value, plan, ac)); }
        finally { gate.Release(); }
    }

    private async Task<string?> SendLockedAsync(Request request)
    {
        if (!IsConnected || reader is null || writer is null) throw new InvalidOperationException("Administrator access is not unlocked.");
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(150));
        Response response;
        try
        {
            await writer.WriteLineAsync(JsonSerializer.Serialize(request).AsMemory(), timeout.Token);
            string? line = await AgentConnection.ReadBoundedLineAsync(reader, timeout.Token);
            response = line is null ? throw new IOException("The administrator helper disconnected.") : JsonSerializer.Deserialize<Response>(line) ?? throw new IOException("Invalid helper response.");
        }
        catch (Exception ex) when (ex is IOException or OperationCanceledException or JsonException or InvalidOperationException)
        {
            Close();
            throw new InvalidOperationException("The administrator helper disconnected or timed out.", ex);
        }
        if (!response.Success) throw new InvalidOperationException(response.Error ?? "The administrator operation failed.");
        return response.Value;
    }

    internal static async Task RunHelperAsync(string name)
    {
        if (!name.StartsWith("SingularityElevated-", StringComparison.Ordinal) || !Guid.TryParseExact(name[20..], "N", out _))
            throw new InvalidOperationException("Invalid helper session.");
        using var identity = WindowsIdentity.GetCurrent();
        if (!new WindowsPrincipal(identity).IsInRole(WindowsBuiltInRole.Administrator)) throw new UnauthorizedAccessException("The helper requires administrator access.");
        string installed = InstalledAgentPath();
        if (string.IsNullOrWhiteSpace(Environment.ProcessPath) || !string.Equals(Path.GetFullPath(Environment.ProcessPath), installed, StringComparison.OrdinalIgnoreCase))
            throw new UnauthorizedAccessException("The administrator helper must run from the installed application.");
        using var client = new NamedPipeClientStream(".", name, PipeDirection.InOut, PipeOptions.Asynchronous);
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(30));
        await client.ConnectAsync(timeout.Token);
        VerifyPipeServer(client, installed);
        var utf8 = new UTF8Encoding(false);
        using var input = new StreamReader(client, utf8, false, 1024, leaveOpen: true);
        using var output = new StreamWriter(client, utf8, 1024, leaveOpen: true) { AutoFlush = true };
        while (true)
        {
            string? line = await AgentConnection.ReadBoundedLineAsync(input, CancellationToken.None);
            if (line is null) return;
            Response response;
            try
            {
                var request = JsonSerializer.Deserialize<Request>(line) ?? throw new InvalidOperationException("Invalid request.");
                response = new Response(true, await ExecuteAsync(request));
            }
            catch (Exception ex) { response = new Response(false, Error: ErrorText.Format(ex)); }
            await output.WriteLineAsync(JsonSerializer.Serialize(response));
        }
    }

    private static async Task<string?> ExecuteAsync(Request request)
    {
        switch (request.Command)
        {
            case "ping": return "ready";
            case "read-fn": return LenovoEnergy.ReadFnLock().ToString();
            case "read-charge": return LenovoEnergy.ReadChargeMode().ToString();
            case "read-mode": return JsonSerializer.Serialize(await LenovoHardware.ReadAsync());
            case "set-fn" when bool.TryParse(request.Value, out bool fn): await LenovoEnergy.SetFnLockAsync(fn); return null;
            case "set-charge" when Enum.TryParse<LenovoEnergy.ChargeMode>(request.Value, out var charge) && Enum.IsDefined(charge): await LenovoEnergy.SetChargeModeAsync(charge); return null;
            case "set-mode" when int.TryParse(request.Value, out int mode) && mode is >= 1 and <= 3:
                if (mode == 3 && ControlService.GetPowerStatus()?.Source != 1) throw new InvalidOperationException("Connect AC power before selecting Performance mode.");
                await LenovoHardware.SetModeAsync(mode); return null;
            case "read-boost" when request.Plan is Guid scheme && request.Ac is bool ac: return ProcessorBoost.Read(scheme, ac).ToString();
            case "set-boost" when request.Plan is Guid scheme && request.Ac is bool ac && uint.TryParse(request.Value, out uint value) && value <= 6:
                if (!(await WindowsPower.ListPlansAsync()).Any(plan => plan.Id == scheme)) throw new InvalidOperationException("The power plan is unavailable.");
                await ProcessorBoost.WriteAsync(scheme, ac, value); return null;
            default: throw new InvalidOperationException("Unknown administrator operation.");
        }
    }

    private void Close()
    {
        try { writer?.Dispose(); } catch (Exception ex) when (ex is IOException or ObjectDisposedException) { }
        reader?.Dispose();
        try { pipe?.Dispose(); } catch (IOException) { }
        process?.Dispose();
        writer = null;
        reader = null;
        pipe = null;
        process = null;
    }

    public async ValueTask DisposeAsync()
    {
        await gate.WaitAsync();
        try { Close(); }
        finally { gate.Release(); }
    }
}
