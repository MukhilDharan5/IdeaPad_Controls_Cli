using System.IO.Pipes;
using System.Text;
using System.Text.Json;

// Terminal-side endpoint; its wire format is independent of the agent assembly.
internal static class TerminalUiEndpoint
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
                using var reader = new StreamReader(pipe, new UTF8Encoding(false), false, 1024, leaveOpen: true);
                using var writer = new StreamWriter(pipe, new UTF8Encoding(false), 1024, leaveOpen: true) { AutoFlush = true };
                using var timeout = CancellationTokenSource.CreateLinkedTokenSource(cancellation);
                timeout.CancelAfter(TimeSpan.FromSeconds(10));
                var text = new StringBuilder();
                var character = new char[1];
                while (true)
                {
                    if (await reader.ReadAsync(character.AsMemory(), timeout.Token) == 0) throw new IOException("Incomplete terminal request.");
                    if (character[0] == '\n') break;
                    if (text.Length >= 4096) throw new InvalidDataException("Terminal request too large.");
                    text.Append(character[0]);
                }
                var request = JsonSerializer.Deserialize<Request>(text.ToString());
                var response = request is null ? new Response(false, "Invalid UI request.") : await handler(request, timeout.Token).WaitAsync(timeout.Token);
                await writer.WriteLineAsync(JsonSerializer.Serialize(response).AsMemory(), timeout.Token);
            }
            catch (OperationCanceledException) when (cancellation.IsCancellationRequested) { return; }
            catch (OperationCanceledException) { }
            catch (IOException) { }
            catch (JsonException) { }
            catch (Exception ex) { System.Diagnostics.Debug.WriteLine($"Terminal endpoint error: {ex.Message}"); }
        }
    }
}
