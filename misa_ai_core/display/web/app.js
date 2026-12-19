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


window.addEventListener("resize", resizeCanvas);

resizeCanvas();
requestAnimationFrame(drawOrb);
updateComposer();
connectQtBridge();
