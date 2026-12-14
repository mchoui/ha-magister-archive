/* Magister Archive card — search Magister messages and the content of their attachments.
 * Served by the magister_archive integration; no resource registration needed.
 * Config: type: custom:magister-archive-card, entry_id (optional), title (optional)
 */
const MA_VERSION = "1.0.3";

const MA_TEXT = {
  en: {
    title: "Magister messages", search: "Search messages and attachments…", all: "All",
    messages: "Messages", attachments: "Attachments", results: (n) => `${n} result${n === 1 ? "" : "s"}`,
    recent: "Newest messages", none: "Nothing found.", back: "Back", from: "From", to: "To",
    open: "Open", download: "Download", noText: "no searchable text", unread: "unread",
    removed: "removed in Magister", loading: "Loading…", more: "Show more", empty: "No archive found. Add the Magister Archive integration first.",
    inAttachment: "in attachment", synced: "Last checked",
  },
  nl: {
    title: "Magister-berichten", search: "Zoek in berichten en bijlagen…", all: "Alles",
    messages: "Berichten", attachments: "Bijlagen", results: (n) => `${n} resultaat${n === 1 ? "" : "en"}`,
    recent: "Nieuwste berichten", none: "Niets gevonden.", back: "Terug", from: "Van", to: "Aan",
    open: "Openen", download: "Downloaden", noText: "geen doorzoekbare tekst", unread: "ongelezen",
    removed: "verwijderd in Magister", loading: "Laden…", more: "Meer tonen", empty: "Geen archief gevonden. Voeg eerst de integratie Magister Archief toe.",
    inAttachment: "in bijlage", synced: "Laatst gecontroleerd",
  },
};

// Magister sends subjects with HTML entities (e.g. "&amp;"): decode first, then escape once.
const dec = (s) => { const t = document.createElement("textarea"); t.innerHTML = String(s ?? ""); return t.value; };
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

class MagisterArchiveCard extends HTMLElement {
  setConfig(config) {
    this._config = config || {};
    this._state = { q: "", scope: "all", results: [], total: 0, offset: 0, view: "list", message: null, loading: false };
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (first) this._init();
  }

  get t() {
    const lang = (this._hass?.locale?.language || this._hass?.language || "en").slice(0, 2);
    return MA_TEXT[lang] || MA_TEXT.en;
  }

  getCardSize() { return 12; }
  static getStubConfig() { return {}; }

  async _init() {
    this.attachShadow({ mode: "open" });
    this.shadowRoot.innerHTML = `<style>${MagisterArchiveCard.css}</style><ha-card><div class="wrap"></div></ha-card>`;
    this._wrap = this.shadowRoot.querySelector(".wrap");
    try {
      const archives = await this._hass.callApi("GET", "magister_archive/archives");
      const wanted = this._config.entry_id;
      this._archive = archives.find((a) => a.entry_id === wanted) || archives[0];
    } catch (e) { this._archive = null; }
    if (!this._archive) { this._wrap.innerHTML = `<p class="muted">${esc(this.t.empty)}</p>`; return; }
    this._renderShell();
    this._search(true);
  }

  _renderShell() {
    const t = this.t;
    const s = this._archive.stats || {};
    this._wrap.innerHTML = `
      <div class="head">
        <div class="title">${esc(this._config.title || t.title)}</div>
        <div class="muted small">${s.messages ?? "?"} ${esc(t.messages.toLowerCase())} · ${t.synced}: ${s.last_sync ? esc(new Date(s.last_sync).toLocaleString()) : "–"}</div>
      </div>
      <div class="bar">
        <input class="q" type="search" placeholder="${esc(t.search)}" autocomplete="off">
        <div class="chips">
          ${["all", "messages", "attachments"].map((k) => `<button class="chip" data-scope="${k}">${esc(t[k])}</button>`).join("")}
        </div>
      </div>
      <div class="body"></div>`;
    const input = this._wrap.querySelector(".q");
    input.addEventListener("input", () => {
      clearTimeout(this._deb);
      this._deb = setTimeout(() => { this._state.q = input.value.trim(); this._search(true); }, 300);
    });
    this._wrap.querySelectorAll(".chip").forEach((b) => b.addEventListener("click", () => {
      this._state.scope = b.dataset.scope; this._search(true);
    }));
    this._body = this._wrap.querySelector(".body");
  }

  async _search(reset) {
    const st = this._state;
    if (reset) { st.offset = 0; st.results = []; }
    st.view = "list"; st.loading = true; this._render();
    const qs = new URLSearchParams({ q: st.q, scope: st.scope, limit: "40", offset: String(st.offset) });
    try {
      const data = await this._hass.callApi("GET", `magister_archive/search/${this._archive.entry_id}?${qs}`);
      st.results = reset ? data.results : st.results.concat(data.results);
      st.total = data.total;
    } catch (e) { st.results = []; st.total = 0; }
    st.loading = false; this._render();
  }

  async _open(id) {
    this._state.view = "message"; this._state.message = null; this._render();
    try {
      this._state.message = await this._hass.callApi("GET", `magister_archive/message/${this._archive.entry_id}/${id}`);
    } catch (e) { this._state.message = { error: true }; }
    this._render();
  }

