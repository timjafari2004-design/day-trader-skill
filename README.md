# Day Trader für OpenAI und Codex

Elf Skills für Chart-Scanning, Nachrichten, Ein- und Ausstieg, Simulation,
Risiko, Positionsgrößen, Ordervorschläge, Alarme, Berichte und öffentliche
Kongress-Trades. Ergänzt um ein deutschsprachiges, mobilfreundliches Dashboard,
ein separates Euro-Paper-Konto und lokale Trade-Republic-Datenimporte.

**Ausschließlich Paper Trading und Ordervorschläge zur manuellen Ausführung.**
Die neue Anwendung enthält keine Brokeranmeldung und keinen Transport zum
Platzieren, Ändern oder Stornieren echter Orders. Auch eine Bestätigung oder
ein Konfigurationswert aktiviert keinen Livehandel.

Die elf ursprünglichen Python-Werkzeuge und ihre Strategien sind unverändert
erhalten. Ursprung: [Jake Schincariol](https://github.com/Jakeschincariol/day-trader-skill).
Die ursprüngliche [MIT-Lizenz](LICENSE) einschließlich Copyright bleibt bestehen.
Die ursprüngliche Dokumentation liegt unter [docs/UPSTREAM_README.md](docs/UPSTREAM_README.md).

## Lokal starten

Für die neue Anwendung: Python **3.11 oder neuer**, einschließlich SQLite und
IANA-Zeitzonendaten (`Europe/Berlin`). Die geprüfte Umgebung verwendet Python
3.12. Es sind keine Laufzeitpakete, API-Schlüssel oder Node-Builds erforderlich.
Die ursprünglichen elf Werkzeuge bleiben eigenständig mit Python 3.8+ nutzbar.

```bash
git clone https://github.com/timjafari2004-design/day-trader-skill.git
cd day-trader-skill
python3 -m daytrader.server
```

Dann `http://127.0.0.1:3000` öffnen. Standardmäßig startet ein leeres Paper-Konto
mit **10.000 EUR virtuellem Guthaben**. Das importierte Depot beginnt getrennt
mit 0 EUR. Es gibt keine versteckten Demo-Positionen und keine Live-Kurse.
Die historische Analyse nutzt ausdrücklich gekennzeichnete mitgelieferte
TSLA-Testdaten vom 19. Oktober 2026 in **USD / America/New_York**.

Lokale Daten liegen in `.local-data/paper.sqlite3` und
`.local-data/depot.sqlite3`, sind von Git ausgeschlossen und werden nach jedem
Neustart wieder gelesen. Vor Datenänderungen sichern. Für ein neues Testkonto
`--data-dir /pfad/zu/neuem-verzeichnis` verwenden.

```bash
python3 -m daytrader.server --port 3000 --data-dir .local-data
python3 -m unittest discover -s tests -v
```

Bei Cloud-Previews auf `0.0.0.0` binden und die exakte vertrauenswürdige
Preview-Origin mit `--public-origin https://DEINE-PREVIEW-DOMAIN` angeben.
Die Hostprüfung begrenzt zulässige Hosts; POST benötigt ein CSRF-Token und
prüft eine vorhandene Origin.
Die App selbst besitzt keine Mehrbenutzer-Anmeldung: nur lokal oder hinter
einer authentifizierten persönlichen Vorschau betreiben.
[Einrichtung, Betrieb und API](docs/SETUP.md).

## Die elf Skills installieren

```bash
python3 scripts/install_skills.py
# alternativ für ein einzelnes Arbeitsprojekt:
python3 scripts/install_skills.py --project /pfad/zum/projekt
```

Codex neu starten, dann z. B. `$trader-scanner` oder `$trader-entry` aufrufen.
Die globale Installation kopiert vollständige Skill-Ordner nach
`~/.agents/skills/`. Bestehende Ziele werden ohne `--force` nicht überschrieben;
mit `--force` werden vorher Backups erstellt.
[OpenAI-/Codex-Anleitung und Methoden](docs/SKILLS_OPENAI.md).
ChatGPT ohne lokale Python-Werkzeuge kann die Anweisungen und bereitgestellte
Daten analysieren, aber keine Skriptausführung ersetzen.

| Skill | Funktion |
| --- | --- |
| `$trader-scanner` | Universum, ORB, 20-Tage-Ausbruch, Flag, MA20, RSI |
| `$trader-news` | Schlagzeilen, SEC 8-K, Kursbewegungen |
| `$trader-entry` | Abgeschlossene 1-/5-Minuten-Kerzen, ORB/Level, Volumen |
| `$trader-exit` | OR-/Prozent-/ATR-Stops und R-Ziele |
| `$trader-timemachine` | Seed-basierte Monte-Carlo- und historische Wiederholung |
| `$trader-risk` | Cash, Tageslimits, Fingerabdrücke und Handelsfenster |
| `$trader-budget` | Verlustbudget und Positionsgrößen |
| `$trader-broker` | Lokale Tickets, Paper-Fills, manuelle Flatten-Vorschläge |
| `$trader-alerts` | Kurs-, Stop-, Ziel- und Zeitalarme |
| `$trader-analyst` | SEC-XBRL, Quartale und TTM |
| `$trader-pelosi` | Öffentliche House-PTR-Handelsmeldungen |

Der gesamte US-Workflow bleibt per CLI verfügbar. Das Dashboard bindet
Einstieg, Ausstiegsplan und Time Machine als historische Offline-Analyse ein;
die übrigen Werkzeuge werden mit ihren CLI-Befehlen aufgeführt. Öffentliche
Datenabfragen der ursprünglichen Werkzeuge sind von deren Quellen und
Netzwerkzugang abhängig. Für SEC-Abfragen `SEC_USER_AGENT` auf eine eigene
Kontaktkennung setzen; keine Zugangsdaten hinterlegen.

## Euro-Paper-Trading

Vorschläge benötigen ISIN mit gültiger Prüfziffer, Stückzahl, EUR-Geld-/Briefkurs,
Kurszeitpunkt und Handelsplatz. Kauf zum Brief-, Verkauf zum Geldkurs, zuzüglich
konfigurierter Slippage und Gebühren. Defaults: 1 EUR je Ausführung, höchstens
5.000 EUR je Position, 100 EUR geplanter Verlust einschließlich beider Gebühren,
100 Basispunkte Spread und 120 Sekunden Kursalter. Stop und Ziel müssen einen
Kauf einrahmen. Kein Margin, Shortselling oder Optionshandel.

Der Regelkalender modelliert **Xetra 09:00–17:30 Europe/Berlin** in 2025–2027,
inklusive Wochenenden und regulärer Schließtage. Er ist kein Live-Kalender und
nicht der Trade-Republic-/LS-Exchange-Kalender. Unbekannte Handelsplätze und
Jahre bleiben gesperrt. Kurse sind manuell einzutragen und vor einer manuellen
Ausführung beim tatsächlichen Handelsplatz zu prüfen.

Eine Paper-Ausführung validiert denselben Vorschlag erneut und bucht ihn
atomar genau einmal. Stops/Ziele sind Planungswerte; es gibt keinen
Hintergrunddienst, der sie automatisch ausführt. Neue Ausstiegsvorschläge
werden manuell erstellt. FIFO-Buchführung, realisierte/offene Ergebnisse,
Kosten und Rendite auf Einzahlungen werden angezeigt. Offene Positionen
werden ohne neue Kurszufuhr zum letzten Paper-Kaufkurs ersatzbewertet;
die Anzeige ist keine aktuelle Depotbewertung und keine TWR/Steuerrechnung.

Die Euro-Simulation verwendet selbst eingegebene Renditen (Dezimalbruch:
`0.01` bedeutet +1 %) und einen festen Seed. Sie berücksichtigt Spread,
Roundtrip-Gebühren und Slippage, aber keine Intrabar-Stops, Steuern oder
Korrelationen. Sie ist keine Prognose.

## Trade Republic: ausschließlich lesend

[Quellcode- und Sicherheitsprüfung](docs/TRADE_REPUBLIC_REVIEW.md) von
`abuaz01/trclient` und `pytr-org/pytr`, mit untersuchten Commit-IDs und
Dateiverweisen. Beide Bibliotheken können auch echte Schreibaktionen auslösen.
`trclient.read_only=True` ist **keine** Order-Sperre. Deshalb wird keine der
beiden Bibliotheken als Laufzeitabhängigkeit eingebunden.

Die eigene Depot-Schnittstelle bietet lokale Snapshots und einen begrenzten,
injektierbaren Leser. Der App-Prozess verarbeitet nur Dateien und lokale
Transaktionsimporte; ein automatischer Broker-Login/Live-Sync ist nicht
implementiert. PIN, Cookies und Sessiondateien gehören weder in Chat, Git
noch in das Dashboard.

Import zuerst prüfen, dann lokal übernehmen: normalisierte CSV/JSON sowie
pytr-CSV/JSONL. pytr-Beträge benötigen eine ausdrücklich bestätigte EUR-Annahme
und eine Ursprungszeitzone, da das Exportformat diese Angaben verliert.
Vollständige Historie ist für Cash und FIFO nötig. Nicht unterstützte
Kapitalmaßnahmen und unklare Zahlen werden abgelehnt. Duplikate werden
geprüft; die Paper-Datenbank bleibt vom Import unberührt.
[Formate und Beispiele](docs/IMPORT.md).

## Prüfung und Grenzen

Die Tests decken die ursprünglichen Strategien und Fixture-Ergebnisse sowie
Paper-Buchführung, Parallelzugriffe, ISIN, Kalender, Kosten, Simulation,
Import/Deduplizierung, HTTP-Sicherheit und die Browserabläufe ab.
Reproduzierbare Prüfungen und Ergebnisstand: [docs/TESTING.md](docs/TESTING.md).

Keine Anlageberatung. Simulierte Ergebnisse und historische Signale sagen
keine zukünftigen Erträge voraus. Ein Stop garantiert keinen Ausführungskurs.
Die Software bietet keine Steuerabrechnung und keinen Live-Datenvertrag.
