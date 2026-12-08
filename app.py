
import os
import json
import time
import threading
import logging
from pathlib import Path
from datetime import datetime

from flask import Flask, request, jsonify, render_template
from instagrapi import Client


# ==================================================
# APP CONFIGURATION
# ==================================================

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024

DATA_DIR = Path(os.environ.get("DATA_DIR", "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)

DATA_FILE = Path(
    os.environ.get("CONFIG_FILE", str(DATA_DIR / "config.json"))
)

MESSAGES_FILE = Path(
    os.environ.get("MESSAGES_FILE", str(DATA_DIR / "messages.txt"))
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


# ==================================================
# LOCKS AND GLOBAL VARIABLES
# ==================================================

state_lock = threading.RLock()
client_lock = threading.RLock()
worker_lock = threading.Lock()

client = None
worker_thread = None

stop_event = threading.Event()

messages = []


# ==================================================
# APP STATE
# ==================================================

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

    "message_sender_paused": False,

    "logs": []
}


# ==================================================
# LOGGING
# ==================================================

def add_log(message):
    timestamp = datetime.now().strftime("%H:%M:%S")
    entry = f"[{timestamp}] {message}"

    with state_lock:
        state["logs"].append(entry)
        state["logs"] = state["logs"][-100:]

    logger.info(message)


def safe_error(error):
    return str(error).replace("\n", " ")[:300]


# ==================================================
# SECURITY PROTECTION
# ==================================================

def is_security_or_limit_error(error):
    """
    Stop all automation for Instagram security,
    login, checkpoint, challenge, or rate-limit errors.
    """

    message = safe_error(error).lower()

    status_code = getattr(error, "status_code", None)

    response = getattr(error, "response", None)

    if response is not None:
        status_code = (
            status_code
            or getattr(response, "status_code", None)
        )

    if status_code == 429:
        return True

    security_terms = [
        "429",
        "rate limit",
        "ratelimit",
        "feedback_required",
        "feedback required",
        "challenge_required",
        "challenge",
        "checkpoint",
        "login_required",
        "login required",
        "please wait",
        "suspicious login",
        "security verification",
        "two-factor",
        "two factor",
        "consent_required"
    ]

    return any(term in message for term in security_terms)


def stop_for_security_error(feature, error):
    add_log(
        f"SECURITY STOP: {feature}: {safe_error(error)}"
    )

    add_log(
        "All automation stopped. Check your Instagram "
        "account before manually restarting."
    )

    stop_event.set()


# ==================================================
# MESSAGE FILE HANDLING
# ==================================================

def parse_messages(content):
    result = []

    for line in content.splitlines():
        line = line.strip()

        if not line:
            continue

        if len(line) > 1000:
            raise ValueError(
                "Each message must be 1000 characters or less."
            )

        result.append(line)

        if len(result) >= 200:
            break

    if not result:
        raise ValueError("messages.txt contains no messages.")

    return result


def load_messages():
    global messages

    try:
        if MESSAGES_FILE.exists():
            content = MESSAGES_FILE.read_text(
                encoding="utf-8-sig"
            )

            loaded = parse_messages(content)
        else:
            loaded = []

    except Exception as error:
        loaded = []
        logger.error(
            "Could not load messages: %s",
            safe_error(error)
        )

    with state_lock:
        messages = loaded
        state["messages_count"] = len(messages)


# ==================================================
# CONFIGURATION
# ==================================================

def save_config():
    with state_lock:
        config = {
            "thread_id": state["thread_id"],
            "locked_name": state["locked_name"],
            "interval": state["interval"],
            "message_interval": state["message_interval"]
        }

    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)

    temporary_file = DATA_FILE.with_suffix(".tmp")

    temporary_file.write_text(
        json.dumps(config, indent=2),
        encoding="utf-8"
    )

    temporary_file.replace(DATA_FILE)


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
            )[:80]

            state["interval"] = max(
                5,
                min(300, int(config.get("interval", 15)))
            )

            state["message_interval"] = max(
                10,
                min(60, int(config.get("message_interval", 30)))
            )

    except Exception as error:
        logger.error(
            "Config loading error: %s",
            safe_error(error)
        )


