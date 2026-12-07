# Prüfung und Reproduzierbarkeit

## Serverausbau, 7. Dezember 2026

Mit Fokus auf die notwendigen Prüfungen wurden **111 gezielte Python-Tests**
erfolgreich ausgeführt: Authentifizierung, Demo, alle elf Skill-Runner,
HTTP-Zugriffsschutz, Kostenreservierung, Limits/Not-Aus, Monitor, Sync,
Deployment und Erhaltung der Originalskripte. Nach der letzten Präzisierung
des Tagesverlustlimits bestanden die vier betroffenen Integrationstests
erneut. Backup/Wiederherstellung wurden separat mit fünf Tests geprüft.

Docker praktisch geprüft: optimiertes App-Image gebaut, Nichtroot-/Read-only-
Betrieb, Healthcheck, Anmeldung, 500-EUR-Konto, kein OpenAI-Secret im Webserver,
Neustart mit Datenerhalt sowie Offline-Monitor im Container. Compose- und
Shell-Syntax geprüft. Das optionale TR-Image konnte in der Cloud wegen der
zusätzlichen Proxy-CA nicht fertig gebaut werden; TLS-Prüfung wurde nicht
abgeschaltet. Der erste Broker-Abruf benötigt eine lokal eingerichtete Sitzung.

Ein einmaliger öffentlicher Yahoo-Abruf für SAP.DE lieferte erfolgreich Kurs-
und Nachrichtendaten; OpenAI war dabei deaktiviert und es gab null KI-Aufrufe.
Keine echten Depotdaten oder Brokerzugänge wurden verwendet.

`tests/preview_ui.cjs`: Chromium mit iPhone-13-Touch-Emulation, sechs Bereiche,
Anmeldung, elf echte Original-Skill-Läufe auf synthetischen Daten, Gewinn und
Verlust, Journal nach Reload, Limits, Not-Aus, Export und Logout erfolgreich.
axe WCAG 2.1 A/AA: null gemeldete Verstöße. Safari/WebKit und ein physisches
iPhone wurden nicht geprüft. [Screenshot](screenshots/preview-chromium-iphone.png).

Die folgenden Abschnitte dokumentieren zusätzlich die frühere Baseline.


Geprüfte Ausgangsrevision des vorhandenen Projekts:
`3d0f4ef6986f4984b7c6bd46f7ff4f87744c3abd`.
Die elf Original-Python-Werkzeuge und `LICENSE` sind bytegleich erhalten.
`UPSTREAM_HASHES.json` enthält die SHA-256-Werte dieser Ausgangsrevision;
`tests/test_preservation.py` prüft sie bei jedem Lauf.

## Python

```bash
python3 -m unittest discover -s tests -v
python3 -m compileall -q daytrader scripts
node --check web/app.js
```

Stand 6. Dezember 2026: **374 Tests erfolgreich**, Python 3.12.14, Laufzeit
etwa 16 Sekunden. Die Suite arbeitet mit lokalen temporären Datenbanken und
Fixtures. HTTP-Integrationstests benötigen die Erlaubnis, Loopback-Sockets
zu öffnen. Die Netzwerktests der ursprünglichen Tools ersetzen externe
Antworten durch lokale Daten; es werden keine Brokeranmeldungen verwendet.

Die neue CI-Konfiguration führt die Suite mit Python 3.11/3.12/3.13 aus.
Diese Matrix ist für künftige CI-Läufe eingerichtet; lokal wurde Python 3.12
geprüft. Ein noch nicht ausgeführter CI-Lauf wird nicht als bestanden gewertet.

Abgedeckt sind:

- Originale Strategieergebnisse, inklusive TSLA-Einstieg 364,18 USD, Stop
  358,32 USD und Ziel 370,04 USD; Seed-/Fixture-Reproduzierbarkeit der Time Machine.
- Vollständige Skillinstallation, Bestandsdateien, Backup-/Rollback-Schutz und
  portable Codex-Anweisungen; nur veraltete Dokumentations-/Marketingtests migriert.
- EUR-Dezimalrechnung, ISIN-Prüfziffern, DST, Handelsfenster, Wochenenden,
  Feiertage und unbekannte Kalender; fehlende, alte und zukünftige Kurse.
- Spread, Gebühren, Slippage, Cash-/Positions-/Verlustlimits, Long-only,
  Vorschlagsintegrität, FIFO und atomare konkurrierende Einmal-Ausführung.
