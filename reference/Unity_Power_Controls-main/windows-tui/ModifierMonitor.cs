using System.Runtime.InteropServices;
using System.Text;

internal sealed class ModifierMonitor(ControlService controls)
{
    internal volatile bool Enabled;

    [DllImport("user32.dll")]
    private static extern short GetAsyncKeyState(int key);
    [DllImport("user32.dll", SetLastError = true)]
    private static extern IntPtr OpenInputDesktop(uint flags, bool inherit, uint access);
    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool GetUserObjectInformation(IntPtr handle, int index, StringBuilder information, int length, out int needed);
    [DllImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool CloseDesktop(IntPtr desktop);

    internal static bool IsInteractiveDesktop()
    {
        IntPtr desktop = OpenInputDesktop(0, false, 1);
        if (desktop == IntPtr.Zero) return false;
        try
        {
            var name = new StringBuilder(256);
            return GetUserObjectInformation(desktop, 2, name, name.Capacity * sizeof(char), out _) &&
                   string.Equals(name.ToString(), "Default", StringComparison.OrdinalIgnoreCase);
        }
        finally { CloseDesktop(desktop); }
    }

    internal async Task RunAsync(CancellationToken cancellation)
    {
        bool wasEnabled = false;
        string? lastError = null;
        try
        {
            while (!cancellation.IsCancellationRequested)
            {
                try
                {
                    bool enabled = Enabled;
                    if (enabled || wasEnabled)
                    {
                        bool active = enabled && IsInteractiveDesktop();
                        bool held = active && (GetAsyncKeyState(0x10) < 0 || GetAsyncKeyState(0x11) < 0 || GetAsyncKeyState(0x12) < 0);
                        await controls.UpdateModifierAsync(held, active);
                    }
                    wasEnabled = enabled;
                    lastError = null;
                }
                catch (Exception ex)
                {
                    wasEnabled = true;
                    if (ex.Message != lastError) PowerAutomation.WriteError(ex);
                    lastError = ex.Message;
                }
                await Task.Delay(lastError is null ? 50 : 1000, cancellation);
            }
        }
        catch (OperationCanceledException) when (cancellation.IsCancellationRequested) { }
        finally
        {
            try { await controls.UpdateModifierAsync(false, false); }
            catch (Exception ex) { PowerAutomation.WriteError(ex); }
        }
    }
}
