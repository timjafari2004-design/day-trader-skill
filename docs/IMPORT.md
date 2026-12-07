# Trade-Republic-Daten sicher importieren

Die Anwendung liest lokale Exporte. Sie benötigt weder Trade-Republic-PIN noch Telefonnummer, SMS-Code, Cookie oder privaten Schlüssel. Sie sendet keine Orders. Der Depotimport und das Paper-Konto haben getrennte Datenbanken; ein Import verändert kein Paper-Guthaben und kein reales Depot.

## Unterstützte Daten

- Normalisierte CSV mit deutschen oder englischen Spaltennamen, mit Semikolon oder Komma als Trennzeichen. Bei Kommatrennung müssen Dezimal-Kommas regulär in Anführungszeichen stehen.
- JSON-Array oder `{"transactions": [...]}` mit normalisierten Buchungen.
- `pytr`-Transaktionsexporte in Deutsch oder Englisch: CSV und zeilenweises JSON (`jsonl`). Geprüft gegen `pytr/transactions.py`, `pytr/event.py` und die Sprachdateien der im [Quellcodebericht](TRADE_REPUBLIC_REVIEW.md) fixierten Revision.
- Separat: ein expliziter Depot-Snapshot über `SnapshotDepot`, siehe `examples/depot-snapshot.json`.

Die Dateien `examples/tr-transactions.csv` und `examples/pytr-transactions-de.csv` enthalten ausschließlich erfundene Beispieldaten. Die pytr-CSV ist kein Bankkontoauszug und keine offizielle Trade-Republic-API. PDFs, ungeprüfte Roh-Timeline-Ereignisse und beliebige Broker-CSV werden nicht stillschweigend interpretiert.

Normalisierte Pflichtfelder: `date`, `type`, `currency`. Bei Wertpapierbuchungen zusätzlich `isin`, `quantity` und `price` oder `cash`. Für reine Kontobuchungen wird `cash` benötigt. Optional sind `id`, `name`, `fee`, `tax` und bei Eingangsüberträgen `unit_cost`. `cash` ist immer der **signierte Netto-Cashflow inklusive Gebühren und Steuern**. `fee`/`tax` sind nichtnegative, darin bereits enthaltene Informationsbeträge. Bei reinen Kontobuchungen sind Kostenfelder unzulässig; eine Gebührenbuchung verwendet beispielsweise `type=fees`, `cash=-1.00`.

```json
[
  {"id":"funding-1","date":"2026-12-01T09:00:00+01:00","type":"deposit","cash":"10000.00","currency":"EUR"},
  {"id":"buy-1","date":"2026-12-01T10:00:00+01:00","type":"buy","isin":"DE0007164600","name":"SAP SE","quantity":"2","price":"220.00","fee":"1.00","tax":"0.00","cash":"-441.00","currency":"EUR"}
]
```

Das Beispiel belastet 441 EUR; der Bruttokaufwert ist 440 EUR und die Gebühr 1 EUR. Beim pytr-Export ist `Value`/`Wert` bereits der Netto-Cashflow. Dieser Import zieht Kosten kein zweites Mal vom Cash ab. Aus einem Verkauf mit Nettozufluss 97 EUR, Gebühr 1 EUR und Steuer 2 EUR wird ein Bruttoerlös von 100 EUR abgeleitet.

## Währung, Dezimalformat und Zeitzone

Es werden ausschließlich EUR unterstützt. Fremdwährungen werden abgelehnt, nicht umetikettiert. pytr exportiert keine Währungsspalte. Deshalb muss `assume_eur=True` ausdrücklich bestätigen, dass **alle** importierten Beträge in EUR vorliegen. Diese Information lässt sich aus einer ISIN nicht ableiten.

`decimal_locale="de"` bedeutet `1.234,56`; `"en"` bedeutet `1,234.56`. `"auto"` erkennt eindeutige Schreibweisen und lehnt `1.234` oder `1,234` ab, weil diese sowohl Gruppierung als auch Dezimalwert bedeuten können. JSON-Zahlen sind bereits eindeutig, als Texte gespeicherte JSON-Beträge folgen der gewählten Regel. EUR-Cashflows und Kosten benötigen höchstens zwei Nachkommastellen; Stückzahlen höchstens zwölf.

pytr entfernt im Export den Zeitzonen-Offset **ohne vorherige Umrechnung** (`transactions.py`). Die ursprüngliche Zone ist deshalb nicht aus dem Export rekonstruierbar. Bei Zeitstempeln ohne Offset muss `timezone` ausdrücklich angegeben werden, beispielsweise `"UTC"` oder `"Europe/Berlin"`. Die richtige Zone muss zum Original passen. Es gibt keine automatische Annahme. Mehrdeutige und nicht existierende lokale Uhrzeiten während einer Zeitumstellung werden abgelehnt; hierfür ist eine normalisierte Buchung mit explizitem ISO-Offset erforderlich. ISO-Daten mit Offset werden nach UTC normalisiert.

## Vorschau und Übernahme

```python
from pathlib import Path
from daytrader.importer import ImportStore

store = ImportStore("data/depot.sqlite3")
preview = store.preview(
    Path("examples/pytr-transactions-de.csv").read_text(encoding="utf-8"),
    format="csv", decimal_locale="de", timezone="Europe/Berlin", assume_eur=True,
)
if preview["can_commit"]:
    result = store.commit(preview["preview_id"])
    print(result["snapshot"])
else:
    print(preview["errors"])
```

