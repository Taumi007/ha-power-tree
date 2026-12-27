// Stromlauf-Sankey für die Analyse: Netz → Sicherungskästen (hintereinander) → Räume/Töpfe, in kWh des Zeitraums.
// Geräte werden je Kasten und Raum zusammengefasst; abgezweigt wird nur, wo sich der Strom nennenswert aufteilt.
// Was ein Zähler mehr misst als seine gemessenen Abgänge, landet als »Sonstiges« im Kasten dieses Zählers.
import { GRID, PHASES, svg } from "./util.js";

const COLORS = ["#6f9fc8", "#c9a25b", "#86b07a", "#a985c4", "#cf8a6e", "#5fae9f", "#c27ba0", "#8d99ae"];
const GREY = "#8a8f96";
const NONE = "__none";

const kwhN = (v) => (v >= 100 ? String(Math.round(v)) : v.toFixed(v >= 10 ? 1 : 2)).replace(".", ",");

/** Baum {id, name, value, kind: grid|cabinet|room|rest, children, deficit} aus Netz und Statistik. */
export function flowTree(net, data, stats) {
  const kwh = (e) => Math.max(0, stats[e]?.kwh ?? 0);
  const metered = (id) => { const n = net.nodes.get(id); return !n.feed_in && net.meterOf(id) && stats[net.meterOf(id)]; };
  const cab = (id) => net.cabinetOf(id) ?? NONE;

  // nächstgelegene gemessene Knoten unter id (Einspeisungen samt allem darunter ausgenommen)
  const nearest = (id) => {
    const out = [];
    const walk = (k) => { for (const c of net.kids(k)) { if (net.nodes.get(c).feed_in) continue; if (metered(c)) out.push(c); else walk(c); } };
    walk(id);
    return out;
  };

  // Beiträge je Kasten: Räume aus den Zählern am Ende, Sonstiges aus den Resten der Zähler darüber
  const buckets = new Map(); // cab → Map(key → kWh)
  const deficit = new Map();
  const add = (c, key, v) => {
    if (!buckets.has(c)) buckets.set(c, new Map());
    const b = buckets.get(c);
    b.set(key, (b.get(key) ?? 0) + v);
  };
  for (const id of net.nodes.keys()) {
    if (!metered(id)) continue;
    const kids = nearest(id);
    const own = kwh(net.meterOf(id));
    if (!kids.length) { if (own > 0) add(cab(id), `room:${net.area(id) ?? NONE}`, own); continue; }
    const rest = own - kids.reduce((a, k) => a + kwh(net.meterOf(k)), 0);
    if (rest > 0) add(cab(id), "rest", rest);
    else if (rest < 0) deficit.set(cab(id), (deficit.get(cab(id)) ?? 0) - rest);
  }
  // Netzanschluss: was die Phasen mehr messen als die Zähler darunter
  const gridMeters = PHASES.map((p) => data.grid?.phases?.[p]?.meter).filter((e) => e && stats[e]);
  if (gridMeters.length) {
    const top = nearest(GRID).reduce((a, k) => a + kwh(net.meterOf(k)), 0);
    const rest = gridMeters.reduce((a, e) => a + (stats[e]?.kwh ?? 0), 0) - top;
    if (rest > 0) add("__grid", "rest", rest);
  }

  // Welcher Kasten speist welchen: der Kasten des ersten Knotens darüber, der in einem anderen Kasten liegt
  const parentCab = new Map();
  for (const [id, n] of net.nodes) {
    const c = cab(id);
    if (c === NONE || parentCab.has(c)) continue;
    let p = n.parent, pc = "__grid";
    while (p && p !== GRID && net.nodes.has(p)) {
      const x = cab(p);
      if (x !== c) { pc = x; break; }
      p = net.nodes.get(p).parent;
    }
    if (pc === c) pc = "__grid";
    parentCab.set(c, pc);
  }
  parentCab.set(NONE, "__grid");

  const cabName = (c) => { const x = net.cabinets.get(c); return x ? x.name || x.code || c : "Ohne Kasten"; };
  const roomName = (k) => (k === NONE ? "Ohne Raum" : net.areaName(k));
  const mk = (id, name, kind) => ({ id, name, kind, value: 0, children: [], deficit: 0 });
  const nodes = new Map([["__grid", mk("__grid", "Netz", "grid")]]);
  const cabNode = (c) => {
    if (nodes.has(c)) return nodes.get(c);
    const n = mk(c, cabName(c), "cabinet");
    n.deficit = deficit.get(c) ?? 0;
    nodes.set(c, n);
    cabNode(parentCab.get(c) ?? "__grid").children.push(n);
    return n;
  };
  const used = new Set([...buckets.keys()].filter((c) => c !== "__grid"));
  for (const c of used) cabNode(c);
  for (const [c, b] of buckets) {
    const target = c === "__grid" ? nodes.get("__grid") : cabNode(c);
    for (const [key, v] of b) {
      target.children.push(key === "rest"
        ? { ...mk(`${c}:rest`, "Sonstiges", "rest"), value: v }
        : { ...mk(`${c}:${key}`, roomName(key.slice(5)), "room"), value: v });
    }
  }
  // Summen von unten nach oben
  const sum = (n) => { if (n.children.length) n.value = n.children.reduce((a, c) => a + sum(c), 0); return n.value; };
  const root = nodes.get("__grid");
  sum(root);
  if (!root.value) return null;

  // Kleine Abgänge je Knoten zusammenfassen: unter 6 % des Kastens (höchstens 2 % vom Ganzen, mindestens 0,4 %), höchstens 8 Räume je Kasten
  const tidy = (n) => {
    n.children = n.children.filter((c) => c.value > 0);
    n.children.forEach(tidy);
    const sorted = [...n.children].sort((a, b) => b.value - a.value);
    const keep = [], drop = [];
    for (const c of sorted) {
      const tiny = c.value < Math.max(root.value * 0.004, Math.min(n.value * 0.06, root.value * 0.02));
      (c.kind !== "cabinet" && (tiny || keep.filter((x) => x.kind !== "cabinet").length >= 8) ? drop : keep).push(c);
    }
    if (drop.length === 1) keep.push(drop[0]);
    else if (drop.length) keep.push({ ...mk(`${n.id}:small`, `${drop.length} kleinere`, "small"), value: drop.reduce((a, c) => a + c.value, 0), parts: drop });
    n.children = keep.sort((a, b) => order(a) - order(b) || b.value - a.value);
  };
  const order = (c) => ({ cabinet: 0, room: 1, small: 2, rest: 3 })[c.kind] ?? 4;
  tidy(root);
  return root;
}

