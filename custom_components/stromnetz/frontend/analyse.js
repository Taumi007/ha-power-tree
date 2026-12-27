// Analyse: Energie und Kosten, Grundlast, Stromfresser, Messpunkt-Vorschläge, Sicherungs-Auslastung,
// Phasen-Schieflast. Daten: stromnetz/analyse (Stundenwerte der Recorder-Statistik).
import { PHASES, PHASE_LABEL, fmtW, h } from "./util.js";
import { flowSankey, flowTree } from "./flowsankey.js";

const RANGES = [[1, "24 h"], [7, "7 Tage"], [30, "30 Tage"]];
const HOURS_YEAR = 8760;

const kwhN = (v) => (v == null ? "–" : (v >= 100 ? String(Math.round(v)) : v.toFixed(v >= 10 ? 1 : 2)).replace(".", ","));
const kwh = (v) => (v == null ? "–" : `${kwhN(v)} kWh`);
const eurN = (v) => (v == null ? "–" : v >= 100 ? String(Math.round(v)) : v.toFixed(2).replace(".", ","));
const wN = (v) => (v == null ? "–" : String(Math.round(v)));
const eur = (v) => (v == null ? "–" : v >= 100 ? `${Math.round(v)} €` : `${v.toFixed(2).replace(".", ",")} €`);
const pct = (v) => (v == null ? "–" : `${Math.round(v * 100)} %`);

export class AnalyseView {
  constructor(panel) {
    this.p = panel;
    this.days = Number(localStorage.getItem("stromnetz.analyse.days")) || 7;
    this.result = null;
    this.loading = false;
    this.error = null;
    this.showAll = {};
    this.el = h("div", { class: "analyse" });
  }

  get price() {
    const v = parseFloat(String(this.p.data?.settings?.price ?? 0.3).replace(",", "."));
    return Number.isFinite(v) && v > 0 ? v : 0.3;
  }

  async load(force = false) {
    if (this.loading || (this.result && !force && this.result.days === this.days)) return;
    this.loading = true;
    this.error = null;
    this.render();
    try {
      this.result = await this.p.hass.callWS({ type: "stromnetz/analyse", days: this.days });
    } catch (err) {
      this.error = err.message ?? String(err);
    }
    this.loading = false;
    this.render();
  }

  goto(id) {
    if (!id) return;
    const p = this.p;
    p.tab = "flow"; p.selection = { type: "node", id }; p.render(); p.flow.focus(id);
  }

  render() {
    const p = this.p;
    const seg = h("div", { class: "segment an-seg" }, ...RANGES.map(([d, l]) => h("button", {
      class: this.days === d ? "active" : "",
      onclick: () => { this.days = d; localStorage.setItem("stromnetz.analyse.days", d); this.load(); },
    }, l)));
    const head = h("div", { class: "row an-head" }, h("h3", { class: "grow" }, "Analyse"), seg,
      h("span", { class: "muted small" }, `Strompreis ${(this.price * 100).toFixed(1).replace(".", ",")} ct/kWh (Daten → Einstellungen)`),
      h("button", { class: "chip", onclick: () => this.load(true), disabled: this.loading }, this.loading ? "Lädt …" : "Neu laden"));
    const parts = [head];
    if (this.error) parts.push(h("div", { class: "err-line" }, `Auswertung fehlgeschlagen: ${this.error}`));
    if (!this.result) {
      parts.push(h("p", { class: "muted" }, this.loading ? "Lese die Statistik des Recorders …" : ""));
      if (!this.loading && !this.error) this.load();
    } else {
      try {
        parts.push(...this.sections());
      } catch (err) {
        console.error(err);
        parts.push(h("div", { class: "err-line" }, `Fehler in der Auswertung: ${err.message}`));
      }
    }
    this.el.replaceChildren(...parts);
    return this.el;
  }

