const transcriptLog = document.getElementById("transcriptLog");
const toolTraceLog = document.getElementById("toolTraceLog");
const certSummary = document.getElementById("certSummary");
const stagedCard = document.getElementById("stagedCard");
const mfaBox = document.getElementById("mfaBox");
const releaseResult = document.getElementById("releaseResult");
const gateStatusTag = document.getElementById("gateStatusTag");
const latencyBadge = document.getElementById("latencyBadge");
const auditBadge = document.getElementById("auditBadge");
const wsDot = document.getElementById("wsDot");

let ws = null;
let audioCtx = null;
let micStream = null;
let scriptNode = null;
let nextPlayTime = 0;
let currentStagingId = null;
let activeUserBubble = null;
let activeModelBubble = null;

function appendTranscript(kind, label, text) {
  const div = document.createElement("div");
  div.className = `msg ${kind}`;
  div.innerHTML = `<strong>${escapeHtml(label)}:</strong> <span class="msg-text">${escapeHtml(text)}</span>`;
  transcriptLog.appendChild(div);
  transcriptLog.scrollTop = transcriptLog.scrollHeight;
  return div;
}

function appendStreamChunk(kind, label, chunk) {
  const isUser = kind === "user";
  let bubble = isUser ? activeUserBubble : activeModelBubble;
  if (!bubble) {
    bubble = appendTranscript(kind, label, chunk);
    if (isUser) {
      activeUserBubble = bubble;
      activeModelBubble = null;
    } else {
      activeModelBubble = bubble;
      activeUserBubble = null;
    }
  } else {
    const span = bubble.querySelector(".msg-text");
    if (span) span.textContent += chunk;
    transcriptLog.scrollTop = transcriptLog.scrollHeight;
  }
}

function appendTrace(trace) {
  const div = document.createElement("div");
  div.className = "trace-card";
  div.innerHTML = `
    <div><strong>${escapeHtml(trace.tool)}</strong> • <code>${escapeHtml(trace.tier)}</code> •
    <span>${escapeHtml(trace.outcome)}</span> (${trace.latency_ms} ms)</div>
    <pre>${escapeHtml(JSON.stringify(trace.result, null, 2))}</pre>
  `;
  toolTraceLog.prepend(div);
  if (trace.staged_diff) renderStagedDiff(trace.staged_diff);
  refreshAuditStatus();
}

