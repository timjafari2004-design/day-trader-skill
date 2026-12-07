# Einrichtung und Betrieb

## Voraussetzungen und Start

Die elf Originalwerkzeuge benötigen Python 3.8+. Für `daytrader/` und die
Webanwendung Python 3.11+ mit `sqlite3` und `zoneinfo` verwenden. Unter Linux
müssen IANA-Zeitzonen wie `Europe/Berlin` verfügbar sein. Es gibt keine
Laufzeitabhängigkeiten aus pip/npm und keine externen Web-Schriften oder CDNs.

```bash
cd day-trader-skill
python3 -m daytrader.server --host 127.0.0.1 --port 3000
```

`http://127.0.0.1:3000` im Browser öffnen. Auf Mobilgeräten eine private,
authentifizierte Cloud-Preview nutzen. Für eine bestehende Cloud-Preview:

```bash
python3 -m daytrader.server --demo --require-auth --data-dir .preview-data \
  --host 0.0.0.0 --port 3000 --public-origin https://DEINE-PREVIEW-DOMAIN
```

Origin muss exakt dem angezeigten Preview-Link entsprechen, ohne Pfad.
Host-/Origin-Prüfungen ersetzen keine Anmeldung. Der Server erzwingt bei
externem Binding die eigene Anmeldung und eine HTTPS-Origin. Die persönliche
Cloud-Preview ist zusätzlich zugriffsgeschützt. Den lokalen App-Zugangscode
aus `.preview-data/auth/access-code.txt` nur dem Eigentümer zustellen. Ein Portkonflikt wird als Startfehler gemeldet; die App wechselt nicht
heimlich auf einen anderen Port.

## Datenhaltung und Sicherung

Standard: `.local-data/`, durch `.gitignore` ausgeschlossen. Der Server setzt
für neue Dateien private Unix-Rechte (umask 077).

| Datei | Inhalt |
| --- | --- |
| `paper.sqlite3` | Virtuelles Konto, Vorschläge, Paper-Fills, FIFO-Lots, Einzahlungen |
| `depot.sqlite3` | Lokal importierte reale Transaktionsdaten; keine Broker-Zugangsdaten |

Das initiale virtuelle Guthaben beträgt 10.000 EUR. Importiert wird nur ins
Depot. Ein Import kann niemals das Paper-Guthaben oder Paper-Positionen ändern.

Für Backups Server beenden (`Ctrl+C`) und das Datenverzeichnis lokal sichern.
Alternativ die SQLite-Backup-API verwenden. JSON-Export ist ein lesbarer
Datenexport, kein vollständiger Datenbank-Restore inklusive Import-Vorschauen.
Nach Wiederherstellung dieselbe Programmversion starten. Für ein neues
Paper-Testkonto einen anderen `--data-dir` wählen. Kein Reset löscht im
Hintergrund bestehende Daten.

## Oberfläche und Datenquellen

- Depotübersicht: Paper-Konto und importiertes Depot getrennt auswählen.
- Ordervorschläge: manuell EUR-Bid/Ask, Kurszeit, ISIN und Risikoplan eintragen;
  Vorschlag ansehen und ausschließlich im virtuellen Konto simulieren.
- Analysen: historische TSLA-ORB-/Level-Analyse mit den originalen
  Entry-, Exit- und Time-Machine-Modulen. USD und New-York-Zeit bleiben sichtbar.
  Die elf CLI-Werkzeuge stehen zusätzlich als Befehle zur Verfügung.
- Simulation: eigene Renditestichprobe plus Kurs-/Kostenannahmen, Seed und
  Pfadzahl. Ergebnis ist ein Bootstrap-Szenario, kein Handelssignal.
- Performance: lokale FIFO-Ergebnisse und explizite Bewertungs-/Renditegrenzen.
- Import: Datei lesen, Vorschau und Fehler prüfen, dann lokal übernehmen.

Es gibt keine Livekurse in der Web-App. Manuell eingetragene Kurse werden vom
Server nicht beim Broker verifiziert. Eine neu gesetzte Uhrzeit verwandelt
einen alten Kurs nicht in einen aktuellen Kurs. Der Standardkalender erlaubt
Paper-Vorschläge/Fills nur während regulärer Xetra-Zeiten. Sonntag oder
Handelsfeiertag ist daher eine gewollte Sperre. Euro-Simulation und historische
Analyse können unabhängig von Handelszeiten laufen.

## Konfiguration über Python

Die bewusst kleine CLI konfiguriert Host, Port, Datenpfad und Preview-Origin.
Für andere Paper-Limits in einer eigenen lokalen Integration `PaperEngine`
instanziieren. Diese Einstellungen sind nicht vom Browser überschreibbar:

```python
from daytrader.engine import PaperEngine, TradingCalendar
engine = PaperEngine('privat/paper.sqlite3', initial_cash='10000.00',
                     fee='1.00', slippage_bps='5', max_position_eur='5000',
                     max_loss_eur='100', max_spread_bps='100',
                     max_quote_age_seconds=120)
```

