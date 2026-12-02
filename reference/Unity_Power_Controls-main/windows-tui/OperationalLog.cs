internal static class OperationalLog
{
    internal sealed record Entry(DateTimeOffset Timestamp, string Level, string Message);
    private static readonly object Sync = new();
    private static readonly Queue<Entry> Entries = new();

    internal static void Add(string level, string message)
    {
        if (message.Length > 256) message = message[..256];
        lock (Sync)
        {
            Entries.Enqueue(new Entry(DateTimeOffset.UtcNow, level, message));
            while (Entries.Count > 200) Entries.Dequeue();
        }
    }

    internal static Entry[] Snapshot() { lock (Sync) return Entries.ToArray(); }
    internal static void Clear() { lock (Sync) Entries.Clear(); }
}
