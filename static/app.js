const $ = (id) => document.getElementById(id);

async function api(url, options = {}) {
    const response = await fetch(url, options);

    let data;
    try {
        data = await response.json();
    } catch {
        throw new Error(`Server returned an invalid response (${response.status}).`);
    }

    if (!response.ok || data.ok === false) {
        throw new Error(data.error || "Request failed.");
    }

    return data;
}

function readConfig() {
    return {
        thread_id: $("thread").value.trim(),
        locked_name: $("name").value.trim(),
        interval: Number($("interval").value),
        message_interval: Number($("messageInterval").value)
    };
}

function validateConfig(config) {
    if (!config.thread_id || !/^\d+$/.test(config.thread_id)) {
        throw new Error("Enter a valid numeric Group Thread ID.");
    }

    if (!config.locked_name) {
        throw new Error("Enter your locked group name.");
    }

    if (!Number.isInteger(config.interval) ||
        config.interval < 5 || config.interval > 300) {
        throw new Error("Name interval must be 5–300 seconds.");
    }

    if (!Number.isInteger(config.message_interval) ||
        config.message_interval < 10 || config.message_interval > 60) {
        throw new Error("Message interval must be 10–60 seconds.");
    }
}

async function saveConfig() {
    const config = readConfig();
    validateConfig(config);

    await api("/api/config", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(config)
    });

    return config;
}

// LOGIN
async function login() {
    const sessionid = $("session").value.trim();

    if (!sessionid) {
        $("loginmsg").textContent = "Enter your Instagram Session ID.";
        return;
    }

    $("login").disabled = true;
    $("loginmsg").textContent = "Connecting...";

    try {
        const data = await api("/api/login", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ sessionid })
        });

        $("session").value = "";
        $("loginmsg").textContent = data.message || "Connected.";
        await refreshState();
    } catch (error) {
        $("loginmsg").textContent = error.message;
    } finally {
        $("login").disabled = false;
    }
}

// LOGOUT
async function logout() {
    if (!confirm("Disconnect Instagram?")) return;

    try {
        const data = await api("/api/logout", { method: "POST" });
        $("loginmsg").textContent = data.message || "Disconnected.";
        await refreshState();
    } catch (error) {
        $("loginmsg").textContent = error.message;
    }
}

// UPLOAD MESSAGES
async function uploadMessages() {
    const file = $("messagesFile").files[0];

    if (!file) {
        $("messageFileStatus").textContent = "Choose messages.txt first.";
        return;
    }

    if (!file.name.toLowerCase().endsWith(".txt")) {
        $("messageFileStatus").textContent = "Only TXT files are accepted.";
        return;
    }

    const button = $("uploadMessages");
    button.disabled = true;
    $("messageFileStatus").textContent = "Uploading...";

    try {
        const formData = new FormData();
        formData.append("file", file);

        const data = await api("/api/messages", {
            method: "POST",
            body: formData
        });

        renderMessages(data.messages || []);

        $("messageFileStatus").textContent =
            data.message || `Loaded ${data.count} messages successfully.`;

        $("messagesFile").value = "";

        await refreshState();

    } catch (error) {
        $("messageFileStatus").textContent = "Upload failed: " + error.message;
    } finally {
        button.disabled = false;
    }
}

// DISPLAY MESSAGES
function renderMessages(list) {
    const messages = Array.isArray(list) ? list : [];

    $("messagePreview").value = messages.join("\n");

    $("messageCount").textContent =
        `${messages.length} message${messages.length === 1 ? "" : "s"}`;
}

// LOAD SAVED MESSAGES
async function loadMessages() {
    try {
        const data = await api("/api/messages");
        renderMessages(data.messages || []);

        if (data.count > 0) {
            $("messageFileStatus").textContent =
                `${data.count} messages loaded from saved file.`;
        } else {
            $("messageFileStatus").textContent =
                "No messages uploaded yet.";
        }
    } catch (error) {
        $("messageFileStatus").textContent = error.message;
    }
}

// START BOTH FEATURES
async function start() {
    $("start").disabled = true;

    try {
        const config = await saveConfig();

        const data = await api("/api/start", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(config)
        });

        $("loginmsg").textContent = data.message || "Automation started.";
        await refreshState();

    } catch (error) {
        $("loginmsg").textContent = error.message;
    } finally {
        $("start").disabled = false;
    }
}

// STOP BOTH FEATURES
async function stop() {
    $("stop").disabled = true;

    try {
        const data = await api("/api/stop", { method: "POST" });
        $("loginmsg").textContent = data.message || "Stop requested.";
        await refreshState();
    } catch (error) {
        $("loginmsg").textContent = error.message;
    } finally {
        $("stop").disabled = false;
    }
}

// LIVE LOGS
function renderLogs(logs) {
    const container = $("logs");
    container.replaceChildren();

    if (!Array.isArray(logs) || logs.length === 0) {
        const empty = document.createElement("div");
        empty.className = "log-empty";
        empty.textContent = "Waiting for activity...";
        container.appendChild(empty);
        return;
    }

    logs.forEach((entry) => {
        const line = document.createElement("div");
        line.className = "log-entry";

        const time = document.createElement("span");
        time.className = "log-time";
        time.textContent = entry.time || "";

        const message = document.createElement("span");
        message.className = "log-message";
        message.textContent = entry.message || "";

        line.append(time, message);
        container.appendChild(line);
    });

    container.scrollTop = container.scrollHeight;
}

// REFRESH DASHBOARD
async function refreshState() {
    try {
        const data = await api("/api/state");

        const connected = Boolean(data.connected);
        const running = Boolean(data.running);

        $("status").textContent = running
            ? "Running"
            : connected ? "Connected" : "Disconnected";

        $("status").className = "status" +
            (running ? " running" : connected ? " connected" : "");

        $("account").textContent = data.account || "Not connected";
        $("current").value = data.current_name || "";

        $("start").disabled = !connected || running;
        $("stop").disabled = !running;

        const count = Number(data.messages_count || 0);

        $("messageCount").textContent =
            `${count} message${count === 1 ? "" : "s"}`;

        renderLogs(data.logs || []);

    } catch (error) {
        $("status").textContent = "Server unavailable";
        $("status").className = "status error";
    }
}

// BUTTON EVENTS
$("login").addEventListener("click", login);
$("logout").addEventListener("click", logout);
$("uploadMessages").addEventListener("click", uploadMessages);
$("start").addEventListener("click", start);
$("stop").addEventListener("click", stop);

// INITIAL LOAD
async function initialize() {
    await loadMessages();
    await refreshState();

    setInterval(refreshState, 3000);
}

initialize();
