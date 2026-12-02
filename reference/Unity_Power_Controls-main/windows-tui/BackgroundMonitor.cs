using Singularity.Client;

internal sealed class BackgroundMonitor(Func<PowerAutomation.Settings> readSettings,
    Func<bool, bool, bool, Task<AgentTelemetry>>? sample = null, TimeSpan? interval = null)
{
    private readonly Func<bool, bool, bool, Task<AgentTelemetry>> sampler = sample ?? AgentConnection.ReadTelemetryAsync;
    private readonly TimeSpan period = interval ?? TimeSpan.FromSeconds(30);
    private readonly SemaphoreSlim wake = new(0, 1);
    private readonly object sync = new();
    private AgentBackgroundTelemetry state = new(false, null, null);
    private long revision;

    internal AgentBackgroundTelemetry Read() { lock (sync) return state; }

    internal void SettingsChanged()
    {
        lock (sync) { revision++; state = new(false, null, null); }
        try { wake.Release(); } catch (SemaphoreFullException) { }
    }

    internal async Task RunAsync(CancellationToken cancellation)
    {
        try
        {
            while (!cancellation.IsCancellationRequested)
            {
                long currentRevision;
                lock (sync) currentRevision = revision;
                try
                {
                    var settings = readSettings();
                    if (!settings.AdvancedMode || !settings.BackgroundMonitoring)
                    {
                        lock (sync) { if (revision == currentRevision) state = new(false, null, null); }
                    }
                    else
                    {
                        var result = await sampler(settings.MonitorCpu, settings.MonitorBattery, settings.MonitorThermal);
                        lock (sync) { if (revision == currentRevision) state = new(true, result, null); }
                    }
                }
                catch (Exception ex)
                {
                    lock (sync) { if (revision == currentRevision) state = new(false, null, "Background monitoring failed: " + ErrorText.Format(ex)); }
                }
                await wake.WaitAsync(period, cancellation);
            }
        }
        catch (OperationCanceledException) when (cancellation.IsCancellationRequested) { }
    }
}
