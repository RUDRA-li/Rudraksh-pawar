
"use strict";

// ==================================================
// GROUP LOCKER - DASHBOARD JAVASCRIPT
// ==================================================

const $ = (id) => document.getElementById(id);

let refreshTimer = null;
let requestInProgress = false;


// ==================================================
// API HELPER
// ==================================================

async function api(url, options = {}) {
    const response = await fetch(url, {
        cache: "no-store",
        ...options
    });

    const contentType =
        response.headers.get("content-type") || "";

    if (!contentType.includes("application/json")) {
        throw new Error(
            `Server returned an unexpected response (${response.status}).`
        );
    }

    const data = await response.json();

    if (
        !response.ok ||
        data.ok === false ||
        data.success === false
    ) {
        throw new Error(
            data.error ||
            data.message ||
            `Request failed (${response.status}).`
        );
    }

    return data;
}


// ==================================================
// CONFIGURATION
// ==================================================

function readConfig() {
    return {
        thread_id: $("thread").value.trim(),
        locked_name: $("name").value.trim(),
        interval: Number($("interval").value),
        message_interval: Number($("messageInterval").value)
    };
}


function validateConfig(config) {
    if (
        !config.thread_id ||
        !/^\d+$/.test(config.thread_id)
    ) {
        throw new Error(
            "Enter a valid numeric Group Thread ID."
        );
    }

    if (!config.locked_name) {
        throw new Error(
            "Enter your locked group name."
        );
    }

    if (
        !Number.isInteger(config.interval) ||
        config.interval < 5 ||
        config.interval > 300
    ) {
        throw new Error(
            "Name interval must be between 5 and 300 seconds."
        );
    }

    if (
        !Number.isInteger(config.message_interval) ||
        config.message_interval < 10 ||
        config.message_interval > 60
    ) {
        throw new Error(
            "Message interval must be between 10 and 60 seconds."
        );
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


// ==================================================
// INSTAGRAM LOGIN
// ==================================================

async function login() {
    const sessionInput = $("session");
    const loginButton = $("login");

    const sessionid = sessionInput.value.trim();

    if (!sessionid) {
        $("loginmsg").textContent =
            "Enter your Instagram Session ID.";

        return;
    }

    loginButton.disabled = true;

    $("loginmsg").textContent =
        "Connecting to Instagram...";

    try {
        const data = await api("/api/login", {
            method: "POST",
            headers: {
                "Content-Type": "application/json"
            },
            body: JSON.stringify({
                sessionid: sessionid
            })
        });

        sessionInput.value = "";

        $("loginmsg").textContent =
            data.message ||
            "Instagram connected successfully.";

        await refreshState();

    } catch (error) {
        $("loginmsg").textContent =
            "Login failed: " + error.message;

    } finally {
        loginButton.disabled = false;
    }
}


// ==================================================
// INSTAGRAM LOGOUT
// ==================================================

async function logout() {
    if (
        !confirm(
            "Are you sure you want to disconnect Instagram?"
        )
    ) {
        return;
    }

    const button = $("logout");

    button.disabled = true;

    try {
        const data = await api("/api/logout", {
            method: "POST"
        });

        $("loginmsg").textContent =
            data.message || "Instagram disconnected.";

        await refreshState();

    } catch (error) {
        $("loginmsg").textContent =
            "Logout failed: " + error.message;

    } finally {
        button.disabled = false;
    }
}


// ==================================================
// MESSAGE DISPLAY
// ==================================================

function renderMessages(list) {
    const preview = $("messagePreview");

    const messageList = Array.isArray(list)
        ? list.filter(
            item => typeof item === "string"
        )
        : [];

    preview.value = messageList.join("\n");

    $("messageCount").textContent =
        `${messageList.length} message` +
        (messageList.length === 1 ? "" : "s");
}


// ==================================================
// LOAD SAVED MESSAGES
// ==================================================

async function loadMessages() {
    try {
        const data = await api("/api/messages");

        const messageList = Array.isArray(data.messages)
            ? data.messages
            : [];

        renderMessages(messageList);

        const count = Number(
            data.count ?? messageList.length
        );

        if (count > 0) {
            $("messageFileStatus").textContent =
                `${count} messages loaded successfully.`;
        } else {
            $("messageFileStatus").textContent =
                "No messages uploaded yet.";
        }

    } catch (error) {
        $("messageFileStatus").textContent =
            "Could not load messages: " + error.message;

        console.error(
            "Load messages error:",
            error
        );
    }
}


// ==================================================
// UPLOAD MESSAGES.TXT
// ==================================================

async function uploadMessages() {
    if (requestInProgress) {
        return;
    }

    const fileInput = $("messagesFile");
    const uploadButton = $("uploadMessages");

    const file = fileInput.files[0];

    if (!file) {
        $("messageFileStatus").textContent =
            "Please choose your messages.txt file.";

        return;
    }

    if (!file.name.toLowerCase().endsWith(".txt")) {
        $("messageFileStatus").textContent =
            "Only TXT files are supported.";

        return;
    }

    if (file.size === 0) {
        $("messageFileStatus").textContent =
            "The selected file is empty.";

        return;
    }

    if (file.size > 48 * 1024) {
        $("messageFileStatus").textContent =
            "File must be smaller than 48 KB.";

        return;
    }

    requestInProgress = true;
    uploadButton.disabled = true;

    $("messageFileStatus").textContent =
        "Uploading messages...";

    try {
        const formData = new FormData();

        // Must match request.files.get("file") in app.py.
        formData.append(
            "file",
            file,
            file.name
        );

        const data = await api("/api/messages", {
            method: "POST",
            body: formData
        });

        if (Array.isArray(data.messages)) {
            renderMessages(data.messages);
        } else {
            await loadMessages();
        }

        const count = Number(
            data.count ??
            (
                Array.isArray(data.messages)
                    ? data.messages.length
                    : 0
            )
        );

        $("messageFileStatus").textContent =
            data.message ||
            `Successfully uploaded ${count} messages.`;

        fileInput.value = "";

        console.log(
            "Messages uploaded:",
            count
        );

        await refreshState();

    } catch (error) {
        $("messageFileStatus").textContent =
            "Upload failed: " + error.message;

        console.error(
            "Upload error:",
            error
        );

    } finally {
        uploadButton.disabled = false;
        requestInProgress = false;
    }
}


// ==================================================
// START AUTOMATION
// ==================================================

async function start() {
    const button = $("start");

    if (button.disabled) {
        return;
    }

    button.disabled = true;

    $("loginmsg").textContent =
        "Starting automation...";

    try {
        // Save dashboard settings first.
        const config = await saveConfig();

        // Start both tasks using one API request.
        const data = await api("/api/start", {
            method: "POST",
            headers: {
                "Content-Type": "application/json"
            },
            body: JSON.stringify(config)
        });

        $("loginmsg").textContent =
            data.message ||
            "Automation start requested.";

        await refreshState();

    } catch (error) {
        $("loginmsg").textContent =
            "Start failed: " + error.message;

        console.error(
            "Start error:",
            error
        );

    } finally {
        await refreshState();
    }
}


// ==================================================
// STOP AUTOMATION
// ==================================================

async function stop() {
    const button = $("stop");

    if (button.disabled) {
        return;
    }

    button.disabled = true;

    try {
        const data = await api("/api/stop", {
            method: "POST"
        });

        $("loginmsg").textContent =
            data.message || "Stop requested.";

        await refreshState();

    } catch (error) {
        $("loginmsg").textContent =
            "Stop failed: " + error.message;

        console.error(
            "Stop error:",
            error
        );

    } finally {
        await refreshState();
    }
}


// ==================================================
// LIVE LOGS
// FIXED: SUPPORTS STRING AND OBJECT LOGS
// ==================================================

function renderLogs(logs) {
    const container = $("logs");

    container.replaceChildren();

    if (
        !Array.isArray(logs) ||
        logs.length === 0
    ) {
        const empty = document.createElement("div");

        empty.className = "log-empty";
        empty.textContent = "Waiting for activity...";

        container.appendChild(empty);

        return;
    }

    logs.forEach(entry => {
        const line = document.createElement("div");

        line.className = "log-entry";

        let logText = "";

        // Current Python backend sends string logs.
        if (typeof entry === "string") {
            logText = entry;
        }

        // Also support object-format logs.
        else if (
            entry &&
            typeof entry === "object"
        ) {
            const time = entry.time || "";
            const message = entry.message || "";

            logText = time
                ? `[${time}] ${message}`
                : message;
        }

        const messageElement =
            document.createElement("span");

        messageElement.className = "log-message";

        // textContent prevents HTML injection.
        messageElement.textContent = logText;

        line.appendChild(messageElement);

        container.appendChild(line);
    });

    container.scrollTop =
        container.scrollHeight;
}


// ==================================================
// DASHBOARD STATE
// ==================================================

async function refreshState() {
    try {
        const response = await api("/api/state");

        // Supports root-level or nested state.
        const data = response.state || response;

        const connected = Boolean(
            response.connected ?? data.connected
        );

        const running = Boolean(
            data.running
        );

        const status = $("status");

        status.textContent = running
            ? "Running"
            : connected
                ? "Connected"
                : "Disconnected";

        status.className =
            "status" +
            (
                running
                    ? " running"
                    : connected
                        ? " connected"
                        : ""
            );

        $("account").textContent =
            data.account || "Not connected";

        $("current").value =
            data.current_name || "—";

        const count = Number(
            data.messages_count ??
            response.messages_count ??
            0
        );

        $("messageCount").textContent =
            `${count} message` +
            (count === 1 ? "" : "s");

        // Button states.
        $("start").disabled =
            !connected || running;

        $("stop").disabled =
            !running;

        // Live logs.
        renderLogs(
            data.logs ||
            response.logs ||
            []
        );

        // Show sender pause state.
        if (data.message_sender_paused) {
            $("messageFileStatus").textContent =
                "Message Sender paused after an error. " +
                "Name Changer may still be running.";
        }

    } catch (error) {
        $("status").textContent =
            "Server unavailable";

        $("status").className =
            "status error";

        console.error(
            "State refresh error:",
            error
        );
    }
}


// ==================================================
// INITIALIZE DASHBOARD
// ==================================================

function initialize() {

    const requiredIds = [
        "session",
        "login",
        "logout",
        "loginmsg",
        "thread",
        "name",
        "interval",
        "current",
        "messagesFile",
        "uploadMessages",
        "messageFileStatus",
        "messagePreview",
        "messageCount",
        "messageInterval",
        "start",
        "stop",
        "status",
        "account",
        "logs"
    ];

    const missing = requiredIds.filter(
        id => !$(id)
    );

    if (missing.length > 0) {
        console.error(
            "Missing HTML elements:",
            missing
        );

        return;
    }

    // Button event listeners.
    $("login").addEventListener(
        "click",
        login
    );

    $("logout").addEventListener(
        "click",
        logout
    );

    $("uploadMessages").addEventListener(
        "click",
        uploadMessages
    );

    $("start").addEventListener(
        "click",
        start
    );

    $("stop").addEventListener(
        "click",
        stop
    );

    console.log(
        "GROUP LOCKER APP.JS LOADED"
    );

    // Initial dashboard data.
    loadMessages();

    refreshState();

    // Avoid duplicate polling timers.
    if (refreshTimer) {
        clearInterval(refreshTimer);
    }

    // Refresh status and logs every 3 seconds.
    refreshTimer = setInterval(
        refreshState,
        3000
    );
}


// ==================================================
// DOCUMENT READY
// ==================================================

if (document.readyState === "loading") {
    document.addEventListener(
        "DOMContentLoaded",
        initialize
    );
} else {
    initialize();
}
