let appConfig = null;
let selectedTierId = "ask";
let currentInvoice = null;

const SAMPLE_PROMPT =
  "Review this snippet & clause for risks: Contact founder@acme.kz or +7 701 555 1234. OPENAI_KEY=sk-proj1234567890abcdefghij. Agreement auto-renews annually unless canceled 60 days prior; provider may change pricing with 7 days email notice.";

let redactTimer = null;

function formatCounts(counts) {
  return Object.entries(counts || {})
    .map(([k, v]) => `${v} ${k.replace(/_/g, " ")}`)
    .join(", ");
}

async function refreshRedactPreview() {
  const banner = $("redact-banner");
  const enabled = $("chk-redact") && $("chk-redact").checked;
  const text = ($("prompt-input") && $("prompt-input").value) || "";
  if (!enabled || text.trim().length < 5) {
    hide(banner);
    return;
  }
  try {
    const res = await api("/api/redact-preview", {
      method: "POST",
      body: JSON.stringify({ text }),
    });
    if (res.total > 0) {
      banner.textContent = `Zero-Leak Redactor: will strip ${res.total} item(s) before Overpay (${formatCounts(res.counts)})`;
      show(banner);
    } else {
      hide(banner);
    }
  } catch {
    hide(banner);
  }
}

async function handleUploadedFile(file) {
  clearError("create-error");
  if (!file) return;
  const btn = $("btn-attach");
  const prev = btn.textContent;
  btn.disabled = true;
  btn.textContent = "Reading in RAM…";
  try {
    const fd = new FormData();
    fd.append("file", file);
    const resp = await fetch("/api/extract-file", { method: "POST", body: fd });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(data.detail || "File upload failed.");
    $("prompt-input").value = data.text;
    const banner = $("redact-banner");
    const extra = data.redacted_total > 0 ? ` · ${data.redacted_total} secret(s) detected` : "";
    banner.textContent = `Loaded ${data.meta.filename} (${data.meta.chars} chars) in RAM — never saved to disk${extra}`;
    show(banner);
  } catch (err) {
    showError("create-error", err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = prev;
  }
}

function $(id) { return document.getElementById(id); }
function show(el) { if (el) el.classList.remove("hidden"); }
function hide(el) { if (el) el.classList.add("hidden"); }

function escapeHtml(text) {
  return String(text)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function renderMarkdown(md) {
  const escaped = escapeHtml(md || "");
  const codeBlocks = [];
  const withPlaceholders = escaped.replace(/```[a-zA-Z0-9_-]*\n([\s\S]*?)```/g, (_, code) => {
    const idx = codeBlocks.length;
    codeBlocks.push(`<pre><code>${code.trimEnd()}</code></pre>`);
    return `@@CODEBLOCK_${idx}@@`;
  });

  const lines = withPlaceholders.split(/\r?\n/);
  const out = [];
  let inList = false;

  const inline = (line) => line
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/\*([^*]+)\*/g, "<em>$1</em>");

  for (const raw of lines) {
    const line = raw.trim();
    if (!line) {
      if (inList) { out.push("</ul>"); inList = false; }
      continue;
    }
    const blockMatch = line.match(/^@@CODEBLOCK_(\d+)@@$/);
    if (blockMatch) {
      if (inList) { out.push("</ul>"); inList = false; }
      out.push(codeBlocks[Number(blockMatch[1])]);
      continue;
    }
    if (line.startsWith("### ") || line.startsWith("## ")) {
      if (inList) { out.push("</ul>"); inList = false; }
      out.push(`<h3>${inline(line.replace(/^#{2,3}\s+/, ""))}</h3>`);
    } else if (line.startsWith("&gt; ")) {
      if (inList) { out.push("</ul>"); inList = false; }
      out.push(`<blockquote>${inline(line.slice(5))}</blockquote>`);
    } else if (line.startsWith("- ") || /^\d+\.\s+/.test(line)) {
      if (!inList) { out.push("<ul>"); inList = true; }
      out.push(`<li>${inline(line.replace(/^(-|\d+\.)\s+/, ""))}</li>`);
    } else {
      if (inList) { out.push("</ul>"); inList = false; }
      out.push(`<p>${inline(line)}</p>`);
    }
  }
  if (inList) out.push("</ul>");
  return out.join("\n");
}

function showError(id, msg) { const el = $(id); el.textContent = msg; show(el); }
function clearError(id) { const el = $(id); el.textContent = ""; hide(el); }

async function api(path, opts = {}) {
  const resp = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) throw new Error(data.detail || `Request failed (${resp.status})`);
  return data;
}

