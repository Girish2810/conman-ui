#!/usr/bin/env python3
"""
ConMan API (runs on YOUR laptop after kubeconfig setup).

Junior uses the public GitHub Pages UI; that UI calls this API through a
free Cloudflare quick tunnel (start-public.sh).

  ./setup-kubeconfig-amaginow3-production-silver-cluster.sh   # you, daily
  ./start-public.sh                                           # you, daily
  # share the printed Pages URL (includes ?api=… tunnel)
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import List, Optional
from urllib.parse import urlparse

HOST = os.environ.get("CONMAN_UI_HOST", "127.0.0.1")
PORT = int(os.environ.get("CONMAN_UI_PORT", "8765"))
NS = os.environ.get("CONMAN_NS", "polaris")
CONTEXT = os.environ.get("KUBE_CONTEXT", "").strip()
# Allow Pages origin + any localhost; override with CONMAN_CORS=* for tunnels.
CORS_ORIGIN = os.environ.get("CONMAN_CORS", "*")
BINARY_LOCAL = Path(os.environ.get("BINARY_PATH", "/tmp/add_bolt_conman_entry"))
BINARY_POD = "/tmp/add_bolt_conman_entry"
SCRIPT_SRC = Path(
    os.environ.get(
        "POLARIS_SRC",
        str(Path.home() / "Work/polaris-deliveries-1"),
    )
)
DIST_RE = re.compile(r"^(amg\d+)d\d+$", re.IGNORECASE)
ROOT = Path(__file__).resolve().parent
INDEX = (ROOT / "index.html").read_text(encoding="utf-8")

_pod_lock = threading.Lock()
_cached_pod: Optional[str] = None
_cached_pod_at = 0.0


def kctl(args: List[str], timeout: int = 120) -> subprocess.CompletedProcess:
    cmd = ["kubectl"]
    if CONTEXT:
        cmd += ["--context", CONTEXT]
    cmd += args
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def derive_amg(distribution_id: str) -> Optional[str]:
    m = DIST_RE.match(distribution_id.strip())
    return m.group(1).lower() if m else None


def worker_pod(force: bool = False) -> str:
    global _cached_pod, _cached_pod_at
    with _pod_lock:
        if not force and _cached_pod and time.time() - _cached_pod_at < 60:
            return _cached_pod
        r = kctl(
            [
                "-n", NS, "get", "pods",
                "-l", "app=polaris-deliveries-worker",
                "--field-selector=status.phase=Running",
                "-o", "jsonpath={.items[0].metadata.name}",
            ],
            timeout=30,
        )
        if r.returncode != 0 or not r.stdout.strip():
            raise RuntimeError(
                f"no running polaris-deliveries-worker in {NS}: {r.stderr or r.stdout}"
            )
        _cached_pod = r.stdout.strip()
        _cached_pod_at = time.time()
        return _cached_pod


def ensure_local_binary() -> Path:
    if BINARY_LOCAL.exists() and BINARY_LOCAL.stat().st_size > 1_000_000:
        return BINARY_LOCAL
    src = SCRIPT_SRC / "cmd/scripts/add_bolt_conman_entry"
    if not src.exists():
        raise RuntimeError(
            f"binary missing at {BINARY_LOCAL} and source not found at {src}. "
            f"Build: cd {SCRIPT_SRC} && GOOS=linux GOARCH=amd64 CGO_ENABLED=0 "
            "go build -o /tmp/add_bolt_conman_entry ./cmd/scripts/add_bolt_conman_entry"
        )
    env = os.environ.copy()
    env.update({"GOOS": "linux", "GOARCH": "amd64", "CGO_ENABLED": "0"})
    r = subprocess.run(
        ["go", "build", "-o", str(BINARY_LOCAL), "./cmd/scripts/add_bolt_conman_entry"],
        cwd=str(SCRIPT_SRC),
        capture_output=True,
        text=True,
        env=env,
        timeout=300,
    )
    if r.returncode != 0:
        raise RuntimeError(f"go build failed:\n{r.stderr or r.stdout}")
    return BINARY_LOCAL


def ensure_pod_binary(pod: str) -> None:
    if kctl(["-n", NS, "exec", pod, "--", "test", "-x", BINARY_POD], timeout=20).returncode == 0:
        return
    local = ensure_local_binary()
    cp = kctl(["cp", str(local), f"{NS}/{pod}:{BINARY_POD}"], timeout=180)
    if cp.returncode != 0:
        raise RuntimeError(f"kubectl cp failed: {cp.stderr or cp.stdout}")
    chmod = kctl(["-n", NS, "exec", pod, "--", "chmod", "+x", BINARY_POD], timeout=20)
    if chmod.returncode != 0:
        raise RuntimeError(f"chmod failed: {chmod.stderr or chmod.stdout}")


def run_one(distribution_id: str, dry_run: bool) -> dict:
    distribution_id = distribution_id.strip().lower()
    amg = derive_amg(distribution_id)
    if not amg:
        return {
            "ok": False,
            "distribution_id": distribution_id,
            "error": "invalid id — expected like amg00207d4",
        }
    try:
        pod = worker_pod()
        ensure_pod_binary(pod)
        args = [BINARY_POD]
        if dry_run:
            args.append("--dry-run")
        args += [amg, distribution_id]
        r = kctl(["-n", NS, "exec", pod, "--", *args], timeout=180)
        out = (r.stdout or "").strip()
        err = (r.stderr or "").strip()
        return {
            "ok": r.returncode == 0,
            "distribution_id": distribution_id,
            "amg_id": amg,
            "pod": pod,
            "dry_run": dry_run,
            "exit_code": r.returncode,
            "stdout": out,
            "stderr": err,
            "url": out.splitlines()[-1] if r.returncode == 0 and out else "",
        }
    except Exception as e:
        return {
            "ok": False,
            "distribution_id": distribution_id,
            "amg_id": amg,
            "error": str(e),
        }


def status_payload() -> dict:
    try:
        pod = worker_pod()
        bin_ok = (
            kctl(["-n", NS, "exec", pod, "--", "test", "-x", BINARY_POD], timeout=15).returncode
            == 0
        )
        return {
            "ok": True,
            "namespace": NS,
            "context": CONTEXT or "(current)",
            "pod": pod,
            "binary_in_pod": bin_ok,
            "binary_local": str(BINARY_LOCAL),
            "binary_local_exists": BINARY_LOCAL.exists(),
            "mode": "local-api",
        }
    except Exception as e:
        return {
            "ok": False,
            "error": str(e),
            "namespace": NS,
            "context": CONTEXT or "(current)",
            "mode": "local-api",
        }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args) -> None:
        print(f"[conman-api] {args[0]}")

    def _cors(self) -> None:
        self.send_header("Access-Control-Allow-Origin", CORS_ORIGIN)
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _json(self, code: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self._cors()
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _html(self) -> None:
        body = INDEX.encode("utf-8")
        self.send_response(200)
        self._cors()
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            self._html()
            return
        if path == "/api/status":
            self._json(200, status_payload())
            return
        if path == "/api/health":
            self._json(200, {"ok": True, "service": "conman-api"})
            return
        self._json(404, {"ok": False, "error": "not found"})

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        length = int(self.headers.get("Content-Length", "0") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            data = json.loads(raw.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            self._json(400, {"ok": False, "error": "invalid json"})
            return

        if path == "/api/run":
            ids_raw = data.get("distribution_ids") or data.get("distribution_id") or ""
            if isinstance(ids_raw, list):
                ids = [str(x).strip() for x in ids_raw if str(x).strip()]
            else:
                ids = [x.strip() for x in re.split(r"[\s,;]+", str(ids_raw)) if x.strip()]
            dry_run = bool(data.get("dry_run", True))
            if not ids:
                self._json(400, {"ok": False, "error": "enter at least one distribution id"})
                return
            results = [run_one(i, dry_run) for i in ids]
            self._json(200, {"ok": all(r.get("ok") for r in results), "dry_run": dry_run, "results": results})
            return

        if path == "/api/prepare":
            try:
                pod = worker_pod(force=True)
                ensure_pod_binary(pod)
                self._json(200, {"ok": True, "pod": pod, "binary": BINARY_POD})
            except Exception as e:
                self._json(500, {"ok": False, "error": str(e)})
            return

        self._json(404, {"ok": False, "error": "not found"})


def main() -> None:
    httpd = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"ConMan API (+UI) on http://{HOST}:{PORT}")
    print(f"namespace={NS} context={CONTEXT or '(current)'}")
    print("Junior should use the public Pages UI; this process stays on your laptop.")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")


if __name__ == "__main__":
    main()
