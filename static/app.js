
"use strict";

// ==================================================
// GROUP LOCKER - COMPLETE DASHBOARD JAVASCRIPT
// ==================================================

const $ = (id) => document.getElementById(id);

let refreshTimer = null;
let uploadInProgress = false;
let startInProgress = false;
let stopInProgress = false;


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
            `Unexpected server response (${response.status}).`
        );
    }

    const data = await response.json();

    if (
        !response.ok ||
        data.ok === false ||
        data.success === false
    ) {
        throw new Error(
            data.message ||
            data.error ||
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
    if (!/^\d+$/.test(config.thread_id)) {
        throw new Error("Enter a valid numeric Group Thread ID.");
    }

    if (!config.locked_name) {
        throw new Error("Enter your locked group name.");
    }

    if (
        !Number.isInteger(config.interval) ||
        config.interval < 5 ||
        config.interval > 300
    ) {
        throw new Error("Name interval must be 5–300 seconds.");
    }

    if (
        !Number.isInteger(config.message_interval) ||
        config.message_interval < 10 ||
        config.message_interval > 60
    ) {
        throw new Error("Message interval must be 10–60 seconds.");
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
// LOGIN
// ==================================================

async function login() {
    const sessionid = $("session").value.trim();

    if (!sessionid) {
        $("loginmsg").textContent =
            "Enter your Instagram Session ID.";
        return;
    }

    $("login").disabled = true;
    $("loginmsg").textContent = "Connecting to Instagram...";

    try {
        const data = await api("/api/login", {
            method: "POST",
            headers: {
                "Content-Type": "application/json"
            },
            body: JSON.stringify({ sessionid })
        });

        $("session").value = "";

        $("loginmsg").textContent =
            data.message || "Instagram connected.";

        await refreshState();

    } catch (error) {
        $("loginmsg").textContent =
            "Login failed: " + error.message;

    } finally {
        $("login").disabled = false;
    }
}


// ==================================================
// LOGOUT
// ==================================================

async function logout() {
    if (!confirm("Disconnect your Instagram account?")) {
        return;
    }

    $("logout").disabled = true;

    try {
        const data = await api("/api/logout", {
            method: "POST"
        });

        $("loginmsg").textContent = data.message;
        await refreshState();

    } catch (error) {
        $("loginmsg").textContent = error.message;

    } finally {
        $("logout").disabled = false;
    }
}


// ==================================================
// MESSAGE DISPLAY
// ==================================================

function renderMessages(list) {
    const safeList = Array.isArray(list)
        ? list.filter(item => typeof item === "string")
        : [];

    $("messagePreview").value = safeList.join("\n");

    $("messageCount").textContent =
        `${safeList.length} message${safeList.length === 1 ? "" : "s"}`;
}


// ==================================================
// LOAD MESSAGES
// ==================================================

async function loadMessages() {
    try {
        const data = await api("/api/messages");

        const list = Array.isArray(data.messages)
            ? data.messages
            : [];

        renderMessages(list);

        const count = Number(data.count ?? list.length);

        $("messageFileStatus").textContent =
            count > 0
                ? `${count} messages loaded successfully.`
                : "No messages uploaded yet.";

    } catch (error) {
        $("messageFileStatus").textContent =
            "Could not load messages: " + error.message;

        console.error("[MESSAGES] Load failed:", error);
    }
}


// ==================================================
// UPLOAD TXT FILE
// ==================================================

async function uploadMessages() {
    console.log("[UPLOAD] Button clicked.");

    if (uploadInProgress) {
        return;
    }

    const fileInput = $("messagesFile");
    const uploadButton = $("uploadMessages");
    const status = $("messageFileStatus");

    const file = fileInput.files?.[0];

    if (!file) {
        status.textContent = "Choose messages.txt first.";
        return;
    }

    if (!file.name.toLowerCase().endsWith(".txt")) {
        status.textContent = "Only TXT files are supported.";
        return;
    }

    if (file.size === 0) {
        status.textContent = "The selected file is empty.";
        return;
    }

    if (file.size > 48 * 1024) {
        status.textContent = "Maximum file size is 48 KB.";
        return;
    }

    uploadInProgress = true;
    uploadButton.disabled = true;

    status.textContent = "Uploading messages...";

    try {
        const formData = new FormData();

        formData.append("file", file, file.name);

        console.log(
            "[UPLOAD] Sending file:",
            file.name,
            file.size
        );

        const data = await api("/api/messages", {
            method: "POST",
            body: formData
        });

        const uploadedMessages = Array.isArray(data.messages)
            ? data.messages
            : [];

        renderMessages(uploadedMessages);

        status.textContent =
            data.message ||
            `Uploaded ${data.count} messages successfully.`;

        console.log("[UPLOAD] Server accepted:", data);

        // Verify that the saved messages can be read back.
        await loadMessages();

        await refreshState();

    } catch (error) {
        status.textContent =
            "Upload failed: " + error.message;

        console.error("[UPLOAD] Failed:", error);

    } finally {
        uploadInProgress = false;
        uploadButton.disabled = false;
    }
}


// ==================================================
// START BOTH FEATURES
// ==================================================

async function start() {
    if (startInProgress) {
        return;
    }

    startInProgress = true;
    $("start").disabled = true;

    $("loginmsg").textContent = "Starting automation...";

    try {
        const config = await saveConfig();

        const data = await api("/api/start", {
            method: "POST",
            headers: {
                "Content-Type": "application/json"
            },
            body: JSON.stringify(config)
        });

        $("loginmsg").textContent =
            data.message || "Automation started.";

        await refreshState();

    } catch (error) {
        $("loginmsg").textContent =
            "Start failed: " + error.message;

        console.error("[START] Failed:", error);

    } finally {
        startInProgress = false;
        await refreshState();
    }
}


// ==================================================
// STOP BOTH FEATURES
// ==================================================

async function stop() {
    if (stopInProgress) {
        return;
    }

    stopInProgress = true;
    $("stop").disabled = true;

    try {
        const data = await api("/api/stop", {
            method: "POST"
        });

        $("loginmsg").textContent =
            data.message || "Stop requested.";

    } catch (error) {
        $("loginmsg").textContent =
            "Stop failed: " + error.message;

    } finally {
        stopInProgress = false;
        await refreshState();
    }
}


// ==================================================
// LIVE LOGS
// ==================================================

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

    logs.forEach(entry => {
        const line = document.createElement("div");
        line.className = "log-entry";

        const message = document.createElement("span");
        message.className = "log-message";

        if (typeof entry === "string") {
            message.textContent = entry;
        } else if (entry && typeof entry === "object") {
            const time = entry.time || "";
            const text = entry.message || "";

            message.textContent =
                time ? `[${time}] ${text}` : text;
        }

        line.appendChild(message);
        container.appendChild(line);
    });

    container.scrollTop = container.scrollHeight;
}


// ==================================================
// DASHBOARD STATE
// ==================================================

async function refreshState() {
    try {
        const data = await api("/api/state");

        const connected = Boolean(data.connected);
        const running = Boolean(data.running);

        $("status").textContent = running
            ? "Running"
            : connected
                ? "Connected"
                : "Disconnected";

        $("status").className =
            "status" +
            (running
                ? " running"
                : connected
                    ? " connected"
                    : "");

        $("account").textContent =
            data.account || "Not connected";

        $("current").value =
            data.current_name || "—";

        // Restore saved settings without overwriting
        // a field while the user is editing it.
        if (document.activeElement !== $("thread")) {
            $("thread").value = data.thread_id || "";
        }

        if (document.activeElement !== $("name")) {
            $("name").value = data.locked_name || "";
        }

        if (document.activeElement !== $("interval")) {
            $("interval").value = data.interval ?? 15;
        }

        if (document.activeElement !== $("messageInterval")) {
            $("messageInterval").value =
                data.message_interval ?? 30;
        }

        const count = Number(data.messages_count || 0);

        $("messageCount").textContent =
            `${count} message${count === 1 ? "" : "s"}`;

        $("start").disabled =
            !connected || running || startInProgress;

        $("stop").disabled =
            !running || stopInProgress;

        if (data.message_sender_paused) {
            $("messageFileStatus").textContent =
                "Message Sender paused after an error. Check Live Logs.";
        }

        renderLogs(data.logs || []);

    } catch (error) {
        $("status").textContent = "Server unavailable";
        $("status").className = "status error";

        console.error("[STATE] Refresh failed:", error);
    }
}


// ==================================================
// INITIALIZE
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

    const missing = requiredIds.filter(id => !$(id));

    if (missing.length) {
        console.error("[INIT] Missing HTML elements:", missing);
        return;
    }

    $("login").addEventListener("click", login);
    $("logout").addEventListener("click", logout);

    $("uploadMessages").addEventListener(
        "click",
        uploadMessages
    );

    $("start").addEventListener("click", start);
    $("stop").addEventListener("click", stop);

    console.log("GROUP LOCKER APP.JS LOADED - VERSION 10");

    loadMessages();
    refreshState();

    if (refreshTimer) {
        clearInterval(refreshTimer);
    }

    refreshTimer = setInterval(refreshState, 3000);
}


// ==================================================
// DOCUMENT READY
// ==================================================

if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initialize);
} else {
    initialize();
}
