"""Shared route catalog and standalone OpenAPI 3.1 documentation."""
import json
import re

from .. import APP_NAME

# method, path, description, request schema, response schema, asynchronous
ROUTES = (
    ("GET", "/v1", "Application and API version, readiness and documentation", None, "Info", False),
    ("GET", "/v1/state", "Complete cached application state", None, "Object", False),
    ("GET", "/v1/hardware", "Discovered hardware, sensors, GPUs and capabilities", None, "Object", False),
    ("POST", "/v1/hardware/refresh", "Discover hardware again", "Empty", "Object", True),
    ("GET", "/v1/telemetry", "Cached metrics with units, provenance and timestamp", None, "Snapshot", False),
    ("POST", "/v1/telemetry/refresh", "Sample selected sensors and refresh controls, power and displays", "Refresh", "Snapshot", True),
    ("GET", "/v1/controls", "All controls, choices, current values and availability", None, "Controls", False),
    ("GET", "/v1/controls/{key}", "One hardware control", None, "Control", False),
    ("PUT", "/v1/controls/{key}", "Set an advertised hardware value; remember its original for this app connection", "SetControl", "Control", True),
    ("POST", "/v1/controls/{key}/restore", "Restore this connection's original value; conservation also restores charging mode", "Interactive", "Control", True),
    ("GET", "/v1/power", "System power profile service, profiles, holds and conflicts", None, "Object", False),
    ("PUT", "/v1/power/profile", "Select a system profile or verified platform-profile fallback", "Profile", "Object", True),
    ("GET", "/v1/utility", "Logical Fn Lock, Auto Fn Lock and modifier shortcut state", None, "Object", False),
    ("PUT", "/v1/utility/modifier-override", "Temporarily disable Fn Lock while Ctrl, Shift or Alt is held", "Modifier", "Object", True),
    ("GET", "/v1/preferences", "Every preference, default, type and permitted range", None, "Preferences", False),
    ("PATCH", "/v1/preferences", "Update supplied preferences; use Utility for modifier override", "PreferenceValues", "Preferences", True),
    ("POST", "/v1/preferences/reset", "Restore preferences and stop modifier shortcuts; preserve API settings by default", "Reset", "Preferences", True),
    ("GET", "/v1/automation", "Power source rules and current automation status", None, "Object", False),
    ("PUT", "/v1/automation", "Update supplied power source rules and launch-on-login preference", "AutomationValues", "Preferences", True),
    ("GET", "/v1/displays", "Current displays, safe modes and pending confirmation", None, "Object", False),
    ("POST", "/v1/displays/changes", "Apply an advertised refresh mode; automatically revert after 15 seconds", "DisplayChange", "PendingDisplay", True),
    ("POST", "/v1/displays/changes/{id}/confirm", "Keep a still-pending display change", "Empty", "Object", True),
    ("POST", "/v1/displays/changes/{id}/revert", "Restore the previous display mode immediately", "Empty", "Object", True),
    ("GET", "/v1/admin", "Administrator session and system helper status", None, "Object", False),
    ("POST", "/v1/admin/unlock", "Authenticate once for the running app; optionally disallow prompts", "Interactive", "Object", True),
    ("GET", "/v1/diagnostics", "Export the same diagnostic JSON as the graphical application", None, "Object", False),
    ("GET", "/v1/logs", "Export the last 200 operational log entries", None, "Object", False),
    ("DELETE", "/v1/logs", "Clear the in-memory operational log", "Empty", "Object", True),
    ("GET", "/v1/ui", "Window, Basic/Advanced mode and page visibility", None, "Object", False),
    ("POST", "/v1/ui/window", "Show, close or navigate the graphical window", "Window", "Object", True),
    ("GET", "/v1/ui/search", "Search pages, preferences and hardware controls", None, "Object", False),
    ("GET", "/v1/jobs", "Jobs from this app lifetime (up to 128)", None, "Jobs", False),
    ("GET", "/v1/jobs/{id}", "Poll a job until it succeeds or fails", None, "JobEnvelope", False),
    ("POST", "/v1/application/quit", "Quit, reverting pending display changes and revoking admin access", "Empty", "Object", True),
)


def match_route(template, path):
    return bool(re.fullmatch(re.sub(r"\\\{[^}]+\\\}", "[^/]+", re.escape(template)), path))


