using global::Terminal.Gui.App;
using global::Terminal.Gui.ViewBase;
using global::Terminal.Gui.Views;
using global::Terminal.Gui.Input;
using global::Terminal.Gui.Configuration;
using global::Terminal.Gui.Testing;
using System.Collections.ObjectModel;
using System.Diagnostics;
using System.Runtime.InteropServices;
using Singularity.Client;

internal sealed class Dashboard(string? initialPage = null)
{
    private readonly IApplication app = Application.Create();
    private readonly ObservableCollection<string> visiblePages = [];
    private readonly ListView navigation = new() { X = 1, Y = 2, Width = 18, Height = Dim.Fill(2) };
    private readonly Label searchLabel = new() { X = 20, Y = 0, Text = "Search (Ctrl+F):" };
    private readonly TextField search = new() { X = 37, Y = 0, Width = Dim.Fill(2) };
    private readonly Label pageTitle = new() { X = 20, Y = 2, Width = Dim.Fill(2), Height = 1, Text = "Performance" };
    // The read-only view supports scrolling longer hardware reports.
#pragma warning disable CS0618
    private readonly TextView status = new() { X = 20, Y = 3, Width = Dim.Fill(2), Height = 8, ReadOnly = true, WordWrap = true, Text = "Loading..." };
#pragma warning restore CS0618
    private readonly Label message = new() { X = 20, Y = 21, Width = Dim.Fill(2), Height = 1 };
    private readonly Label minimumSize = new() { X = 1, Y = 1, Width = Dim.Fill(2), Height = 2, Text = "Enlarge the terminal to show the controls.", Visible = false };
    private readonly Dictionary<string, List<Button>> pageButtons = new();
    private readonly List<Button> commonButtons = [];
    private Button? compactActions;
    private readonly Dictionary<string, string> summaries = new();
    private string currentPage = "Performance";
    private bool advancedMode;
    private AgentPreferences? settingsCache;
    private string? pendingInitialPage = initialPage;
    private bool initialPageRestored;
    private long pageSaveVersion;
    private readonly SemaphoreSlim pageSaveGate = new(1, 1);
    private Task pageSaveTask = Task.CompletedTask;
    private string theme = "";
    private uint refreshSeconds = 5;
    private long lastRefresh;
    private bool rebuildingNavigation;
    private int layoutWidth = -1, layoutHeight = -1;
    private readonly RefreshCoordinator refreshCoordinator = new();
    private volatile bool closing;
    private readonly object displayOwnership = new();
    private Guid? ownedDisplayChange;
    private bool smokeMode;

    [DllImport("kernel32.dll")] private static extern IntPtr GetConsoleWindow();
    [DllImport("user32.dll")] [return: MarshalAs(UnmanagedType.Bool)] private static extern bool IsWindowVisible(IntPtr window);
    [DllImport("user32.dll")] [return: MarshalAs(UnmanagedType.Bool)] private static extern bool ShowWindow(IntPtr window, int command);
    [DllImport("user32.dll")] [return: MarshalAs(UnmanagedType.Bool)] private static extern bool SetForegroundWindow(IntPtr window);

    internal void Run()
    {
        using var uiMutex = new Mutex(false, AgentLauncher.UiMutexName);
        bool acquired;
        try { acquired = uiMutex.WaitOne(0); }
        catch (AbandonedMutexException) { acquired = true; }
        if (!acquired)
        {
            Console.Error.WriteLine("Singularity is already open.");
            return;
        }
        try { RunWindow(); }
        finally { uiMutex.ReleaseMutex(); }
    }

    internal void RunSmoke() => RunWindow(smoke: true);

