using Singularity.Client;

// The terminal sends the same client-neutral commands available to other UIs.
internal static class TerminalAgent
{
    internal static async Task SendAsync(AgentCommand command, TimeSpan? limit = null)
    {
        using var timeout = new CancellationTokenSource(limit ?? TimeSpan.FromSeconds(150));
        await new AgentClient().SendAsync(command, timeout.Token);
    }
}
