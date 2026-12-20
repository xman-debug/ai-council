#!/usr/bin/env python3
"""Launched in a dedicated process group by mediator.py.
Usage: driver.py PROJECT PROVIDER MODEL ENVKEY PROMPTFILE OUTFILE [TIMEOUT]
"""
import base64, json, os, secrets, socket, subprocess, sys, time
import urllib.request, urllib.error
from pathlib import Path

PROJECT = Path(sys.argv[1]).resolve()
PROVIDER, MODEL, ENVKEY = sys.argv[2], sys.argv[3], sys.argv[4]
PROMPT = Path(sys.argv[5]).read_text(encoding="utf-8")
OUTFILE = Path(sys.argv[6])
TIMEOUT = int(sys.argv[7]) if len(sys.argv) > 7 else 600
WORKER = PROJECT / ".worker"
BIN = os.environ.get("OPENCODE_BIN", "opencode")

def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]; s.close(); return p

port = free_port()
password = secrets.token_urlsafe(24)
env = {"PATH": os.environ["PATH"]}
env.update({
    "HOME": str(WORKER / "home"),
    "XDG_CONFIG_HOME": str(WORKER / "config"),
    "XDG_DATA_HOME": str(WORKER / "home/.local/share"),
    "XDG_CACHE_HOME": str(WORKER / "home/.cache"),
    ENVKEY: "dummy-local-key",
    "OPENCODE_PASSWORD": password,
    "OPENCODE_DISABLE_FREE_MODELS": "1",
})
state_dir = PROJECT / ".opencode-runner"; state_dir.mkdir(exist_ok=True)
server_log = open(state_dir / "server.log", "ab")
server = subprocess.Popen(
    [str(BIN), "serve", "--hostname", "127.0.0.1", "--port", str(port),
     "--log-level", "info"],
    cwd=PROJECT, env=env, stdout=server_log, stderr=server_log,
    start_new_session=False)
auth = "Basic " + base64.b64encode(f"opencode:{password}".encode()).decode()

def call(method, path, data=None, timeout=30):
    body = None if data is None else json.dumps(data).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=body, method=method)
    req.add_header("Authorization", auth)
    if body is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=timeout) as r:
            raw = r.read()
            return r.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"{method} {path} -> {e.code}: {e.read().decode(errors='replace')[:2000]}")

started = time.time()
status = "failed"; session_id = None; summary = {}
try:
    deadline = time.time() + 60
    while True:
        try:
            call("GET", "/api/info", timeout=5); break
        except Exception:
            if time.time() > deadline: raise
            time.sleep(1)
    _, created = call("POST", "/api/session", {
        "title": "collab trial",
        "model": {"id": MODEL, "providerID": PROVIDER},
        "location": {"directory": str(PROJECT)},
    })
    session_id = created["data"]["id"]
    call("POST", f"/api/session/{session_id}/prompt", {"text": PROMPT}, timeout=180)
    try:
        call("POST", f"/api/experimental/session/{session_id}/wait", {}, timeout=TIMEOUT)
        status = "completed"
    except Exception as e:
        status = "timeout_or_error"; print("wait ended:", e, flush=True)
    _, messages = call("GET", f"/api/session/{session_id}/message?limit=200&order=asc", timeout=60)
    (PROJECT / "opencode-session.json").write_text(
        json.dumps(messages, ensure_ascii=False, indent=2), encoding="utf-8")
    texts, calls = [], 0
    usage = {"input": 0, "output": 0, "reasoning": 0}
    for msg in messages.get("data", []):
        if msg.get("type") != "assistant": continue
        calls += 1
        for part in msg.get("content", []):
            if part.get("type") == "text" and part.get("text"):
                texts.append(part["text"])
        t = msg.get("tokens") or {}
        for k in usage:
            usage[k] += t.get(k, 0) or 0
    summary = {"assistant_calls": calls, "usage": usage,
               "final_text": texts[-1] if texts else ""}
except Exception as e:
    print("run failed:", e, flush=True)
finally:
    try:
        server.terminate(); server.wait(timeout=10)
    except Exception:
        try: server.kill()
        except Exception: pass
    server_log.close()

result = {"status": status, "elapsed_sec": round(time.time() - started, 1),
          "session_id": session_id, "summary": summary}
OUTFILE.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps({k: result[k] for k in ("status", "elapsed_sec")},
                 ensure_ascii=False), flush=True)
sys.exit(0 if status == "completed" else 1)