  async _openAttachment(id, download) {
    const att = (this._state.message?.attachments || []).find((a) => String(a.id) === String(id)) || {};
    const fileName = encodeURIComponent((att.name || "attachment").replace(/[\\/]/g, "_"));
    const path = `/api/magister_archive/attachment/${this._archive.entry_id}/${id}/${fileName}${download ? "?download=1" : ""}`;
    const android = MagisterArchiveCard.inAndroidApp();
    // Desktop browsers: open the tab synchronously so the popup blocker allows it.
    const win = !download && !android ? window.open("", "_blank") : null;
    let url;
    try {
      // Other apps and new tabs carry no auth header: use a short-lived signed path.
      const signed = await this._hass.callWS({ type: "auth/sign_path", path, expires: 300 });
      url = new URL(signed.path, window.location.origin);
    } catch (e) { if (win) win.close(); return; }
    if (download) {
      // A same-origin <a download> is handed to the Android download manager by the app.
      const a = document.createElement("a");
      a.href = url.toString(); a.download = att.name || ""; a.rel = "noopener";
      document.body.appendChild(a); a.click(); a.remove();
    } else if (android) {
      // Companion app: launch an Android VIEW intent so the phone's own viewer (e.g. a PDF app) opens it.
      const type = att.content_type || "application/pdf";
      window.location.href = `intent://${url.host}${url.pathname}${url.search}` +
        `#Intent;scheme=${url.protocol.replace(":", "")};action=android.intent.action.VIEW;type=${type};` +
        `S.browser_fallback_url=${encodeURIComponent(url.toString())};end`;
    } else if (win) {
      win.location.href = url.toString();
    } else {
      window.location.href = url.toString();
    }
  }

  static inAndroidApp() {
    return !!window.externalApp || /Home ?Assistant\/.*Android|Android.*Home ?Assistant/i.test(navigator.userAgent);
  }

  _date(s) {
    if (!s) return "";
    const d = new Date(s.endsWith("Z") ? s.replace(/\.\d+Z$/, "Z") : s);
    return isNaN(d) ? s : d.toLocaleDateString(undefined, { day: "2-digit", month: "short", year: "numeric" }) + " " + d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
  }

  _render() {
    if (!this._body) return;
    const t = this.t, st = this._state;
    this._wrap.querySelectorAll(".chip").forEach((b) => b.classList.toggle("on", b.dataset.scope === st.scope));
    this._wrap.querySelector(".bar").style.display = st.view === "list" ? "" : "none";
    if (st.view === "message") return this._renderMessage();
    if (st.loading && !st.results.length) { this._body.innerHTML = `<p class="muted">${esc(t.loading)}</p>`; return; }
    const header = st.q ? t.results(st.total) : t.recent;
    const items = st.results.map((r) => {
      const hits = (r.hits || []).map((h) => `
        <div class="hit">${h.kind === "attachment" ? `<span class="tag">📎 ${esc(t.inAttachment)}: ${h.title}</span>` : ""}
          ${h.snippet ? `<div class="snip">${h.snippet}</div>` : ""}</div>`).join("");
      return `<div class="item" data-id="${r.id}">
        <div class="row1"><span class="subj ${r.is_read ? "" : "bold"}">${esc(dec(r.subject) || "–")}</span>
          ${r.attachment_count ? `<span class="clip">📎 ${r.attachment_count}</span>` : ""}</div>
        <div class="row2 muted small">${esc(dec(r.sender))} · ${esc(this._date(r.sent_at))}
          ${r.is_read ? "" : ` · <b>${esc(t.unread)}</b>`}${r.removed ? ` · ${esc(t.removed)}` : ""}</div>
        ${hits}</div>`;
    }).join("");
    const more = st.results.length < st.total ? `<button class="more">${esc(t.more)}</button>` : "";
    this._body.innerHTML = `<div class="muted small sub">${esc(header)}</div>${items || `<p class="muted">${esc(t.none)}</p>`}${more}`;
    this._body.querySelectorAll(".item").forEach((el) => el.addEventListener("click", () => this._open(el.dataset.id)));
    const m = this._body.querySelector(".more");
    if (m) m.addEventListener("click", () => { st.offset = st.results.length; this._search(false); });
  }

