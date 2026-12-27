# PowerTree

*Power distribution tree and electrical panel documentation for Home Assistant.*

> [!WARNING]
> **Dieses Projekt wurde mit KI-Unterstützung entwickelt.** Es wird ohne jede Gewährleistung bereitgestellt. Ich übernehme keine Garantie oder Haftung für Funktion, Richtigkeit der Berechnungen oder Folgen der Nutzung. Die Dokumentation ersetzt keine Elektrofachkraft; Arbeiten an der Elektroinstallation gehören in fachkundige Hände.
>
> **This project was developed with the help of AI.** It is provided as is, without warranty of any kind. I accept no guarantee or liability for its function, the correctness of its calculations, or any consequences of its use. It is no substitute for a qualified electrician.

Die Integration heißt in Home Assistant „PowerTree“ (Domain `powertree`, Panel `/powertree`).

Home-Assistant-Integration, mit der sich die Elektroinstallation eines Hauses dokumentieren lässt: Netzanschluss, Sicherungskästen (auch mehrere Unterverteiler), Hutschienengeräte wie LS, FI oder Shelly Pro, Abgänge, Steckdosen und Geräte. Dazu kommen Zähler und eine Live-Bilanz.

## Bestandteile
- **Panel** „PowerTree“ in der Seitenleiste (nur für Admins). Es hat die Ansichten Fluss, Schaltschrank, Bilanz und Daten und folgt dem HA-Theme, also auch dem Dark Mode.
- **Sensoren** für Sonstiges/Rest, Verbraucher, Summen und Gruppen (Area/Topf, Stockwerk, Phase, Kasten je Phase). Sie werden bei jeder Zustandsänderung ihrer Quellen neu berechnet. Topf-Sensoren hängen an einem eigenen Dienst-Gerät je Topf (ohne Bereich), Abgangs-Sensoren an einem Gerät mit Name und Bereich des Messgeräts. Die entity_ids bildet Home Assistant daraus, z. B. `sensor.kuche_leistung`.
- **Speicher** in `.storage/powertree`. Ein YAML-Export ist möglich.

## Durchgänge
Manche Geräte sind kein eigener Abzweig, die Leitung geht nur hindurch: FI-Schutzschalter, Zwischenzähler ohne eigenen Zähler in HA, die Nachzählersicherung vor weiteren Hutschienengeräten. Der Fluss blendet sie standardmäßig aus („Durchgänge: Aus“), ihre Abgänge hängen dann direkt am Knoten darüber. Je Knoten lässt sich das im Kontextmenü oder in den Eigenschaften ändern (automatisch, immer ausblenden, immer zeigen).

## Analyse
Der Tab „Analyse“ wertet die Stundenwerte der HA-Langzeitstatistik aus (24 h, 7 oder 30 Tage): Verbrauch und Kosten je Raum und Gerät, Grundlast (Median der nächtlichen Tiefstwerte zwischen 0 und 5 Uhr), Stromfresser, wo ein zusätzlicher Zwischenstecker das größte Sonstiges aufklärt, Auslastung der Sicherungen und Schieflast der Phasen. Oben zeigt ein Sankey den Stromlauf: vom Netz durch die hintereinander hängenden Sicherungskästen zu den Räumen, mit Sonstiges und Fehlbeträgen je Kasten. Den Strompreis stellt man unter Daten → Einstellungen ein.

## Verlauf
Im Fluss öffnet „Verlauf“ eine Zeitleiste über die letzten 7 Tage. Fluss, Bilanz und Editor zeigen dann die Werte zu diesem Zeitpunkt aus dem Recorder, „Abspielen“ läuft in 15-Minuten-Schritten durch, „Live“ kehrt zurück.

## Lovelace-Karte
Die Integration bringt die Karte `custom:powertree-card` mit (keine Ressource nötig):

```yaml
type: custom:powertree-card
node: sicherung_kuche   # optional, ohne = ganzes Haus
title: Küche            # optional
max_items: 8            # optional
```

Sie zeigt die Leistung des Knotens und seiner Abgänge mit Balken, Sonstiges und Shelly-Eigenverbrauch. Ein Klick auf einen Abgang mit Unterknoten öffnet diesen, sonst den Verlauf des Zählers.

