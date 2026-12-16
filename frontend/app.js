const transcriptLog = document.getElementById("transcriptLog");
const toolTraceLog = document.getElementById("toolTraceLog");
const traceCount = document.getElementById("traceCount");
const logsTableBody = document.getElementById("logsTableBody");
const rcaCallout = document.getElementById("rcaCallout");
const stagedCard = document.getElementById("stagedCard");
const mfaBox = document.getElementById("mfaBox");
const releaseResult = document.getElementById("releaseResult");
const gateStatusTag = document.getElementById("gateStatusTag");
const latencyBadge = document.getElementById("latencyBadge");
const auditBadge = document.getElementById("auditBadge");
const auditIntegrityTag = document.getElementById("auditIntegrityTag");
const incidentBadge = document.getElementById("incidentBadge");
const wsDot = document.getElementById("wsDot");
const wsStateTag = document.getElementById("wsStateTag");
const micMeterFill = document.getElementById("micMeterFill");
const micStatusText = document.getElementById("micStatusText");
const echoGuardToggle = document.getElementById("echoGuardToggle");
const uiErrorSlot = document.getElementById("uiErrorSlot");
const btnClearErrors = document.getElementById("btnClearErrors");
const btnToggleVoicePanel = document.getElementById("btnToggleVoicePanel");
const voicePanelBody = document.getElementById("voicePanelBody");
const stageFormError = document.getElementById("stageFormError");
const mfaFormError = document.getElementById("mfaFormError");
const resolutionConfirmBox = document.getElementById("resolutionConfirmBox");
const cookieNotice = document.getElementById("cookieNotice");
const agentReasoningBox = document.getElementById("agentReasoningBox");

let ws = null;
let micCtx = null;
let playCtx = null;
let micStream = null;
let scriptNode = null;
let nextPlayTime = 0;
let currentStagingId = null;
let currentReleasedTemplateId = null;
let activeUserBubble = null;
let activeModelBubble = null;
let traceTotal = 0;
let wasSpeaking = false;
let silenceTimer = null;
let geminiConfigured = false;
let geminiBackend = "developer_api";
let vertexAiLocation = null;

const MAX_TRANSCRIPT_NODES = 120;
const MAX_TRACE_NODES = 100;
const MAX_LOG_ROWS = 50;

function pruneChildNodes(container, maxCount, removeOldestFromTop = true) {
  while (container.children.length > maxCount) {
    const target = removeOldestFromTop ? container.firstElementChild : container.lastElementChild;
    if (!target) break;
    target.remove();
  }
}

function showInlineError(el, msg, inputEl = null) {
  if (!el) return;
  el.textContent = msg;
  el.classList.remove("hidden");
  if (inputEl) inputEl.classList.add("input-invalid");
}

function clearInlineError(el, inputEl = null) {
  if (!el) return;
  el.textContent = "";
  el.classList.add("hidden");
  if (inputEl) inputEl.classList.remove("input-invalid");
}

async function withButtonLoading(btn, loadingLabel, fn) {
  if (!btn) return fn();
  const prevText = btn.textContent;
  const wasDisabled = btn.disabled;
  btn.disabled = true;
  btn.classList.add("btn-loading");
  btn.textContent = loadingLabel;
  try {
    return await fn();
  } finally {
    btn.classList.remove("btn-loading");
    btn.textContent = prevText;
    btn.disabled = wasDisabled;
  }
}

if (cookieNotice && sessionStorage.getItem("rspm_notice_dismissed") === "1") {
  cookieNotice.classList.add("hidden");
}
const btnDismissCookie = document.getElementById("btnDismissCookieNotice");
if (btnDismissCookie && cookieNotice) {
  btnDismissCookie.addEventListener("click", () => {
    cookieNotice.classList.add("hidden");
    sessionStorage.setItem("rspm_notice_dismissed", "1");
  });
}

document.getElementById("mobileBtnMic").addEventListener("click", () => {
  if (voicePanelBody.classList.contains("collapsed")) btnToggleVoicePanel.click();
  document.getElementById("btnStartMic").click();
});
document.getElementById("mobileBtnTca").addEventListener("click", () => switchTab("tca"));
document.getElementById("mobileBtnLogs").addEventListener("click", () => switchTab("logs"));

async function fetchJsonSafe(url, options = {}) {
  try {
    const res = await fetch(url, options);
    let data = {};
    try {
      data = await res.json();
    } catch {
      data = {};
    }
    if (res.status === 429) {
      const retry = res.headers.get("Retry-After") || "few";
      appendTranscript("error", "Rate Limit", data.detail || `Too many requests — retry in ${retry}s.`);
    } else if (!res.ok) {
      const msg = data.detail || `HTTP ${res.status} on ${url}`;
      if (!url.includes("/api/hitl/approve") && !url.includes("/api/staged")) {
        appendTranscript("error", "API Error", msg);
      }
    }
    return { ok: res.ok, status: res.status, data };
  } catch (err) {
    appendTranscript("error", "Network Error", `Could not reach backend (${err.message || err}).`);
    return { ok: false, status: 0, data: {} };
  }
}

function updateClearErrorsVisibility() {
  const errCount = transcriptLog.querySelectorAll(".msg.error, .msg.barge").length + uiErrorSlot.children.length;
  btnClearErrors.classList.toggle("hidden", errCount === 0);
  uiErrorSlot.classList.toggle("hidden", uiErrorSlot.children.length === 0);
}

