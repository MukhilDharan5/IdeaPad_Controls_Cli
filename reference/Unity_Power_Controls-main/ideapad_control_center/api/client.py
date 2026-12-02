"""Dependency-free Python client and command-line interface for the local API."""
import argparse
import json
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen, ProxyHandler, build_opener
from urllib.parse import urlsplit

from .. import APP_NAME
from .server import read_discovery


class ClientError(RuntimeError):
    def __init__(self, message, code="client_error", status=None):
        super().__init__(message)
        self.code, self.status = code, status


class Client:
    def __init__(self, url, token):
        parsed = urlsplit(url)
        if parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or not parsed.port or parsed.path or parsed.username or parsed.query or parsed.fragment:
            raise ClientError("Use the discovered loopback API address")
        self.url, self.token = url, token
        # Proxy environment variables cannot redirect the token.
        self.opener = build_opener(ProxyHandler({}))

    @classmethod
    def discover(cls, path=None):
        data = read_discovery(path)
        return cls(data["url"], data["token"])

    def request(self, method, path, data=None, timeout=10):
        if not path.startswith("/v1") or path.startswith("//") or urlsplit(path).scheme or urlsplit(path).netloc or "#" in path:
            raise ClientError("Use a /v1 API path")
        payload = json.dumps(data).encode() if data is not None else None
        request = Request(self.url + path, data=payload, method=method.upper(), headers={"Authorization": "Bearer " + self.token, "Content-Type": "application/json"})
        try:
            with self.opener.open(request, timeout=timeout) as response:
                return json.load(response)
        except HTTPError as error:
            try:
                detail = json.load(error)["error"]
                raise ClientError(detail["message"], detail["code"], error.code) from None
            except (ValueError, KeyError):
                raise ClientError("HTTP request failed", status=error.code) from None
        except (URLError, TimeoutError):
            raise ClientError("The API is unavailable; enable it and rediscover after a restart") from None

    def wait(self, job, timeout=150, interval=0.2):
        identity = job["job"]["id"] if isinstance(job, dict) else job
        deadline = time.monotonic() + timeout
        while True:
            state = self.request("GET", "/v1/jobs/" + identity)["job"]
            if state["status"] == "succeeded":
                return state["result"]
            if state["status"] == "failed":
                error = state["error"]
                raise ClientError(error["message"], error["code"])
            if time.monotonic() >= deadline:
                raise ClientError("Timed out waiting for the job; it may still complete", "job_timeout")
            time.sleep(interval)


def main(argv=None):
    parser = argparse.ArgumentParser(description=f"Authenticated local {APP_NAME} API client")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="Read full cached application state")
    sub.add_parser("info", help="Show discovery address and PID without exposing the token")
    sub.add_parser("docs", help="Print the browser documentation URL")
    req = sub.add_parser("request", help="Send an HTTP request")
    req.add_argument("method", choices=("GET", "POST", "PUT", "PATCH", "DELETE"))
    req.add_argument("path")
    req.add_argument("--data", help="JSON object body")
    req.add_argument("--wait", action="store_true", help="Wait for an accepted job and return its result")
    args = parser.parse_args(argv)
    try:
        discovery = read_discovery()
        if args.command == "info":
            result = {k: discovery[k] for k in ("url", "pid", "api_version")}
        elif args.command == "docs":
            print(discovery["url"] + "/docs")
            return 0
        else:
            client = Client(discovery["url"], discovery["token"])
            data = json.loads(args.data) if args.command == "request" and args.data is not None else None
            if data is not None and not isinstance(data, dict):
                raise ClientError("--data must be a JSON object")
            result = client.request("GET", "/v1/state") if args.command == "status" else client.request(args.method, args.path, data)
            if args.command == "request" and args.wait and "job" in result:
                result = client.wait(result)
        print(json.dumps(result, indent=2))
        return 0
    except (OSError, ValueError, RuntimeError) as error:
        print("Error: " + str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
