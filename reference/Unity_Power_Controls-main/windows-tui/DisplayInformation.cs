using System.Runtime.InteropServices;

internal static class DisplayInformation
{
    private const int CurrentSettings = -1;
    private const uint AttachedToDesktop = 1;
    private const uint FrequencyField = 0x00400000;
    internal sealed record Snapshot(string Device, string Name, uint Width, uint Height, uint Frequency, uint Orientation, int X, int Y, uint BitsPerPixel, uint Flags, uint[] Rates, bool RegistryMatches, bool Internal);

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct DisplayDevice
    {
        internal int Size;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)] internal string DeviceName;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)] internal string DeviceString;
        internal uint StateFlags;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)] internal string DeviceId;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)] internal string DeviceKey;
    }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct DisplayMode
    {
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)] internal string DeviceName;
        internal ushort SpecVersion, DriverVersion, Size, DriverExtra;
        internal uint Fields;
        internal int PositionX, PositionY;
        internal uint DisplayOrientation, DisplayFixedOutput;
        internal short Color, Duplex, YResolution, TTOption, Collate;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)] internal string FormName;
        internal ushort LogPixels;
        internal uint BitsPerPixel, Width, Height, DisplayFlags, Frequency;
        internal uint IcmMethod, IcmIntent, MediaType, DitherType, Reserved1, Reserved2, PanningWidth, PanningHeight;
    }

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool EnumDisplayDevices(string? device, uint index, ref DisplayDevice display, uint flags);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool EnumDisplaySettings(string device, int mode, ref DisplayMode displayMode);

    [DllImport("user32.dll")]
    private static extern int GetDisplayConfigBufferSizes(uint flags, out uint pathCount, out uint modeCount);

    [DllImport("user32.dll")]
    private static extern int QueryDisplayConfig(uint flags, ref uint pathCount, IntPtr paths, ref uint modeCount, IntPtr modes, IntPtr topology);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern int ChangeDisplaySettingsEx(string device, ref DisplayMode mode, IntPtr window, uint flags, IntPtr parameter);

    private static uint SingleActiveOutputTechnology()
    {
        const uint activePaths = 2;
        for (int attempt = 0; attempt < 3; attempt++)
        {
            int error = GetDisplayConfigBufferSizes(activePaths, out uint paths, out uint modes);
            if (error != 0) throw new InvalidOperationException($"Windows display topology query failed ({error}).");
            if (paths > 64 || modes > 256) throw new InvalidOperationException("Display topology is too complex.");
            IntPtr pathBuffer = Marshal.AllocHGlobal(checked((int)Math.Max(1, paths) * 256));
            IntPtr modeBuffer = IntPtr.Zero;
            try
            {
                modeBuffer = Marshal.AllocHGlobal(checked((int)Math.Max(1, modes) * 256));
                error = QueryDisplayConfig(activePaths, ref paths, pathBuffer, ref modes, modeBuffer, IntPtr.Zero);
                if (error == 122) continue;
                if (error != 0) throw new InvalidOperationException($"Windows display topology query failed ({error}).");
                if (paths != 1) throw new InvalidOperationException("Refresh changes require one active, unmirrored display.");
                return unchecked((uint)Marshal.ReadInt32(pathBuffer, 36));
            }
            finally { Marshal.FreeHGlobal(pathBuffer); Marshal.FreeHGlobal(modeBuffer); }
        }
        throw new InvalidOperationException("The display topology changed during discovery.");
    }

    internal static Snapshot WritableSnapshot()
    {
        uint technology = SingleActiveOutputTechnology();
        DisplayDevice? found = null;
        for (uint index = 0; ; index++)
        {
            var device = new DisplayDevice { Size = Marshal.SizeOf<DisplayDevice>() };
            if (!EnumDisplayDevices(null, index, ref device, 0)) break;
            if ((device.StateFlags & AttachedToDesktop) == 0) continue;
            if (found is not null) throw new InvalidOperationException("Refresh changes require one active display.");
            found = device;
        }
        if (found is not { } display) throw new InvalidOperationException("No active display is available.");
        var current = new DisplayMode { Size = (ushort)Marshal.SizeOf<DisplayMode>() };
        if (!EnumDisplaySettings(display.DeviceName, CurrentSettings, ref current)) throw new InvalidOperationException("The current display mode is unavailable.");
        var saved = new DisplayMode { Size = (ushort)Marshal.SizeOf<DisplayMode>() };
        bool registryMatches = EnumDisplaySettings(display.DeviceName, -2, ref saved) && saved.Width == current.Width && saved.Height == current.Height && saved.Frequency == current.Frequency && saved.BitsPerPixel == current.BitsPerPixel && saved.DisplayOrientation == current.DisplayOrientation && saved.PositionX == current.PositionX && saved.PositionY == current.PositionY && saved.DisplayFlags == current.DisplayFlags;
        var rates = new SortedSet<uint>();
        for (int index = 0; ; index++)
        {
            var mode = new DisplayMode { Size = (ushort)Marshal.SizeOf<DisplayMode>() };
            if (!EnumDisplaySettings(display.DeviceName, index, ref mode)) break;
            if (mode.Width == current.Width && mode.Height == current.Height && mode.BitsPerPixel == current.BitsPerPixel && mode.DisplayOrientation == current.DisplayOrientation && mode.DisplayFlags == current.DisplayFlags && mode.Frequency > 1)
                rates.Add(mode.Frequency);
        }
        return new Snapshot(display.DeviceName, display.DeviceString, current.Width, current.Height, current.Frequency, current.DisplayOrientation, current.PositionX, current.PositionY, current.BitsPerPixel, current.DisplayFlags, rates.ToArray(), registryMatches, technology is 11 or 13 or 0x80000000);
    }

    internal static void SetRate(Snapshot original, uint rate, bool persist)
    {
        var before = WritableSnapshot();
        if (before.Device != original.Device || before.Width != original.Width || before.Height != original.Height || before.Orientation != original.Orientation || before.X != original.X || before.Y != original.Y || before.BitsPerPixel != original.BitsPerPixel || before.Flags != original.Flags)
            throw new InvalidOperationException("The display configuration changed; refresh change refused.");
        if (!before.Rates.Contains(rate)) throw new InvalidOperationException("The requested refresh rate is unavailable.");
        var mode = new DisplayMode { Size = (ushort)Marshal.SizeOf<DisplayMode>() };
        if (!EnumDisplaySettings(before.Device, CurrentSettings, ref mode)) throw new InvalidOperationException("The current display mode is unavailable.");
        mode.Fields = FrequencyField;
        mode.Frequency = rate;
        int result = ChangeDisplaySettingsEx(before.Device, ref mode, IntPtr.Zero, 2, IntPtr.Zero);
        if (result != 0) throw new InvalidOperationException($"Windows rejected the display mode ({result}).");
        result = ChangeDisplaySettingsEx(before.Device, ref mode, IntPtr.Zero, persist ? 1u : 0u, IntPtr.Zero);
        if (result != 0) throw new InvalidOperationException($"The display mode could not be applied ({result}).");
        var after = WritableSnapshot();
        if (after.Device != original.Device || after.Frequency != rate || after.Width != original.Width || after.Height != original.Height || after.X != original.X || after.Y != original.Y || after.Orientation != original.Orientation || after.BitsPerPixel != original.BitsPerPixel || after.Flags != original.Flags)
            throw new InvalidOperationException("Windows did not confirm the requested display mode.");
    }

    internal static string Read()
    {
        var lines = new List<string>();
        for (uint index = 0; ; index++)
        {
            var device = new DisplayDevice { Size = Marshal.SizeOf<DisplayDevice>() };
            if (!EnumDisplayDevices(null, index, ref device, 0)) break;
            if ((device.StateFlags & AttachedToDesktop) == 0) continue;
            var mode = new DisplayMode { Size = (ushort)Marshal.SizeOf<DisplayMode>() };
            if (EnumDisplaySettings(device.DeviceName, CurrentSettings, ref mode))
            {
                lines.Add($"{device.DeviceString}: {mode.Width} x {mode.Height} at {mode.Frequency} Hz");
                var rates = new SortedSet<uint>();
                for (int modeIndex = 0; ; modeIndex++)
                {
                    var candidate = new DisplayMode { Size = (ushort)Marshal.SizeOf<DisplayMode>() };
                    if (!EnumDisplaySettings(device.DeviceName, modeIndex, ref candidate)) break;
                    if (candidate.Width == mode.Width && candidate.Height == mode.Height && candidate.BitsPerPixel == mode.BitsPerPixel && candidate.DisplayOrientation == mode.DisplayOrientation && candidate.Frequency > 1)
                        rates.Add(candidate.Frequency);
                }
                if (rates.Count > 0) lines.Add($"Available refresh rates: {string.Join(", ", rates)} Hz");
            }
            else lines.Add($"{device.DeviceString}: current mode unavailable");
        }
        return lines.Count == 0 ? "No active displays were reported by Windows." : string.Join('\n', lines);
    }
}
