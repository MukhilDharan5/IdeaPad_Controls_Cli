# Singularity Control Center API v1

> **Work in progress (WIP).** The application and its API work only on Lenovo laptops and have been tested only on the **Lenovo IdeaPad Gaming 3 15ACH6 (82K2)**. Compatibility with other Lenovo models is unverified. The API uses the same hardware capability checks and exact-model restrictions as the graphical app.

The local HTTP/JSON API exposes the application's hardware controls, monitoring, Fn Lock utilities, power profiles, display refresh modes, preferences, automation, diagnostics, logs and graphical window. It runs inside the ordinary-user desktop process and uses the existing system helper for privileged operations.

## Start and discover

Enable **Settings → Local API → Enable HTTP API**, or run:

```sh
ideapad-control-center --api
# Optional custom port:
ideapad-control-center --api --api-port 8766
```

`--api` enables the saved preference and starts quietly. The default address is `http://127.0.0.1:8765`. The process remains alive when its window closes while the API is enabled. Run `ideapad-control-center` to show the window. Enable Launch on login for the API to start with your desktop session. This requires a logged-in graphical session; it is not a system or remote-access service.

The actual address and a random Bearer token are in:

```text
$XDG_RUNTIME_DIR/ideapad-control-center/api.json
```

The directory is mode `0700` and the file mode `0600`, owned by your user. The token rotates whenever the listener restarts or its port changes. Discover again after a restart. Quit removes this file. Never put the token in a URL. The included client reads it directly and disables HTTP proxies.

Visit `http://127.0.0.1:8765/docs` for a self-contained browser request explorer. Enter the token manually; the page keeps it in memory only. Download the specification at `/openapi.json`. These two documentation resources contain no token and need no authentication. All `/v1` endpoints require:

```http
Authorization: Bearer YOUR_TOKEN
Content-Type: application/json
```

Only loopback connections, the exact configured Host and same-origin browser requests are accepted. Cross-origin browser access is disabled. No external documentation assets or new runtime dependencies are required. Treat the private token as access to all functions available to your app session.

## Quick examples

The installed command-line client supports every endpoint:

```sh
ideapad-control-center-api info
ideapad-control-center-api docs
ideapad-control-center-api status
ideapad-control-center-api request POST /v1/telemetry/refresh --wait
ideapad-control-center-api request POST /v1/admin/unlock --wait
ideapad-control-center-api request PUT /v1/controls/fn-lock \
  --data '{"value":true}' --wait
ideapad-control-center-api request PUT /v1/utility/modifier-override \
  --data '{"enabled":true}' --wait
ideapad-control-center-api request POST /v1/controls/fn-lock/restore --wait
ideapad-control-center-api request PATCH /v1/preferences \
  --data '{"appearance":"dark","advanced-mode":true}' --wait
ideapad-control-center-api request PUT /v1/automation \
  --data '{"automation-enabled":true,"battery-profile":"power-saver","ac-profile":"balanced"}' --wait
ideapad-control-center-api request GET /v1/diagnostics > ideapad-diagnostics.json
```

Use `interactive:false` to fail instead of showing a Polkit prompt. A successfully unlocked application reuses its administrator grant until it quits. The API token authenticates the client; Polkit separately authorizes hardware changes. The GUI never runs as root.

### Python

With the installed package, add its module directory to your script:

```python
import sys
sys.path.insert(0, "/usr/share/ideapad-control-center")
from ideapad_control_center.api.client import Client, ClientError

api = Client.discover()
state = api.request("GET", "/v1/state")
print(state["hardware"]["model"])
fresh = api.wait(api.request("POST", "/v1/telemetry/refresh",
                             {"categories": ["battery", "cpu"]}))
print(fresh["metrics"])
try:
    result = api.wait(api.request("PUT", "/v1/controls/fn-lock",
                                 {"value": True, "interactive": False}))
    print(result)
except ClientError as error:
    print(error.code, str(error))
```

### curl

These examples use `jq` to read the discovery file. Avoid shell tracing while using a token.

```sh
API_FILE="$XDG_RUNTIME_DIR/ideapad-control-center/api.json"
API_URL=$(jq -r .url "$API_FILE")
API_TOKEN=$(jq -r .token "$API_FILE")
curl --noproxy '*' -H "Authorization: Bearer $API_TOKEN" "$API_URL/v1/utility"
curl --noproxy '*' -H "Authorization: Bearer $API_TOKEN" \
  -H 'Content-Type: application/json' -X POST \
  -d '{"categories":["battery"]}' "$API_URL/v1/telemetry/refresh"
# Poll /v1/jobs/JOB_ID from the returned response.
```

