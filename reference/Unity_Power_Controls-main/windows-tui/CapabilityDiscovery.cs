using Singularity.Client;
using Singularity.Windows;

// Availability describes the observed interface, not a guarantee that a write will succeed.
internal static class CapabilityDiscovery
{
    internal static AgentCapability[] Evaluate(string? model, bool unlocked, bool fnReadable, bool chargeReadable,
        LenovoHardware.Snapshot? lenovo, AgentDisplayState display)
    {
        bool supported = string.Equals(model, "82K2", StringComparison.Ordinal);
        AgentCapability Firmware(string id, string name, bool readable, bool modelConsistent = true)
        {
            bool writable = supported && modelConsistent && unlocked && readable;
            string reason = !supported || !modelConsistent ? "Model is not verified as Lenovo 82K2" : !readable ? "Required driver or interface is unavailable" :
                !unlocked ? "Readable; unlock administrator access to change" : "Readable; writes require current driver and power conditions";
            return new(id, name, readable, writable, reason);
        }
        bool modeReadable = lenovo is { Support: > 0, Mode: >= 1 and <= 3 };
        var mode = display.Mode;
        bool displayWritable = mode is { RegistryMatches: true } && mode.Rates.Contains(mode.Frequency) &&
            mode.Rates.Any(rate => rate != mode.Frequency) && display.Pending is null;
        string displayReason = mode is null ? display.UnavailableReason ?? "Display mode unavailable" :
            display.Pending is not null ? "A display change is awaiting confirmation" :
            !mode.RegistryMatches ? "Active and saved display modes differ" :
            displayWritable ? "Compatible refresh modes available" : "No other verified refresh mode is available";
        return [Firmware("fn", "Fn Lock", fnReadable), Firmware("charge", "Charging mode", chargeReadable),
            Firmware("mode", "Lenovo performance mode", modeReadable, lenovo is null || string.Equals(lenovo.Model, "82K2", StringComparison.Ordinal)),
            new("display", "Display refresh", mode is not null, displayWritable, displayReason)];
    }

    internal static async Task<AgentCapability[]> ReadAsync(ControlService controls)
    {
        async Task<T?> Probe<T>(Func<Task<T>> query) where T : class
        {
            try { return await query(); } catch (Exception) { return null; }
        }
        async Task<bool> Available(Func<Task> query)
        {
            try { await query(); return true; } catch (Exception) { return false; }
        }
        var model = Probe(LenovoHardware.ReadModelAsync);
        var fn = Available(async () => { _ = await controls.ReadFnStateAsync(); });
        var charge = Available(async () => { _ = await controls.ReadChargeAsync(); });
        var mode = Probe(controls.ReadLenovoAsync);
        var display = controls.Display.ReadStateAsync();
        await Task.WhenAll(model, fn, charge, mode, display);
        return Evaluate(await model, controls.AdministratorUnlocked, await fn, await charge, await mode, await display);
    }
}