function renderStagedDiff(diff) {
  currentStagingId = diff.staging_id;
  stagedCard.className = "staged-card";
  stagedCard.innerHTML = `
    <div><strong>Staging ID:</strong> <code>${escapeHtml(diff.staging_id)}</code></div>
    <div><strong>Template:</strong> ${escapeHtml(diff.source_template_id)} → <code>${escapeHtml(diff.target_template_id)}</code></div>
    <div><strong>Circle / Vendor:</strong> ${escapeHtml(diff.target_circle)} / ${escapeHtml(diff.target_vendor)}</div>
    <div><strong>ECC Curve Fix:</strong> <code>${escapeHtml(diff.previous_curve)}</code> → <code>${escapeHtml(diff.new_curve)}</code></div>
    <div><strong>Diff SHA-256:</strong> <code>${escapeHtml(diff.diff_sha256.slice(0, 24))}...</code></div>
    <div><strong>Status:</strong> <code id="stagedStatusCode">${escapeHtml(diff.status)}</code></div>
  `;
  mfaBox.classList.remove("hidden");
  releaseResult.classList.add("hidden");
  gateStatusTag.textContent = "AWAITING L2 MFA";
  gateStatusTag.className = "tag tag-red";
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

async function refreshHealthAndCerts() {
  try {
    const [hRes, cRes] = await Promise.all([fetch("/health"), fetch("/api/certs")]);
    const h = await hRes.json();
    const c = await cRes.json();
    document.getElementById("regionBadge").textContent = `${h.gcp_region} • Zero-PII (${h.rspm_mode})`;
    const warnCert = (c.certificates || []).find((x) => x.warning);
    certSummary.textContent = warnCert
      ? `HSM/PKCS#12 Alert: ${warnCert.cert_alias} (${warnCert.ecc_curve}) — ${warnCert.warning}`
      : "All HSM/PKCS#12 certificates healthy.";
  } catch (err) {
    certSummary.textContent = `Cert check failed: ${err}`;
  }
}

async function refreshAuditStatus() {
  try {
    const res = await fetch("/api/audit?limit=10");
    const data = await res.json();
    auditBadge.textContent = `CERT-In Chain: ${data.chain_valid ? "VERIFIED" : "BROKEN"} (${data.count})`;
  } catch {
    auditBadge.textContent = "CERT-In Chain: Error";
  }
}

function playPcm24k(b64) {
  if (!audioCtx) audioCtx = new (window.AudioContext || window.webkitAudioContext)({ sampleRate: 24000 });
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  const view = new Int16Array(bytes.buffer);
  const float32 = new Float32Array(view.length);
  for (let i = 0; i < view.length; i++) float32[i] = view[i] / 32768.0;

  const buf = audioCtx.createBuffer(1, float32.length, 24000);
  buf.getChannelData(0).set(float32);
  const src = audioCtx.createBufferSource();
  src.buffer = buf;
  src.connect(audioCtx.destination);
  const startAt = Math.max(audioCtx.currentTime, nextPlayTime);
  src.start(startAt);
  nextPlayTime = startAt + buf.duration;
}

function clearAudioQueue() {
  nextPlayTime = audioCtx ? audioCtx.currentTime : 0;
}

function connectWebSocket() {
  return new Promise((resolve, reject) => {
    if (ws && ws.readyState === WebSocket.OPEN) return resolve(ws);
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    ws = new WebSocket(`${proto}//${location.host}/ws/voice`);
    ws.onopen = () => {
      wsDot.classList.add("live");
      resolve(ws);
    };
    ws.onerror = (e) => reject(e);
    ws.onclose = () => {
      wsDot.classList.remove("live");
    };
    ws.onmessage = (ev) => {
      const msg = JSON.parse(ev.data);
      if (msg.type === "session_ready") {
        appendTranscript("model", "System", `Gemini Live session connected (${msg.correlation_id})`);
      } else if (msg.type === "audio") {
        playPcm24k(msg.data_b64);
      } else if (msg.type === "barge_in") {
        clearAudioQueue();
        activeModelBubble = null;
        appendTranscript("barge", "Barge-In", "Playback flushed on user interruption.");
      } else if (msg.type === "input_transcript") {
        appendStreamChunk("user", "Engineer", msg.text);
      } else if (msg.type === "output_transcript") {
        appendStreamChunk("model", "Gemini Live", msg.text);
      } else if (msg.type === "turn_complete") {
        activeModelBubble = null;
        activeUserBubble = null;
      } else if (msg.type === "tool_trace") {
        appendTrace(msg);
      } else if (msg.type === "latency") {
        latencyBadge.textContent = `Latency: ${msg.ms} ms`;
      } else if (msg.type === "error") {
        appendTranscript("error", "Error", msg.message);
      }
    };
  });
}

document.getElementById("btnStartMic").addEventListener("click", async () => {
  try {
    await connectWebSocket();
    audioCtx = new (window.AudioContext || window.webkitAudioContext)({ sampleRate: 16000 });
    micStream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, sampleRate: 16000 } });
    const src = audioCtx.createMediaStreamSource(micStream);
    scriptNode = audioCtx.createScriptProcessor(4096, 1, 1);
    scriptNode.onaudioprocess = (e) => {
      if (!ws || ws.readyState !== WebSocket.OPEN) return;
      const input = e.inputBuffer.getChannelData(0);
      const pcm = new Int16Array(input.length);
      for (let i = 0; i < input.length; i++) {
        const s = Math.max(-1, Math.min(1, input[i]));
        pcm[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
      }
      const b64 = btoa(String.fromCharCode(...new Uint8Array(pcm.buffer)));
      ws.send(JSON.stringify({ type: "audio", data_b64: b64 }));
    };
    src.connect(scriptNode);
    scriptNode.connect(audioCtx.destination);
    document.getElementById("btnStartMic").disabled = true;
    document.getElementById("btnStopMic").disabled = false;
  } catch (err) {
    appendTranscript("error", "Mic", String(err));
  }
});

