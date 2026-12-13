// app.js - draws the dashboard from data.json, then keeps it live:
//   - Bitcoin streams from Coinbase's public price feed, second by second.
//   - S&P 500, VIX, dollar index, gold and oil refresh from live.json, which
//     the server updates every 15 minutes on weekdays.
//
// Charts use TradingView Lightweight Charts (docs/vendor/), loaded before this file.
//
// Security: every piece of text goes onto the page with textContent, never
// innerHTML, and every live price is checked before it's shown.

"use strict";

const Charts = window.LightweightCharts;
const BTC_SOCKET_URL = "wss://ws-feed.exchange.coinbase.com";
const LIVE_FILE_POLL_MS = 60 * 1000;   // check live.json once a minute
const REPAINT_EVERY_MS = 500;          // redraw Bitcoin at most twice a second
const RANGES = [["1M", 31], ["3M", 92], ["6M", 183], ["1Y", 366], ["2Y", 731]];

// Everything the page needs to find again later.
const state = {
  seriesByCode: new Map(),   // code -> the series' data from data.json
  cards: new Map(),          // code -> the card's elements, chart and live value
  charts: [],                // every chart, so a light/dark switch can recolor them
  detail: null,              // the full-size chart, once it has been opened
};

// ---------- small helpers ----------

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

// "2026-12-11" -> a Date in local time (avoids an off-by-one-day shift).
function parseDay(text) {
  const [year, month, day] = text.split("-").map(Number);
  return new Date(year, month - 1, day);
}

