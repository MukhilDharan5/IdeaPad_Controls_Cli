if (!OperatingSystem.IsWindows())
{
    Console.Error.WriteLine("Singularity requires Windows.");
    return;
}

if (args.Length == 1 && args[0] == "--version")
    Console.WriteLine($"Singularity Agent {typeof(PowerAutomation).Assembly.GetName().Version}");
else if (args.Length == 1 && args[0] == "--battery-check")
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(BatteryInformation.Read()));
else if (args.Length == 1 && args[0] == "--display-check")
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(DisplayInformation.WritableSnapshot()));
else if (args.Length == 1 && args[0] == "--displays")
    Console.WriteLine(DisplayInformation.Read());
else if (args.Length == 2 && args[0] == "--privileged-helper")
    await PrivilegedHelper.RunHelperAsync(args[1]);
else if (args.Length == 0 || (args.Length == 1 && args[0] == "--agent"))
    await PowerAutomation.RunAsync();
else
    throw new ArgumentException("Unknown agent arguments.");
