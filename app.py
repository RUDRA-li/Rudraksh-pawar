import os, json, time, threading
from pathlib import Path
from datetime import datetime
from flask import Flask, render_template, request, jsonify

app = Flask(__name__)
DATA_FILE = Path("config.json")
state_lock = threading.RLock()
client_lock = threading.RLock()
client = None
worker_thread = None
stop_event = threading.Event()

state = {
    "thread_id": "",
    "locked_name": "GROUP LOCKED",
    "interval": 5,
    "current_name": "—",
    "running": False,
    "account": "Not connected",
    "logs": []
}

def add_log(message, level="INFO"):
    with state_lock:
        state["logs"].append({
            "time": datetime.now().strftime("%H:%M:%S"),
            "level": level,
            "message": str(message)[:300]
        })
        state["logs"] = state["logs"][-150:]

def save_config():
    # Only non-secret settings are persisted. Never write sessionid to disk.
    safe = {k: state[k] for k in ("thread_id", "locked_name", "interval")}
    DATA_FILE.write_text(json.dumps(safe, indent=2), encoding="utf-8")

def load_config():
    if DATA_FILE.exists():
        try:
            saved = json.loads(DATA_FILE.read_text(encoding="utf-8"))
            for key in ("thread_id", "locked_name", "interval"):
                if key in saved:
                    state[key] = saved[key]
        except Exception:
            pass

def worker():
    add_log("Group name monitor started.")
    while not stop_event.is_set():
        with state_lock:
            thread_id = state["thread_id"].strip()
            target_name = state["locked_name"].strip()
            interval = max(5, min(300, int(state["interval"])))
        with client_lock:
            active_client = client
        if active_client is None:
            add_log("Instagram account disconnected; monitor stopped.", "WARN")
            break
        try:
            if not thread_id or not target_name:
                add_log("Add a Thread ID and locked name before monitoring.", "WARN")
            else:
                thread = active_client.direct_thread(int(thread_id), amount=1)
                current = getattr(thread, "thread_title", "") or ""
                with state_lock:
                    state["current_name"] = current or "(untitled)"
                if current != target_name:
                    add_log(f"Group name differs from locked name; attempting restore.")
                    active_client.direct_thread_update_title(int(thread_id), target_name)
                    refreshed = active_client.direct_thread(int(thread_id), amount=1)
                    refreshed_name = getattr(refreshed, "thread_title", "") or ""
                    with state_lock:
                        state["current_name"] = refreshed_name or "(untitled)"
                    if refreshed_name == target_name:
                        add_log(f"Group name restored: {target_name}", "SUCCESS")
                    else:
                        add_log("Rename request returned, but the group name did not verify.", "WARN")
                else:
                    add_log(f"Group name correct: {current}")
        except Exception as exc:
            # Avoid logging request headers, cookies, or client internals.
            add_log(f"Instagram request failed: {type(exc).__name__}: {str(exc)[:180]}", "ERROR")
        stop_event.wait(interval)
    with state_lock:
        state["running"] = False
    add_log("Group name monitor stopped.")

@app.get("/")
def index():
    return render_template("index.html")

@app.get("/api/state")
def api_state():
    with state_lock:
        return jsonify({**state, "connected": client is not None})

@app.post("/api/login")
def api_login():
    global client
    body = request.get_json(force=True)
    sessionid = str(body.get("sessionid", "")).strip()
    if not sessionid:
        return jsonify(ok=False, error="Enter your session ID."), 400
    try:
        from instagrapi import Client
        candidate = Client()
        candidate.login_by_sessionid(sessionid)
        username = candidate.username or "Connected"
        with client_lock:
            client = candidate
        with state_lock:
            state["account"] = username
        add_log(f"Instagram session connected as @{username}.", "SUCCESS")
        return jsonify(ok=True, account=username)
    except Exception as exc:
        return jsonify(ok=False, error=f"Login failed: {type(exc).__name__}: {str(exc)[:180]}"), 400
    finally:
        # Drop this local reference; the session remains only in the live client memory.
        sessionid = None

@app.post("/api/logout")
def api_logout():
    global client
    stop_event.set()
    with client_lock:
        client = None
    with state_lock:
        state["account"] = "Not connected"
        state["running"] = False
        state["current_name"] = "—"
    add_log("Account disconnected. The in-memory client was cleared.")
    return jsonify(ok=True)

@app.post("/api/config")
def api_config():
    body = request.get_json(force=True)
    try:
        interval = max(5, min(300, int(body.get("interval", 5))))
    except (TypeError, ValueError):
        return jsonify(ok=False, error="Interval must be a number."), 400
    with state_lock:
        state["thread_id"] = str(body.get("thread_id", "")).strip()[:40]
        state["locked_name"] = str(body.get("locked_name", "")).strip()[:80]
        state["interval"] = interval
        save_config()
    add_log("Group configuration saved.")
    return jsonify(ok=True)

@app.post("/api/start")
def api_start():
    global worker_thread
    with client_lock:
        connected = client is not None
    if not connected:
        return jsonify(ok=False, error="Connect your Instagram account first."), 400
    with state_lock:
        if not state["thread_id"].isdigit():
            return jsonify(ok=False, error="Enter a numeric group Thread ID."), 400
        if not state["locked_name"]:
            return jsonify(ok=False, error="Enter a locked group name."), 400
        if state["running"]:
            return jsonify(ok=True)
        state["running"] = True
    stop_event.clear()
    worker_thread = threading.Thread(target=worker, daemon=True)
    worker_thread.start()
    return jsonify(ok=True)

@app.post("/api/stop")
def api_stop():
    stop_event.set()
    with state_lock:
        state["running"] = False
    add_log("Stop requested.")
    return jsonify(ok=True)

load_config()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 10000)))