def update_config(data):
    with state_lock:
        old_thread_id = state["thread_id"]
        old_locked_name = state["locked_name"]
        old_interval = state["interval"]
        old_message_interval = state["message_interval"]

    thread_id = str(
        data.get("thread_id", old_thread_id)
    ).strip()

    locked_name = str(
        data.get("locked_name", old_locked_name)
    ).strip()

    interval = int(
        data.get("interval", old_interval)
    )

    message_interval = int(
        data.get("message_interval", old_message_interval)
    )

    if not thread_id:
        raise ValueError("Enter the Instagram group Thread ID.")

    if not thread_id.isdigit():
        raise ValueError("Thread ID must contain digits only.")

    if not locked_name:
        raise ValueError("Enter a group name.")

    if len(locked_name) > 80:
        raise ValueError("Group name must be 80 characters or less.")

    if not 5 <= interval <= 300:
        raise ValueError(
            "Name Changer interval must be 5–300 seconds."
        )

    if not 10 <= message_interval <= 60:
        raise ValueError(
            "Message interval must be 10–60 seconds."
        )

    with state_lock:
        state["thread_id"] = thread_id
        state["locked_name"] = locked_name
        state["interval"] = interval
        state["message_interval"] = message_interval

    save_config()


# ==================================================
# INSTAGRAM CLIENT
# ==================================================

def get_client():
    with client_lock:
        return client


# ==================================================
# NAME CHANGER
# ==================================================

def run_name_changer(active_client, thread_id, target_name):

    thread = active_client.direct_thread(
        int(thread_id),
        amount=1
    )

    current_title = (
        getattr(thread, "thread_title", "") or ""
    )

    with state_lock:
        state["current_name"] = current_title or "—"

    if current_title == target_name:
        add_log(
            f"Group name is already locked: {target_name}"
        )
        return

    active_client.direct_thread_update_title(
        int(thread_id),
        target_name
    )

    # Verify the title after updating.
    updated_thread = active_client.direct_thread(
        int(thread_id),
        amount=1
    )

    verified_name = (
        getattr(updated_thread, "thread_title", "") or ""
    )

    with state_lock:
        state["current_name"] = verified_name or "—"

    if verified_name == target_name:
        add_log(f"Group name updated: {target_name}")
    else:
        add_log(
            "Name update requested, but verification "
            "did not confirm the new title."
        )


# ==================================================
# MESSAGE SENDER
# ==================================================

def send_group_message(active_client, thread_id, message):

    active_client.direct_send(
        message,
        thread_ids=[int(thread_id)]
    )


# ==================================================
# COMBINED WORKER
# ==================================================

def worker():

    add_log("Combined automation started.")

    next_name_check = 0
    next_message_send = 0

    message_position = 0
    last_messages_signature = None

    message_sender_paused = False
    waiting_log_shown = False

    try:

        while not stop_event.is_set():

            # Read current configuration and messages.
            with state_lock:
                thread_id = state["thread_id"]
                target_name = state["locked_name"]

                name_interval = state["interval"]
                message_interval = state["message_interval"]

                current_messages = list(messages)

            active_client = get_client()

            if active_client is None:
                add_log("Instagram session disconnected.")
                break

            if not thread_id:
                add_log("Group Thread ID is missing.")
                break

            current_time = time.monotonic()

            # ------------------------------------------
            # DETECT NEW OR UPDATED MESSAGE FILE
            # ------------------------------------------

            signature = tuple(current_messages)

            if signature != last_messages_signature:

                last_messages_signature = signature
                message_position = 0
                next_message_send = 0

                if current_messages:
                    add_log(
                        f"Message list loaded: "
                        f"{len(current_messages)} messages."
                    )

                    waiting_log_shown = False

                else:
                    if not waiting_log_shown:
                        add_log(
                            "Message Sender is waiting for messages.txt."
                        )

                        waiting_log_shown = True

                with state_lock:
                    state["message_index"] = 0

            # ------------------------------------------
            # NAME CHANGER
            # ------------------------------------------

            if current_time >= next_name_check:

                try:

                    run_name_changer(
                        active_client,
                        thread_id,
                        target_name
                    )

                except Exception as error:

                    if is_security_or_limit_error(error):
                        stop_for_security_error(
                            "Name Changer",
                            error
                        )
                        break

                    # Ordinary errors do not stop the worker.
                    add_log(
                        "Name Changer error: "
                        + safe_error(error)
                    )

                next_name_check = (
                    time.monotonic() + name_interval
                )

            if stop_event.is_set():
                break

            # ------------------------------------------
            # MESSAGE SENDER
            # ------------------------------------------

            if (
                current_messages
                and not message_sender_paused
                and time.monotonic() >= next_message_send
            ):

                current_message = current_messages[
                    message_position % len(current_messages)
                ]

                try:

                    send_group_message(
                        active_client,
                        thread_id,
                        current_message
                    )

                    add_log(
                        f"Message sent "
                        f"({message_position + 1}/"
                        f"{len(current_messages)}): "
                        f"{current_message[:70]}"
                    )

                    # Move to the next message.
                    message_position = (
                        message_position + 1
                    ) % len(current_messages)

                    with state_lock:
                        state["message_index"] = message_position

                    next_message_send = (
                        time.monotonic() + message_interval
                    )

                except Exception as error:

                    if is_security_or_limit_error(error):
                        stop_for_security_error(
                            "Message Sender",
                            error
                        )
                        break

                    # Pause only the Message Sender.
                    # Name Changer continues working.
                    message_sender_paused = True

                    with state_lock:
                        state["message_sender_paused"] = True

                    add_log(
                        "Message Sender paused after ordinary error: "
                        + safe_error(error)
                    )

                    add_log(
                        "Name Changer will continue running."
                    )

            # ------------------------------------------
            # WAIT
            # ------------------------------------------

            stop_event.wait(1)

    except Exception as error:

        if is_security_or_limit_error(error):
            stop_for_security_error("Worker", error)

        else:
            add_log(
                "Worker error: " + safe_error(error)
            )

    finally:

        with state_lock:
            state["running"] = False

        add_log("Combined automation stopped.")