## Requests, jobs and errors

GET returns cached data immediately. Before discovery finishes, `/v1` reports `ready:false`, controls may be empty and telemetry has timestamp `0`. Call `/v1/telemetry/refresh` to discover if needed, collect a fresh sample and refresh controls and services. GET never wakes a suspended GPU or starts authorization. Explicit refreshes are available in both Basic and Advanced mode; selecting `[]` reads controls and services only.

Every mutation returns HTTP `202`, a `Location` header and a job envelope:

```json
{"job":{"id":"...","operation":"set-control","status":"queued","created_at":1790000000.0,"started_at":null,"finished_at":null,"result":null,"error":null}}
```

Poll `GET /v1/jobs/{id}` until `status` is `succeeded` or `failed`. A successful job's `result` contains the requested operation's result. A failed job's `error` contains `code` and `message`. Authorization may wait for a desktop password prompt; reads continue during that wait. The supplied client's `--wait` allows 150 seconds; a timeout does not cancel the server's job. Up to 32 jobs may be queued or running, and 128 recent records are retained in memory. Jobs disappear on app exit. Calls are not idempotent by request ID; inspect the returned job before resubmitting an uncertain mutation.

Malformed fields/types fail with `400`; missing/incorrect tokens with `401`; invalid Host/Origin with `403`; unknown endpoints/controls/jobs with `404`; wrong methods with `405`; unavailable controls or conflicting state with `409`; bodies over 64 KiB with `413`; incorrect content type with `415`; a full job queue with `429`; a busy application with `503`. Request errors have this shape:

```json
{"error":{"code":"control_unavailable","message":"This control is not available or the system helper is missing"}}
```

Validation happens before accepting a job where possible. Live hardware, service and authorization checks happen when it runs; these failures appear in the job. JSON must be an object, with no unknown or duplicate fields or nonfinite numbers. Mutation bodies are partial where described below; omitted preferences are unchanged. Job timestamps and display expiry use Unix time in seconds. JSON nonfinite metric values are represented as `null`.

Changing `api-enabled` or `api-port` can disconnect clients and rotate the token before they poll the accepted job. Discover the new listener and inspect `/v1/preferences` to verify the resulting transport settings. Disabling the listener or quitting deliberately ends API access.

## Endpoint reference

| Method | Path | Function |
| --- | --- | --- |
| GET | `/v1` | Application and API version, readiness and documentation |
| GET | `/v1/state` | Complete cached application state |
| GET | `/v1/hardware` | Discovered hardware, sensors, GPUs and capabilities |
| POST | `/v1/hardware/refresh` | Discover hardware again (job) |
| GET | `/v1/telemetry` | Cached metrics with units, provenance and timestamp |
| POST | `/v1/telemetry/refresh` | Sample selected sensors and refresh controls, power and displays (job) |
| GET | `/v1/controls` | All controls, choices, current values and availability |
| GET | `/v1/controls/{key}` | One hardware control |
| PUT | `/v1/controls/{key}` | Set an advertised hardware value; remember its original for this app connection (job) |
| POST | `/v1/controls/{key}/restore` | Restore this connection's original value; conservation also restores charging mode (job) |
| GET | `/v1/power` | System power profile service, profiles, holds and conflicts |
| PUT | `/v1/power/profile` | Select a system profile or verified platform-profile fallback (job) |
| GET | `/v1/utility` | Logical Fn Lock, Auto Fn Lock and modifier shortcut state |
| PUT | `/v1/utility/modifier-override` | Temporarily disable Fn Lock while Ctrl, Shift or Alt is held (job) |
| GET | `/v1/preferences` | Every preference, default, type and permitted range |
| PATCH | `/v1/preferences` | Update supplied preferences; use Utility for modifier override (job) |
| POST | `/v1/preferences/reset` | Restore preferences and stop modifier shortcuts; preserve API settings by default (job) |
| GET | `/v1/automation` | Power source rules and current automation status |
| PUT | `/v1/automation` | Update supplied power source rules and launch-on-login preference (job) |
| GET | `/v1/displays` | Current displays, safe modes and pending confirmation |
| POST | `/v1/displays/changes` | Apply an advertised refresh mode; automatically revert after 15 seconds (job) |
| POST | `/v1/displays/changes/{id}/confirm` | Keep a still-pending display change (job) |
| POST | `/v1/displays/changes/{id}/revert` | Restore the previous display mode immediately (job) |
| GET | `/v1/admin` | Administrator session and system helper status |
| POST | `/v1/admin/unlock` | Authenticate once for the running app; optionally disallow prompts (job) |
| GET | `/v1/diagnostics` | Export the same diagnostic JSON as the graphical application |
| GET | `/v1/logs` | Export the last 200 operational log entries |
| DELETE | `/v1/logs` | Clear the in-memory operational log (job) |
| GET | `/v1/ui` | Window, Basic/Advanced mode and page visibility |
| POST | `/v1/ui/window` | Show, close or navigate the graphical window (job) |
| GET | `/v1/ui/search` | Search pages, preferences and hardware controls |
| GET | `/v1/jobs` | Jobs from this app lifetime (up to 128) |
| GET | `/v1/jobs/{id}` | Poll a job until it succeeds or fails |
| POST | `/v1/application/quit` | Quit, reverting pending display changes and revoking admin access (job) |