  _renderMessage() {
    const t = this.t, m = this._state.message;
    if (!m) { this._body.innerHTML = `<p class="muted">${esc(t.loading)}</p>`; return; }
    if (m.error) { this._body.innerHTML = `<button class="back">← ${esc(t.back)}</button><p class="muted">${esc(t.none)}</p>`; }
    else {
      const atts = (m.attachments || []).map((a) => `
        <div class="att"><span>📎 ${esc(a.name)} <span class="muted small">${a.size ? Math.round(a.size / 1024) + " kB" : ""}${a.method === "none" || a.method === "pdf-no-text" ? " · " + esc(t.noText) : ""}</span></span>
          ${a.available ? `<span><button class="openatt" data-id="${a.id}">${esc(t.open)}</button><button class="dlatt" data-id="${a.id}">${esc(t.download)}</button></span>` : ""}</div>`).join("");
      this._body.innerHTML = `
        <button class="back">← ${esc(t.back)}</button>
        <h2>${esc(dec(m.subject))}</h2>
        <div class="muted small">${esc(t.from)}: ${esc(dec(m.sender))} · ${esc(this._date(m.sent_at))}</div>
        ${m.recipients ? `<div class="muted small">${esc(t.to)}: ${esc(dec(m.recipients))}</div>` : ""}
        ${atts ? `<div class="atts">${atts}</div>` : ""}
        <iframe class="msg" sandbox="allow-same-origin allow-popups allow-popups-to-escape-sandbox" referrerpolicy="no-referrer"></iframe>`;
      const frame = this._body.querySelector("iframe.msg");
      // Follow the HA theme: Magister mails carry inline black-on-white styles that are unreadable
      // (and a white iframe canvas) in a dark theme, so override colours and backgrounds there.
      const cs = getComputedStyle(this);
      const fg = cs.getPropertyValue("--primary-text-color").trim() || "#212121";
      const link = cs.getPropertyValue("--primary-color").trim() || "#03a9f4";
      const isDark = !!this._hass?.themes?.darkMode;
      const scheme = isDark ? "dark" : "light";
      const override = isDark
        ? `*{color:${fg}!important;background-color:transparent!important;border-color:#555!important}a,a *{color:${link}!important}`
        : `a{color:${link}}`;
      frame.style.colorScheme = scheme;
      frame.srcdoc = `<!doctype html><meta charset="utf-8"><meta name="color-scheme" content="${scheme}"><base target="_blank">` +
        `<style>:root{color-scheme:${scheme}}html,body{background:transparent}` +
        `body{font-family:sans-serif;font-size:15px;line-height:1.45;color:${fg};margin:0;padding:4px 2px;word-wrap:break-word}` +
        `img{max-width:100%;height:auto}table{max-width:100%}${override}</style>${m.body_html || esc(m.body_text || "")}`;
      frame.addEventListener("load", () => {
        try { frame.style.height = Math.max(200, frame.contentDocument.body.scrollHeight + 24) + "px"; } catch (e) { frame.style.height = "60vh"; }
      });
      this._body.querySelectorAll(".openatt").forEach((b) => b.addEventListener("click", () => this._openAttachment(b.dataset.id, false)));
      this._body.querySelectorAll(".dlatt").forEach((b) => b.addEventListener("click", () => this._openAttachment(b.dataset.id, true)));
    }
    this._body.querySelector(".back").addEventListener("click", () => { this._state.view = "list"; this._render(); });
  }
}

MagisterArchiveCard.css = `
  .wrap{padding:16px}
  .head{display:flex;justify-content:space-between;align-items:baseline;gap:8px;flex-wrap:wrap;margin-bottom:10px}
  .title{font-size:20px;font-weight:500}
  .muted{color:var(--secondary-text-color)} .small{font-size:12px}
  .bar{position:sticky;top:0;background:var(--card-background-color);padding-bottom:8px;z-index:1}
  input.q{width:100%;box-sizing:border-box;padding:10px 12px;font-size:16px;border-radius:8px;border:1px solid var(--divider-color);background:var(--secondary-background-color);color:var(--primary-text-color)}
  .chips{display:flex;gap:6px;margin-top:8px}
  .chip,.more,.back,.att button{border:1px solid var(--divider-color);background:none;color:var(--primary-text-color);border-radius:16px;padding:4px 12px;cursor:pointer;font-size:13px}
  .chip.on{background:var(--primary-color);color:var(--text-primary-color,#fff);border-color:var(--primary-color)}
  .sub{margin:6px 0}
  .item{padding:10px 4px;border-bottom:1px solid var(--divider-color);cursor:pointer}
  .item:hover{background:var(--secondary-background-color)}
  .row1{display:flex;justify-content:space-between;gap:8px}
  .subj.bold{font-weight:600} .clip{white-space:nowrap;font-size:13px}
  .hit{margin-top:4px;font-size:13px} .snip{color:var(--secondary-text-color)}
  .tag{font-size:12px;color:var(--primary-color)}
  mark{background:var(--warning-color,#ffd54f);color:#000;border-radius:2px;padding:0 1px}
  .more{margin:12px auto;display:block}
  h2{margin:12px 0 4px;font-size:18px;font-weight:500}
  .atts{margin:10px 0;display:flex;flex-direction:column;gap:6px}
  .att{display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;padding:6px 8px;border-radius:8px;background:var(--secondary-background-color)}
  .att button{margin-left:4px}
  iframe.msg{width:100%;border:0;margin-top:10px;min-height:200px;background:transparent}
`;

if (!customElements.get("magister-archive-card")) {
  customElements.define("magister-archive-card", MagisterArchiveCard);
  window.customCards = window.customCards || [];
  window.customCards.push({ type: "magister-archive-card", name: "Magister Archive", description: "Search Magister messages and attachments" });
  console.info(`%c MAGISTER-ARCHIVE-CARD %c ${MA_VERSION} `, "background:#1e88e5;color:#fff", "");
}