function switchTab(tab) {
  ["request", "api", "treasury"].forEach((t) => {
    const view = $(`view-${t}`);
    const btn = $(`tab-${t}`);
    if (t === tab) { show(view); btn.classList.add("active"); }
    else { hide(view); btn.classList.remove("active"); }
  });
  if (tab === "treasury") loadTreasury().catch(console.error);
}

function renderInvoice(inv) {
  currentInvoice = inv;
  show($("checkout-active"));
  clearError("checkout-error");

  const pill = $("invoice-status-pill");
  pill.textContent = inv.status;
  pill.className = "state-pill " + (inv.status === "completed" || inv.status === "paid" ? "is-ok" : "is-warn");

  $("qr-box").innerHTML = inv.qr_svg || "";
  $("inv-zec").textContent = `${Number(inv.price_zec).toFixed(6)} ZEC`;
  $("inv-fiat").textContent = `$${Number(inv.price_usd).toFixed(2)} · ${Math.round(inv.price_kzt)} ₸`;
  $("inv-id").textContent = inv.invoice_id;
  $("inv-memo").textContent = inv.memo_tag;
  $("inv-hash").textContent = inv.prompt_sha256 === "omitted" ? "omitted (zero-log)" : `${inv.prompt_sha256.slice(0, 16)}…`;
  $("inv-exp").textContent = inv.expires_at ? inv.expires_at.replace("T", " ").slice(0, 19) + " UTC" : "—";
  $("inv-uri").value = inv.zip321_uri;

  if (inv.status === "pending" && String(inv.address || "").endsWith("demo")) {
    showError("checkout-error", "Placeholder address in .env — replace ZCASH_MERCHANT_ADDRESS with a real Zcash address to scan with a wallet. You can still test with 'Simulate payment'.");
  }

  if (inv.status === "pending" || inv.status === "seen") {
    show($("pay-controls"));
    hide($("run-controls"));
    hide($("result-box"));
  } else if (inv.status === "paid") {
    hide($("pay-controls"));
    hide($("manual-pay-box"));
    show($("run-controls"));
    $("inv-pay-mode").textContent = inv.payment_mode || "verified";
    $("btn-run-ai").disabled = false;
    $("btn-run-ai").textContent = "Run via Overpay";
  } else {
    hide($("pay-controls"));
    hide($("manual-pay-box"));
    hide($("run-controls"));
  }
}

async function loadTreasury() {
  const data = await api("/api/treasury");
  $("kpi-rev-usd").textContent = `$${data.revenue_usd.toFixed(2)}`;
  $("kpi-rev-sub").textContent = `${data.revenue_zec.toFixed(6)} ZEC · ${Math.round(data.revenue_kzt)} ₸`;
  $("kpi-cost-usd").textContent = `$${data.inference_cost_usd.toFixed(4)}`;
  $("kpi-jobs-sub").textContent = `${data.completed_jobs} completed`;
  $("kpi-margin-usd").textContent = `$${data.net_margin_usd.toFixed(4)}`;
  $("kpi-ratio-sub").textContent = data.self_funding_ratio ? `Ratio: ${data.self_funding_ratio}×` : "Ratio: —";

  const cap = data.session_spend_cap_usd;
  const spent = data.inference_cost_usd;
  $("hero-cap").textContent = `$${spent.toFixed(2)} / $${cap.toFixed(2)}`;
  $("hero-cap-bar").style.width = `${cap > 0 ? Math.min(100, (spent / cap) * 100) : 0}%`;

  const credits = data.overpay_credits || {};
  if (credits.live && credits.core_balance_cents !== null) {
    $("kpi-credits").textContent = `$${(credits.core_balance_cents / 100).toFixed(2)}`;
    const runway = data.runway_jobs ? `~${data.runway_jobs} jobs runway` : "Core balance";
    $("kpi-credits-sub").textContent = credits.needs_reload ? "Low balance — reload" : runway;
    $("allowance-addr").textContent = credits.allowance_address || "Unavailable";
  } else {
    $("kpi-credits").textContent = "Demo";
    $("kpi-credits-sub").textContent = "Set OVERPAY_TOKEN";
    $("allowance-addr").textContent = "Not connected";
  }

  const tbody = $("jobs-tbody");
  if (!data.recent_jobs || data.recent_jobs.length === 0) {
    tbody.innerHTML = `<tr><td colspan="7" class="empty-cell">No invoices yet.</td></tr>`;
    return;
  }
  tbody.innerHTML = data.recent_jobs.map((j) => `
    <tr>
      <td><code>${escapeHtml(j.invoice_id)}</code></td>
      <td>${escapeHtml(j.tier_title)}</td>
      <td>${escapeHtml(j.status)}</td>
      <td>${escapeHtml(j.inference_mode || j.payment_mode || "—")}</td>
      <td class="num">$${Number(j.price_usd).toFixed(2)}</td>
      <td class="num">$${Number(j.inference_cost_usd).toFixed(4)}</td>
      <td class="num">$${Number(j.net_margin_usd).toFixed(4)}</td>
    </tr>
  `).join("");
}