### Hardware and telemetry

`/v1/hardware` includes model, product, vendor, BIOS, kernel, supported-model status, drivers, GPU inventory, sensor inventory and capabilities. `/v1/telemetry` includes `timestamp`, `metrics`, `controls`, `power`, `display` and `utility`. Each metric has `value`, `unit`, `source`, `calculated` and `reason`. A null value means unavailable or unsampled; inspect its reason. Power includes the active profile, choices, holds, conflicts and degradation. Display output objects include connector `name`, `current` mode, `modes`, `scale` and `builtin`.

`POST /v1/telemetry/refresh` accepts `categories`: `cpu`, `gpu`, `thermal`, `battery`, `battery-power`, `power-source`. Omit this field to sample categories enabled by monitor preferences plus power source. Suspended GPUs remain skipped. `/v1/state` combines all cached application data and preference metadata in one response. `/v1/hardware/refresh` repeats capability discovery without changing settings.

### Controls and power

Inspect each control's `available`, `writable`, `reason`, `choices` and `value` before writing. Boolean controls also return `enabled`; it is null for other controls. Supported writes are:

| Control key | Value | Purpose |
| --- | --- | --- |
| `fn-lock` | boolean or `"0"`/`"1"` | Firmware Fn Lock; on this model, `1` selects media shortcuts |
| `cpu-boost` | boolean or `"0"`/`"1"` | Kernel CPU boost |
| `conservation` | boolean or `"0"`/`"1"` | Legacy conservation charging |
| `charge-type` | An advertised string, usually `Standard`, `Fast`, `Long_Life` | Mutually exclusive kernel charging modes |
| `platform-profile` | An advertised string | Firmware profile when no service manages it |

`PUT /v1/controls/{key}` takes `value` and optional `interactive`. Unsupported controls, including unavailable fan/MUX interfaces, stay unavailable. Derived rapid-charge status is read through controls; select `Fast` through `charge-type` when supported. No endpoint accepts arbitrary sysfs paths, shell commands, key injection or raw firmware access.

`POST /v1/controls/{key}/restore` takes optional `interactive` and restores the original value saved by this helper connection before its first change. It fails if no original was saved. Originals last for the running app connection, including both GUI and API writes. Closing a window does not restore persistent hardware changes; explicit Restore does. Conservation restore maps to the complete charging mode when that interface exists.

`PUT /v1/power/profile` takes `profile` and optional `interactive`. It uses the system power profile service when available, otherwise the verified `platform-profile` control. Query both sets of choices first. Service conflicts, supported-model checks, conservation/rapid-charge exclusivity and readback verification all remain active.

### Fn Lock and modifier shortcuts

Set `auto-fn-lock` through `PATCH /v1/preferences` to opt into temporary Fn Lock for fullscreen media. This requires the updated helper and an already unlocked administrator session; background detection never opens an authorization prompt. `/v1/utility` includes `auto_fn_lock` with `enabled`, `active`, `fullscreen_media`, `busy` and `error`. Disabling the preference stops detection and restores automatic activation asynchronously. On KDE Plasma, the active fullscreen application is matched to its MPRIS player; other desktops require the player's own fullscreen report. Paused fullscreen playback remains active. An explicit Fn Lock choice overrides automatic restoration.

`PUT /v1/utility/modifier-override` takes `enabled` and optional `interactive`. Enable Fn Lock separately through `/v1/controls/fn-lock`. With both enabled, holding either Ctrl, Shift or Alt temporarily selects function keys, then restores Fn Lock after the last modifier releases. This works outside the application window, including Wayland. Hold the modifier before the function key; very fast simultaneous presses can precede the firmware update. Fn Lock state returned by the API remains its logical state while paused.

