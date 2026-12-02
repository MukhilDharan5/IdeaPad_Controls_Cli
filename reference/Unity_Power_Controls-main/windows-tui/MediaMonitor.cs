using System.Runtime.InteropServices;
using System.Text;
using Windows.Media.Control;

internal sealed class MediaMonitor(ControlService controls)
{
    internal volatile bool Enabled;
    private string? activeSession;

    [StructLayout(LayoutKind.Sequential)]
    private struct Rect { internal int Left, Top, Right, Bottom; }
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct MonitorInfo { internal int Size; internal Rect Monitor, Work; internal uint Flags; }

    [DllImport("user32.dll")] private static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] [return: MarshalAs(UnmanagedType.Bool)] private static extern bool IsWindowVisible(IntPtr window);
    [DllImport("user32.dll")] [return: MarshalAs(UnmanagedType.Bool)] private static extern bool IsIconic(IntPtr window);
    [DllImport("user32.dll")] [return: MarshalAs(UnmanagedType.Bool)] private static extern bool GetWindowRect(IntPtr window, out Rect rect);
    [DllImport("user32.dll")] private static extern IntPtr MonitorFromWindow(IntPtr window, uint flags);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] [return: MarshalAs(UnmanagedType.Bool)] private static extern bool GetMonitorInfo(IntPtr monitor, ref MonitorInfo information);
    [DllImport("user32.dll")] private static extern uint GetWindowThreadProcessId(IntPtr window, out uint processId);
    [DllImport("kernel32.dll", SetLastError = true)] private static extern IntPtr OpenProcess(uint access, bool inherit, uint processId);
    [DllImport("kernel32.dll")] [return: MarshalAs(UnmanagedType.Bool)] private static extern bool CloseHandle(IntPtr handle);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)] [return: MarshalAs(UnmanagedType.Bool)] private static extern bool QueryFullProcessImageName(IntPtr process, uint flags, StringBuilder name, ref uint size);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)] private static extern int GetApplicationUserModelId(IntPtr process, ref uint length, StringBuilder? appId);

    private static (string? AppId, string? Executable)? ForegroundFullscreen()
    {
        if (!ModifierMonitor.IsInteractiveDesktop()) return null;
        IntPtr window = GetForegroundWindow();
        if (window == IntPtr.Zero || !IsWindowVisible(window) || IsIconic(window) || !GetWindowRect(window, out var bounds)) return null;
        IntPtr monitor = MonitorFromWindow(window, 2);
        var information = new MonitorInfo { Size = Marshal.SizeOf<MonitorInfo>() };
        if (monitor == IntPtr.Zero || !GetMonitorInfo(monitor, ref information)) return null;
        var screen = information.Monitor;
        if (Math.Abs(bounds.Left - screen.Left) > 8 || Math.Abs(bounds.Top - screen.Top) > 8 || Math.Abs(bounds.Right - screen.Right) > 8 || Math.Abs(bounds.Bottom - screen.Bottom) > 8) return null;
        _ = GetWindowThreadProcessId(window, out uint processId);
        IntPtr process = OpenProcess(0x1000, false, processId);
        if (process == IntPtr.Zero) return null;
        try
        {
            var path = new StringBuilder(1024);
            uint pathLength = (uint)path.Capacity;
            string? executable = QueryFullProcessImageName(process, 0, path, ref pathLength) ? path.ToString() : null;
            uint appIdLength = 0;
            string? appId = null;
            if (GetApplicationUserModelId(process, ref appIdLength, null) == 122 && appIdLength is > 1 and < 1024)
            {
                var buffer = new StringBuilder((int)appIdLength);
                if (GetApplicationUserModelId(process, ref appIdLength, buffer) == 0) appId = buffer.ToString();
            }
            return (appId, executable);
        }
        finally { CloseHandle(process); }
    }

    private static bool Matches(string source, (string? AppId, string? Executable) foreground)
    {
        if (!string.IsNullOrWhiteSpace(foreground.AppId) && string.Equals(source, foreground.AppId, StringComparison.OrdinalIgnoreCase)) return true;
        if (string.IsNullOrWhiteSpace(foreground.Executable)) return false;
        return string.Equals(source, foreground.Executable, StringComparison.OrdinalIgnoreCase) ||
               string.Equals(source, Path.GetFileName(foreground.Executable), StringComparison.OrdinalIgnoreCase) ||
               string.Equals(source, Path.GetFileNameWithoutExtension(foreground.Executable), StringComparison.OrdinalIgnoreCase);
    }

    private bool HasFullscreenMedia(GlobalSystemMediaTransportControlsSessionManager manager)
    {
        var foreground = ForegroundFullscreen();
        if (foreground is null) { activeSession = null; return false; }
        foreach (var session in manager.GetSessions())
        {
            string source = session.SourceAppUserModelId;
            if (string.IsNullOrWhiteSpace(source) || !Matches(source, foreground.Value)) continue;
            var playback = session.GetPlaybackInfo().PlaybackStatus;
            if (playback == GlobalSystemMediaTransportControlsSessionPlaybackStatus.Playing ||
                (playback == GlobalSystemMediaTransportControlsSessionPlaybackStatus.Paused && string.Equals(activeSession, source, StringComparison.OrdinalIgnoreCase)))
            {
                activeSession = source;
                return true;
            }
        }
        activeSession = null;
        return false;
    }

    internal async Task RunAsync(CancellationToken cancellation)
    {
        GlobalSystemMediaTransportControlsSessionManager? manager = null;
        string? lastError = null;
        try
        {
            while (!cancellation.IsCancellationRequested)
            {
                try
                {
                    if (Enabled)
                    {
                        manager ??= await GlobalSystemMediaTransportControlsSessionManager.RequestAsync();
                        await controls.UpdateMediaAsync(HasFullscreenMedia(manager), true);
                    }
                    else
                    {
                        activeSession = null;
                        await controls.UpdateMediaAsync(false, false);
                    }
                    lastError = null;
                }
                catch (Exception ex)
                {
                    if (ex.Message != lastError) PowerAutomation.WriteError(ex);
                    lastError = ex.Message;
                    manager = null;
                    try { await controls.UpdateMediaAsync(false, false); } catch (Exception restoreError) { PowerAutomation.WriteError(restoreError); }
                }
                await Task.Delay(1000, cancellation);
            }
        }
        catch (OperationCanceledException) when (cancellation.IsCancellationRequested) { }
        finally
        {
            try { await controls.UpdateMediaAsync(false, false); }
            catch (Exception ex) { PowerAutomation.WriteError(ex); }
        }
    }
}