async function init() {
  appConfig = await api("/api/config");
  const opEl = $("badge-overpay");
  opEl.textContent = appConfig.overpay_live ? "Overpay live" : "Demo mode";
  opEl.className = "status-pill " + (appConfig.overpay_live ? "is-live" : "is-sim");
  $("badge-network").textContent = appConfig.zecd_live ? `${appConfig.network} · zecd live` : `${appConfig.network}`;
  const askTier = (appConfig.tiers || []).find((t) => t.id === "ask") || appConfig.tiers[0];
  const priceText = askTier ? `$${askTier.price_usd.toFixed(2)} (~${Math.round(askTier.price_kzt)} ₸)` : "$0.02";
  $("badge-rates").textContent = `${priceText} per call · 1 ZEC = $${appConfig.rates.zec_usd.toFixed(0)}`;
  if (!appConfig.demo_mode) hide($("btn-demo-pay"));
  await loadTreasury();
}

$("tab-request").onclick = () => switchTab("request");
$("tab-api").onclick = () => switchTab("api");
$("tab-treasury").onclick = () => switchTab("treasury");

$("btn-sample").onclick = () => {
  $("prompt-input").value = SAMPLE_PROMPT;
  refreshRedactPreview();
};

$("btn-attach").onclick = () => $("file-input").click();
$("file-input").onchange = (e) => {
  const file = e.target.files && e.target.files[0];
  handleUploadedFile(file);
  e.target.value = "";
};

const promptEl = $("prompt-input");
promptEl.addEventListener("input", () => {
  clearTimeout(redactTimer);
  redactTimer = setTimeout(refreshRedactPreview, 250);
});
$("chk-redact").addEventListener("change", refreshRedactPreview);

promptEl.addEventListener("dragover", (e) => {
  e.preventDefault();
  promptEl.classList.add("drag-over");
});
promptEl.addEventListener("dragleave", () => promptEl.classList.remove("drag-over"));
promptEl.addEventListener("drop", (e) => {
  e.preventDefault();
  promptEl.classList.remove("drag-over");
  const file = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
  if (file) handleUploadedFile(file);
});

$("btn-create").onclick = async () => {
  clearError("create-error");
  const prompt = $("prompt-input").value.trim();
  if (prompt.length < 5) { showError("create-error", "Enter at least 5 characters."); return; }
  $("btn-create").disabled = true;
  try {
    const inv = await api("/api/invoices", {
      method: "POST",
      body: JSON.stringify({
        tier_id: selectedTierId,
        prompt,
        no_hash: $("chk-no-hash").checked,
        redact_secrets: $("chk-redact").checked,
      }),
    });
    renderInvoice(inv);
    $("checkout-active").scrollIntoView({ behavior: "smooth", block: "nearest" });
  } catch (err) {
    showError("create-error", err.message);
  } finally {
    $("btn-create").disabled = false;
  }
};

