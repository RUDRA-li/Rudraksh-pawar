import os
import json
import time
import threading
import logging
from pathlib import Path
from datetime import datetime

from flask import Flask, render_template, request, jsonify

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024

# Use a mounted Render disk path in CONFIG_FILE if you want config to survive
# deploys/restarts. Authentication sessions are deliberately not written here.
DATA_FILE = Path(os.environ.get("CONFIG_FILE", "config.json"))

state_lock = threading.RLock()
client_lock = threading.RLock()
worker_lock = threading.Lock()

client = None
worker_thread = None
stop_event = threading.Event()

state = {
    "thread_id": "",
    "locked_name": "GROUP LOCKED",
    "interval": 15,
    "current_name": "—",
    "running": False,
    "account": "Not connected",
    "logs": [],
}

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("group-locker")


def add_log(message, level="INFO"):
    entry = {
        "time": datetime.now().strftime("%H:%M:%S"),
        "level": level,
        "message": str(message)[:300],
    }
    with state_lock:
        state["logs"].append(entry)
        state["logs"] = state["logs"][-150:]
    getattr(logger, level.lower(), logger.info)(entry["message"])


def safe_error(exc, secret=None):
    """Return a short error without exposing a supplied session cookie."""
    message = f"{type(exc).__name__}: {exc}"
    if secret:
        message = message.replace(secret, "[REDACTED]")
    # Do not return long request URLs or cookie/header dumps to the browser.
    return message[:250]


def instagram_error_message(exc, secret=None):
    raw = safe_error(exc, secret)
    low = raw.lower()

    if "467" in low:
        return (
            "Instagram rejected the session during a private API request "
            "(HTTP 467). The browser session cookie may not be accepted by "
            "the private mobile API, or Instagram may require a fresh login/"
            "security verification. Do not keep retrying the same cookie."
        )
    if any(word in low for word in (
        "challenge_required", "checkpoint", "two_factor", "verification"
    )):
        return (
            "Instagram requires a security challenge or verification. "
            "Complete it in the official Instagram app/site, then create "
            "a fresh session. This app cannot bypass that challenge."
        )
    if "login_required" in low or "unauthorized" in low:
        return (
            "Instagram says this session is not authenticated or has expired. "
            "Sign in through the official Instagram app/site and use a fresh "
            "session only if you understand the security risk."
        )
    if "429" in low or "rate" in low:
        return (
            "Instagram is rate-limiting requests. Monitoring has been stopped; "
            "wait before trying again."
        )
    return f"Instagram login failed: {raw}"


def save_config():
    with state_lock:
        config = {
            "thread_id": state["thread_id"],
            "locked_name": state["locked_name"],
            "interval": state["interval"],
        }

    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    temp_file = DATA_FILE.with_suffix(DATA_FILE.suffix + ".tmp")
    temp_file.write_text(json.dumps(config, indent=2), encoding="utf-8")
    temp_file.replace(DATA_FILE)


def load_config():
    if not DATA_FILE.exists():
        return
    try:
        config = json.loads(DATA_FILE.read_text(encoding="utf-8"))
        with state_lock:
            state["thread_id"] = str(config.get("thread_id", "")).strip()
            state["locked_name"] = str(
                config.get("locked_name", "GROUP LOCKED")
            )[:80]
            state["interval"] = max(
                15, min(300, int(config.get("interval", 15)))
            )
        add_log("Configuration loaded.", "SUCCESS")
    except Exception as exc:
        add_log(f"Configuration loading failed: {safe_error(exc)}", "WARN")


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/health")
def health():
    return jsonify(status="ok", application="Group Locker")


@app.post("/api/login")
def api_login():
    global client

    body = request.get_json(silent=True) or {}
    sessionid = str(body.get("sessionid", "")).strip()

    if not sessionid:
        return jsonify(ok=False, error="Please enter your Instagram session ID."), 400
    if len(sessionid) > 8192:
        return jsonify(ok=False, error="Invalid session ID length."), 400

    # Stop the monitor before replacing an authenticated client.
    stop_event.set()
    with worker_lock:
        pass

    candidate = None
    try:
        add_log("Attempting Instagram session authentication...")
        from instagrapi import Client

        candidate = Client()
        # This is a compatibility login path. Instagram may reject web/browser
        # session cookies for its private mobile API; no challenge is bypassed.
        authenticated = candidate.login_by_sessionid(sessionid)

        if not authenticated:
            raise RuntimeError("Instagram did not accept this session cookie.")

        username = getattr(candidate, "username", None)
        if not username:
            raise RuntimeError(
                "The library accepted the session but did not identify an account."
            )

        with client_lock:
            client = candidate
        with state_lock:
            state["account"] = username
            state["current_name"] = "—"

        stop_event.clear()
        add_log(f"Instagram connected as @{username}.", "SUCCESS")
        return jsonify(ok=True, account=username)

    except Exception as exc:
        # Do not leave an old/partially authenticated client active.
        with client_lock:
            if client is candidate:
                client = None
        with state_lock:
            state["account"] = "Not connected"
            state["running"] = False

        message = instagram_error_message(exc, sessionid)
        add_log(message, "ERROR")
        return jsonify(ok=False, error=message), 400
    finally:
        sessionid = None


@app.post("/api/logout")
def api_logout():
    global client
    stop_event.set()

    with client_lock:
        old_client = client
        client = None

    with state_lock:
        state["account"] = "Not connected"
        state["running"] = False
        state["current_name"] = "—"

    # Best-effort local cleanup; do not let logout errors break the endpoint.
    if old_client is not None:
        try:
            old_client.logout()
        except Exception:
            pass

    add_log("Instagram client disconnected.", "SUCCESS")
    return jsonify(ok=True)


