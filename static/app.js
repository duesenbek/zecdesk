let appConfig = null;
let selectedTierId = null;
let currentInvoice = null;

const SAMPLES = {
  contract_audit:
    "Section 8. Auto-Renewal: This Agreement automatically renews for successive 12-month terms unless Customer gives written notice at least 60 days before renewal. Provider may modify pricing or Terms at any time with 7 days email notice.",
  code_review:
    "def login(user, pwd):\n    q = f\"SELECT id FROM users WHERE user='{user}' AND pwd='{pwd}'\"\n    return db.execute(q).fetchone()\nAPI_KEY = 'hardcoded-secret-123'",
  translate_kz_ru_en:
    "ZecDesk lets users pay for private AI tasks using shielded Zcash with no account, email, or credit card required.",
  research_brief:
    "Evaluate whether student developers in Kazakhstan can launch sustainable micro-SaaS AI tools accepting ZEC payments via ZIP-321 and Overpay Inference API.",
};

function $(id) { return document.getElementById(id); }
function show(el) { el.classList.remove("hidden"); }
function hide(el) { el.classList.add("hidden"); }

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
    if (line.startsWith("### ")) {
      if (inList) { out.push("</ul>"); inList = false; }
      out.push(`<h3>${inline(line.slice(4))}</h3>`);
    } else if (line.startsWith("## ")) {
      if (inList) { out.push("</ul>"); inList = false; }
      out.push(`<h3>${inline(line.slice(3))}</h3>`);
    } else if (line.startsWith("&gt; ")) {
      if (inList) { out.push("</ul>"); inList = false; }
      out.push(`<blockquote>${inline(line.slice(5))}</blockquote>`);
    } else if (line.startsWith("- ") || /^\d+\.\s+/.test(line)) {
      if (!inList) { out.push("<ul>"); inList = true; }
      const itemText = line.replace(/^(-|\d+\.)\s+/, "");
      out.push(`<li>${inline(itemText)}</li>`);
    } else {
      if (inList) { out.push("</ul>"); inList = false; }
      out.push(`<p>${inline(line)}</p>`);
    }
  }
  if (inList) out.push("</ul>");
  return out.join("\n");
}

function showError(id, msg) {
  const el = $(id);
  el.textContent = msg;
  show(el);
}
function clearError(id) {
  const el = $(id);
  el.textContent = "";
  hide(el);
}

async function api(path, opts = {}) {
  const resp = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new Error(data.detail || `Request failed (${resp.status})`);
  }
  return data;
}

function renderTiers() {
  const list = $("tier-grid");
  list.innerHTML = "";
  appConfig.tiers.forEach((tier, idx) => {
    if (!selectedTierId && idx === 0) selectedTierId = tier.id;
    const isActive = tier.id === selectedTierId;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.setAttribute("role", "radio");
    btn.setAttribute("aria-checked", isActive ? "true" : "false");
    btn.className = "tier-row" + (isActive ? " active" : "");
    btn.innerHTML = `
      <span>
        <span class="tier-title">${escapeHtml(tier.title)}</span>
        <span class="tier-desc">${escapeHtml(tier.description)}</span>
      </span>
      <span class="tier-pricing">
        <span class="tier-usd">$${tier.price_usd.toFixed(2)}</span>
        <span class="tier-sub">${Math.round(tier.price_kzt)} ₸ · ${tier.price_zec} ZEC</span>
      </span>
    `;
    btn.onclick = () => {
      selectedTierId = tier.id;
      renderTiers();
    };
    list.appendChild(btn);
  });
}

