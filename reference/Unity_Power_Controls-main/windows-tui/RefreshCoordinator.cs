// Coalesces user-driven refresh requests without queuing periodic timer ticks.
internal sealed class RefreshCoordinator
{
    private readonly object sync = new();
    private bool running;
    private bool pending;

    internal bool TryBegin(bool queueIfBusy)
    {
        lock (sync)
        {
            if (running)
            {
                if (queueIfBusy) pending = true;
                return false;
            }
            running = true;
            return true;
        }
    }

    internal bool Complete()
    {
        lock (sync)
        {
            if (!running) throw new InvalidOperationException("No refresh is running.");
            running = false;
            bool again = pending;
            pending = false;
            return again;
        }
    }
}