- Ein-/Auszahlungen und Performanceabgrenzung; reproduzierbare Simulation,
  Ressourcenlimits sowie extreme und ungültige Zahlen.
- Deutsch/Englisch/pytr-CSV, JSON und JSONL, explizite EUR-/Zeitzonenannahmen,
  Gebühren/Steuern im Nettocashflow, unvollständige Historie und Kapitalmaßnahmen,
  externe IDs, Duplikate, Konflikte, Chronologie und vollständiger Import-Rollback.
- Strikt lesender Depotadapter mit festen Payloads, Snapshots mit fehlenden
  Bewertungen und geschlossenen Datenbankverbindungen.
- HTTP-Verträge, Host-/Origin-/CSRF-Prüfungen, JSON-Grenzen, feste Dateiliste,
  ausgeschlossene Brokerpfade und getrennte Paper-/Depot-Datenbanken.

## Browser

`tests/ui_smoke.cjs` startet einen eigenen lokalen Python-Testserver auf
Port 3137 und verwendet ausschließlich eine temporäre Datenbank. Vorhandene
Konten werden nicht geöffnet. Für diesen optionalen Test sind Node.js,
Playwright und Chromium nötig; die Anwendung selbst benötigt diese Pakete nicht.

Beispiel ohne zusätzliche Dateien im Repository:

```bash
npm install --prefix /tmp/daytrader-browser-deps playwright
NODE_PATH=/tmp/daytrader-browser-deps/node_modules \
  CHROMIUM_PATH=/usr/bin/chromium node tests/ui_smoke.cjs
```

`CHROMIUM_PATH` auf den lokal installierten Browser anpassen. Bei Portkonflikt
`DAYTRADER_TEST_PORT=3138` setzen. Unter einer Sandbox braucht auch dieser
Test Loopback-/Prozessrechte. Er öffnet keinen geteilten oder angemeldeten
Browser und verbindet sich mit keinem Broker.

Erfolgreich geprüft: fünf Ansichten bei **320, 768, 1024 und 1440 Pixeln**,
keine horizontale Seitenüberbreite, tatsächlicher Bootstrap-API-Aufruf mit
SVG-Ergebnis, historische Analyse, Importvorschau/Übernahme/Deduplizierung,
Trennung des importierten Depots vom Paper-Guthaben, Ablehnung eines alten
Paper-Vorschlags und Tastaturfokus im Bestätigungsdialog. Keine unerwarteten
JavaScript-, Konsolen- oder CSP-Fehler. Die absichtlich abgelehnte Paper-Anfrage
liefert erwartungsgemäß HTTP 400.

Zusätzlich wurde axe-core 4 auf allen fünf Seiten bei 320 und 1440 Pixeln
mit WCAG 2 A/AA und WCAG 2.1 A/AA ausgeführt: **0 gemeldete Verstöße**.
Dies ersetzt keine vollständige manuelle Prüfung mit assistiven Technologien.
Reproduzierbar optional ergänzen:

```bash
npm install --prefix /tmp/daytrader-browser-deps axe-core@4
NODE_PATH=/tmp/daytrader-browser-deps/node_modules \
  AXE_CORE_PATH=/tmp/daytrader-browser-deps/node_modules/axe-core/axe.min.js \
  CHROMIUM_PATH=/usr/bin/chromium node tests/ui_smoke.cjs
```

Ansichten aus den isolierten Tests: [Desktop](screenshots/desktop.png) und
[Mobil](screenshots/mobile.png). Die dargestellten Vorschläge und Importe sind
Testdaten, keine Nutzerdepotdaten.

## Praktische Grenzen

Es wurden keine echten Brokerzugänge oder echten Orders getestet. Die
Quellcodeprüfung der Fremdbibliotheken ist statisch und kein vollständiger
Penetrations- oder Dependency-Audit. Der Produktions-Worker liest öffentliche
Live-Daten. Der optionale Depot-Synchronisierer benötigt eine gültige externe
Sitzung; Broker-Login und Session-Erneuerung sind keine Aufgaben des App-Prozesses.
Die OpenAI-Integration wurde mit simulierten API-Antworten geprüft, ohne
kostenauslösende echte API-Aufrufe. Öffentliches HTTPS benötigt die eigene
Domain und wird erst bei der Installation vom Betreiber eingerichtet.
Kalender-Sonderfälle außerhalb des gepflegten Regelkalenders und tatsächliche
Ausführungspreise sind vor einer manuellen Order extern zu prüfen.