function renderInvoice(inv) {
  currentInvoice = inv;
  hide($("checkout-empty"));
  show($("checkout-active"));
  clearError("checkout-error");

  const pill = $("invoice-status-pill");
  pill.textContent = inv.status;
  pill.className = "state-label " + (inv.status === "completed" || inv.status === "paid" ? "is-ok" : "is-warn");

  $("qr-box").innerHTML = inv.qr_svg || "";
  $("inv-zec").textContent = `${Number(inv.price_zec).toFixed(6)} ZEC`;
  $("inv-fiat").textContent = `$${Number(inv.price_usd).toFixed(2)} · ${Math.round(inv.price_kzt)} ₸`;
  $("inv-id").textContent = inv.invoice_id;
  $("inv-memo").textContent = inv.memo_tag;
  $("inv-hash").textContent = `${inv.prompt_sha256.slice(0, 16)}… (${inv.prompt_chars} chars)`;
  $("inv-uri").value = inv.zip321_uri;

  if (inv.status === "pending") {
    show($("pay-controls"));
    hide($("run-controls"));
    hide($("result-box"));
  } else if (inv.status === "paid") {
    hide($("pay-controls"));
    hide($("manual-pay-box"));
    show($("run-controls"));
    $("inv-pay-mode").textContent = inv.payment_mode || "verified";
    $("inv-txid").textContent = inv.txid || "—";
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
  $("kpi-ratio-sub").textContent = data.self_funding_ratio
    ? `Ratio: ${data.self_funding_ratio}×`
    : "Ratio: —";

  const cap = data.session_spend_cap_usd;
  const spent = data.inference_cost_usd;
  const pct = cap > 0 ? Math.min(100, (spent / cap) * 100) : 0;
  $("hero-cap").textContent = `$${spent.toFixed(2)} / $${cap.toFixed(2)}`;
  $("hero-cap-bar").style.width = `${pct}%`;

  const credits = data.overpay_credits || {};
  if (credits.live && credits.core_balance_cents !== null) {
    $("kpi-credits").textContent = `$${(credits.core_balance_cents / 100).toFixed(2)}`;
    $("kpi-credits-sub").textContent = credits.needs_reload ? "Low balance — reload" : "Core balance";
    $("allowance-addr").textContent = credits.allowance_address || "Unavailable";
  } else {
    $("kpi-credits").textContent = "Demo";
    $("kpi-credits-sub").textContent = credits.note || "Set OVERPAY_TOKEN in .env";
    $("allowance-addr").textContent = "Not connected (set OVERPAY_TOKEN in .env)";
  }

  const tbody = $("jobs-tbody");
  if (!data.recent_jobs || data.recent_jobs.length === 0) {
    tbody.innerHTML = `<tr><td colspan="8" class="empty-cell">No invoices recorded yet.</td></tr>`;
    return;
  }
  tbody.innerHTML = data.recent_jobs.map((j) => `
    <tr>
      <td><code>${escapeHtml(j.invoice_id)}</code></td>
      <td>${escapeHtml(j.tier_title)}</td>
      <td>${escapeHtml(j.status)}</td>
      <td>${escapeHtml(j.payment_mode || "—")}</td>
      <td>${escapeHtml(j.inference_mode || "—")}</td>
      <td class="num">$${Number(j.price_usd).toFixed(2)} / ${Number(j.price_zec).toFixed(5)}</td>
      <td class="num">$${Number(j.inference_cost_usd).toFixed(4)}</td>
      <td class="num">$${Number(j.net_margin_usd).toFixed(4)}</td>
    </tr>
  `).join("");
}

async function init() {
  appConfig = await api("/api/config");
  const netEl = $("badge-network");
  netEl.textContent = appConfig.zecd_live ? `${appConfig.network} · zecd live` : `${appConfig.network} · sim`;
  netEl.className = "status-dot " + (appConfig.zecd_live ? "is-live" : "is-sim");

  const opEl = $("badge-overpay");
  opEl.textContent = appConfig.overpay_live ? "Overpay live" : "Overpay demo";
  opEl.className = "status-dot " + (appConfig.overpay_live ? "is-live" : "is-sim");

  $("badge-rates").textContent = `1 ZEC = $${appConfig.rates.zec_usd.toFixed(2)} · 1 USD = ${appConfig.rates.usd_kzt.toFixed(0)} ₸`;
  renderTiers();
  await loadTreasury();
}

$("btn-sample").onclick = () => {
  $("prompt-input").value = SAMPLES[selectedTierId] || SAMPLES.contract_audit;
};

$("btn-create").onclick = async () => {
  clearError("create-error");
  const prompt = $("prompt-input").value.trim();
  if (prompt.length < 5) {
    showError("create-error", "Enter at least 5 characters.");
    return;
  }
  $("btn-create").disabled = true;
  try {
    const inv = await api("/api/invoices", {
      method: "POST",
      body: JSON.stringify({ tier_id: selectedTierId, prompt }),
    });
    renderInvoice(inv);
    await loadTreasury();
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
    setTimeout(() => ($("btn-copy-uri").textContent = "Copy URI"), 1200);
  } catch {}
};

$("btn-toggle-manual").onclick = () => {
  $("manual-pay-box").classList.toggle("hidden");
};

$("btn-demo-pay").onclick = async () => {
  if (!currentInvoice) return;
  clearError("checkout-error");
  try {
    const inv = await api(`/api/invoices/${currentInvoice.invoice_id}/confirm-demo`, { method: "POST" });
    renderInvoice({ ...currentInvoice, ...inv });
    await loadTreasury();
  } catch (err) {
    showError("checkout-error", err.message);
  }
};

$("btn-manual-pay").onclick = async () => {
  if (!currentInvoice) return;
  clearError("checkout-error");
  const txid = $("manual-txid").value.trim();
  try {
    const inv = await api(`/api/invoices/${currentInvoice.invoice_id}/confirm-manual`, {
      method: "POST",
      body: JSON.stringify({ txid }),
    });
    renderInvoice({ ...currentInvoice, ...inv });
    await loadTreasury();
  } catch (err) {
    showError("checkout-error", err.message);
  }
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
    $("res-mode").className = "state-label " + (out.inference_mode === "overpay_live" ? "is-ok" : "is-warn");
    $("res-economics").textContent = `rev $${Number(out.invoice.price_usd).toFixed(2)}  ·  cost $${Number(out.invoice.inference_cost_usd).toFixed(4)}  ·  net $${Number(out.invoice.net_margin_usd).toFixed(4)}  ·  order ${out.invoice.overpay_order_id}`;
    $("res-content").innerHTML = renderMarkdown(out.result_markdown);
    await loadTreasury();
  } catch (err) {
    showError("checkout-error", err.message);
    $("btn-run-ai").disabled = false;
    $("btn-run-ai").textContent = "Run via Overpay";
  }
};

$("btn-refresh-treasury").onclick = () => loadTreasury();

$("btn-quote-reload").onclick = async () => {
  const out = $("reload-quote-out");
  show(out);
  out.textContent = "Requesting quote…";
  try {
    const q = await api("/api/treasury/quote-reload", {
      method: "POST",
      body: JSON.stringify({ amount_cents: 500 }),
    });
    out.textContent = q.live
      ? `Send ${q.amount_zec} ZEC to ${q.address} (order ${q.order_id}).`
      : q.note || "Unavailable in demo mode.";
  } catch (err) {
    out.textContent = `Error: ${err.message}`;
  }
};

init().catch((err) => {
  console.error(err);
  showError("create-error", `Init failed: ${err.message}`);
});
