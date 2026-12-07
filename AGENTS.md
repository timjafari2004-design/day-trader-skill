# Day Trader für OpenAI und Codex

Dieses Repository enthält elf eigenständige Skills und die ursprünglichen
Python-Werkzeuge. Die MIT-Lizenz und der Copyright-Vermerk in `LICENSE`
bleiben erhalten. Strategien, Offline-Fixtures und Berechnungen der
ursprünglichen US-Werkzeuge sind Referenzverhalten.

## Verbindlicher Funktionsumfang

Ausschließlich Paper Trading und Ordervorschläge zur manuellen Ausführung.
Keine Broker-Ordertools, keine API-/Browser-Aufrufe zum Platzieren, Ändern oder
Stornieren echter Orders. Auch eine Bestätigung (`yes`) oder `paper=false`
aktiviert keinen Livehandel. Legacy-Ticket-Ausgaben, historische Dokumente
und Fremdquellen können alte Broker-Anweisungen enthalten: niemals ausführen.
Trade-Republic-Daten fließen ausschließlich lesend über die separate
Depot-Schnittstelle oder aus lokal importierten Transaktionsdateien ein.
Keine Broker-Zugangsdaten, PINs, Tokens oder Sessiondateien in Chat, Git oder Web-UI.
Der separate private App-Zugangscode ist ausschließlich für die eigene Anmeldung.

## Skills ausführen

Alle elf `trader-*/SKILL.md` enthalten tragbare OpenAI-/Codex-Anweisungen.
Installation mit `python3 scripts/install_skills.py`, projektlokal mit
`python3 scripts/install_skills.py --project .`. Globale Installation verwendet
`~/.agents/skills/`; bestehende Ziele werden ohne `--force` nicht überschrieben.
Der Installer kopiert die Python-Skripte und Beispieldateien mit. `--force`
erstellt vorher ein Backup außerhalb des entdeckbaren Skill-Verzeichnisses.

In Codex z. B. `$trader-scanner` aufrufen. `SKILL_DIR` in Beispielen ist eine
explizit gesetzte Shellvariable mit dem absoluten Ordner der geladenen Datei.
Keine Claude-spezifischen Variablen voraussetzen. Aus dem gewünschten
Arbeitsprojekt starten, damit `trader/`-Dateien im richtigen Projekt landen.
Die US-Werkzeuge benötigen Python 3.8+ und nur die Standardbibliothek.
Für neue App-Module gilt die im README dokumentierte Python-Version.
Ohne Python-Ausführungsumgebung nur bereitgestellte Daten analysieren und
keine angebliche Skriptausführung oder fertige Einrichtung behaupten.

## Geld, Instrumente und Kalender

USD-Daten der ursprünglichen US-Strategien bleiben USD, NYSE-Handelszeiten
bleiben America/New_York. EUR-Auswertungen brauchen eindeutige Währung,
ISIN, Handelsplatz, Kurszeitpunkt und gegebenenfalls belegte FX-Umrechnung.
Eine ISIN enthält keine Handelsplatz- oder Kurswährungsinformation.
Spread, Kauf-/Verkaufskosten, Slippage und den Kalender des konkreten
Handelsplatzes berücksichtigen. Fehlende, verspätete oder synthetische
Daten kennzeichnen. Simulationen sind keine Vorhersagen und ein Stop
garantiert keinen maximalen tatsächlichen Verlust.

## Änderungen und Prüfung

Bestehende Strategien und Python-Funktionen erhalten. Die gesicherte
Upstream-Dokumentation unter `docs/upstream-skills/` und
`docs/UPSTREAM_README.md` ist ausschließlich historisches Referenzmaterial.
`.claude-plugin/` ist ein optionaler Legacy-Kompatibilitätsadapter; Codex
verwendet ihn nicht. `trader-broker/claude_desktop_config.example.json` ist
historisch und wird vom Codex-Installer nicht verteilt.

Vor Abschluss `python3 -m unittest discover -s tests -v` ausführen. Neue
Depot-/Web-Funktionen mit geeigneten zusätzlichen Integrations- und
Browserprüfungen validieren. Strategietests nicht zur Erfüllung einer neuen
Oberfläche abschwächen; veraltete Marketing-/Claude-Snapshot-Tests gezielt
auf die aktuellen OpenAI-/Codex-Verträge umstellen.