btnClearErrors.addEventListener("click", () => {
  transcriptLog.querySelectorAll(".msg.error, .msg.barge").forEach((el) => el.remove());
  uiErrorSlot.innerHTML = "";
  updateClearErrorsVisibility();
});

btnToggleVoicePanel.addEventListener("click", () => {
  const collapsed = voicePanelBody.classList.toggle("collapsed");
  btnToggleVoicePanel.textContent = collapsed ? "+" : "−";
  btnToggleVoicePanel.setAttribute("aria-expanded", String(!collapsed));
  btnToggleVoicePanel.title = collapsed ? "Expand Voice Co-Pilot" : "Collapse Voice Co-Pilot";
});

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function setActiveStep(stepNum) {
  for (let i = 1; i <= 4; i++) {
    const el = document.getElementById(`step${i}`);
    el.classList.remove("active", "done");
    if (i < stepNum) el.classList.add("done");
    else if (i === stepNum) el.classList.add("active");
  }
}

function switchTab(tabName) {
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === tabName));
  document.querySelectorAll(".tab-pane").forEach((p) => p.classList.toggle("active", p.id === `tab-${tabName}`));
}

document.querySelectorAll(".tab").forEach((btn) => {
  btn.addEventListener("click", () => switchTab(btn.dataset.tab));
});
auditBadge.addEventListener("click", () => switchTab("security"));

function appendTranscript(kind, label, text) {
  const div = document.createElement("div");
  div.className = `msg ${kind}`;
  const isDismissible = kind === "error" || kind === "barge";
  div.innerHTML = `
    <div class="msg-head">
      <strong>${escapeHtml(label)}</strong>
      <div class="msg-actions">
        ${isDismissible ? `<button type="button" class="msg-btn btn-collapse-msg" title="Collapse or expand" aria-label="Collapse or expand">−</button>` : ""}
        ${isDismissible ? `<button type="button" class="msg-btn btn-dismiss-msg" title="Dismiss message" aria-label="Remove message">×</button>` : ""}
      </div>
    </div>
    <span class="msg-text msg-body">${escapeHtml(text)}</span>
  `;
  if (isDismissible) {
    const collapseBtn = div.querySelector(".btn-collapse-msg");
    collapseBtn.addEventListener("click", () => {
      const collapsed = div.classList.toggle("collapsed");
      collapseBtn.textContent = collapsed ? "+" : "−";
    });
    div.querySelector(".btn-dismiss-msg").addEventListener("click", () => {
      div.remove();
      updateClearErrorsVisibility();
    });
  }
  transcriptLog.appendChild(div);
  pruneChildNodes(transcriptLog, MAX_TRANSCRIPT_NODES, true);
  transcriptLog.scrollTop = transcriptLog.scrollHeight;
  updateClearErrorsVisibility();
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
  traceTotal += 1;
  traceCount.textContent = String(traceTotal);
  const div = document.createElement("div");
  div.className = "trace-card";
  div.innerHTML = `
    <div class="trace-head">
      <div><strong>${escapeHtml(trace.tool)}</strong> • <code>${escapeHtml(trace.tier)}</code> •
      <span>${escapeHtml(trace.outcome)}</span> (${trace.latency_ms} ms)</div>
      <button type="button" class="msg-btn btn-dismiss-trace" title="Remove trace" aria-label="Remove trace">×</button>
    </div>
    <details class="trace-details" open>
      <summary>Scrubbed Payload JSON</summary>
      <pre>${escapeHtml(JSON.stringify(trace.result, null, 2))}</pre>
    </details>
  `;
  div.querySelector(".btn-dismiss-trace").addEventListener("click", () => {
    div.remove();
    traceTotal = Math.max(0, toolTraceLog.children.length);
    traceCount.textContent = String(traceTotal);
  });
  toolTraceLog.prepend(div);
  pruneChildNodes(toolTraceLog, MAX_TRACE_NODES, false);
  if (trace.investigation) {
    renderInvestigationReport(trace.investigation);
    if (!trace.staged_diff) switchTab("trace");
  }
  if (trace.staged_diff) {
    renderStagedDiff(trace.staged_diff);
    switchTab("tca");
  }
  if (trace.tool === "query_es9_logs") loadLogs();
  if (trace.tool === "check_hsm_cert") loadCerts();
  loadAudit();
}