Eine Vorschau ändert das Depotbuch nicht. Eine fehlerhafte Zeile sperrt die gesamte Übernahme. Die Übernahme läuft als einzelne SQLite-Transaktion und prüft die vollständige Historie erneut. Ein negativer Cashbestand oder Verkauf über den vorhandenen Bestand wird abgelehnt. Fehlende Anfangseinlagen und Anschaffungen müssen ergänzt werden; es werden keine Bestände erfunden.

Mit externer `id` werden Buchungen anhand dieser Identität erkannt. Zwei identische Orders mit verschiedenen externen IDs bleiben erhalten; eine bereits vorhandene ID mit geändertem Inhalt wird als Konflikt abgelehnt. Ohne externe ID dient der normalisierte Inhalt als Fingerabdruck. Zwei tatsächlich getrennte, völlig identische Buchungen zur selben Sekunde lassen sich dann nicht unterscheiden. Sie benötigen vor dem Import verschiedene, nachprüfbare IDs. Verschiedene Formate oder geänderte Namen/Notizen können unterschiedliche Fingerabdrücke ergeben; vor Übernahme prüfen.

Erneute Übernahme derselben Vorschau ist gesperrt. Gleichzeitige Übernahmen werden serialisiert. Bis zu 30 Vorschauen liegen lokal in der Depotdatenbank; diese enthalten sensible Finanzdaten. Die Datei erhält Modus `0600`. Eine Datenbank pro Benutzer verwenden, nicht öffentlich veröffentlichen. Das Löschen dieser lokalen Datenbank entfernt das importierte Depotbuch und seine Vorschauen, jedoch keine Bankdaten.

## Buchungsarten und Grenzen

Unterstützt: Kauf/Verkauf, Einlage/Entnahme, Dividende/Zins, Gebühren/Steuern, Gebühren-/Steuererstattung, Zinsbelastung sowie Wertpapierübertrag. Die deutschen und englischen pytr-Bezeichnungen werden zugeordnet. Eingangsüberträge benötigen einen ausdrücklich bekannten `unit_cost`; pytr liefert diesen nicht und solche Zeilen werden bis zur manuellen Normalisierung abgelehnt. Ausgangsüberträge entlasten FIFO-Bestände. Split, Swap, Spinoff und Buchungen mit zweiter ISIN werden sichtbar abgelehnt und niemals übersprungen. Sparpläne und Saveback können als die von pytr bereits getrennt exportierten Kauf-/Einlagebuchungen eingelesen werden; Identität und Vollständigkeit bleiben zu prüfen.

Die Übersicht berechnet Bestände, FIFO-Einstand, realisierte Gewinne, Erträge, Gebühren und Steuern. Als Bewertungsbasis dient ausschließlich der letzte importierte Ausführungskurs je ISIN; das ist **kein aktueller handelbarer Depotkurs**. Die ausgewiesene Gesamtentwicklung ist Eigenkapital minus Nettoeinlagen, keine zeitgewichtete Rendite. Dividenden/Zinsen erscheinen netto. Gebühren-/Steuererstattungen erscheinen als Ertrag; die Kostenfelder zeigen die erfassten Belastungen. Bei Wertpapierüberträgen werden bekannte FIFO-Einstandswerte als Ein-/Ausfluss behandelt, keine damaligen Marktwerte. Für Marktwert-Renditen rund um Überträge ist ein gesonderter Bewertungsverlauf erforderlich.

## Separate, lesende Depot-Schnittstelle

`DepotReader.snapshot()` ist die schmale Schnittstelle. `SnapshotDepot(path)` öffnet eine lokale JSON-Datei ausschließlich lesend und validiert EUR, ISO-Zeitpunkt, ISIN-Prüfziffern, positive Stückzahlen und bekannte Einstandskurse. Kurse dürfen fehlen; dann bleiben Depotwert und unrealisierte Gewinne unbekannt statt als Null zu erscheinen.

`TradeRepublicReadOnlyDepot(fetch, account_number, amounts_in_eur=True)` ermöglicht eine externe Integration über einen injizierten Lesetransport. Es kann ausschließlich diese Payloads ausgeben:

```json
{"type":"compactPortfolioByType","secAccNo":"EXTERNE_DEPOTNUMMER"}
{"type":"cash"}
```

Der Aufruf `snapshot(as_of="2026-12-01T10:00:00Z")` verlangt den tatsächlichen Erfassungszeitpunkt. Das Adapterobjekt hat keine Order-, Storno-, Zahlungs- oder generische Request-Methode. Es importiert weder pytr noch trclient, verwaltet keine Zugangsdaten und wird vom Webserver nicht mit einem Live-Transport verbunden. Das ist eine Begrenzung im Anwendungscode; die inoffiziellen Broker-Zugangsdaten selbst besitzen **keine nachgewiesene serverseitige Nur-Lesen-Berechtigung**. `compactPortfolioByType` liefert keine handelbaren Kurse, deshalb erfindet der Adapter keine Marktwerte. Unbekannte Antwortformate, fehlende Einstandskurse und Fremdwährungs-Cash werden abgelehnt.
