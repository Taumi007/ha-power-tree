# PowerTree – Hinweise für die Entwicklung

## Gestaltung
- Graue Nebenschrift nie direkt mit `--secondary-text-color` / `--disabled-text-color` des HA-Themes einfärben: Im Dark Mode ist sie für den Nutzer zu dunkel. Immer `--sn-sub` / `--sn-neutral` (Panel) bzw. `--pt-sub` (Lovelace-Karte) verwenden; diese mischen das Theme-Grau zur Haupttextfarbe hin auf. Neue graue Texte (auch in SVG-Diagrammen) ebenso.

## Ablauf
- Ein Push auf `main` mit geänderter Version in `manifest.json` erzeugt ein Release `v<version>`; a/b/rc-Versionen werden Prereleases.
- Tests: `pytest -c tests/ha/pytest.ini tests/ha` (Wartezeiten der Meldungen mit echtem Timer testen, nicht nur mit 0).