function renderInvestigationReport(inv) {
  agentReasoningBox.classList.remove("hidden");
  const isRollback = inv.scenario_detected === "canary_nvm_regression";
  const badgeClass = isRollback ? "tag-red" : "tag-sage";
  const candsHtml = (inv.candidates_evaluated || [])
    .map(
      (c) => `
      <div class="cand-card ${c.passed ? "pass" : "fail"}">
        <div><strong>${escapeHtml(c.template_id)}</strong> • Score ${c.score}/100 • ${c.passed ? "PASSED DRY-RUN" : "REJECTED"}</div>
        <div style="margin-top:4px;">${escapeHtml((c.rejection_reasons && c.rejection_reasons[0]) || (c.checks && c.checks[0]) || "")}</div>
        ${c.warnings && c.warnings.length ? `<div style="margin-top:3px;color:#9a3412;">⚠ ${escapeHtml(c.warnings[0])}</div>` : ""}
      </div>`
    )
    .join("");
  const stepsHtml = (inv.steps || [])
    .map(
      (s) => `
      <div class="step-item">
        <div><strong>STEP ${s.step_no} • ${escapeHtml(s.phase)}</strong> • <code>${escapeHtml(s.tool_used)}</code></div>
        <div><em>Hypothesis:</em> ${escapeHtml(s.hypothesis)}</div>
        <div><em>Observation:</em> ${escapeHtml(s.observation)}</div>
        <div><em>Decision:</em> <strong>${escapeHtml(s.decision)}</strong></div>
      </div>`
    )
    .join("");
  const riskHtml = (inv.compound_risks || []).length
    ? `<div class="risk-banner"><strong>Compound Risk Detected:</strong> ${escapeHtml(inv.compound_risks.join(" | "))}</div>`
    : "";

  agentReasoningBox.innerHTML = `
    <div class="agent-plan-head">
      <div><strong>Autonomous Agent Investigation</strong> • <code>${escapeHtml(inv.scenario_detected)}</code></div>
      <span class="tag ${badgeClass}">${escapeHtml(inv.recommended_action)}</span>
    </div>
    <div><strong>Goal:</strong> ${escapeHtml(inv.goal)}</div>
    <div style="margin-top:4px;"><strong>Blast Radius:</strong> ${escapeHtml(inv.blast_radius_summary)}</div>
    <div style="margin-top:4px;"><strong>Plan:</strong> ${escapeHtml(inv.executive_summary)}</div>
    ${riskHtml}
    <div class="step-timeline">${stepsHtml}</div>
    ${candsHtml ? `<div><strong>Counter-Factual Dry-Run Tournament:</strong><div class="candidate-grid">${candsHtml}</div></div>` : ""}
    <div class="confirm-actions">
      ${inv.staged_diff ? `<button type="button" class="btn btn-primary btn-sm" id="btnInvToMfa">Open Staged Patch in MFA Gate (Tab 2) →</button>` : ""}
      ${(inv.compound_risks || []).length ? `<button type="button" class="btn btn-outline btn-sm" id="btnInvToCerts">Rotate Expiring Cert (Tab 3) →</button>` : ""}
    </div>
  `;
  const mfaBtn = document.getElementById("btnInvToMfa");
  if (mfaBtn && inv.staged_diff) {
    mfaBtn.addEventListener("click", () => {
      renderStagedDiff(inv.staged_diff);
      switchTab("tca");
    });
  }
  const certBtn = document.getElementById("btnInvToCerts");
  if (certBtn) certBtn.addEventListener("click", () => switchTab("security"));
}

function renderStagedDiff(diff) {
  currentStagingId = diff.staging_id;
  const released = diff.status === "RELEASED";
  if (released) currentReleasedTemplateId = diff.target_template_id;

  stagedCard.className = "";
  stagedCard.innerHTML = `
    <table class="diff-table">
      <thead><tr><th>TCA Parameter</th><th>Source (${escapeHtml(diff.source_template_id)})</th><th>Staged (${escapeHtml(diff.target_template_id)})</th></tr></thead>
      <tbody>
        <tr><td>Target Circle</td><td>Karnataka / Source</td><td class="diff-changed">${escapeHtml(diff.target_circle)}</td></tr>
        <tr><td>eUICC Vendor</td><td>Source</td><td class="diff-changed">${escapeHtml(diff.target_vendor)}</td></tr>
        <tr><td>ECC Curve</td><td><code>${escapeHtml(diff.previous_curve)}</code></td><td class="diff-changed"><code>${escapeHtml(diff.new_curve)}</code></td></tr>
        <tr><td>TCA Spec / Mode</td><td>v3.3</td><td>v3.3 (SGP.32 eIM + 5G SA)</td></tr>
        <tr><td>Staging ID</td><td colspan="2"><code>${escapeHtml(diff.staging_id)}</code> • Status: <code id="stagedStatusCode">${escapeHtml(diff.status)}</code></td></tr>
        <tr><td>Diff SHA-256</td><td colspan="2"><code title="${escapeHtml(diff.diff_sha256)}">${escapeHtml(diff.diff_sha256.slice(0, 24))}...</code></td></tr>
      </tbody>
    </table>
  `;
  mfaBox.classList.remove("hidden");
  if (!released) {
    releaseResult.classList.add("hidden");
    gateStatusTag.textContent = "AWAITING L2 MFA";
    gateStatusTag.className = "tag tag-red has-tooltip";
    setActiveStep(3);
  } else {
    gateStatusTag.textContent = "RELEASED (MFA VERIFIED)";
    gateStatusTag.className = "tag tag-unlocked has-tooltip";
  }
}

function updateStandbyTag() {
  wsDot.classList.remove("live");
  if (geminiConfigured) {
    if (geminiBackend === "vertexai") {
      const regionLabel = vertexAiLocation || "asia-south1";
      wsStateTag.textContent = "Vertex AI (Standby)";
      wsStateTag.className = "tag tag-sage has-tooltip";
      wsStateTag.dataset.tooltip =
        `Vertex AI Enterprise Gemini Live (${regionLabel}) authenticated via GCP Workload Identity ADC. WebSocket /ws/voice stays in standby until you click 'Start Live Mic' or send a prompt.`;
    } else {
      wsStateTag.textContent = "Ready (Standby)";
      wsStateTag.className = "tag tag-sage has-tooltip";
      wsStateTag.dataset.tooltip =
        "Gemini 3.8 Live API key is configured. WebSocket /ws/voice stays in standby until you click 'Start Live Mic' or send a prompt, saving idle session quota.";
    }
  } else {
    wsStateTag.textContent = geminiBackend === "vertexai" ? "No Vertex Project" : "No API Key";
    wsStateTag.className = "tag tag-amber has-tooltip";
    wsStateTag.dataset.tooltip =
      geminiBackend === "vertexai"
        ? "USE_VERTEXAI=true is enabled, but VERTEXAI_PROJECT is unset. Set VERTEXAI_PROJECT in .env/Cloud Run or use 'Run Guided 4-Turn Demo' offline."
        : "GEMINI_API_KEY is not set in .env (or enable USE_VERTEXAI=true). Add credentials for live voice, or use 'Run Guided 4-Turn Demo' and Tabs 1-3 offline.";
  }
}

