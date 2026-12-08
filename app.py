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

DATA_DIR = Path(os.environ.get("DATA_DIR", "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)

DATA_FILE = Path(os.environ.get("CONFIG_FILE", str(DATA_DIR / "config.json")))
MESSAGES_FILE = Path(os.environ.get("MESSAGES_FILE", str(DATA_DIR / "messages.txt")))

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


def is_security_or_limit_error(message):
    message = message.lower()
    return any(term in message for term in (
        "429", "rate limit", "feedback_required",
        "challenge", "checkpoint", "login_required",
        "please wait", "feedback required"
    ))


def parse_messages(raw_text):
    lines = raw_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    result = [line.strip() for line in lines if line.strip()]

    if not result:
        raise ValueError("The TXT file contains no messages.")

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
            raw = MESSAGES_FILE.read_text(encoding="utf-8-sig")
            messages = parse_messages(raw)
        except Exception as exc:
            messages = []
            add_log(f"Could not load messages file: {safe_error(exc)}", "WARN")

    with state_lock:
        state["messages_count"] = len(messages)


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
            state["interval"] = max(5, min(300, int(config.get("interval", 15))))
            state["message_interval"] = max(
                10, min(60, int(config.get("message_interval", 30)))
            )
        add_log("Configuration loaded.", "SUCCESS")
    except Exception as exc:
        add_log(f"Configuration loading failed: {safe_error(exc)}", "WARN")


def update_config(body):
    with state_lock:
        old = dict(state)

    thread_id = str(body.get("thread_id", old["thread_id"])).strip()
    locked_name = str(body.get("locked_name", old["locked_name"])).strip()
    interval = int(body.get("interval", old["interval"]))
    message_interval = int(
        body.get("message_interval", old["message_interval"])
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
        raise ValueError("Name interval must be 5–300 seconds.")
    if not 10 <= message_interval <= 60:
        raise ValueError("Message interval must be 10–60 seconds.")

    with state_lock:
        state["thread_id"] = thread_id
        state["locked_name"] = locked_name
        state["interval"] = interval
        state["message_interval"] = message_interval

    save_config()


@app.post("/api/login")
def api_login():
    global client

    body = request.get_json(silent=True) or {}
    sessionid = str(body.get("sessionid", "")).strip()

    if not sessionid:
        return jsonify(ok=False, error="Enter your Instagram session ID."), 400

    if len(sessionid) > 8192:
        return jsonify(ok=False, error="Invalid session ID length."), 400

    try:
        from instagrapi import Client

        add_log("Attempting Instagram authentication...")
        candidate = Client()
        authenticated = candidate.login_by_sessionid(sessionid)

        if not authenticated or not getattr(candidate, "username", None):
            raise RuntimeError("Instagram did not accept this session.")

        stop_event.set()

        with client_lock:
            old_client = client
            client = candidate

        if old_client:
            try:
                old_client.logout()
            except Exception:
                pass

        with state_lock:
            state["account"] = candidate.username
            state["running"] = False

        add_log(f"Connected as @{candidate.username}.", "SUCCESS")
        return jsonify(ok=True, message="Instagram connected.", account=candidate.username)

    except Exception as exc:
        error = safe_error(exc, sessionid)
        add_log(f"Instagram login error: {error}", "ERROR")
        return jsonify(ok=False, error=error), 400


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

    if old_client:
        try:
            old_client.logout()
        except Exception:
            pass

    add_log("Instagram disconnected.", "WARN")
    return jsonify(ok=True, message="Disconnected.")


@app.post("/api/config")
def api_config():
    body = request.get_json(silent=True) or {}
    try:
        update_config(body)
        add_log("Configuration saved.", "SUCCESS")
        return jsonify(ok=True, message="Configuration saved.")
    except (ValueError, TypeError) as exc:
        return jsonify(ok=False, error=str(exc)), 400
    except OSError as exc:
        add_log(safe_error(exc), "ERROR")
        return jsonify(ok=False, error="Could not save configuration."), 500


@app.route("/api/messages", methods=["GET", "POST"])
def api_messages():
    global messages

    if request.method == "GET":
        with state_lock:
            current = list(messages)
        return jsonify(ok=True, count=len(current), messages=current)

    with state_lock:
        if state["running"]:
            return jsonify(
                ok=False,
                error="Press STOP before uploading a new messages file."
            ), 409

    uploaded = request.files.get("file")

    if uploaded is None or not uploaded.filename:
        return jsonify(ok=False, error="Choose a TXT file first."), 400

    if not uploaded.filename.lower().endswith(".txt"):
        return jsonify(ok=False, error="Only .txt files are accepted."), 400

    try:
        raw = uploaded.read()

        if not raw:
            raise ValueError("The selected file is empty.")

        if len(raw) > 48 * 1024:
            raise ValueError("File must be 48 KB or smaller.")

        parsed = parse_messages(raw.decode("utf-8-sig"))

        MESSAGES_FILE.parent.mkdir(parents=True, exist_ok=True)
        temp_file = MESSAGES_FILE.with_suffix(".tmp")
        temp_file.write_text("\n".join(parsed) + "\n", encoding="utf-8")
        temp_file.replace(MESSAGES_FILE)

        with state_lock:
            messages = parsed
            state["messages_count"] = len(parsed)
            state["message_index"] = 0

        add_log(f"Uploaded and loaded {len(parsed)} messages.", "SUCCESS")

        return jsonify(
            ok=True,
            message=f"Successfully loaded {len(parsed)} messages.",
            count=len(parsed),
            messages=parsed,
        )

    except UnicodeDecodeError:
        return jsonify(ok=False, error="Save the TXT file using UTF-8 encoding."), 400
    except (ValueError, OSError) as exc:
        add_log(f"Message upload failed: {safe_error(exc)}", "ERROR")
        return jsonify(ok=False, error=str(exc)), 400


def worker():
    add_log("Combined automation started.", "SUCCESS")

    message_pos = 0
    next_name_check = 0.0
    next_message_send = 0.0

    try:
        while not stop_event.is_set():
            with state_lock:
                thread_id = state["thread_id"]
                target_name = state["locked_name"]
                name_interval = state["interval"]
                message_interval = state["message_interval"]
                active_messages = list(messages)

            with client_lock:
                active_client = client

            if active_client is None:
                add_log("Instagram disconnected. Stopping automation.", "WARN")
                break

            if not thread_id.isdigit():
                add_log("Invalid Group Thread ID. Stopping automation.", "ERROR")
                break

            now = time.monotonic()

            # Preserve the locked group name.
            if now >= next_name_check:
                try:
                    thread = active_client.direct_thread(int(thread_id), amount=1)
                    current_name = getattr(thread, "thread_title", "") or ""

                    with state_lock:
                        state["current_name"] = current_name or "(untitled)"

                    if current_name != target_name:
                        add_log("Group name changed. Restoring locked name.", "WARN")
                        active_client.direct_thread_update_title(
                            int(thread_id), target_name
                        )

                        if stop_event.wait(1):
                            break

                        updated = active_client.direct_thread(
                            int(thread_id), amount=1
                        )
                        updated_name = getattr(updated, "thread_title", "") or ""

                        with state_lock:
                            state["current_name"] = updated_name or "(untitled)"

                        if updated_name == target_name:
                            add_log("Locked group name restored.", "SUCCESS")
                        else:
                            add_log("Instagram did not confirm the group name update.", "WARN")

                except Exception as exc:
                    error = safe_error(exc)
                    add_log(f"Name Changer error: {error}", "ERROR")
                    if is_security_or_limit_error(error):
                        add_log("Instagram security/rate-limit response. Automation stopped.", "WARN")
                        break

                next_name_check = time.monotonic() + name_interval

            if stop_event.is_set():
                break

            # Send one message at a time, in file order.
            if active_messages and time.monotonic() >= next_message_send:
                if message_pos >= len(active_messages):
                    message_pos = 0

                current_message = active_messages[message_pos]

                try:
                    active_client.direct_send(
                        current_message,
                        thread_ids=[int(thread_id)]
                    )

                    add_log(
                        f"Message {message_pos + 1}/{len(active_messages)} sent.",
                        "SUCCESS"
                    )

                    message_pos = (message_pos + 1) % len(active_messages)

                    with state_lock:
                        state["message_index"] = message_pos

                    next_message_send = time.monotonic() + message_interval

                except Exception as exc:
                    error = safe_error(exc)
                    add_log(f"Message Sender error: {error}", "ERROR")

                    if is_security_or_limit_error(error):
                        add_log("Instagram security/rate-limit response. Automation stopped.", "WARN")
                        break

                    # Do not repeatedly retry a failed message.
                    add_log("Message loop paused after the sending error.", "WARN")
                    break

            deadlines = [next_name_check]
            if active_messages:
                deadlines.append(next_message_send)

            wait_for = max(0.2, min(1.0, min(deadlines) - time.monotonic()))
            if stop_event.wait(wait_for):
                break

    finally:
        with state_lock:
            state["running"] = False
        add_log("Automation stopped.", "WARN")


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
        return jsonify(ok=False, error="Connect Instagram first."), 400

    with state_lock:
        if not state["thread_id"].isdigit():
            return jsonify(ok=False, error="Enter a valid Group Thread ID."), 400
        if not state["locked_name"]:
            return jsonify(ok=False, error="Enter the locked group name."), 400
        if not messages:
            return jsonify(ok=False, error="Upload messages.txt before starting."), 400
        if state["running"]:
            return jsonify(ok=True, message="Automation is already running.")

    with worker_lock:
        if worker_thread and worker_thread.is_alive():
            return jsonify(ok=False, error="Previous worker is still stopping. Try again shortly."), 409

        stop_event.clear()

        with state_lock:
            state["running"] = True
            state["message_index"] = 0

        worker_thread = threading.Thread(
            target=worker,
            daemon=True,
            name="GroupLockerWorker"
        )
        worker_thread.start()

    add_log("Name Changer and Message Sender started.", "SUCCESS")
    return jsonify(ok=True, message="Both features started.")


@app.post("/api/stop")
def api_stop():
    stop_event.set()
    add_log("STOP requested.", "WARN")
    return jsonify(ok=True, message="Stop requested.")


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


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/health")
def health():
    return jsonify(status="ok", application="Group Locker")


@app.errorhandler(413)
def too_large(error):
    return jsonify(ok=False, error="Uploaded file is too large."), 413


@app.errorhandler(404)
def not_found(error):
    return jsonify(ok=False, error="Endpoint not found."), 404


load_config()
load_messages()


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 10000)),
        debug=False
    )
