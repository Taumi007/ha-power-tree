// Lovelace-Karte »PowerTree«: Leistung eines Knotens und seiner Abgänge, zum Durchklicken.
//
//   type: custom:powertree-card
//   node: sicherung_kuche     # optional, ohne = ganzes Haus
//   title: Küche              # optional
//   max_items: 8              # optional, Rest unter »weitere«
//
// Die Integration lädt diese Datei selbst (keine Ressource nötig).
import { Net } from "./net.js";
import { GRID, fmtW, h, num } from "./util.js";

const CSS = `
:host { display: block; --pt-sub: color-mix(in srgb, var(--secondary-text-color) 55%, var(--primary-text-color)); }
ha-card { padding: 12px 16px 14px; }
.head { display: flex; align-items: baseline; gap: 8px; margin-bottom: 8px; }
.head .t { font-size: 16px; font-weight: 600; flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.head .v { font-size: 22px; font-weight: 700; font-variant-numeric: tabular-nums; }
.crumbs { display: flex; flex-wrap: wrap; gap: 4px; font-size: 12px; color: var(--pt-sub); margin: -4px 0 6px; }
.crumbs button { border: 0; background: none; color: var(--primary-color); padding: 0; cursor: pointer; font: inherit; }
.row { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 2px 10px; align-items: center; padding: 5px 0; border: 0; border-top: 1px solid var(--divider-color); background: none; color: inherit; font: inherit; text-align: left; width: 100%; }
.row.click { cursor: pointer; }
.row .n { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.row .n small { color: var(--pt-sub); margin-left: 6px; }
.row .w { font-variant-numeric: tabular-nums; text-align: right; }
.row .bar { grid-column: 1 / -1; height: 3px; border-radius: 2px; background: var(--divider-color); overflow: hidden; }
.row .bar i { display: block; height: 100%; background: var(--primary-color); }
.row.rest .n, .row.rest .w { color: var(--pt-sub); font-style: italic; }
.row.rest .bar i { background: var(--pt-sub); }
.row.neg .w { color: var(--error-color); }
.row .chev { color: var(--pt-sub); margin-left: 4px; }
.warn { color: var(--warning-color); font-size: 13px; margin: 4px 0; }
.muted { color: var(--pt-sub); font-size: 13px; }
`;

class PowerTreeCard extends HTMLElement {
  static getStubConfig() {
    return { title: "PowerTree" };
  }

  static getConfigElement() {
    return document.createElement("powertree-card-editor");
  }

  setConfig(config) {
    this.config = { max_items: 8, ...config };
    this.path = config.node ? [config.node] : [];
    this.render();
  }

  getCardSize() {
    return 2 + Math.min(this.config?.max_items ?? 8, 8);
  }

  set hass(hass) {
    this._hass = hass;
    if (!this.desc && !this._loading) this.load();
    else this.renderSoon();
  }

  async load() {
    this._loading = true;
    try {
      this.desc = await this._hass.callWS({ type: "powertree/get" });
      this.net = new Net(this.desc.data, this.desc);
    } catch (err) {
      this.error = err.message ?? String(err);
    }
    this._loading = false;
    this.render();
  }

  renderSoon() {
    if (this._t) return;
    this._t = setTimeout(() => { this._t = null; this.render(); }, 500);
  }

  // sichtbare Kinder: Durchgänge (FI, Nachzählersicherung …) überspringen
  kids(id) {
    const out = [];
    for (const k of this.net.kids(id)) {
      if (this.net.isPassthrough(k)) out.push(...this.kids(k));
      else out.push(k);
    }
    return out;
  }

  moreInfo(entityId) {
    if (!entityId) return;
    this.dispatchEvent(new CustomEvent("hass-more-info", { detail: { entityId }, bubbles: true, composed: true }));
  }