async function loadHealth() {
  const { ok, data: h } = await fetchJsonSafe("/health");
  if (!ok) return;
  geminiConfigured = Boolean(h.gemini_configured);
  geminiBackend = h.gemini_backend || "developer_api";
  vertexAiLocation = h.vertexai_location || null;
  document.getElementById("regionBadge").textContent = `${h.gcp_region} • Zero-PII (${h.rspm_mode})`;
  if (!ws || ws.readyState !== WebSocket.OPEN) {
    updateStandbyTag();
  }
}

async function loadLogs() {
  const circle = document.getElementById("filterCircle").value;
  const vendor = document.getElementById("filterVendor").value;
  const status = document.getElementById("filterStatus").value;
  const qs = new URLSearchParams({ limit: "30" });
  if (circle) qs.set("circle", circle);
  if (vendor) qs.set("vendor", vendor);
  if (status) qs.set("status", status);

  const { ok, data } = await fetchJsonSafe(`/api/logs?${qs.toString()}`);
  if (!ok) return;
  const logs = (data.logs || []).slice(0, MAX_LOG_ROWS);

  const failedMh = logs.filter((l) => l.status === "FAILED" && l.circle === "Maharashtra");
  const nvmFail = failedMh.some((l) => l.error_code === "8.2.4");
  const verifiedPass = logs.some((l) => l.log_id.startsWith("es9_ver_") && l.status === "SUCCESS");

  if (verifiedPass) {
    incidentBadge.textContent = "INC-MH-811 • RESOLVED (Verified)";
    incidentBadge.className = "incident-pill incident-resolved has-tooltip tooltip-left";
    rcaCallout.className = "rca-callout resolved";
    rcaCallout.innerHTML = `<div><strong>Fix Verified on ES9+ Simulator:</strong> Patched template <code>${escapeHtml(currentReleasedTemplateId || "MA_5G_IOT_VENDORX_V3")}</code> succeeded with <code>brainpoolP256r1</code> over GSMA CI mTLS.</div>`;
    setActiveStep(5);
  } else if (nvmFail) {
    incidentBadge.textContent = `INC-MH-824 • CANARY NVM REGRESSION`;
    incidentBadge.className = "incident-pill incident-open has-tooltip tooltip-left";
    rcaCallout.className = "rca-callout";
    rcaCallout.innerHTML = `
      <div><strong>Canary Regression (Error 8.2.4):</strong> <code>MH_5G_HEAVY_V4</code> exceeds eUICC free NVM (18KB &lt; 34KB). Forward curve patch unsafe—run Autonomous Plan for rollback analysis.</div>
      <button class="btn btn-sage btn-sm" id="btnRcaAutonomous">Run Autonomous Plan →</button>
    `;
    document.getElementById("btnRcaAutonomous").addEventListener("click", () => runAutonomousInvestigationFlow());
  } else if (failedMh.length > 0) {
    incidentBadge.textContent = `INC-MH-811 • ACTIVE OUTAGE (${failedMh.length} Failed)`;
    incidentBadge.className = "incident-pill incident-open has-tooltip tooltip-left";
    rcaCallout.className = "rca-callout";
    rcaCallout.innerHTML = `
      <div><strong>Root Cause (Error 8.1.1):</strong> Vendor X eUICC OS <code>v4.2-IoT</code> rejects <code>secp256r1</code> on <code>MH_IOT_V2</code> and requires <code>brainpoolP256r1</code>.</div>
      <button class="btn btn-primary btn-sm" id="btnQuickFix">Stage Brainpool Patch →</button>
    `;
    document.getElementById("btnQuickFix").addEventListener("click", () => quickStagePatch());
  } else {
    incidentBadge.textContent = "NOC TELEMETRY • NOMINAL";
    incidentBadge.className = "incident-pill incident-resolved has-tooltip tooltip-left";
    rcaCallout.className = "rca-callout resolved";
    rcaCallout.innerHTML = `<div><strong>No active failures</strong> matching the current filter.</div>`;
  }

  logsTableBody.innerHTML = logs
    .map((l) => {
      const ist = new Date(l.timestamp_utc).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata", hour12: false });
      const badge = l.status === "FAILED"
        ? `<span class="tag tag-red">FAILED ${escapeHtml(l.error_code || "")}</span>`
        : `<span class="tag tag-sage">SUCCESS</span>`;
      const actionBtn = l.status === "FAILED"
        ? `<button class="btn btn-outline btn-sm btn-fix-row" data-circle="${escapeHtml(l.circle)}" data-vendor="${escapeHtml(l.vendor)}">Fix Curve →</button>`
        : `<code>${escapeHtml(l.subscriber_ref)}</code>`;
      return `
        <tr>
          <td data-label="Time (IST)"><code>${ist}</code></td>
          <td data-label="Interface"><span>${escapeHtml(l.interface)} <small>${escapeHtml(l.sgp_mode)}</small></span></td>
          <td data-label="Circle / Vendor"><span>${escapeHtml(l.circle)} • <small>${escapeHtml(l.vendor)} (${escapeHtml(l.euicc_os_version)})</small></span></td>
          <td data-label="Template"><code>${escapeHtml(l.template_id)}</code></td>
          <td data-label="Status">${badge}</td>
          <td data-label="Scrubbed Detail">${escapeHtml(l.error_detail)}</td>
          <td data-label="Action">${actionBtn}</td>
        </tr>
      `;
    })
    .join("");

  document.querySelectorAll(".btn-fix-row").forEach((btn) => {
    btn.addEventListener("click", () => quickStagePatch(btn.dataset.circle, btn.dataset.vendor));
  });
}

