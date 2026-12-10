/* NSE Live Trade Desk: reads the engine's JSON from the repo's `data` branch and sizes positions. */
(() => {
  const host = location.hostname;
  const owner = host.endsWith(".github.io") ? host.split(".")[0] : (window.DATA_OWNER || "");
  const repo = location.pathname.split("/").filter(Boolean)[0] || (window.DATA_REPO || "");
  const LOCAL = new URLSearchParams(location.search).get("local");
  const SOURCES = LOCAL ? [{ url: LOCAL + "/", api: false }] : [
    { url: `https://api.github.com/repos/${owner}/${repo}/contents/`, api: true },
    { url: `https://raw.githubusercontent.com/${owner}/${repo}/data/`, api: false },
  ];
  const REFRESH = 60;
  let data = null, briefs = {}, countdown = REFRESH, tab = "swing", open = new Set();

  const $ = (s) => document.querySelector(s);
  const inr = (v, d = 0) => v == null ? "–" : "₹" + Number(v).toLocaleString("en-IN", { maximumFractionDigits: d, minimumFractionDigits: d });
  const num = (v, d = 2) => v == null ? "–" : Number(v).toLocaleString("en-IN", { maximumFractionDigits: d, minimumFractionDigits: d });
  const pct = (v) => v == null ? "–" : `<span class="${v >= 0 ? "up" : "down"}">${v >= 0 ? "+" : ""}${num(v)}%</span>`;
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  async function getJSON(name) {
    for (const s of SOURCES) {
      try {
        const u = s.url + name + (s.api ? "?ref=data&t=" : "?t=") + Date.now();
        const r = await fetch(u, { headers: s.api ? { Accept: "application/vnd.github.raw+json" } : {}, cache: "no-store" });
        if (r.ok) return await r.json();
      } catch (e) { /* try next source */ }
    }
    throw new Error("Couldn't load " + name);
  }

  async function load() {
    try {
      const [d, b] = await Promise.all([getJSON("live.json"), getJSON("briefs.json").catch(() => ({}))]);
      data = d; briefs = b; render();
    } catch (e) {
      $("#status").innerHTML = "Waiting for the first data update from the engine…";
    }
    countdown = REFRESH;
  }

  // ------------------------------------------------------------ sizing
  function settings() {
    const capital = Math.max(0, +$("#capital").value || 0);
    const risk = +$("#risk").value;
    const mp = $("#maxpos").value;
    return { capital, risk, mp, lev: $("#lev").checked };
  }
  function autoPositions(cap, intraday) {
    const t = intraday ? [3, 4, 5, 6] : [5, 7, 10, 12];
    return cap <= 2e5 ? t[0] : cap <= 1e6 ? t[1] : cap <= 5e6 ? t[2] : t[3];
  }
  function allocate(picks, intraday) {
    const s = settings();
    const n = s.mp === "auto" ? autoPositions(s.capital, intraday) : +s.mp;
    const lev = intraday && s.lev ? 5 : 1;
    const perCap = s.capital * lev / n;
    let used = 0, totRisk = 0, gain1 = 0, gain2 = 0, count = 0;
    const rows = picks.map((p) => {
      const perShare = Math.abs(p.entry - p.stop);
      let riskAmt = s.capital * s.risk / 100;
      if (p.risk === "High" || p.caution) riskAmt /= 2;
      let qty = 0, reason = "";
      if (count >= n) reason = "Beyond max positions";
      else if (p.status && p.status.skip) reason = p.status.text;
      else {
        qty = Math.floor(Math.min(riskAmt / perShare, perCap / p.entry,
          (s.capital * lev - used) / p.entry,
          p.turnover_cr ? p.turnover_cr * 1e7 * 0.01 / p.entry : Infinity));
        if (qty < 1) { qty = 0; reason = "Not enough capital for 1 share"; }
      }
      const amt = qty * p.entry;
      if (qty) {
        count++; used += amt; totRisk += qty * perShare;
        gain1 += qty * Math.abs(p.target1 - p.entry); gain2 += qty * Math.abs(p.target2 - p.entry);
      }
      return { ...p, qty, amt, maxLoss: qty * perShare, reason };
    });
    return { rows, n, used, totRisk, gain1, gain2, count, cash: s.capital * lev - used, capital: s.capital, lev };
  }

  function statusOf(p, intraday) {
    const long = !intraday || p.side === "BUY";
    const px = p.price;
    if (long ? px <= p.stop : px >= p.stop) return { text: "Stop-loss level breached: avoid", cls: "down", skip: true };
    if (long ? px >= p.target1 : px <= p.target1) return { text: "Already at Target 1: don't chase", cls: "warn", skip: true };
    if (!intraday && p.buy_zone && px > p.buy_zone[1]) return { text: "Above buy zone: wait for a dip", cls: "warn" };
    return { text: intraday ? "Active" : "In buy zone", cls: "up" };
  }

  // ------------------------------------------------------------ render
  function render() {
    if (!data) return;
    const m = data.market || {};
    const upd = new Date(data.updated_at);
    const ageMin = (Date.now() - upd) / 60000;
    const live = m.status === "Open" && ageMin < 5;
    $("#status").innerHTML = `<span class="dot ${live ? "live" : ""}"></span><b>Market ${esc(m.status)}</b> · updated ${upd.toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit" })} IST<br><span class="sub">${esc(data.provider)}</span>`;
    $("#disclaimer").textContent = "⚠ " + data.disclaimer;
    const alerts = [];
    if (data.token_error) alerts.push("The Upstox token isn't working (expired or wrong). Using free delayed data until it's replaced.");
    if (m.status === "Open" && ageMin > 8) alerts.push(`Data is ${Math.round(ageMin)} minutes old. The engine may be restarting; it catches up automatically.`);
    $("#alert").classList.toggle("hidden", !alerts.length);
    $("#alert").innerHTML = alerts.map(esc).join("<br>");

    const idx = m.indices || {};
    const tile = (k, v, sub) => `<div class="tile"><div class="k">${k}</div><div class="v">${v}</div><div class="sub">${sub || ""}</div></div>`;
    $("#tickers").innerHTML =
      ["NIFTY 50", "NIFTY BANK", "INDIA VIX"].map((k) => idx[k] ? tile(k, num(idx[k].ltp), `H ${num(idx[k].high)} · L ${num(idx[k].low)}`) : "").join("") +
      tile("Market mood", esc(m.regime || "–"), `${m.pct_above_50dma ?? "–"}% above 50-day avg`) +
      tile("Advance / Decline", `<span class="up">${m.advancers ?? "–"}</span> / <span class="down">${m.decliners ?? "–"}</span>`, `${m.universe ?? ""} stocks tracked`);

    renderSwing(); renderIntraday(); renderMarket(); renderNews(); renderBriefs(); renderMethod();
  }

  function summary(a, intraday) {
    const t = (k, v, sub) => `<div class="tile"><div class="k">${k}</div><div class="v">${v}</div><div class="sub">${sub || ""}</div></div>`;
    return `<div class="summary">
      ${t("Positions", `${a.count} / ${a.n}`, intraday && a.lev > 1 ? "with 5x MIS margin" : "")}
      ${t("Invested", inr(a.used), `${a.capital ? num(a.used / (a.capital * a.lev) * 100, 0) : 0}% of buying power`)}
      ${t("Cash left", inr(a.cash))}
      ${t("Total risk if all stops hit", `<span class="down">${inr(a.totRisk)}</span>`, `${a.capital ? num(a.totRisk / a.capital * 100, 1) : 0}% of capital`)}
      ${t("Profit at Target 1 / 2", `<span class="up">${inr(a.gain1)}</span>`, `up to ${inr(a.gain2)} at Target 2`)}
    </div>`;
  }

  function detailRow(p, cols) {
    const news = (p.news || []).map((n) => `<li><a href="${esc(n.link)}" target="_blank" rel="noopener">${esc(n.title)}</a> ${n.sentiment > 0 ? "🟢" : n.sentiment < 0 ? "🔴" : ""}</li>`).join("");
    return `<tr class="detail"><td colspan="${cols}"><b>Why:</b><ul>${p.why.map((w) => `<li>${esc(w)}</li>`).join("")}</ul>
      <b>Plan:</b> ${esc(p.plan)} ${p.caution ? `<span class="warn">${esc(p.caution)}</span>` : ""}
      ${news ? `<br><b>News:</b><ul>${news}</ul>` : ""}</td></tr>`;
  }

  function bindRows(el) {
    el.querySelectorAll("tr.pick").forEach((tr) => tr.onclick = () => {
      const k = tr.dataset.k; open.has(k) ? open.delete(k) : open.add(k); render();
    });
  }

  function renderSwing() {
    const el = $("#tab-swing");
    const picks = (data.swing || []).map((p) => ({ ...p, status: statusOf(p, false) }));
    if (!picks.length) { el.innerHTML = `<p class="note">No delivery setups pass every filter right now. That's normal on weak days; cash is a position.</p>`; return; }
    const a = allocate(picks, false);
    const bt = (data.backtest || {}).all || {};
    el.innerHTML = summary(a, false) +
      `<p class="note">Long-only delivery trades held 2–10 days. Click a row for the reasoning and news. Model backtest: ${bt.trades || 0} trades, ${bt.win_rate ?? "–"}% wins, average ${bt.avg_r ?? "–"}R, profit factor ${bt.profit_factor ?? "–"}.</p>
      <div class="wrap"><table><thead><tr><th>Stock</th><th>Setup</th><th>Price</th><th>Buy zone</th><th>Stop-loss</th><th>Target 1</th><th>Target 2</th><th>Risk</th><th>Qty</th><th>Amount</th><th>Max loss</th><th>Score</th><th class="l">Status</th></tr></thead><tbody>
      ${a.rows.map((p) => `<tr class="pick ${p.qty ? "" : "skip"}" data-k="s-${p.symbol}">
        <td><span class="sym">${esc(p.symbol)}</span><div class="sub">${esc(p.sector)}</div></td>
        <td>${esc(p.setup)}</td><td>${num(p.price)}</td>
        <td>${num(p.buy_zone[0])}–${num(p.buy_zone[1])}</td>
        <td class="down">${num(p.stop)}<div class="sub">−${num(p.risk_pct)}%</div></td>
        <td class="up">${num(p.target1)}</td><td class="up">${num(p.target2)}</td>
        <td><span class="badge ${p.risk}">${p.risk}</span></td>
        <td><b>${p.qty || "–"}</b></td><td>${p.qty ? inr(p.amt) : "–"}</td><td class="down">${p.qty ? inr(p.maxLoss) : "–"}</td>
        <td>${num(p.score, 0)}</td>
        <td class="l ${p.status.cls}">${esc(p.reason || p.status.text)}</td></tr>
        ${open.has("s-" + p.symbol) ? detailRow(p, 13) : ""}`).join("")}
      </tbody></table></div>`;
    bindRows(el);
  }

  function renderIntraday() {
    const el = $("#tab-intraday");
    const picks = (data.intraday || []).map((p) => ({ ...p, status: statusOf(p, true) }));
    const note = `<p class="note">${esc(data.intraday_note || "")} SELL means an intraday short sale (MIS), which must be squared off the same day.</p>`;
    if (!picks.length) { el.innerHTML = note + `<p class="note">No intraday setups right now.</p>`; return; }
    const a = allocate(picks, true);
    el.innerHTML = summary(a, true) + note +
      `<div class="wrap"><table><thead><tr><th>Stock</th><th>Side</th><th>Price</th><th>Change</th><th>Entry</th><th>Stop-loss</th><th>Target 1</th><th>Target 2</th><th>Rel. vol</th><th>Risk</th><th>Qty</th><th>Amount</th><th>Max loss</th><th class="l">Status</th></tr></thead><tbody>
      ${a.rows.map((p) => `<tr class="pick ${p.qty ? "" : "skip"}" data-k="i-${p.symbol}">
        <td><span class="sym">${esc(p.symbol)}</span><div class="sub">${esc(p.sector)}</div></td>
        <td><span class="badge ${p.side}">${p.side}</span></td><td>${num(p.price)}</td><td>${pct(p.change_pct)}</td>
        <td>${num(p.entry)}</td><td class="down">${num(p.stop)}<div class="sub">${num(p.risk_pct)}%</div></td>
        <td class="up">${num(p.target1)}</td><td class="up">${num(p.target2)}</td><td>${num(p.rvol, 1)}x</td>
        <td><span class="badge ${p.risk}">${p.risk}</span></td>
        <td><b>${p.qty || "–"}</b></td><td>${p.qty ? inr(p.amt) : "–"}</td><td class="down">${p.qty ? inr(p.maxLoss) : "–"}</td>
        <td class="l ${p.status.cls}">${esc(p.reason || p.status.text)}</td></tr>
        ${open.has("i-" + p.symbol) ? detailRow(p, 14) : ""}`).join("")}
      </tbody></table></div>`;
    bindRows(el);
  }

  function renderMarket() {
    const m = data.market || {};
    const list = (arr) => `<table><thead><tr><th>Stock</th><th>Price</th><th>Change</th></tr></thead><tbody>${(arr || []).map((r) => `<tr><td class="sym">${esc(r.symbol)}</td><td>${num(r.price)}</td><td>${pct(r.change_pct)}</td></tr>`).join("")}</tbody></table>`;
    $("#tab-market").innerHTML = `<p class="note">Liquid stocks only (₹20 Cr+ average daily turnover).</p>
      <div class="grid2"><div><h3>Top gainers</h3>${list(m.gainers)}</div><div><h3>Top losers</h3>${list(m.losers)}</div></div>`;
  }

  function renderNews() {
    const items = data.news || [];
    $("#tab-news").innerHTML = `<p class="note">Headlines from ${[...new Set(items.map((n) => n.source))].join(", ") || "news feeds"}. 🟢 positive · 🔴 negative (keyword-based).</p>` +
      items.map((n) => `<div class="news-item">${n.sentiment > 0 ? "🟢" : n.sentiment < 0 ? "🔴" : "⚪"} <a href="${esc(n.link)}" target="_blank" rel="noopener">${esc(n.title)}</a>
        <div class="sub">${esc(n.source)}${n.ts ? " · " + new Date(n.ts * 1000).toLocaleString("en-IN", { timeZone: "Asia/Kolkata", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : ""}${n.symbols && n.symbols.length ? " · " + n.symbols.map(esc).join(", ") : ""}</div></div>`).join("");
  }

  function renderBriefs() {
    const keys = Object.keys(briefs).sort().reverse();
    const md = (t) => esc(t).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/_(.+?)_/g, "<i>$1</i>");
    $("#tab-briefs").innerHTML = keys.length ? keys.map((k) => `<div class="brief">${md(briefs[k].text)}</div>`).join("")
      : `<p class="note">Briefs are generated at 9:00 and 9:30 AM IST on trading days.</p>`;
  }

  function renderMethod() {
    const bt = data.backtest || {};
    const row = (k) => { const s = bt[k] || {}; return `<tr><td>${k === "all" ? "All setups" : k}</td><td>${s.trades ?? 0}</td><td>${s.win_rate ?? "–"}%</td><td>${s.avg_r ?? "–"}R</td><td>${s.profit_factor ?? "–"}</td></tr>`; };
    $("#tab-method").innerHTML = `
      <h3>Backtest of the delivery model (last ~2 years, every stock tracked)</h3>
      <table><thead><tr><th>Setup</th><th>Trades</th><th>Win rate</th><th>Avg result</th><th>Profit factor</th></tr></thead>
      <tbody>${row("all")}${row("Breakout")}${row("Pullback")}</tbody></table>
      <p class="note">"R" is the amount risked. +0.2R per trade with 1% risk means about +0.2% of capital per trade on average. Backtests ignore brokerage, taxes and slippage, and past results don't guarantee future ones.</p>
      <h3>Delivery picks (2–10 days)</h3>
      <ul class="note">
        <li><b>Universe:</b> Nifty 500 (large, mid and small caps), only stocks trading ₹10 Cr+ a day.</li>
        <li><b>Breakout:</b> close above the prior 20-day high on 1.5x+ volume, above the 50 and 200-day averages, RSI 55–76, ADX ≥ 18.</li>
        <li><b>Pullback:</b> uptrend (20 &gt; 50 &gt; 200-day averages), dip to the 20-day average, bullish close, momentum turning up.</li>
        <li><b>Stop-loss:</b> below the 10-day swing low, kept between 1 and 2.5 ATR. <b>Targets:</b> 1.5x and 3x the risk.</li>
        <li><b>Ranking:</b> relative strength vs the market, volume, trend strength, and this setup's past results on the same stock.</li>
      </ul>
      <h3>Intraday picks</h3>
      <ul class="note">
        <li>After the 9:15–9:30 opening range: break of the range high (BUY) or low (SELL), on the right side of VWAP, 5-min EMA9/21 aligned, 1.2x+ relative volume.</li>
        <li>Stop at VWAP or the opening-range midpoint (0.4%–1.5% away). Targets 1.5x and 2.5x the risk. No new entries after 2:45 PM; square off by 3:15 PM.</li>
      </ul>
      <h3>Position sizing</h3>
      <ul class="note">
        <li>Quantity = (capital × risk %) ÷ (entry − stop), capped so no position exceeds capital ÷ max positions, and at most 1% of the stock's daily turnover.</li>
        <li>"High" risk picks and picks in a weak market get half the risk.</li>
        <li>Auto max positions: 5 up to ₹2 L, 7 up to ₹10 L, 10 up to ₹50 L, 12 above (intraday 3/4/5/6).</li>
      </ul>`;
  }

  // ------------------------------------------------------------ controls
  for (let i = 1; i <= 20; i++) $("#maxpos").insertAdjacentHTML("beforeend", `<option value="${i}">${i}</option>`);
  const saved = JSON.parse(localStorage.getItem("ntd-settings") || "{}");
  if (saved.capital) $("#capital").value = saved.capital;
  if (saved.risk) $("#risk").value = saved.risk;
  if (saved.mp) $("#maxpos").value = saved.mp;
  $("#lev").checked = !!saved.lev;
  const onChange = () => {
    $("#riskv").textContent = (+$("#risk").value).toFixed(2).replace(/0$/, "") + "%";
    localStorage.setItem("ntd-settings", JSON.stringify(settings()));
    render();
  };
  ["#capital", "#risk", "#maxpos", "#lev"].forEach((s) => $(s).addEventListener("input", onChange));
  document.querySelectorAll(".presets button").forEach((b) => b.onclick = () => { $("#capital").value = b.dataset.cap; onChange(); });
  document.querySelectorAll(".tabs button").forEach((b) => b.onclick = () => {
    document.querySelectorAll(".tabs button").forEach((x) => x.classList.toggle("active", x === b));
    tab = b.dataset.tab;
    document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("hidden", t.id !== "tab-" + tab));
  });
  onChange();
  setInterval(() => {
    countdown--;
    $("#countdown").textContent = `Next refresh in ${countdown}s.`;
    if (countdown <= 0) load();
  }, 1000);
  load();
})();
