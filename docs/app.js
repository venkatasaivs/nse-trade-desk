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
      riskAmt *= (p.size ?? 1);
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
    if (p.watch) return { text: intraday ? "Gap watchlist: not a trade yet" : "Watchlist: not a buy yet", cls: "warn", skip: true };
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
    const f = p.fundamentals;
    const pc = (v) => v == null ? "–" : (v * 100).toFixed(1) + "%";
    const fund = f ? `<br><b>Fundamentals</b> (quality ${f.quality}/100${f.flags && f.flags.length ? ": " + f.flags.map(esc).join(", ") : ""}):
      P/E ${num(f.pe, 1)} · P/B ${num(f.pb, 1)} · ROE ${pc(f.roe)} · Debt/Equity ${f.de == null ? "–" : num(f.de / 100, 2)} ·
      Profit growth ${pc(f.eps_growth)} · Revenue growth ${pc(f.rev_growth)} · Net margin ${pc(f.margin)} ·
      Market cap ${f.mcap_cr ? inr(f.mcap_cr) + " Cr" : "–"} · Next results ${esc(f.results_date || "not announced")}` : "";
    return `<tr class="detail"><td colspan="${cols}"><b>Why:</b><ul>${p.why.map((w) => `<li>${esc(w)}</li>`).join("")}</ul>
      <b>Plan:</b> ${esc(p.plan)} ${p.caution ? `<span class="warn">${esc(p.caution)}</span>` : ""}
      ${fund}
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
    const bt = (data.backtest || {}).all || {};
    const sA = (data.backtest || {}).Strong || {}, sB = (data.backtest || {}).Standard || {};
    const intro = `<p class="note"><b>Strategy: dip in a leader.</b> Market leaders that have pulled back sharply for 2–3 days, bought for a bounce and held 1–10 days (about 4 on average). <b>STRONG BUY</b> gets full size (backtest: ${sA.trades ?? "–"} trades, ${sA.win_rate ?? "–"}% winners, ${sA.avg_ret ?? "–"}% per trade after costs). <b>BUY</b> is a slightly looser version at half size (${sB.trades ?? "–"} trades, ${sB.win_rate ?? "–"}% winners, ${sB.avg_ret ?? "–"}% per trade). Max 2 picks per sector. Click a row for the reasoning, full fundamentals and news.</p>`;
    if (!picks.length) { el.innerHTML = intro + `<p class="note">No stock meets every rule right now. This setup appears on roughly 1–2 stocks a day, so some days have none. Cash is a position too.</p>`; return; }
    const a = allocate(picks, false);
    el.innerHTML = summary(a, false) + intro +
      (picks.every((p) => p.watch) ? `<p class="note warn">No buy signals right now. The stocks below are on the watchlist: close to a signal, not a buy yet.</p>` : "") +
      `<div class="wrap"><table><thead><tr><th>Stock</th><th>Signal</th><th>Price</th><th>Buy zone</th><th>Stop-loss</th><th>Exit (5-day avg)</th><th>Stretch target</th><th>Risk</th><th>Qty</th><th>Amount</th><th>Max loss</th><th>P/E</th><th>ROE</th><th>Profit growth</th><th>Next results</th><th>Quality</th><th class="l">Status</th></tr></thead><tbody>
      ${a.rows.map((p) => `<tr class="pick ${p.qty ? "" : "skip"}" data-k="s-${p.symbol}">
        <td><span class="sym">${esc(p.symbol)}</span><div class="sub">${esc(p.sector)}</div></td>
        <td>${p.watch ? "Watch" : p.tier === "Strong" ? "<b class='up'>STRONG BUY</b>" : "<b class='up'>BUY</b> <span class='sub'>(half size)</span>"}<div class="sub">RSI(2) ${num(p.rsi2, 1)}${p.signal_age ? ` · signal ${p.signal_age}d ago` : ""}</div></td><td>${num(p.price)}</td>
        <td>${num(p.buy_zone[0])}–${num(p.buy_zone[1])}</td>
        <td class="down">${num(p.stop)}<div class="sub">−${num(p.risk_pct)}%</div></td>
        <td class="up">${num(p.target1)}</td><td class="up">${num(p.target2)}</td>
        <td><span class="badge ${p.risk}">${p.risk}</span></td>
        <td><b>${p.qty || "–"}</b></td><td>${p.qty ? inr(p.amt) : "–"}</td><td class="down">${p.qty ? inr(p.maxLoss) : "–"}</td>
        ${(() => { const f = p.fundamentals || {}; const pc = (v) => v == null ? "–" : `<span class="${v >= 0 ? "up" : "down"}">${(v * 100).toFixed(0)}%</span>`;
          return `<td>${f.pe == null ? (f.margin < 0 ? "<span class='down'>Loss</span>" : "–") : num(f.pe, 1)}</td><td>${f.roe == null ? "–" : (f.roe * 100).toFixed(0) + "%"}</td><td>${pc(f.eps_growth)}</td><td>${esc(f.results_date || "–")}</td><td>${f.quality ?? "–"}</td>`; })()}
        <td class="l ${p.status.cls}">${esc(p.reason || p.status.text)}${p.caution ? ` <span class="warn" title="${esc(p.caution)}">⚠ half size</span>` : ""}</td></tr>
        ${open.has("s-" + p.symbol) ? detailRow(p, 18) : ""}`).join("")}
      </tbody></table></div>`;
    bindRows(el);
  }

  function renderIntraday() {
    const el = $("#tab-intraday");
    const picks = (data.intraday || []).map((p) => ({ ...p, status: statusOf(p, true) }));
    const st = data.intraday_stats || {};
    const note = `<p class="note"><b>Strategy: failed gap.</b> ${esc(data.intraday_note || "")} SELL means an intraday short sale (MIS), squared off the same day. Tested on ${esc(st.period || "")}: ${st.trades ?? "–"} trades, ${st.win_rate ?? "–"}% winners, ${st.avg_ret ?? "–"}% average per trade after costs, profit factor ${st.profit_factor ?? "–"}. This is a short test window, so treat it as early evidence.</p>`;
    if (!picks.length) { el.innerHTML = note + `<p class="note">No intraday setups right now.</p>`; return; }
    const a = allocate(picks, true);
    el.innerHTML = summary(a, true) + note +
      `<div class="wrap"><table><thead><tr><th>Stock</th><th>Side</th><th>Price</th><th>Gap</th><th>From open</th><th>Entry</th><th>Stop-loss</th><th>Target (gap fill)</th><th>Exit</th><th>Risk</th><th>Qty</th><th>Amount</th><th>Max loss</th><th class="l">Status</th></tr></thead><tbody>
      ${a.rows.map((p) => `<tr class="pick ${p.qty ? "" : "skip"}" data-k="i-${p.symbol}">
        <td><span class="sym">${esc(p.symbol)}</span><div class="sub">${esc(p.sector)}</div></td>
        <td>${p.watch ? "Watch" : `<span class="badge ${p.side}">${p.side}</span>`}</td><td>${num(p.price)}</td><td>${pct(p.gap_pct)}</td><td>${pct(p.from_open)}</td>
        <td>${num(p.entry)}</td><td class="down">${num(p.stop)}<div class="sub">${num(p.risk_pct)}%</div></td>
        <td class="up">${num(p.target1)}</td><td>3:15 PM</td>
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
    const bt = (data.backtest || {}).all || {};
    const yrs = Object.entries(bt.by_year || {}).map(([y, v]) => `<tr><td>${y}</td><td>${v.trades}</td><td>${v.win_rate}%</td><td>${pct(v.avg_ret)}</td></tr>`).join("");
    $("#tab-method").innerHTML = `
      <h3>Delivery model backtest (${esc(bt.from || "")} to ${esc(bt.to || "")}, Nifty 500)</h3>
      <div class="summary">
        <div class="tile"><div class="k">Trades</div><div class="v">${bt.trades ?? "–"}</div><div class="sub">avg hold ${bt.avg_days ?? "–"} days</div></div>
        <div class="tile"><div class="k">Win rate</div><div class="v">${bt.win_rate ?? "–"}%</div></div>
        <div class="tile"><div class="k">Avg per trade (after ${bt.cost_pct ?? 0.25}% costs)</div><div class="v">${pct(bt.avg_ret)}</div><div class="sub">avg win ${pct(bt.avg_win)} · avg loss ${pct(bt.avg_loss)}</div></div>
        <div class="tile"><div class="k">Profit factor</div><div class="v">${bt.profit_factor ?? "–"}</div><div class="sub">gross wins ÷ gross losses</div></div>
      </div>
      <table><thead><tr><th>Year</th><th>Trades</th><th>Win rate</th><th>Avg per trade</th></tr></thead><tbody>${yrs}</tbody></table>
      <p class="note">Backtests use today's Nifty 500 list (stocks that dropped out aren't included, which flatters results a little) and assume next-day-open entries. Real fills, taxes and slippage vary. Past results don't guarantee future returns.</p>
      <h3>Delivery rules: "dip in a leader"</h3>
      <ul class="note">
        <li><b>Universe:</b> Nifty 500, only stocks trading ₹10 Cr+ a day.</li>
        <li><b>Leader:</b> relative strength in the top 20% (blend of 1 and 3-month returns), above the 200-day average, 50-day above 200-day.</li>
        <li><b>STRONG BUY (full size):</b> 2-period RSI below 5 (a sharp 2–3 day pullback) and strength in the top 20%. A strong signal from the last 3 sessions that hasn't bounced or hit its stop stays valid (entering 1–3 days late tested at about +0.6% per trade).</li>
        <li><b>BUY (half size):</b> RSI(2) below 10 and strength in the top 30%. Weaker but still positive in testing. Even looser versions (RSI(2) below 15 or 25) tested at break-even or worse, so they aren't used to fill the list.</li>
        <li><b>Diversification:</b> at most 2 picks per sector.</li>
        <li><b>Entry:</b> last 30 minutes of the signal day or the next open. <b>Exit:</b> first close above the 5-day average. <b>Stop-loss:</b> 3.5 × ATR below entry. <b>Time stop:</b> 10 trading days.</li>
        <li>Also tested: 20-day breakouts and pullbacks to the 20-day average. Both were roughly break-even after costs, so the dashboard doesn't use them.</li>
        <li><b>Watchlist:</b> leaders with RSI(2) under 15 that are close to a signal but aren't buys yet.</li>
        <li><b>Fundamentals and news</b> (updated daily for every pick): P/E, P/B, ROE, debt/equity, profit and revenue growth, margins and the next results date give a 0–100 quality score worth 15% of the ranking. Picks get half size if results are due within the holding window, fundamentals are weak (loss-making, high debt, falling profits) or today's headlines are negative. Free sources don't keep point-in-time fundamentals, so this layer can't be backtested; it's a safety filter, not the main signal.</li>
      </ul>
      <h3>Intraday rules: "failed gap"</h3>
      <ul class="note">
        <li><b>Setup:</b> a stock trading ₹20 Cr+ a day opens with a gap of 2% or more.</li>
        <li><b>Trigger (10:15–11:00 AM):</b> the gap fails. For a gap up, price falls 0.5% below the open and below VWAP, so SELL (short). For a gap down, price rises 0.5% above the open and above VWAP, so BUY.</li>
        <li><b>Stop-loss:</b> just beyond the day's high (shorts) or low (longs). <b>Target:</b> book half at yesterday's close (gap fill). <b>Exit:</b> everything at 3:15 PM.</li>
        <li><b>Test:</b> ${(data.intraday_stats || {}).trades ?? "–"} trades over ${esc((data.intraday_stats || {}).period || "")}: ${(data.intraday_stats || {}).win_rate ?? "–"}% winners, ${(data.intraday_stats || {}).avg_ret ?? "–"}% per trade after costs, profit factor ${(data.intraday_stats || {}).profit_factor ?? "–"}, ${(data.intraday_stats || {}).positive_weeks ?? "–"}% of weeks positive. Opening-range breakouts were also tested and lost money after costs, so they aren't used.</li>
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