@app.post("/api/config")
def api_config():
    body = request.get_json(silent=True) or {}
    try:
        interval = max(15, min(300, int(body.get("interval", 15))))
        thread_id = str(body.get("thread_id", "")).strip()
        locked_name = str(body.get("locked_name", "")).strip()

        if thread_id and not thread_id.isdigit():
            raise ValueError("Group Thread ID must contain digits only.")
        if len(thread_id) > 40:
            raise ValueError("Thread ID is too long.")
        if not locked_name:
            raise ValueError("Enter a locked group name.")
        if len(locked_name) > 80:
            raise ValueError("Group name must be 80 characters or fewer.")

        with state_lock:
            state["thread_id"] = thread_id
            state["locked_name"] = locked_name
            state["interval"] = interval

        save_config()
        add_log("Group configuration saved.", "SUCCESS")
        return jsonify(ok=True, interval=interval)

    except (ValueError, TypeError) as exc:
        return jsonify(ok=False, error=str(exc)), 400
    except OSError as exc:
        add_log(f"Configuration save failed: {safe_error(exc)}", "ERROR")
        return jsonify(ok=False, error="Could not save configuration."), 500


def worker():
    add_log("Group name monitor started.", "SUCCESS")
    try:
        while not stop_event.is_set():
            with state_lock:
                thread_id = state["thread_id"].strip()
                target_name = state["locked_name"].strip()
                interval = state["interval"]

            with client_lock:
                active_client = client

            if active_client is None:
                add_log("Instagram disconnected. Monitoring stopped.", "WARN")
                break
            if not thread_id.isdigit():
                add_log("Enter a valid numeric group Thread ID.", "ERROR")
                break
            if not target_name:
                add_log("Enter a locked group name.", "WARN")
                break

            try:
                thread = active_client.direct_thread(int(thread_id), amount=1)
                current_name = getattr(thread, "thread_title", "") or ""
                with state_lock:
                    state["current_name"] = current_name or "(untitled)"

                if current_name == target_name:
                    add_log(f"Group name is correct: {current_name}")
                else:
                    add_log("Group name differs; requesting title restoration.", "WARN")
                    active_client.direct_thread_update_title(
                        int(thread_id), target_name
                    )

                    # Verify once; do not hammer the endpoint if it fails.
                    time.sleep(1)
                    updated = active_client.direct_thread(int(thread_id), amount=1)
                    updated_name = getattr(updated, "thread_title", "") or ""
                    with state_lock:
                        state["current_name"] = updated_name or "(untitled)"

                    if updated_name == target_name:
                        add_log(f"Group name restored: {target_name}", "SUCCESS")
                    else:
                        add_log(
                            "Instagram did not confirm the group title change. "
                            "Check group permissions and account access.",
                            "WARN",
                        )

            except Exception as exc:
                message = safe_error(exc)
                add_log(f"Group monitoring error: {message}", "ERROR")
                low = message.lower()
                # Stop on authentication/challenge/rate-limit errors rather
                # than repeatedly sending requests to Instagram.
                if any(token in low for token in (
                    "467", "challenge", "checkpoint", "login_required",
                    "429", "rate limit", "feedback_required",
                )):
                    add_log("Stopping monitor because Instagram rejected or limited requests.", "WARN")
                    break

            stop_event.wait(interval)
    finally:
        with state_lock:
            state["running"] = False
        add_log("Group name monitor stopped.")


@app.post("/api/start")
def api_start():
    global worker_thread

    with client_lock:
        connected = client is not None
    if not connected:
        return jsonify(
            ok=False, error="Connect Instagram before starting the locker."
        ), 400

    with state_lock:
        if not state["thread_id"].isdigit():
            return jsonify(ok=False, error="Enter a valid numeric group Thread ID."), 400
        if not state["locked_name"]:
            return jsonify(ok=False, error="Enter a locked group name."), 400
        if state["running"]:
            return jsonify(ok=True, message="Locker is already running.")

    with worker_lock:
        if worker_thread is not None and worker_thread.is_alive():
            return jsonify(ok=False, error="The previous monitor is still stopping."), 409

        stop_event.clear()
        with state_lock:
            state["running"] = True

        worker_thread = threading.Thread(
            target=worker, daemon=True, name="InstagramGroupLocker"
        )
        worker_thread.start()

    add_log("Group Locker started.", "SUCCESS")
    return jsonify(ok=True)


@app.post("/api/stop")
def api_stop():
    stop_event.set()
    with state_lock:
        state["running"] = False
    add_log("Stop requested.", "WARN")
    return jsonify(ok=True)


@app.get("/api/state")
def api_state():
    with client_lock:
        connected = client is not None
    with state_lock:
        result = dict(state)
        result["logs"] = list(state["logs"])
        result["connected"] = connected
    return jsonify(result)


@app.errorhandler(404)
def not_found(_error):
    return jsonify(ok=False, error="Requested endpoint not found."), 404


@app.errorhandler(413)
def request_too_large(_error):
    return jsonify(ok=False, error="Request is too large."), 413


@app.errorhandler(500)
def server_error(_error):
    add_log("Internal server error. Check Render logs.", "ERROR")
    return jsonify(ok=False, error="Internal server error. Check Render logs."), 500


load_config()


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 10000)),
        debug=False,
    )