$("btn-copy-uri").onclick = async () => {
  try {
    await navigator.clipboard.writeText($("inv-uri").value);
    $("btn-copy-uri").textContent = "Copied";
    setTimeout(() => ($("btn-copy-uri").textContent = "Copy"), 1200);
  } catch {}
};

$("btn-toggle-manual").onclick = () => $("manual-pay-box").classList.toggle("hidden");

$("btn-demo-pay").onclick = async () => {
  if (!currentInvoice) return;
  clearError("checkout-error");
  try {
    const inv = await api(`/api/invoices/${currentInvoice.invoice_id}/confirm-demo`, { method: "POST" });
    renderInvoice({ ...currentInvoice, ...inv });
  } catch (err) { showError("checkout-error", err.message); }
};

$("btn-manual-pay").onclick = async () => {
  if (!currentInvoice) return;
  clearError("checkout-error");
  try {
    const inv = await api(`/api/invoices/${currentInvoice.invoice_id}/confirm-manual`, {
      method: "POST",
      body: JSON.stringify({ txid: $("manual-txid").value.trim() }),
    });
    renderInvoice({ ...currentInvoice, ...inv });
  } catch (err) { showError("checkout-error", err.message); }
};

$("btn-run-ai").onclick = async () => {
  if (!currentInvoice) return;
  clearError("checkout-error");
  $("btn-run-ai").disabled = true;
  $("btn-run-ai").textContent = "Running…";
  try {
    const out = await api(`/api/invoices/${currentInvoice.invoice_id}/run`, { method: "POST" });
    renderInvoice({ ...currentInvoice, ...out.invoice });
    show($("result-box"));
    $("res-mode").textContent = out.inference_mode;
    $("res-mode").className = "state-pill " + (out.inference_mode === "overpay_live" ? "is-ok" : "is-warn");
    $("res-content").innerHTML = renderMarkdown(out.result_markdown);
    $("res-economics").textContent = `Revenue $${Number(out.invoice.price_usd).toFixed(2)} · Cost $${Number(out.invoice.inference_cost_usd).toFixed(4)} · Net $${Number(out.invoice.net_margin_usd).toFixed(4)} · Order ${out.invoice.overpay_order_id}`;
    $("result-box").scrollIntoView({ behavior: "smooth", block: "nearest" });
  } catch (err) {
    showError("checkout-error", err.message);
    $("btn-run-ai").disabled = false;
    $("btn-run-ai").textContent = "Run via Overpay";
  }
};

$("btn-test-402").onclick = async () => {
  const wrap = $("test-402-out");
  const code = $("test-402-json").querySelector("code");
  show(wrap);
  code.textContent = "Sending POST /v1/ask …";
  const resp = await fetch("/v1/ask", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      prompt: "Sample prompt for HTTP 402 payment challenge check.",
      no_hash: true,
    }),
  });
  const body = await resp.json().catch(() => ({}));
  code.textContent = `HTTP ${resp.status}\nWWW-Authenticate: ${resp.headers.get("WWW-Authenticate") || ""}\n\n${JSON.stringify(body, null, 2)}`;
};

$("btn-refresh-treasury").onclick = () => loadTreasury();

$("btn-quote-reload").onclick = async () => {
  const out = $("reload-quote-out");
  show(out);
  out.textContent = "Requesting quote…";
  try {
    const q = await api("/api/treasury/quote-reload", { method: "POST", body: JSON.stringify({ amount_cents: 500 }) });
    out.textContent = q.live ? `Send ${q.amount_zec} ZEC to ${q.address} (order ${q.order_id}).` : (q.note || "Unavailable.");
  } catch (err) { out.textContent = `Error: ${err.message}`; }
};

$("btn-check-reload").onclick = async () => {
  const out = $("reload-quote-out");
  show(out);
  out.textContent = "Checking auto-reload policy…";
  try {
    const r = await api("/api/treasury/auto-reload", { method: "POST", body: JSON.stringify({ force: false }) });
    out.textContent = r.triggered ? `Reload sent: ${r.amount_zec} ZEC (txid ${r.txid})` : `No reload: ${r.reason}`;
  } catch (err) { out.textContent = `Error: ${err.message}`; }
};

init().catch((err) => { console.error(err); showError("create-error", `Init failed: ${err.message}`); });