Eine Gebühr gilt je Kauf oder Verkauf. Verlust am geplanten Stop enthält
beide Gebühren und Slippage; die Stop-Ausführung wird nicht automatisch
simuliert. Limits reservieren kein Kapital für offene Vorschläge. Erst der
Fill bucht; dann werden Cash, Position, Kursalter und Limits erneut geprüft.
Ein Vorschlag kann genau einmal gebucht werden. Die Fingerabdruckprüfung
verhindert unbemerkte Änderungen gespeicherter Vorschlagsparameter.

`TradingCalendar` lässt ausdrücklich konfigurierte Handelsplätze, Jahre,
Öffnungs-/Schlusszeiten und Schließtage zu. Die mitgelieferte Xetra-Zeit ist
keine Behauptung zu LS Exchange oder sämtlichen Trade-Republic-Produkten.
Sonderaussetzungen müssen manuell gepflegt werden. US-Tools haben eigene
NYSE-Kalender; diese werden nicht mit Xetra vermischt.

## Read-only Depot und Importe

Siehe [Importbeschreibung](IMPORT.md). `SnapshotDepot(path).snapshot()` liest
einen expliziten lokalen JSON-Snapshot. `TradeRepublicReadOnlyDepot` akzeptiert
einen vom Aufrufer bereitgestellten Lesetransport und sendet ausschließlich
fest definierte Portfolio-/Cash-Payloads. Es gibt keine SDK-Instanz, generische
Request-Route, PIN-Eingabe oder Anmeldung in der App. Die Weboberfläche nutzt
`ImportStore`, keine direkte Brokerverbindung.

Der optionale Dienst `daytrader.tr_sync` nutzt diese Grenze für periodisches
Lesen; Einrichtung und manuelle Sitzungserneuerung stehen in [TR_SYNC.md](TR_SYNC.md). Niemals die vollständige pytr-
oder trclient-API als Agentenwerkzeug exponieren. Näheres zur Prüfung und zu
Session-Risiken: [Trade-Republic-Review](TRADE_REPUBLIC_REVIEW.md).

## HTTP-API

Alle Antworten sind JSON, außer den drei festen Webdateien. Fehler enthalten
`{"error":"..."}`. JSON-Beträge sind Dezimalstrings mit Punkt; die Oberfläche
formatiert deutsch. HTTP-Anfragen sind auf 2 MiB begrenzt. Die API führt weder
Shellbefehle noch frei wählbare Python-Module aus.

| Methode / Pfad | Zweck |
| --- | --- |
| `GET /api/dashboard` | Paper, Depot, Vorschläge, Marktstatus, elf Skills, CSRF-Token |
| `POST /api/proposals` | EUR-Paper-Vorschlag validieren und lokal speichern |
| `POST /api/paper/fill` | `{proposal_id}` genau einmal lokal simulieren |
| `POST /api/analyze` | Historische Offline-Analyse `{setup,at,level,stop_rule,target_r}` |
| `POST /api/simulate` | `{returns,bid,ask,quantity,fee,slippage_bps,paths,steps,seed}` |
| `POST /api/import/preview` | `{filename,content,decimal_locale,timezone,assume_eur}` |
| `POST /api/import/commit` | Geprüften Import mit `{token}` übernehmen |
| `GET /api/export` | Paper, Vorschläge und Depot als JSON herunterladen |

POST benötigt `Content-Type: application/json` und `X-CSRF-Token` aus der
aktuellen Dashboard-Antwort. Nach Serverneustart Oberfläche neu laden.
Keine Cross-Origin-Freigaben. Nur feste statische Dateien werden ausgeliefert;
Datenbanken, Konfiguration und Quellcode sind nicht über Dateipfade abrufbar.

Vorschlag-Felder:

```json
{
  "isin": "DE0007164600", "name": "SAP", "side": "buy",
  "quantity": "2", "currency": "EUR", "venue": "XETRA",
  "bid": "100.00", "ask": "100.10",
  "quote_at": "2026-12-07T10:00:00Z", "stop": "98.00", "target": "105.00"
}
```

Das ist ein historisches Beispiel; es wird heute wegen Kursalter abgelehnt.
`side: sell` kann nur gehaltene Paper-Stücke schließen, ohne Stop/Ziel.
Es existieren keine Live-Order-/Login-Endpunkte.

## Eigener Server und Hintergrunddienste

Für unabhängigen Dauerbetrieb die [iPhone-Installationsanleitung](IPHONE_INSTALL.md)
verwenden. Docker-Konfiguration, HTTPS, Neustarts, Secret-Dateien und Backups
sind dort vollständig beschrieben. Sie benötigen keine Codex-Verbindung.
Die Originalwerkzeuge bleiben unverändert. Live-Markt-/News-Daten werden nur
im Produktions-Worker gelesen; die persönliche Demo bleibt vollständig fiktiv.

Neue geschützte Endpunkte: `GET /api/operations`, `POST /api/settings`,
`POST /api/emergency-stop`, `POST /api/skills/run`. Anmeldung über
`POST /api/login`, Abmeldung über `POST /api/logout`. Alle Änderungen außer
Login benötigen Sitzung und CSRF-Token. `/api/health` ist öffentlich und gibt
ausschließlich `{"ok":true}` aus.
