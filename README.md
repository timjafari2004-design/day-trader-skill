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

## Unabhängiger 24/7-Betrieb auf einem eigenen Server

Die Docker-Installation läuft ohne Codex, ChatGPT-Abonnement oder Codex-Limits.
Ein Webdienst mit eigener Anmeldung, ein Monitor-Worker und ein HTTPS-Proxy
starten nach Abstürzen und Serverneustarts automatisch. Daten liegen in
persistenten Volumes. Der optionale Trade-Republic-Leser ist ein separater
Prozess mit nur lesend eingebundenem Snapshot für die Oberfläche.

**Vom iPhone installieren:** [Schritt-für-Schritt-Anleitung](docs/IPHONE_INSTALL.md).
Sie enthält Server-/DNS-Einrichtung, kopierbare Befehle, Anmeldung, optionale
API- und TR-Secrets, Updates, Backup und Wiederherstellung. Solange PR #1 noch
nicht zusammengeführt ist, den Branch `codex/openai-paper-trading` verwenden.

```bash
git clone --branch codex/openai-paper-trading https://github.com/timjafari2004-design/day-trader-skill.git
cd day-trader-skill
cp .env.example .env
# Eigene DOMAIN in .env eintragen; Docker gemäß Anleitung installieren.
bash deploy/bootstrap.sh
docker compose up -d --build
docker compose exec app cat /data/auth/access-code.txt
```

Produktionsmodus: frisches Paper-Konto mit 500 EUR; keine echten Orderpfade.
Die Markt-/Nachrichtenüberwachung nutzt öffentliche Quellen und die
Originalstrategien. OpenAI ist optional und standardmäßig deaktiviert, mit
Cache, Aufruflimit und vorab reserviertem Tagesbudget. Nur öffentliche
Marktzusammenfassungen werden an die API geschickt, keine Depotdaten.
Anbieterrechnung und konfigurierbare Kostenschätzung bleiben getrennt.

Unter **Betrieb & Kosten**: Watchlist, Intervall, Riskolimits, Not-Aus,
Datenstatus, Analysehinweise und Kostenannahmen für VPS/Domain/Backup/API.
Defaults: fünf Minuten, höchstens vier KI-Aufrufe pro Tag, 0,05 USD Tagesbudget;
KI aus. VPS-/Domain-/Backupkosten sind eigene Preisannahmen, keine erfassten
Anbieterrechnungen. [Monitoring und API-Kosten](docs/MONITOR.md).

Alle elf Skills lassen sich zusätzlich direkt in der Oberfläche mit
vollständig fiktiven Daten ausführen. Diese USD-Strategiesandbox bleibt vom
EUR-Paper-Konto getrennt. Die persönliche Vorschau verwendet ausschließlich
fiktive Daten und eine eigene gespeicherte Simulationsuhr.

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

Für eine persönliche Testvorschau `--demo --require-auth --data-dir .preview-data`
verwenden. Bei Cloud-Previews außerdem auf `0.0.0.0` binden und die exakte
HTTPS-Origin mit `--public-origin https://DEINE-PREVIEW-DOMAIN` angeben.
Der unabhängige Servermodus verwendet `--production --require-auth`.
Die Hostprüfung begrenzt zulässige Hosts; POST benötigt ein CSRF-Token und
prüft eine vorhandene Origin.
Die eigene Anmeldung verwendet einen starken privaten App-Zugangscode,
sichere Sitzungscookies und Schutz vor wiederholten Anmeldeversuchen.
Nicht authentifizierter Zugriff auf Depot, Export oder Steuerung wird abgewiesen.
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

Der gesamte US-Workflow bleibt per CLI verfügbar. Das Dashboard bietet alle
elf Werkzeuge mit erfundenen Testdaten und zusätzlich die historische
Offline-Analyse im lokalen/Produktionsmodus. Der eigenständige Worker nutzt
Scanner- und Nachrichtenfunktionen für seine laufende öffentliche Analyse. Öffentliche
Datenabfragen der ursprünglichen Werkzeuge sind von deren Quellen und
Netzwerkzugang abhängig. Für SEC-Abfragen `SEC_USER_AGENT` auf eine eigene
Kontaktkennung setzen; keine Zugangsdaten hinterlegen.

## Euro-Paper-Trading

Vorschläge benötigen ISIN mit gültiger Prüfziffer, Stückzahl, EUR-Geld-/Briefkurs,
Kurszeitpunkt und Handelsplatz. Kauf zum Brief-, Verkauf zum Geldkurs, zuzüglich
konfigurierter Slippage und Gebühren. Defaults: 1 EUR je Ausführung, höchstens
500 EUR je Position, 25 EUR geplanter Verlust einschließlich beider Gebühren
und 25 EUR realisierter Tagesverlust,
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

Für den ersten echten Verbindungstest **nur auf deinem iPhone** gibt es einen
separaten kostenlosen lokalen Leser: [iPhone-Anleitung](docs/TR_IPHONE_LOCAL.md).
Er verwendet reguläre V2-Anmeldung/2FA, erkennt das eigene Depot automatisch,
liest Cash, Stückzahlen und Transaktionen und erneuert die Sitzung über den
regulären Session-Endpunkt. Zugangsdaten und Cookies bleiben ausschließlich
im Arbeitsspeicher auf deinem Gerät. Die Cloud-Vorschau erhält sie nicht.
Ein erfolgreicher Echtgeld-Depotabruf ist erst nach deiner lokalen Anmeldung
nachgewiesen; Offline-Prüfungen ersetzen diesen Schritt nicht.

[Quellcode- und Sicherheitsprüfung](docs/TRADE_REPUBLIC_REVIEW.md) von
`abuaz01/trclient` und `pytr-org/pytr`, mit untersuchten Commit-IDs und
Dateiverweisen. Beide Bibliotheken können auch echte Schreibaktionen auslösen.
`trclient.read_only=True` ist **keine** Order-Sperre. Deshalb wird keine der
beiden Bibliotheken als Laufzeitabhängigkeit eingebunden.

Die eigene Depot-Schnittstelle bietet lokale Snapshots und einen begrenzten,
injektierbaren Leser. Der App-Prozess verarbeitet nur Snapshots und lokale
Transaktionsimporte. Ein separater optionaler Leser synchronisiert regelmäßig
Bestand/Cash über eine extern eingerichtete gültige Sitzung. Es gibt keinen
automatischen Broker-Login oder Session-Refresh; abgelaufene Sitzungen müssen
lokal erneuert werden. [Lesesynchronisierung einrichten](docs/TR_SYNC.md). PIN, Cookies und Sessiondateien gehören weder in Chat, Git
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
