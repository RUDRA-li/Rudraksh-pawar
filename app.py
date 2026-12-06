
import os
import json
import random
from pathlib import Path
from functools import wraps
from flask import Flask, request, redirect, url_for, session, render_template_string

BASE_DIR = Path(__file__).resolve().parent

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "change-this-secret-key")

DASHBOARD_PASSWORD = os.environ.get("DASHBOARD_PASSWORD", "")


def load_json(filename, default):
    path = BASE_DIR / filename
    if not path.exists():
        save_json(filename, default)
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def save_json(filename, data):
    path = BASE_DIR / filename
    with path.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=4, ensure_ascii=False)


def login_required(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        if not session.get("logged_in"):
            return redirect(url_for("login"))
        return func(*args, **kwargs)
    return wrapper


LOGIN_PAGE = """
<!doctype html>
<title>Instagram Bot Login</title>
<style>
body{font-family:Arial;background:#f4f4f8;display:grid;place-items:center;height:100vh}
form{background:white;padding:30px;border-radius:12px;width:300px}
input,button{box-sizing:border-box;width:100%;padding:12px;margin-top:12px}
button{background:#7655e8;color:white;border:0;border-radius:6px;cursor:pointer}
</style>
<form method="post">
<h2>Bot Dashboard</h2>
<input name="password" type="password" placeholder="Dashboard password" required>
<button>Login</button>
{% if error %}<p style="color:red">{{ error }}</p>{% endif %}
</form>
"""

DASHBOARD = """
<!doctype html>
<html>
<head>
<title>Instagram Bot Dashboard</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
body{font-family:Arial;background:#f4f4f8;margin:0;padding:20px;color:#222}
main{max-width:900px;margin:auto}
.card{background:white;padding:20px;border-radius:12px;margin:15px 0}
input,textarea,select{box-sizing:border-box;width:100%;padding:10px;margin:6px 0 14px;border:1px solid #ddd;border-radius:6px}
textarea{min-height:75px}
button,.button{background:#7655e8;color:white;border:0;padding:11px 16px;border-radius:7px;cursor:pointer;text-decoration:none;display:inline-block}
.remove{background:#d94b4b}
.muted{color:#666;font-size:14px}
.target{border-top:1px solid #eee;padding-top:15px;margin-top:15px}
.schedule{background:#f7f5ff;padding:12px;border-radius:8px;margin:8px 0}
</style>
</head>
<body>
<main>
<h1>Instagram Bot Dashboard</h1>
<p class="muted">Manage destinations, individual messages and delay settings.</p>
<a class="button" href="/logout">Logout</a>

{% with messages = get_flashed_messages() %}
{% for message in messages %}<p>{{ message }}</p>{% endfor %}
{% endwith %}

<form method="post" action="/save">
<div class="card">
<h2>Destinations and messages</h2>
{% for target in targets %}
<div class="target">
<h3>Destination {{ loop.index }}</h3>
<label>Name</label>
<input name="name" value="{{ target.name }}" required>
<label>Destination type</label>
<select name="type">
<option value="dm" {% if target.type == 'dm' %}selected{% endif %}>Individual DM</option>
<option value="group" {% if target.type == 'group' %}selected{% endif %}>Group (queue preview only)</option>
</select>
<label>Chat / recipient ID</label>
<input name="target_id" value="{{ target.id }}" placeholder="Enter destination ID">
<label>Message for this destination</label>
<textarea name="message" placeholder="Write your message here">{{ target.message }}</textarea>
</div>
{% endfor %}
<button type="button" onclick="addTarget()">+ Add destination</button>
<div id="new-targets"></div>
</div>

<div class="card">
<h2>Random delay</h2>
<label>Minimum delay (seconds)</label>
<input type="number" name="minimum_delay" min="1" value="{{ min_delay }}" required>
<label>Maximum delay (seconds)</label>
<input type="number" name="maximum_delay" min="1" value="{{ max_delay }}" required>
</div>
<button type="submit">Save settings</button>
</form>

<form method="post" action="/preview" class="card">
<h2>Message schedule preview</h2>
<p class="muted">Creates a timing preview only. It does not send Instagram messages.</p>
<button type="submit">Generate schedule</button>
</form>

{% if schedule %}
<div class="card">
<h2>Generated schedule</h2>
{% for item in schedule %}
<div class="schedule">
<strong>{{ item.name }}</strong> — {{ item.delay }} seconds after the previous item
<p>{{ item.message }}</p>
<small>Type: {{ item.type }} | Status: Preview only — not sent</small>
</div>
{% endfor %}
</div>
{% endif %}
</main>

<script>
let count = 0;
function addTarget(){
  count++;
  const div = document.createElement("div");
  div.className = "target";
  div.innerHTML = `
    <h3>New destination</h3>
    <label>Name</label><input name="new_name" required>
    <label>Type</label>
    <select name="new_type"><option value="dm">Individual DM</option><option value="group">Group</option></select>
    <label>Chat / recipient ID</label><input name="new_id">
    <label>Message</label><textarea name="new_message"></textarea>
  `;
  document.getElementById("new-targets").appendChild(div);
}
</script>
</body>
</html>
"""


@app.route("/login", methods=["GET", "POST"])
def login():
    if not DASHBOARD_PASSWORD:
        return "Set the DASHBOARD_PASSWORD environment variable before using the dashboard.", 503

    error = None
    if request.method == "POST":
        if request.form.get("password") == DASHBOARD_PASSWORD:
            session["logged_in"] = True
            return redirect(url_for("home"))
        error = "Incorrect password"
    return render_template_string(LOGIN_PAGE, error=error)


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/")
@login_required
def home():
    targets = load_json("chat_targets.json", {"targets": []})["targets"]
    messages = load_json("messages.json", {"messages": []})["messages"]
    delays = load_json("message_delays.json", {
        "minimum_delay": 5,
        "maximum_delay": 30
    })

    message_map = {m["target_name"]: m["message"] for m in messages}
    for target in targets:
        target["message"] = message_map.get(target["name"], "")

    return render_template_string(
        DASHBOARD,
        targets=targets,
        min_delay=delays["minimum_delay"],
        max_delay=delays["maximum_delay"],
        schedule=session.pop("schedule", None)
    )


@app.route("/save", methods=["POST"])
@login_required
def save():
    names = request.form.getlist("name")
    types = request.form.getlist("type")
    ids = request.form.getlist("target_id")
    messages = request.form.getlist("message")

    new_names = request.form.getlist("new_name")
    new_types = request.form.getlist("new_type")
    new_ids = request.form.getlist("new_id")
    new_messages = request.form.getlist("new_message")

    targets = []
    message_list = []

    for name, kind, target_id, message in zip(names, types, ids, messages):
        name = name.strip()
        if name:
            targets.append({"name": name, "type": kind, "id": target_id.strip()})
            message_list.append({"target_name": name, "message": message.strip()})

    for name, kind, target_id, message in zip(
        new_names, new_types, new_ids, new_messages
    ):
        name = name.strip()
        if name:
            targets.append({"name": name, "type": kind, "id": target_id.strip()})
            message_list.append({"target_name": name, "message": message.strip()})

    try:
        minimum = int(request.form.get("minimum_delay", 5))
        maximum = int(request.form.get("maximum_delay", 30))
        if minimum < 1 or maximum < minimum:
            raise ValueError
    except ValueError:
        return "Invalid delay range. Maximum must be at least the minimum.", 400

    save_json("chat_targets.json", {"targets": targets})
    save_json("messages.json", {"messages": message_list})
    save_json("message_delays.json", {
        "minimum_delay": minimum,
        "maximum_delay": maximum,
        "delay_unit": "seconds"
    })

    return redirect(url_for("home"))


@app.route("/preview", methods=["POST"])
@login_required
def preview():
    targets = load_json("chat_targets.json", {"targets": []})["targets"]
    messages = load_json("messages.json", {"messages": []})["messages"]
    delays = load_json("message_delays.json", {
        "minimum_delay": 5,
        "maximum_delay": 30
    })

    message_map = {m["target_name"]: m["message"] for m in messages}
    schedule = []

    for target in targets:
        message = message_map.get(target["name"], "").strip()
        if message:
            schedule.append({
                "name": target["name"],
                "type": target["type"],
                "message": message,
                "delay": random.randint(
                    delays["minimum_delay"],
                    delays["maximum_delay"]
                )
            })

    session["schedule"] = schedule
    return redirect(url_for("home"))


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