  // ── Bausteine ─────────────────────────────────────────────────────────────
  sections() {
    const p = this.p, net = p.net, desc = p.desc, S = this.result.stats, days = this.result.days, price = this.price;
    const st = (e) => (e ? S[e] : null);
    const perYear = (k) => (k == null ? null : (k / days) * 365);
    const name = (id) => `${net.address(id) ?? ""} ${net.name(id, p.hass)}`.trim();
    const strip = (s) => s.replace(p.data?.settings?.name_prefix ?? "", "").replace(/\s*(Leistung|Summe)$/i, "");

    // Messgeräte am Ende des Baums: Zähler ohne gemessene Knoten darunter
    const metered = [...net.nodes.values()].filter((n) => net.meterOf(n.id) && !n.feed_in);
    const hasMeteredBelow = (id) => net.kids(id).some((k) => net.meterOf(k) || hasMeteredBelow(k));
    const leaves = metered.filter((n) => !hasMeteredBelow(n.id)).map((n) => ({ id: n.id, label: name(n.id), s: st(net.meterOf(n.id)), node: n.id }));
    const rests = Object.entries(desc.sensors ?? {}).filter(([, v]) => v.rest).map(([k, v]) => {
      const grid = k.startsWith("grid:");
      return { id: k, label: grid ? `Netzanschluss ${PHASE_LABEL[k.slice(5)]} – Sonstiges` : `${name(k)} – Sonstiges`, s: st(v.rest), node: grid ? null : k, rest: true, entity: v.rest };
    });
    const items = [...leaves, ...rests].filter((x) => x.s);

    // Gesamt aus den Netzphasen, sonst aus den Räumen
    const gridMeters = PHASES.map((ph) => desc.data?.grid?.phases?.[ph]).filter((g) => g?.meter);
    const rooms = (desc.groups ?? []).filter((g) => g.gruppe === "raum");
    const roomRest = Object.fromEntries((desc.groups ?? []).filter((g) => g.gruppe === "raum_sonstiges").map((g) => [g.raum, g.entity_id]));
    const sum = (list, f) => list.reduce((a, x) => a + (f(x) ?? 0), 0);
    const totalSrc = gridMeters.length ? gridMeters.map((g) => st(g.meter)) : rooms.map((r) => st(r.entity_id));
    const total = sum(totalSrc, (s) => s?.kwh);
    const totalBase = sum(totalSrc, (s) => s?.base);
    const restTotal = sum(rests, (r) => r.s?.kwh);

    const tiles = h("div", { class: "an-tiles" },
      tile("Verbrauch", kwh(total), `${eur(total * price)} in ${days === 1 ? "24 h" : `${days} Tagen`}`),
      tile("Hochgerechnet", eur(perYear(total) * price), `${Math.round(perYear(total))} kWh im Jahr`),
      tile("Grundlast Haus", fmtW(totalBase), `${eur(totalBase * HOURS_YEAR / 1000 * price)} im Jahr, läuft immer`),
      tile("Sonstiges", total ? pct(restTotal / total) : "–", `${kwh(restTotal)} nicht einem Gerät zugeordnet`));

    const out = [tiles];

    // Stromlauf durch die Kästen
    const tree = flowTree(net, desc.data ?? p.data, S);
    if (tree) {
      const host = h("div", { class: "sankey-host flow-sankey" });
      const draw = () => {
        const w = host.clientWidth;
        if (!w || w === host._w) return;
        host._w = w;
        host.replaceChildren(flowSankey(tree, Math.max(w, 760), { onCabinet: (c) => { if (!p.net.cabinets.has(c)) return; p.tab = "cabinet"; if (p.cabinetView) p.cabinetView.current = c; p.render(); } }));
      };
      this._ro?.disconnect();
      this._ro = new ResizeObserver(draw);
      this._ro.observe(host);
      const sec = box("Stromlauf", "Energie im Zeitraum vom Netz durch die Sicherungskästen zu den Räumen. Kleine Abgänge sind zusammengefasst; Sonstiges = was ein Zähler mehr misst als die Zähler darunter, »fehlt« = die Geräte messen mehr als ihr Zähler. Klick auf einen Kasten öffnet ihn.", host);
      sec.classList.add("sankey-box");
      out.push(sec);
    }

    // Räume
    if (rooms.length) {
      const rows = rooms.map((r) => ({ r, s: st(r.entity_id), rest: st(roomRest[r.raum]) })).filter((x) => x.s)
        .sort((a, b) => b.s.kwh - a.s.kwh);
      out.push(this.listBox("raeume", "Räume", "Energie und Kosten je Raum im Zeitraum; Sonstiges = Anteil ohne eigenen Zähler.",
        ["Raum", "kWh", "€", "⌀ W", "Grundlast W", "Sonstiges"], rows,
        ({ r, s, rest }) => [strip(r.name), kwhN(s.kwh), eurN(s.kwh * price), wN(s.avg), wN(s.base), rest && s.kwh ? pct(rest.kwh / s.kwh) : "–"],
        (x) => x.s.kwh));
    }

    // Stromfresser
    const byKwh = [...items].sort((a, b) => b.s.kwh - a.s.kwh);
    out.push(this.listBox("fresser", "Stromfresser", `Geräte und Sonstiges nach Energie; Kosten aufs Jahr hochgerechnet.`,
      ["Gerät", "kWh", "€/Jahr", "⌀ W", "Spitze W"], byKwh,
      (x) => [x.label, kwhN(x.s.kwh), eurN(perYear(x.s.kwh) * price), wN(x.s.avg), wN(x.s.peak)], (x) => x.s.kwh));

    // Grundlast
    const byBase = items.filter((x) => x.s.base >= 1).sort((a, b) => b.s.base - a.s.base);
    out.push(this.listBox("grundlast", "Grundlast", "Was auch nachts läuft (Median der Tiefstwerte zwischen 0 und 5 Uhr). Kosten je Jahr, wenn es durchgehend so bleibt.",
      ["Gerät", "Grundlast W", "€/Jahr", "Anteil am ⌀"], byBase,
      (x) => [x.label, wN(x.s.base), eurN(x.s.base * HOURS_YEAR / 1000 * price), x.s.avg ? pct(Math.min(1, x.s.base / x.s.avg)) : "–"], (x) => x.s.base));

    // Messpunkt-Vorschläge: großes Sonstiges mit ungemessenen Abgängen darunter
    const unmeteredBelow = (id) => {
      const outIds = [];
      const walk = (k) => { for (const c of net.kids(k)) { if (net.meterOf(c)) continue; outIds.push(c); walk(c); } };
      walk(id);
      return outIds;
    };
    const tops = (id) => net.kids(id).filter((c) => !net.meterOf(c));
    const sugg = rests.filter((r) => r.s && r.s.kwh > 0 && r.node).map((r) => {
      const cands = tops(r.node);
      const all = unmeteredBelow(r.node);
      return { ...r, cands, all };
    }).sort((a, b) => b.s.kwh - a.s.kwh);
    out.push(this.listBox("messpunkte", "Wo ein Zwischenstecker am meisten bringt",
      "Größtes Sonstiges zuerst. Ein Zähler an einem der genannten Abgänge klärt einen Teil davon auf; ohne Abgänge fehlt im Baum noch etwas.",
      ["Sonstiges unter", "kWh", "€/Jahr", "Grundlast W"], sugg,
      (x) => [[x.label.replace(/ – Sonstiges$/, ""), h("div", { class: "an-sub" }, x.cands.length
        ? `Ungemessen: ${x.cands.slice(0, 5).map((c) => `${net.address(c) ?? ""} ${net.name(c, p.hass)}`.trim()).join(", ")}${x.all.length > 5 ? ` … (${x.all.length})` : ""}`
        : "Keine Abgänge darunter – Abgang anlegen")], kwhN(x.s.kwh), eurN(perYear(x.s.kwh) * price), wN(x.s.base)],
      (x) => x.s.kwh, 10));

    // Sicherungs-Auslastung
    const lims = Object.entries(desc.limits ?? {}).map(([id, l]) => {
      const m = net.meterOf(id);
      let peak = m ? st(m)?.peak : null, approx = false;
      if (peak == null) {
        const kids = [];
        const walk = (k) => { for (const c of net.kids(k)) { if (net.meterOf(c)) kids.push(net.meterOf(c)); else walk(c); } };
        walk(id);
        const peaks = kids.map((e) => st(e)?.peak).filter((v) => v != null);
        if (peaks.length) { peak = peaks.reduce((a, b) => a + b, 0); approx = true; }
      }
      return { id, node: id, label: name(id), l, peak, approx, ratio: peak != null ? peak / l.limit : null };
    }).filter((x) => x.ratio != null).sort((a, b) => (a.approx - b.approx) || (b.ratio - a.ratio));
    if (lims.length) out.push(this.listBox("auslastung", "Auslastung der Sicherungen",
      "Höchster Wert im Zeitraum gegen die Grenze (Nennstrom × 230 V oder eigene Grenze). ≤ = Summe der Spitzen darunter, die nicht gleichzeitig auftreten müssen.",
      ["Sicherung / Knoten", "Spitze", "Grenze", "Auslastung"], lims,
      (x) => [x.label, `${x.approx ? "≤ " : ""}${fmtW(x.peak)}`, x.l.rating ? `${x.l.rating} A` : fmtW(x.l.limit), pct(x.ratio)],
      (x) => Math.min(x.ratio, 1.2), 10, (x) => (x.approx ? "approx" : x.ratio >= 0.9 ? "hot" : x.ratio >= 0.7 ? "warm" : "")));

    // Phasen
    const ph = PHASES.map((k) => ({ k, g: desc.data?.grid?.phases?.[k] })).filter((x) => x.g?.meter).map((x) => ({ ...x, s: st(x.g.meter) })).filter((x) => x.s);
    if (ph.length > 1) {
      const avgs = ph.map((x) => x.s.avg), mean = avgs.reduce((a, b) => a + b, 0) / avgs.length;
      const spread = Math.max(...avgs) - Math.min(...avgs);
      out.push(box("Phasen", `Schieflast im Mittel ${fmtW(spread)} (${mean ? pct(spread / mean) : "–"} vom Phasenmittel). Große Verbraucher auf die schwächste Phase legen gleicht aus.`,
        table(["Phase", "kWh", "⌀ W", "Spitze W", "Grundlast W"], ph.map((x) => [PHASE_LABEL[x.k], kwhN(x.s.kwh), wN(x.s.avg), wN(x.s.peak), wN(x.s.base)]),
          { bar: ph.map((x) => x.s.kwh) })));
    }

    // Lücken in der Statistik
    const gaps = metered.filter((n) => { const s = st(net.meterOf(n.id)); return !s || s.coverage < 0.5; });
    if (gaps.length) out.push(h("p", { class: "muted small" },
      `${gaps.length} Zähler ohne oder mit lückenhafter Statistik (neu, lange offline oder ohne state_class): ${gaps.slice(0, 12).map((n) => net.address(n.id) || n.id).join(", ")}${gaps.length > 12 ? " …" : ""}`));
    return out;
  }

