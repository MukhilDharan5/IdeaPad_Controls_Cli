"""Loopback HTTP transport. No hardware, GTK or authorization work runs here."""
from concurrent.futures import Future, TimeoutError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import json
import math
import os
from pathlib import Path
import secrets
import stat
import threading
from urllib.parse import urlsplit, parse_qs

MAX_BODY = 65536


class ApiError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message

    def response(self):
        return {"error": {"code": self.code, "message": self.message}}


def json_safe(value):
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(v) for v in value]
    return value


def runtime_directory():
    path = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"))
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise RuntimeError("The API requires an owner-only XDG_RUNTIME_DIR")
    return path


def discovery_path():
    return runtime_directory() / "ideapad-control-center" / "api.json"


def read_discovery(path=None):
    path = Path(path) if path else discovery_path()
    parent = path.parent.lstat()
    if not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.getuid() or parent.st_mode & 0o077:
        raise RuntimeError("API discovery directory must be owned by you with mode 0700")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd) as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise RuntimeError("API discovery file must be owned by you with mode 0600")
        data = json.load(source)
    url = urlsplit(data.get("url", ""))
    if url.scheme != "http" or url.hostname != "127.0.0.1" or not url.port or url.path or url.query or url.fragment or url.username:
        raise RuntimeError("Invalid API discovery address")
    if not isinstance(data.get("token"), str) or len(data["token"]) < 32:
        raise RuntimeError("Invalid API discovery token")
    return data


class MainThreadBridge:
    """Schedule a quick request on GLib; timed-out queued calls cannot mutate later."""
    def __init__(self, schedule, dispatch):
        self.schedule, self.dispatch = schedule, dispatch

    def __call__(self, method, path, body, query):
        result = Future()
        def run():
            if not result.set_running_or_notify_cancel():
                return False
            try:
                result.set_result(self.dispatch(method, path, body, query))
            except Exception as error:
                result.set_exception(error)
            return False
        self.schedule(run)
        try:
            return result.result(timeout=5)
        except TimeoutError:
            result.cancel()
            raise ApiError(503, "busy", "The application is busy; retry shortly") from None


class BoundedServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, handler):
        self.slots = threading.BoundedSemaphore(16)
        super().__init__(address, handler)

    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()

    def handle_error(self, request, address):
        # Disconnects and malformed clients must not print request data.
        pass