def obj(properties=None, required=(), extra=False):
    return dict(type="object", properties=properties or {}, required=list(required), additionalProperties=extra)


def ref(name):
    return {"$ref": "#/components/schemas/" + name}


BOOL = {"type": "boolean"}
STR = {"type": "string"}
INTERACTIVE = dict(type="boolean", default=True, description="Allow a desktop Polkit prompt if this app has not already authenticated. False fails instead of prompting.")
PREF_VALUES = {
    "auto-fn-lock": BOOL,
    "appearance": {"type": "string", "enum": ["system", "light", "dark"]},
    **{k: BOOL for k in ("advanced-mode", "background-monitoring", "monitor-cpu", "monitor-gpu", "monitor-battery", "monitor-thermal", "launch-on-login", "remember-page", "notifications", "debug", "api-enabled", "automation-enabled", "refresh-automation", "apply-startup")},
    "refresh-interval": {"type": "integer", "minimum": 3, "maximum": 60},
    "api-port": {"type": "integer", "minimum": 1024, "maximum": 65535},
    "last-page": {"type": "string", "enum": ["performance", "battery", "graphics", "thermal", "display", "utility", "automation", "hardware", "settings", "about"]},
    **{k: {"type": "string", "enum": ["none", "power-saver", "balanced", "performance"]} for k in ("battery-profile", "ac-profile")},
    **{k: {"type": "integer", "minimum": 0, "maximum": 1000} for k in ("battery-refresh", "ac-refresh")},
    "saved-profile": {"type": "string", "enum": ["", "power-saver", "balanced", "performance"]},
}
AUTOMATION_KEYS = ("automation-enabled", "battery-profile", "ac-profile", "refresh-automation", "battery-refresh", "ac-refresh", "apply-startup", "saved-profile", "launch-on-login")
SCHEMAS = {
    "Object": {"type": "object", "additionalProperties": True},
    "Empty": obj(),
    "Info": obj({"name": STR, "application_id": STR, "application_version": STR, "api_version": STR, "url": {"type": ["string", "null"]}, "docs": STR, "openapi": STR, "ready": BOOL, "authentication": STR}),
    "Metric": obj({"value": {}, "unit": STR, "source": STR, "calculated": BOOL, "reason": STR}, ("value", "unit", "source", "calculated", "reason")),
    "Snapshot": obj({"timestamp": {"type": "number", "description": "Unix time of the latest sample; 0 means no sample yet"}, "metrics": {"type": "object", "additionalProperties": ref("Metric")}, "controls": ref("Object"), "power": ref("Object"), "display": ref("Object"), "utility": ref("Object")}),
    "Control": obj({"key": STR, "title": STR, "available": BOOL, "writable": BOOL, "path": STR, "reason": STR, "choices": {"type": "array", "items": STR}, "value": {"type": ["string", "null"]}, "enabled": {"type": ["boolean", "null"]}}),
    "Controls": {"type": "object", "additionalProperties": ref("Control")},
    "SetControl": obj({"value": {"oneOf": [STR, BOOL], "description": "An advertised string choice, or boolean for 0/1 controls"}, "interactive": INTERACTIVE}, ("value",)),
    "Interactive": obj({"interactive": INTERACTIVE}),
    "Refresh": obj({"categories": {"type": "array", "maxItems": 6, "items": {"type": "string", "enum": ["cpu", "gpu", "thermal", "battery", "battery-power", "power-source"]}, "description": "Omit to sample enabled monitor categories; [] refreshes only controls and services"}}),
    "Profile": obj({"profile": {"type": "string", "enum": ["power-saver", "balanced", "performance", "low-power", "quiet"]}, "interactive": INTERACTIVE}, ("profile",)),
    "Modifier": obj({"enabled": BOOL, "interactive": INTERACTIVE}, ("enabled",)),
    "Preference": obj({"value": {}, "default": {}, "type": STR, "range": {"type": "array"}, "description": {"type": ["string", "null"]}, "writable": BOOL, "write_endpoint": STR}),
    "Preferences": {"type": "object", "additionalProperties": ref("Preference")},
    "PreferenceValues": obj(PREF_VALUES),
    "AutomationValues": obj({k: PREF_VALUES[k] for k in AUTOMATION_KEYS}),
    "Reset": obj({"keep_api": dict(type="boolean", default=True), "interactive": INTERACTIVE}),
    "DisplayChange": obj({"connector": dict(type="string", maxLength=128), "mode_id": dict(type="string", maxLength=128)}, ("connector", "mode_id")),
    "PendingDisplay": obj({"change_id": STR, "connector": STR, "mode_id": STR, "previous_mode_id": STR, "expires_at": {"type": "number"}, "requires_confirmation": BOOL}),
    "Window": obj({"action": {"type": "string", "enum": ["show", "hide", "navigate"]}, "page": PREF_VALUES["last-page"]}, ("action",)),
    "Error": obj({"error": obj({"code": STR, "message": STR}, ("code", "message"))}, ("error",)),
    "Job": obj({"id": STR, "operation": STR, "status": {"type": "string", "enum": ["queued", "running", "succeeded", "failed"]}, "created_at": {"type": "number"}, "started_at": {"type": ["number", "null"]}, "finished_at": {"type": ["number", "null"]}, "result": {}, "error": {"oneOf": [{"type": "null"}, obj({"code": STR, "message": STR})]}}, ("id", "operation", "status", "created_at")),
    "JobEnvelope": obj({"job": ref("Job")}, ("job",)),
    "Jobs": obj({"jobs": {"type": "array", "items": ref("Job")}}, ("jobs",)),
}


