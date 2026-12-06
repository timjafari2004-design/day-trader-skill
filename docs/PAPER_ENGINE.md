# EUR-Paper-Konto und Risikoprüfungen

`daytrader/engine.py` ist eine separate Standardbibliothek-Komponente für Python
3.11+. Sie hat keinen Netzwerkclient und kann keine Brokerorder senden.
`PaperEngine` speichert ausschließlich ein virtuelles Konto in lokalen,
präfixierten SQLite-Tabellen (`paper_*`). Ein importiertes echtes Depot ist
keine Quelle für virtuelles Guthaben und wird von dieser Komponente nie geändert.

## Beispiel

```python
from daytrader.engine import PaperEngine

engine = PaperEngine("data/paper.sqlite3")
proposal = engine.propose({
    "isin": "DE0007164600",
    "name": "SAP",
    "side": "buy",
    "quantity": "2",
    "bid": "100.00",
    "ask": "100.10",
    "currency": "EUR",
    "venue": "XETRA",
    "quote_at": "2026-12-07T10:00:00+01:00",
    "stop": "98.00",
    "target": "105.00",
}, now="2026-12-07T10:00:00+01:00")
# Ausdrückliche virtuelle Ausführung, kein Brokeraufruf:
result = engine.fill(proposal["id"], now="2026-12-07T10:00:01+01:00")
```

Das Beispiel verwendet erfundene EUR-Kurse und einen festen Testzeitpunkt.
In der Anwendung darf der aktuelle Zeitpunkt nicht vom Browser als Ersatz
für die Serverzeit gesetzt werden. Kurs und Kurszeitpunkt sind vom Nutzer
bzw. vom getrennten Datenadapter zu liefern. Fremdwährungen werden verweigert;
ein USD-Kurs wird durch eine EUR-Anzeige niemals zum EUR-Kurs.

## Grenzen und Ausführung

- Standardkonto: 10.000 EUR, 1 EUR pro Transaktion, keine Slippage.
  Diese Gebühr ist ein **konfigurierbarer Modellwert**, keine Aussage über
  aktuell gültige Brokerkonditionen. `fee` gilt pro Kauf und pro Verkauf.
- Standardlimits: 5.000 EUR je Position, 100 EUR geplanter Verlust je Kauf,
  maximal 100 Basispunkte Geld-Brief-Spread. Keine Margin und keine Shorts.
- `slippage_bps` verschlechtert Käufe über den Briefkurs und Verkäufe unter
  den Geldkurs. Kurswerte werden auf sechs Nachkommastellen gerundet,
  Geldbuchungen kaufmännisch auf Cent. Null-Gegenwerte werden abgelehnt.
- Beim Kauf muss `Stop < Geldkurs ≤ Briefkurs < Ziel` gelten; das Ziel muss
  auch oberhalb des um Slippage verschlechterten Ausführungskurses liegen.
  Das Verlustlimit umfasst den modellierten Stopverkauf und beide Gebühren.
  Ein Stop kann bei Kurslücken trotzdem schlechter ausfallen. Das Konto
  überwacht Stops nicht automatisch und führt keine automatischen Verkäufe aus.
- Kurse dürfen höchstens 120 Sekunden alt sein und höchstens fünf Sekunden
  in der Zukunft liegen. Bei virtueller Ausführung werden Zeit, Limits,
  Guthaben und Bestände erneut geprüft. Änderungen relevanter
  Ausführungsparameter erfordern einen neuen Vorschlag.
- Eine ID kann nur einmal virtuell ausgeführt werden. Ein SQLite-Schreiblock,
  eindeutige Ausführungsreferenzen und eine Transaktion schützen auch vor
  parallelen Doppelklicks. Der Fingerprint erkennt geänderte Vorschlagsdaten.
- Euro-Beträge werden als Dezimal-Strings ausgegeben. Die Eingabevalidierung
  begrenzt Werte, Textlänge und Exponenten, einschließlich `NaN`/`Infinity`.

## Handelskalender

Der Standard ist **Xetra**, Montag bis Freitag von 09:00 bis ausschließlich
17:30 Uhr in `Europe/Berlin`, einschließlich Zeitumstellung. Konfiguriert
sind die Jahre 2025, 2026 und 2027. Unbekannte Jahre oder Handelsplätze werden
verweigert. Geschlossen sind Neujahr, Karfreitag, Ostermontag, 1. Mai,
24./25./26. und 31. Dezember sowie Wochenenden.

Das ist ein lokaler Regelkalender, kein aktueller Börsenkalenderdienst.
Sonderaussetzungen müssen ergänzt werden. Er bildet **nicht** die erweiterten
LS-Exchange-Handelszeiten bei Trade Republic ab. Ein anderer Handelsplatz
braucht eine ausdrücklich konfigurierte `TradingCalendar`-Instanz mit
Handelsfenster, Zeitzone, freigegebenen Jahren und vollständiger Feiertagsliste.
Eine übergebene `holidays`-Liste ersetzt die Standardliste vollständig.

## Performance

Kaufgebühren erhöhen die FIFO-Anschaffungskosten. Verkaufserlöse werden um
Verkaufsgebühren reduziert, Restkosten anteilig auf Cent fortgeschrieben.
Realisierter und unrealisierter Gewinn ergeben zusammen den Gesamtgewinn.
Ein- und Auszahlungen werden gesondert erfasst; sie sind kein Gewinn.

Mit gültigen aktuellen EUR-Kursen bewertet `snapshot(quotes=...)` offene
Positionen zum Geldkurs. Ohne gültigen Kurs verwendet es den letzten
virtuellen Kaufkurs und kennzeichnet jede Ersatzbewertung ausdrücklich.
Künftige Verkaufsgebühren sind im offenen Marktwert nicht abgezogen.

`return_on_contributions_pct` ist Gewinn geteilt durch die Summe positiver
Einzahlungen. Diese einfache Kennzahl ist weder zeitgewichtete Rendite (TWR)
noch interner Zinsfuß (IRR). Es gibt ohne historische Marktwertreihe keine
belastbare Drawdown- oder Sharpe-Kennzahl. Steuern sind nicht modelliert.

## Simulation

`simulate()` zieht mit festem Seed aus ausdrücklich gelieferten historischen
periodischen Renditen (z. B. `0.01` für +1 Prozent). Benötigt werden mindestens
zwei Werte sowie Geld-/Briefkurs. Gebühren und Slippage gelten auf Hin- und
Rückweg. Die Ausgabe zeigt 5./50./95. Perzentil des Nettogewinns, Mittelwert und
Anteil positiver Pfade. Maximal eine Million Ziehungen sind zulässig.

Unabhängiges Resampling verliert zeitliche Abhängigkeiten. Intrabar-Verläufe,
Stop-/Ziel-Reihenfolge, Sonderereignisse und Steuern sind nicht modelliert.
Die Ausgabe ist eine Simulation, keine Vorhersage. Für die ursprüngliche
strategiespezifische Intraday-Time-Machine bleiben deren Skripte erhalten.

## Tests

```sh
python -m unittest discover -s tests -p test_engine.py -v
```

Die Tests prüfen ISIN-Prüfziffern, Handelskalender einschließlich DST,
Zeitgrenzen, EUR-/Spread-/Stop-/Cash-/Positionsregeln, FIFO-Centbilanz,
Gebühren/Slippage, erneute Prüfung bei Ausführung, parallele Ausführung,
Fingerprints, Exponentengrenzen und reproduzierbare Simulationen offline.
