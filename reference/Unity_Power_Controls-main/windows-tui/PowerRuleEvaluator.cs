using Singularity.Windows;

internal static class PowerRuleEvaluator
{
    internal sealed record Result(byte? Source, bool Triggered, Guid? Plan, uint? Refresh);

    internal static Result Evaluate(byte? previous, byte source, PowerAutomation.Settings settings)
    {
        var (current, plan) = PowerSourceRules.Evaluate(previous, source, settings.AcPlan, settings.BatteryPlan);
        if (source > 1) return new Result(previous, false, null, null);
        bool triggered = previous is null ? settings.ApplyStartup : previous != current;
        if (!triggered) return new Result(current, false, null, null);
        if (previous is null) plan = current == 1 ? settings.AcPlan : settings.BatteryPlan;
        uint? rate = current == 1 ? settings.AcRefresh : settings.BatteryRefresh;
        return new Result(current, true, plan, rate);
    }
}
