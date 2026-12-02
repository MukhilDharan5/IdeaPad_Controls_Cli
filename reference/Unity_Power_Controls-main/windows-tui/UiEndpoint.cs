using System.Diagnostics;
using System.IO.Pipes;
using System.Text;
using System.Text.Json;

internal static class UiEndpoint
{
    private static readonly string PipeName = $"SingularityUi-{Environment.UserName}";
    internal sealed record Request(string Action, string? Page = null);
    internal sealed record Response(bool Success, string? Error = null, string? Page = null, bool? Advanced = null, string[]? Pages = null);

    internal static async Task ServeAsync(Func<Request, CancellationToken, Task<Response>> handler, CancellationToken cancellation, string? pipeName = null)
    {
        while (!cancellation.IsCancellationRequested)
        {
            using var pipe = new NamedPipeServerStream(pipeName ?? PipeName, PipeDirection.InOut, 1, PipeTransmissionMode.Byte, PipeOptions.Asynchronous | PipeOptions.CurrentUserOnly);
            try
            {
                await pipe.WaitForConnectionAsync(cancellation);
                var utf8 = new UTF8Encoding(false);
                using var reader = new StreamReader(pipe, utf8, false, 1024, leaveOpen: true);
                using var writer = new StreamWriter(pipe, utf8, 1024, leaveOpen: true) { AutoFlush = true };
                using var timeout = CancellationTokenSource.CreateLinkedTokenSource(cancellation);
                timeout.CancelAfter(TimeSpan.FromSeconds(10));
                string? line = await AgentConnection.ReadBoundedLineAsync(reader, timeout.Token);
                var request = line is null ? null : JsonSerializer.Deserialize<Request>(line);
                Response response = request is null ? new(false, "Invalid UI request.") : await handler(request, timeout.Token).WaitAsync(timeout.Token);
                await writer.WriteLineAsync(JsonSerializer.Serialize(response).AsMemory(), timeout.Token);
            }
            catch (OperationCanceledException) when (cancellation.IsCancellationRequested) { return; }
            catch (OperationCanceledException) { }
            catch (IOException) { }
            catch (Exception ex) { OperationalLog.Add("error", ErrorText.Format(ex)); }
        }
    }

    internal static async Task<Response?> TrySendAsync(Request request, TimeSpan limit, string? pipeName = null)
    {
        using var pipe = new NamedPipeClientStream(".", pipeName ?? PipeName, PipeDirection.InOut, PipeOptions.Asynchronous | PipeOptions.CurrentUserOnly);
        using var timeout = new CancellationTokenSource(limit);
        try
        {
            await pipe.ConnectAsync(timeout.Token);
            var utf8 = new UTF8Encoding(false);
            using var reader = new StreamReader(pipe, utf8, false, 1024, leaveOpen: true);
            using var writer = new StreamWriter(pipe, utf8, 1024, leaveOpen: true) { AutoFlush = true };
            await writer.WriteLineAsync(JsonSerializer.Serialize(request).AsMemory(), timeout.Token);
            string? line = await AgentConnection.ReadBoundedLineAsync(reader, timeout.Token);
            return line is null ? null : JsonSerializer.Deserialize<Response>(line);
        }
        catch (OperationCanceledException) { return null; }
        catch (IOException) { return null; }
    }

    internal static async Task ControlAsync(string action, string? page)
    {
        if (action is not ("show" or "hide" or "navigate")) throw new InvalidOperationException("Unknown terminal action.");
        if (action == "navigate" && string.IsNullOrWhiteSpace(page)) throw new InvalidOperationException("A page is required.");
        var request = new Request(action, page);
        var response = await TrySendAsync(request, TimeSpan.FromSeconds(2));
        if (response is null && action is ("show" or "navigate"))
        {
            string executable = Path.Combine(AppContext.BaseDirectory, "Singularity.Tui.exe");
            if (!File.Exists(executable)) throw new InvalidOperationException("The terminal client is missing.");
            var start = new ProcessStartInfo(executable) { UseShellExecute = true, WindowStyle = ProcessWindowStyle.Normal };
            if (action == "navigate") { start.ArgumentList.Add("--page"); start.ArgumentList.Add(page!); }
            using var process = Process.Start(start) ?? throw new InvalidOperationException("Could not open the terminal.");
            for (int attempt = 0; attempt < 10 && response is null; attempt++)
            {
                await Task.Delay(300);
                response = await TrySendAsync(request, TimeSpan.FromSeconds(1));
            }
        }
        if (response is null) throw new InvalidOperationException("The terminal is unavailable.");
        if (!response.Success) throw new InvalidOperationException(response.Error ?? "The terminal action failed.");
    }
}
