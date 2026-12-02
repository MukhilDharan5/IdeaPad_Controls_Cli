using System.Collections.Concurrent;
using System.Net;
using System.Security.AccessControl;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;

internal sealed class LocalApi : IAsyncDisposable
{
    private static readonly JsonSerializerOptions Json = new(JsonSerializerDefaults.Web) { UnmappedMemberHandling = JsonUnmappedMemberHandling.Disallow };
    private readonly HttpListener listener;
    private readonly ControlService controls;
    private readonly string token;
    private readonly string discoveryPath;
    private readonly ConcurrentDictionary<string, Job> jobs = new();
    private readonly Dictionary<string, Task> jobTasks = new();
    private readonly object jobSync = new();
    private readonly SemaphoreSlim slots = new(32, 32);
    private readonly SemaphoreSlim execution = new(1, 1);
    private readonly CancellationTokenSource jobCancellation = new();
    private Task? loop;
    private volatile bool stopping;
    internal int Port { get; }
    internal bool IsRunning => !stopping && listener.IsListening && loop is { IsCompleted: false };

    private sealed class Job
    {
        internal readonly object Sync = new();
        internal required string Id;
        internal required string Command;
        internal string Status = "queued";
        internal string? Error;
        internal DisplayControl.Change? Result;
        internal readonly DateTimeOffset Created = DateTimeOffset.UtcNow;

        internal object Snapshot()
        {
            lock (Sync) return new { id = Id, command = Command, status = Status, error = Error, result = Result, createdAt = Created };
        }
    }

    private LocalApi(int port, ControlService controls, string discoveryPath)
    {
        Port = port;
        this.controls = controls;
        this.discoveryPath = discoveryPath;
        token = Convert.ToHexString(RandomNumberGenerator.GetBytes(32));
        listener = new HttpListener();
        listener.Prefixes.Add($"http://127.0.0.1:{port}/");
    }

