import json
import logging
import os
import threading
import time
from datetime import datetime
from pathlib import Path

from flask import Flask, jsonify, render_template, request

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024

# Render persistent disk configuration
DATA_DIR = Path(os.environ.get("DATA_DIR", "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)

DATA_FILE = Path(
    os.environ.get("CONFIG_FILE", str(DATA_DIR / "config.json"))
)
MESSAGES_FILE = Path(
    os.environ.get("MESSAGES_FILE", str(DATA_DIR / "messages.txt"))
)

state_lock = threading.RLock()
client_lock = threading.RLock()
worker_lock = threading.Lock()

client = None
worker_thread = None
stop_event = threading.Event()

messages = []

state = {
    "thread_id": "",
    "locked_name": "GROUP LOCKED",
    "interval": 15,
    "message_interval": 30,
    "current_name": "—",
    "running": False,
    "account": "Not connected",
    "messages_count": 0,
    "message_index": 0,
    "logs": [],
}

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("group-locker")


# -----------------------------
# LIVE LOGS
# -----------------------------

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
    message = f"{type(exc).__name__}: {exc}"

    if secret:
        message = message.replace(secret, "[REDACTED]")

    return message[:250]


# -----------------------------
# MESSAGE FILE
# -----------------------------

def parse_messages(raw_text):
    lines = [
        line.strip()
        for line in raw_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    ]

    result = [line for line in lines if line]

    if not result:
        raise ValueError("messages.txt has no non-empty messages.")

    if len(result) > 200:
        raise ValueError("Maximum 200 messages are allowed.")

    if any(len(line) > 1000 for line in result):
        raise ValueError("Each message must be 1,000 characters or fewer.")

    return result


def load_messages():
    global messages

    if not MESSAGES_FILE.exists():
        messages = []
    else:
        try:
            messages = parse_messages(
                MESSAGES_FILE.read_text(encoding="utf-8")
            )
        except Exception as exc:
            messages = []
            add_log(
                f"Could not load messages.txt: {safe_error(exc)}",
                "WARN"
            )

    with state_lock:
        state["messages_count"] = len(messages)


# -----------------------------
# CONFIGURATION
# -----------------------------

def save_config():
    with state_lock:
        config = {
            "thread_id": state["thread_id"],
            "locked_name": state["locked_name"],
            "interval": state["interval"],
            "message_interval": state["message_interval"],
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

            state["interval"] = max(
                5, min(300, int(config.get("interval", 15)))
            )

            state["message_interval"] = max(
                10, min(60, int(config.get("message_interval", 30)))
            )

        add_log("Configuration loaded.", "SUCCESS")

    except Exception as exc:
        add_log(
            f"Configuration loading failed: {safe_error(exc)}",
            "WARN"
        )


def update_config(body):
    with state_lock:
        old_thread = state["thread_id"]
        old_name = state["locked_name"]
        old_interval = state["interval"]
        old_message_interval = state["message_interval"]

    thread_id = str(
        body.get("thread_id", old_thread)
    ).strip()

    locked_name = str(
        body.get("locked_name", old_name)
    ).strip()

    interval = int(
        body.get("interval", old_interval)
    )

    message_interval = int(
        body.get("message_interval", old_message_interval)
    )

    if thread_id and not thread_id.isdigit():
        raise ValueError("Group Thread ID must contain digits only.")

    if len(thread_id) > 40:
        raise ValueError("Thread ID is too long.")

    if not locked_name:
        raise ValueError("Enter a locked group name.")

    if len(locked_name) > 80:
        raise ValueError("Group name must be 80 characters or fewer.")

    if not 5 <= interval <= 300:
        raise ValueError(
            "Name Changer interval must be between 5 and 300 seconds."
        )

    if not 10 <= message_interval <= 60:
        raise ValueError(
            "Message interval must be between 10 and 60 seconds."
        )

    with state_lock:
        state["thread_id"] = thread_id
        state["locked_name"] = locked_name
        state["interval"] = interval
        state["message_interval"] = message_interval

    save_config()


# -----------------------------
# INSTAGRAM LOGIN
# -----------------------------

@app.post("/api/login")
def api_login():
    global client

    body = request.get_json(silent=True) or {}
    sessionid = str(body.get("sessionid", "")).strip()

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

    try:
        from instagrapi import Client

        candidate = Client()
        authenticated = candidate.login_by_sessionid(sessionid)

        if not authenticated:
            raise RuntimeError("Instagram rejected this session.")

        username = getattr(candidate, "username", None)

        if not username:
            raise RuntimeError("Instagram username was not returned.")

        # Stop the previous worker before replacing the client.
        stop_event.set()

        with client_lock:
            old_client = client
            client = candidate

        with state_lock:
            state["account"] = username
            state["current_name"] = "—"

        if old_client:
            try:
                old_client.logout()
            except Exception:
                pass

        add_log(
            f"Instagram connected as @{username}.",
            "SUCCESS"
        )

        return jsonify(ok=True, account=username)

    except Exception as exc:
        error = safe_error(exc, sessionid)

        if "467" in error:
            error = (
                "Instagram rejected the session (HTTP 467). "
                "Complete any security verification and try again."
            )

        add_log(error, "ERROR")

        return jsonify(ok=False, error=error), 400

    finally:
        sessionid = None


# -----------------------------
# LOGOUT
# -----------------------------

@app.post("/api/logout")
def api_logout():
    global client

    stop_event.set()

    with client_lock:
        old_client = client
        client = None

    with state_lock:
        state["account"] = "Not connected"
        state["current_name"] = "—"

    if old_client:
        try:
            old_client.logout()
        except Exception:
            pass

    add_log(
        "Instagram disconnected. Worker is stopping.",
        "WARN"
    )

    return jsonify(ok=True)


# -----------------------------
# SAVE CONFIG API
# -----------------------------

@app.post("/api/config")
def api_config():
    body = request.get_json(silent=True) or {}

    try:
        update_config(body)

        add_log("Configuration saved.", "SUCCESS")

        with state_lock:
            return jsonify(
                ok=True,
                thread_id=state["thread_id"],
                locked_name=state["locked_name"],
                interval=state["interval"],
                message_interval=state["message_interval"],
            )

    except (ValueError, TypeError) as exc:
        return jsonify(ok=False, error=str(exc)), 400

    except OSError as exc:
        add_log(safe_error(exc), "ERROR")
        return jsonify(
            ok=False,
            error="Could not save configuration."
        ), 500


# -----------------------------
# UPLOAD MESSAGES.TXT
# -----------------------------

@app.route("/api/messages", methods=["GET", "POST"])
def api_messages():
    global messages

    if request.method == "GET":
        with state_lock:
            return jsonify(
                ok=True,
                count=len(messages),
                messages=list(messages)
            )

    with state_lock:
        if state["running"]:
            return jsonify(
                ok=False,
                error="Stop the locker before replacing messages.txt."
            ), 409

    uploaded = request.files.get("file")

    if not uploaded or not uploaded.filename:
        return jsonify(
            ok=False,
            error="Choose a messages.txt file first."
        ), 400

    if not uploaded.filename.lower().endswith(".txt"):
        return jsonify(
            ok=False,
            error="Please upload a .txt file."
        ), 400

    try:
        raw = uploaded.read()

        if len(raw) > 48 * 1024:
            raise ValueError("messages.txt must be 48 KB or smaller.")

        parsed = parse_messages(
            raw.decode("utf-8-sig")
        )

        MESSAGES_FILE.parent.mkdir(
            parents=True,
            exist_ok=True
        )

        temp_file = MESSAGES_FILE.with_suffix(".tmp")

        temp_file.write_text(
            "\n".join(parsed) + "\n",
            encoding="utf-8"
        )

        temp_file.replace(MESSAGES_FILE)

        messages = parsed

        with state_lock:
            state["messages_count"] = len(messages)
            state["message_index"] = 0

        add_log(
            f"Loaded {len(parsed)} messages from messages.txt.",
            "SUCCESS"
        )

        return jsonify(
            ok=True,
            count=len(parsed),
            messages=parsed
        )

    except UnicodeDecodeError:
        return jsonify(
            ok=False,
            error="The file must be saved as UTF-8 text."
        ), 400

    except (ValueError, OSError) as exc:
        return jsonify(ok=False, error=str(exc)), 400


# -----------------------------
# RATE-LIMIT ERROR DETECTION
# -----------------------------

def instagram_rate_limit_error(error_text):
    low = error_text.lower()

    return any(term in low for term in (
        "429",
        "rate limit",
        "feedback_required",
        "challenge",
        "checkpoint",
        "login_required",
        "please wait"
    ))


# -----------------------------
# COMBINED WORKER
# -----------------------------

def worker():
    add_log(
        "Combined Group Locker worker started.",
        "SUCCESS"
    )

    message_pos = 0
    next_name_check = 0.0
    next_message_send = 0.0

    message_sending_enabled = bool(messages)

    try:
        while not stop_event.is_set():

            with state_lock:
                thread_id = state["thread_id"]
                target_name = state["locked_name"]
                name_interval = state["interval"]
                message_interval = state["message_interval"]

            with client_lock:
                active_client = client

            if active_client is None:
                add_log(
                    "Instagram disconnected. Worker stopping.",
                    "WARN"
                )
                break

            if not thread_id.isdigit():
                add_log(
                    "Invalid Group Thread ID. Worker stopping.",
                    "ERROR"
                )
                break

            now = time.monotonic()

            # -------------------------
            # NAME CHANGER
            # -------------------------

            if now >= next_name_check:
                try:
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

                    if current_name != target_name:
                        add_log(
                            "Group name differs. Restoring locked name.",
                            "WARN"
                        )

                        active_client.direct_thread_update_title(
                            int(thread_id),
                            target_name
                        )

                        if stop_event.wait(1):
                            break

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

                    else:
                        add_log(
                            f"Group name is correct: {current_name}"
                        )

                except Exception as exc:
                    error = safe_error(exc)

                    add_log(
                        f"Name Changer error: {error}",
                        "ERROR"
                    )

                    if instagram_rate_limit_error(error):
                        add_log(
                            "Instagram security/rate-limit response detected. "
                            "All automation stopped.",
                            "WARN"
                        )
                        break

                next_name_check = (
                    time.monotonic() + name_interval
                )

            if stop_event.is_set():
                break

            # -------------------------
            # MESSAGE SENDER LOOP
            # -------------------------

            if (
                message_sending_enabled
                and messages
                and time.monotonic() >= next_message_send
            ):
                current_message = messages[message_pos]

                try:
                    active_client.direct_send(
                        current_message,
                        thread_ids=[int(thread_id)]
                    )

                    add_log(
                        f"Message sent ({message_pos + 1}/{len(messages)}): "
                        f"{current_message[:90]}",
                        "SUCCESS"
                    )

                    message_pos += 1

                    # Restart at the first message after the last line.
                    if message_pos >= len(messages):
                        message_pos = 0

                        add_log(
                            "Reached the last line. "
                            "Restarting messages.txt from line 1.",
                            "INFO"
                        )

                    with state_lock:
                        state["message_index"] = message_pos

                    next_message_send = (
                        time.monotonic() + message_interval
                    )

                except Exception as exc:
                    error = safe_error(exc)

                    add_log(
                        f"Message Sender error: {error}. "
                        "Message loop paused.",
                        "ERROR"
                    )

                    # Do not repeatedly retry a failed send.
                    message_sending_enabled = False

                    if instagram_rate_limit_error(error):
                        add_log(
                            "Instagram security/rate-limit response detected. "
                            "All automation stopped.",
                            "WARN"
                        )
                        break

            elif not messages:
                message_sending_enabled = False

            # Wait briefly so STOP is responsive.
            deadlines = [next_name_check]

            if message_sending_enabled:
                deadlines.append(next_message_send)

            wait_for = max(
                0.2,
                min(
                    1.0,
                    min(deadlines) - time.monotonic()
                )
            )

            if stop_event.wait(wait_for):
                break

    finally:
        with state_lock:
            state["running"] = False

        add_log(
            "Combined Group Locker worker stopped.",
            "WARN"
        )


# -----------------------------
# START
# -----------------------------

@app.post("/api/start")
def api_start():
    global worker_thread

    body = request.get_json(silent=True) or {}

    if body:
        try:
            update_config(body)
        except (ValueError, TypeError, OSError) as exc:
            return jsonify(ok=False, error=str(exc)), 400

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

        if not messages:
            add_log(
                "No messages.txt uploaded. "
                "Name Changer will run without Message Sender.",
                "WARN"
            )

    with worker_lock:
        if worker_thread and worker_thread.is_alive():
            return jsonify(
                ok=False,
                error="Previous worker is still stopping. Try again shortly."
            ), 409

        stop_event.clear()

        with state_lock:
            state["running"] = True
            state["message_index"] = 0

        worker_thread = threading.Thread(
            target=worker,
            daemon=True,
            name="InstagramGroupLocker"
        )

        worker_thread.start()

    add_log(
        "Group Locker started: Name Changer + Message Sender "
        "(if messages.txt is loaded).",
        "SUCCESS"
    )

    return jsonify(
        ok=True,
        message="Group Locker started."
    )


# -----------------------------
# STOP
# -----------------------------

@app.post("/api/stop")
def api_stop():
    stop_event.set()

    add_log(
        "STOP requested. Both Name Changer and Message Sender are stopping.",
        "WARN"
    )

    return jsonify(
        ok=True,
        message="Stop requested."
    )


# -----------------------------
# DASHBOARD STATE
# -----------------------------

@app.get("/api/state")
def api_state():
    with client_lock:
        connected = client is not None

    with state_lock:
        result = dict(state)
        result["logs"] = list(state["logs"])
        result["connected"] = connected
        result["messages_loaded"] = len(messages) > 0

    return jsonify(result)


# -----------------------------
# ROUTES
# -----------------------------

@app.get("/")
def index():
    return render_template("index.html")


@app.get("/health")
def health():
    return jsonify(
        status="ok",
        application="Group Locker"
    )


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


# Load saved settings and message file on startup.
load_config()
load_messages()


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 10000)),
        debug=False
    )