## Warnungen und Benachrichtigungen
- **Sonstiges negativ:** Messen die Geräte unter einem Zähler zusammen mehr als der Zähler selbst, bleibt der Sonstiges-Sensor bei 0 W und bekommt das Attribut `fehlbetrag` (W). Fluss, Bilanz („Prüfung“) und Daten zeigen das rot an. Kleine Fehlbeträge unter der Toleranz (Standard 10 W) gelten als Messungenauigkeit.
- **Überlast:** Jede Sicherung mit Nennstrom hat eine Grenze von Nennstrom × 230 V (Prozent einstellbar), jeder Knoten kann eine eigene Leistungsgrenze bekommen, z. B. eine Steckdose oder ein Gerät mit begrenzter Leistung. Bleibt die Leistung länger als die Mindestdauer darüber, erscheint eine HA-Benachrichtigung, optional zusätzlich über einen `notify`-Dienst. Sie verschwindet von selbst, wenn die Leistung wieder unter 90 % der Grenze fällt.
- **Zählerprüfung:** Ein Zähler, der länger als die Wartezeit (Standard 15 min) nicht erreichbar ist oder 0 W zeigt, während die Zähler darunter messen, erscheint in einer gemeinsamen Benachrichtigung, im Sensor `sensor.powertree_zaehlerpruefung` (Name „PowerTree Zählerprüfung“) (Attribut `probleme`), gelb im Fluss und in der Bilanz unter „Prüfung“.
- **Sicherung ausgelöst:** Sind alle Geräte hinter einer Sicherung (ohne Hutschienengeräte, mindestens zwei) gleichzeitig offline, meldet die Zählerprüfung die Sicherung statt jedes einzelnen Zählers.
- Jeder Fall löst das Ereignis `powertree_alarm` aus (`art`: `ueberlast`, `negativ`, `zaehler` oder `ausgeloest`, `aktiv`, `knoten`, `name`, `adresse`, `wert`, `grenze`) – für eigene Automationen.
- Einstellungen unter Daten → Einstellungen → Benachrichtigungen.

## WebSocket-API
- `powertree/get`, `powertree/validate`, `powertree/save` (ganzes Netz), `powertree/export_yaml`, `powertree/shelly`, `powertree/analyse` (`days` 1–31).
- `powertree/patch_nodes` ändert einzelne Knoten, ohne das ganze Netz zu senden: `add` (Liste neuer Knoten), `update` (`{id: {feld: wert}}`, Umhängen über `parent`), `remove` (Liste von IDs; Kinder rücken zum Elternknoten auf). Antwortet standardmäßig nur mit `saved`, `errors` und `warnings`.

## Adressen
Adressen hängen an der Verdrahtung, nicht am Raum:

| Adresse | Bedeutung |
|---|---|
| `HV-F07` | Kasten HV, Sicherung F07 |
| `HV-F07.X2` | zweite Steckdose an F07 |
| `HV-F07.X2.G3` | drittes Gerät an dieser Steckdose |
| `UV1-F03` | Sicherung F03 im Unterverteiler UV1, der von einer Sicherung im HV gespeist wird |

Buchstaben der Abgänge: X = Steckdose, A = Abzweig, E = Festanschluss, G = Gerät, U = unbekannter Stromkreis.

Hutschienengeräte mit mehreren Kanälen (Shelly Pro 4PM, 3-poliger LS) haben pro Kanal einen eigenen Knoten, z. B. `HV-K1.3` oder `HV-KF.L2`.

## Entwicklung
- `uv run tests/gen_desc.py` erzeugt aus dem erfundenen Beispielhaus (`tests/example_house.py`) die Testdaten. Danach `python3 -m http.server` im Repo starten und `tests/harness/index.html` öffnen, um das Panel mit nachgebautem `hass` zu testen.
- `tests/ha` enthält Integrationstests mit einer HA-Testinstanz: `uv venv && uv pip install pytest-homeassistant-custom-component`, dann `.venv/bin/python -m pytest -c tests/ha/pytest.ini tests/ha`.
- `scripts/deploy.sh` kopiert die Integration nach `/Volumes/config/custom_components/powertree`. Änderungen am Python-Code brauchen danach einen HA-Neustart, Änderungen an den Panel-Dateien nur ein Neuladen der Seite.

## Lizenz
MIT – siehe [LICENSE](LICENSE).

## Umstieg von „Stromnetz“ (bis 0.3.0b12)
Bis 0.3.0b12 hieß die Integration „Stromnetz“ (Domain `stromnetz`). HACS installiert den neuen Ordner erst, wenn der alte Eintrag gelöscht ist; damit dabei nichts verloren geht:
1. Backup anlegen.
2. Übergangsstand installieren: Er behält beim Löschen das Netz und liegt als Commit `4d3fe28` im Repository (ehemals Branch `stromnetz-uebergang`). Für HACS muss er wieder als Branch bereitgestellt werden, dann in HACS PowerTree mit dieser Version erneut herunterladen und HA neu starten.
3. Einstellungen → Geräte & Dienste → PowerTree (alter Eintrag) → Löschen. HA hebt Geräte und Sensoren 30 Tage lang zur Wiederherstellung auf.
4. In HACS PowerTree entfernen und die neueste Version installieren (Ordner `custom_components/powertree`), HA neu starten.
5. Integration hinzufügen → PowerTree. PowerTree übernimmt Netz und Einstellungen und HA stellt Geräte und Sensoren mit gleicher ID, entity_id, Namen, Bereich und Labels wieder her (Verlauf und Statistik bleiben). Nur `sensor.stromnetz_…` wird zu `sensor.powertree_…`, die Statistik zieht HA mit.
6. Automationen auf das Ereignis `powertree_alarm` (statt `stromnetz_alarm`) umstellen. Die Karte `custom:stromnetz-card` funktioniert weiter, neu heißt sie `custom:powertree-card`. Das Panel liegt unter `/powertree`.