    private void RunWindow(bool smoke = false)
    {
        smokeMode = smoke;
        app.Init();
        using var window = new Window { Title = "Singularity Control Center" };
        navigation.SetSource(visiblePages);
        navigation.ValueChanged += (_, _) => SelectPage();
        search.TextChanged += (_, _) => RebuildNavigation();
        search.KeyDown += (_, key) => { if (key == Key.Enter) { ShowSearchResults(); key.Handled = true; } };
        window.KeyDown += (_, key) => { if (key == Key.F.WithCtrl) { search.SetFocus(); key.Handled = true; } };
        window.Add(navigation, searchLabel, search, pageTitle, status, message, minimumSize);
        AddPageButton(window, "Performance", "Power plan", 20, 12, ChangePlan);
        AddPageButton(window, "Performance", "Windows mode", 42, 12, ChangeOverlay);
        AddPageButton(window, "Performance", "Lenovo mode", 20, 14, ChangeMode);
        AddPageButton(window, "Performance", "CPU boost", 42, 14, ChangeBoost);
        AddPageButton(window, "Battery", "Charging mode", 20, 12, ChangeCharge);
        AddPageButton(window, "Display", "Refresh rate", 20, 12, ShowDisplays);
        AddPageButton(window, "Utility", "Toggle Fn Lock", 20, 12, ToggleFn);
        AddPageButton(window, "Utility", "Keyboard settings", 42, 12, () => ConfigureKeyboard());
        AddPageButton(window, "Automation", "Power source rules", 20, 12, () => ConfigureAutomation());
        AddPageButton(window, "Settings", "Interface", 20, 12, () => ConfigureInterface());
        AddPageButton(window, "Settings", "Services", 42, 12, () => ConfigureAutomation());
        AddPageButton(window, "Settings", "Unlock", 20, 14, Unlock);
        AddPageButton(window, "Settings", "Maintenance", 42, 14, ConfigureMaintenance);
        foreach (string page in new[] { "Graphics", "Thermal", "Hardware" }) AddPageButton(window, page, "Details", 20, 12, ShowHardware);
        AddPageButton(window, "Thermal", "Power mode", 42, 12, ChangeOverlay);
        AddButton(window, "Refresh", 20, 19, Refresh);
        AddButton(window, "Restore", 34, 19, Restore);
        AddButton(window, "Exit", 48, 19, CloseOrQuit);
        compactActions = new Button { Text = "Actions", X = 20, Y = 19, Visible = false };
        compactActions.Accepting += (_, _) => ShowCompactActions();
        window.Add(compactActions);
        window.ViewportChanged += (_, _) => LayoutWindow(window);
        RebuildNavigation();
        if (smoke)
        {
            Exception? failure = null;
            app.AddTimeout(TimeSpan.FromMilliseconds(300), () =>
            {
                try
                {
                    if (minimumSize.Visible) throw new InvalidOperationException("Terminal too small for the dashboard smoke test.");
                    if (visiblePages.Contains("Thermal")) throw new InvalidOperationException("Advanced pages are visible in Basic mode.");
                    navigation.SetFocus();
                    app.GetInputInjector().InjectKey(Key.F.WithCtrl, new InputInjectionOptions { Mode = InputInjectionMode.Direct });
                    if (!search.HasFocus) throw new InvalidOperationException("Ctrl+F did not focus search.");
                    search.Text = "battery";
                    if (!visiblePages.Contains("Battery")) throw new InvalidOperationException("Search did not find Battery.");
                    search.Text = "fn lock";
                    app.AddTimeout(TimeSpan.FromMilliseconds(200), () =>
                    {
                        app.GetInputInjector().InjectKey(Key.Enter, new InputInjectionOptions { Mode = InputInjectionMode.Direct });
                        return false;
                    });
                    app.GetInputInjector().InjectKey(Key.Enter, new InputInjectionOptions { Mode = InputInjectionMode.Direct });
                    if (currentPage != "Utility" || !pageButtons["Utility"][0].HasFocus)
                        throw new InvalidOperationException("Search result did not focus Fn Lock.");
                    search.Text = "";
                    ApplyInterfaceSettings(new AgentPreferences(false, null, null, false, 8765, false, null, null, false, false, true, "", 5, false));
                    Navigate("Thermal");
                    if (currentPage != "Thermal" || !pageButtons["Thermal"][0].Visible) throw new InvalidOperationException("Advanced page navigation failed.");
                    ApplyInterfaceSettings(new AgentPreferences(false, null, null, false, 8765, false, null, null, false, false, false, "", 5, false));
                    if (visiblePages.Contains("Thermal") || currentPage == "Thermal") throw new InvalidOperationException("Basic mode did not hide the advanced page.");
                    window.Frame = new System.Drawing.Rectangle(0, 0, 52, 22);
                    LayoutWindow(window);
                    if (minimumSize.Visible || compactActions?.Visible != true) throw new InvalidOperationException("Compact terminal layout failed.");
                    window.Frame = new System.Drawing.Rectangle(0, 0, 30, 15);
                    LayoutWindow(window);
                    if (!minimumSize.Visible || navigation.Visible) throw new InvalidOperationException("Small terminal fallback failed.");
                }
                catch (Exception ex) { failure = ex; }
                finally { app.RequestStop(); }
                return false;
            });
            app.Run(window);
            app.Dispose();
            if (failure is not null) throw new InvalidOperationException("Dashboard smoke test failed.", failure);
            Console.WriteLine("Dashboard smoke test passed.");
            return;
        }
        try { AgentLauncher.Start(); }
        catch (Exception ex) { message.Text = ex.Message; }
        using var uiCancellation = new CancellationTokenSource();
        Task uiServer = TerminalUiEndpoint.ServeAsync(HandleUiRequestAsync, uiCancellation.Token);
        Refresh();
        lastRefresh = Stopwatch.GetTimestamp();
        app.AddTimeout(TimeSpan.FromSeconds(1), () =>
        {
            if (Stopwatch.GetElapsedTime(lastRefresh) >= TimeSpan.FromSeconds(refreshSeconds))
            {
                lastRefresh = Stopwatch.GetTimestamp();
                RequestRefresh(queueIfBusy: false);
            }
            return true;
        });
        app.Run(window);
        Guid? pendingChange;
        lock (displayOwnership) { closing = true; pendingChange = ownedDisplayChange; ownedDisplayChange = null; }
        try { pageSaveTask.Wait(TimeSpan.FromSeconds(2)); } catch (AggregateException) { }
        uiCancellation.Cancel();
        try { uiServer.GetAwaiter().GetResult(); } catch (OperationCanceledException) { }
        if (pendingChange is Guid pendingId)
        {
            try { TerminalAgent.SendAsync(new("display-revert", ChangeId: pendingId), TimeSpan.FromSeconds(2)).GetAwaiter().GetResult(); }
            catch (Exception) { }
        }
        app.Dispose();
    }

    private Task<TerminalUiEndpoint.Response> HandleUiRequestAsync(TerminalUiEndpoint.Request request, CancellationToken cancellation)
    {
        var result = new TaskCompletionSource<TerminalUiEndpoint.Response>(TaskCreationOptions.RunContinuationsAsynchronously);
        if (closing) return Task.FromResult(new TerminalUiEndpoint.Response(false, "The terminal is closing."));
        try
        {
            app.Invoke(() =>
            {
                if (cancellation.IsCancellationRequested || closing) { result.TrySetResult(new(false, "The terminal request expired.")); return; }
                try
                {
                    if (request.Action == "navigate") Navigate(request.Page ?? "");
                    else if (request.Action == "show")
                    {
                        IntPtr window = GetConsoleWindow();
                        if (window != IntPtr.Zero && IsWindowVisible(window)) { ShowWindow(window, 9); SetForegroundWindow(window); }
                    }
                    else if (request.Action == "hide") app.AddTimeout(TimeSpan.FromMilliseconds(250), () => { app.RequestStop(); return false; });
                    else if (request.Action != "status") throw new InvalidOperationException("Unknown terminal action.");
                    result.TrySetResult(new(true, Page: currentPage, Advanced: advancedMode, Pages: Navigation.Search("", advancedMode).Select(page => page.Name).ToArray()));
                }
                catch (Exception ex) { result.TrySetResult(new(false, ErrorText.Format(ex))); }
            });
        }
        catch (Exception ex) { result.TrySetResult(new(false, ErrorText.Format(ex))); }
        return result.Task;
    }

    private void Navigate(string name)
    {
        var page = Navigation.Pages.FirstOrDefault(item => string.Equals(item.Name, name, StringComparison.OrdinalIgnoreCase));
        if (page is null || (page.Advanced && !advancedMode)) throw new InvalidOperationException("The requested page is not visible.");
        search.Text = "";
        int index = visiblePages.IndexOf(page.Name);
        if (index < 0) throw new InvalidOperationException("The requested page is unavailable.");
        navigation.SelectedItem = index;
        SelectPage();
    }

