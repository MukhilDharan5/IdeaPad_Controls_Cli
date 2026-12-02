internal static class ErrorText
{
    internal static string Format(Exception exception)
    {
        string text = exception.Message.Trim();
        if (text.StartsWith("#< CLIXML", StringComparison.OrdinalIgnoreCase))
            return "Windows hardware query failed. Check driver availability and permissions.";
        int newline = text.IndexOfAny(['\r', '\n']);
        if (newline >= 0) text = text[..newline];
        if (text.Length > 256) text = text[..256];
        return string.IsNullOrWhiteSpace(text) ? "The operation failed." : text;
    }
}
