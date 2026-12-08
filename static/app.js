/*
 * GROUP LOCKER - Fixed Frontend JavaScript
 * Location: static/app.js
 */

(() => {
  "use strict";

  const API = {
    login: "/api/login",
    logout: "/api/logout",
    config: "/api/config",
    start: "/api/start",
    stop: "/api/stop",
    state: "/api/state"
  };

  const $ = (...ids) => {
    for (const id of ids) {
      const el = document.getElementById(id);
      if (el) return el;
    }
    return null;
  };

  const normalize = value =>
    String(value || "").trim().toLowerCase();

  function findInput(ids, words) {
    const direct = $(...ids);
    if (direct) return direct;

    return [...document.querySelectorAll("input, textarea, select")]
      .find(el => {
        const labels = el.labels
          ? [...el.labels].map(x => x.textContent).join(" ")
          : "";

        const text = normalize(
          `${el.id} ${el.name} ${el.placeholder} ${labels} ${el.getAttribute("aria-label") || ""}`
        );

        return words.some(word => text.includes(normalize(word)));
      }) || null;
  }

  const sessionInput = () => findInput(
    ["sessionid", "sessionId", "session_id", "sessionToken"],
    ["session token", "session id"]
  );

  const threadInput = () => findInput(
    ["thread_id", "threadId", "groupThreadId", "group_thread_id"],
    ["group thread id", "thread id"]
  );

  const nameInput = () => findInput(
    ["locked_name", "lockedName", "groupName", "lockedGroupName"],
    ["locked group name"]
  );

  const intervalInput = () => findInput(
    ["interval", "checkInterval", "check_interval"],
    ["check interval"]
  );

  function findButton(ids, keywords) {
    const direct = $(...ids);
    if (direct) return direct;

    return [...document.querySelectorAll("button, input[type=button], input[type=submit]")]
      .find(el => keywords.some(word =>
        normalize(el.textContent || el.value).includes(normalize(word))
      )) || null;
  }

  const loginButton = () =>
    findButton(["loginBtn", "loginButton", "btnLogin"], ["login"]);

  const logoutButton = () =>
    findButton(["logoutBtn", "logoutButton", "btnLogout"], ["logout"]);

  const startButton = () =>
    findButton(["startBtn", "startButton", "btnStart"], ["start locker"]);

  const stopButton = () =>
    findButton(["stopBtn", "stopButton", "btnStop"], ["stop"]);

  function message(text, error = false) {
    const el = $("message", "errorMessage", "loginError", "appMessage");

    if (el) {
      el.textContent = text;
      el.hidden = !text;
      el.style.color = error ? "#ff6b81" : "#34d399";
    } else {
      alert(text);
    }
  }

  async function api(url, method = "GET", body) {
    const options = {
      method,
      headers: { Accept: "application/json" },
      cache: "no-store"
    };

    if (body !== undefined) {
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(body);
    }

    const response = await fetch(url, options);
    const raw = await response.text();

    let data;

    try {
      data = raw ? JSON.parse(raw) : {};
    } catch {
      throw new Error(
        `Invalid server response (${response.status}): ${raw.slice(0, 200)}`
      );
    }

    if (!response.ok || data.ok === false) {
      throw new Error(data.error || `Request failed: ${response.status}`);
    }

    return data;
  }

  function setBusy(button, busy, text) {
    if (!button) return;

    if (busy) {
      if (!button.dataset.oldText) {
        button.dataset.oldText = button.textContent;
      }
      button.disabled = true;
      button.textContent = text;
    } else {
      button.disabled = false;
      if (button.dataset.oldText) {
        button.textContent = button.dataset.oldText;
        delete button.dataset.oldText;
      }
    }
  }

  // USER CONFIGURATION

  function getConfig() {
    const thread_id = (threadInput()?.value || "").trim();
    const locked_name = (nameInput()?.value || "").trim();

    const raw = Number.parseInt(
      intervalInput()?.value || "15", 10
    );

    if (!thread_id) {
      throw new Error("Please enter Group Thread ID.");
    }

    if (!/^\d+$/.test(thread_id)) {
      throw new Error("Thread ID must contain digits only.");
    }

    if (!locked_name) {
      throw new Error("Please enter Locked Group Name.");
    }

    if (!Number.isFinite(raw) || raw < 1 || raw > 300) {
      throw new Error("Interval must be between 1 and 300 seconds.");
    }

    return {
      thread_id,
      locked_name,
      interval: raw
    };
  }

  async function saveConfig() {
    const config = getConfig();

    await api(API.config, "POST", config);

    message("Configuration saved successfully.");
    return config;
  }

  // INSTAGRAM LOGIN

  async function login() {
    const button = loginButton();
    const sessionid = (sessionInput()?.value || "").trim();

    if (!sessionid) {
      message("Please enter your Instagram session ID.", true);
      return;
    }

    setBusy(button, true, "CONNECTING...");

    try {
      const result = await api(API.login, "POST", {
        sessionid
      });

      // The server retains the authenticated client.
      // The browser input is cleared to protect the session secret.
      if (sessionInput()) {
        sessionInput().value = "";
      }

      message(
        "Instagram connected as @" +
        (result.account || "Connected")
      );

      await refreshState();

    } catch (error) {
      message("Login failed: " + error.message, true);
    } finally {
      setBusy(button, false);
    }
  }

  // LOGOUT

  async function logout() {
    const button = logoutButton();

    setBusy(button, true, "LOGGING OUT...");

    try {
      await api(API.logout, "POST", {});
      message("Instagram disconnected.");
      await refreshState();

    } catch (error) {
      message("Logout failed: " + error.message, true);
    } finally {
      setBusy(button, false);
    }
  }

  // START LOCKER

  async function startLocker() {
    const button = startButton();

    setBusy(button, true, "STARTING...");

    try {
      const config = await saveConfig();

      const result = await api(API.start, "POST", config);

      message(result.message || "Group Locker started.");

      await refreshState();

    } catch (error) {
      message("Start error: " + error.message, true);
      await refreshState().catch(() => {});
    } finally {
      setBusy(button, false);
    }
  }

  // STOP LOCKER

  async function stopLocker() {
    const button = stopButton();

    setBusy(button, true, "STOPPING...");

    try {
      const result = await api(API.stop, "POST", {});

      message(result.message || "Group Locker stopped.");

      await refreshState();

    } catch (error) {
      message("Stop error: " + error.message, true);
    } finally {
      setBusy(button, false);
    }
  }

  // LIVE LOGS

  function renderLogs(logs) {
    const box = $(
      "logs",
      "liveLogs",
      "live-logs",
      "logBox",
      "logContainer",
      "activityLogs"
    );

    if (!box || !Array.isArray(logs)) return;

    const signature = JSON.stringify(logs);

    if (box.dataset.signature === signature) return;

    box.dataset.signature = signature;
    box.replaceChildren();

    logs.slice(-100).forEach(entry => {
      const line = document.createElement("div");

      const time = document.createElement("span");
      time.textContent = `[${entry.time || "--:--:--"}] `;

      const level = document.createElement("strong");
      level.textContent = `${entry.level || "INFO"}: `;

      const content = document.createElement("span");
      content.textContent = entry.message || "";

      line.append(time, level, content);
      box.appendChild(line);
    });

    box.scrollTop = box.scrollHeight;
  }

  // DASHBOARD STATUS

  let firstStateLoaded = false;

  async function refreshState() {
    const state = await api(API.state);

    const connected = Boolean(state.connected);
    const running = Boolean(state.running);

    const status = $(
      "loginStatus",
      "connectionStatus",
      "status",
      "statusValue",
      "botStatus"
    );

    const account = $(
      "account",
      "accountName",
      "username",
      "accountStatus"
    );

    const currentName = $(
      "currentName",
      "currentGroupName",
      "current_group_name"
    );

    if (status) {
      status.textContent = !connected
        ? "OFF"
        : running
          ? "RUNNING"
          : "READY";
    }

    if (account) {
      account.textContent = state.account || "—";
    }

    if (currentName) {
      currentName.textContent = state.current_name || "—";
    }

    const start = startButton();
    const stop = stopButton();

    if (start && !start.dataset.oldText) {
      start.disabled = !connected || running;
    }

    if (stop && !stop.dataset.oldText) {
      stop.disabled = !running;
    }

    // IMPORTANT:
    // Only load saved configuration on the first state request.
    // Never overwrite fields during automatic refresh.

    if (!firstStateLoaded) {
      if (threadInput() && state.thread_id != null) {
        threadInput().value = state.thread_id;
      }

      if (nameInput() && state.locked_name != null) {
        nameInput().value = state.locked_name;
      }

      if (intervalInput() && state.interval != null) {
        intervalInput().value = state.interval;
      }

      firstStateLoaded = true;
    }

    renderLogs(state.logs || []);

    return state;
  }

  // BUTTON EVENTS

  document.addEventListener("click", event => {
    const button = event.target.closest(
      "button, input[type=button], input[type=submit]"
    );

    if (!button) return;

    const label = normalize(button.textContent || button.value);

    if (button === loginButton() || label === "login") {
      event.preventDefault();
      login();

    } else if (button === logoutButton() || label === "logout") {
      event.preventDefault();
      logout();

    } else if (
      button === startButton() ||
      label.includes("start locker")
    ) {
      event.preventDefault();
      startLocker();

    } else if (button === stopButton() || label === "stop") {
      event.preventDefault();
      stopLocker();

    } else if (label.includes("save config")) {
      event.preventDefault();
      saveConfig().catch(error => message(error.message, true));
    }
  });

  // INITIALIZATION

  async function initialize() {
    try {
      await refreshState();
    } catch (error) {
      message("Dashboard error: " + error.message, true);
    }

    window.setInterval(() => {
      if (!document.hidden) {
        refreshState().catch(error => {
          console.error("State refresh error:", error);
        });
      }
    }, 3000);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initialize, {
      once: true
    });
  } else {
    initialize();
  }

})();
