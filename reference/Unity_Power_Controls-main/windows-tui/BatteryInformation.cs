using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;

// Battery class IOCTLs use the same tag for information and status, so readings
// from a replaced battery are never combined with an earlier battery's data.
internal static class BatteryInformation
{
    private static readonly Guid BatteryInterface = new("72631e54-78a4-11d0-bcf7-00aa00b7b32a");
    private const uint QueryTag = 0x294040, QueryInformation = 0x294044, QueryStatus = 0x29404c;
    private const uint SystemBattery = 0x80000000, RelativeCapacity = 0x40000000;

    internal sealed record Reading(uint? Design, uint? Full, uint? Cycles, bool Relative, int? Rate);

    [StructLayout(LayoutKind.Sequential)] private struct InterfaceData { public int Size; public Guid Class; public int Flags; public IntPtr Reserved; }
    [StructLayout(LayoutKind.Sequential)] private struct Query { public uint Tag; public int Level; public int AtRate; }
    [StructLayout(LayoutKind.Sequential)] private struct WaitStatus { public uint Tag, Timeout, PowerState, LowCapacity, HighCapacity; }
    [StructLayout(LayoutKind.Sequential)] private struct Information
    {
        public uint Capabilities;
        public byte Technology, Reserved1, Reserved2, Reserved3;
        public uint Chemistry, Design, Full, Alert1, Alert2, Bias, Cycles;
    }
    [StructLayout(LayoutKind.Sequential)] private struct Status { public uint PowerState, Capacity, Voltage; public int Rate; }

    [DllImport("setupapi.dll", SetLastError = true)] private static extern IntPtr SetupDiGetClassDevs(ref Guid guid, IntPtr enumerator, IntPtr parent, uint flags);
    [DllImport("setupapi.dll", SetLastError = true)] private static extern bool SetupDiEnumDeviceInterfaces(IntPtr set, IntPtr device, ref Guid guid, uint index, ref InterfaceData data);
    [DllImport("setupapi.dll", SetLastError = true, CharSet = CharSet.Unicode)] private static extern bool SetupDiGetDeviceInterfaceDetail(IntPtr set, ref InterfaceData data, IntPtr detail, uint size, out uint required, IntPtr device);
    [DllImport("setupapi.dll")] private static extern bool SetupDiDestroyDeviceInfoList(IntPtr set);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)] private static extern SafeFileHandle CreateFile(string path, uint access, uint share, IntPtr security, uint creation, uint flags, IntPtr template);
    [DllImport("kernel32.dll", SetLastError = true)] private static extern bool DeviceIoControl(SafeFileHandle device, uint code, ref uint input, int inputSize, out uint output, int outputSize, out int returned, IntPtr overlapped);
    [DllImport("kernel32.dll", SetLastError = true)] private static extern bool DeviceIoControl(SafeFileHandle device, uint code, ref Query input, int inputSize, out Information output, int outputSize, out int returned, IntPtr overlapped);
    [DllImport("kernel32.dll", SetLastError = true)] private static extern bool DeviceIoControl(SafeFileHandle device, uint code, ref WaitStatus input, int inputSize, out Status output, int outputSize, out int returned, IntPtr overlapped);

    internal static Reading? Read()
    {
        var guid = BatteryInterface;
        var set = SetupDiGetClassDevs(ref guid, IntPtr.Zero, IntPtr.Zero, 0x12);
        if (set == new IntPtr(-1)) return null;
        try
        {
            for (uint i = 0; ; i++)
            {
                var data = new InterfaceData { Size = Marshal.SizeOf<InterfaceData>() };
                if (!SetupDiEnumDeviceInterfaces(set, IntPtr.Zero, ref guid, i, ref data)) break;
                SetupDiGetDeviceInterfaceDetail(set, ref data, IntPtr.Zero, 0, out var needed, IntPtr.Zero);
                if (needed < 6 || needed > 65536) continue;
                var buffer = Marshal.AllocHGlobal((int)needed);
                try
                {
                    Marshal.WriteInt32(buffer, IntPtr.Size == 8 ? 8 : 6);
                    if (!SetupDiGetDeviceInterfaceDetail(set, ref data, buffer, needed, out _, IntPtr.Zero)) continue;
                    var path = Marshal.PtrToStringUni(IntPtr.Add(buffer, 4));
                    if (path is null) continue;
                    using var device = CreateFile(path, 0x80000000, 3, IntPtr.Zero, 3, 0, IntPtr.Zero);
                    if (device.IsInvalid) continue;
                    uint timeout = 0;
                    if (!DeviceIoControl(device, QueryTag, ref timeout, 4, out var tag, 4, out var count, IntPtr.Zero) || count != 4 || tag == 0) continue;
                    var query = new Query { Tag = tag };
                    if (!DeviceIoControl(device, QueryInformation, ref query, Marshal.SizeOf<Query>(), out var info, Marshal.SizeOf<Information>(), out count, IntPtr.Zero) || count < Marshal.SizeOf<Information>() || (info.Capabilities & SystemBattery) == 0) continue;
                    var wait = new WaitStatus { Tag = tag };
                    int? rate = DeviceIoControl(device, QueryStatus, ref wait, Marshal.SizeOf<WaitStatus>(), out var status, Marshal.SizeOf<Status>(), out count, IntPtr.Zero) && count >= Marshal.SizeOf<Status>() && status.Rate != int.MinValue ? status.Rate : null;
                    static uint? Known(uint value) => value == uint.MaxValue ? null : value;
                    return new Reading(Known(info.Design), Known(info.Full), Known(info.Cycles), (info.Capabilities & RelativeCapacity) != 0, rate);
                }
                finally { Marshal.FreeHGlobal(buffer); }
            }
        }
        finally { SetupDiDestroyDeviceInfoList(set); }
        return null;
    }
}
