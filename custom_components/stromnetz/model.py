"""Datenmodell, Validierung, Adressen und Bilanz des Stromnetzes.

Bewusst ohne Home-Assistant-Import, damit es sich eigenständig testen lässt.

Gespeicherte Struktur (Version 1):

    settings   prefix, name_prefix, colors
    grid       name, pot, phases: {A|B|C: {id, name, meter}}
    pots       eigene Bilanz-Töpfe neben den HA-Areas: key -> {name, floor}
    cabinets   [{id, code, name, area, feed, rows, width, notes}]
               feed = Knoten-ID der speisenden Sicherung (Unterverteiler), sonst None
    modules    [{id, cabinet, row, slot, width, type, label, model, poles,
                 rating, curve, rcd, rcd_ma, notes}]
               Hutschienengerät. Jeder Kanal/Pol ist ein eigener Knoten (node.module + node.channel).
    nodes      [{id, parent, kind, name, seq, label, phase, module, channel, meter,
                 switch, area, feed_in, sonstiges_id, notes, pos, collapsed, passthrough, limit}]
               parent = Knoten-ID, "grid" (direkt an der Hauszuleitung) oder None (nicht verbunden)
               passthrough = None (automatisch), True/False: im Fluss als Durchgang ausblenden
               limit = Leistungsgrenze in W für Benachrichtigungen (sonst aus der Sicherung)

Rechenregel (wie bisher in generate.py):
    Rest(Knoten)   = Zähler − Σ nächste gemessene Kinder (+ Einspeisung)
    Gruppe         = Σ Rest aller gemessenen Knoten der Gruppe (Area/Topf, Stockwerk, Phase)
    Area Sonstiges = Σ Rest der Knoten der Area mit gemessenen Kindern
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field

GRID = "grid"
PHASES = ("A", "B", "C")
PHASE_LABEL = {"A": "L1", "B": "L2", "C": "L3", "N": "N"}
NEUTRAL = "N"  # Neutralleiter, z. B. als vierter Kanal eines FI; zählt in keiner Phasen-Bilanz
NODE_KINDS = ("breaker", "rcd", "relay", "junction", "outlet", "fixed", "appliance", "unknown")
MODULE_TYPES = ("breaker", "rcd", "rcbo", "relay", "meter", "other")
CURVES = ("B", "C", "D", "K", "Z")
# Buchstabe des Adress-Segments je Knotenart (ohne Hutschienengerät)
KIND_LETTER = {"outlet": "X", "junction": "A", "fixed": "E", "appliance": "G",
               "unknown": "U", "breaker": "F", "relay": "K", "rcd": "Q"}
ENTITY_RE = re.compile(r"^[a-z_]+\.[a-z0-9_]+$")
ID_RE = re.compile(r"^[a-z0-9_]+$")
CODE_RE = re.compile(r"^[A-Za-z0-9]+$")

DEFAULT_COLORS = {"A": "#c08a5b", "B": "#5b8fb0", "C": "#8e7cc3", "N": "#7d8a96"}
VOLT = 230.0
# Benachrichtigungen: Überlast (Sicherung oder eigene Grenze) und negatives Sonstiges
DEFAULT_ALERTS = {
    "enabled": True,          # Überlast überwachen
    "breaker_pct": 100,       # Grenze einer Sicherung = Nennstrom × 230 V × Prozent
    "delay": 60,              # so lange (s) muss die Grenze überschritten sein
    "notify": "",             # zusätzlich an notify.<dienst>, z. B. notify.mobile_app_iphone
    "negative": False,        # auch bei negativem Sonstiges benachrichtigen
    "tolerance": 10,          # W: kleinere Fehlbeträge gelten als Messungenauigkeit
    "health": True,           # Zählerprüfung: offline oder 0 W, obwohl darunter gemessen wird
    "health_delay": 15,       # Minuten, die der Fehler anstehen muss
}


class ModelError(Exception):
    """Fehler im Netz, der das Speichern verhindert."""


def empty() -> dict:
    return {
        "version": 1,
        "settings": {"prefix": "stromnetz_", "name_prefix": "Stromnetz ", "write_interval": 30, "self_use": True, "price": 0.30,
                     "colors": dict(DEFAULT_COLORS), "alerts": dict(DEFAULT_ALERTS)},
        "grid": {"name": "Netzanschluss", "pot": None,
                 "phases": {p: {"id": f"netz_phase_{p.lower()}", "name": f"Hauszuleitung Phase {p}", "meter": None}
                            for p in PHASES}},
        "pots": {},
        "cabinets": [],
        "modules": [],
        "nodes": [],
    }


def slug(text: str) -> str:
    text = text.lower()
    for a, b in (("ä", "a"), ("ö", "o"), ("ü", "u"), ("ß", "ss")):
        text = text.replace(a, b)
    return re.sub(r"[^a-z0-9]+", "_", text).strip("_")


def normalize(data: dict) -> dict:
    """Fehlende Felder ergänzen und Laufnummern vergeben. Gibt eine Kopie zurück."""
    d = copy.deepcopy(data)
    base = empty()
    for key, val in base.items():
        d.setdefault(key, val)
    for key, val in base["settings"].items():
        d["settings"].setdefault(key, val)
    for key, val in DEFAULT_COLORS.items():
        d["settings"]["colors"].setdefault(key, val)
    if not isinstance(d["settings"].get("alerts"), dict):
        d["settings"]["alerts"] = {}
    for key, val in DEFAULT_ALERTS.items():
        d["settings"]["alerts"].setdefault(key, val)
    for p in PHASES:
        d["grid"].setdefault("phases", {}).setdefault(p, base["grid"]["phases"][p])
    for c in d["cabinets"]:
        c.setdefault("rows", 4)
        c.setdefault("width", 16)
        c.setdefault("feed", None)
        c.setdefault("area", None)
        c.setdefault("notes", None)
    for m in d["modules"]:
        for f in ("row", "slot", "label", "model", "poles", "rating", "curve", "rcd", "rcd_ma", "notes", "device",
                  "mount", "meters", "name"):
            m.setdefault(f, None)
        m.setdefault("width", 1)
        m.setdefault("type", "breaker")
    for n in d["nodes"]:
        for f in ("name", "seq", "label", "phase", "module", "channel", "meter", "switch",
                  "area", "sonstiges_id", "notes", "pos", "device", "device_channel", "model",
                  "passthrough", "limit"):
            n.setdefault(f, None)
        n.setdefault("parent", None)
        n.setdefault("kind", "junction")
        n.setdefault("feed_in", False)
        n.setdefault("collapsed", False)
    # Laufnummern: je Elternknoten und Buchstabe fortlaufend, vorhandene bleiben stabil
    used: dict[tuple, set] = {}
    for n in d["nodes"]:
        if n["seq"] is not None:
            used.setdefault((n["parent"], KIND_LETTER.get(n["kind"], "A")), set()).add(n["seq"])
    for n in d["nodes"]:
        if n["seq"] is None and not n["module"]:
            key = (n["parent"], KIND_LETTER.get(n["kind"], "A"))
            s = used.setdefault(key, set())
            n["seq"] = max(s, default=0) + 1
            s.add(n["seq"])
    return d


@dataclass
class SensorDef:
    """Ein berechneter Sensor: Wert = Σ plus − Σ minus."""

    key: str                       # object_id ohne Präfix, zugleich unique_id-Basis
    name: str
    role: str                      # rest | summe | verbraucher | gruppe
    plus: list[str]
    minus: list[str] = field(default_factory=list)
    node: str | None = None
    attrs: dict = field(default_factory=dict)
    # Eigenes HA-Gerät statt "Stromnetz": {"kind": "topf"|"knoten", "key", "name", "area", "meter"}
    device: dict | None = None
    short: str | None = None       # Entitätsname am eigenen Gerät (z. B. "Verbraucher Leistung")

    @property
    def sources(self) -> list[str]:
        return self.plus + self.minus

    def value(self, state_of) -> float | None:
        """state_of(entity_id) -> float | None"""
        if self.role == "rest":
            first = state_of(self.plus[0]) if self.plus else None
            if first is None:
                return None
        vals_p = [state_of(e) for e in self.plus]
        vals_m = [state_of(e) for e in self.minus]
        if self.role in ("summe", "verbraucher"):
            nums = [v for v in vals_p if v is not None]
            return round(sum(nums), 1) if nums else None
        total = sum(v or 0.0 for v in vals_p) - sum(v or 0.0 for v in vals_m)
        return max(round(total, 1), 0.0)

    def raw(self, state_of) -> float | None:
        """Rest ohne Untergrenze 0: negativ heißt, die Kinder messen mehr als der Zähler."""
        if self.role not in ("rest", "gruppe") or not self.plus or state_of(self.plus[0]) is None:
            return None
        return round(sum(state_of(e) or 0.0 for e in self.plus) - sum(state_of(e) or 0.0 for e in self.minus), 1)


class Netz:
    """Aufgelöstes Netz: Validierung, Vererbung, Adressen und Sensoren."""

    def __init__(self, data: dict, areas: dict | None = None, floors: dict | None = None,
                 self_use: dict[str, list[str]] | None = None):
        """areas: area_id -> {"name", "floor"}; floors: floor_id -> name (beides aus HA).
        self_use: Knoten -> ungemessene Eigenverbrauchs-Sensoren (Shellys), die dort Strom ziehen."""
        self.data = normalize(data)
        self.self_use_raw = self_use or {}
        self.areas = areas or {}
        self.floors = floors or {}
        self.errors: list[str] = []
        self.warnings: list[str] = []
        d = self.data
        self.settings = d["settings"]
        self.cabinets = {c["id"]: c for c in d["cabinets"]}
        self.modules = {m["id"]: m for m in d["modules"]}
        self.nodes = {n["id"]: n for n in d["nodes"]}
        self.children: dict[str | None, list[str]] = {}
        for n in d["nodes"]:
            self.children.setdefault(n["parent"], []).append(n["id"])
        self._validate()
        if not self.errors:
            self._apply_mounts()
        if not self.errors:
            self.addresses = {nid: self._address(nid) for nid in self.nodes}
            dup = {}
            for nid, a in self.addresses.items():
                dup.setdefault(a, []).append(nid)
            for a, ids in dup.items():
                if len(ids) > 1:
                    self.errors.append(f"Adresse {a} doppelt: {', '.join(ids)}")
        else:
            self.addresses = {}

    # ── Validierung ──────────────────────────────────────────────────────────
    def _validate(self) -> None:
        err = self.errors.append
        d = self.data
        if len(self.cabinets) != len(d["cabinets"]):
            err("Kasten-IDs doppelt")
        codes = [c.get("code") for c in d["cabinets"]]
        for c in d["cabinets"]:
            if not c.get("code") or not CODE_RE.match(c["code"]):
                err(f"Kasten {c['id']}: Kürzel fehlt oder enthält Sonderzeichen")
            elif codes.count(c["code"]) > 1:
                err(f"Kasten-Kürzel {c['code']} doppelt")
            if c["feed"] is not None and c["feed"] not in self.nodes:
                err(f"Kasten {c['code']}: speisender Knoten {c['feed']} fehlt")
        if len(self.modules) != len(d["modules"]):
            err("Modul-IDs doppelt")
        occupied: dict[tuple, str] = {}
        for m in d["modules"]:
            if m["cabinet"] not in self.cabinets:
                err(f"Modul {m['id']}: Kasten {m['cabinet']} fehlt")
                continue
            if m["type"] not in MODULE_TYPES:
                err(f"Modul {m['id']}: Typ {m['type']} unbekannt")
            if m["curve"] not in (None, *CURVES):
                err(f"Modul {m['label'] or m['id']}: Charakteristik {m['curve']} unbekannt")
            if m["rcd"] is not None and m["rcd"] not in self.modules:
                err(f"Modul {m['label'] or m['id']}: FI {m['rcd']} fehlt")
            if m["mount"] not in (None, "top", "bottom"):
                err(f"Modul {m['label'] or m['id']}: Anbauort {m['mount']} unbekannt")
            for e in m["meters"] or []:
                if e and not ENTITY_RE.match(e):
                    err(f"Modul {m['label'] or m['id']}: Zähler {e} ist keine entity_id")
            if m["row"] is not None and m["slot"] is not None:
                cab = self.cabinets[m["cabinet"]]
                for i in range(int(m["width"] or 1)):
                    # Anbaugeräte belegen die Zone über bzw. unter der Reihe, nicht die Hutschiene
                    key = (m["cabinet"], m["row"], m["mount"], m["slot"] + i)
                    if m["slot"] + i >= cab["width"] or m["row"] >= cab["rows"]:
                        err(f"Modul {m['label'] or m['id']} ragt aus Kasten {cab['code']}")
                        break
                    if key in occupied:
                        err(f"Modul {m['label'] or m['id']} überlappt {occupied[key]}")
                        break
                    occupied[key] = m["label"] or m["id"]
            labels = [x["label"] for x in d["modules"] if x["cabinet"] == m["cabinet"] and x["label"]]
            if m["label"] and labels.count(m["label"]) > 1:
                err(f"Bezeichnung {m['label']} im Kasten {self.cabinets[m['cabinet']]['code']} doppelt")
        if len(self.nodes) != len(d["nodes"]):
            err("Knoten-IDs doppelt")
        meters: dict[str, str] = {}
        for p, g in d["grid"]["phases"].items():
            if p not in PHASES:
                err(f"Netz: Phase {p} unbekannt")
            if g.get("meter"):
                meters[g["meter"]] = f"Netz {p}"
        for n in d["nodes"]:
            nid = n["id"]
            if not ID_RE.match(nid) or nid == GRID:
                err(f"Knoten-ID {nid!r} ungültig")
            if n["kind"] not in NODE_KINDS:
                err(f"{nid}: Art {n['kind']} unbekannt")
            if n["parent"] not in (None, GRID) and n["parent"] not in self.nodes:
                err(f"{nid}: Elternknoten {n['parent']} fehlt")
            if n["phase"] not in (None, *PHASES, NEUTRAL):
                err(f"{nid}: Phase {n['phase']} unbekannt")
            if n["module"] is not None and n["module"] not in self.modules:
                err(f"{nid}: Modul {n['module']} fehlt")
            for f in ("meter", "switch"):
                if n[f] and not ENTITY_RE.match(n[f]):
                    err(f"{nid}: {f} {n[f]} ist keine entity_id")
            if n["meter"]:
                if n["meter"] in meters:
                    err(f"Zähler {n['meter']} doppelt: {meters[n['meter']]} und {nid}")
                meters[n["meter"]] = nid
            if n["limit"] is not None and (not isinstance(n["limit"], (int, float)) or n["limit"] <= 0):
                err(f"{nid}: Leistungsgrenze {n['limit']!r} ungültig")
            if n["feed_in"] and self.children.get(nid):
                err(f"{nid}: Einspeisung darf keine Kinder haben")
            if n["parent"] is None and not n["module"]:
                self.warnings.append(f"{nid} ({n['name'] or n['meter'] or 'ohne Namen'}) hängt nirgends – im Fluss unter »Nicht verbunden«")
            if n["area"] is not None and n["area"] not in self.areas and n["area"] not in d["pots"]:
                self.warnings.append(f"{nid}: Area {n['area']} unbekannt")
        # Zyklen
        for nid in self.nodes:
            seen, k = set(), nid
            while k not in (None, GRID):
                if k in seen:
                    err(f"Zyklus bei {nid}")
                    break
                seen.add(k)
                k = self.nodes[k]["parent"] if k in self.nodes else None
        # Kanäle eines Moduls eindeutig
        chans: dict[tuple, str] = {}
        for n in d["nodes"]:
            if n["module"]:
                key = (n["module"], n["channel"])
                if key in chans:
                    err(f"Modul {n['module']}: Kanal {n['channel']} doppelt ({chans[key]}, {n['id']})")
                chans[key] = n["id"]

    # ── Anbaugeräte ──────────────────────────────────────────────────────────
    def mount_targets(self, m: dict) -> list[tuple[int, str | None, str | None]]:
        """(Kanalindex, Zähler, Zielknoten) eines Anbaugeräts: Kanal i liegt über der TE
        slot + i·Breite/Kanäle; Ziel ist der Kanal des Hutschienengeräts darunter."""
        meters = m.get("meters") or []
        if m.get("mount") is None or m.get("row") is None or m.get("slot") is None or not meters:
            return []
        width = int(m.get("width") or 1)
        out = []
        for i, ent in enumerate(meters):
            te = m["slot"] + (i * width) // len(meters)
            target = None
            for x in self.data["modules"]:
                if (x["cabinet"] == m["cabinet"] and x["mount"] is None and x["row"] == m["row"]
                        and x["slot"] is not None and x["slot"] <= te < x["slot"] + int(x["width"] or 1)):
                    chans = sorted((n for n in self.nodes.values() if n["module"] == x["id"]), key=lambda n: n["channel"] or 0)
                    xw = int(x["width"] or 1)
                    # je Pol 1 TE (z. B. 3+N auf 4 TE: N ohne Kanal); mehr Kanäle als TE: anteilig
                    k = te - x["slot"] if xw >= len(chans) else (te - x["slot"]) * len(chans) // xw
                    if chans and k < len(chans):
                        target = chans[k]["id"]
                    break
            out.append((i, ent, target))
        return out

    def _apply_mounts(self) -> None:
        """Zähler von Anbaugeräten auf die Kanäle darunter legen (nur hier, nicht in den Daten)."""
        used = {n["meter"] for n in self.nodes.values() if n["meter"]}
        used |= {g.get("meter") for g in self.data["grid"]["phases"].values() if g.get("meter")}
        for m in self.data["modules"]:
            name = m["label"] or m["id"]
            for i, ent, target in self.mount_targets(m):
                if not ent:
                    continue
                if target is None:
                    self.warnings.append(f"Anbaugerät {name}, Kanal {i + 1}: kein Gerät darunter")
                    continue
                node = self.nodes[target]
                if node["meter"]:
                    if node["meter"] != ent:
                        self.warnings.append(f"Anbaugerät {name}, Kanal {i + 1}: {target} hat schon einen eigenen Zähler")
                    continue
                if ent in used:
                    self.errors.append(f"Zähler {ent} von Anbaugerät {name} ist schon anderswo zugeordnet")
                    continue
                used.add(ent)
                self.nodes[target] = {**node, "meter": ent, "meter_from": m["id"]}

    # ── Vererbung ────────────────────────────────────────────────────────────
    def ancestors(self, nid: str):
        k = self.nodes[nid]["parent"]
        while k not in (None, GRID):
            yield k
            k = self.nodes[k]["parent"]

    def inherit(self, nid: str, f: str):
        if self.nodes[nid][f] is not None:
            return self.nodes[nid][f]
        for a in self.ancestors(nid):
            if self.nodes[a][f] is not None:
                return self.nodes[a][f]
        return None

    def phase(self, nid: str) -> str | None:
        return self.inherit(nid, "phase")

    def area(self, nid: str) -> str | None:
        return self.inherit(nid, "area")

    def floor(self, area: str | None) -> str | None:
        if area is None:
            return None
        if area in self.data["pots"]:
            return self.data["pots"][area].get("floor")
        return self.areas.get(area, {}).get("floor")

    def area_name(self, area: str) -> str:
        if area in self.data["pots"]:
            return self.data["pots"][area].get("name") or area
        return self.areas.get(area, {}).get("name") or area

    def cabinet_of(self, nid: str) -> str | None:
        """Kasten des Knotens oder seines nächsten Vorfahren mit Modul."""
        for k in (nid, *self.ancestors(nid)):
            m = self.nodes[k]["module"]
            if m:
                return self.modules[m]["cabinet"]
        return None

    def display_name(self, nid: str) -> str:
        n = self.nodes[nid]
        return n["name"] or (n["meter"] or nid).split(".")[-1].removesuffix("_leistung").replace("_", " ")

    # ── Adressen ─────────────────────────────────────────────────────────────
    def _address(self, nid: str) -> str:
        n = self.nodes[nid]
        if n["module"]:
            m = self.modules[n["module"]]
            cab = self.cabinets[m["cabinet"]]
            base = f"{cab['code']}-{m['label'] or m['id']}"
            siblings = [x for x in self.data["nodes"] if x["module"] == m["id"]]
            if len(siblings) > 1 or (m["type"] == "relay" and (m["poles"] or 1) > 1):
                if m["type"] in ("breaker", "rcbo", "rcd", "meter") and n["phase"]:
                    return f"{base}.{PHASE_LABEL[n['phase']]}"
                return f"{base}.{n['channel'] or 1}"
            return base
        seg = n["label"] or f"{KIND_LETTER.get(n['kind'], 'A')}{n['seq']}"
        if n["parent"] in (None, GRID):
            return seg
        return f"{self._address(n['parent'])}.{seg}"

    # ── Bilanz ───────────────────────────────────────────────────────────────
    def nearest_metered(self, nids) -> list[str]:
        out = []
        for c in nids:
            n = self.nodes[c]
            if n["meter"]:
                out.append(c)
            else:
                out.extend(self.nearest_metered(self.children.get(c, [])))
        return out

    def grid_children(self, phase: str) -> list[str]:
        roots = [r for r in self.children.get(GRID, []) if self.phase(r) == phase]
        return self.nearest_metered(roots)

    def _rest_coef(self, meter: str, kids: list[str], extras: list[str] = ()) -> dict:
        coef = {meter: 1}
        for c in kids:
            e = self.nodes[c]["meter"]
            coef[e] = coef.get(e, 0) + (1 if self.nodes[c]["feed_in"] else -1)
        for e in extras:
            coef[e] = coef.get(e, 0) - 1
        return coef

    def self_use(self) -> dict[str, list[str]]:
        """Gemessene Einheit (Knoten oder Netz-Phase) -> Eigenverbrauchs-Sensoren, die in ihrem Sonstiges stecken."""
        if not self.settings.get("self_use", True):
            return {}
        grid = self.data["grid"]["phases"]
        meters = {m for n in self.nodes.values() for m in [n["meter"]] if m}
        out: dict[str, list[str]] = {}
        for nid, ents in self.self_use_raw.items():
            if nid not in self.nodes:
                continue
            owner = next((k for k in (nid, *self.ancestors(nid)) if self.nodes[k]["meter"] and not self.nodes[k]["feed_in"]), None)
            if owner is None:
                g = grid.get(self.phase(nid)) or {}
                owner = g.get("id") if g.get("meter") else None
            if owner:
                # ein Sensor, der zugleich Zähler im Baum ist, zählt dort schon
                out.setdefault(owner, []).extend(e for e in ents if e not in meters)
        return {k: sorted(set(v)) for k, v in out.items() if v}

    @staticmethod
    def _sum_coef(coefs: list[dict], what: str) -> tuple[list, list]:
        total: dict[str, int] = {}
        for c in coefs:
            for e, v in c.items():
                total[e] = total.get(e, 0) + v
        bad = {e: v for e, v in total.items() if v not in (-1, 0, 1)}
        if bad:
            raise ModelError(f"{what}: {', '.join(f'{e} {v:+d}-fach' for e, v in bad.items())} – Baum prüfen")
        return [e for e, v in total.items() if v == 1], [e for e, v in total.items() if v == -1]

    def metered_units(self) -> list[dict]:
        """Alle gemessenen Einheiten inkl. Netzphasen: {id, name, meter, kids, extras, area, phase, node}.
        extras = Eigenverbrauch ungemessener Shellys, der sonst im Sonstiges der Einheit steckt."""
        units = []
        extras = self.self_use()
        grid = self.data["grid"]
        for p in PHASES:
            g = grid["phases"].get(p) or {}
            if g.get("meter"):
                units.append({"id": g["id"], "name": g.get("name") or f"Phase {p}", "meter": g["meter"],
                              "kids": self.grid_children(p), "extras": extras.get(g["id"], []),
                              "area": grid.get("pot"), "phase": p, "node": None})
        for nid, n in self.nodes.items():
            if n["meter"] and not n["feed_in"]:
                units.append({"id": nid, "name": self.display_name(nid), "meter": n["meter"],
                              "kids": self.nearest_metered(self.children.get(nid, [])), "extras": extras.get(nid, []),
                              "area": self.area(nid), "phase": self.phase(nid), "node": nid})
        return units

    def sensors(self) -> list[SensorDef]:
        if self.errors:
            raise ModelError("; ".join(self.errors))
        np = self.settings.get("name_prefix") or ""
        out: list[SensorDef] = []
        units = self.metered_units()

        def meta(u, **extra):
            nid = u["node"]
            return {"adresse": self.addresses.get(nid) if nid else f"{self.data['grid'].get('name')} {PHASE_LABEL.get(u['phase'], '')}".strip(),
                    "knoten": nid, "area": u["area"], "stockwerk": self.floor(u["area"]), "phase": u["phase"],
                    "kasten": (self.cabinets[self.cabinet_of(nid)]["code"] if nid and self.cabinet_of(nid) else None),
                    **extra}

        for u in units:
            if not u["kids"] and not u["extras"]:
                continue
            consumers = [self.nodes[c]["meter"] for c in u["kids"] if not self.nodes[c]["feed_in"]] + u["extras"]
            dev = None
            if u["node"]:
                dev = {"kind": "knoten", "key": u["node"], "name": u["name"], "meter": u["meter"],
                       "area": u["area"] if u["area"] in self.areas else None}
            out.append(SensorDef(f"{u['id']}_verbraucher_leistung", f"{np}{u['name']} Verbraucher Leistung",
                                 "verbraucher", consumers, node=u["node"], attrs=meta(u, entity_id=consumers),
                                 device=dev, short="Verbraucher Leistung"))
            plus, minus = self._sum_coef([self._rest_coef(u["meter"], u["kids"], u["extras"])], u["name"])
            sid = (self.nodes[u["node"]]["sonstiges_id"] if u["node"] else None) or f"{u['id']}_sonstiges_leistung"
            out.append(SensorDef(sid, f"{np}{u['name']} Sonstiges Leistung", "rest", plus, minus,
                                 node=u["node"], attrs=meta(u, steckdose=u["meter"], eigenverbrauch=u["extras"] or None),
                                 device=dev, short="Sonstiges Leistung"))

        # Ungemessene Knoten mit gemessenen Nachfahren: Summe (für Fluss und Sankey)
        for nid, n in self.nodes.items():
            if n["meter"] or n["feed_in"]:
                continue
            kids = [self.nodes[c]["meter"] for c in self.nearest_metered(self.children.get(nid, []))
                    if not self.nodes[c]["feed_in"]]
            if kids:
                u = {"node": nid, "area": self.area(nid), "phase": self.phase(nid)}
                out.append(SensorDef(f"{nid}_summe_leistung", f"{np}{self.display_name(nid)} Summe Leistung",
                                     "summe", kids, node=nid, attrs=meta(u, zaehler=kids)))

        # Kasten je Phase: Summe der obersten gemessenen Abgänge des Kastens
        for cid, cab in self.cabinets.items():
            for p in PHASES:
                tops = [nid for nid, n in self.nodes.items()
                        if n["module"] and self.modules[n["module"]]["cabinet"] == cid and self.phase(nid) == p
                        and not any(self.nodes[a]["module"] and self.modules[self.nodes[a]["module"]]["cabinet"] == cid
                                    for a in self.ancestors(nid))]
                kids = [self.nodes[c]["meter"] for c in self.nearest_metered(tops) if not self.nodes[c]["feed_in"]]
                if kids:
                    out.append(SensorDef(f"{cid}_phase_{p.lower()}_summe_leistung",
                                         f"{np}{cab['name']} Phase {p} Summe Leistung", "summe", kids,
                                         attrs={"kasten": cab["code"], "phase": p, "gruppe": "kasten", "zaehler": kids}))

        # Gruppen
        groups: dict[tuple, list] = {}
        for u in units:
            for art, key in (("raum", u["area"]), ("stockwerk", self.floor(u["area"])),
                             ("phase", u["phase"] if u["phase"] in PHASES else None)):
                if key is not None:
                    groups.setdefault((art, key), []).append(u)
        order = {"raum": 0, "stockwerk": 1, "phase": 2}
        for (art, key), us in sorted(groups.items(), key=lambda kv: (order[kv[0][0]], kv[0][1])):
            if art == "raum":
                oid, name = f"{key}_leistung", self.area_name(key)
                extra = {"raum": key, "stockwerk": self.floor(key)}
            elif art == "stockwerk":
                oid, name = f"stockwerk_{key}_leistung", f"Stockwerk {self.floors.get(key, key)}"
                extra = {"stockwerk": key}
            else:
                oid, name = f"phase_{key.lower()}_leistung", f"Phase {key}"
                extra = {"phase": key}
            plus, minus = self._sum_coef([self._rest_coef(u["meter"], u["kids"]) for u in us], name)
            topf = ({"kind": "topf", "key": key, "name": name, "area": key if key in self.areas else None}
                    if art == "raum" else None)
            out.append(SensorDef(oid, f"{np}{name} Leistung", "gruppe", plus, minus,
                                 attrs={"gruppe": art, **extra, "plus": plus, "minus": minus},
                                 device=topf, short="Leistung" if topf else None))
            if art == "raum":
                # Raum-Summe oben ohne extras (der Eigenverbrauch gehört zum Raum), Sonstiges ohne ihn
                with_kids = [u for u in us if u["kids"] or u["extras"]]
                if with_kids:
                    plus, minus = self._sum_coef([self._rest_coef(u["meter"], u["kids"], u["extras"]) for u in with_kids], name)
                    out.append(SensorDef(f"{key}_sonstiges_leistung", f"{np}{name} Sonstiges Leistung", "gruppe",
                                         plus, minus, attrs={"gruppe": "raum_sonstiges", **extra},
                                         device=topf, short="Sonstiges Leistung"))
        keys = [s.key for s in out]
        dup = sorted({k for k in keys if keys.count(k) > 1})
        if dup:
            raise ModelError(f"Erzeugte Sensoren kollidieren: {', '.join(dup)}")
        return out

    # ── Leistungsgrenzen ─────────────────────────────────────────────────────
    def node_sources(self, nid: str) -> list[str]:
        """Zähler, deren Summe die Leistung des Knotens ergibt: eigener oder die nächsten darunter."""
        n = self.nodes[nid]
        if n["meter"]:
            return [n["meter"]]
        return [self.nodes[c]["meter"] for c in self.nearest_metered(self.children.get(nid, []))
                if not self.nodes[c]["feed_in"]]

    def limits(self) -> dict[str, dict]:
        """knoten -> {limit (W), quelle: "knoten"|"sicherung", rating, entities}."""
        pct = self.settings["alerts"].get("breaker_pct") or 100
        out = {}
        for nid, n in self.nodes.items():
            if n["feed_in"]:
                continue
            m = self.modules.get(n["module"]) if n["module"] else None
            if n["limit"]:
                lim, src, rating = float(n["limit"]), "knoten", None
            elif m and m["type"] in ("breaker", "rcbo") and m["rating"] and self.phase(nid) in PHASES:
                try:
                    rating = float(m["rating"])
                except (TypeError, ValueError):
                    continue
                lim, src = rating * VOLT * pct / 100, "sicherung"
            else:
                continue
            ents = self.node_sources(nid)
            if ents:
                out[nid] = {"limit": round(lim), "quelle": src, "rating": rating, "entities": ents}
        return out

    def summary(self) -> dict:
        """Abgeleitete Werte für das Panel."""
        return {"addresses": self.addresses, "errors": self.errors, "warnings": self.warnings}
