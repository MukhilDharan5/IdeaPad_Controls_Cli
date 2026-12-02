using Singularity.Client;

if (!OperatingSystem.IsWindows())
{
    Console.Error.WriteLine("Singularity requires Windows.");
    return;
}

if (args.Length == 1 && args[0] == "--ui-smoke") new Dashboard().RunSmoke();
else if (args.Length == 1 && args[0] is "--battery-check" or "--display-check" or "--displays")
    Environment.ExitCode = await AgentLauncher.RunReadOnlyAsync(args[0]);
else if (args.Length == 1 && args[0] == "--agent-ping")
{
    using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(5));
    await new AgentClient().SendAsync(new AgentCommand("ping"), timeout.Token);
    Console.WriteLine("Agent is available.");
}
else if (args.Length == 1 && args[0] == "--agent") AgentLauncher.Start();
else if (args.Length == 1 && args[0] == "--console") await new LegacyConsole().RunAsync();
else if (args.Length == 0) new Dashboard().Run();
else if (args.Length == 2 && args[0] == "--page") new Dashboard(args[1]).Run();
else throw new ArgumentException("Unknown terminal arguments.");