Utility state includes the saved preference, actual enabled state, busy state, paused state and last error. Disable this option through the Utility endpoint so the keyboard listener is stopped before its preference changes. It cannot be changed through the generic preference PATCH. Temporary Fn Lock changes restore on disable, helper shutdown or app disconnection. The listener tracks modifier states only and stores no typed text.

### Preferences and automation

`GET /v1/preferences` describes every key's `value`, `default`, GSettings `type` (`b`, `u`, `s`), `range`, description, writability and write endpoint. `PATCH /v1/preferences` takes a plain object of key/value pairs. All values are checked before applying them; side effects such as creating an autostart entry can still fail. The OpenAPI `PreferenceValues` schema lists every writable key.

`PUT /v1/automation` accepts a partial object of: `automation-enabled`, `battery-profile`, `ac-profile`, `refresh-automation`, `battery-refresh`, `ac-refresh`, `apply-startup`, `saved-profile`, `launch-on-login`. Rates are integer Hz; `0` leaves the current rate unchanged. Profile rule `none` leaves it unchanged. Runtime state reports the last power source and service holds/conflicts. Rules continue with the window closed and preserve existing service-ownership safeguards.

`POST /v1/preferences/reset` accepts optional `keep_api` (default true) and `interactive` (default true). It disables active modifier shortcuts before resetting preferences, and preserves API enable/port settings by default. `keep_api:false` restores those too and can stop the connection. It does not restore persistent hardware settings; use each control's restore endpoint.

### Display confirmation

Query `/v1/displays` for connector names and mode IDs. Only refresh modes at the current resolution are advertised and accepted. Submit:

```json
{"connector":"eDP-1","mode_id":"AN_ADVERTISED_MODE_ID"}
```

to `POST /v1/displays/changes`. Wait for that job promptly. Its result has `change_id`, `connector`, `mode_id`, `previous_mode_id`, `expires_at` and `requires_confirmation:true`. Before the 15-second deadline, submit `POST /v1/displays/changes/{change_id}/confirm` with `{}` and wait for its job. Submit `/revert` instead to undo immediately. The change ID differs from the job ID. Expired or replaced changes cannot be confirmed. The pending change is also in `/v1/displays.pending_change`. Confirmation must execute within the deadline; submitting it behind a long job does not extend the timer.

The shared application timer restores the previous refresh mode without a window or connected HTTP client. Closing the graphical window or quitting also reverts a pending change. Display confirmation uses the API when the change originated in the API; GUI changes use the existing confirmation dialog. API and GUI changes share one pending slot. Backend capability checks and refusal of complex/unsupported Mutter configurations remain active. A backend failure to restore is reported in the operational log; successful restoration is verified by the display service.

### Diagnostics, logs and window

`GET /v1/diagnostics` returns the same allowlisted report as GUI export. Save the JSON response to your chosen file. The report excludes serial numbers, hostnames, user names, EDID and network information. `/v1/logs` returns up to 200 in-memory operational entries; `DELETE` clears them. No endpoint writes an arbitrary client-specified filesystem path.

`POST /v1/ui/window` accepts `action`: `show`, `hide` or `navigate`, and optional `page`. Navigate requires a page. Hide closes the window and does not accept a page. Page keys are listed by `/v1/ui`. Enable `advanced-mode` before navigating to Graphics, Thermal, Hardware or About. API monitoring and hardware access do not depend on the UI mode. `GET /v1/ui/search?q=fn` searches page, preference and control metadata without creating a window.

`POST /v1/admin/unlock` takes optional `interactive`. API-only startup does not automatically show a password dialog; unlock explicitly or use an interactive hardware write. `POST /v1/application/quit` returns an accepted job, then quits, reverting a pending display change and disconnecting privileged controls. Its status may disappear as the process exits.

## Installed files and source use

Documentation is installed at `/usr/share/doc/ideapad-control-center/api.md` and `/usr/share/doc/ideapad-control-center/openapi.json`. The source specification is `docs/openapi.json`, generated with:

```sh
python3 -m ideapad_control_center.api.schema > docs/openapi.json
```

From this checkout, run `make schemas`, `python3 -m ideapad_control_center --api` and `python3 -m ideapad_control_center.api.client status`. Hardware writes still require the installed system helper and its supported laptop interfaces.
