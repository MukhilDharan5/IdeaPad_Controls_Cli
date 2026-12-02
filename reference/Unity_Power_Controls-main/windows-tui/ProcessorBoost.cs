using System.ComponentModel;
using System.Runtime.InteropServices;

internal static class ProcessorBoost
{
    private static readonly Guid Processor = Guid.Parse("54533251-82be-4824-96c1-47b60b740d00");
    private static readonly Guid Boost = Guid.Parse("be337238-0d82-4146-a960-4f3749d470c7");

    [DllImport("powrprof.dll")]
    private static extern uint PowerReadACValueIndex(IntPtr root, in Guid scheme, in Guid subgroup, in Guid setting, out uint value);
    [DllImport("powrprof.dll")]
    private static extern uint PowerReadDCValueIndex(IntPtr root, in Guid scheme, in Guid subgroup, in Guid setting, out uint value);
    [DllImport("powrprof.dll")]
    private static extern uint PowerWriteACValueIndex(IntPtr root, in Guid scheme, in Guid subgroup, in Guid setting, uint value);
    [DllImport("powrprof.dll")]
    private static extern uint PowerWriteDCValueIndex(IntPtr root, in Guid scheme, in Guid subgroup, in Guid setting, uint value);
    [DllImport("powrprof.dll")]
    private static extern uint PowerSetActiveScheme(IntPtr root, in Guid scheme);

    internal static uint Read(Guid scheme, bool ac)
    {
        uint value;
        uint error = ac
            ? PowerReadACValueIndex(IntPtr.Zero, scheme, Processor, Boost, out value)
            : PowerReadDCValueIndex(IntPtr.Zero, scheme, Processor, Boost, out value);
        if (error != 0) throw new Win32Exception((int)error);
        return value;
    }

    internal static async Task WriteAsync(Guid scheme, bool ac, uint value)
    {
        uint error = ac
            ? PowerWriteACValueIndex(IntPtr.Zero, scheme, Processor, Boost, value)
            : PowerWriteDCValueIndex(IntPtr.Zero, scheme, Processor, Boost, value);
        if (error != 0) throw new Win32Exception((int)error);
        if (await WindowsPower.ActivePlanIdAsync() == scheme)
        {
            error = PowerSetActiveScheme(IntPtr.Zero, scheme);
            if (error != 0) throw new Win32Exception((int)error);
        }
        if (Read(scheme, ac) != value) throw new InvalidOperationException("Windows did not confirm the processor boost setting.");
    }
}
