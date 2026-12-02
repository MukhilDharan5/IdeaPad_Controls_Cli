using System.Buffers.Binary;
using System.ComponentModel;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;

namespace Singularity.Windows;

// Lenovo driver protocol based on Lenovo Legion Toolkit (GPL-3.0),
// LenovoLegionToolkit.Lib/Features/{BatteryFeature,FnLockFeature}.cs.
internal static class LenovoEnergy
{
    internal enum ChargeMode { Normal, Conservation, Rapid }
    private const uint Settings = 0x831020E8, Charge = 0x831020F8;
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern SafeFileHandle CreateFile(string name, uint access, uint share, IntPtr security, uint creation, uint flags, IntPtr template);
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool DeviceIoControl(SafeFileHandle device, uint code, ref uint input, uint inputSize, out uint output, uint outputSize, out uint bytes, IntPtr overlapped);

    private static uint Send(uint code, uint value)
    {
        using var device = CreateFile(@"\\.\EnergyDrv", 3, 3, IntPtr.Zero, 3, 128, IntPtr.Zero);
        if (device.IsInvalid) throw new Win32Exception(Marshal.GetLastWin32Error(), "Cannot open Lenovo energy driver");
        if (!DeviceIoControl(device, code, ref value, 4, out var output, 4, out var bytes, IntPtr.Zero)) throw new Win32Exception(Marshal.GetLastWin32Error(), "Lenovo driver request failed");
        if (bytes != 4) throw new InvalidOperationException("Unexpected Lenovo driver response length.");
        return output;
    }
    internal static bool ReadFnLock() => ReadFnLock(Send);
    private static bool ReadFnLock(Func<uint, uint, uint> send) => (send(Settings, 2) & (1u << 10)) != 0;
    internal static ChargeMode ReadChargeMode() => ReadChargeMode(Send);
    private static ChargeMode ReadChargeMode(Func<uint, uint, uint> send)
    {
        var state = BinaryPrimitives.ReverseEndianness(send(Charge, 255));
        if ((state & (1u << 17)) != 0) return (state & (1u << 26)) != 0 ? ChargeMode.Rapid : ChargeMode.Normal;
        if ((state & (1u << 29)) != 0) return ChargeMode.Conservation;
        throw new InvalidOperationException("Lenovo driver returned an unknown charging mode.");
    }
    internal static Task SetFnLockAsync(bool enabled) => SetFnLockAsync(enabled, RequireModelAsync, Send, Task.Delay);
    internal static async Task SetFnLockAsync(bool enabled, Func<Task> requireModel, Func<uint, uint, uint> send, Func<int, Task> delay)
    {
        await requireModel();
        _ = ReadFnLock(send);
        send(Settings, enabled ? 14u : 15u);
        for (var i = 0; i < 10; i++) { await delay(100); if (ReadFnLock(send) == enabled) return; }
        throw new InvalidOperationException("Fn Lock change was not confirmed by the driver.");
    }
    internal static Task SetChargeModeAsync(ChargeMode desired) => SetChargeModeAsync(desired, RequireModelAsync, Send, Task.Delay);
    internal static async Task SetChargeModeAsync(ChargeMode desired, Func<Task> requireModel, Func<uint, uint, uint> send, Func<int, Task> delay)
    {
        if (!Enum.IsDefined(desired)) throw new ArgumentOutOfRangeException(nameof(desired));
        await requireModel();
        var current = ReadChargeMode(send);
        if (current == desired) return;
        try
        {
            foreach (var command in ChargeCommands(current, desired)) send(Charge, command);
            await ConfirmChargeAsync(desired, send, delay);
        }
        catch (Exception operationError)
        {
            try
            {
                await requireModel();
                var observed = ReadChargeMode(send);
                if (observed != current)
                {
                    // Do not overwrite an unrelated external change. Normal is the
                    // documented intermediate state between Rapid and Conservation.
                    bool expectedIntermediate = current != ChargeMode.Normal && desired != ChargeMode.Normal && observed == ChargeMode.Normal;
                    if (observed != desired && !expectedIntermediate)
                        throw new InvalidOperationException("Charging mode changed outside this operation.");
                    foreach (var command in ChargeCommands(observed, current)) send(Charge, command);
                    await ConfirmChargeAsync(current, send, delay);
                }
            }
            catch (Exception restoreError)
            {
                throw new InvalidOperationException("Charging mode change failed and the original mode could not be restored. Check the current charging mode.", new AggregateException(operationError, restoreError));
            }
            throw;
        }
    }

    private static uint[] ChargeCommands(ChargeMode current, ChargeMode desired) => desired switch
    {
        ChargeMode.Conservation => current == ChargeMode.Rapid ? [8, 3] : [3],
        ChargeMode.Normal => current == ChargeMode.Conservation ? [5] : [8],
        ChargeMode.Rapid => current == ChargeMode.Conservation ? [5, 7] : [7],
        _ => throw new ArgumentOutOfRangeException(nameof(desired))
    };

    private static async Task ConfirmChargeAsync(ChargeMode desired, Func<uint, uint, uint> send, Func<int, Task> delay)
    {
        for (var i = 0; i < 10; i++) { await delay(100); if (ReadChargeMode(send) == desired) return; }
        throw new InvalidOperationException("Charging mode change was not confirmed by the driver.");
    }
    private static async Task RequireModelAsync()
    {
        if ((await LenovoHardware.ReadModelAsync()) != "82K2") throw new InvalidOperationException("Only the Lenovo 82K2 is supported.");
    }
}