async function loadTemplates() {
  const { ok, data } = await fetchJsonSafe("/api/templates");
  if (!ok) return;
  const tpls = data.templates || [];
  const select = document.getElementById("srcTemplateSelect");
  const prev = select.value || "KA_5G_SA_V3";
  select.innerHTML = tpls
    .map((t) => `<option value="${escapeHtml(t.template_id)}">${escapeHtml(t.template_id)} (${escapeHtml(t.ecc_curve)})</option>`)
    .join("");
  if ([...select.options].some((o) => o.value === prev)) select.value = prev;

  document.getElementById("templateCatalog").innerHTML = tpls
    .map(
      (t) => `
      <div class="catalog-item">
        <div><strong>${escapeHtml(t.template_id)}</strong> • ${escapeHtml(t.circle)} / ${escapeHtml(t.vendor)} • <code>${escapeHtml(t.ecc_curve)}</code></div>
        <button class="btn btn-secondary btn-sm btn-test-tpl" data-tpl="${escapeHtml(t.template_id)}">Test ES9+</button>
      </div>`
    )
    .join("");

  document.querySelectorAll(".btn-test-tpl").forEach((b) => {
    b.addEventListener("click", () => runVerificationDownload(b.dataset.tpl));
  });
}

async function loadCerts() {
  const { ok, data } = await fetchJsonSafe("/api/certs");
  if (!ok) return;
  const certs = data.certificates || [];
  document.getElementById("certsGrid").innerHTML = certs
    .map(
      (c) => `
      <div class="cert-card ${c.warning ? "warn" : ""}">
        <div><strong>${escapeHtml(c.cert_alias)}</strong></div>
        <div>Keystore: ${escapeHtml(c.keystore_type)} • Curve: <code>${escapeHtml(c.ecc_curve)}</code></div>
        <div>Issuer: ${escapeHtml(c.issuer)} • Remaining: <strong>${c.days_remaining} days</strong></div>
        ${
          c.warning
            ? `<div style="margin-top:6px;color:#9a3412;">${escapeHtml(c.warning)}</div>
               <button class="btn btn-primary btn-sm mt-12 btn-rotate-cert" data-alias="${escapeHtml(c.cert_alias)}">Rotate Certificate (+180d)</button>`
            : `<div style="margin-top:6px;"><span class="tag tag-sage">Healthy • mTLS Ready</span></div>`
        }
      </div>`
    )
    .join("");

  document.querySelectorAll(".btn-rotate-cert").forEach((b) => {
    b.addEventListener("click", async () => {
      await withButtonLoading(b, "Rotating...", async () => {
        const { ok } = await fetchJsonSafe(`/api/certs/${encodeURIComponent(b.dataset.alias)}/rotate`, { method: "POST" });
        if (!ok) return;
        await loadCerts();
        await loadAudit();
      });
    });
  });
}

async function loadAudit() {
  const { ok, data } = await fetchJsonSafe("/api/audit?limit=25");
  if (!ok) return;
  const label = data.chain_valid ? "VERIFIED" : "BROKEN";
  const total = data.total_records ?? data.count;
  auditBadge.textContent = `CERT-In Chain: ${label} (${total})`;
  auditBadge.dataset.tooltip = `CERT-In (2022) Hash-Chain Status: Verifies SHA-256 tamper-evident prev_hash linkage across append-only UTC+IST audit logs in certin_audit.sqlite. Total chained records: ${total} (showing latest ${data.count}). Click to inspect Tab 3 Audit Log.`;
  auditIntegrityTag.textContent = `SHA-256 Chain: ${label} (${total} total)`;
  document.getElementById("auditTableBody").innerHTML = (data.records || [])
    .slice()
    .reverse()
    .map(
      (r) => `
      <tr>
        <td data-label="Seq"><code>#${r.seq}</code></td>
        <td data-label="IST Time"><code>${escapeHtml(r.timestamp_ist.slice(11, 19))} IST</code></td>
        <td data-label="Tier"><code>${escapeHtml(r.tier)}</code></td>
        <td data-label="Actor">${escapeHtml(r.actor)}</td>
        <td data-label="Action"><strong>${escapeHtml(r.action)}</strong></td>
        <td data-label="Outcome">${escapeHtml(r.outcome)}</td>
        <td data-label="Entry SHA-256"><code>${escapeHtml(r.entry_hash.slice(0, 12))}...</code></td>
      </tr>`
    )
    .join("");
}

async function stagePatch(sourceId, circle, vendor, curve) {
  clearInlineError(stageFormError);
  if (!circle || circle.length < 2 || !vendor || vendor.length < 2) {
    showInlineError(stageFormError, "Circle and eUICC vendor must each be at least 2 characters.");
    return null;
  }
  const t0 = performance.now();
  const { ok, data } = await fetchJsonSafe("/api/staged", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      source_template_id: sourceId,
      target_circle: circle,
      target_vendor: vendor,
      target_curve: curve,
    }),
  });
  if (!ok) {
    const errMsg = data.detail || "Failed to stage patch";
    showInlineError(stageFormError, errMsg);
    appendTranscript("error", "Staging", errMsg);
    return null;
  }
  const ms = Math.round(performance.now() - t0);
  appendTrace({ tool: "stage_profile_diff", tier: "TIER2_SPOKEN_READBACK_STAGE", outcome: "STAGED", latency_ms: ms, result: data, staged_diff: data.staged_diff });
  return data.staged_diff;
}

