using Singularity.Client;

// Accessible line-oriented fallback; all changes belong to the background agent.
internal sealed class LegacyConsole
{
    private string notice = "";

    internal async Task RunAsync()
    {
        AgentLauncher.Start();
        while (true)
        {
            Console.Clear();
            Console.WriteLine("SINGULARITY CONTROL CENTER  |  Windows\n");
            try
            {
                using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(30));
                var client = new AgentClient();
                var state = await client.ReadSnapshotAsync(timeout.Token);
                var power = await client.ReadPowerStateAsync(timeout.Token);
                string source = state.PowerSource == 1 ? "AC" : state.PowerSource == 0 ? "Battery" : "Unknown source";
                string battery = state.BatteryPercent is int percent ? $"{percent}%" : "unavailable";
                Console.WriteLine($"Battery: {battery} | {source}");
                Console.WriteLine($"Power plan: {power.Plans.FirstOrDefault(p => p.Id == power.ActivePlan)?.Name ?? power.ActivePlan?.ToString() ?? "unavailable"}");
                Console.WriteLine($"Windows power mode: {power.ConfiguredMode?.Name ?? "unavailable"}");
                Console.WriteLine($"Fn Lock: {(state.FnLock is bool fn ? fn ? "On" : "Off" : "unavailable")}");
                Console.WriteLine($"Administrator access: {(state.AdministratorUnlocked ? "unlocked" : "locked")}");
                try
                {
                    var lenovo = await client.ReadLenovoStateAsync(timeout.Token);
                    string mode = lenovo.Mode switch { 1 => "Quiet", 2 => "Balanced", 3 => "Performance", _ => "Unknown" };
                    Console.WriteLine($"Lenovo mode: {mode}");
                }
                catch (Exception ex) { Console.WriteLine($"Lenovo mode unavailable: {ErrorText.Format(ex)}"); }
                try { Console.WriteLine($"Charging mode: {await client.ReadChargeModeAsync(timeout.Token)}"); }
                catch (Exception ex) { Console.WriteLine($"Charging mode unavailable: {ErrorText.Format(ex)}"); }
            }
            catch (Exception ex) { Console.WriteLine($"Application state unavailable: {ErrorText.Format(ex)}"); }
            Console.WriteLine("\n1 Power plan  2 Lenovo mode  3 Charging mode  4 Toggle Fn Lock");
            Console.WriteLine("5 Restore     6 Windows mode 7 Hardware        8 Unlock");
            Console.WriteLine("R Refresh     Q Close terminal");
            if (notice.Length > 0) Console.WriteLine($"\n{notice}");
            notice = "";
            var key = Console.ReadKey(true).Key;
            try
            {
                switch (key)
                {
                    case ConsoleKey.D1: await ChangePlanAsync(); break;
                    case ConsoleKey.D2:
                        Console.Write("Choose 1 Quiet, 2 Balanced, 3 Performance: ");
                        if (int.TryParse(Console.ReadLine(), out int mode) && mode is >= 1 and <= 3) await SendAsync(new("mode", mode.ToString()));
                        break;
                    case ConsoleKey.D3:
                        Console.Write("Choose 1 Normal, 2 Conservation, 3 Rapid: ");
                        if (int.TryParse(Console.ReadLine(), out int charge) && charge is >= 1 and <= 3) await SendAsync(new("charge", new[] { "Normal", "Conservation", "Rapid" }[charge - 1]));
                        break;
                    case ConsoleKey.D4: await SendAsync(new("toggle-fn")); break;
                    case ConsoleKey.D5: await SendAsync(new("restore")); break;
                    case ConsoleKey.D6:
                        Console.Write("Choose 1 Best efficiency, 2 Balanced, 3 Best performance: ");
                        if (int.TryParse(Console.ReadLine(), out int overlay) && overlay is >= 1 and <= 3)
                        {
                            string[] values = ["961cc777-2547-4f9d-8174-7d86181b8a7a", Guid.Empty.ToString(), "ded574b5-45a0-4f42-8737-46345c09c238"];
                            await SendAsync(new("overlay", values[overlay - 1]));
                        }
                        break;
                    case ConsoleKey.D7:
                        using (var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(20)))
                        {
                            var hardware = await new AgentClient().ReadHardwareAsync(timeout.Token);
                            Console.WriteLine($"\nModel: {hardware.Model ?? "unavailable"}\nCPU: {hardware.Cpu ?? "unavailable"}\nBIOS: {hardware.Bios ?? "unavailable"}\nPress any key to return.");
                            Console.ReadKey(true);
                        }
                        break;
                    case ConsoleKey.D8: await SendAsync(new("unlock")); break;
                    case ConsoleKey.Q: return;
                }
            }
            catch (Exception ex) { notice = ErrorText.Format(ex); }
        }
    }

    private async Task SendAsync(AgentCommand command)
    {
        await TerminalAgent.SendAsync(command);
        notice = "Updated.";
    }

    private async Task ChangePlanAsync()
    {
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(40));
        var state = await new AgentClient().ReadPowerStateAsync(timeout.Token);
        if (state.PlansError is not null) throw new InvalidOperationException(state.PlansError);
        for (int i = 0; i < state.Plans.Length; i++) Console.WriteLine($"{i + 1}. {state.Plans[i].Name}");
        Console.Write("Choose a plan: ");
        if (int.TryParse(Console.ReadLine(), out int choice) && choice > 0 && choice <= state.Plans.Length)
            await SendAsync(new("plan", state.Plans[choice - 1].Id.ToString()));
    }
}