/** SVG des Baums; Breite in px. */
export function flowSankey(tree, width, { onCabinet = null } = {}) {
  let depth = 0, leaves = 0;
  const walk = (n, d) => { n.depth = d; depth = Math.max(depth, d); if (!n.children.length) leaves++; n.children.forEach((c) => walk(c, d + 1)); };
  walk(tree, 0);

  const nodeW = 12, pad = 6, minSlot = 18;
  const labelW = Math.min(200, Math.max(130, width * 0.22));
  const colW = depth ? (width - labelW - nodeW - 8) / depth : 0;
  const height = Math.max(280, leaves * (minSlot + pad) + 40);
  const k = (height - 40 - pad * Math.max(leaves - 1, 0)) / tree.value;

  // Farbe je Kasten der ersten Ebene, darunter geerbt
  let ci = 0;
  const color = (n, inherited) => {
    n.color = n.kind === "rest" || n.kind === "small" ? GREY : n.kind === "grid" ? "var(--sn-accent)"
      : n.depth === 1 ? COLORS[ci++ % COLORS.length] : inherited;
    n.children.forEach((c) => color(c, n.kind === "grid" ? null : n.color));
  };
  color(tree, null);

  // Positionen: Blätter von oben nach unten, innere Knoten mittig über ihren Kindern
  let cursor = 24;
  const place = (n) => {
    n.h = Math.max(n.value * k, 1.5);
    n.x = 4 + n.depth * colW;
    if (!n.children.length) {
      const slot = Math.max(n.h, minSlot);
      n.y = cursor + (slot - n.h) / 2;
      cursor += slot + pad;
      return;
    }
    n.children.forEach(place);
    const top = n.children[0].y, bot = n.children.at(-1).y + n.children.at(-1).h;
    n.y = (top + bot) / 2 - n.h / 2;
  };
  place(tree);

  const root = svg("svg", { width, height: cursor + 10, viewBox: `0 0 ${width} ${cursor + 10}`, class: "sankey", role: "img", "aria-label": "Stromlauf durch die Sicherungskästen" });
  const links = svg("g", {}), rects = svg("g", {}), labels = svg("g", {});
  root.append(links, rects, labels);
  const tip = (n) => `${n.name}: ${kwhN(n.value)} kWh${n.deficit > 0.05 ? `\nFehlbetrag ${kwhN(n.deficit)} kWh (Geräte messen mehr als der Zähler)` : ""}${n.parts ? `\n${n.parts.map((p) => `${p.name} ${kwhN(p.value)} kWh`).join("\n")}` : ""}`;

  const draw = (n) => {
    let sy = n.y;
    for (const c of n.children) {
      const ch = c.value * k, sx = n.x + nodeW, tx = c.x, mid = (sx + tx) / 2;
      const p = svg("path", {
        d: `M${sx},${sy} C${mid},${sy} ${mid},${c.y} ${tx},${c.y} L${tx},${c.y + ch} C${mid},${c.y + ch} ${mid},${sy + ch} ${sx},${sy + ch} Z`,
        fill: c.color, "fill-opacity": 0.3,
      }, svg("title", {}, `${n.name} → ${tip(c)}`));
      p.addEventListener("mouseenter", () => p.setAttribute("fill-opacity", 0.55));
      p.addEventListener("mouseleave", () => p.setAttribute("fill-opacity", 0.3));
      links.append(p);
      sy += ch;
      draw(c);
    }
    const r = svg("rect", { x: n.x, y: n.y, width: nodeW, height: n.h, rx: 2, fill: n.color, class: n.kind === "cabinet" && onCabinet ? "clickable" : "" }, svg("title", {}, tip(n)));
    if (n.kind === "cabinet" && onCabinet) r.addEventListener("click", () => onCabinet(n.id));
    rects.append(r);
    // Blätter rechts neben dem Balken, Kästen darüber, damit nichts mit den Abzweigen kollidiert
    const leaf = !n.children.length;
    const t = svg("text", leaf ? { x: n.x + nodeW + 5, y: n.y + n.h / 2, "dominant-baseline": "middle" }
      : { x: n.x, y: n.y - 5, class: "cab" },
      svg("tspan", { class: "n" }, n.name), svg("tspan", { class: "v", dx: 6 }, `${kwhN(n.value)} kWh`),
      n.deficit > 0.05 ? svg("tspan", { class: "bad", dx: 6 }, `−${kwhN(n.deficit)} fehlt`) : null);
    labels.append(t);
  };
  draw(tree);
  return root;
}
