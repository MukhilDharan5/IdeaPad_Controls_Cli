using Singularity.Windows;

var ac = Guid.NewGuid();
var battery = Guid.NewGuid();
Check(PowerSourceRules.Evaluate(null, 1, ac, battery) == (1, null), "startup must not apply a plan");
Check(PowerSourceRules.Evaluate(1, 1, ac, battery) == (1, null), "unchanged source must not apply a plan");
Check(PowerSourceRules.Evaluate(1, 0, ac, battery) == (0, battery), "battery transition selects battery plan");
Check(PowerSourceRules.Evaluate(0, 1, ac, battery) == (1, ac), "AC transition selects AC plan");
Check(PowerSourceRules.Evaluate(1, 255, ac, battery) == (1, null), "unknown source must preserve the previous source");
Check(PowerSourceRules.Evaluate(1, 0, ac, null) == (0, null), "missing plan keeps current plan");
Console.WriteLine("Power source rule checks passed.");

static void Check(bool condition, string message)
{
    if (!condition) throw new InvalidOperationException(message);
}
