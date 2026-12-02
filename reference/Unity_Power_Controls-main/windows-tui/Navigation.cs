internal static class Navigation
{
    internal sealed record Page(string Name, bool Advanced, string Keywords);
    internal sealed record SearchItem(string Id, string Name, string Page, string Keywords, bool Advanced = false);
    internal static readonly SearchItem[] Controls =
    [
        new("plan", "Power plan", "Performance", "windows energy scheme"),
        new("overlay", "Windows power mode", "Performance", "efficiency balanced performance"),
        new("mode", "Lenovo performance mode", "Performance", "quiet balanced performance thermal"),
        new("boost", "CPU boost", "Performance", "processor performance frequency"),
        new("charge", "Charging mode", "Battery", "charge conservation rapid standard battery"),
        new("display", "Display refresh rate", "Display", "screen hertz hz"),
        new("fn", "Fn Lock", "Utility", "function keyboard"),
        new("modifier", "Modifier key shortcuts", "Utility", "fn lock ctrl shift alt"),
        new("media", "Fullscreen media Fn Lock", "Utility", "auto video playback keyboard"),
        new("rules", "Power source rules", "Automation", "ac battery startup automation"),
        new("advanced", "Advanced mode", "Settings", "basic interface display"),
        new("theme", "Theme", "Settings", "appearance color colour"),
        new("interval", "Refresh interval", "Settings", "monitoring seconds"),
        new("remember", "Remember last page", "Settings", "startup navigation interface"),
        new("monitor-cpu", "Monitor CPU", "Settings", "sensor monitoring processor frequency", true),
        new("monitor-gpu", "Monitor graphics", "Settings", "sensor monitoring gpu", true),
        new("monitor-battery", "Monitor battery", "Settings", "sensor monitoring charge power", true),
        new("monitor-thermal", "Monitor thermal", "Settings", "sensor monitoring temperature", true),
        new("monitor-background", "Background monitoring", "Settings", "minimized closed sensors", true),
        new("login", "Login startup", "Settings", "autostart boot"),
        new("api", "Local API", "Settings", "http server"),
        new("unlock", "Administrator unlock", "Settings", "uac elevation permissions"),
        new("diagnostics", "Export diagnostics", "Settings", "report hardware"),
        new("logs", "Operational logs", "Settings", "errors history"),
        new("reset", "Reset preferences", "Settings", "defaults settings"),
        new("graphics", "Graphics details", "Graphics", "gpu video", true),
        new("thermal", "Thermal details", "Thermal", "temperature fan", true),
        new("cooling", "Cooling power mode", "Thermal", "firmware profile performance", true),
        new("hardware", "Hardware details", "Hardware", "device bios sensors", true)
    ];
    internal static readonly Page[] Pages =
    [
        new("Performance", false, "power plan mode cpu boost processor lenovo quiet balanced performance"),
        new("Battery", false, "charge conservation rapid health power"),
        new("Display", false, "screen refresh resolution"),
        new("Utility", false, "keyboard fn lock modifier fullscreen media"),
        new("Automation", false, "power source battery ac rules startup refresh"),
        new("Settings", false, "theme advanced api login administrator unlock diagnostics logs reset"),
        new("Graphics", true, "gpu video graphics"),
        new("Thermal", true, "temperature fan thermal"),
        new("Hardware", true, "device bios cpu battery sensors"),
        new("About", true, "version license information")
    ];

    internal static IEnumerable<Page> Search(string query, bool advanced) => Pages.Where(page => (!page.Advanced || advanced) &&
        (page.Name.Contains(query, StringComparison.OrdinalIgnoreCase) || page.Keywords.Contains(query, StringComparison.OrdinalIgnoreCase)));

    internal static string ResolveInitialPage(string? requested, bool remember, string? saved, bool advanced)
    {
        string candidate = requested ?? (remember ? saved : null) ?? "Performance";
        var page = Pages.FirstOrDefault(item => string.Equals(item.Name, candidate, StringComparison.OrdinalIgnoreCase));
        return page is null || (page.Advanced && !advanced) ? "Performance" : page.Name;
    }

    internal static IEnumerable<SearchItem> SearchControls(string query, bool advanced)
    {
        var terms = query.Split(' ', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries);
        if (terms.Length == 0) return [];
        return Controls.Where(item => (advanced || !item.Advanced) && terms.All(term =>
            $"{item.Name} {item.Page} {item.Keywords}".Contains(term, StringComparison.OrdinalIgnoreCase)));
    }
}