function dayKey(date) {  // a local Date -> "YYYY-MM-DD"
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${date.getFullYear()}-${month}-${day}`;
}

function daysBefore(text, days) {
  const date = parseDay(text);
  date.setDate(date.getDate() - days);
  return dayKey(date);
}

// The chart library may hand a time back as text or as {year, month, day}.
function timeToKey(time) {
  if (typeof time === "string") return time;
  if (typeof time === "number") return new Date(time * 1000).toISOString().slice(0, 10);
  const month = String(time.month).padStart(2, "0");
  const day = String(time.day).padStart(2, "0");
  return `${time.year}-${month}-${day}`;
}

const dayFormat = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", year: "numeric" });
const monthFormat = new Intl.DateTimeFormat("en-US", { month: "short", year: "numeric" });
const clockFormat = new Intl.DateTimeFormat("en-US", { hour: "numeric", minute: "2-digit", timeZoneName: "short" });
const clockSecondsFormat = new Intl.DateTimeFormat("en-US", { hour: "numeric", minute: "2-digit", second: "2-digit" });

function formatDay(text, frequency) {
  return (frequency === "monthly" ? monthFormat : dayFormat).format(parseDay(text));
}

function formatNumber(value, decimals) {
  let rounded = Number(value.toFixed(decimals));
  if (rounded === 0) rounded = 0;  // turns -0 into 0, so we never show "-0.00"
  return rounded.toLocaleString("en-US", { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
}

// Put the unit in the right place: "$4,148", "4.92%", "0.61 pp".
function formatValue(value, series) {
  const number = formatNumber(value, series.decimals);
  switch (series.units) {
    case "%": return number + "%";
    case "pp": return number + " pp";
    case "$": return "$" + number;
    case "$/oz": return "$" + number + "/oz";
    case "$/bbl": return "$" + number + "/bbl";
    default: return number;
  }
}

// Neutral arrows, not green/red: a rising yield or VIX isn't "good news".
function formatChange(change, changeType) {
  if (change === null || change === undefined || !Number.isFinite(change)) return "n/a";
  const decimals = changeType === "pp" ? 2 : 1;
  const rounded = Number(change.toFixed(decimals));
  if (rounded === 0) return "unchanged";
  const arrow = rounded > 0 ? "▲ " : "▼ ";
  const sign = rounded > 0 ? "+" : "−";
  return arrow + sign + formatNumber(Math.abs(rounded), decimals) + (changeType === "pp" ? " pp" : "%");
}

function changeBetween(latest, earlier, changeType) {
  if (latest === null || earlier === null || earlier === undefined) return null;
  if (changeType === "pp") return latest - earlier;
  if (earlier === 0) return null;
  return (latest / earlier - 1) * 100;
}

function isGoodPrice(value) {
  return typeof value === "number" && Number.isFinite(value) && value > 0;
}

// ---------- chart colors and settings ----------

// Colors come from the CSS variables, so light and dark mode match the page.
function theme() {
  const css = getComputedStyle(document.documentElement);
  const read = (name) => css.getPropertyValue(name).trim();
  return {
    text: read("--text-secondary"),
    strong: read("--text-primary"),
    surface: read("--surface"),
    grid: read("--grid"),
    guide: read("--guide-line"),
    line: read("--line"),
    fillTop: read("--line-fill-top"),
    fillBottom: read("--line-fill-bottom"),
    negative: read("--negative"),
    negativeFill: read("--negative-fill"),
    font: getComputedStyle(document.body).fontFamily,
  };
}

function chartOptions(compact) {
  const t = theme();
  return {
    autoSize: true,  // follows the size of its box, including on phones
    layout: {
      background: { type: Charts.ColorType.Solid, color: "transparent" },
      textColor: t.text,
      fontFamily: t.font,
      fontSize: 11,
      // The full-size chart shows TradingView's logo link. The small cards
      // don't; the footer link covers them.
      attributionLogo: !compact,
    },
    grid: {
      vertLines: { visible: false },
      horzLines: { visible: !compact, color: t.grid },
    },
    rightPriceScale: {
      visible: !compact,
      borderVisible: false,
      borderColor: "transparent",
      scaleMargins: compact ? { top: 0.12, bottom: 0.04 } : { top: 0.1, bottom: 0.06 },
    },
    leftPriceScale: { visible: false },
    timeScale: {
      visible: !compact,
      borderVisible: false,
      borderColor: "transparent",
      fixLeftEdge: true,
      fixRightEdge: true,
      lockVisibleTimeRangeOnResize: true,
    },
    crosshair: {
      mode: Charts.CrosshairMode.Magnet,
      vertLine: { color: t.guide, width: 1, style: Charts.LineStyle.Solid, labelVisible: !compact, labelBackgroundColor: t.strong },
      horzLine: { visible: !compact, labelVisible: !compact, color: t.guide, style: Charts.LineStyle.Dashed, labelBackgroundColor: t.strong },
    },
    handleScroll: !compact,
    handleScale: !compact,
  };
}

// Series that cross zero (the yield curve) get a baseline chart: blue above
// zero, red below. Everything else gets a soft area chart.
function crossesZero(series) {
  return series.history.some((point) => point[1] < 0) || series.code === "T10Y2Y";
}

function seriesColors(series, compact) {
  const t = theme();
  if (crossesZero(series)) {
    return {
      topLineColor: t.line, topFillColor1: t.fillTop, topFillColor2: t.fillBottom,
      bottomLineColor: t.negative, bottomFillColor1: t.fillBottom, bottomFillColor2: t.negativeFill,
      crosshairMarkerBorderColor: t.surface,
    };
  }
  return { lineColor: t.line, topColor: t.fillTop, bottomColor: t.fillBottom, crosshairMarkerBorderColor: t.surface };
}

function addSeries(chart, series, compact) {
  const options = {
    lineWidth: 2,
    priceLineVisible: false,
    lastValueVisible: !compact,
    crosshairMarkerRadius: 4,
    crosshairMarkerBorderWidth: 2,
    priceFormat: { type: "custom", formatter: (value) => formatValue(value, series), minMove: 10 ** -series.decimals },
    ...seriesColors(series, compact),
  };
  if (crossesZero(series)) {
    return chart.addSeries(Charts.BaselineSeries, { ...options, baseValue: { type: "price", price: 0 } });
  }
  return chart.addSeries(Charts.AreaSeries, options);
}

function toChartData(points) {
  return points.map(([day, value]) => ({ time: day, value }));
}

// ---------- cards ----------

function buildCard(series) {
  const card = el("article", "card");

  const top = el("div", "card-top");
  top.appendChild(el("h3", "", series.name));
  const status = el("span", "status");
  top.appendChild(status);
  card.appendChild(top);

  const value = el("p", "value", formatValue(series.latest_value, series));
  card.appendChild(value);
  const asOf = el("p", "as-of", "As of " + formatDay(series.latest_date, series.frequency));
  card.appendChild(asOf);
  if (series.stale) status.append(el("span", "stale-tag", "Not updated recently"));

  // Change rows: label + value, kept so live prices can update them.
  const changes = el("dl", "changes");
  const rows = {};
  const rowSpecs = [["last", "Last reading", series.change_last], ["m1", "1 month", series.change_1m], ["y1", "1 year", series.change_1y]];
  for (const [key, label, change] of rowSpecs) {
    if (key === "last" && series.frequency === "monthly") continue;
    const row = el("div");
    const term = el("dt", "", label);
    const amount = el("dd", "", formatChange(change, series.change_type));
    row.append(term, amount);
    changes.appendChild(row);
    rows[key] = { term, amount };
  }
  card.appendChild(changes);

  // The small chart: the last 12 months.
  const chartBox = el("div", "card-chart");
  const readout = el("div", "chart-readout");
  readout.hidden = true;
  chartBox.appendChild(readout);
  card.appendChild(chartBox);

  const expand = el("button", "expand-button", "Open full chart");
  expand.type = "button";
  expand.addEventListener("click", () => openDetail(series.code));
  card.appendChild(expand);

  card.appendChild(el("p", "note", series.note));

  state.cards.set(series.code, { card, status, value, asOf, rows, chartBox, readout, chart: null, line: null, lastTime: null, live: null });
  return card;
}

// Charts are drawn after the cards are on the page, so they know their size.
function drawCardChart(series) {
  const parts = state.cards.get(series.code);
  if (series.history.length < 2) return;
  const yearAgo = daysBefore(series.history[series.history.length - 1][0], 366);
  const points = series.history.filter((point) => point[0] >= yearAgo);

  const chart = Charts.createChart(parts.chartBox, chartOptions(true));
  const line = addSeries(chart, series, true);
  line.setData(toChartData(points));
  chart.timeScale().fitContent();

  // Hovering shows the date and value at the top of the chart. O(1) per move.
  chart.subscribeCrosshairMove((param) => {
    const point = param.time ? param.seriesData.get(line) : null;
    if (!point) { parts.readout.hidden = true; return; }
    parts.readout.textContent = `${formatDay(timeToKey(param.time), series.frequency)}: ${formatValue(point.value, series)}`;
    parts.readout.hidden = false;
  });
  parts.chartBox.addEventListener("click", () => openDetail(series.code));

  parts.chart = chart;
  parts.line = line;
  parts.lastTime = points[points.length - 1][0];
  state.charts.push({ chart, line, series, compact: true });
}

// ---------- the full-size chart dialog ----------

function setupDetail() {
  const dialog = document.getElementById("detail");
  document.getElementById("detail-close").addEventListener("click", () => dialog.close());
  // Clicking the dark backdrop outside the box also closes it.
  dialog.addEventListener("click", (event) => { if (event.target === dialog) dialog.close(); });

  const buttons = document.getElementById("range-buttons");
  for (const [label, days] of RANGES) {
    const button = el("button", "range-button", label);
    button.type = "button";
    button.dataset.days = String(days);
    button.addEventListener("click", () => showRange(days));
    buttons.appendChild(button);
  }
}

function showRange(days) {
  const detail = state.detail;
  if (!detail || !detail.series) return;
  const history = detail.series.history;
  const live = state.cards.get(detail.series.code).live;
  const lastDaily = history[history.length - 1][0];
  // End the range at today's live point when there is one.
  const last = live && live.day > lastDaily ? live.day : lastDaily;
  const first = history[0][0];
  const from = daysBefore(last, days);
  detail.chart.timeScale().setVisibleRange({ from: from < first ? first : from, to: last });
  for (const button of document.querySelectorAll(".range-button")) {
    button.setAttribute("aria-pressed", String(Number(button.dataset.days) === days));
  }
}

function openDetail(code) {
  const series = state.seriesByCode.get(code);
  const dialog = document.getElementById("detail");
  document.getElementById("detail-title").textContent = series.name;
  document.getElementById("detail-note").textContent = series.note;
  dialog.showModal();

  if (!state.detail) {
    const chart = Charts.createChart(document.getElementById("detail-chart"), chartOptions(false));
    state.detail = { chart, line: null, series: null };
    state.charts.push({ chart, line: null, series: null, compact: false, isDetail: true });
  }
  const detail = state.detail;
  if (detail.line) detail.chart.removeSeries(detail.line);
  detail.series = series;
  detail.line = addSeries(detail.chart, series, false);
  detail.chart.applyOptions({
    localization: { locale: "en-US", timeFormatter: (time) => formatDay(timeToKey(time), series.frequency) },
  });

  // Include today's live point, if one has arrived.
  const parts = state.cards.get(code);
  const points = toChartData(series.history);
  if (parts.live && parts.live.day > series.history[series.history.length - 1][0]) {
    points.push({ time: parts.live.day, value: parts.live.price });
  }
  detail.line.setData(points);
  const entry = state.charts.find((item) => item.isDetail);
  entry.line = detail.line;
  entry.series = series;
  showRange(366);
  refreshDetailText(code);
}

// Copy the card's current numbers into the open dialog.
function refreshDetailText(code) {
  const detail = state.detail;
  const dialog = document.getElementById("detail");
  if (!detail || !dialog.open || detail.series.code !== code) return;
  const parts = state.cards.get(code);
  document.getElementById("detail-value").textContent = parts.value.textContent;
  const status = document.getElementById("detail-status");
  status.replaceChildren(...[...parts.status.childNodes].map((node) => node.cloneNode(true)));
  const changes = document.getElementById("detail-changes");
  changes.replaceChildren();
  for (const row of Object.values(parts.rows)) {
    const item = el("div");
    item.append(el("dt", "", row.term.textContent), el("dd", "", row.amount.textContent));
    changes.appendChild(item);
  }
}

// ---------- live prices ----------

// Show a live price on a card (and the open dialog and the table).
// Big O: O(1) per update.
function applyLivePrice(code, price, when, lastLabel, lastChange, statusKind) {
  const series = state.seriesByCode.get(code);
  const parts = state.cards.get(code);
  if (!series || !parts || !isGoodPrice(price)) return;

  // The chart's date for this price. Bitcoin's daily bars use UTC dates.
  const day = code === "BTC-USD" ? when.toISOString().slice(0, 10) : dayKey(when);
  parts.live = { price, day };

  parts.value.textContent = formatValue(price, series);
  parts.asOf.textContent = statusKind === "live"
    ? "Live price from Coinbase · " + clockSecondsFormat.format(when)
    : "Quote time " + clockFormat.format(when) + " · refreshes every 15 min";
  setStatus(parts.status, statusKind);

  if (parts.rows.last) {
    parts.rows.last.term.textContent = lastLabel;
    parts.rows.last.amount.textContent = formatChange(lastChange, "pct");
  }
  parts.rows.m1.amount.textContent = formatChange(changeBetween(price, series.base_1m, series.change_type), series.change_type);
  parts.rows.y1.amount.textContent = formatChange(changeBetween(price, series.base_1y, series.change_type), series.change_type);

  // Update the last point of the charts (or add today's point).
  if (parts.line && day >= parts.lastTime) {
    parts.line.update({ time: day, value: price });
    parts.lastTime = day;
  }
  const detail = state.detail;
  if (detail && detail.series && detail.series.code === code && day >= detail.series.history[detail.series.history.length - 1][0]) {
    detail.line.update({ time: day, value: price });
  }
  refreshDetailText(code);
  updateTableRow(code);
}

function setStatus(container, kind) {
  container.replaceChildren();
  if (kind === "live") {
    const pill = el("span", "pill pill-live");
    pill.append(el("span", "dot"), document.createTextNode("Live"));
    container.appendChild(pill);
  } else if (kind === "reconnecting") {
    container.appendChild(el("span", "pill pill-wait", "Reconnecting…"));
  } else if (kind === "delayed") {
    container.appendChild(el("span", "pill pill-delayed", "15-min updates"));
  }
}

// Bitcoin: one WebSocket connection to Coinbase's public feed (no account or
// key needed). If it drops, it reconnects, waiting a little longer each time.
function startBitcoinStream() {
  if (!state.cards.has("BTC-USD")) return;
  let retryMs = 1000;
  let pending = null;
  let timer = null;
  let lastPaint = 0;

  function paint() {
    timer = null;
    lastPaint = Date.now();
    if (!pending) return;
    const { price, open24, when } = pending;
    pending = null;
    applyLivePrice("BTC-USD", price, when, "24 hours", changeBetween(price, open24, "pct"), "live");
  }

  function connect() {
    const socket = new WebSocket(BTC_SOCKET_URL);
    socket.addEventListener("open", () => {
      retryMs = 1000;
      socket.send(JSON.stringify({ type: "subscribe", product_ids: ["BTC-USD"], channels: ["ticker"] }));
    });
    socket.addEventListener("message", (event) => {
      let message;
      try { message = JSON.parse(event.data); } catch { return; }
      if (!message || message.type !== "ticker" || message.product_id !== "BTC-USD") return;
      const price = Number(message.price);
      const open24 = Number(message.open_24h);
      const when = new Date(message.time);
      if (!isGoodPrice(price) || Number.isNaN(when.getTime())) return;
      pending = { price, open24: isGoodPrice(open24) ? open24 : null, when };
      // Trades can arrive many times a second; redraw at most twice a second.
      if (!timer) timer = setTimeout(paint, Math.max(0, REPAINT_EVERY_MS - (Date.now() - lastPaint)));
    });
    socket.addEventListener("close", () => {
      const parts = state.cards.get("BTC-USD");
      setStatus(parts.status, "reconnecting");
      refreshDetailText("BTC-USD");
      setTimeout(connect, retryMs);
      retryMs = Math.min(retryMs * 2, 60 * 1000);
    });
    socket.addEventListener("error", () => socket.close());
  }
  connect();
}

// Market prices: read live.json (written by the server every 15 minutes).
async function refreshLiveFile() {
  try {
    // The ?t= part makes sure we get the newest copy, not a cached one.
    const response = await fetch(`live.json?t=${Date.now()}`, { cache: "no-store" });
    if (!response.ok) return;  // no live.json yet: the daily values stay
    const live = await response.json();
    const quotes = live && live.quotes ? live.quotes : {};
    for (const [code, quote] of Object.entries(quotes)) {
      const series = state.seriesByCode.get(code);
      if (!series || series.live !== "15min" || !quote) continue;
      const when = new Date(quote.time);
      if (!isGoodPrice(quote.price) || Number.isNaN(when.getTime())) continue;
      if (quote.date < series.latest_date) continue;  // older than the daily data
      const prevClose = isGoodPrice(quote.prev_close) ? quote.prev_close : null;
      applyLivePrice(code, quote.price, when, "Today", changeBetween(quote.price, prevClose, "pct"), "delayed");
    }
  } catch (error) {
    console.warn("live.json not available right now:", error);
  }
}

function startLiveFilePolling() {
  refreshLiveFile();
  setInterval(() => {
    if (document.visibilityState === "visible") refreshLiveFile();
  }, LIVE_FILE_POLL_MS);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") refreshLiveFile();
  });
}

// ---------- the table ----------

const tableRows = new Map();

function buildTableRow(series) {
  const row = el("tr");
  const name = el("th", "", series.name);
  name.setAttribute("scope", "row");
  row.appendChild(name);
  const cells = [el("td"), el("td"), el("td"), el("td"), el("td")];
  row.append(...cells);
  tableRows.set(series.code, cells);
  return row;
}

function updateTableRow(code) {
  const series = state.seriesByCode.get(code);
  const parts = state.cards.get(code);
  const cells = tableRows.get(code);
  if (!cells) return;
  cells[0].textContent = parts.value.textContent;
  cells[1].textContent = parts.live ? "Live" : formatDay(series.latest_date, series.frequency);
  cells[2].textContent = parts.rows.last ? parts.rows.last.amount.textContent : "n/a";
  cells[3].textContent = parts.rows.m1.amount.textContent;
  cells[4].textContent = parts.rows.y1.amount.textContent;
}

// ---------- light and dark mode ----------

function recolorCharts() {
  for (const item of state.charts) {
    item.chart.applyOptions(chartOptions(item.compact));
    if (item.line) item.line.applyOptions(seriesColors(item.series, item.compact));
  }
}

// ---------- put it all on the page ----------

function render(data) {
  document.getElementById("updated").textContent = "Daily data updated " + data.generated_at;

  const signalList = document.getElementById("signals");
  for (const text of data.signals) signalList.appendChild(el("li", "", text));

  // Group the series in one pass: O(S).
  const byGroup = new Map(data.groups.map((group) => [group, []]));
  for (const series of data.series) {
    state.seriesByCode.set(series.code, series);
    if (!byGroup.has(series.group)) byGroup.set(series.group, []);
    byGroup.get(series.group).push(series);
  }

  const groupsContainer = document.getElementById("groups");
  const tableBody = document.querySelector("#data-table tbody");
  for (const [group, members] of byGroup) {
    if (members.length === 0) continue;
    const section = el("section");
    section.appendChild(el("h2", "", group));
    const grid = el("div", "grid");
    for (const series of members) {
      grid.appendChild(buildCard(series));
      tableBody.appendChild(buildTableRow(series));
    }
    section.appendChild(grid);
    groupsContainer.appendChild(section);
  }

  for (const series of data.series) {
    drawCardChart(series);
    updateTableRow(series.code);
  }
}

async function start() {
  if (!Charts) {
    document.getElementById("updated").textContent = "The chart library didn't load. Please refresh the page.";
    return;
  }
  try {
    const response = await fetch(`data.json?t=${Date.now()}`, { cache: "no-store" });
    if (!response.ok) throw new Error("HTTP " + response.status);
    render(await response.json());
  } catch (error) {
    document.getElementById("updated").textContent = "Couldn't load the data right now. Please try again later.";
    console.error("Failed to load data.json:", error);
    return;
  }
  setupDetail();
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", recolorCharts);
  startBitcoinStream();
  startLiveFilePolling();
}

start();