async function quickStagePatch(circle = "Maharashtra", vendor = "Vendor X") {
  document.getElementById("targetCircleInput").value = circle;
  document.getElementById("targetVendorInput").value = vendor;
  document.getElementById("targetCurveSelect").value = "brainpoolP256r1";
  await stagePatch(document.getElementById("srcTemplateSelect").value || "KA_5G_SA_V3", circle, vendor, "brainpoolP256r1");
}

async function runVerificationDownload(templateId) {
  const { ok, data } = await fetchJsonSafe("/api/smdp/verify-download", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ template_id: templateId }),
  });
  if (ok && data.log) {
    appendTranscript(
      data.log.status === "SUCCESS" ? "model" : "error",
      "ES9+ Verification",
      `${data.log.template_id}: ${data.log.status} — ${data.log.error_detail}`
    );
    await loadLogs();
    await loadAudit();
    if (data.log.status === "SUCCESS") {
      resolutionConfirmBox.classList.remove("hidden");
      resolutionConfirmBox.innerHTML = `
        <div><strong>Outage Resolution Confirmed (INC-MH-811):</strong> Verified <code>${escapeHtml(data.log.template_id)}</code> download cleanly and sealed event in CERT-In audit chain.</div>
        <div class="confirm-actions">
          <button type="button" class="btn btn-sage btn-sm" id="btnViewResolvedLogs">View Resolved Logs (Tab 1)</button>
          <button type="button" class="btn btn-outline btn-sm" id="btnViewAuditConfirm">Inspect CERT-In Audit (Tab 3)</button>
        </div>
      `;
      document.getElementById("btnViewResolvedLogs").addEventListener("click", () => switchTab("logs"));
      document.getElementById("btnViewAuditConfirm").addEventListener("click", () => switchTab("security"));
    } else {
      switchTab("logs");
    }
  }
}

document.getElementById("stageForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const btn = document.getElementById("btnStagePatch");
  await withButtonLoading(btn, "Staging Diff...", async () => {
    await stagePatch(
      document.getElementById("srcTemplateSelect").value,
      document.getElementById("targetCircleInput").value.trim(),
      document.getElementById("targetVendorInput").value.trim(),
      document.getElementById("targetCurveSelect").value
    );
  });
});

document.getElementById("btnApproveMfa").addEventListener("click", async () => {
  if (!currentStagingId) return;
  const pinInput = document.getElementById("mfaPinInput");
  const pin = pinInput.value.trim();
  clearInlineError(mfaFormError, pinInput);
  if (pin.length < 4) {
    showInlineError(mfaFormError, "Enter a valid 4–16 character L2 MFA PIN (demo: 258096).", pinInput);
    return;
  }
  const btn = document.getElementById("btnApproveMfa");
  const res = await withButtonLoading(btn, "Signing HSM...", () =>
    fetchJsonSafe("/api/hitl/approve", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ staging_id: currentStagingId, mfa_pin: pin, execute_immediately: true }),
    })
  );
  const { ok, data } = res;
  if (!ok) {
    const rawDetail = data.detail || "MFA denied";
    const errMsg = rawDetail.includes("not found")
      ? `${rawDetail} — instance restarted or diff expired. Click 'Stage Patch in Sandbox (Tier 2)' to re-stage cleanly.`
      : rawDetail;
    showInlineError(mfaFormError, errMsg, pinInput);
    appendTranscript("error", "Tier-3 MFA", errMsg);
    return;
  }
  currentReleasedTemplateId = data.release.target_template_id;
  gateStatusTag.textContent = "RELEASED (MFA VERIFIED)";
  gateStatusTag.className = "tag tag-unlocked has-tooltip";
  const statusEl = document.getElementById("stagedStatusCode");
  if (statusEl) statusEl.textContent = "RELEASED";
  setActiveStep(4);

  releaseResult.classList.remove("hidden");
  releaseResult.innerHTML = `
    <div><strong>ES2+ Order ID:</strong> <code>${escapeHtml(data.release.es2_release_order_id)}</code></div>
    <div><strong>Keystore:</strong> <code>${escapeHtml(data.release.keystore_used)}</code></div>
    <div><strong>ECDSA Sig:</strong> <code>${escapeHtml(data.release.signature_hex.slice(0, 32))}...</code></div>
    <button class="btn btn-sage btn-sm mt-12" id="btnVerifyNow">Run Post-Patch ES9+ Verification Download</button>
  `;
  const verifyBtn = document.getElementById("btnVerifyNow");
  verifyBtn.addEventListener("click", () =>
    withButtonLoading(verifyBtn, "Verifying ES9+...", () => runVerificationDownload(currentReleasedTemplateId))
  );
  appendTrace({ tool: "sign_and_release_profile", tier: "TIER3_HARD_MFA_SIGN", outcome: "RELEASED", latency_ms: 12, result: data.release });
  await loadTemplates();
  await loadAudit();
});

// --- Audio Helpers: Dedicated 24kHz Playback + Hardware->16kHz Resampled Mic ---
function ensurePlayCtx() {
  if (!playCtx || playCtx.state === "closed") {
    playCtx = new (window.AudioContext || window.webkitAudioContext)({ sampleRate: 24000 });
  }
  if (playCtx.state === "suspended") playCtx.resume();
  return playCtx;
}