    private void ShowSearchResults()
    {
        var results = Navigation.SearchControls(search.Text?.ToString() ?? "", advancedMode).ToArray();
        if (results.Length == 0) { message.Text = "No matching controls. Enter a search term."; return; }
        int selected = Choose("Search results", "Select a setting to open", results.Select(item => $"{item.Page}  /  {item.Name}").ToArray());
        if (selected < 0 || selected >= results.Length) return;
        var item = results[selected];
        Navigate(item.Page);
        switch (item.Id)
        {
            case "theme": ConfigureInterface(1); break;
            case "interval": ConfigureInterface(2); break;
            case "remember": ConfigureInterface(3); break;
            case "monitor-cpu": ConfigureMonitoring(0); break;
            case "monitor-gpu": ConfigureMonitoring(1); break;
            case "monitor-battery": ConfigureMonitoring(2); break;
            case "monitor-thermal": ConfigureMonitoring(3); break;
            case "monitor-background": ConfigureMonitoring(4); break;
            case "modifier": ConfigureKeyboard(0); break;
            case "media": ConfigureKeyboard(1); break;
            case "login": ConfigureAutomation(2); break;
            case "api": ConfigureAutomation(3); break;
            case "diagnostics": ExportDiagnostics(); break;
            case "logs": ShowLogs(); break;
            case "reset": ResetSettings(); break;
            default:
                int index = item.Id switch { "overlay" or "cooling" => 1, "mode" => 2, "boost" => 3, "unlock" => 2, _ => 0 };
                if (pageButtons.TryGetValue(item.Page, out var buttons) && index < buttons.Count) buttons[index].SetFocus();
                break;
        }
    }

    private void AddButton(Window window, string text, int x, int y, Action action)
    {
        var button = new Button { Text = text, X = x, Y = y };
        button.Accepting += (_, _) => action();
        commonButtons.Add(button);
        window.Add(button);
    }

    private void LayoutWindow(Window window)
    {
        int width = window.Viewport.Width, height = window.Viewport.Height;
        if (width <= 0 || height <= 0 || (width == layoutWidth && height == layoutHeight)) return;
        layoutWidth = width;
        layoutHeight = height;
        bool tooSmall = width < 38 || height < 19;
        minimumSize.Visible = tooSmall;
        navigation.Visible = searchLabel.Visible = search.Visible = pageTitle.Visible = status.Visible = message.Visible = !tooSmall;
        if (tooSmall)
        {
            foreach (var buttons in pageButtons.Values) foreach (var button in buttons) button.Visible = false;
            foreach (var button in commonButtons) button.Visible = false;
            if (compactActions is not null) compactActions.Visible = false;
            return;
        }
        bool narrow = width < 70;
        int navWidth = width < 55 ? 12 : 18;
        int content = navWidth + 2;
        int firstButton = Math.Max(6, height - 12);
        navigation.Width = navWidth;
        searchLabel.X = content;
        searchLabel.Text = narrow ? "Find:" : "Find ^F / Enter:";
        search.X = content + (narrow ? 6 : 17);
        pageTitle.X = content;
        status.X = content;
        status.Height = Math.Max(2, firstButton - 4);
        message.X = content;
        message.Y = height - 2;
        foreach (var buttons in pageButtons.Values)
            for (int index = 0; index < buttons.Count; index++)
            {
                buttons[index].X = content + (narrow ? 0 : index % 2 * 22);
                buttons[index].Y = firstButton + (narrow ? index * 2 : index / 2 * 2);
            }
        for (int index = 0; index < commonButtons.Count; index++)
        {
            commonButtons[index].Visible = !narrow;
            commonButtons[index].X = content + index * 14;
            commonButtons[index].Y = height - 4;
        }
        if (compactActions is not null)
        {
            compactActions.Visible = narrow;
            compactActions.X = content;
            compactActions.Y = height - 4;
        }
        SelectPage();
    }

    private void ShowCompactActions()
    {
        int choice = Choose("Actions", "Choose an action", ["Refresh", "Restore", "Exit"]);
        if (choice == 0) Refresh();
        else if (choice == 1) Restore();
        else if (choice == 2) CloseOrQuit();
    }

    private void ConfigureMaintenance()
    {
        int choice = Choose("Maintenance", "Choose an action", ["Export diagnostics", "Logs", "Reset settings"]);
        if (choice == 0) ExportDiagnostics();
        else if (choice == 1) ShowLogs();
        else if (choice == 2) ResetSettings();
    }

    private int Choose(string title, string description, IReadOnlyList<string> choices)
    {
        if (choices.Count == 0) return -1;
        int selected = -1;
        using var dialog = new Dialog { Title = title, Width = Dim.Percent(90), Height = Dim.Percent(75) };
        var label = new Label { X = 1, Y = 1, Width = Dim.Fill(1), Height = 2, Text = description };
        var list = new ListView { X = 1, Y = 3, Width = Dim.Fill(1), Height = Dim.Fill(3) };
        list.SetSource(new ObservableCollection<string>(choices));
        list.SelectedItem = 0;
        var select = new Button { X = 1, Y = Pos.AnchorEnd(2), Text = "Select" };
        var cancel = new Button { X = 15, Y = Pos.AnchorEnd(2), Text = "Cancel" };
        void Accept() { selected = list.SelectedItem ?? -1; app.RequestStop(dialog); }
        select.Accepting += (_, _) => Accept();
        list.Accepting += (_, _) => Accept();
        cancel.Accepting += (_, _) => app.RequestStop(dialog);
        dialog.Add(label, list, select, cancel);
        dialog.Initialized += (_, _) => list.SetFocus();
        app.Run(dialog);
        return selected;
    }

    private void AddPageButton(Window window, string page, string text, int x, int y, Action action)
    {
        var button = new Button { Text = text, X = x, Y = y, Visible = false };
        button.Accepting += (_, _) => action();
        if (!pageButtons.TryGetValue(page, out var buttons)) pageButtons[page] = buttons = [];
        buttons.Add(button);
        window.Add(button);
    }

    private void RebuildNavigation()
    {
        rebuildingNavigation = true;
        try
        {
        string query = search.Text?.ToString()?.Trim() ?? "";
        var matches = Navigation.Search(query, advancedMode).Select(page => page.Name).ToArray();
        visiblePages.Clear();
        foreach (string page in matches) visiblePages.Add(page);
        if (visiblePages.Count == 0)
        {
            currentPage = "";
            pageTitle.Text = "No matching settings";
            status.Text = "";
            foreach (var buttons in pageButtons.Values) foreach (var button in buttons) button.Visible = false;
            return;
        }
        int selected = visiblePages.IndexOf(currentPage);
        navigation.SelectedItem = selected < 0 ? 0 : selected;
        }
        finally { rebuildingNavigation = false; }
        SelectPage();
    }

    private void SelectPage()
    {
        if (minimumSize.Visible || rebuildingNavigation || navigation.SelectedItem is not int selected || selected < 0 || selected >= visiblePages.Count) return;
        string previous = currentPage;
        currentPage = visiblePages[selected];
        pageTitle.Text = currentPage;
        foreach (var (page, buttons) in pageButtons) foreach (var button in buttons) button.Visible = page == currentPage;
        status.Text = summaries.GetValueOrDefault(currentPage, "Loading...");
        if (currentPage != previous && !smokeMode)
        {
            SaveCurrentPage();
            Refresh();
        }
    }

