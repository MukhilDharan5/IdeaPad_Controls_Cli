internal interface IUserPreferences
{
    PowerAutomation.Settings Load();
    void Save(PowerAutomation.Settings settings);
    bool LoginEnabled();
    void SetLoginEnabled(bool enabled);
}

internal sealed class WindowsUserPreferences : IUserPreferences
{
    public PowerAutomation.Settings Load() => PowerAutomation.Load();
    public void Save(PowerAutomation.Settings settings) => PowerAutomation.Save(settings);
    public bool LoginEnabled() => PowerAutomation.LoginEnabled();
    public void SetLoginEnabled(bool enabled) => PowerAutomation.SetLoginEnabled(enabled);
}