function playPcm24k(b64) {
  const ctx = ensurePlayCtx();
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  const view = new Int16Array(bytes.buffer);
  const float32 = new Float32Array(view.length);
  for (let i = 0; i < view.length; i++) float32[i] = view[i] / 32768.0;

  const buf = ctx.createBuffer(1, float32.length, 24000);
  buf.getChannelData(0).set(float32);
  const src = ctx.createBufferSource();
  src.buffer = buf;
  src.connect(ctx.destination);
  const startAt = Math.max(ctx.currentTime, nextPlayTime);
  src.start(startAt);
  nextPlayTime = startAt + buf.duration;
}

function clearAudioQueue() {
  if (playCtx) nextPlayTime = playCtx.currentTime;
}

function downsampleTo16k(buffer, inputRate) {
  if (inputRate === 16000) return buffer;
  const ratio = inputRate / 16000;
  const newLen = Math.floor(buffer.length / ratio);
  const out = new Float32Array(newLen);
  for (let i = 0; i < newLen; i++) {
    const pos = i * ratio;
    const idx = Math.floor(pos);
    const frac = pos - idx;
    const s0 = buffer[idx] || 0;
    const s1 = buffer[Math.min(idx + 1, buffer.length - 1)] || 0;
    out[i] = s0 + (s1 - s0) * frac;
  }
  return out;
}

function bytesToBase64(uint8) {
  let binary = "";
  const chunk = 8192;
  for (let i = 0; i < uint8.length; i += chunk) {
    binary += String.fromCharCode.apply(null, uint8.subarray(i, i + chunk));
  }
  return btoa(binary);
}

function connectWebSocket() {
  return new Promise((resolve, reject) => {
    if (ws && ws.readyState === WebSocket.OPEN) return resolve(ws);
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    wsStateTag.textContent = "Connecting...";
    wsStateTag.className = "tag tag-amber has-tooltip";
    ws = new WebSocket(`${proto}//${location.host}/ws/voice`);
    ws.onopen = () => {
      wsDot.classList.add("live");
      wsStateTag.textContent = "Live WSS";
      wsStateTag.className = "tag tag-sage has-tooltip";
      wsStateTag.dataset.tooltip =
        "Active bidirectional WebSocket (/ws/voice) streaming 16kHz/24kHz PCM and tool calls with Gemini 3.8 Live.";
      resolve(ws);
    };
    ws.onerror = (e) => {
      updateStandbyTag();
      reject(e);
    };
    ws.onclose = () => {
      updateStandbyTag();
    };
    ws.onmessage = (ev) => {
      let msg = null;
      try {
        msg = JSON.parse(ev.data);
      } catch {
        appendTranscript("error", "WebSocket", "Received malformed frame from backend relay.");
        return;
      }
      if (msg.type === "session_ready") {
        appendTranscript("model", "System", `Connected to Gemini 3.8 Live (${msg.correlation_id})`);
      } else if (msg.type === "audio") {
        playPcm24k(msg.data_b64);
      } else if (msg.type === "barge_in") {
        clearAudioQueue();
        activeModelBubble = null;
        appendTranscript("barge", "Barge-In", "Playback cleared on user interruption.");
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
        latencyBadge.textContent = `Audio Latency: ${msg.ms} ms`;
      } else if (msg.type === "error") {
        appendTranscript("error", "Error", msg.message);
        if (voicePanelBody.classList.contains("collapsed")) {
          voicePanelBody.classList.remove("collapsed");
          btnToggleVoicePanel.textContent = "−";
          btnToggleVoicePanel.setAttribute("aria-expanded", "true");
        }
      }
    };
  });
}

document.getElementById("btnStartMic").addEventListener("click", async () => {
  try {
    ensurePlayCtx();
    await connectWebSocket();
    micCtx = new (window.AudioContext || window.webkitAudioContext)();
    micStream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
    const src = micCtx.createMediaStreamSource(micStream);
    scriptNode = micCtx.createScriptProcessor(4096, 1, 1);
    const silentGain = micCtx.createGain();
    silentGain.gain.value = 0;

    scriptNode.onaudioprocess = (e) => {
      if (!ws || ws.readyState !== WebSocket.OPEN) return;
      const raw = e.inputBuffer.getChannelData(0);

      // Compute RMS level for meter & Echo Guard
      let sum = 0;
      for (let i = 0; i < raw.length; i++) sum += raw[i] * raw[i];
      const rms = Math.sqrt(sum / raw.length);
      micMeterFill.style.width = `${Math.min(100, Math.round(rms * 650))}%`;

      const aiSpeaking = playCtx && playCtx.currentTime < nextPlayTime + 0.35;
      if (echoGuardToggle.checked && aiSpeaking) {
        micStatusText.textContent = "AI speaking (Echo Guard)";
        return;
      }
      micStatusText.textContent = rms > 0.012 ? "Speaking..." : "Listening";

      if (rms > 0.012) {
        wasSpeaking = true;
        if (silenceTimer) {
          clearTimeout(silenceTimer);
          silenceTimer = null;
        }
      } else if (wasSpeaking && !silenceTimer) {
        silenceTimer = setTimeout(() => {
          wasSpeaking = false;
          silenceTimer = null;
          if (ws && ws.readyState === WebSocket.OPEN) {
            ws.send(JSON.stringify({ type: "audio_end" }));
          }
        }, 850);
      }

      const downsampled = downsampleTo16k(raw, micCtx.sampleRate);
      const pcm = new Int16Array(downsampled.length);
      for (let i = 0; i < downsampled.length; i++) {
        const s = Math.max(-1, Math.min(1, downsampled[i]));
        pcm[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
      }
      ws.send(JSON.stringify({ type: "audio", data_b64: bytesToBase64(new Uint8Array(pcm.buffer)) }));
    };

    src.connect(scriptNode);
    scriptNode.connect(silentGain);
    silentGain.connect(micCtx.destination);
    document.getElementById("btnStartMic").disabled = true;
    document.getElementById("btnStopMic").disabled = false;
    micStatusText.textContent = "Listening";
  } catch (err) {
    appendTranscript("error", "Mic", String(err));
  }
});

document.getElementById("btnStopMic").addEventListener("click", () => {
  if (scriptNode) scriptNode.disconnect();
  if (micStream) micStream.getTracks().forEach((t) => t.stop());
  if (micCtx && micCtx.state !== "closed") micCtx.close();
  if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "audio_end" }));
  micMeterFill.style.width = "0%";
  micStatusText.textContent = "Mic idle";
  document.getElementById("btnStartMic").disabled = false;
  document.getElementById("btnStopMic").disabled = true;
});