    internal static LocalApi Start(int port, ControlService controls, string? dataDirectory = null)
    {
        if (port is < 1024 or > 65535) throw new InvalidOperationException("The API port must be between 1024 and 65535.");
        string directory = Path.Combine(dataDirectory ?? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "SingularityControlCenter"), "api");
        var identity = WindowsIdentity.GetCurrent().User ?? throw new InvalidOperationException("Could not determine the current user.");
        var info = Directory.CreateDirectory(directory);
        if ((info.Attributes & FileAttributes.ReparsePoint) != 0) throw new InvalidOperationException("The API discovery directory cannot be a link.");
        var security = new DirectorySecurity();
        security.SetAccessRuleProtection(true, false);
        security.SetOwner(identity);
        security.AddAccessRule(new FileSystemAccessRule(identity, FileSystemRights.FullControl, InheritanceFlags.ContainerInherit | InheritanceFlags.ObjectInherit, PropagationFlags.None, AccessControlType.Allow));
        info.SetAccessControl(security);
        var api = new LocalApi(port, controls, Path.Combine(directory, "discovery.json"));
        try
        {
            api.listener.Start();
            File.Delete(api.discoveryPath);
            using (var stream = new FileStream(api.discoveryPath, FileMode.CreateNew, FileAccess.Write, FileShare.Read))
                JsonSerializer.Serialize(stream, new { url = $"http://127.0.0.1:{port}", token = api.token, processId = Environment.ProcessId }, Json);
            api.loop = api.ListenAsync();
            return api;
        }
        catch { api.listener.Close(); throw; }
    }

    private async Task ListenAsync()
    {
        while (listener.IsListening)
        {
            HttpListenerContext context;
            try { context = await listener.GetContextAsync(); }
            catch (HttpListenerException) when (stopping) { return; }
            catch (ObjectDisposedException) { return; }
            _ = HandleAsync(context);
        }
    }

    private async Task HandleAsync(HttpListenerContext context)
    {
        try
        {
            var request = context.Request;
            string? origin = request.Headers["Origin"];
            if (request.RemoteEndPoint is null || !IPAddress.IsLoopback(request.RemoteEndPoint.Address) || request.UserHostName != $"127.0.0.1:{Port}" || (origin is not null && origin != $"http://127.0.0.1:{Port}"))
            {
                await ReplyAsync(context, 403, new { error = "Forbidden" });
                return;
            }
            string path = request.Url?.AbsolutePath ?? "";
            if (request.HttpMethod == "GET" && path == "/openapi.json")
            {
                await ReplyAsync(context, 200, OpenApi());
                return;
            }
            if (request.HttpMethod == "GET" && path == "/docs")
            {
                await ReplyHtmlAsync(context);
                return;
            }
            string expected = "Bearer " + token;
            string supplied = request.Headers["Authorization"] ?? "";
            if (!CryptographicOperations.FixedTimeEquals(Encoding.UTF8.GetBytes(expected), Encoding.UTF8.GetBytes(supplied)))
            {
                await ReplyAsync(context, 401, new { error = "Authentication required" });
                return;
            }
            if (request.HttpMethod == "GET" && path == "/api/v1")
            {
                await ReplyAsync(context, 200, new { version = "1", name = "Singularity Windows", documentation = "/docs" });
                return;
            }
            if (request.HttpMethod == "GET" && path == "/api/v1/preferences")
            {
                var preferences = await controls.ReadPreferencesAsync();
                await ReplyAsync(context, 200, new { settings = preferences.Settings, launchOnLogin = preferences.Login });
                return;
            }
            if (request.HttpMethod == "GET" && path == "/api/v1/automation")
            {
                var settings = (await controls.ReadPreferencesAsync()).Settings;
                await ReplyAsync(context, 200, new { enabled = settings.Enabled, acPlan = settings.AcPlan, batteryPlan = settings.BatteryPlan, acRefresh = settings.AcRefresh, batteryRefresh = settings.BatteryRefresh, applyStartup = settings.ApplyStartup });
                return;
            }
            if (request.HttpMethod == "GET" && path == "/api/v1/utility")
            {
                var settings = (await controls.ReadPreferencesAsync()).Settings;
                try
                {
                    var fn = await controls.ReadFnStateAsync();
                    await ReplyAsync(context, 200, new { fnLock = (bool?)fn.Logical, modifierOverride = settings.ModifierOverride, modifierSuspended = fn.ModifierSuspended, autoFnLock = settings.AutoFnLock, autoFnActive = fn.AutoActive, fullscreenMedia = fn.MediaDetected });
                }
                catch (Exception) { await ReplyAsync(context, 200, new { fnLock = (bool?)null, modifierOverride = settings.ModifierOverride, autoFnLock = settings.AutoFnLock, reason = "Fn Lock state is unavailable" }); }
                return;
            }
            if (request.HttpMethod == "GET" && path == "/api/v1/admin")
            {
                await ReplyAsync(context, 200, new { unlocked = controls.AdministratorUnlocked });
                return;
            }
            if (request.HttpMethod == "GET" && path == "/api/v1/displays")
            {
                DisplayInformation.Snapshot? available = null;
                string? reason = null;
                try { available = DisplayInformation.WritableSnapshot(); }
                catch (Exception ex) { reason = ex.Message; }
                await ReplyAsync(context, 200, new { available, reason, pending = await controls.Display.GetPendingAsync() });
                return;
            }
            if (request.HttpMethod == "GET" && path == "/api/v1/controls")
            {
                var plans = await WindowsPower.ListPlansAsync();
                Guid activePlan = await WindowsPower.ActivePlanIdAsync();
                uint? acBoost = null, batteryBoost = null;
                try { acBoost = await controls.ReadBoostAsync(activePlan, true); } catch (Exception) { }
                try { batteryBoost = await controls.ReadBoostAsync(activePlan, false); } catch (Exception) { }
                string? model = null, charge = null;
                int? lenovoMode = null;
                try { var snapshot = await controls.ReadLenovoAsync(); model = snapshot.Model; lenovoMode = snapshot.Mode; } catch (Exception) { }
                if (model == "82K2") { try { charge = (await controls.ReadChargeAsync()).ToString(); } catch (Exception) { } }
                await ReplyAsync(context, 200, new
                {
                    plans, activePlan, windowsModes = new[] { new { name = "Best efficiency", value = "961cc777-2547-4f9d-8174-7d86181b8a7a" }, new { name = "Balanced", value = Guid.Empty.ToString() }, new { name = "Best performance", value = "ded574b5-45a0-4f42-8737-46345c09c238" } },
                    boost = new { ac = acBoost, battery = batteryBoost }, lenovo = new { model, supported = model == "82K2", mode = lenovoMode, charging = charge }
                });
                return;
            }
            if (request.HttpMethod == "GET" && path == "/api/v1/diagnostics")
            {
                string hardware;
                try { hardware = await HardwareInformation.ReadAsync(); }
                catch (Exception) { hardware = "Hardware information unavailable"; }
                await ReplyAsync(context, 200, new { hardware, displays = DisplayInformation.Read() });
                return;
            }
            if (request.HttpMethod == "GET" && path == "/api/v1/hardware")
            {
                string hardware;
                try { hardware = await HardwareInformation.ReadAsync(); }
                catch (Exception) { hardware = "Hardware information unavailable"; }
                await ReplyAsync(context, 200, new { hardware });
                return;
            }
            if (request.HttpMethod == "GET" && path == "/api/v1/logs")
            {
                await ReplyAsync(context, 200, new { entries = OperationalLog.Snapshot() });
                return;
            }
            if (request.HttpMethod == "DELETE" && path == "/api/v1/logs")
            {
                OperationalLog.Clear();
                await ReplyAsync(context, 200, new { cleared = true });
                return;
            }
            if (request.HttpMethod == "GET" && path == "/api/v1/search")
            {
                string query = request.QueryString["q"] ?? "";
                bool advanced = (await controls.ReadPreferencesAsync()).Settings.AdvancedMode;
                await ReplyAsync(context, 200, new { results = Navigation.Search(query, advanced).Select(page => page.Name) });
                return;
            }
            if (request.HttpMethod == "GET" && path == "/api/v1/ui")
            {
                var ui = await UiEndpoint.TrySendAsync(new UiEndpoint.Request("status"), TimeSpan.FromSeconds(2));
                var settings = (await controls.ReadPreferencesAsync()).Settings;
                await ReplyAsync(context, 200, new { connected = ui?.Success == true, page = ui?.Page, advancedMode = settings.AdvancedMode, pages = Navigation.Search("", settings.AdvancedMode).Select(page => page.Name) });
                return;
            }
            if (request.HttpMethod == "GET" && path == "/api/v1/state")
            {
                var status = ControlService.GetPowerStatus();
                string? plan = null;
                string? overlay = null, effectiveOverlay = null;
                try { plan = await WindowsPower.ActivePlanAsync(); } catch (Exception) { }
                try { overlay = WindowsPower.OverlayName(WindowsPower.ReadOverlay()); } catch (Exception) { }
                try { effectiveOverlay = WindowsPower.OverlayName(WindowsPower.ReadEffectiveOverlay()); } catch (Exception) { }
                await ReplyAsync(context, 200, new { powerSource = status?.Source, batteryPercent = status is { Percent: <= 100 } s ? (int?)s.Percent : null, powerPlan = plan, powerMode = overlay, effectivePowerMode = effectiveOverlay });
                return;
            }
            if (request.HttpMethod == "GET" && path == "/api/v1/telemetry")
            {
                var status = ControlService.GetPowerStatus();
                HardwareInformation.Metric batteryPower;
                HardwareInformation.Sensors sensors;
                try { batteryPower = await HardwareInformation.ReadBatteryPowerMetricAsync(); }
                catch (Exception) { batteryPower = new HardwareInformation.Metric(null, "W", "Windows battery WMI", "Battery power unavailable"); }
                try { sensors = await HardwareInformation.ReadSensorsAsync(); }
                catch (Exception) { sensors = new HardwareInformation.Sensors(new(null, "MHz", "Win32_Processor WMI", "CPU frequency unavailable"), new(null, "C", "ACPI thermal zone WMI", "Thermal sensor unavailable")); }
                var gpu = new HardwareInformation.Metric(null, "", "Windows", "No passive GPU sensor is available");
                await ReplyAsync(context, 200, new { timestamp = DateTimeOffset.UtcNow, powerSource = status?.Source, batteryPercent = status is { Percent: <= 100 } battery ? (int?)battery.Percent : null, batteryPower, cpu = sensors.Cpu, thermal = sensors.Thermal, gpu });
                return;
            }
            if (request.HttpMethod == "GET" && path.StartsWith("/api/v1/jobs/", StringComparison.Ordinal))
            {
                string id = path["/api/v1/jobs/".Length..];
                if (jobs.TryGetValue(id, out var job)) await ReplyAsync(context, 200, job.Snapshot());
                else await ReplyAsync(context, 404, new { error = "Job not found" });
                return;
            }
            if (request.HttpMethod == "POST" && path == "/api/v1/commands")
            {
                if (request.ContentLength64 is < 0 or > 65536) { await ReplyAsync(context, 413, new { error = "Invalid body length" }); return; }
                if (!string.Equals(request.ContentType?.Split(';', 2)[0].Trim(), "application/json", StringComparison.OrdinalIgnoreCase)) { await ReplyAsync(context, 415, new { error = "JSON required" }); return; }
                if (!slots.Wait(0)) { await ReplyAsync(context, 429, new { error = "Job queue is full" }); return; }
                bool handedOff = false;
                try
                {
                    using var reader = new StreamReader(request.InputStream, Encoding.UTF8);
                    using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(15));
                    string body = await reader.ReadToEndAsync(timeout.Token);
                    var command = JsonSerializer.Deserialize<AgentConnection.Request>(body, Json) ?? throw new JsonException("Invalid command");
                    if (string.IsNullOrWhiteSpace(command.Command) || command.Command == "ping") throw new JsonException("Invalid command");
                    foreach (var old in jobs.Values.Where(j => { lock (j.Sync) return j.Status is "succeeded" or "failed"; }).OrderBy(j => j.Created).Take(Math.Max(0, jobs.Count - 127)))
                    {
                        lock (old.Sync)
                        {
                            if ((old.Status is "succeeded" or "failed") && jobs.TryRemove(old.Id, out _))
                                lock (jobSync) jobTasks.Remove(old.Id);
                        }
                    }
                    var job = new Job { Id = Guid.NewGuid().ToString("N"), Command = command.Command };
                    lock (jobSync)
                    {
                        if (stopping) throw new InvalidOperationException("The API is stopping.");
                        jobs[job.Id] = job;
                        jobTasks[job.Id] = Task.Run(() => RunJobAsync(job, command));
                        handedOff = true;
                    }
                    context.Response.Headers["Location"] = $"/api/v1/jobs/{job.Id}";
                    await ReplyAsync(context, 202, job.Snapshot());
                }
                catch (JsonException ex) { await ReplyAsync(context, 400, new { error = ex.Message }); }
                finally { if (!handedOff) slots.Release(); }
                return;
            }
            await ReplyAsync(context, 404, new { error = "Endpoint not found" });
        }
        catch (Exception)
        {
            try { await ReplyAsync(context, 500, new { error = "Request failed" }); } catch (Exception) { }
        }
        finally { context.Response.Close(); }
    }

    private async Task RunJobAsync(Job job, AgentConnection.Request command)
    {
        bool entered = false;
        try
        {
            await execution.WaitAsync(jobCancellation.Token);
            entered = true;
            lock (job.Sync) job.Status = "running";
            var result = await AgentConnection.ExecuteAsync(controls, command);
            if (command.Command != "clear-logs") OperationalLog.Add("info", $"{command.Command} completed.");
            lock (job.Sync) { job.Result = result; job.Status = "succeeded"; }
        }
        catch (OperationCanceledException) when (jobCancellation.IsCancellationRequested) { lock (job.Sync) { job.Status = "failed"; job.Error = "The API stopped before the command ran."; } }
        catch (Exception ex) { OperationalLog.Add("error", ErrorText.Format(ex)); lock (job.Sync) { job.Status = "failed"; job.Error = ErrorText.Format(ex); } }
        finally { if (entered) execution.Release(); slots.Release(); }
    }

    private static async Task ReplyAsync(HttpListenerContext context, int code, object data)
    {
        byte[] bytes = JsonSerializer.SerializeToUtf8Bytes(data, Json);
        context.Response.StatusCode = code;
        context.Response.ContentType = "application/json; charset=utf-8";
        context.Response.Headers["X-Content-Type-Options"] = "nosniff";
        context.Response.Headers["Cache-Control"] = "no-store";
        context.Response.ContentLength64 = bytes.Length;
        await context.Response.OutputStream.WriteAsync(bytes);
    }

    private static object OpenApi() => new
    {
        openapi = "3.1.0",
        info = new { title = "Singularity Windows API", version = "1" },
        paths = new Dictionary<string, object>
        {
            ["/api/v1/state"] = new { get = new { summary = "Read power state", responses = Responses("200", "Current state") } },
            ["/api/v1/telemetry"] = new { get = new { summary = "Sample available sensors", responses = Responses("200", "Sensor readings") } },
            ["/api/v1/preferences"] = new { get = new { summary = "Read settings", responses = Responses("200", "Settings") } },
            ["/api/v1/automation"] = new { get = new { summary = "Read power source rules", responses = Responses("200", "Rules") } },
            ["/api/v1/controls"] = new { get = new { summary = "Read available controls", responses = Responses("200", "Controls") } },
            ["/api/v1/utility"] = new { get = new { summary = "Read Fn Lock and modifier state", responses = Responses("200", "Utility state") } },
            ["/api/v1/admin"] = new { get = new { summary = "Read administrator access state", responses = Responses("200", "Administrator state") } },
            ["/api/v1/displays"] = new { get = new { summary = "Read display modes and pending changes", responses = Responses("200", "Display state") } },
            ["/api/v1/diagnostics"] = new { get = new { summary = "Read diagnostics", responses = Responses("200", "Diagnostics") } },
            ["/api/v1/hardware"] = new { get = new { summary = "Read hardware information", responses = Responses("200", "Hardware") } },
            ["/api/v1/logs"] = new { get = new { summary = "Read operational logs", responses = Responses("200", "Logs") }, delete = new { summary = "Clear operational logs", responses = Responses("200", "Cleared") } },
            ["/api/v1/search"] = new { get = new { summary = "Search available features", parameters = new[] { new { name = "q", @in = "query", required = false, schema = new { type = "string" } } }, responses = Responses("200", "Search results") } },
            ["/api/v1/ui"] = new { get = new { summary = "Read terminal status", responses = Responses("200", "Terminal status") } },
            ["/api/v1/commands"] = new { post = new { summary = "Run a typed control command", requestBody = new { required = true, content = new Dictionary<string, object> { ["application/json"] = new { schema = CommandSchema() } } }, responses = Responses("202", "Job accepted") } },
            ["/api/v1/jobs/{id}"] = new { get = new { summary = "Read job status", parameters = new[] { new { name = "id", @in = "path", required = true, schema = new { type = "string" } } }, responses = Responses("200", "Job") } }
        },
        components = new { securitySchemes = new { bearer = new { type = "http", scheme = "bearer" } } },
        security = new[] { new Dictionary<string, string[]> { ["bearer"] = [] } }
    };

    private static Dictionary<string, object> Responses(string code, string description) => new() { [code] = new { description } };

    private static object CommandSchema() => new
    {
        type = "object",
        additionalProperties = false,
        required = new[] { "command" },
        properties = new
        {
            command = new { type = "string", @enum = new[] { "unlock", "plan", "overlay", "mode", "charge", "fn", "toggle-fn", "boost", "restore", "automation", "automation-disable", "preferences", "reset-preferences", "clear-logs", "display-apply", "display-confirm", "display-revert", "ui", "quit" } },
            value = new { type = new[] { "string", "null" } },
            ac = new { type = new[] { "boolean", "null" } },
            enabled = new { type = new[] { "boolean", "null" } },
            plan = new { type = new[] { "string", "null" }, format = "uuid" },
            acPlan = new { type = new[] { "string", "null" }, format = "uuid" },
            batteryPlan = new { type = new[] { "string", "null" }, format = "uuid" },
            apiEnabled = new { type = new[] { "boolean", "null" } },
            apiPort = new { type = new[] { "integer", "null" }, minimum = 1024, maximum = 65535 },
            launchOnLogin = new { type = new[] { "boolean", "null" } },
            modifierOverride = new { type = new[] { "boolean", "null" } },
            autoFnLock = new { type = new[] { "boolean", "null" } },
            advancedMode = new { type = new[] { "boolean", "null" } },
            theme = new { type = new[] { "string", "null" }, maxLength = 64 },
            refreshSeconds = new { type = new[] { "integer", "null" }, minimum = 3, maximum = 60 },
            rememberPage = new { type = new[] { "boolean", "null" } },
            lastPage = new { type = new[] { "string", "null" }, @enum = Navigation.Pages.Select(page => page.Name).Append(null).ToArray() },
            monitorCpu = new { type = new[] { "boolean", "null" } },
            monitorGpu = new { type = new[] { "boolean", "null" } },
            monitorBattery = new { type = new[] { "boolean", "null" } },
            monitorThermal = new { type = new[] { "boolean", "null" } },
            backgroundMonitoring = new { type = new[] { "boolean", "null" } },
            includeCpuSensors = new { type = new[] { "boolean", "null" } },
            includeGpuSensors = new { type = new[] { "boolean", "null" } },
            includeBattery = new { type = new[] { "boolean", "null" } },
            includeThermalSensors = new { type = new[] { "boolean", "null" } },
            version = new { type = "integer", @enum = new[] { 1 } },
            refreshRate = new { type = new[] { "integer", "null" }, minimum = 2 },
            changeId = new { type = new[] { "string", "null" }, format = "uuid" },
            acRefresh = new { type = new[] { "integer", "null" }, minimum = 2 },
            batteryRefresh = new { type = new[] { "integer", "null" }, minimum = 2 },
            applyStartup = new { type = new[] { "boolean", "null" } },
            page = new { type = new[] { "string", "null" } }
        }
    };

    private static async Task ReplyHtmlAsync(HttpListenerContext context)
    {
        const string html = """
            <!doctype html><html><head><meta charset="utf-8"><title>Singularity API</title></head>
            <body><h1>Singularity Windows API</h1><p>Enter the token from the discovery file in your local application data folder.</p>
            <label>Bearer token <input id="token" type="password"></label>
            <p><button id="state">Read state</button></p>
            <label>Command JSON <textarea id="command" rows="4" cols="70">{"command":"fn","enabled":true}</textarea></label>
            <p><button id="send">Send command</button></p><pre id="result"></pre>
            <p><a href="/openapi.json">OpenAPI document</a></p>
            <script>
            async function call(path, options = {}) {
              options.headers = {'Authorization': 'Bearer ' + document.getElementById('token').value, 'Content-Type': 'application/json'};
              const response = await fetch(path, options);
              document.getElementById('result').textContent = response.status + '\n' + await response.text();
            }
            document.getElementById('state').onclick = () => call('/api/v1/state');
            document.getElementById('send').onclick = () => call('/api/v1/commands', {method:'POST', body:document.getElementById('command').value});
            </script></body></html>
            """;
        byte[] bytes = Encoding.UTF8.GetBytes(html);
        context.Response.StatusCode = 200;
        context.Response.ContentType = "text/html; charset=utf-8";
        context.Response.Headers["Cache-Control"] = "no-store";
        context.Response.Headers["X-Content-Type-Options"] = "nosniff";
        context.Response.ContentLength64 = bytes.Length;
        await context.Response.OutputStream.WriteAsync(bytes);
    }

    public async ValueTask DisposeAsync()
    {
        lock (jobSync) stopping = true;
        listener.Stop();
        listener.Close();
        jobCancellation.Cancel();
        if (loop is not null)
        {
            try { await loop; }
            catch (Exception ex) { PowerAutomation.WriteError(ex); }
        }
        Task[] outstanding;
        lock (jobSync) outstanding = jobTasks.Values.ToArray();
        await Task.WhenAll(outstanding);
        try { File.Delete(discoveryPath); } catch (IOException) { }
    }
}