# ==================================================
# LOGIN
# ==================================================

@app.route("/api/login", methods=["POST"])
def api_login():

    global client

    data = request.get_json(silent=True) or {}

    session_id = str(
        data.get("sessionid", "")
    ).strip()

    if not session_id:
        return jsonify({
            "ok": False,
            "message": "Enter your Instagram session ID."
        }), 400

    stop_event.set()

    with worker_lock:
        if worker_thread and worker_thread.is_alive():
            return jsonify({
                "ok": False,
                "message": (
                    "Automation is still stopping. "
                    "Try again shortly."
                )
            }), 409

    try:

        new_client = Client()
        new_client.login_by_sessionid(session_id)

        username = new_client.username or "Connected"

        with client_lock:
            client = new_client

        with state_lock:
            state["account"] = username

        add_log(f"Instagram connected: {username}")

        return jsonify({
            "ok": True,
            "message": "Instagram connected successfully.",
            "account": username
        })

    except Exception as error:

        with client_lock:
            client = None

        with state_lock:
            state["account"] = "Not connected"

        add_log(
            "Login failed: " + safe_error(error)
        )

        return jsonify({
            "ok": False,
            "message": safe_error(error)
        }), 400


# ==================================================
# LOGOUT
# ==================================================

@app.route("/api/logout", methods=["POST"])
def api_logout():

    global client

    stop_event.set()

    with client_lock:
        client = None

    with state_lock:
        state["account"] = "Not connected"

    add_log("Instagram disconnected.")

    return jsonify({
        "ok": True,
        "message": "Disconnected."
    })


# ==================================================
# SAVE CONFIG
# ==================================================

@app.route("/api/config", methods=["POST"])
def api_config():

    data = request.get_json(silent=True) or {}

    try:

        update_config(data)

        return jsonify({
            "ok": True,
            "message": "Configuration saved."
        })

    except Exception as error:

        return jsonify({
            "ok": False,
            "message": safe_error(error)
        }), 400


# ==================================================
# UPLOAD / READ MESSAGES
# ==================================================

