import os
import json
import time
import threading
from pathlib import Path
from datetime import datetime

from flask import Flask, render_template, request, jsonify

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024

# --------------------------------------------------
# CONFIGURATION
# --------------------------------------------------

DATA_FILE = Path(os.environ.get("CONFIG_FILE", "config.json"))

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


# --------------------------------------------------
# LOGGING
# --------------------------------------------------

def add_log(message, level="INFO"):
    with state_lock:
        state["logs"].append({
            "time": datetime.now().strftime("%H:%M:%S"),
            "level": level,
            "message": str(message)[:300]
        })

        state["logs"] = state["logs"][-150:]


def safe_error(exc, secret=None):
    message = f"{type(exc).__name__}: {str(exc)}"

    if secret:
        message = message.replace(secret, "[REDACTED]")

    return message[:250]


# --------------------------------------------------
# CONFIGURATION STORAGE
# --------------------------------------------------

def save_config():
    with state_lock:
        config = {
            "thread_id": state["thread_id"],
            "locked_name": state["locked_name"],
            "interval": state["interval"]
        }

    DATA_FILE.write_text(
        json.dumps(config, indent=2),
        encoding="utf-8"
    )


def load_config():
    if not DATA_FILE.exists():
        return

    try:
        config = json.loads(
            DATA_FILE.read_text(encoding="utf-8")
        )

        with state_lock:
            state["thread_id"] = str(
                config.get("thread_id", "")
            )

            state["locked_name"] = str(
                config.get("locked_name", "GROUP LOCKED")
            )

            state["interval"] = max(
                5, min(300, int(config.get("interval", 5)))
            )

        add_log("Configuration loaded.", "SUCCESS")

    except Exception as exc:
        add_log(
            f"Configuration loading failed: {safe_error(exc)}",
            "WARN"
        )


# --------------------------------------------------
# INSTAGRAM LOGIN
# --------------------------------------------------

@app.post("/api/login")
def api_login():
    global client

    body = request.get_json(silent=True) or {}

    sessionid = str(
        body.get("sessionid", "")
    ).strip()

    if not sessionid:
        return jsonify(
            ok=False,
            error="Please enter your Instagram session ID."
        ), 400

    if len(sessionid) > 8192:
        return jsonify(
            ok=False,
            error="Invalid session ID length."
        ), 400

    candidate = None

    try:
        add_log("Connecting to Instagram...")

        from instagrapi import Client

        candidate = Client()

        # Authenticate using the supplied session cookie.
        authenticated = candidate.login_by_sessionid(sessionid)

        if not authenticated:
            raise RuntimeError(
                "Instagram did not accept this session ID."
            )

        username = candidate.username

        if not username:
            raise RuntimeError(
                "Login returned no Instagram username."
            )

        # Replace the active client only after successful login.
        with client_lock:
            client = candidate

        with state_lock:
            state["account"] = username

        add_log(
            f"Instagram connected successfully: @{username}",
            "SUCCESS"
        )

        return jsonify(
            ok=True,
            account=username
        )

    except Exception as exc:
        error = safe_error(exc, sessionid)

        add_log(
            f"Instagram login failed: {error}",
            "ERROR"
        )

        return jsonify(
            ok=False,
            error=f"Login failed: {error}"
        ), 400

    finally:
        # Never persist the session ID.
        sessionid = None


# --------------------------------------------------
# INSTAGRAM LOGOUT
# --------------------------------------------------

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

    add_log(
        "Instagram client disconnected.",
        "SUCCESS"
    )

    return jsonify(ok=True)


# --------------------------------------------------
# SAVE GROUP CONFIGURATION
# --------------------------------------------------

@app.post("/api/config")
def api_config():
    body = request.get_json(silent=True) or {}

    try:
        interval = int(body.get("interval", 5))
        interval = max(5, min(300, interval))

        thread_id = str(
            body.get("thread_id", "")
        ).strip()

        locked_name = str(
            body.get("locked_name", "")
        ).strip()

        if len(thread_id) > 40:
            raise ValueError("Thread ID is too long.")

        if len(locked_name) > 80:
            raise ValueError("Group name is too long.")

        with state_lock:
            state["thread_id"] = thread_id
            state["locked_name"] = locked_name
            state["interval"] = interval

        save_config()

        add_log("Group configuration saved.", "SUCCESS")

        return jsonify(ok=True)

    except (ValueError, TypeError) as exc:
        return jsonify(
            ok=False,
            error=str(exc)
        ), 400

    except OSError as exc:
        add_log(
            f"Configuration save failed: {safe_error(exc)}",
            "ERROR"
        )

        return jsonify(
            ok=False,
            error="Could not save configuration."
        ), 500


