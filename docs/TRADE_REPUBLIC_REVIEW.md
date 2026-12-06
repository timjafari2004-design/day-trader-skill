# Trade Republic: Quellcode- und Sicherheitsprüfung

Stand: 6. Dezember 2026. Statische Prüfung der unten genannten Revisionen, ohne Anmeldung, PIN, Session-Cookies oder echte Kontodaten. Die Bibliotheken wurden weder installiert noch ausgeführt. Dies ist keine Penetrationsprüfung des Brokers und keine Zusicherung über alle transitiven Abhängigkeiten.

## Geprüfte Quellen und Lizenz

| Projekt | Geprüfter Commit | Version im Quelltext | Lizenz |
|---|---|---|---|
| [abuaz01/trclient](https://github.com/abuaz01/trclient) | `3b4892e6883272c8599b05567d8c005a7fdac27d` | 0.2.0 | MIT, Copyright 2026 trclient contributors |
| [pytr-org/pytr](https://github.com/pytr-org/pytr) | `a2b7b99c9d39b4d8a72a13e880be4dc8deab6b59` | 0.4.11 | MIT, Copyright 2020 marzzzello |

Revision und Lizenz wurden über die GitHub-Branch- und Datei-Endpunkte gelesen. Ausgewertet wurden README, LICENSE, pyproject.toml und die Python-Quelldateien, insbesondere Login, API/Client, Sessions, Portfolio, Transaktionen, Dokumentdownloads und MCP. Die lokalen Auszüge unter `/workspace/research` sind Untersuchungsmaterial und keine Laufzeitabhängigkeiten der Anwendung. Die ursprüngliche MIT-Lizenz des Day-Trader-Projekts bleibt separat erhalten; bei späterer Übernahme von Bibliothekscode müssen auch die jeweiligen Copyright- und MIT-Texte mitgeführt werden.

## Ergebnis und Integrationsentscheidung

Beide Projekte verwenden eine **inoffizielle** Trade-Republic-Schnittstelle. Keines belegt einen vom Broker erteilten, ausschließlich lesenden API-Schlüssel. Dieselben Session-Cookies können auch schreibende Funktionen authentifizieren. Eine lokale Methoden- oder Netzwerk-Allowlist begrenzt die Anwendung, macht ein entwendetes Session-Cookie jedoch nicht zu einem lesenden Zugang.

Für den ersten Ausbau gilt daher: eigene Depot-Schnittstelle, lokale Snapshot-/Transaktionsimporte, keine Broker-Zugangsdaten in Weboberfläche oder Modellkontext und keine Auftragsübermittlung. Ein späterer externer Lesesynchronisierer darf nur konkrete, fest verdrahtete Abfragen anbieten. Der normale App-Prozess benötigt weder trclient noch pytr. Paper Trading und manuell abtippbare Ordervorschläge sind vom echten Depot technisch getrennt.

trclient ist wegen seiner übersichtlichen Trennung von Session, Client und Speicher der geeignetere Ausgangspunkt für einen späteren isolierten Leser. pytr besitzt die deutlich breitere Ereignisnormalisierung und ist als Quelle für ein dokumentiertes Importformat nützlich. Der vollständige MCP-Server von trclient und die vollständige API-Instanz von pytr werden nicht an einen Agenten oder die Oberfläche durchgereicht.

## Konkrete Sicherheitsbefunde

### 1. trclient `read_only=True` ist keine Handelssperre — hoch

[session.py:118–137](https://github.com/abuaz01/trclient/blob/3b4892e6883272c8599b05567d8c005a7fdac27d/src/trclient/session.py#L118-L137) definiert damit lediglich: gespeicherte Cookies verwenden, nicht erneuern und den lokalen Store nicht schreiben. [session.py:443–455](https://github.com/abuaz01/trclient/blob/3b4892e6883272c8599b05567d8c005a7fdac27d/src/trclient/session.py#L443-L455) akzeptiert weiterhin beliebige HTTP-Methoden/Pfade; der WebSocket-Client verwendet dieselben Cookies. [client.py:365–408](https://github.com/abuaz01/trclient/blob/3b4892e6883272c8599b05567d8c005a7fdac27d/src/trclient/client.py#L365-L408) kann nach den separaten Handelsprüfungen eine echte Order senden.

Folge: Das Flag darf in der Anwendung niemals als Sicherheitsgrenze beworben werden. Ein Leser darf weder `place_order`/`buy`/`sell`/`cancel_order` noch `stream(payload)`, `request(method,path)` oder die rohe WebSocket-Instanz exponieren. Unbekannte Abfragetypen müssen vor jeder Netzwerkoperation scheitern. Ein bloßes `TR_TRADING_ENABLED=0` ist als einzige Grenze unzureichend.

### 2. trclient-MCP kann handeln; Bestätigungstoken ist keine Nutzerfreigabe — hoch für diese Aufgabe

[mcp_server.py:1–10](https://github.com/abuaz01/trclient/blob/3b4892e6883272c8599b05567d8c005a7fdac27d/src/trclient/mcp_server.py#L1-L10) beschreibt `preview_order` und `place_order`. Ein einmaliger, kurzlebiger `confirmation_id` bindet die Ausführung an die Vorschau, aber derselbe Agent kann beide Aufrufe ausführen. Der Code implementiert damit keine unabhängige menschliche Zustimmung. `TR_TRADING_ENABLED` wird aus Umgebungsvariablen gelesen ([guard.py:45–65](https://github.com/abuaz01/trclient/blob/3b4892e6883272c8599b05567d8c005a7fdac27d/src/trclient/guard.py#L45-L65)).

Positiv: Standardmäßig Dry Run, zusätzlicher `execute=True`-Schalter, Größen-/Preis-/Tageslimits, ISIN-Prüfung und keine automatische Wiederholung unklarer Orders ([client.py:365–428](https://github.com/abuaz01/trclient/blob/3b4892e6883272c8599b05567d8c005a7fdac27d/src/trclient/client.py#L365-L428)). Das reicht für den geforderten Ausschluss echter Orders dennoch nicht. Orderwerkzeuge und SDK bleiben außerhalb der App.

### 3. pytr bietet zahlreiche schreibende Operationen ohne allgemeinen Lesemodus — hoch

[api.py:979–1133](https://github.com/pytr-org/pytr/blob/a2b7b99c9d39b4d8a72a13e880be4dc8deab6b59/pytr/api.py#L979-L1133) enthält Limit-, Markt- und Stop-Markt-Orders, Orderstorno und Sparplanänderungen. `subscribe(payload)` ist ein generischer Versandweg; der Nachrichtentyp entscheidet über Lesen oder Schreiben. Außerdem existieren `payout` und `confirm_payout` ([api.py:1156–1173](https://github.com/pytr-org/pytr/blob/a2b7b99c9d39b4d8a72a13e880be4dc8deab6b59/pytr/api.py#L1156-L1173)). Deren Vorhandensein belegt die schreibende Oberfläche, nicht ihre heutige Funktionsfähigkeit beim Broker.

Besonders auffällig: Die scheinbar lesende Methode **`savings_plan_parameters(isin)` sendet `{"type":"cancelSavingsPlan",...}`** ([api.py:1075–1076](https://github.com/pytr-org/pytr/blob/a2b7b99c9d39b4d8a72a13e880be4dc8deab6b59/pytr/api.py#L1075-L1076)). Ob der Broker diesen Payload akzeptiert, wurde bewusst nicht ausprobiert. Eine Allowlist allein nach ähnlich klingenden Methodennamen wäre gefährlich; diese Methode bleibt ausgeschlossen.

### 4. Zugangsdaten, Session-Dateien und Debuglogs — mittel bis hoch

trclient speichert standardmäßig Session-Cookies im OS-Keyring, die PIN wird nicht persistiert ([store.py:1–7,48–79](https://github.com/abuaz01/trclient/blob/3b4892e6883272c8599b05567d8c005a7fdac27d/src/trclient/store.py#L1-L79)). Der explizite FileStore verwendet Verzeichnisrechte 0700, Dateien 0600 und atomisches Ersetzen; beim Laden werden Gruppen-/Fremdrechte abgelehnt ([store.py:82–112](https://github.com/abuaz01/trclient/blob/3b4892e6883272c8599b05567d8c005a7fdac27d/src/trclient/store.py#L82-L112)). Das schützt nicht gegen Schadsoftware im selben Benutzerkonto. Keyring-Backend und tatsächliche Rechte müssen auf dem Zielsystem geprüft werden. Temporärpfade sind vorhersehbar und werden nicht mit `O_NOFOLLOW` geöffnet; das Verzeichnis muss deshalb vertrauenswürdig und ausschließlich dem Benutzer zugänglich bleiben.

pytr kann mit `store_credentials=True` Telefonnummer und PIN im Klartext speichern; chmod 0600 erfolgt **nach** Schreiben ([account.py:49–90](https://github.com/pytr-org/pytr/blob/a2b7b99c9d39b4d8a72a13e880be4dc8deab6b59/pytr/account.py#L49-L90)). Cookie-Persistenz erfolgt über MozillaCookieJar ([api.py:187–192,532–535](https://github.com/pytr-org/pytr/blob/a2b7b99c9d39b4d8a72a13e880be4dc8deab6b59/pytr/api.py#L532-L535)); an dieser Schreibstelle gibt es keine zusätzliche Rechteprüfung. Kein Speichern von Zugangsdaten für den Web-Server aktivieren.

pytr schreibt den WAF-Token auf Debug-Niveau ([api.py:396](https://github.com/pytr-org/pytr/blob/a2b7b99c9d39b4d8a72a13e880be4dc8deab6b59/pytr/api.py#L396)) und protokolliert empfangene WebSocket-Nachrichten ([api.py:721–740](https://github.com/pytr-org/pytr/blob/a2b7b99c9d39b4d8a72a13e880be4dc8deab6b59/pytr/api.py#L721-L740)); Konto-Einstellungen werden nach Login auf Debug geschrieben ([account.py:116](https://github.com/pytr-org/pytr/blob/a2b7b99c9d39b4d8a72a13e880be4dc8deab6b59/pytr/account.py#L116)). `utils.py` enthält keine allgemeine Geheimnisredaktion. Debug-Dateien/Supportanhänge sind daher als vertraulich zu behandeln. trclient redigiert bekannte PIN-/Cookie-Muster, jedoch ist ein Regex-Filter keine vollständige Garantie gegen Datenabfluss aus Fremdbibliotheken oder anders formatierten Feldern ([log.py:9–31](https://github.com/abuaz01/trclient/blob/3b4892e6883272c8599b05567d8c005a7fdac27d/src/trclient/log.py#L9-L31)).

### 5. Dokumentdownloads besitzen zusätzliche Angriffsfläche — mittel

trclient trennt authentifizierte API-Downloads von vorab signierten Speicher-URLs und entfernt Downloadlinks aus `Document.public()` — gute Maßnahmen. `_check_url` prüft aber nur HTTPS und einen Host; beliebige HTTPS-Ziele und Weiterleitungen bleiben möglich, und Dateien werden ohne Größenlimit vollständig geladen ([documents.py:138–173](https://github.com/abuaz01/trclient/blob/3b4892e6883272c8599b05567d8c005a7fdac27d/src/trclient/documents.py#L138-L173)). Ein manipuliertes Dokument-Payload kann damit serverseitige Abrufe auslösen. Der Dateiname bereinigt Titel, hängt jedoch einen nicht erneut bereinigten Ausschnitt der Dokument-ID an ([documents.py:52–58](https://github.com/abuaz01/trclient/blob/3b4892e6883272c8599b05567d8c005a7fdac27d/src/trclient/documents.py#L52-L58)); entfernte IDs sind nicht als sichere Pfadbestandteile zu behandeln.

pytr verwendet für Downloads eine FuturesSession mit der Broker-Websession ([dl.py:219–221](https://github.com/pytr-org/pytr/blob/a2b7b99c9d39b4d8a72a13e880be4dc8deab6b59/pytr/dl.py#L219-L221)), übernimmt Dokument-URLs und folgt dem Requests-Verhalten ([dl.py:367–369,483](https://github.com/pytr-org/pytr/blob/a2b7b99c9d39b4d8a72a13e880be4dc8deab6b59/pytr/dl.py#L367-L369)); vor `r.content`-Speicherung wird kein HTTP-Erfolgsstatus geprüft ([dl.py:505–512](https://github.com/pytr-org/pytr/blob/a2b7b99c9d39b4d8a72a13e880be4dc8deab6b59/pytr/dl.py#L505-L512)). Cookie-Domainregeln reduzieren den Versand an Fremdhosts, ersetzen aber keine getrennte Cookie-freie Downloadsession und Zielprüfung.

Die neue Anwendung sollte keine externen URLs aus Importdateien abrufen. Offline-CSV-/JSON-Importe benötigen keine PDF-Downloads. Eine spätere Downloadkomponente braucht eine genaue Host-/Pfad-Allowlist, erneute Prüfung jedes Redirects, Grenzen für Dateigröße/Laufzeit und sichere lokale Dateinamen.

### 6. Browser/WAF und Lieferkette — mittel

pytr kann für WAF-Tokens Chromium mit `--no-sandbox` starten ([api.py:265–270](https://github.com/pytr-org/pytr/blob/a2b7b99c9d39b4d8a72a13e880be4dc8deab6b59/pytr/api.py#L265-L270)). Der geprüfte Stand installiert den Browser bei Fehlern ausdrücklich nicht mehr automatisch. Die alternative AWS-WAF-URL hat eine Hostsuffixprüfung. Für einen späteren isolierten Leser ist der v2-Login ohne Browser vorzuziehen, sofern vom Broker unterstützt; keine automatischen WAF-Umgehungs- oder Paketinstallationsschritte in den Web-Server einbauen.

Beide `pyproject.toml` verwenden überwiegend offene bzw. nur nach unten begrenzte Abhängigkeiten. Eine reine Quelltextprüfung der beiden Projekte belegt nicht die Integrität künftiger PyPI-Versionen oder transitiver Pakete. Für eine spätere Integration sind geprüfte Versionen mit Lockdatei/Hashes und reproduzierbare Installation erforderlich. Im aktuellen App-Ausbau wird keine der beiden Bibliotheken als Abhängigkeit benötigt. Es wurde kein vollständiger CVE-/Supply-Chain-Scan behauptet.

## Depotdaten und präzise Leseschnittstelle

Aus [trclient/client.py:126–164](https://github.com/abuaz01/trclient/blob/3b4892e6883272c8599b05567d8c005a7fdac27d/src/trclient/client.py#L126-L164) ergeben sich mögliche spätere Leseabfragen:

| Zweck | Festes Protokoll |
|---|---|
| Depotnummer ermitteln | `GET /api/v2/auth/account` |
| Bestände | WebSocket `compactPortfolioByType` mit fester `secAccNo` |
| Cash | WebSocket `cash` |
| Timeline | `timelineTransactions` mit validiertem Cursor |
| Detail | `timelineDetailV2` mit validierter Ereignis-ID |
| Instrument/Kurse | fest verdrahtete `instrument`/`ticker`-Abfragen mit geprüfter ISIN/Börse |

Die Authentifizierung bleibt außerhalb der API der Webanwendung. Keine frei wählbaren HTTP-Pfade, Hosts oder WebSocket-Typen, keine Reflection/`getattr` mit Nutzerwerten. Öffentliche Antworten enthalten nur normalisierte Depotdaten, Quellzeitpunkt und Währung; keine Cookies, Kontonummern oder signierten URLs.

pytr/portfolio.py zeigt die aktuellen Bestände in `categories[].positions[]`, mit `isin` (älter `instrumentId`), `netSize` und `averageBuyIn`. Cash ist eine Liste mit `amount` und `currencyId`. Unbekannte oder widersprüchliche Formen sollen als Schemafehler sichtbar werden; keine stillen Nullbestände. Marktwerte mit Kursquelle/-zeit kennzeichnen und fehlende Kurse als fehlend ausweisen. Snapshots ersetzen keine vollständige Transaktionshistorie.

## Tatsächliche Transaktionsformate von pytr

Quelle: [transactions.py:29–39,102–132,187–210](https://github.com/pytr-org/pytr/blob/a2b7b99c9d39b4d8a72a13e880be4dc8deab6b59/pytr/transactions.py#L102-L132), deutsche/englische Übersetzungsdateien und `tests/all_events_test_golden.csv` der geprüften Revision.

* CSV ist standardmäßig UTF-8 mit Semikolon. Deutsche Header: `Datum;Typ;Wert;Notiz;ISIN;Stück;Gebühren;Steuern;ISIN2;Stück2`.
* Englische Header: `Date;Type;Value;Note;ISIN;Shares;Fees;Taxes;ISIN2;Shares2`.
* `format=json` schreibt **JSON Lines**, ein Objekt je Zeile, kein JSON-Array. Auch diese Schlüssel und Transaktionstypen werden lokalisiert.
* `decimal_localization=True` erzeugt landesspezifische Zahlenstrings, beispielsweise `-3.002,8`; sonst numerische Werte bzw. Dezimalpunkt im CSV. Zahlen nicht mit binären Floats weiterverrechnen, sondern als Decimal lesen.
* Die Exportspalte `value` übernimmt den Ereignisbetrag `amount.value`; Gebühren/Steuern sind zusätzliche Informationen. Bei einem vollständigen Netto-Cashflow dürfen sie nicht nochmals vom Cash abgezogen werden. Bruttowert und Einstandskosten müssen nach Typ korrekt rekonstruiert werden. Originalzeile und Importannahmen aufbewahren.
* `Event.from_dict` übernimmt den Offset des Quellzeitstempels ([event.py:367–375](https://github.com/pytr-org/pytr/blob/a2b7b99c9d39b4d8a72a13e880be4dc8deab6b59/pytr/event.py#L367-L375)). Der Export entfernt `tzinfo` **ohne vorherige Umrechnung**. Daher ist eine naive Exportzeit nicht verlässlich Berlin-Zeit. Die Importzeitzone muss explizit dokumentiert/angegeben werden; Original-Offset erhalten, wenn er vorliegt. DST-Mehrdeutigkeiten dürfen nicht stillschweigend aufgelöst werden.
* Es gibt keine Währungsspalte im vereinfachten Transaktionsexport. EUR darf nur als explizite Importannahme gelten. Fremdwährungsdaten brauchen gesonderte Umrechnung und dürfen nicht still als Euro erscheinen.
* Es existieren mehr Ereignisse als Kauf/Verkauf: Dividenden, Ein-/Auszahlungen, Gebühren, Steuern, Zinsen, Depotüberträge, Splits, Spin-offs, ISIN-Tausch, Saveback und Korrekturen. Nicht unterstützte Kapitalmaßnahmen müssen sichtbar abgewiesen oder zur Klärung markiert werden. Keinesfalls den Typ raten oder unbekannte Zeilen unbemerkt weglassen.
* Die vereinfachten Exporte enthalten keine stabile Broker-Ereignis-ID und keine Bid/Ask-Historie. Inhalts-Hashes helfen bei wiederholten Imports, können aber legitime identische Vorgänge nicht eindeutig unterscheiden. Doppelte Zeilen sind deshalb mit Herkunft/Zeilennummer überprüfbar zu machen. Historische Spreads lassen sich aus dem Export nicht rekonstruieren.

## Euro, ISIN, Handelszeiten, Spread und Kosten

Für die eigene Simulation sind exakte Dezimalwerte, ISIN-Prüfziffer, positive Stückzahl und explizite EUR-Währung erforderlich. Kauf zum Ask, Verkauf zum Bid; Gebühren pro Ausführung in beiden Richtungen berücksichtigen. Einen Spread nicht zusätzlich abziehen, wenn bereits mit Bid/Ask gerechnet wird. Slippage separat und nachvollziehbar modellieren. Ein Euro je Order ist eine konfigurierbare Modellannahme, keine Garantie des aktuellen Brokerpreises; Sonderfälle, Sparpläne, Produktkosten und Steuern unterscheiden sich.

Handelszeiten hängen von Instrument und Handelsplatz ab. Ein allgemeines Wochentagsfenster ist nur ein Simulationsprofil, kein verbindlicher Börsenkalender. Feiertage, verkürzte Sitzungen, DST, Datenalter und tatsächlicher Handelsstatus müssen getrennt behandelt werden. Ein Kontosnapshot oder historischer Schlusskurs belegt keine aktuelle Ausführbarkeit. Ordervorschläge zeigen ISIN, Seite, Menge, Limit, Schätzzeitpunkt, Spread, Kosten und offene Annahmen; manuelle Ausführung erfolgt ausschließlich außerhalb dieser Anwendung.

## Verifikation und verbleibende Grenzen

Die angegebenen Stellen wurden statisch gegengelesen. Es wurden keine echten Orders, Stornos, Auszahlungen, Logins oder Session-Refreshes ausgelöst. Der Review verifiziert nicht, dass die inoffizielle API heute für ein bestimmtes Konto funktioniert. Die lokale Schnittstelle kann mit aufgezeichneten/synthetischen Payloads geprüft werden; ein späterer Live-Lesetest verlangt eine separate, lokale Einrichtung mit echten Nutzersitzungen. Auch ein solcher Test würde keine brokerseitige Beschränkung der Cookies auf Lesen herstellen.