def openapi(url="http://127.0.0.1:8765"):
    paths = {}
    for method, path, summary, request, response, asynchronous in ROUTES:
        operation = dict(summary=summary, operationId=method.lower() + "_" + re.sub(r"[^a-z0-9]+", "_", path.lower()).strip("_"), responses={})
        parameters = [{"name": name, "in": "path", "required": True, "schema": STR} for name in re.findall(r"\{([^}]+)\}", path)]
        if path == "/v1/ui/search":
            parameters.append(dict(name="q", **{"in": "query"}, required=True, schema=dict(type="string", maxLength=128)))
        if parameters:
            operation["parameters"] = parameters
        if request:
            operation["requestBody"] = dict(required=request not in ("Empty", "Interactive", "Refresh", "Reset"), content={"application/json": {"schema": ref(request)}})
        if asynchronous:
            operation["description"] = "Returns a job. Poll its Location or /v1/jobs/{id}; success result follows " + response + ". Failed jobs contain error.code and error.message. " + ("Confirmation must execute within 15 seconds of application, not of job polling." if path == "/v1/displays/changes" else "")
        operation["responses"]["202" if asynchronous else "200"] = dict(description="Accepted job" if asynchronous else "Successful response", content={"application/json": {"schema": ref("JobEnvelope" if asynchronous else response)}})
        if asynchronous:
            operation["responses"]["202"]["headers"] = {"Location": {"description": "Job status path", "schema": STR}}
        for code, desc in ((400, "Invalid JSON, fields or value"), (401, "Bearer token missing or invalid"), (403, "Host or Origin rejected"), (404, "Unknown endpoint, control or expired job"), (405, "Method not allowed"), (409, "Unavailable capability or conflicting state"), (413, "Body exceeds 64 KiB"), (415, "Use application/json"), (429, "Job queue full"), (500, "Internal request error"), (503, "Application is busy")):
            operation["responses"][str(code)] = dict(description=desc, content={"application/json": {"schema": ref("Error")}})
        paths.setdefault(path, {})[method.lower()] = operation
    return dict(openapi="3.1.0", info=dict(title=f"{APP_NAME} local API", version="1.0.0", description="Work in progress (WIP). Works only on Lenovo laptops and has been tested only on the Lenovo IdeaPad Gaming 3 15ACH6 (82K2). Compatibility with other Lenovo models is unverified. Authenticated loopback API for the ordinary-user desktop application. All hardware safety checks and Polkit authorization remain active. GET responses are cached; POST /v1/telemetry/refresh requests a new sample. Jobs and restore originals last only for this app connection. See api.md for examples and lifecycle details."), servers=[dict(url=url)], security=[dict(bearerAuth=[])], paths=paths, components=dict(securitySchemes=dict(bearerAuth=dict(type="http", scheme="bearer", description="Read the private api.json file in XDG_RUNTIME_DIR/ideapad-control-center")), schemas=SCHEMAS))