  listBox(key, title, hint, cols, list, row, barOf, limit = 15, cls = null) {
    const all = this.showAll[key];
    const shown = all ? list : list.slice(0, limit);
    const t = table(cols, shown.map(row), { bar: shown.map(barOf), onclick: shown.map((x) => (x.node ? () => this.goto(x.node) : x.entity ? () => this.p.moreInfo(x.entity) : null)), cls: shown.map((x) => (cls ? cls(x) : "")) });
    const more = list.length > limit ? h("button", { class: "chip", onclick: () => { this.showAll[key] = !all; this.render(); } },
      all ? "Weniger" : `Alle ${list.length} zeigen`) : null;
    return box(title, hint, list.length ? t : h("p", { class: "muted" }, "Keine Daten im Zeitraum."), more);
  }
}

function tile(label, value, sub) {
  return h("div", { class: "an-tile" }, h("div", { class: "muted small" }, label), h("div", { class: "an-big" }, value), h("div", { class: "muted small" }, sub));
}

function box(title, hint, ...content) {
  return h("section", { class: "card-box" }, h("h3", {}, title), hint ? h("p", { class: "muted small" }, hint) : null, ...content);
}

function table(cols, rows, { bar = null, onclick = null, cls = null } = {}) {
  const max = bar ? Math.max(...bar.filter((v) => v > 0), 0) : 0;
  const n = cols.length - 1;
  return h("div", { class: "an-table", style: { "--tpl": `minmax(0, 2.4fr) repeat(${n}, minmax(64px, 1fr))`, "--tplm": `minmax(0, 1.8fr) repeat(${Math.min(n, 3)}, minmax(48px, 1fr))` } },
    h("div", { class: "an-row an-th" }, ...cols.map((c) => h("span", {}, c))),
    ...rows.map((r, i) => h(onclick?.[i] ? "button" : "div", { class: `an-row ${cls?.[i] ?? ""}`, onclick: onclick?.[i] ?? null },
      ...r.map((c, j) => h("span", { class: j === 0 ? "an-name" : "an-num" }, c,
        j === 0 && max ? h("i", { class: "an-bar", style: { width: `${Math.max(0, (bar[i] / max) * 100)}%` } }) : null)))));
}
