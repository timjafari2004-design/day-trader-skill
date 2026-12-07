# Selbstständige Marktüberwachung und optionale KI

Der separate Python-Prozess läuft auf einem dauerhaft eingeschalteten Server
unabhängig vom Browser. Er liest öffentliche Marktdaten und Nachrichten,
protokolliert Datenalter und Fehler und erstellt ausschließlich Hinweise zum
manuellen Prüfen. Er platziert keine Orders, bucht keine Paper-Fills und
interpretiert keine KI-Ausgabe als Orderfreigabe. Die elf ursprünglichen
Python-Werkzeuge bleiben unverändert.

## Start und Laufzeit

```bash
# Ein Durchlauf mit erfundenen Daten; keine Netzwerk-/API-Kosten:
python3 -m daytrader.monitor --data-dir .local-data --once --offline

# Öffentliche Daten kontinuierlich lesen; KI bleibt zunächst deaktiviert:
python3 -m daytrader.monitor --data-dir .local-data --allow-network
```

Ohne `--allow-network` und ohne `--offline` meldet der Worker eine fehlende
Netzwerkfreigabe und sendet keine Anfrage. `--once` beendet ihn nach einem
Durchlauf. `--interval 300` ist ein optionaler fester CLI-Override; ohne ihn
wird `poll_seconds` aus den Betriebseinstellungen vor jedem Durchlauf gelesen.
Erlaubt sind mindestens 60 Sekunden; Standard sind 300. Netzwerkzeiten kommen
zum Warteintervall hinzu. SIGTERM/SIGINT beendet ihn nach laufender Anfrage
bzw. dem aktuellen Instrument. Es gibt keine Überwachungsschleife im Browser.

Für tatsächlichen 24/7-Betrieb den separaten Dienst mit Neustartregel und
persistentem Datenvolume betreiben, siehe Deployment-Anleitung. Ein schlafender
Laptop bietet keinen 24/7-Betrieb. Der Worker schreibt atomar
`monitor-heartbeat.json` mit numerischem UTC-Zeitstempel, Zustand und
`poll_seconds`. Ein aktueller Heartbeat zeigt, dass der Prozess arbeitet;
Zustand und Kursalter zeigen zusätzlich, ob Daten verfügbar sind.

## Quellen und Analysen

Die Watchlist erlaubt 1–10 reguläre Ticker. Es werden ausschließlich feste
HTTPS-Endpunkte auf `query1.finance.yahoo.com` und `feeds.finance.yahoo.com`
aufgerufen: je Instrument ein 3-Monats-Tageschart und ein Nachrichten-RSS-Feed.
Weiterleitungen werden abgelehnt. Pro Anfrage gelten acht Sekunden Timeout
und maximal 1 MiB Antwort. Fehler führen zu einem sichtbaren Status, keinem
stillen Wechsel auf eine unbekannte Quelle. Bei einem RSS-Ausfall bleibt eine
verfügbare Kursanalyse als Teilergebnis erhalten.

Der unveränderte Scanner parst die heruntergeladenen Charts. Seine ursprünglichen
Tagesregeln bestimmen unter anderem 20-Tage-Ausbruch, Bull Flag, MA20 und RSI.
Die Auswahl abgeschlossener Tageskerzen nutzt die von Yahoo angegebene
Handelsplatz-Zeitzone und das Ende der aktuellen Sitzung. Fehlt deren Ende,
wird die heutige Kerze vorsichtshalber ausgelassen. NYSE-Zeiten werden nicht
auf deutsche Aktien übertragen. Bei weniger als 30 abgeschlossenen Tageskerzen
erscheinen lediglich beschreibender Trend/RSI und kein erfundenes Setup.

Das unveränderte Nachrichtenmodul liest, taggt und dedupliziert RSS-Titel.
Es werden höchstens fünf Hinweise der letzten drei Tage je Instrument angezeigt.
Artikel werden nicht automatisch geöffnet: Schlagzeilen bleiben ungeprüfte
Hinweise und werden nicht als bestätigte Unternehmensmeldung dargestellt.
Kurswährungen bleiben erhalten. Eine fehlende Währung oder Handelsplatz-Zeitzone
ist ein Fehler, keine EUR-Annahme. Quotes über 15 Minuten alt oder mehr als
eine Minute in der Zukunft erlauben weder neue Prüfvorschläge noch KI-Eingaben.
Yahoo ist inoffiziell und kann trotzdem verzögert sein; der Worker verifiziert
keinen handelbaren Brokerkurs.