# --------------------------------------------------
# GROUP NAME MONITOR
# --------------------------------------------------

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
                add_log(
                    "Instagram disconnected. Monitoring stopped.",
                    "WARN"
                )
                break

            if not thread_id.isdigit():
                add_log(
                    "Invalid group Thread ID.",
                    "ERROR"
                )
                break

            if not target_name:
                add_log(
                    "Please configure the locked group name.",
                    "WARN"
                )
                break

            try:
                # Retrieve the Instagram group.
                thread = active_client.direct_thread(
                    int(thread_id),
                    amount=1
                )

                current_name = (
                    getattr(thread, "thread_title", "") or ""
                )

                with state_lock:
                    state["current_name"] = (
                        current_name or "(untitled)"
                    )

                if current_name == target_name:
                    add_log(
                        f"Group name is correct: {current_name}"
                    )

                else:
                    add_log(
                        f"Group name changed. Attempting restoration.",
                        "WARN"
                    )

                    # Request group title restoration.
                    active_client.direct_thread_update_title(
                        int(thread_id),
                        target_name
                    )

                    # Verify the updated title.
                    time.sleep(1)

                    updated_thread = active_client.direct_thread(
                        int(thread_id),
                        amount=1
                    )

                    updated_name = (
                        getattr(updated_thread, "thread_title", "")
                        or ""
                    )

                    with state_lock:
                        state["current_name"] = (
                            updated_name or "(untitled)"
                        )

                    if updated_name == target_name:
                        add_log(
                            f"Group name restored: {target_name}",
                            "SUCCESS"
                        )
                    else:
                        add_log(
                            "Instagram did not confirm the new group name. "
                            "Check account permissions.",
                            "WARN"
                        )

            except Exception as exc:
                add_log(
                    f"Group monitoring error: {safe_error(exc)}",
                    "ERROR"
                )

            # Wait until next check or stop request.
            stop_event.wait(interval)

    finally:
        with state_lock:
            state["running"] = False

        add_log("Group name monitor stopped.")


# --------------------------------------------------
# START GROUP LOCKER
# --------------------------------------------------

@app.post("/api/start")
def api_start():
    global worker_thread

    with client_lock:
        connected = client is not None

    if not connected:
        return jsonify(
            ok=False,
            error="Connect Instagram before starting the locker."
        ), 400

    with state_lock:

        if not state["thread_id"].isdigit():
            return jsonify(
                ok=False,
                error="Enter a valid numeric group Thread ID."
            ), 400

        if not state["locked_name"]:
            return jsonify(
                ok=False,
                error="Enter a locked group name."
            ), 400

        if state["running"]:
            return jsonify(ok=True)

        state["running"] = True

    stop_event.clear()

    worker_thread = threading.Thread(
        target=worker,
        daemon=True,
        name="InstagramGroupLocker"
    )

    worker_thread.start()

    add_log("Group Locker started.", "SUCCESS")

    return jsonify(ok=True)


# --------------------------------------------------
# STOP GROUP LOCKER
# --------------------------------------------------

@app.post("/api/stop")
def api_stop():
    stop_event.set()

    with state_lock:
        state["running"] = False

    add_log("Stop requested.", "WARN")

    return jsonify(ok=True)


# --------------------------------------------------
# DASHBOARD STATE
# --------------------------------------------------

@app.get("/api/state")
def api_state():
    with client_lock:
        connected = client is not None

    with state_lock:
        result = dict(state)
        result["connected"] = connected

    return jsonify(result)


# --------------------------------------------------
# HOME PAGE
# --------------------------------------------------

@app.get("/")
def index():
    return render_template("index.html")


# --------------------------------------------------
# HEALTH CHECK
# --------------------------------------------------

@app.get("/health")
def health():
    return jsonify(
        status="ok",
        application="Group Locker"
    )


# --------------------------------------------------
# ERROR HANDLERS
# --------------------------------------------------

@app.errorhandler(404)
def not_found(error):
    return jsonify(
        ok=False,
        error="Requested endpoint not found."
    ), 404


@app.errorhandler(413)
def request_too_large(error):
    return jsonify(
        ok=False,
        error="Request is too large."
    ), 413


@app.errorhandler(500)
def server_error(error):
    add_log("Internal server error.", "ERROR")

    return jsonify(
        ok=False,
        error="Internal server error. Check Render logs."
    ), 500


# --------------------------------------------------
# INITIALIZE
# --------------------------------------------------

load_config()


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 10000)),
        debug=False
    )