  render() {
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    const hass = this._hass, net = this.net;
    const card = document.createElement("ha-card");
    const parts = [];
    if (this.error) parts.push(h("div", { class: "warn" }, `PowerTree: ${this.error}`));
    else if (!net || !hass) parts.push(h("div", { class: "muted" }, "Lade …"));
    else {
      const cur = this.path[this.path.length - 1] ?? null;
      const isRoot = !cur;
      const phases = Object.values(this.desc.data.grid?.phases ?? {}).filter((g) => g?.meter);
      const total = isRoot ? phases.reduce((a, g) => a + (num(hass, g.meter) ?? 0), 0) : net.value(cur, hass);
      const title = isRoot ? (this.config.title ?? "PowerTree") : (cur === this.config.node && this.config.title) || net.name(cur, hass);
      parts.push(h("div", { class: "head" }, h("span", { class: "t" }, title), h("span", { class: "v" }, fmtW(total))));
      const base = this.config.node ? 1 : 0;
      if (this.path.length > base) {
        parts.push(h("div", { class: "crumbs" },
          h("button", { onclick: () => { this.path = this.path.slice(0, base); this.render(); } }, this.config.node ? net.name(this.config.node, hass) : "Haus"),
          ...this.path.slice(base).flatMap((id, i) => ["›", h("button", { onclick: () => { this.path = this.path.slice(0, base + i + 1); this.render(); } }, net.name(id, hass))])));
      }
      // Zählerprüfung: Probleme in diesem Zweig
      const probs = (hass.states[this.desc.health]?.attributes?.probleme ?? [])
        .filter((p) => isRoot || p.knoten === cur || (p.knoten && net.isDescendant(p.knoten, cur)));
      if (probs.length) parts.push(h("div", { class: "warn" }, `⚠ ${probs.map((p) => `${p.adresse || p.name}: ${p.text}`).join(" · ")}`));

      const ids = isRoot ? this.kids(GRID) : this.kids(cur);
      const items = ids.map((id) => ({ id, v: net.value(id, hass), sub: this.kids(id).length }))
        .filter((x) => x.v != null || x.sub).sort((a, b) => (b.v ?? -1) - (a.v ?? -1));
      const rest = isRoot ? null : net.sensorsOf(cur).rest;
      const max = Math.max(total ?? 0, ...items.map((x) => x.v ?? 0), 1);
      const lim = this.config.max_items;
      const shown = items.slice(0, lim);
      for (const x of shown) parts.push(this.row(net.name(x.id, hass), net.address(x.id), x.v, max, x.sub ? () => { this.path = [...this.path, x.id]; this.render(); } : () => this.moreInfo(net.meterOf(x.id)), !!x.sub));
      if (items.length > lim) {
        const v = items.slice(lim).reduce((a, x) => a + (x.v ?? 0), 0);
        parts.push(this.row(`${items.length - lim} weitere`, null, v, max, null, false));
      }
      const eigen = isRoot ? [] : net.sensorsOf(cur).eigen ?? [];
      if (eigen.length) parts.push(this.row("Shelly-Eigenverbrauch", "geschätzt", eigen.reduce((a, e) => a + (num(hass, e) ?? 0), 0), max, () => this.moreInfo(eigen[0]), false, "rest"));
      if (rest) {
        const d = parseFloat(hass.states[rest]?.attributes?.fehlbetrag) || 0;
        parts.push(this.row("Sonstiges", d ? "darunter mehr gemessen" : "ohne eigenen Zähler", d ? -d : num(hass, rest), max, () => this.moreInfo(rest), false, d ? "rest neg" : "rest"));
      }
      if (!items.length && !rest) parts.push(h("div", { class: "muted" }, "Keine Abgänge mit Messung."));
    }
    card.append(...parts);
    this.shadowRoot.replaceChildren(h("style", {}, CSS), card);
  }

  row(name, sub, v, max, onclick, drill, cls = "") {
    return h(onclick ? "button" : "div", { class: `row ${cls}${onclick ? " click" : ""}`, onclick },
      h("span", { class: "n" }, name, sub ? h("small", {}, sub) : null),
      h("span", { class: "w" }, fmtW(v), drill ? h("span", { class: "chev" }, "›") : null),
      h("span", { class: "bar" }, h("i", { style: { width: `${Math.max(0, Math.min(100, ((v ?? 0) / max) * 100))}%` } })));
  }
}

// Einfacher Editor: Titel, Startknoten, Anzahl
class PowerTreeCardEditor extends HTMLElement {
  setConfig(config) {
    this.config = { ...config };
    this.render();
  }

  set hass(hass) {
    this._hass = hass;
    if (!this.desc && !this._loading) {
      this._loading = true;
      hass.callWS({ type: "powertree/get" }).then((d) => { this.desc = d; this.net = new Net(d.data, d); this.render(); }).catch(() => {});
    }
  }

  emit() {
    this.dispatchEvent(new CustomEvent("config-changed", { detail: { config: this.config }, bubbles: true, composed: true }));
  }

  render() {
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    const field = (label, el) => h("label", { style: { display: "flex", flexDirection: "column", gap: "4px", marginBottom: "12px" } }, h("span", {}, label), el);
    const title = h("input", { value: this.config.title ?? "" });
    title.addEventListener("change", () => { this.config.title = title.value || undefined; this.emit(); });
    const nodes = this.net ? [...this.net.nodes.values()].filter((n) => this.net.kids(n.id).length)
      .map((n) => [n.id, `${this.net.address(n.id) ?? ""} ${this.net.name(n.id, this._hass)}`.trim()]).sort((a, b) => a[1].localeCompare(b[1])) : [];
    const sel = h("select", {}, h("option", { value: "" }, "Ganzes Haus"), ...nodes.map(([id, l]) => h("option", { value: id, selected: this.config.node === id }, l)));
    sel.addEventListener("change", () => { this.config.node = sel.value || undefined; this.emit(); });
    const max = h("input", { type: "number", min: 1, max: 50, value: this.config.max_items ?? 8 });
    max.addEventListener("change", () => { this.config.max_items = Number(max.value) || 8; this.emit(); });
    this.shadowRoot.replaceChildren(field("Titel", title), field("Startknoten", sel), field("Höchstens so viele Zeilen", max));
  }
}

if (!customElements.get("powertree-card")) {
  customElements.define("powertree-card", PowerTreeCard);
  customElements.define("powertree-card-editor", PowerTreeCardEditor);
  // alter Name aus 0.3.0b8/b9, damit bestehende Dashboards weiter gehen
  customElements.define("stromnetz-card", class extends PowerTreeCard {});
  customElements.define("stromnetz-card-editor", class extends PowerTreeCardEditor {});
  (window.customCards ??= []).push({ type: "powertree-card", name: "PowerTree", description: "Leistung eines Knotens und seiner Abgänge, zum Durchklicken", preview: true });
}