@app.route("/api/messages", methods=["GET", "POST"])
def api_messages():

    global messages

    # ----------------------------------------------
    # GET MESSAGES
    # ----------------------------------------------

    if request.method == "GET":

        with state_lock:
            current_messages = list(messages)

        return jsonify({
            "ok": True,
            "count": len(current_messages),
            "messages": current_messages
        })

    # ----------------------------------------------
    # UPLOAD MESSAGES
    # ----------------------------------------------
    # Uploads are allowed while automation is running.
    # The worker detects the new list automatically.

    uploaded_file = request.files.get("file")

    if not uploaded_file:
        return jsonify({
            "ok": False,
            "message": "Choose a messages.txt file."
        }), 400

    filename = uploaded_file.filename or ""

    if not filename.lower().endswith(".txt"):
        return jsonify({
            "ok": False,
            "message": "Only .txt files are supported."
        }), 400

    try:

        content = uploaded_file.read().decode("utf-8-sig")

        new_messages = parse_messages(content)

        MESSAGES_FILE.parent.mkdir(
            parents=True,
            exist_ok=True
        )

        MESSAGES_FILE.write_text(
            "\n".join(new_messages),
            encoding="utf-8"
        )

        with state_lock:
            messages = new_messages
            state["messages_count"] = len(messages)
            state["message_index"] = 0

        add_log(
            f"Messages uploaded successfully: "
            f"{len(new_messages)} messages."
        )

        return jsonify({
            "ok": True,
            "message": "Messages uploaded successfully.",
            "count": len(new_messages),
            "messages": new_messages
        })

    except Exception as error:

        return jsonify({
            "ok": False,
            "message": safe_error(error)
        }), 400


# ==================================================
# START BOTH FEATURES
# ==================================================

@app.route("/api/start", methods=["POST"])
def api_start():

    global worker_thread

    data = request.get_json(silent=True) or {}

    if data:
        try:
            update_config(data)

        except Exception as error:
            return jsonify({
                "ok": False,
                "message": safe_error(error)
            }), 400

    if get_client() is None:
        return jsonify({
            "ok": False,
            "message": "Connect your Instagram account first."
        }), 400

    with state_lock:

        if not state["thread_id"]:
            return jsonify({
                "ok": False,
                "message": "Enter the group Thread ID."
            }), 400

        if not state["locked_name"]:
            return jsonify({
                "ok": False,
                "message": "Enter the group name."
            }), 400

        message_count = len(messages)

    with worker_lock:

        if worker_thread and worker_thread.is_alive():
            return jsonify({
                "ok": False,
                "message": "Automation is already running."
            }), 409

        stop_event.clear()

        with state_lock:
            state["running"] = True
            state["message_sender_paused"] = False
            state["message_index"] = 0

        if message_count:
            start_message = (
                "Name Changer and Message Sender started."
            )
        else:
            start_message = (
                "Name Changer started. "
                "Message Sender is waiting for messages.txt."
            )

        add_log(start_message)

        worker_thread = threading.Thread(
            target=worker,
            daemon=True,
            name="GroupLockerWorker"
        )

        worker_thread.start()

    return jsonify({
        "ok": True,
        "message": start_message
    })


# ==================================================
# STOP BOTH FEATURES
# ==================================================

@app.route("/api/stop", methods=["POST"])
def api_stop():

    stop_event.set()

    add_log("Stop requested.")

    return jsonify({
        "ok": True,
        "message": "Stopping automation..."
    })


# ==================================================
# LIVE STATE
# ==================================================

@app.route("/api/state", methods=["GET"])
def api_state():

    with state_lock:
        result = dict(state)
        result["logs"] = list(state["logs"])
        result["messages_count"] = len(messages)

    result["connected"] = get_client() is not None
    result["messages_loaded"] = len(messages) > 0

    return jsonify(result)


# ==================================================
# PAGES
# ==================================================

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/health")
def health():
    return jsonify({
        "ok": True,
        "status": "healthy"
    })


# ==================================================
# ERROR HANDLERS
# ==================================================

@app.errorhandler(413)
def file_too_large(error):
    return jsonify({
        "ok": False,
        "message": "File is too large. Maximum upload size is 64 KB."
    }), 413


@app.errorhandler(404)
def not_found(error):
    return jsonify({
        "ok": False,
        "message": "Route not found."
    }), 404


@app.errorhandler(500)
def internal_error(error):

    logger.exception("Internal server error")

    return jsonify({
        "ok": False,
        "message": "Internal server error."
    }), 500


# ==================================================
# INITIAL LOAD
# ==================================================

load_config()
load_messages()


# ==================================================
# LOCAL DEVELOPMENT
# ==================================================

if __name__ == "__main__":

    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 5000)),
        debug=False
    )