class LocalServer:
    def __init__(self, dispatch, port=8765, directory=None):
        self.dispatch = dispatch
        self.token = secrets.token_urlsafe(32)
        self.directory = Path(directory) if directory else runtime_directory() / "ideapad-control-center"
        self.path = self.directory / "api.json"
        self.http = None
        self.thread = None
        self.requested_port = port
        self.url = ""

    def start(self):
        owner = self
        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            server_version = "IdeapadAPI/1"
            sys_version = ""

            def setup(self):
                super().setup()
                self.connection.settimeout(5)

            def log_message(self, *args):
                pass

            def send_data(self, status, value, content_type="application/json", headers=None):
                content = (json.dumps(json_safe(value), allow_nan=False).encode() if content_type == "application/json" else value.encode())
                self.send_response(status)
                for key, val in (headers or {}).items():
                    self.send_header(key, val)
                self.send_header("Content-Type", content_type + "; charset=utf-8")
                self.send_header("Content-Length", str(len(content)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'")
                self.send_header("Connection", "close")
                self.end_headers()
                self.close_connection = True
                self.wfile.write(content)

            def handle_api(self):
                try:
                    port = owner.http.server_port
                    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
                    if len(self.headers.get_all("Host", [])) != 1 or self.headers.get("Host") not in hosts:
                        raise ApiError(403, "invalid_host", "Use the loopback address and configured port")
                    origin = self.headers.get("Origin")
                    if origin and origin != "http://" + self.headers.get("Host"):
                        raise ApiError(403, "invalid_origin", "Cross-origin requests are not allowed")
                    parsed = urlsplit(self.path)
                    if parsed.scheme or parsed.netloc or parsed.fragment:
                        raise ApiError(400, "invalid_path", "Use a local API path")
                    path = parsed.path.rstrip("/") or "/"
                    if self.command == "GET" and path in ("/docs", "/openapi.json", "/"):
                        from .schema import openapi, docs_html
                        if path == "/openapi.json":
                            self.send_data(200, openapi(owner.url))
                        else:
                            self.send_data(200, docs_html(), "text/html")
                        return
                    authorization = self.headers.get("Authorization", "")
                    expected = "Bearer " + owner.token
                    if len(self.headers.get_all("Authorization", [])) != 1 or not hmac.compare_digest(authorization.encode(), expected.encode()):
                        raise ApiError(401, "unauthorized", "A valid Bearer token is required")
                    if self.headers.get("Transfer-Encoding"):
                        raise ApiError(400, "invalid_body", "Chunked requests are not supported")
                    lengths = self.headers.get_all("Content-Length", [])
                    if len(lengths) > 1:
                        raise ApiError(400, "invalid_body", "Use one Content-Length header")
                    try:
                        length = int(lengths[0]) if lengths else 0
                    except ValueError:
                        raise ApiError(400, "invalid_body", "Invalid Content-Length") from None
                    if not 0 <= length <= MAX_BODY:
                        raise ApiError(413, "body_too_large", "JSON body limit is 64 KiB")
                    body = {}
                    if length:
                        if self.command not in ("POST", "PUT", "PATCH", "DELETE"):
                            raise ApiError(400, "invalid_body", "This method does not accept a body")
                        if self.headers.get_content_type() != "application/json":
                            raise ApiError(415, "content_type", "Use application/json")
                        raw = self.rfile.read(length)
                        if len(raw) != length:
                            raise ApiError(400, "invalid_body", "Incomplete JSON body")
                        try:
                            def unique(pairs):
                                result = {}
                                for key, value in pairs:
                                    if key in result:
                                        raise ValueError("duplicate key")
                                    result[key] = value
                                return result
                            body = json.loads(raw, object_pairs_hook=unique, parse_constant=lambda _: (_ for _ in ()).throw(ValueError("nonfinite number")))
                        except (ValueError, UnicodeError):
                            raise ApiError(400, "invalid_body", "Invalid JSON object") from None
                        if not isinstance(body, dict):
                            raise ApiError(400, "invalid_body", "The request body must be a JSON object")
                    try:
                        query = parse_qs(parsed.query, keep_blank_values=True, max_num_fields=8)
                    except ValueError:
                        raise ApiError(400, "invalid_query", "Too many query parameters") from None
                    status, data, headers = owner.dispatch(self.command, path, body, query)
                    self.send_data(status, data, headers=headers)
                except ApiError as error:
                    self.send_data(error.status, error.response(), headers={"WWW-Authenticate": "Bearer"} if error.status == 401 else None)
                except (TimeoutError, OSError):
                    self.close_connection = True
                except Exception:
                    self.send_data(500, {"error": {"code": "internal_error", "message": "The request could not be completed"}})

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = do_HEAD = handle_api
        self.directory.mkdir(mode=0o700, parents=False, exist_ok=True)
        info = self.directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise RuntimeError("API discovery directory must be owned by you with mode 0700")
        self.http = BoundedServer(("127.0.0.1", self.requested_port), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_port}"
        temp = self.directory / (".api-" + secrets.token_hex(8))
        try:
            fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "w") as dest:
                json.dump(dict(url=self.url, token=self.token, pid=os.getpid(), api_version="1"), dest)
                dest.write("\n")
            os.replace(temp, self.path)
        except Exception:
            self.http.server_close()
            self.http = None
            temp.unlink(missing_ok=True)
            raise
        self.thread = threading.Thread(target=self.http.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True, name="local-api")
        self.thread.start()
        return self

    def stop(self):
        if self.http:
            self.http.shutdown()
            self.http.server_close()
            self.http = None
        try:
            if read_discovery(self.path)["token"] == self.token:
                self.path.unlink()
        except (OSError, ValueError, RuntimeError):
            pass
