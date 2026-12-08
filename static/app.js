
"use strict";

const $ = (id) => document.getElementById(id);

async function api(url, data) {
    const options = {
        method: data === undefined ? "GET" : "POST",
        headers: {}
    };

    if (data !== undefined) {
        options.headers["Content-Type"] = "application/json";
        options.body = JSON.stringify(data);
    }

    const response = await fetch(url, options);
    const text = await response.text();

    let result;

    try {
        result = JSON.parse(text);
    } catch {
        throw new Error(
            `Server returned invalid response (${response.status}).`
        );
    }

    if (!response.ok || result.ok === false) {
        throw new Error(result.error || `HTTP ${response.status}`);
    }

    return result;
}

function showMessage(message, success = false) {
    const element = $("loginmsg");
    if (!element) return;

    element.textContent = message;
    element.style.color = success ? "#29e5b4" : "#ff667c";
}

async function saveConfig() {
    return api("/api/config", {
        thread_id: $("thread").value.trim(),
        locked_name: $("name").value.trim(),
        interval: $("interval").value
    });
}

// LOGIN
$("login").addEventListener("click", async () => {
    const button = $("login");
    const token = $("session").value.trim();

    if (!token) {
        showMessage("Please enter your Instagram session ID.");
        return;
    }

    button.disabled = true;
    button.textContent = "CONNECTING...";
    showMessage("Sending login request...");

    try {
        const result = await api("/api/login", {
            sessionid: token
        });

        showMessage(
            "Connected successfully as @" + result.account,
            true
        );

        $("session").value = "";
        await refresh();

    } catch (error) {
        showMessage("Login error: " + error.message);
        console.error("Instagram login:", error);

    } finally {
        $("session").value = "";
        button.disabled = false;
        button.textContent = "➜ LOGIN";
    }
});

// LOGOUT
$("logout").addEventListener("click", async () => {
    try {
        await api("/api/logout");
        showMessage("Instagram disconnected.", true);
        await refresh();
    } catch (error) {
        showMessage("Logout error: " + error.message);
    }
});

// SAVE CONFIGURATION
["thread", "name", "interval"].forEach((id) => {
    $(id).addEventListener("change", async () => {
        try {
            await saveConfig();
        } catch (error) {
            console.error("Config error:", error);
            alert(error.message);
        }
    });
});

// START LOCKER
$("start").addEventListener("click", async () => {
    try {
        await saveConfig();
        await api("/api/start");
        showMessage("Group locker started.", true);
        await refresh();
    } catch (error) {
        alert("Start error: " + error.message);
    }
});

// STOP LOCKER
$("stop").addEventListener("click", async () => {
    try {
        await api("/api/stop");
        showMessage("Stop requested.", true);
        await refresh();
    } catch (error) {
        alert("Stop error: " + error.message);
    }
});

// DASHBOARD REFRESH
async function refresh() {
    try {
        const s = await api("/api/state");

        $("status").textContent =
            s.running ? "ON" : (s.connected ? "READY" : "OFF");

        $("account").textContent = s.account || "—";
        $("current").value = s.current_name || "—";

        $("logs").textContent = s.logs && s.logs.length
            ? s.logs.map(x =>
                `[${x.time}] ${x.level}: ${x.message}`
              ).join("\n")
            : "Waiting for activity...";

        $("logs").scrollTop = $("logs").scrollHeight;

        if (s.thread_id) $("thread").value = s.thread_id;
        if (s.locked_name) $("name").value = s.locked_name;

        $("interval").value = s.interval || 5;

    } catch (error) {
        $("logs").textContent =
            "Dashboard API ERROR: " + error.message;

        console.error("Dashboard refresh:", error);
    }
}

// INITIALIZE
async function initialize() {
    try {
        await refresh();
        console.log("GROUP LOCKER frontend initialized.");
    } catch (error) {
        console.error(error);
    }

    setInterval(refresh, 2000);
}

initialize();
