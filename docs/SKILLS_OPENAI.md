# Elf Skills in OpenAI und Codex

`python3 scripts/install_skills.py` kopiert alle elf vollständigen
Skill-Ordner nach `~/.agents/skills/`. Für ein einzelnes Projekt:
`python3 scripts/install_skills.py --project /pfad/zum/projekt`.
Ein abweichendes Ziel ist mit `--destination /pfad/skills` möglich.
Bestehende Skills bleiben ohne `--force` unangetastet. Mit `--force`
werden sie nach einem Backup neben dem Skill-Verzeichnis ersetzt.
Danach Codex neu starten und z. B. `$trader-scanner` aufrufen.

Jede Installation enthält die unveränderten Python-Werkzeuge und ihre
Beispieldateien. Die Claude-Desktop-Konfiguration wird nicht installiert.
In den Beispielen zuerst `SKILL_DIR` auf den absoluten Ordner des geladenen
Skills setzen. Codex stellt diese Variable nicht automatisch bereit.
Das aktuelle Arbeitsverzeichnis bestimmt den Ort der `trader/`-Daten.

| Skill | Erhaltene Methoden |
| --- | --- |
| trader-scanner | Universum, 20-Tage-Ausbruch, Bull Flag, MA20, RSI, Opening Range |
| trader-news | RSS, SEC 8-K, Kursbewegungen, Deduplizierung |
| trader-entry | bestätigte 1-/5-Minuten-Balken, ORB und Preislevel, Volumenfilter |
| trader-exit | OR-Mitte/-Tief, fester/Prozent-/ATR-Stop, R-Ziele |
| trader-timemachine | Monte Carlo, Seed, historische Wiederholung, konservative Stop-Reihenfolge |
| trader-risk | Limits, Cash, Größe, Tagesrisiko, Fenster, Fingerprints |
| trader-budget | Verlustbudget, Cashpuffer, Positionskappe, Gewichtungsmodus |
| trader-broker | lokale Tickets, Einzelentscheidungen, FIFO-Fills, Flatten-Vorschläge |
| trader-alerts | Kurs-/Prozent-/Stop-/Ziel-/Zeit-/Eröffnungsmeldungen |
| trader-analyst | SEC XBRL, Quartale, Vorjahr, TTM und Kennzahlen |
| trader-pelosi | House-PTR, PDFs/Text, Betragsbereiche, manuelle Senate-Route |

Alle aktiven Skills schließen echte Orderausführung aus. Ein `yes`
bestätigt höchstens einen lokalen Vorschlag oder eine Paper-Buchung.
Die neue EUR-App besitzt eine separate Depotführung; US-Dateien werden
nicht als EUR umetikettiert. Trade-Republic-Daten werden nur gelesen oder
importiert. Keine Anmeldedaten in Chat oder Oberfläche eingeben.

In ChatGPT ohne lokale Tools kann eine `SKILL.md` als Anweisung dienen;
dann sind nur Auswertung bereitgestellter Daten und Erläuterung möglich.
Es wird keine angebliche Python-Ausführung und keine Installation behauptet.

Die ursprüngliche Dokumentation ist unter `docs/upstream-skills/` und
`docs/UPSTREAM_README.md` archiviert. Darin beschriebene Broker-Aufrufe sind
historisch und ausdrücklich keine aktiven Anweisungen. MIT-Lizenz und
ursprünglicher Copyright-Vermerk bleiben unverändert.
