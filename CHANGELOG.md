# Changelog

## 0.3.0b1 – Durchgänge, Einklapp-Hinweis, Warnungen und Benachrichtigungen (Beta)
- Fluss: Knoten ohne Icons, mehr Platz für Text (zweizeilige Namen). Steckdose und Einspeisung stehen als Wort in der Unterzeile.
- Schalter nicht mehr in der Karte, sondern im Kontextmenü (mit Nachfrage). Ausgeschaltete Geräte sind abgeblendet.
- Eingeklappte Knoten zeigen am rechten Rand »+n«, ein Klick klappt aus; ausgeklappte haben »−« zum Einklappen.
- Durchgänge (FI, Zwischenzähler ohne eigenen Zähler, Nachzählersicherung) werden im Fluss ausgeblendet; umschaltbar und je Knoten einstellbar.
- Sonstiges < 0: Sensor bleibt bei 0 W und bekommt das Attribut `fehlbetrag`; rote Anzeige in Fluss, Bilanz (Prüfung) und Daten.
- Benachrichtigungen bei Überlast (Sicherung: Nennstrom × 230 V, oder eigene Leistungsgrenze je Knoten) und optional bei negativem Sonstiges; HA-Benachrichtigung, optional notify-Dienst, Ereignis `stromnetz_alarm`.
- Daten → Knoten: Sortierung nach Leistung oder Sonstiges, mit Wertespalten.
- WebSocket `stromnetz/patch_nodes` für einzelne Knoten.

## 0.2.0
- Siehe GitHub-Release v0.2.0.