Ein Prüfvorschlag enthält Signal, Ticker, Währung, Kurs und Kurszeitpunkt.
Er enthält ausdrücklich keine erfundene ISIN und keine ausführbare Order.
ISIN, Handelsplatz, Bid/Ask, Spread, Gebühren, Depotbestand und Risikoplan sind
vor manueller Ausführung gesondert zu prüfen. Gleiche Tages-/Symbol-/Signal-
Kombinationen werden persistent dedupliziert. Der Not-Aus lässt lesendes
Monitoring und Heartbeat weiterlaufen, pausiert aber neue Vorschläge und
KI-Aufrufe. Bereits abgesendete Anfragen lassen sich damit nicht rückrufen.

## OpenAI optional einschalten

Die KI ist standardmäßig aus. Der Worker benötigt ein ausschließlich
serverseitiges Secret, bevorzugt `OPENAI_API_KEY_FILE` als Dateipfad, alternativ
`OPENAI_API_KEY` als Umgebungsvariable. Der Schlüssel gehört weder ins Dashboard,
in die Datenbank noch ins Repository. Das Secretfile hat Vorrang. Ein fehlendes
Secret führt zu einem Status und keiner Budgetreservierung.

Mit eingerichtetem Schlüssel und aktivierter Einstellung `ai_enabled` ruft
der Worker ausschließlich `https://api.openai.com/v1/responses` auf. Er sendet
einen kleinen, ausdrücklich zusammengestellten Ausschnitt öffentlicher
Ticker-/Kurs-/Signal-/Titel-Daten, keine Depotbestände, Kontostände, persönlichen
Transaktionen oder Sessiondaten. Fremdinhalte gelten als unvertrauenswürdige
Daten. Die Anfrage enthält keine Tools, `tool_choice: none`, `store: false`
und höchstens 300 Ausgabetokens. Es werden keine Folgebefehle aus der Antwort
ausgeführt. Der öffentliche Eingabetext ist auf 6.000 UTF-8-Bytes begrenzt.

Freigegebene Modelle sind `gpt-4.1-mini` und `gpt-4o-mini`. Standard ist
`gpt-4.1-mini`. Pro UTC-Tag sind zunächst höchstens vier Aufrufe und 0,05 USD
lokales KI-Budget eingestellt. Ein inhaltsbasierter, persistenter Hashcache
verhindert denselben Aufruf am selben Tag auch bei parallelen Workern,
Neustarts oder einer zuvor unklar fehlgeschlagenen Anfrage. Die Einstellungen
können durch den Betreiber verändert werden; Standardlimits sind kein
unveränderliches Anbieterlimit.

Vor jeder Anfrage reserviert eine SQLite-Transaktion eine konservative
Obergrenze aus Eingabe-UTF-8-Bytes plus 2.048 Tokens Sicherheitsaufschlag und
300 möglichen Ausgabetokens. Die Reservierung zählt sofort gegen Aufruf- und
USD-Tageslimit. Nach erfolgreicher Antwort wird anhand gemeldeter Tokens und
konfigurierter Preise abgerechnet. Bei Timeout, unklarer Antwort oder Fehler
bleibt der vollständige reservierte Betrag konservativ angerechnet, weil
Kosten entstanden sein können. Es gibt keinen automatischen API-Retry.
Nach einem Prozessabbruch bleiben offene Reservierungen budgetwirksam.

Die Preisannahmen sind konfigurierbar. Referenzpreise wurden am 07.12.2026
gegen die offiziellen Dokumente geprüft:

| Modell | Eingabe / 1 Mio. Tokens | Ausgabe / 1 Mio. Tokens |
| --- | ---: | ---: |
| gpt-4.1-mini | 0,40 USD | 1,60 USD |
| gpt-4o-mini | 0,15 USD | 0,60 USD |

Einstellungen unter diesen Referenzpreisen sperren neue KI-Anfragen. Preise
können sich ändern; vor Aktivierung und nach Anbieteränderungen prüfen.
Cached-Input-Rabatte werden nicht zur Budgetplanung benötigt. Die lokale
Kostentabelle ist eine nachvollziehbare Schätzung und Budgetkontrolle nach
diesen Preisannahmen, keine verbindliche OpenAI-Rechnung. Abweichende künftige
Preise oder vom Anbieter gemeldete Nutzung können tatsächliche Kosten
verändern. Für eine zusätzliche Begrenzung ein passendes Projektbudget im
Anbieter-Konto verwenden. Server-, Domain- und Backupkosten laufen getrennt
von der OpenAI-Tokenabrechnung.

Quellen:
[Responses API](https://developers.openai.com/api/reference/resources/responses/methods/create),
[GPT-4.1 mini](https://developers.openai.com/api/docs/models/gpt-4.1-mini),
[Preise](https://developers.openai.com/api/docs/pricing).