    private void SaveCurrentPage()
    {
        if (!initialPageRestored || settingsCache?.RememberPage != true) return;
        string page = currentPage;
        long version = Interlocked.Increment(ref pageSaveVersion);
        pageSaveTask = Task.Run(async () =>
        {
            await pageSaveGate.WaitAsync();
            try
            {
                if (version == Interlocked.Read(ref pageSaveVersion)) await TerminalAgent.SendAsync(new("preferences", LastPage: page));
            }
            catch (Exception ex) { Post(() => message.Text = ErrorText.Format(ex)); }
            finally { pageSaveGate.Release(); }
        });
    }

    private void Refresh() => RequestRefresh(queueIfBusy: true);

    private void RequestRefresh(bool queueIfBusy)
    {
        if (closing || !refreshCoordinator.TryBegin(queueIfBusy)) return;
        string selectedPage = currentPage;
        bool selectedAdvanced = advancedMode;
        _ = Task.Run(async () =>
        {
            try
            {
            var performance = new List<string>();
            var batteryLines = new List<string>();
            var utility = new List<string>();
            var snapshotTask = ReadFromAgentAsync((client, token) => client.ReadSnapshotAsync(token));
            var powerTask = ReadPowerAsync();
            var lenovoTask = ReadFromAgentAsync((client, token) => client.ReadLenovoStateAsync(token));
            var chargeTask = ReadFromAgentAsync((client, token) => client.ReadChargeModeAsync(token));
            var displayTask = ReadDisplayAsync();
            var capabilityTask = selectedPage == "Hardware" ? ReadFromAgentAsync((client, token) => client.ReadCapabilitiesAsync(token)) : null;
            AgentPreferences? preferences = null;
            try
            {
                using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(20));
                preferences = await new AgentClient().ReadPreferencesAsync(timeout.Token);
                var loaded = preferences;
                Post(() =>
                {
                    settingsCache = loaded;
                    ApplyInterfaceSettings(loaded);
                    if (!initialPageRestored)
                    {
                        initialPageRestored = true;
                        string page = Navigation.ResolveInitialPage(pendingInitialPage, loaded.RememberPage, loaded.LastPage, advancedMode);
                        pendingInitialPage = null;
                        try { Navigate(page); } catch (Exception ex) { message.Text = ErrorText.Format(ex); }
                    }
                });
            }
            catch (Exception) { }
            var monitoring = preferences;
            var batteryTask = selectedPage == "Battery" && monitoring?.MonitorBattery == true ? ReadFromAgentAsync((client, token) => client.ReadBatteryPowerAsync(token)) : null;
            var detailTask = selectedPage is "Hardware" or "Graphics" or "Thermal" || (selectedPage == "Battery" && selectedAdvanced) ? ReadHardwareAsync(monitoring, defaultEnabled: false) : null;
            AgentSnapshot? snapshot = null;
            try
            {
                snapshot = await snapshotTask;
            }
            catch (Exception ex) { batteryLines.Add($"Application status unavailable: {ErrorText.Format(ex)}"); }
            if (snapshot is not null)
            {
                string charge = snapshot.BatteryPercent is int percent ? $"{percent}%" : "unavailable";
                string source = snapshot.PowerSource == 1 ? "AC" : snapshot.PowerSource == 0 ? "Battery" : "Unknown source";
                int? flags = snapshot.BatteryFlags;
                string charging = flags is int f && f != 255 && (f & 128) != 0 ? "No battery" : flags is int g && g != 255 && (g & 8) != 0 ? "Charging" : "Not charging or unavailable";
                batteryLines.Add($"Battery: {charge}  |  {source}  |  {charging}");
            }
            try
            {
                var power = await powerTask;
                string plan = power.ActivePlan is Guid id ? power.Plans.FirstOrDefault(p => p.Id == id)?.Name ?? id.ToString() : power.ActivePlanError ?? "unavailable";
                performance.Add($"Power plan: {plan}");
                performance.Add(power.ConfiguredMode is { } configured
                    ? $"Windows power mode: {configured.Name}" + (power.EffectiveMode is { } effective && configured.Id != effective.Id ? $" (effective: {effective.Name})" : "")
                    : $"Windows power mode: {power.ModeError ?? "unavailable"}");
            }
            catch (Exception) { performance.Add("Power plan: unavailable\nWindows power mode: unavailable"); }
            try
            {
                var lenovo = await lenovoTask;
                var mode = lenovo.Mode switch { 1 => "Quiet", 2 => "Balanced", 3 => "Performance", _ => "Unknown" };
                performance.Add($"Lenovo: {lenovo.Model}  |  {mode}");
            }
            catch (Exception ex) { performance.Add($"Lenovo mode unavailable: {ErrorText.Format(ex)}"); }
            try { batteryLines.Add($"Charging mode: {await chargeTask}"); }
            catch (Exception ex) { batteryLines.Add($"Charging mode unavailable: {ErrorText.Format(ex)}"); }
            if (selectedPage == "Battery")
            {
                try
                {
                    if (batteryTask is null) batteryLines.Add(monitoring is null ? "Battery power: monitoring preference unavailable" : "Battery power: monitoring disabled");
                    else
                    {
                        var metric = await batteryTask;
                        batteryLines.Add(metric.Value is double watts ? $"Battery power: {watts:0.##} {metric.Unit} ({metric.Source})" : $"Battery power: {metric.UnavailableReason}");
                    }
                }
                catch (Exception) { batteryLines.Add("Battery power: unavailable"); }
            }
            if (snapshot?.FnLock is bool fn)
                utility.Add($"Fn Lock: {(fn ? "On" : "Off")}{(snapshot.ModifierSuspended ? " (modifier held)" : snapshot.AutoFnActive ? " (fullscreen media)" : "")}");
            else utility.Add($"Fn Lock unavailable: {snapshot?.FnLockError ?? "application unavailable"}");
            string display;
            try { var state = await displayTask; display = state.Summary ?? state.UnavailableReason ?? "Display information unavailable"; }
            catch (Exception ex) { display = ErrorText.Format(ex); }
            string automation;
            string settingsText;
            if (preferences is not null)
            {
                automation = $"Power source rules: {(preferences.Enabled ? "On" : "Off")}\nApply on startup: {(preferences.ApplyStartup ? "On" : "Off")}";
                string background = !preferences.BackgroundMonitoring ? "Off" : preferences.AdvancedMode ? "On" : "Paused (Advanced mode off)";
                settingsText = $"Advanced mode: {(preferences.AdvancedMode ? "On" : "Off")}\nLocal API: {(preferences.ApiEnabled ? $"On, port {preferences.ApiPort}" : "Off")}\nRefresh interval: {preferences.RefreshSeconds} seconds\nBackground monitoring: {background}";
            }
            else automation = settingsText = "Settings unavailable";
            AgentHardware? hardware = null;
            string? detailError = null;
            if (detailTask is not null)
            {
                try { hardware = await detailTask; }
                catch (Exception ex) { detailError = ErrorText.Format(ex); }
            }
            AgentCapability[]? capabilities = null;
            string? capabilityError = null;
            if (capabilityTask is not null)
            {
                try { capabilities = await capabilityTask; }
                catch (Exception ex) { capabilityError = ErrorText.Format(ex); }
            }
            var values = new Dictionary<string, string>
            {
                ["Performance"] = string.Join('\n', performance),
                ["Battery"] = string.Join('\n', batteryLines) + (selectedPage == "Battery" && selectedAdvanced && hardware is not null ? "\n" + FilterDetails(FormatHardware(hardware), "Battery") : ""),
                ["Display"] = display,
                ["Utility"] = string.Join('\n', utility),
                ["Automation"] = automation,
                ["Settings"] = settingsText,
                ["About"] = "Singularity Control Center for Windows\nGPL-3.0-or-later\nLenovo IdeaPad Gaming 3 15ACH6 (82K2)"
            };
            if (selectedPage is "Hardware" or "Graphics" or "Thermal")
                values[selectedPage] = hardware is null ? detailError ?? "Hardware information unavailable" : selectedPage switch
                {
                    "Graphics" => FormatGraphics(hardware),
                    "Thermal" => FormatThermal(hardware),
                    _ => FormatHardware(hardware) + "\n\n" + FormatCapabilities(capabilities, capabilityError)
                };
            Post(() =>
            {
                foreach (var (page, value) in values) summaries[page] = value;
                string next = summaries.GetValueOrDefault(currentPage, "Loading...");
                if (status.Text != next) status.Text = next;
            });
            }
            catch (Exception ex) { Post(() => message.Text = ErrorText.Format(ex)); }
            finally { if (refreshCoordinator.Complete()) Post(Refresh); }
        });
    }

    private static string FilterDetails(string details, string prefix)
    {
        string[] lines = details.Split('\n').Where(line => line.TrimStart().StartsWith(prefix, StringComparison.OrdinalIgnoreCase)).ToArray();
        return lines.Length == 0 ? $"{prefix} information unavailable" : string.Join('\n', lines);
    }

    private static async Task<AgentPowerState> ReadPowerAsync()
    {
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(40));
        return await new AgentClient().ReadPowerStateAsync(timeout.Token);
    }

    private static async Task<T> ReadFromAgentAsync<T>(Func<AgentClient, CancellationToken, Task<T>> read)
    {
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(20));
        return await read(new AgentClient(), timeout.Token);
    }

    private static async Task<AgentDisplayState> ReadDisplayAsync()
    {
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(20));
        return await new AgentClient().ReadDisplayStateAsync(timeout.Token);
    }

    private static async Task<AgentHardware> ReadHardwareAsync(AgentPreferences? preferences = null, bool defaultEnabled = true)
    {
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(20));
        return await new AgentClient().ReadHardwareAsync(timeout.Token, preferences?.MonitorCpu ?? defaultEnabled, preferences?.MonitorGpu ?? defaultEnabled,
            preferences?.MonitorBattery ?? defaultEnabled, preferences?.MonitorThermal ?? defaultEnabled);
    }

    private static string FormatHardware(AgentHardware hardware)
    {
        var lines = new List<string>
        {
            $"Manufacturer: {hardware.Manufacturer ?? "unavailable"}", $"Model: {hardware.Model ?? "unavailable"}",
            $"BIOS: {hardware.Bios ?? "unavailable"}", $"CPU: {hardware.Cpu ?? "unavailable"}",
            hardware.CpuFrequencyMhz is double frequency ? $"Reported CPU frequency: {frequency:0.##} MHz (WMI)" : $"CPU frequency: {hardware.CpuFrequencyError ?? "unavailable"}"
        };
        if (hardware.Graphics.Length == 0) lines.Add("Graphics: unavailable");
        else lines.AddRange(hardware.Graphics.Select(value => $"Graphics: {value}"));
        if (hardware.ThermalZonesC.Length == 0) lines.Add($"Thermal zones: {hardware.ThermalError ?? "unavailable"}");
        else lines.AddRange(hardware.ThermalZonesC.Select(value => $"Thermal zone: {value:0.#} C (ACPI WMI)"));
        if (hardware.Battery is { } battery)
        {
            string unit = battery.Relative ? "relative units" : "mWh";
            if (battery.Design is uint design) lines.Add($"Battery design capacity: {design} {unit}");
            if (battery.Full is uint full) lines.Add($"Battery full capacity: {full} {unit}");
            if (battery.HealthPercent is double health) lines.Add($"Battery health: {health:0.0}% (calculated)");
            if (battery.Cycles is uint cycles) lines.Add($"Battery cycles: {cycles}");
            lines.Add(battery.PowerWatts is double power ? $"Battery power: {power:0.##} W" : "Battery power: unavailable");
        }
        else lines.Add($"Battery details: {hardware.BatteryError ?? "unavailable"}");
        if (hardware.SystemError is not null) lines.Add(hardware.SystemError);
        return string.Join('\n', lines);
    }

    internal static string FormatGraphics(AgentHardware hardware)
    {
        var lines = hardware.Graphics.Length == 0 ? new List<string> { "Graphics devices: unavailable" } : hardware.Graphics.Select(name => $"Graphics: {name}").ToList();
        lines.Add("Runtime power state and policy: unavailable");
        lines.Add("D3cold state: unavailable");
        lines.Add(hardware.GpuMonitoringEnabled ? "GPU temperature, power and activity: unavailable" : "GPU monitoring disabled");
        if (hardware.GpuMonitoringEnabled) lines.Add("GPU management interfaces are not queried while sleep safety is unverified.");
        return string.Join('\n', lines);
    }

    internal static string FormatCapabilities(AgentCapability[]? capabilities, string? error = null)
    {
        if (capabilities is null) return $"Capabilities: {error ?? "unavailable"}";
        var lines = new List<string> { "Capabilities (availability is checked again before changes):" };
        lines.AddRange(capabilities.Select(item => $"{item.Name}: {(item.Writable ? "Ready to change" : item.Readable ? "Read only" : "Unavailable")} — {item.Reason}"));
        return string.Join('\n', lines);
    }

    internal static string FormatThermal(AgentHardware hardware)
    {
        var lines = new List<string> { "CPU and GPU temperatures: unavailable", "Fan speed: unavailable", "Cooling follows the active firmware and power mode." };
        if (hardware.ThermalZonesC.Length == 0) lines.Add($"ACPI thermal zones: {hardware.ThermalError ?? "unavailable"}");
        else lines.AddRange(hardware.ThermalZonesC.Select(value => $"ACPI thermal zone: {value:0.#} C (sensor location unknown)"));
        return string.Join('\n', lines);
    }

    private void Post(Action action)
    {
        if (closing) return;
        try { app.Invoke(action); }
        catch (NotInitializedException) when (closing) { }
        catch (ObjectDisposedException) when (closing) { }
    }

    private void Execute(Func<Task> action, Action? onSuccess = null)
    {
        message.Text = "Applying...";
        _ = Task.Run(async () =>
        {
            try { await action(); Post(() => { onSuccess?.Invoke(); message.Text = "Updated."; Refresh(); }); }
            catch (Exception ex) { Post(() => message.Text = ErrorText.Format(ex)); }
        });
    }

    private void ApplyInterfaceSettings(AgentPreferences settings)
    {
        bool rebuild = advancedMode != settings.AdvancedMode;
        advancedMode = settings.AdvancedMode;
        refreshSeconds = Math.Clamp(settings.RefreshSeconds, 3u, 60u);
        if (theme != settings.Theme)
        {
            string selected = string.IsNullOrWhiteSpace(settings.Theme) ? ThemeManager.DEFAULT_THEME_NAME : settings.Theme;
            if (ThemeManager.GetThemeNames().Contains(selected, StringComparer.OrdinalIgnoreCase))
            {
                ThemeManager.Theme = selected;
                theme = settings.Theme;
            }
        }
        if (rebuild) RebuildNavigation();
    }

    private void ConfigureInterface(int? initialChoice = null)
    {
        string[] options = advancedMode ? ["Advanced mode", "Theme", "Refresh interval", "Remember last page", "Monitoring"] : ["Advanced mode", "Theme", "Refresh interval", "Remember last page"];
        int choice = initialChoice ?? Choose("Interface", "Choose a setting", options);
        if (choice == 0)
        {
            bool value = !advancedMode;
            Execute(() => TerminalAgent.SendAsync(new("preferences", AdvancedMode: value)));
        }
        else if (choice == 1)
        {
            string[] themes = ThemeManager.GetThemeNames().ToArray();
            int selected = Choose("Theme", "Choose a terminal theme", themes);
            if (selected >= 0 && selected < themes.Length)
                Execute(() => TerminalAgent.SendAsync(new("preferences", Theme: themes[selected])));
        }
        else if (choice == 2)
        {
            uint[] seconds = [3, 5, 10, 30, 60];
            int selected = Choose("Refresh interval", "Choose an interval", seconds.Select(value => $"{value} seconds").ToArray());
            if (selected >= 0 && selected < seconds.Length)
                Execute(() => TerminalAgent.SendAsync(new("preferences", RefreshSeconds: seconds[selected])));
        }
        else if (choice == 3)
        {
            if (settingsCache is null) { message.Text = "Settings are still loading. Try again."; return; }
            bool enabled = settingsCache.RememberPage;
            int selected = MessageBox.Query(app, "Remember last page", $"Currently {(enabled ? "enabled" : "disabled")}.", "Enable", "Disable", "Cancel") ?? -1;
            if (selected is 0 or 1) Execute(() => TerminalAgent.SendAsync(new("preferences", RememberPage: selected == 0, LastPage: selected == 0 ? currentPage : null)));
        }
        else if (choice == 4 && advancedMode) ConfigureMonitoring();
    }

    private void ConfigureMonitoring(int? initialChoice = null)
    {
        if (!advancedMode) return;
        if (settingsCache is null) { message.Text = "Settings are still loading. Try again."; return; }
        int item = initialChoice ?? Choose("Monitoring", "Choose a sensor category", ["CPU", "Graphics", "Battery", "Thermal", "Background monitoring"]);
        if (item is < 0 or > 4) return;
        bool enabled = item switch { 0 => settingsCache.MonitorCpu, 1 => settingsCache.MonitorGpu, 2 => settingsCache.MonitorBattery, 3 => settingsCache.MonitorThermal, _ => settingsCache.BackgroundMonitoring };
        string description = item == 4 ? "Sample enabled CPU, battery and thermal sensors every 30 seconds, including when the terminal is closed. " : "";
        int selected = MessageBox.Query(app, "Monitoring", $"{description}Currently {(enabled ? "enabled" : "disabled")}.", "Enable", "Disable", "Cancel") ?? -1;
        if (selected is not (0 or 1)) return;
        bool value = selected == 0;
        var command = item switch
        {
            0 => new AgentCommand("preferences", MonitorCpu: value),
            1 => new AgentCommand("preferences", MonitorGpu: value),
            2 => new AgentCommand("preferences", MonitorBattery: value),
            3 => new AgentCommand("preferences", MonitorThermal: value),
            _ => new AgentCommand("preferences", BackgroundMonitoring: value)
        };
        Execute(() => TerminalAgent.SendAsync(command));
    }

    private void ConfigureKeyboard(int? initialFeature = null)
    {
        try
        {
            var settings = settingsCache ?? throw new InvalidOperationException("Settings are still loading. Try again.");
            int feature = initialFeature ?? Choose("Keyboard automation", "Choose a feature", ["Modifier keys", "Fullscreen media"]);
            if (feature is < 0 or > 1) return;
            bool enabled = feature == 0 ? settings.ModifierOverride : settings.AutoFnLock;
            string description = feature == 0 ? "Temporarily disable Fn Lock while Ctrl, Shift or Alt is held." : "Temporarily enable Fn Lock for matching fullscreen media.";
            int choice = MessageBox.Query(app, "Keyboard automation", $"{description} Currently {(enabled ? "enabled" : "disabled")}.", "Enable", "Disable", "Cancel") ?? -1;
            if (choice is 0 or 1)
                Execute(() => TerminalAgent.SendAsync(feature == 0 ? new("preferences", ModifierOverride: choice == 0) : new("preferences", AutoFnLock: choice == 0)));
        }
        catch (Exception ex) { message.Text = ErrorText.Format(ex); }
    }

    private void ShowLogs()
    {
        _ = Task.Run(async () =>
        {
            try
            {
                var entries = await ReadFromAgentAsync((client, token) => client.ReadLogsAsync(token));
                string log = entries.Length == 0 ? "No entries." : string.Join('\n', entries.Select(entry => $"{entry.Timestamp:u} {entry.Level}: {entry.Message}"));
                Post(() => ShowLogDialog(log));
            }
            catch (Exception ex) { Post(() => message.Text = ErrorText.Format(ex)); }
        });
    }

    private void ShowLogDialog(string log)
    {
        using var dialog = new Dialog { Title = "Operational log", Width = Dim.Percent(90), Height = Dim.Percent(80) };
#pragma warning disable CS0618
        var text = new TextView { X = 1, Y = 1, Width = Dim.Fill(1), Height = Dim.Fill(3), ReadOnly = true, WordWrap = true, Text = log };
#pragma warning restore CS0618
        var close = new Button { X = 1, Y = Pos.AnchorEnd(2), Text = "Close" };
        var clear = new Button { X = 15, Y = Pos.AnchorEnd(2), Text = "Clear" };
        close.Accepting += (_, _) => app.RequestStop(dialog);
        clear.Accepting += (_, _) => { app.RequestStop(dialog); Execute(() => TerminalAgent.SendAsync(new("clear-logs"))); };
        dialog.Add(text, close, clear);
        dialog.Initialized += (_, _) => text.SetFocus();
        app.Run(dialog);
    }

    private void ResetSettings()
    {
        int choice = MessageBox.Query(app, "Reset settings", "Reset preferences and stop keyboard automation? Local API settings are retained.", "Reset", "Cancel") ?? -1;
        if (choice == 0) Execute(() => TerminalAgent.SendAsync(new("reset-preferences")));
    }

    private void ExportDiagnostics()
    {
        _ = Task.Run(async () =>
        {
            try
            {
                var hardware = await ReadHardwareAsync();
                var display = await ReadDisplayAsync();
                string directory = Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments);
                if (string.IsNullOrWhiteSpace(directory) || !Directory.Exists(directory)) throw new InvalidOperationException("The Documents folder is unavailable.");
                string path = Path.Combine(directory, $"Singularity-diagnostics-{DateTime.UtcNow:yyyyMMdd-HHmmss}-{Guid.NewGuid():N}.json");
                await using var stream = new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.None);
                await System.Text.Json.JsonSerializer.SerializeAsync(stream, new { capturedAt = DateTimeOffset.UtcNow, hardware, displays = display.Summary }, new System.Text.Json.JsonSerializerOptions { WriteIndented = true });
                Post(() => message.Text = $"Saved to {path}");
            }
            catch (Exception ex) { Post(() => message.Text = ErrorText.Format(ex)); }
        });
    }

    private void ChangePlan()
    {
        _ = Task.Run(async () =>
        {
            try
            {
                var state = await ReadPowerAsync();
                if (state.PlansError is not null) throw new InvalidOperationException(state.PlansError);
                IReadOnlyList<AgentPowerPlan> plans = state.Plans;
                Post(() =>
                {
                    if (plans.Count == 0) { message.Text = "No power plans available."; return; }
                    int choice = Choose("Power plan", "Select a plan", plans.Select(p => p.Name).ToArray());
                    if (choice >= 0 && choice < plans.Count) Execute(() => TerminalAgent.SendAsync(new("plan", plans[choice].Id.ToString())));
                });
            }
            catch (Exception ex) { Post(() => message.Text = ex.Message); }
        });
    }

    private void ChangeOverlay()
    {
        int choice = Choose("Windows power mode", "Select a mode", ["Best efficiency", "Balanced", "Best performance"]);
        Guid[] values = [Guid.Parse("961cc777-2547-4f9d-8174-7d86181b8a7a"), Guid.Empty, Guid.Parse("ded574b5-45a0-4f42-8737-46345c09c238")];
        if (choice >= 0 && choice < values.Length) Execute(() => TerminalAgent.SendAsync(new("overlay", values[choice].ToString())));
    }

    private void ChangeMode()
    {
        int choice = Choose("Lenovo performance", "Select a mode", ["Quiet", "Balanced", "Performance"]);
        if (choice is >= 0 and < 3) Execute(() => TerminalAgent.SendAsync(new("mode", (choice + 1).ToString())));
    }

    private void ChangeCharge()
    {
        int choice = Choose("Charging", "Select a mode", ["Normal", "Conservation", "Rapid"]);
        if (choice is >= 0 and < 3) Execute(() => TerminalAgent.SendAsync(new("charge", new[] { "Normal", "Conservation", "Rapid" }[choice])));
    }

    private void ToggleFn() => Execute(() => TerminalAgent.SendAsync(new("toggle-fn")));
    private void Restore() => Execute(() => TerminalAgent.SendAsync(new("restore")));
    private void Unlock() => Execute(() => TerminalAgent.SendAsync(new("unlock"), TimeSpan.FromSeconds(150)));

    private void ChangeBoost()
    {
        int source = MessageBox.Query(app, "CPU boost", "Select the power source", "AC", "Battery", "Cancel") ?? -1;
        if (source is < 0 or > 1) return;
        _ = Task.Run(async () =>
        {
            try
            {
                var power = await ReadPowerAsync();
                Guid plan = power.ActivePlan ?? throw new InvalidOperationException(power.ActivePlanError ?? "Active power plan unavailable.");
                uint current = await ReadFromAgentAsync((client, token) => client.ReadBoostAsync(plan, source == 0, token));
                Post(() =>
                {
                    string state = current == 0 ? "Disabled" : $"Enabled (Windows policy {current})";
                    int value = MessageBox.Query(app, "CPU boost", $"Current setting: {state}", "Enabled", "Disabled", "Cancel") ?? -1;
                    if (value is 0 or 1) Execute(() => TerminalAgent.SendAsync(new("boost", Ac: source == 0, Enabled: value == 0, Plan: plan)));
                });
            }
            catch (Exception ex) { Post(() => message.Text = ex.Message); }
        });
    }

    private void CloseOrQuit()
    {
        int choice = MessageBox.Query(app, "Close Singularity", "Close leaves the application running. Quit stops it.", "Close", "Quit", "Cancel") ?? -1;
        if (choice == 0) app.RequestStop();
        else if (choice == 1) Execute(() => TerminalAgent.SendAsync(new("quit")), () => app.RequestStop());
    }

    private void ShowHardware()
    {
        _ = Task.Run(async () =>
        {
            try
            {
                string information = FormatHardware(await ReadHardwareAsync());
                Post(() => MessageBox.Query(app, "Hardware", information, "Close"));
            }
            catch (Exception ex) { Post(() => message.Text = ex.Message); }
        });
    }

    private void ShowDisplays()
    {
        _ = Task.Run(async () =>
        {
            try
            {
                var state = await ReadDisplayAsync();
                Post(() =>
                {
                    string information = state.Summary ?? state.UnavailableReason ?? "Display information unavailable.";
                    if (state.Mode is not { } display) { MessageBox.Query(app, "Displays", information + "\n" + state.UnavailableReason, "Close"); return; }
                    uint[] rates = display.Rates.Where(rate => rate != display.Frequency).ToArray();
                    if (rates.Length == 0) { MessageBox.Query(app, "Displays", information + "\nNo other compatible refresh rates are available.", "Close"); return; }
                    int selected = Choose("Displays", information + "\nChoose a refresh rate.", rates.Select(rate => $"{rate} Hz").ToArray());
                    if (selected < 0 || selected >= rates.Length) return;
                    message.Text = "Applying display mode...";
                    _ = Task.Run(async () =>
                    {
                        try
                        {
                            using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(20));
                            var change = await new AgentClient().ApplyDisplayAsync(rates[selected], timeout.Token);
                            bool revertImmediately;
                            lock (displayOwnership)
                            {
                                revertImmediately = closing;
                                if (!closing) ownedDisplayChange = change.Id;
                            }
                            if (revertImmediately)
                            {
                                await new AgentClient().SendAsync(new AgentCommand("display-revert", ChangeId: change.Id), timeout.Token);
                                return;
                            }
                            Post(() =>
                            {
                                int choice = MessageBox.Query(app, "Keep display mode?", $"Keep {change.Rate} Hz? The previous mode returns after 15 seconds.", "Keep", "Revert") ?? -1;
                                Execute(() => TerminalAgent.SendAsync(new(choice == 0 ? "display-confirm" : "display-revert", ChangeId: change.Id)), () =>
                                {
                                    lock (displayOwnership) { if (ownedDisplayChange == change.Id) ownedDisplayChange = null; }
                                });
                            });
                        }
                        catch (Exception ex) { Post(() => message.Text = ErrorText.Format(ex)); }
                    });
                });
            }
            catch (Exception ex) { Post(() => message.Text = ErrorText.Format(ex)); }
        });
    }

    private void ConfigureAutomation(int? initialChoice = null)
    {
        int selected = initialChoice ?? Choose("Settings", "Choose a background service", ["Configure rules", "Disable rules", "Login startup", "Local API", "Keyboard"]);
        if (selected == 1)
        {
            try
            {
                Execute(() => TerminalAgent.SendAsync(new("automation-disable")));
            }
            catch (Exception ex) { message.Text = ex.Message; }
            return;
        }
        if (selected == 2)
        {
            try
            {
                bool enabled = (settingsCache ?? throw new InvalidOperationException("Settings are still loading. Try again.")).LoginEnabled;
                int choice = MessageBox.Query(app, "Login startup", $"Currently {(enabled ? "enabled" : "disabled")}", "Enable", "Disable", "Cancel") ?? -1;
                if (choice is 0 or 1) Execute(() => TerminalAgent.SendAsync(new("preferences", LaunchOnLogin: choice == 0)));
            }
            catch (Exception ex) { message.Text = ex.Message; }
            return;
        }
        if (selected == 3)
        {
            try
            {
                var settings = settingsCache ?? throw new InvalidOperationException("Settings are still loading. Try again.");
                int choice = MessageBox.Query(app, "Local API", $"Currently {(settings.ApiEnabled ? "enabled" : "disabled")} on port {settings.ApiPort}.", "Enable", "Disable", "Cancel") ?? -1;
                if (choice is 0 or 1)
                {
                    Execute(() => TerminalAgent.SendAsync(new("preferences", ApiEnabled: choice == 0)));
                }
            }
            catch (Exception ex) { message.Text = ex.Message; }
            return;
        }
        if (selected == 4)
        {
            ConfigureKeyboard();
            return;
        }
        if (selected != 0) return;
        _ = Task.Run(async () =>
        {
            try
            {
                var power = await ReadPowerAsync();
                if (power.PlansError is not null) throw new InvalidOperationException(power.PlansError);
                IReadOnlyList<AgentPowerPlan> plans = power.Plans;
                AgentDisplayMode? display = null;
                try { display = (await ReadDisplayAsync()).Mode; } catch (Exception) { }
                Post(() =>
                {
                    var choices = plans.Select(plan => plan.Name).Append("Keep current").ToArray();
                    int ac = Choose("AC power", "Select a plan", choices);
                    if (ac < 0 || ac > plans.Count) return;
                    int battery = Choose("Battery", "Select a plan", choices);
                    if (battery < 0 || battery > plans.Count) return;
                    try
                    {
                        uint? acRefresh = null, batteryRefresh = null;
                        if (display is { Internal: true, RegistryMatches: true } && display.Rates.Length > 1)
                        {
                            var rateChoices = new[] { "Keep current" }.Concat(display.Rates.Select(rate => $"{rate} Hz")).ToArray();
                            int acRate = Choose("AC refresh rate", "Select an internal display refresh rate", rateChoices);
                            if (acRate < 0 || acRate > display.Rates.Length) return;
                            int batteryRate = Choose("Battery refresh rate", "Select an internal display refresh rate", rateChoices);
                            if (batteryRate < 0 || batteryRate > display.Rates.Length) return;
                            acRefresh = acRate == 0 ? null : display.Rates[acRate - 1];
                            batteryRefresh = batteryRate == 0 ? null : display.Rates[batteryRate - 1];
                        }
                        int startup = MessageBox.Query(app, "Startup rules", "Apply the selected settings when the agent starts?", "No", "Yes", "Cancel") ?? -1;
                        if (startup is < 0 or > 1) return;
                        Execute(() => TerminalAgent.SendAsync(new("automation", Enabled: true, AcPlan: ac == plans.Count ? null : plans[ac].Id, BatteryPlan: battery == plans.Count ? null : plans[battery].Id, AcRefresh: acRefresh, BatteryRefresh: batteryRefresh, ApplyStartup: startup == 1)));
                    }
                    catch (Exception ex) { message.Text = ex.Message; }
                });
            }
            catch (Exception ex) { Post(() => message.Text = ex.Message); }
        });
    }
}