document.getElementById("btnStopMic").addEventListener("click", () => {
  if (scriptNode) scriptNode.disconnect();
  if (micStream) micStream.getTracks().forEach((t) => t.stop());
  if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "audio_end" }));
  document.getElementById("btnStartMic").disabled = false;
  document.getElementById("btnStopMic").disabled = true;
});

document.getElementById("textForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const input = document.getElementById("textInput");
  const text = input.value.trim();
  if (!text) return;
  input.value = "";
  appendTranscript("user", "Engineer", text);
  await connectWebSocket();
  ws.send(JSON.stringify({ type: "text", text }));
});

document.getElementById("btnDemoFlow").addEventListener("click", async () => {
  appendTranscript("user", "Turn 1 (Hinglish + Noise)", "Bhai, Maharashtra SGP.32 IoT profiles download kyun fail ho rahe hain?");
  const t0 = performance.now();
  const logRes = await fetch("/api/logs?circle=Maharashtra&vendor=Vendor%20X&status=FAILED");
  const logData = await logRes.json();
  appendTrace({ tool: "query_es9_logs", tier: "TIER1_AUTO_READ", outcome: "SUCCESS", latency_ms: Math.round(performance.now() - t0), result: logData });

  appendTranscript("barge", "Turn 2 (Barge-In)", "Ruko — sirf Vendor X ka ASN.1 error dikhao, aur Karnataka template clone karke Brainpool curve lagao.");
  const t1 = performance.now();
  const stgRes = await fetch("/api/staged", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ source_template_id: "KA_5G_SA_V3", target_circle: "Maharashtra", target_vendor: "Vendor X", target_curve: "brainpoolP256r1" }),
  });
  const stgData = await stgRes.json();
  latencyBadge.textContent = `Latency: ${Math.round(performance.now() - t1)} ms`;
  appendTrace({ tool: "stage_profile_diff", tier: "TIER2_SPOKEN_READBACK_STAGE", outcome: "STAGED", latency_ms: Math.round(performance.now() - t1), result: stgData, staged_diff: stgData.staged_diff });
  appendTranscript("model", "Turn 3 (Spoken Read-Back)", `Staged ${stgData.staged_diff.target_template_id} switching secp256r1 to brainpoolP256r1. Voice signing is blocked—enter L2 MFA PIN in HITL Console.`);
});

document.getElementById("btnApproveMfa").addEventListener("click", async () => {
  if (!currentStagingId) return;
  const pin = document.getElementById("mfaPinInput").value.trim();
  const res = await fetch("/api/hitl/approve", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ staging_id: currentStagingId, mfa_pin: pin, execute_immediately: true }),
  });
  const data = await res.json();
  if (!res.ok) {
    appendTranscript("error", "Tier-3 MFA", data.detail || "MFA denied");
    return;
  }
  gateStatusTag.textContent = "RELEASED (MFA VERIFIED)";
  gateStatusTag.className = "tag tag-unlocked";
  const statusEl = document.getElementById("stagedStatusCode");
  if (statusEl) statusEl.textContent = "RELEASED";
  releaseResult.classList.remove("hidden");
  releaseResult.innerHTML = `
    <div><strong>ES2+ Order ID:</strong> <code>${escapeHtml(data.release.es2_release_order_id)}</code></div>
    <div><strong>Curve / Keystore:</strong> <code>${escapeHtml(data.release.keystore_used)}</code></div>
    <div><strong>ECDSA Sig:</strong> <code>${escapeHtml(data.release.signature_hex.slice(0, 32))}...</code></div>
  `;
  appendTrace({ tool: "sign_and_release_profile", tier: "TIER3_HARD_MFA_SIGN", outcome: "RELEASED", latency_ms: 12, result: data.release });
  await refreshAuditStatus();
});

refreshHealthAndCerts();
refreshAuditStatus();