def docs_html():
    # Static documentation contains no access token and loads no external assets.
    catalog = json.dumps([{ "method": m, "path": p, "summary": s, "schema": req} for m, p, s, req, _, _ in ROUTES])
    return '''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>APPLICATION_NAME API</title>
<style>body{font:16px system-ui,sans-serif;max-width:1040px;margin:32px auto;padding:0 20px;background:#fafafa;color:#222}h1{font-size:28px}label{display:block;margin:14px 0 6px}input,select,textarea,button{box-sizing:border-box;font:inherit;padding:10px;border:1px solid #bbb;border-radius:8px;max-width:100%}input,textarea,select{width:100%}textarea{font-family:monospace}button{background:#235dd5;color:white;cursor:pointer;margin:12px 0}pre{background:#eee;overflow:auto;padding:14px;border-radius:8px;white-space:pre-wrap;overflow-wrap:anywhere}table{width:100%;border-collapse:collapse}td,th{text-align:left;padding:10px;border-bottom:1px solid #ddd}code{overflow-wrap:anywhere}small{color:#555}</style>
<h1>APPLICATION_NAME API</h1><p>Local HTTP/JSON access to hardware, telemetry, preferences, automation and the desktop window. <a href="/openapi.json">Download OpenAPI 3.1</a>.</p>
<p><strong>Work in progress (WIP).</strong> This application and API work only on Lenovo laptops and have been tested only on the <strong>Lenovo IdeaPad Gaming 3 15ACH6 (82K2)</strong>. Compatibility with other Lenovo models is unverified. The same hardware checks and exact-model restrictions apply through the API.</p>
<p>Read your token from <code>$XDG_RUNTIME_DIR/ideapad-control-center/api.json</code>. It rotates when the listener restarts. Administrator actions use the app's Polkit session. GET responses are cached; request a telemetry refresh for fresh data. Unsupported hardware returns availability and a reason.</p>
<p>Mutations return <code>202</code> with a job ID. Poll <code>GET /v1/jobs/{id}</code> until <code>succeeded</code> or <code>failed</code>. Display changes require confirmation within 15 seconds or automatically revert. Confirm with the result's <code>change_id</code>, not its job ID.</p>
<h2>Request explorer</h2><label for="token">Bearer token (held only in this page's memory)</label><input id="token" type="password" autocomplete="off" spellcheck="false">
<label for="endpoint">Endpoint</label><select id="endpoint"></select><label for="path">Request path (replace placeholders)</label><input id="path" value="/v1">
<label for="body">JSON body (for writes)</label><textarea id="body" rows="5">{}</textarea><small id="hint"></small><br><button id="send" type="button">Send request</button><pre id="result" aria-live="polite">Select an endpoint to begin.</pre>
<h2>Endpoints</h2><table><thead><tr><th>Method</th><th>Path</th><th>Purpose</th></tr></thead><tbody id="routes"></tbody></table>
<script>const routes=CATALOG;const select=document.getElementById('endpoint');let specification;
for(const r of routes){const o=document.createElement('option');o.textContent=r.method+' '+r.path;select.append(o);const tr=document.createElement('tr');for(const text of [r.method,r.path,r.summary]){const td=document.createElement('td');td.textContent=text;tr.append(td)}document.getElementById('routes').append(tr)}
async function change(){const r=routes[select.selectedIndex];document.getElementById('path').value=r.path;const schema=specification?.components.schemas[r.schema];document.getElementById('hint').textContent=schema?'Fields: '+Object.keys(schema.properties||{}).join(', ')+'; required: '+(schema.required||[]).join(', '):'No request body';document.getElementById('body').value='{}'}
select.onchange=change;fetch('/openapi.json').then(r=>r.json()).then(s=>{specification=s;change()});
document.getElementById('send').onclick=async()=>{const result=document.getElementById('result');const r=routes[select.selectedIndex],path=document.getElementById('path').value;if(!path.startsWith('/v1')||path.startsWith('//')){result.textContent='Use a /v1 path';return}try{const options={method:r.method,headers:{Authorization:'Bearer '+document.getElementById('token').value}};if(!['GET','HEAD'].includes(r.method)){options.headers['Content-Type']='application/json';options.body=JSON.stringify(JSON.parse(document.getElementById('body').value))}const response=await fetch(path,options);result.textContent=response.status+' '+response.statusText+'\\n'+JSON.stringify(await response.json(),null,2)}catch(error){result.textContent=String(error)}};
</script></html>'''.replace("APPLICATION_NAME", APP_NAME).replace("CATALOG", catalog)


if __name__ == "__main__":
    print(json.dumps(openapi(), indent=2))
