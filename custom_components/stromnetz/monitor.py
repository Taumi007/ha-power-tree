"""Benachrichtigungen: Überlast an Sicherungen und Knoten mit Leistungsgrenze, negatives Sonstiges.

Je Fall eine dauerhafte HA-Benachrichtigung (verschwindet von selbst, wenn der Fall vorbei ist),
optional zusätzlich ein notify-Dienst, und immer ein Ereignis »stromnetz_alarm« für eigene
Automationen:

    event_type: stromnetz_alarm
    data: {art: ueberlast|negativ|zaehler|ausgeloest, aktiv: true|false, knoten, name, adresse, wert, grenze}

Zählerprüfung (art »zaehler«, zusätzlich »fehler«: offline|null, »zaehler«: entity_id): ein Zähler ist
länger als die Wartezeit nicht erreichbar, oder er zeigt 0 W, während die Zähler darunter messen.
Sicherung ausgelöst (art »ausgeloest«): alle Geräte draußen im Stromkreis hinter einer Sicherung
(mindestens zwei) sind gleichzeitig offline. Zähler darunter erscheinen dann nicht noch einzeln.
Alle offenen Fälle stehen in einer gemeinsamen Benachrichtigung und im Sensor »Zählerprüfung«.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from functools import partial

from homeassistant.components import persistent_notification as pn
from homeassistant.core import CALLBACK_TYPE, Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_call_later, async_track_state_change_event
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .model import Netz

_LOGGER = logging.getLogger(__name__)
EVENT = "stromnetz_alarm"
# Ende der Überlast erst unter 90 % der Grenze, damit es um die Grenze herum nicht flattert
HYSTERESIS = 0.9


@dataclass
class Watch:
    key: str
    art: str                      # ueberlast | negativ
    node: str | None
    name: str
    address: str
    limit: float
    entities: list[str]           # ueberlast: Summe dieser Zähler; negativ: leer, Wert meldet der Sensor
    active: bool = False
    value: float = 0.0
    timer: CALLBACK_TYPE | None = field(default=None, repr=False)


@dataclass
class Health:
    meter: str
    node: str | None              # None = Netzphase
    name: str
    address: str
    kids: list[str]               # Zähler direkt darunter (ohne Einspeisung)
    group: list[str] = field(default_factory=list)   # Sicherung: Entitäten der Geräte dahinter
    above: set[str] = field(default_factory=set)     # Knoten darüber (Meldungen unter ausgelöster Sicherung bündeln)
    fault: str | None = None      # offline | null | ausgeloest (bestätigt)
    since: str | None = None
    below: float = 0.0
    pending: str | None = None
    timer: CALLBACK_TYPE | None = field(default=None, repr=False)


OFFLINE = ("unavailable", "unknown")
FAULT_TEXT = {"offline": "nicht erreichbar", "null": "zeigt 0 W, darunter wird gemessen",
              "ausgeloest": "vermutlich ausgelöst, alle Geräte dahinter sind offline"}


class Monitor:
    def __init__(self, hass: HomeAssistant, netz: Netz, rest_keys: dict[str, str | None]) -> None:
        """rest_keys: Sensor-Schlüssel -> Knoten der Sonstiges-Sensoren (für negative Werte)."""
        self.hass = hass
        cfg = netz.settings["alerts"]
        self.delay = max(0.0, float(cfg.get("delay") or 0))
        self.notify = (cfg.get("notify") or "").strip().removeprefix("notify.")
        self.watches: list[Watch] = []
        if cfg.get("enabled"):
            for nid, lim in netz.limits().items():
                self.watches.append(Watch(f"ueberlast_{nid}", "ueberlast", nid, netz.display_name(nid),
                                          netz.addresses.get(nid, ""), lim["limit"], lim["entities"]))
        if cfg.get("negative"):
            for key, nid in rest_keys.items():
                name = netz.display_name(nid) if nid else key.removesuffix("_sonstiges_leistung").replace("_", " ")
                self.watches.append(Watch(f"negativ_{key}", "negativ", nid, name,
                                          netz.addresses.get(nid, "") if nid else "", float(cfg.get("tolerance") or 0), []))
        self.by_key = {w.key: w for w in self.watches}
        self.by_entity: dict[str, list[Watch]] = {}
        for w in self.watches:
            for e in w.entities:
                self.by_entity.setdefault(e, []).append(w)
        self._unsub: CALLBACK_TYPE | None = None

        self.tolerance = float(cfg.get("tolerance") or 0)
        try:
            self.health_delay = max(0.0, float(cfg.get("health_delay", 15))) * 60
        except (TypeError, ValueError):
            self.health_delay = 900.0
        self.health: list[Health] = []
        if cfg.get("health", True):
            self.health = self._health_watches(netz)
        self.health_by_entity: dict[str, list[Health]] = {}
        for hw in self.health:
            for e in (hw.meter, *hw.kids, *hw.group):
                if e:
                    self.health_by_entity.setdefault(e, []).append(hw)
        self.health_listeners: list[CALLBACK_TYPE] = []
        self._notified: set[str] = set()

    @staticmethod
    def _health_watches(netz: Netz) -> list[Health]:
        out = []
        meters = lambda ids: [netz.nodes[c]["meter"] for c in ids if not netz.nodes[c]["feed_in"]]
        grid = netz.data["grid"]
        for p, g in grid["phases"].items():
            if g.get("meter"):
                out.append(Health(g["meter"], None, g.get("name") or f"Phase {p}", f"Netzanschluss {p}",
                                  meters(netz.grid_children(p))))
        seen = {h.meter for h in out}
        for nid, n in netz.nodes.items():
            if n["meter"] and n["meter"] not in seen:
                seen.add(n["meter"])
                out.append(Health(n["meter"], nid, netz.display_name(nid), netz.addresses.get(nid, ""),
                                  [] if n["feed_in"] else meters(netz.nearest_metered(netz.children.get(nid, []))),
                                  above=set(netz.ancestors(nid))))
        out.extend(Monitor._breaker_watches(netz))
        return out

    @staticmethod
    def _breaker_watches(netz: Netz) -> list[Health]:
        """Sicherung ausgelöst: alle Geräte hinter einer Sicherung sind gleichzeitig offline.

        Gezählt werden nur Geräte draußen im Stromkreis (Knoten ohne Hutschienen-Modul): Sie hängen
        sicher an dieser Sicherung. Mindestens zwei verschiedene Geräte, sonst ist es eher ein
        einzelnes WLAN-Problem."""
        out = []
        for nid, n in netz.nodes.items():
            m = netz.modules.get(n["module"]) if n["module"] else None
            if not (n["kind"] == "breaker" or (m and m["type"] in ("breaker", "rcbo"))):
                continue
            ents, stack = [], list(netz.children.get(nid, []))
            while stack:
                c = stack.pop()
                cn = netz.nodes[c]
                if not cn["module"] and not cn["feed_in"]:
                    ents += [e for e in (cn["meter"], cn["switch"]) if e]
                stack.extend(netz.children.get(c, []))
            if ents:
                out.append(Health("", nid, netz.display_name(nid), netz.addresses.get(nid, ""), [],
                                  group=sorted(set(ents)), above=set(netz.ancestors(nid))))
        return out

    def _devices(self, entities: list[str]) -> int:
        reg = er.async_get(self.hass)
        return len({(reg.async_get(e).device_id if reg.async_get(e) else None) or e for e in entities})

    def _visible(self) -> list[Health]:
        """Offene Fälle; was unter einer ausgelösten Sicherung liegt, steckt in deren Meldung."""
        tripped = {h.node for h in self.health if h.fault == "ausgeloest"}
        return [h for h in self.health if h.fault and not (h.above & tripped)]

    def problems(self) -> list[dict]:
        return [{"zaehler": h.meter or None, "knoten": h.node, "name": h.name, "adresse": h.address, "fehler": h.fault,
                 "text": FAULT_TEXT[h.fault], "seit": h.since,
                 **({"darunter": round(h.below)} if h.fault == "null" else {}),
                 **({"geraete": len(h.group)} if h.fault == "ausgeloest" else {})}
                for h in self._visible()]

    @callback
    def start(self) -> None:
        tracked = set(self.by_entity) | set(self.health_by_entity)
        if not tracked:
            return
        self._unsub = async_track_state_change_event(self.hass, list(tracked), self._changed)
        for w in self.watches:
            self._check(w)
        for hw in self.health:
            self._check_health(hw)

    @callback
    def stop(self) -> None:
        if self._unsub:
            self._unsub()
            self._unsub = None
        for hw in self.health:
            if hw.timer:
                hw.timer()
                hw.timer = None
        if self._notified:
            pn.async_dismiss(self.hass, f"{DOMAIN}_zaehler")
            self._notified = set()
        for w in self.watches:
            if w.timer:
                w.timer()
                w.timer = None
            if w.active:
                # nach dem Neuladen neu prüfen, sonst bliebe eine erledigte Meldung stehen
                pn.async_dismiss(self.hass, f"{DOMAIN}_{w.key}")
                w.active = False

    @callback
    def report_deficit(self, sensor_key: str, deficit: float | None) -> None:
        """Vom Sonstiges-Sensor: Fehlbetrag in W (None = keiner)."""
        w = self.by_key.get(f"negativ_{sensor_key}")
        if w is None:
            return
        w.value = float(deficit or 0)
        self._check(w)

    def _num(self, entity_id: str) -> float | None:
        st = self.hass.states.get(entity_id)
        try:
            return float(st.state) if st else None
        except (TypeError, ValueError):
            return None

    def _value(self, w: Watch) -> float | None:
        if w.art == "negativ":
            return w.value
        vals = [v for v in (self._num(e) for e in w.entities) if v is not None]
        return sum(vals) if vals else None

    @callback
    def _changed(self, event: Event[EventStateChangedData]) -> None:
        for w in self.by_entity.get(event.data["entity_id"], []):
            self._check(w)
        for hw in self.health_by_entity.get(event.data["entity_id"], []):
            self._check_health(hw)

    # ── Zählerprüfung ──────────────────────────────────────────────────────
    def _offline(self, entity_id: str) -> bool:
        st = self.hass.states.get(entity_id)
        return st is None or st.state in OFFLINE

    def _diagnose(self, hw: Health) -> str | None:
        if hw.group:
            if all(self._offline(e) for e in hw.group) and self._devices(hw.group) >= 2:
                return "ausgeloest"
            return None
        st = self.hass.states.get(hw.meter)
        if st is None or st.state in OFFLINE:
            return "offline"
        v = self._num(hw.meter)
        if v is None:
            return "offline"
        hw.below = sum(x for x in (self._num(k) for k in hw.kids) if x is not None)
        if abs(v) < 1 and hw.below > max(self.tolerance, 5):
            return "null"
        return None

    @callback
    def _check_health(self, hw: Health) -> None:
        fault = self._diagnose(hw)
        if fault == hw.fault:
            if hw.timer:
                hw.timer()
                hw.timer = None
                hw.pending = None
            return
        if fault is None:
            self._set_fault(hw, None)
            return
        if hw.pending == fault and hw.timer:
            return
        if hw.timer:
            hw.timer()
        hw.pending = fault
        if self.health_delay:
            hw.timer = async_call_later(self.hass, self.health_delay, partial(self._confirm_health, hw))
        else:
            self._confirm_health(hw)

    @callback
    def _confirm_health(self, hw: Health, _now=None) -> None:
        hw.timer = None
        fault, hw.pending = self._diagnose(hw), None
        if fault and fault != hw.fault:
            self._set_fault(hw, fault)

    @callback
    def _set_fault(self, hw: Health, fault: str | None) -> None:
        was = hw.fault
        hw.fault = fault
        hw.since = dt_util.now().isoformat(timespec="minutes") if fault else None
        if was and was != fault:
            self._health_event(hw, was, False)
        if fault:
            self._health_event(hw, fault, True)
        self._health_notification()
        for cb in self.health_listeners:
            cb()

    @callback
    def _health_event(self, hw: Health, fault: str, active: bool) -> None:
        v = self._num(hw.meter) if hw.meter else None
        self.hass.bus.async_fire(EVENT, {"art": "ausgeloest" if fault == "ausgeloest" else "zaehler", "fehler": fault,
                                         "aktiv": active, "knoten": hw.node, "zaehler": hw.meter or None, "name": hw.name, "adresse": hw.address,
                                         "wert": round(v, 1) if v is not None else None,
                                         "grenze": round(hw.below, 1) if fault == "null" else None})

    @callback
    def _health_notification(self) -> None:
        bad = self._visible()
        nid = f"{DOMAIN}_zaehler"
        if not bad:
            if self._notified:
                pn.async_dismiss(self.hass, nid)
            self._notified = set()
            return
        lines = [f"- **{f'{h.address} {h.name}'.strip()}**{f' ({h.meter})' if h.meter else ''}: {FAULT_TEXT[h.fault]}"
                 + (f" ({h.below:.0f} W)" if h.fault == "null" else "") for h in bad]
        trips = sum(1 for h in bad if h.fault == "ausgeloest")
        title = (f"Sicherung ausgelöst? {', '.join(h.address or h.name for h in bad if h.fault == 'ausgeloest')}"
                 if trips else f"Zählerprüfung: {len(bad)} Zähler auffällig")
        pn.async_create(self.hass, "\n".join(lines), title=title, notification_id=nid)
        keys = {f"{h.meter or h.node}:{h.fault}" for h in bad}
        new = keys - self._notified
        self._notified = keys
        if new and self.notify and self.hass.services.has_service("notify", self.notify):
            fresh = [h for h in bad if f"{h.meter or h.node}:{h.fault}" in new]
            msg = "; ".join(f"{f'{h.address} {h.name}'.strip()}: {FAULT_TEXT[h.fault]}" for h in fresh)
            self.hass.async_create_task(self.hass.services.async_call(
                "notify", self.notify, {"title": "Stromnetz Zählerprüfung", "message": msg}))

    @callback
    def _check(self, w: Watch) -> None:
        v = self._value(w)
        if v is None:
            return
        over = v > w.limit
        if w.active:
            if v < w.limit * (HYSTERESIS if w.art == "ueberlast" else 1):
                self._clear(w, v)
            return
        if over and not w.timer:
            if self.delay:
                w.timer = async_call_later(self.hass, self.delay, partial(self._confirm, w))
            else:
                self._raise(w, v)
        elif not over and w.timer:
            w.timer()
            w.timer = None

    @callback
    def _confirm(self, w: Watch, _now=None) -> None:
        w.timer = None
        v = self._value(w)
        if v is not None and v > w.limit:
            self._raise(w, v)

    def _text(self, w: Watch, v: float) -> tuple[str, str]:
        where = f"{w.address} {w.name}".strip()
        if w.art == "ueberlast":
            return (f"Überlast: {w.name}",
                    f"**{where}** zieht {v:.0f} W, Grenze {w.limit:.0f} W ({v / w.limit:.0%}).")
        return (f"Sonstiges negativ: {w.name}",
                f"Bei **{where}** messen die Geräte darunter {v:.0f} W mehr als der Zähler. "
                "Ein Zähler hängt vermutlich am falschen Knoten oder misst doppelt.")

    @callback
    def _raise(self, w: Watch, v: float) -> None:
        w.active = True
        title, message = self._text(w, v)
        pn.async_create(self.hass, message, title=title, notification_id=f"{DOMAIN}_{w.key}")
        if self.notify:
            if self.hass.services.has_service("notify", self.notify):
                self.hass.async_create_task(self.hass.services.async_call(
                    "notify", self.notify, {"title": title, "message": message.replace("**", "")}))
            else:
                _LOGGER.warning("Stromnetz: Dienst notify.%s gibt es nicht", self.notify)
        self._event(w, v, True)

    @callback
    def _clear(self, w: Watch, v: float) -> None:
        w.active = False
        pn.async_dismiss(self.hass, f"{DOMAIN}_{w.key}")
        self._event(w, v, False)

    @callback
    def _event(self, w: Watch, v: float, active: bool) -> None:
        self.hass.bus.async_fire(EVENT, {"art": w.art, "aktiv": active, "knoten": w.node, "name": w.name,
                                         "adresse": w.address, "wert": round(v, 1), "grenze": w.limit})
