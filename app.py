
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

# Set CONFIG_FILE to a path on a persistent Render disk if required.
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
    "logs": []
}

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("group-locker")


# --------------------------------------------------
# LOGGING
# --------------------------------------------------

def add_log(message, level="INFO"):
    entry = {
        "time": datetime.now().strftime("%H:%M:%S"),
        "level": level,
        "message": str(message)[:300]
    }

    with state_lock:
        state["logs"].append(entry)
        state["logs"] = state["logs"][-150:]

    log_function = getattr(logger, level.lower(), logger.info)
    log_function(entry["message"])


def safe_error(exc, secret=None):
    message = f"{type(exc).__name__}: {exc}"

    if secret:
        message = message.replace(secret, "[REDACTED]")

    return message[:250]


# --------------------------------------------------
# CONFIGURATION
# --------------------------------------------------

def save_config():
    with state_lock:
        config = {
            "thread_id": state["thread_id"],
            "locked_name": state["locked_name"],
            "interval": state["interval"]
        }

    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)

    temp_file = DATA_FILE.with_suffix(".tmp")

    temp_file.write_text(
        json.dumps(config, indent=2),
        encoding="utf-8"
    )

    temp_file.replace(DATA_FILE)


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
            ).strip()

            state["locked_name"] = str(
                config.get("locked_name", "GROUP LOCKED")
            )[:80]

            # FIX: interval can now be 1-300 seconds.
            state["interval"] = max(
                1,
                min(300, int(config.get("interval", 15)))
            )

        add_log("Configuration loaded.", "SUCCESS")

    except Exception as exc:
        add_log(
            f"Configuration loading failed: {safe_error(exc)}",
            "WARN"
        )


def update_config(body):
    thread_id = str(
        body.get("thread_id", state["thread_id"])
    ).strip()

    locked_name = str(
        body.get("locked_name", state["locked_name"])
    ).strip()

    raw_interval = body.get("interval", state["interval"])

    if thread_id and not thread_id.isdigit():
        raise ValueError("Group Thread ID must contain digits only.")

    if len(thread_id) > 40:
        raise ValueError("Thread ID is too long.")

    if not locked_name:
        raise ValueError("Enter a locked group name.")

    if len(locked_name) > 80:
        raise ValueError("Group name must be 80 characters or fewer.")

    interval = int(raw_interval)

    if not 1 <= interval <= 300:
        raise ValueError("Interval must be between 1 and 300 seconds.")

    with state_lock:
        state["thread_id"] = thread_id
        state["locked_name"] = locked_name
        state["interval"] = interval

    save_config()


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

    add_log("Attempting Instagram authentication...")

    candidate = None

    try:
        from instagrapi import Client

        candidate = Client()

        authenticated = candidate.login_by_sessionid(sessionid)

        if not authenticated:
            raise RuntimeError("Instagram rejected this session.")

        username = getattr(candidate, "username", None)

        if not username:
            raise RuntimeError("Instagram username was not returned.")

        # Replace client only after successful authentication.
        stop_event.set()

        with client_lock:
            client = candidate

        with state_lock:
            state["account"] = username
            state["current_name"] = "—"

        stop_event.clear()

        add_log(
            f"Instagram connected as @{username}.",
            "SUCCESS"
        )

        return jsonify(
            ok=True,
            account=username
        )

    except Exception as exc:
        error = safe_error(exc, sessionid)

        if "467" in error:
            error = (
                "Instagram rejected the session (HTTP 467). "
                "Complete any security verification through Instagram "
                "and use a valid session."
            )

        add_log(error, "ERROR")

        return jsonify(
            ok=False,
            error=error
        ), 400

    finally:
        sessionid = None


# --------------------------------------------------
# LOGOUT
# --------------------------------------------------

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

    if old_client:
        try:
            old_client.logout()
        except Exception:
            pass

    add_log("Instagram disconnected.", "SUCCESS")

    return jsonify(ok=True)


# --------------------------------------------------
# SAVE GROUP CONFIGURATION
# --------------------------------------------------

@app.post("/api/config")
def api_config():
    body = request.get_json(silent=True) or {}

    try:
        update_config(body)

        add_log("Group configuration saved.", "SUCCESS")

        return jsonify(
            ok=True,
            thread_id=state["thread_id"],
            locked_name=state["locked_name"],
            interval=state["interval"]
        )

    except (ValueError, TypeError) as exc:
        return jsonify(
            ok=False,
            error=str(exc)
        ), 400

    except OSError as exc:
        add_log(safe_error(exc), "ERROR")

        return jsonify(
            ok=False,
            error="Could not save configuration."
        ), 500


