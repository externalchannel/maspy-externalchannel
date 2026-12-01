# -*- coding: utf-8 -*-
"""ExternalChannel Monitor: live view of the boundary logs.

Serves index.html and app.js on 127.0.0.1 and streams, by Server-Sent Events, every new line of
the boundary logs of a run folder while the run is going on. It is read-only.

Usage: python monitor.py --watch <run folder> | --newest <parent folder> [--port 8770]
"""
import argparse
import json
import os
import re
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = {"/": "index.html", "/index.html": "index.html", "/app.js": "app.js"}
CONTENT_TYPES = {"index.html": "text/html; charset=utf-8", "app.js": "text/javascript; charset=utf-8"}
WATCHED = re.compile(r"^(boundary_log\.jsonl|log_[A-Za-z0-9_-]+\.jsonl|plan_trace\.jsonl|run\.json)$")
TICK_S = 0.3          # how often the files are checked for new bytes
INFO_EVERY_S = 1.0    # how often each channel's /info is polled
HEARTBEAT_S = 15.0


class Target:
    """Which folder is watched: a fixed one, or the newest subfolder of a parent."""

    def __init__(self, watch=None, newest=None):
        self.watch = os.path.abspath(watch) if watch else None
        self.newest = os.path.abspath(newest) if newest else None

    def folder(self):
        if self.watch:
            return self.watch
        try:
            subs = [os.path.join(self.newest, d) for d in os.listdir(self.newest)]
        except FileNotFoundError:
            return None
        subs = [d for d in subs if os.path.isdir(d)]
        return max(subs, key=os.path.getmtime) if subs else None

    def describe(self):
        return {"mode": "watch" if self.watch else "newest", "path": self.watch or self.newest}


def watched_files(folder):
    try:
        return sorted(n for n in os.listdir(folder) if WATCHED.match(n))
    except (FileNotFoundError, NotADirectoryError):
        return []


def channel_ports(text):
    """Ports declared by the channels, read from the lifecycle `configuration` events."""
    ports = set()
    for line in text.splitlines():
        if '"configuration"' not in line:
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("direction") == "lifecycle" and e.get("event") == "configuration":
            port = e.get("port")
            if isinstance(port, int) and 0 < port < 65536:
                ports.add(port)
    return ports


def get_info(port):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/info", timeout=0.8) as r:
            return {"port": port, "ok": True, "data": json.loads(r.read(200_000).decode("utf-8"))}
    except Exception as exc:  # the channel is down or not up yet: that is information too
        return {"port": port, "ok": False, "error": type(exc).__name__}


class Handler(BaseHTTPRequestHandler):
    server_version = "ExternalChannelMonitor"
    sys_version = ""

    def log_message(self, fmt, *args):  # quiet: one line per request is noise in a demo
        pass

    # --- guards -------------------------------------------------------------
    def _host_ok(self):
        # Against DNS rebinding: only answer requests addressed to this machine by name.
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost")

    def _send(self, status, body, ctype="text/plain; charset=utf-8"):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        self._send(405, "read-only")

    do_PUT = do_DELETE = do_PATCH = do_POST

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, "forbidden host")
        path = self.path.split("?", 1)[0]
        if path in STATIC:
            name = STATIC[path]
            with open(os.path.join(HERE, name), "rb") as fh:
                return self._send(200, fh.read(), CONTENT_TYPES[name])
        if path == "/api/status":
            target = self.server.target
            folder = target.folder()
            return self._send(200, json.dumps({
                "live": True, "target": target.describe(), "folder": folder,
                "files": watched_files(folder) if folder else []}), "application/json")
        if path == "/api/events":
            return self._events()
        return self._send(404, "not found")

    # --- the stream ---------------------------------------------------------
    def _emit(self, event, data):
        payload = json.dumps(data, ensure_ascii=False)
        self.wfile.write(f"event: {event}\ndata: {payload}\n\n".encode("utf-8"))
        self.wfile.flush()

    def _events(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        target = self.server.target
        folder, offsets, partial, counts, ports = None, {}, {}, {}, set()
        last_info = last_beat = 0.0
        try:
            while True:
                now = time.monotonic()
                current = target.folder()
                if current != folder:
                    folder, offsets, partial, counts, ports = current, {}, {}, {}, set()
                    self._emit("reset", {"folder": folder})
                if folder:
                    for name in watched_files(folder):
                        path = os.path.join(folder, name)
                        try:
                            size = os.path.getsize(path)
                        except OSError:
                            continue
                        if size < offsets.get(name, 0):          # truncated or replaced
                            self._emit("reset", {"folder": folder, "file": name})
                            offsets, partial, counts = {}, {}, {}
                            break
                        if name == "run.json":
                            if size and size != offsets.get(name):
                                with open(path, "rb") as fh:
                                    text = fh.read().decode("utf-8", "replace")
                                try:
                                    self._emit("runjson", json.loads(text))
                                    offsets[name] = size
                                except ValueError:
                                    pass                         # still being written
                            continue
                        if size == offsets.get(name, 0):
                            continue
                        with open(path, "rb") as fh:
                            fh.seek(offsets.get(name, 0))
                            chunk = fh.read(size - offsets.get(name, 0))
                        offsets[name] = size
                        text = partial.get(name, "") + chunk.decode("utf-8", "replace")
                        lines = text.split("\n")
                        partial[name] = lines.pop()              # an incomplete last line waits
                        if name != "plan_trace.jsonl":
                            ports |= channel_ports(text)
                        for line in lines:
                            line = line.rstrip("\r")
                            if not line.strip():
                                continue
                            counts[name] = counts.get(name, 0) + 1
                            self._emit("line", {"file": name, "n": counts[name], "text": line})
                if ports and now - last_info >= INFO_EVERY_S:
                    last_info = now
                    self._emit("info", [get_info(p) for p in sorted(ports)])
                if now - last_beat >= HEARTBEAT_S:
                    last_beat = now
                    self.wfile.write(b": heartbeat\n\n")
                    self.wfile.flush()
                time.sleep(TICK_S)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return  # the browser tab was closed


def main():
    ap = argparse.ArgumentParser(description="ExternalChannel Monitor, live mode (read-only).")
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--watch", help="run folder to watch")
    group.add_argument("--newest", help="parent folder: follow its newest subfolder (e.g. intersection/logs)")
    ap.add_argument("--port", type=int, default=8770)
    args = ap.parse_args()

    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    server.daemon_threads = True
    server.target = Target(args.watch, args.newest)
    print(f"ExternalChannel Monitor (live, read-only): http://127.0.0.1:{args.port}/")
    print(f"  watching: {server.target.describe()['path']} ({server.target.describe()['mode']})")
    print("  Do not run it during an official series. Ctrl+C stops it.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    sys.exit(main())
