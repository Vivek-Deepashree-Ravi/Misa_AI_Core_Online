// Main conversation controls, orb animation, and Qt WebChannel integration.

// Interface elements and shared runtime state.
const chat = document.getElementById("chat");
const composer = document.getElementById("composer");
const messageInput = document.getElementById("message");
const sendButton = document.getElementById("send");
const microphoneButton = document.getElementById("microphone");
const clearButton = document.getElementById("clear-chat");
const connectionStatus = document.getElementById("connection-status");
const assistantStatus = document.getElementById("assistant-status");
const orb = document.getElementById("orb");
const canvas = document.getElementById("orb-canvas");
const context = canvas.getContext("2d");
const agentPanel = document.getElementById("agent-panel");
const agentToggle = document.getElementById("agent-toggle");
const agentActivity = document.getElementById("agent-activity");
const gmailAuthLink = document.getElementById("gmail-auth-link");
const calendarAuthLink = document.getElementById("calendar-copy-link");

let misaBridge = null;
let currentState = "idle";
let isMuted = false;

// Seed the visualizer once; animation updates these particle positions.
const particles = Array.from({
    length: 220
}, () => ({
    angle: Math.random() * Math.PI * 2,
    radius: Math.sqrt(Math.random()),
    speed: 0.0015 + Math.random() * 0.004,
    size: 0.45 + Math.random() * 1.35,
    alpha: 0.25 + Math.random() * 0.75,
}));

// Match the canvas resolution to the orb size and device pixel ratio.
function resizeCanvas() {
    const size = Math.max(1, orb.clientWidth);
    const ratio = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = size * ratio;
    canvas.height = size * ratio;
    canvas.style.width = `${size}px`;
    canvas.style.height = `${size}px`;
    context.setTransform(ratio, 0, 0, ratio, 0, 0);
}

// Animate orb particles using the current assistant activity state.
function drawOrb(time) {
    const size = orb.clientWidth;
    const center = size / 2;
    const radius = size * 0.265;
    const active = currentState === "speaking" || currentState === "listening";
    const pulse = active ? 1 + Math.sin(time * 0.006) * 0.045 : 1;
    const speedMultiplier = currentState === "speaking" ? 2.2 : 1;

    context.clearRect(0, 0, size, size);
    orb.style.setProperty("--audio-level", currentState === "speaking" ? "0.35" : "0");

    for (const particle of particles) {
        particle.angle += particle.speed * speedMultiplier;
        const drift = Math.sin(time * 0.0015 + particle.angle * 3) * 2.2;
        const distance = particle.radius * radius * pulse + drift;
        const x = center + Math.cos(particle.angle) * distance;
        const y = center + Math.sin(particle.angle) * distance;

        context.beginPath();
        context.arc(x, y, particle.size * pulse, 0, Math.PI * 2);
        context.fillStyle = `rgba(43,117,255,${particle.alpha})`;
        context.shadowColor = "#1462ff";
        context.shadowBlur = 5;
        context.fill();
    }

    requestAnimationFrame(drawOrb);
}

// Update the visualizer state and the status text shown above the composer.
function setOrbState(state, text) {
    currentState = state;
    orb.dataset.state = state;
    assistantStatus.textContent = text;
}

// Append a text-only conversation bubble and scroll to the latest message.
function addMessage(sender, text) {
    if (!text) return;
    chat.classList.add("has-messages");

    const article = document.createElement("article");
    const bubble = document.createElement("div");
    article.className = `message ${sender}`;
    bubble.className = "bubble";
    bubble.textContent = text;
    article.appendChild(bubble);
    chat.appendChild(article);
    chat.scrollTop = chat.scrollHeight;
}

function updateTasks(data) {
    const root = document.getElementById("task-list");
    root.replaceChildren();
    if (!data || data.ok === false) {
        const error = document.createElement("p");
        error.className = "task-empty";
        error.textContent = data?.error || "Task data is unavailable.";
        root.append(error);
        return;
    }
    const snapshot = data.snapshot || {};
    const scheduling = data.scheduling || {};
    const groups = [
        ["Tasks", snapshot.tasks || []],
        ["Reminders", scheduling.reminders || []],
        ["Schedules", scheduling.schedules || []],
    ];
    let count = 0;
    for (const [label, items] of groups) {
        if (!items.length) continue;
        const heading = document.createElement("h3");
        heading.textContent = label;
        root.append(heading);
        for (const item of items.slice(0, 20)) {
            count += 1;
            const row = document.createElement("article");
            row.className = "task-row";
            const title = document.createElement("strong");
            title.textContent = item.title || item.name || "Untitled";
            const meta = document.createElement("small");
            meta.textContent = [item.status, item.due_date || item.due_at || item.time].filter(Boolean).join(" · ");
            row.append(title, meta);
            if (label === "Tasks" && item.status !== "done" && item.status !== "cancelled") {
                const complete = document.createElement("button");
                complete.textContent = "Complete";
                complete.addEventListener("click", () => misaBridge?.taskAction(
                    "complete", JSON.stringify({task_id: item.id})));
                row.append(complete);
            }
            root.append(row);
        }
    }
    if (!count) {
        const empty = document.createElement("p");
        empty.className = "task-empty";
        empty.textContent = "No tasks or schedules saved.";
        root.append(empty);
    }
}

// Enable input controls only when the Qt bridge is ready.
function updateComposer() {
    const ready = Boolean(misaBridge);
    messageInput.disabled = !ready;
    microphoneButton.disabled = !ready;
    sendButton.disabled = !ready || !messageInput.value.trim();
}

// Submit a nonempty typed message through the Qt bridge.
function sendMessage() {
    const text = messageInput.value.trim();
    if (!text || !misaBridge) return;

    addMessage("user", text);
    messageInput.value = "";
    setOrbState("thinking", "Misa is thinking...");
    updateComposer();
    misaBridge.sendText(text);
    messageInput.focus();
}

