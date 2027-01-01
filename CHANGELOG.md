# Changelog

## Unveröffentlicht
- Übernahme aus »Stromnetz«: gelöschte Registry-Einträge werden nur noch angefasst, solange eine Übernahme offen ist (vorher bei jedem Start; der Zugriff auf gelöschte Geräte entfällt in HA 2027.9). Scheitert sie, wird sie beim nächsten Start wiederholt.
- Einrichtungsdialog nennt die Übernahme eines vorhandenen Stromnetz-Netzes statt »leeres Netz«.
- Tests für WebSocket-Befehle (Rechte, Fehlerfälle, Speichern mit/ohne Neuladen, YAML-Export), `normalize` und die Shelly-Kanal-Erkennung.

## 0.3.0
Erste stabile Version unter dem Namen PowerTree (Domain `powertree`). Enthält alles aus den Betas 0.3.0b1–b16: Eigenverbrauch der Shelly-Geräte, Zählerprüfung, Erkennung ausgelöster Sicherungen, Tab Analyse mit Stromlauf-Sankey, Verlauf in der Flussansicht, Lovelace-Karte `custom:powertree-card` und die Übernahme einer Stromnetz-Installation (siehe README »Umstieg«).

## 0.3.0b16 (Beta)
- Umstieg auch mit HA 2026.12 (geänderte Felder gelöschter Geräte); ein Fehler bei der Übernahme verhindert den Start von PowerTree nicht mehr.

## 0.3.0b15 (Beta)
- Umstieg: gelöschte Geräte anderer Integrationen mit fehlerhafter Kennung brachen die Übernahme ab; das Hauptgerät wird auch ohne gemerkte Eintrags-ID erkannt.

## 0.3.0b14 (Beta)
- **Umstieg über HACS:** HACS verlangt beim Domainwechsel, den alten Eintrag zu löschen. Mit dem Übergangsstand (Branch `stromnetz-uebergang`) bleibt dabei das Netz erhalten; PowerTree übernimmt es beim Hinzufügen und lässt HA die gelöschten Geräte und Sensoren mit gleicher ID, entity_id, Namen, Bereich und Labels wiederherstellen. Ablauf siehe README »Umstieg«.

## 0.3.0b13 (Beta) – Domain powertree
- **Umbenennung auch technisch:** Domain `powertree`, Ordner `custom_components/powertree`, Panel `/powertree`, WebSocket-Befehle `powertree/…`, Ereignis `powertree_alarm`, Speicher `.storage/powertree`, Zählerprüfung `sensor.powertree_zaehlerpruefung`.
- **Übernahme:** Beim Hinzufügen von PowerTree wird eine vorhandene Stromnetz-Installation übernommen (Netz, Einstellungen, Geräte, Sensoren mit Verlauf und Statistik), siehe README »Umstieg«.
- Graue Nebenschrift im Panel und in der Karte heller (das Grau des HA-Themes ist im Dark Mode zu dunkel).

## 0.3.0b12 (Beta)
- **Stromlauf-Sankey** im Tab Analyse: Energie des Zeitraums vom Netz durch die Sicherungskästen (in der Reihenfolge, in der sie hintereinander hängen) zu den Räumen bzw. Töpfen. Geräte sind je Kasten und Raum zusammengefasst, kleine Abgänge als »n kleinere«; Sonstiges und Fehlbeträge erscheinen beim Kasten des Zählers. Klick auf einen Kasten öffnet ihn im Schaltschrank.

## 0.3.0b11 (Beta)
- **Umbenennung in PowerTree:** Integration, Panel in der Seitenleiste, Eintrag, Dienst-Gerät, Zählerprüfung, Benachrichtigungen und Karte heißen jetzt PowerTree. Die Karte heißt `custom:powertree-card`, `custom:stromnetz-card` geht weiter. Domain, Entity-IDs, Ereignis und Panel-Adresse bleiben `stromnetz`, damit Automationen, Dashboards und Statistiken unverändert weiterlaufen.

## 0.3.0b10 (Beta)
- **Fix:** Mit Wartezeit (Standard) kamen weder Zählerprüfung noch Überlast-Meldung je an: Der Timer lief in einem Hintergrund-Thread, HA brach die Meldung ab. Jetzt laufen beide in der Event-Schleife, ein Test deckt die Wartezeit ab.

## 0.3.0b9 (Beta)
- Karte nur registrieren, wenn das Frontend geladen ist (Neuladen der Integration in Tests schlug fehl).