# --------------------------------------------------
# GROUP MONITOR
# --------------------------------------------------

def worker():
    global worker_thread

    add_log("Group Locker monitor started.", "SUCCESS")

    try:
        while not stop_event.is_set():

            with state_lock:
                thread_id = state["thread_id"]
                target_name = state["locked_name"]
                interval = state["interval"]

            with client_lock:
                active_client = client

            if active_client is None:
                add_log(
                    "Instagram disconnected. Monitor stopped.",
                    "WARN"
                )
                break

            if not thread_id.isdigit():
                add_log("Invalid Group Thread ID.", "ERROR")
                break

            try:
                # Fetch group information.
                thread = active_client.direct_thread(
                    int(thread_id),
                    amount=1
                )

                current_name = (
                    getattr(thread, "thread_title", "") or ""
                )

                with state_lock:
                    state["current_name"] = current_name or "(untitled)"

                if current_name == target_name:

                    add_log(
                        f"Group name is correct: {current_name}"
                    )

                else:

                    add_log(
                        "Group name differs. Checking restoration.",
                        "WARN"
                    )

                    # Request title update.
                    active_client.direct_thread_update_title(
                        int(thread_id),
                        target_name
                    )

                    if stop_event.wait(1):
                        break

                    # Verify update.
                    updated = active_client.direct_thread(
                        int(thread_id),
                        amount=1
                    )

                    updated_name = (
                        getattr(updated, "thread_title", "") or ""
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
                            "Instagram did not confirm the group name change.",
                            "WARN"
                        )

            except Exception as exc:

                error = safe_error(exc)

                add_log(
                    f"Group monitoring error: {error}",
                    "ERROR"
                )

                low = error.lower()

                if any(word in low for word in (
                    "467",
                    "challenge",
                    "checkpoint",
                    "login_required",
                    "429",
                    "rate limit",
                    "feedback_required"
                )):
                    add_log(
                        "Monitor stopped because Instagram rejected or limited requests.",
                        "WARN"
                    )
                    break

            # FIX: Wait uses the currently configured interval.
            if stop_event.wait(interval):
                break

    finally:

        with state_lock:
            state["running"] = False

        add_log("Group Locker monitor stopped.", "WARN")


# --------------------------------------------------
# START LOCKER
# --------------------------------------------------

@app.post("/api/start")
def api_start():
    global worker_thread

    body = request.get_json(silent=True) or {}

    # Also accept configuration sent directly by the frontend.
    if body:
        try:
            update_config(body)
        except (ValueError, TypeError, OSError) as exc:
            return jsonify(
                ok=False,
                error=str(exc)
            ), 400

    with client_lock:
        connected = client is not None

    if not connected:
        return jsonify(
            ok=False,
            error="Connect Instagram before starting."
        ), 400

    with state_lock:
        if not state["thread_id"].isdigit():
            return jsonify(
                ok=False,
                error="Enter a valid Group Thread ID."
            ), 400

        if not state["locked_name"]:
            return jsonify(
                ok=False,
                error="Enter a locked group name."
            ), 400

        if state["running"]:
            return jsonify(
                ok=True,
                message="Locker is already running."
            )

    with worker_lock:

        if worker_thread and worker_thread.is_alive():
            return jsonify(
                ok=False,
                error="Previous monitor is still stopping. Try again shortly."
            ), 409

        stop_event.clear()

        with state_lock:
            state["running"] = True

        worker_thread = threading.Thread(
            target=worker,
            daemon=True,
            name="InstagramGroupLocker"
        )

        worker_thread.start()

    add_log("Group Locker started.", "SUCCESS")

    return jsonify(
        ok=True,
        message="Group Locker started."
    )


# --------------------------------------------------
# STOP LOCKER
# --------------------------------------------------

@app.post("/api/stop")
def api_stop():
    stop_event.set()

    add_log("Stop requested.", "WARN")

    return jsonify(
        ok=True,
        message="Stop requested."
    )


# --------------------------------------------------
# DASHBOARD STATE
# --------------------------------------------------

@app.get("/api/state")
def api_state():

    with client_lock:
        connected = client is not None

    with state_lock:
        result = dict(state)
        result["logs"] = list(state["logs"])
        result["connected"] = connected

    return jsonify(result)


# --------------------------------------------------
# PAGES
# --------------------------------------------------

@app.get("/")
def index():
    return render_template("index.html")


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
    logger.exception("Internal server error")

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