document.getElementById("btnInterrupt").addEventListener("click", () => {
  clearAudioQueue();
  activeModelBubble = null;
  appendTranscript("barge", "Muted", "Cleared active AI audio playback.");
});

async function sendPromptText(text) {
  if (!text) return;
  activeUserBubble = null;
  activeModelBubble = null;
  appendTranscript("user", "Engineer", text);
  ensurePlayCtx();
  await connectWebSocket();
  ws.send(JSON.stringify({ type: "text", text }));
}

document.getElementById("textForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const input = document.getElementById("textInput");
  const text = input.value.trim();
  input.value = "";
  await sendPromptText(text);
});

document.querySelectorAll(".chip").forEach((chip) => {
  chip.addEventListener("click", () => sendPromptText(chip.dataset.prompt));
});

async function runAutonomousInvestigationFlow(
  goal = "Maharashtra activations dropped in the last 30 mins — isolate blast radius, correlate HSM certs, dry-run candidates, and prepare a safe recovery plan."
) {
  setActiveStep(1);
  appendTranscript("user", "Goal (Autonomous Agent)", goal);
  const btn = document.getElementById("btnRunAutonomous");
  await withButtonLoading(btn, "Investigating...", async () => {
    const t0 = performance.now();
    const { ok, data } = await fetchJsonSafe("/api/agent/investigate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ goal, auto_stage: true }),
    });
    if (!ok || !data.investigation) return;
    const inv = data.investigation;
    const ms = Math.round(performance.now() - t0);
    renderInvestigationReport(inv);
    if (inv.staged_diff) renderStagedDiff(inv.staged_diff);
    appendTrace({
      tool: "run_autonomous_investigation",
      tier: "TIER2_SPOKEN_READBACK_STAGE",
      outcome: inv.recommended_action,
      latency_ms: ms,
      result: inv,
      investigation: inv,
      staged_diff: inv.staged_diff,
    });
    // Override auto-switch to Tab 2 if user just clicked Autonomous Plan so they see the full Reasoning Timeline first!
    switchTab("trace");
    appendTranscript("model", "Autonomous Agent", inv.executive_summary);
    await loadAudit();
  });
}

document.getElementById("btnRunAutonomous").addEventListener("click", () => runAutonomousInvestigationFlow());

document.getElementById("btnApplyScenario").addEventListener("click", async () => {
  const scenario = document.getElementById("scenarioSelect").value;
  const btn = document.getElementById("btnApplyScenario");
  await withButtonLoading(btn, "Loading...", async () => {
    const { ok, data } = await fetchJsonSafe("/api/smdp/scenario", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ scenario }),
    });
    if (!ok) return;
    appendTranscript("barge", "Simulator Scenario", `Switched active outage telemetry to: ${data.title}`);
    await loadLogs();
    await loadAudit();
  });
});

document.getElementById("btnRunDemo").addEventListener("click", async () => {
  setActiveStep(1);
  appendTranscript("user", "Turn 1 (Hinglish + Noise)", "Bhai, Maharashtra SGP.32 IoT profiles download kyun fail ho rahe hain?");
  const t0 = performance.now();
  await loadLogs();
  appendTrace({ tool: "query_es9_logs", tier: "TIER1_AUTO_READ", outcome: "SUCCESS", latency_ms: Math.round(performance.now() - t0), result: { circle: "Maharashtra", status: "FAILED" } });

  setActiveStep(2);
  appendTranscript("barge", "Turn 2 (Barge-In)", "Ruko — sirf Vendor X dikhao aur Karnataka template clone karke Brainpool curve stage karo.");
  const diff = await stagePatch("KA_5G_SA_V3", "Maharashtra", "Vendor X", "brainpoolP256r1");
  if (diff) {
    appendTranscript("model", "Turn 3 (Spoken Read-Back)", `Staged ${diff.target_template_id} switching secp256r1 -> brainpoolP256r1. Enter L2 MFA PIN in Tab 2 to sign & verify.`);
  }
});

["filterCircle", "filterVendor", "filterStatus"].forEach((id) => {
  document.getElementById(id).addEventListener("change", loadLogs);
});
document.getElementById("btnRefreshLogs").addEventListener("click", loadLogs);

loadHealth();
loadLogs();
loadTemplates();
loadCerts();
loadAudit();