// Translate backend state changes into visualizer state and readable status.
function applyRuntimeState(state) {
    const normalized = String(state || "idle").toLowerCase();
    const labels = {
        initialising: "Starting Misa...",
        listening: "Ask me anything",
        thinking: "Misa is thinking...",
        processing: "Processing...",
        speaking: "Misa is speaking...",
        muted: "Microphone muted",
    };
    setOrbState(normalized, labels[normalized] || "Ask me anything");
}

// Reflect backend mute state in the microphone button and visualizer.
function applyMutedState(muted) {
    isMuted = Boolean(muted);
    microphoneButton.classList.toggle("muted", isMuted);
    microphoneButton.title = isMuted ? "Unmute microphone" : "Mute microphone";
    microphoneButton.setAttribute(
        "aria-label",
        isMuted ? "Unmute microphone" : "Mute microphone"
    );
    applyRuntimeState(isMuted ? "muted" : "listening");
}

// Connect backend signals and enable the composer when Qt is available.
function connectQtBridge() {
    if (typeof qt === "undefined" || typeof QWebChannel === "undefined") {
        connectionStatus.textContent = "Bridge unavailable";
        updateComposer();
        return;
    }

    // Register backend signals after the channel exposes its objects.
    new QWebChannel(qt.webChannelTransport, channel => {
        misaBridge = channel.objects.misa;
        connectionStatus.textContent = "Online";
        misaBridge.messageAdded.connect((role, text) => addMessage(role, text));
        misaBridge.stateChanged.connect(applyRuntimeState);
        misaBridge.mutedChanged.connect(applyMutedState);
        misaBridge.tasksUpdated.connect(updateTasks);
        misaBridge.desktopPreview.connect(data => {
            const preview = document.getElementById("desktop-image");
            const active = document.getElementById("desktop-active");
            if (data.ok && data.jpeg_base64) {
                preview.src = `data:image/jpeg;base64,${data.jpeg_base64}`;
                preview.hidden = false;
                active.textContent = `${data.active_window || "Unknown window"} · ${(data.display || []).join("×")}`;
            } else {
                active.textContent = data.error || "Could not capture the desktop.";
            }
        });
        misaBridge.agentHistory.connect(data => {
            if (data.action !== "agent_history") return;
            agentActivity.replaceChildren();
            const items = Array.isArray(data.items) ? data.items : [];
            if (!items.length) {
                const empty = document.createElement("li");
                empty.textContent = "No agent actions recorded yet.";
                agentActivity.append(empty);
            }
            for (const item of items) {
                const row = document.createElement("li");
                const heading = document.createElement("strong");
                heading.textContent = `${item.agent} · ${item.status}`;
                const detail = document.createElement("small");
                detail.textContent = `${item.action} · ${item.started_at}`;
                row.append(heading, detail);
                agentActivity.append(row);
            }
        });
        misaBridge.gmailAuthUrl.connect(url => {
            gmailAuthLink.href = url;
            gmailAuthLink.hidden = false;
            misaBridge.copyText(url);
            gmailAuthLink.textContent = "Gmail authorization link copied · open in browser";
        });
        misaBridge.calendarAuthUrl.connect(url => {
            calendarAuthLink.href = url;
            calendarAuthLink.hidden = false;
            misaBridge.copyText(url);
            calendarAuthLink.textContent = "Calendar authorization link copied · open in browser";
        });
        misaBridge.calendarStatus.connect(status => {
            const connected = Boolean(status.connected);
            document.getElementById("calendar-connect").textContent = connected ?
                "Calendar connected" : "Connect Calendar";
        });
        applyMutedState(false);
        updateComposer();
        messageInput.focus();
    });
}

// Bind user interactions before starting the interface.
messageInput.addEventListener("input", updateComposer);

// Keep form submission inside the desktop interface.
composer.addEventListener("submit", event => {
    event.preventDefault();
    sendMessage();
});

// Ask the backend to toggle mute and wait for its state signal.
microphoneButton.addEventListener("click", () => {
    if (misaBridge) misaBridge.toggleMute();
});

// Clear the visible conversation while retaining the current mute state.
clearButton.addEventListener("click", () => {
    chat.replaceChildren();
    chat.classList.remove("has-messages");
    applyRuntimeState(isMuted ? "muted" : "listening");
    messageInput.focus();
});

agentToggle.addEventListener("click", () => {
    const show = agentPanel.hidden;
    agentPanel.hidden = !show;
    agentToggle.setAttribute("aria-expanded", String(show));
    if (show && misaBridge) {
        misaBridge.requestAgentHistory();
        misaBridge.requestTasks();
    }
});
document.getElementById("agent-close").addEventListener("click", () => {
    agentPanel.hidden = true;
    agentToggle.setAttribute("aria-expanded", "false");
});
document.getElementById("agent-refresh").addEventListener("click", () => {
    if (misaBridge) misaBridge.requestAgentHistory();
});
document.getElementById("desktop-refresh").addEventListener("click", () => {
    if (misaBridge) misaBridge.requestDesktopPreview();
});
document.getElementById("tasks-refresh").addEventListener("click", () => {
    if (misaBridge) misaBridge.requestTasks();
});
document.getElementById("gmail-connect").addEventListener("click", () => {
    if (misaBridge) misaBridge.connectGmail();
});
document.getElementById("calendar-connect").addEventListener("click", () => {
    if (misaBridge) {
        misaBridge.requestCalendarStatus();
        misaBridge.connectCalendar();
    }
});


window.addEventListener("resize", resizeCanvas);

resizeCanvas();
requestAnimationFrame(drawOrb);
updateComposer();
connectQtBridge();
