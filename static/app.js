const $ = (id) => document.getElementById(id);

let refreshTimer = null;

async function api(url, options = {}) {
    const response = await fetch(url, options);

    let data;
    try {
        data = await response.json();
    } catch {
        throw new Error("Invalid server response.");
    }

    if (!response.ok || data.success === false) {
        throw new Error(data.error || data.message || "Request failed.");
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
    if (!config.thread_id) {
        throw new Error("Enter the Group Thread ID.");
    }

    if (!/^\d+$/.test(config.thread_id)) {
        throw new Error("Group Thread ID must contain digits only.");
    }

    if (!config.locked_name) {
        throw new Error("Enter the locked group name.");
    }

    if (!Number.isInteger(config.interval) ||
        config.interval < 5 || config.interval > 300) {
        throw new Error("Name interval must be between 5 and 300 seconds.");
    }

    if (!Number.isInteger(config.message_interval) ||
        config.message_interval < 10 || config.message_interval > 60) {
        throw new Error("Message interval must be between 10 and 60 seconds.");
    }
}

async function saveConfig() {
    const config = readConfig();
    validateConfig(config);

    await api("/api/config", {
        method: "POST",
        headers: {
            "Content-Type": "application/json"
        },
        body: JSON.stringify(config)
    });

    return config;
}

// Instagram login
async function login() {
    const sessionid = $("session").value.trim();

    if (!sessionid) {
        $("loginmsg").textContent = "Please enter your Session ID.";
        return;
    }

    $("login").disabled = true;
    $("loginmsg").textContent = "Connecting...";

    try {
        const data = await api("/api/login", {
            method: "POST",
            headers: {
                "Content-Type": "application/json"
            },
            body: JSON.stringify({ sessionid })
        });

        $("session").value = "";
        $("loginmsg").textContent = data.message || "Connected successfully.";

        await refreshState();
    } catch (error) {
        $("loginmsg").textContent = error.message;
    } finally {
        $("login").disabled = false;
    }
}

// Instagram logout
async function logout() {
    if (!confirm("Disconnect your Instagram account?")) return;

    try {
        const data = await api("/api/logout", {
            method: "POST"
        });

        $("loginmsg").textContent = data.message || "Disconnected.";
        await refreshState();
    } catch (error) {
        $("loginmsg").textContent = error.message;
    }
}

// Upload messages.txt
async function uploadMessages() {
    const file = $("messagesFile").files[0];

    if (!file) {
        $("messageFileStatus").textContent = "Choose a TXT file first.";
        return;
    }

    if (!file.name.toLowerCase().endsWith(".txt")) {
        $("messageFileStatus").textContent = "Please select a .txt file.";
        return;
    }

    const formData = new FormData();
    formData.append("file", file);

    $("uploadMessages").disabled = true;
    $("messageFileStatus").textContent = "Uploading messages...";

    try {
        const data = await api("/api/messages", {
            method: "POST",
            body: formData
        });

        $("messageFileStatus").textContent =
            data.message || "Messages uploaded successfully.";

        $("messagesFile").value = "";

        await loadMessages();
        await refreshState();
    } catch (error) {
        $("messageFileStatus").textContent = error.message;
    } finally {
        $("uploadMessages").disabled = false;
    }
}

// Display uploaded messages
function renderMessages(data) {
    const list = Array.isArray(data.messages) ? data.messages : [];

    $("messagePreview").value = list.join("\n");
    $("messageCount").textContent =
        `${list.length} message${list.length === 1 ? "" : "s"}`;
}

async function loadMessages() {
    try {
        const data = await api("/api/messages");
        renderMessages(data);
    } catch (error) {
        $("messageFileStatus").textContent = error.message;
    }
}

// Start both automation features
async function start() {
    $("start").disabled = true;

    try {
        const config = await saveConfig();

        const data = await api("/api/start", {
            method: "POST",
            headers: {
                "Content-Type": "application/json"
            },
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

// Stop automation
async function stop() {
    $("stop").disabled = true;

    try {
        const data = await api("/api/stop", {
            method: "POST"
        });

        $("loginmsg").textContent = data.message || "Stop requested.";
        await refreshState();
    } catch (error) {
        $("loginmsg").textContent = error.message;
    } finally {
        $("stop").disabled = false;
    }
}

// Display logs safely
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

// Refresh dashboard status
async function refreshState() {
    try {
        const data = await api("/api/state");
        const state = data.state || data;

        const connected = Boolean(data.connected);
        const running = Boolean(state.running);

        $("status").textContent = running
            ? "Running"
            : connected ? "Connected" : "Disconnected";

        $("status").className = "status" +
            (running ? " running" : connected ? " connected" : "");

        $("account").textContent =
            data.account || state.account || "Not connected";

        $("current").value =
            state.current_name || "";

        $("start").disabled = !connected || running;
        $("stop").disabled = !running;

        if (Array.isArray(data.logs)) {
            renderLogs(data.logs);
        } else if (Array.isArray(state.logs)) {
            renderLogs(state.logs);
        }

        const count = Number(
            state.messages_count ?? data.messages_count ?? 0
        );

        if (count >= 0) {
            $("messageCount").textContent =
                `${count} message${count === 1 ? "" : "s"}`;
        }

    } catch (error) {
        $("status").textContent = "Server unavailable";
        $("status").className = "status error";
    }
}

// Button events
$("login").addEventListener("click", login);
$("logout").addEventListener("click", logout);
$("uploadMessages").addEventListener("click", uploadMessages);
$("start").addEventListener("click", start);
$("stop").addEventListener("click", stop);

// Initial dashboard load
async function initialize() {
    await loadMessages();
    await refreshState();

    if (refreshTimer) {
        clearInterval(refreshTimer);
    }

    refreshTimer = setInterval(refreshState, 3000);
}

initialize();
