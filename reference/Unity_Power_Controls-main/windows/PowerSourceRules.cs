namespace Singularity.Windows;

// A rule fires only on a known AC/battery transition, never at startup.
internal static class PowerSourceRules
{
    internal static (byte? Source, Guid? Target) Evaluate(byte? previous, byte source, Guid? acPlan, Guid? batteryPlan)
    {
        if (source > 1) return (previous, null);
        if (previous is null || previous == source) return (source, null);
        return (source, source == 1 ? acPlan : batteryPlan);
    }
}