## 0.3.0b8 – Verlauf und Lovelace-Karte (Beta)
- **Verlauf im Fluss:** Knopf »Verlauf« öffnet eine Zeitleiste (letzte 7 Tage, 5-Minuten-Schritte, ±1 h, Abspielen). Fluss, Bilanz und Editor zeigen die Werte von damals aus dem Recorder; »Live« kehrt zurück.
- **Lovelace-Karte** `custom:stromnetz-card`: Leistung eines Knotens (oder des ganzen Hauses) und seiner Abgänge mit Balken, Sonstiges und Shelly-Eigenverbrauch, zum Durchklicken; zeigt Meldungen der Zählerprüfung. Wird von der Integration selbst geladen, mit Editor (Titel, Startknoten, Zeilen).

## 0.3.0b7 – Analyse (Beta)
- Neuer Tab **Analyse** aus den Stundenwerten der HA-Statistik (24 h, 7 oder 30 Tage):
  - Verbrauch und Kosten, aufs Jahr hochgerechnet; Grundlast des Hauses; Anteil Sonstiges.
  - **Räume:** Energie, Kosten, Mittel, Grundlast, Anteil Sonstiges.
  - **Stromfresser:** Geräte und Sonstiges nach Energie, Kosten je Jahr.
  - **Grundlast:** was auch nachts läuft (Median der Tiefstwerte 0–5 Uhr) und was es im Jahr kostet.
  - **Wo ein Zwischenstecker am meisten bringt:** größtes Sonstiges mit den ungemessenen Abgängen darunter.
  - **Auslastung der Sicherungen:** Spitze im Zeitraum gegen Nennstrom × 230 V.
  - **Phasen:** Energie, Mittel, Spitze, Schieflast.
- Strompreis unter Daten → Einstellungen (Standard 0,30 €/kWh).
- WebSocket `stromnetz/analyse` (`days`: 1–31).

## 0.3.0b6 – Sicherung ausgelöst (Beta)
- Sind alle Geräte draußen im Stromkreis hinter einer Sicherung (mindestens zwei) gleichzeitig offline, meldet die Zählerprüfung »Sicherung vermutlich ausgelöst«. Die Zähler darunter erscheinen dann nicht noch einzeln.
- Ereignis `stromnetz_alarm` mit `art: ausgeloest`; im Fluss ist die Sicherung gelb markiert.

## 0.3.0b5 – Zählerprüfung (Beta)
- Jeder Zähler im Baum wird überwacht: **nicht erreichbar** (unavailable/unknown) oder **zeigt 0 W, obwohl die Zähler darunter messen** (z. B. ein ausgefallener Shelly vor einem Unterverteiler).
- Der Fehler muss eine Wartezeit lang anstehen (Standard 15 min). Alle Fälle landen in einer gemeinsamen HA-Benachrichtigung, neue Fälle optional über den notify-Dienst.
- Neuer Diagnose-Sensor »Stromnetz Zählerprüfung« (`sensor.stromnetz_zaehlerpruefung`): Anzahl auffälliger Zähler, Liste im Attribut `probleme`.
- Ereignis `stromnetz_alarm` mit `art: zaehler`, `fehler: offline|null`, `zaehler: <entity_id>`.
- Fluss: betroffene Knoten gelb umrandet; Bilanz → Prüfung listet sie auf. Einstellungen unter Daten → Benachrichtigungen.

## 0.3.0b4 (Beta)
- Kanal-Geräte der Shellys werden über `parent_device_id` aufgelöst (neu seit HA 2026.8), `via_device_id` nur noch bei älteren Versionen. Behebt die Warnung im HA-Log.

## 0.3.0b3 (Beta)
- Neue, entfernte oder umbenannte Eigenverbrauchs-Sensoren von Shelly Manager werden automatisch übernommen (die Sensoren laden nach 15 s neu). Bisher blieben nach einer Umbenennung die alten entity_ids hängen.

## 0.3.0b2 – Shelly-Eigenverbrauch (Beta)
- Eigenverbrauch der Shellys aus Shelly Manager wird erkannt (Plattform `shelly_manager`, Kennung `self_consumption`) und vom Sonstiges des Stromkreises abgezogen, an dem das Gerät hängt. Die Raum-Summen bleiben gleich, nur das Sonstiges wird kleiner.
- Im Fluss als eigener Posten »Shelly-Eigenverbrauch« neben Sonstiges; abschaltbar unter Daten → Einstellungen.
- Geräte werden ohne das veraltete Entpacken von DeviceInfo angelegt (Warnung im HA-Log, ab HA 2027.12 ein Fehler).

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
