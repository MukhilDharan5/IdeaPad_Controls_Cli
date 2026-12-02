using System.Diagnostics;
using Singularity.Client;

internal interface IDisplayBackend
{
    DisplayInformation.Snapshot Read();
    void SetRate(DisplayInformation.Snapshot original, uint rate, bool persist);
}

internal sealed class WindowsDisplayBackend : IDisplayBackend
{
    public DisplayInformation.Snapshot Read() => DisplayInformation.WritableSnapshot();
    public void SetRate(DisplayInformation.Snapshot original, uint rate, bool persist) => DisplayInformation.SetRate(original, rate, persist);
}

internal sealed class DisplayControl(IDisplayBackend? backend = null, TimeSpan? confirmationTime = null) : IAsyncDisposable
{
    internal sealed record Change(Guid Id, uint Rate, DateTimeOffset ExpiresAt);
    private sealed record Pending(Change Change, DisplayInformation.Snapshot Original, long Started, CancellationTokenSource Cancellation);
    private readonly IDisplayBackend display = backend ?? new WindowsDisplayBackend();
    private readonly TimeSpan timeout = confirmationTime ?? TimeSpan.FromSeconds(15);
    private readonly SemaphoreSlim gate = new(1, 1);
    private Pending? pending;

    internal async Task<Change> ApplyAsync(uint rate)
    {
        await gate.WaitAsync();
        try
        {
            if (pending is not null) throw new InvalidOperationException("A display change is already awaiting confirmation.");
            var original = display.Read();
            if (!original.RegistryMatches) throw new InvalidOperationException("The saved display mode differs from the active mode; refresh change refused.");
            if (!original.Rates.Contains(original.Frequency) || !original.Rates.Contains(rate) || rate == original.Frequency)
                throw new InvalidOperationException("The requested refresh rate is unavailable or already active.");
            var change = new Change(Guid.NewGuid(), rate, DateTimeOffset.UtcNow + timeout);
            var entry = new Pending(change, original, Stopwatch.GetTimestamp(), new CancellationTokenSource());
            pending = entry;
            _ = ExpireAsync(entry);
            try { display.SetRate(original, rate, false); }
            catch
            {
                try { await RevertLockedAsync(entry); }
                catch (Exception error) { PowerAutomation.WriteError(error); }
                throw;
            }
            return change;
        }
        finally { gate.Release(); }
    }

    internal async Task ApplyAutomaticAsync(uint rate)
    {
        await gate.WaitAsync();
        try
        {
            if (pending is not null) throw new InvalidOperationException("A display change is awaiting confirmation.");
            var original = display.Read();
            if (!original.Internal || !original.RegistryMatches || !original.Rates.Contains(original.Frequency) || !original.Rates.Contains(rate))
                throw new InvalidOperationException("The internal display does not support the configured refresh rate.");
            if (original.Frequency == rate) return;
            try { display.SetRate(original, rate, true); }
            catch
            {
                try { display.SetRate(original, original.Frequency, true); }
                catch (Exception error) { PowerAutomation.WriteError(error); }
                throw;
            }
        }
        finally { gate.Release(); }
    }

    internal async Task ConfirmAsync(Guid id)
    {
        await gate.WaitAsync();
        try
        {
            var entry = RequirePending(id);
            if (Stopwatch.GetElapsedTime(entry.Started) >= timeout)
            {
                await RevertLockedAsync(entry);
                throw new InvalidOperationException("The confirmation period expired and the previous mode was restored.");
            }
            if (display.Read().Frequency != entry.Change.Rate)
            {
                Clear(entry);
                throw new InvalidOperationException("The display mode changed outside Singularity.");
            }
            try
            {
                display.SetRate(entry.Original, entry.Change.Rate, true);
                if (Stopwatch.GetElapsedTime(entry.Started) >= timeout)
                {
                    display.SetRate(entry.Original, entry.Original.Frequency, true);
                    Clear(entry);
                    throw new InvalidOperationException("The confirmation period expired and the previous mode was restored.");
                }
            }
            catch
            {
                try
                {
                    if (ReferenceEquals(pending, entry))
                    {
                        display.SetRate(entry.Original, entry.Original.Frequency, true);
                        Clear(entry);
                    }
                }
                catch (Exception error) { PowerAutomation.WriteError(error); }
                throw;
            }
            Clear(entry);
        }
        finally { gate.Release(); }
    }

    internal async Task RevertAsync(Guid? id = null)
    {
        await gate.WaitAsync();
        try
        {
            if (pending is null && id is null) return;
            var entry = RequirePending(id ?? pending!.Change.Id);
            await RevertLockedAsync(entry);
        }
        finally { gate.Release(); }
    }

    internal async Task<Change?> GetPendingAsync()
    {
        await gate.WaitAsync();
        try { return pending?.Change; }
        finally { gate.Release(); }
    }

    internal async Task<AgentDisplayState> ReadStateAsync()
    {
        await gate.WaitAsync();
        try
        {
            var current = pending?.Change;
            var change = current is null ? null : new AgentDisplayChange(current.Id, current.Rate, current.ExpiresAt);
            try
            {
                var state = display.Read();
                return new(new(state.Name, state.Width, state.Height, state.Frequency, state.Rates, state.RegistryMatches, state.Internal), change, null);
            }
            catch (Exception ex) { return new(null, change, ErrorText.Format(ex)); }
        }
        finally { gate.Release(); }
    }

    private Pending RequirePending(Guid id) => pending is { } entry && entry.Change.Id == id
        ? entry : throw new InvalidOperationException("The display change is no longer pending.");

    private Task RevertLockedAsync(Pending entry)
    {
        uint current = display.Read().Frequency;
        if (current != entry.Change.Rate && current != entry.Original.Frequency)
        {
            Clear(entry);
            throw new InvalidOperationException("The display mode changed outside Singularity; automatic restoration was skipped.");
        }
        if (current != entry.Original.Frequency) display.SetRate(entry.Original, entry.Original.Frequency, false);
        Clear(entry);
        return Task.CompletedTask;
    }

    private void Clear(Pending entry)
    {
        pending = null;
        entry.Cancellation.Cancel();
    }

    private async Task ExpireAsync(Pending entry)
    {
        try
        {
            await Task.Delay(timeout, entry.Cancellation.Token);
            await gate.WaitAsync();
            try { if (ReferenceEquals(pending, entry)) await RevertLockedAsync(entry); }
            finally { gate.Release(); }
        }
        catch (OperationCanceledException) { }
        catch (Exception ex) { PowerAutomation.WriteError(ex); }
    }

    public async ValueTask DisposeAsync()
    {
        try { await RevertAsync(); }
        catch (Exception ex) { PowerAutomation.WriteError(ex); }
    }
}
