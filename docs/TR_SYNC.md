# Lesende Trade-Republic-Synchronisation

Für einen ersten echten Abruf ohne Server und ohne gespeicherte Zugangsdaten
nutze den separaten [lokalen iPhone-Test](TR_IPHONE_LOCAL.md). Er ergänzt die
reguläre Anmeldung/2FA, Session-Erneuerung und paginierte Transaktionen. Der
hier beschriebene bestehende Server-Worker bleibt ein reiner Snapshot-Leser
ohne eigene Sitzungserneuerung und ohne Transaktionshistorie.

Der optionale Prozess `python3 -m daytrader.tr_sync` liest echte Depotbestände und Cash über die **inoffizielle** Trade-Republic-WebSocket-Schnittstelle. Er schreibt einen normalisierten lokalen EUR-Snapshot. Er besitzt keinen Login-, Session-Refresh-, Order-, Storno-, Sparplan- oder Auszahlungsweg. Er benötigt keine OpenAI-Verbindung. Die Webanwendung erhält ausschließlich die Snapshot-Datei, niemals Cookies, PIN, Telefonnummer oder Depotnummer.

Der Prozess kann auf einem unabhängigen Linux-Server dauerhaft laufen. Eine abgelaufene Broker-Sitzung kann er ausdrücklich **nicht selbst erneuern**. Insbesondere kann `tr_session` sehr kurzlebig sein. Unbeaufsichtigter Serverbetrieb ist deshalb keine Zusage über eine ununterbrochen verfügbare Broker-Sitzung. Eine Erneuerung muss außerhalb der Webanwendung durch den Kontoinhaber erfolgen. Der Worker lädt die Session-Datei bei jedem Durchlauf neu. Bei Fehlern bleibt der letzte erfolgreiche Snapshot mit seinem ursprünglichen Zeitstempel erhalten; er darf nicht als aktueller Depotstand dargestellt werden.

## Sicherheitsgrenze

* Fester TLS-Endpunkt: `wss://api.traderepublic.com`, Standard-Zertifikats- und Hostnamenprüfung und keine konfigurierbaren Ziel-URLs. Die Proxy-Konfiguration der Umgebung bleibt über den Standard des WebSocket-Clients aktiv; der Worker deaktiviert oder umgeht sie nicht.
* Nach dem festen Protokoll-Handshake werden ausschließlich `compactPortfolioByType` mit der eingerichteten Depotnummer sowie `cash` abonniert und wieder abbestellt. Eine zweite exakte Payload-Prüfung weist andere Nachrichtentypen vor dem Senden ab. Neue Abonnements müssen mit einem vollständigen JSON-Datenstand beginnen; Fehler, unbekannte Formate und unerwartete Deltas werden nicht geraten.
* Es wird ausschließlich das vorhandene `tr_session`-Cookie gesendet. `tr_refresh`, PIN und beliebige Header aus der Datei werden nicht übertragen. Die Session-Datei muss eine reguläre Datei mit Besitzerrechten 0600 oder 0400 sein; Symlinks, falsche Cookie-Domains, unsichere Attribute, Header-Steuerzeichen und bereits abgelaufene Cookies werden abgelehnt.
* Der Web-Container bekommt weder die Secret-Mounts noch das optionale WebSocket-Paket. Der Sync-Prozess schreibt nur den Snapshot und einen Status. Ausgabe und Session-Secret dürfen nicht dieselbe Datei sein. Snapshots werden atomisch mit Modus 0600 ersetzt. Keine Secrets oder Broker-Antworten erscheinen in Logs und Statusmeldungen.
* Dies ist eine **anwendungsseitige Lesebeschränkung**, keine vom Broker erteilte Berechtigung mit ausschließlich lesenden Rechten. Ein entwendetes Session-Cookie kann außerhalb dieses Programms weiterreichende Befugnisse haben. Containertrennung, Dateirechte und die Beschränkung des Secrets auf den Worker bleiben erforderlich.

Die Protokollgrundlage wurde in `abuaz01/trclient` am Commit `3b4892e6883272c8599b05567d8c005a7fdac27d` geprüft; siehe [Quellcode- und Sicherheitsprüfung](TRADE_REPUBLIC_REVIEW.md). Der Worker importiert weder dieses SDK noch pytr. Seine einzige optionale Laufzeitabhängigkeit ist **`websockets==15.0.1`**. Die normale Anwendung bleibt ohne dieses Paket startbar.

## Session außerhalb der Anwendung einrichten

Es werden keine Broker-Zugangsdaten in Chat oder Web-UI eingegeben. Eine mögliche manuelle Einrichtung ist die separat installierte, oben geprüfte trclient-CLI. Diese Bibliothek besitzt selbst auch Handelsfunktionen und gehört deshalb ausschließlich in eine getrennte lokale Administrationsumgebung, niemals in den Web-Container oder an einen Agenten.

Beispiel für eine eigene Administrations-Virtualenv auf dem Server; die Befehle werden vom Kontoinhaber ausgeführt:

```bash
umask 077
python3 -m venv /srv/daytrader/tr-login
/srv/daytrader/tr-login/bin/pip install 'trclient @ git+https://github.com/abuaz01/trclient.git@3b4892e6883272c8599b05567d8c005a7fdac27d'
mkdir -p /srv/daytrader/secrets/trclient
chmod 700 /srv/daytrader/secrets /srv/daytrader/secrets/trclient
TR_SESSION_STORE=file TR_SESSION_DIR=/srv/daytrader/secrets/trclient TR_CONFIG_FILE=/srv/daytrader/secrets/trclient/config.json /srv/daytrader/tr-login/bin/trclient login --force
```

Die CLI fragt Telefonnummer und PIN im Terminal ab; die PIN wird nicht gespeichert. Eine Bestätigung in der Trade-Republic-App bzw. ein Authenticator-Code kann erforderlich sein. Keine `buy`, `sell`, `cancel` oder sonstigen Handelsbefehle ausführen. Die Session-Datei `session-<Telefonziffern>.json` liegt anschließend im eingestellten Verzeichnis. Der Erfolgstext der geprüften CLI erwähnt unabhängig vom gewählten Store den Keychain; maßgeblich ist hier der explizite FileStore. Keine Verbose-/Debuglogs aktivieren und die Session-Datei nicht in Git übernehmen.

Die Datei hat unter anderem dieses Schema; die folgenden Werte sind Platzhalter:

```json
{"version":1,"device_id":"extern-verwaltet","cookies":[{"name":"tr_session","value":"VORHANDENES-SESSION-COOKIE","domain":".traderepublic.com","path":"/","secure":true,"expires":1900000000}]}
```

Das `expires`-Feld stammt unverändert aus der echten Session. Es darf nicht verlängert oder erfunden werden. Die originale Cookie-Liste darf weitere Cookies enthalten; der Leser ignoriert sie. Eine Datei mit nur `tr_refresh` genügt nicht. Der JSON-Export muss lokal bleiben und nur für den Sync-Benutzer lesbar sein. Die Depotnummer kann aus der eigenen Kontoverwaltung übernommen und separat als owner-only Textdatei bereitgestellt werden. Sie wird nicht im Snapshot veröffentlicht.

Bei Docker werden die Session-Datei und die Datei mit der Depotnummer ausschließlich an den optionalen Sync-Dienst read-only gemountet. Docker-Secret-Mounts mit Standardmodus 0444 werden vom Worker absichtlich abgelehnt; der tatsächliche Modus und die UID müssen mit dem unprivilegierten Sync-Benutzer übereinstimmen. Nach dem atomischen Ersetzen einer einzeln eingebundenen Secret-Datei den Sync-Container neu erstellen, damit der Mount die neue Datei sieht. Die Anmeldungsumgebung kann nach der Einrichtung beendet werden.

## Einzelner lesender Abruf

Im isolierten Worker-Environment zunächst die optionale Abhängigkeit installieren, beispielsweise in einer eigenen Virtualenv oder dem dafür vorgesehenen Container-Image:

```bash
python3 -m pip install 'websockets==15.0.1'
python3 -m daytrader.tr_sync --session-file /run/secrets/tr_session --account-file /run/secrets/tr_account --output /data/tr-readonly.json --confirm-eur --once
```

`--confirm-eur` ist eine explizite Erklärung des Betreibers, dass die exportierten Depotpositionen in EUR bewertet werden. Eine ISIN belegt keine Kurswährung. Die Cash-Antwort wird zusätzlich strikt auf EUR geprüft. Fremdwährungen und unbekannte Schemas führen zum Abbruch. Der Leser erfindet weder Fremdwährungsumrechnungen noch fehlende Einstandskurse oder handelbare Kurse.

Alternativ stehen `TR_SESSION_FILE` und `TR_ACCOUNT_NUMBER` als Umgebungsvariablen zur Verfügung. Für die Depotnummer ist ein Secret-Datei-Mount gegenüber einem Kommandozeilenargument vorzuziehen. Der Sync-Benutzer benötigt Leserechte auf die Secrets und Schreibrechte nur auf den Ausgabeordner.

## Wiederholter Betrieb und Ausgabe

```bash
python3 -m daytrader.tr_sync --session-file /run/secrets/tr_session --account-file /run/secrets/tr_account --output /data/tr-readonly.json --confirm-eur --interval 300
```

Das Intervall beträgt mindestens 300 Sekunden. `--once` endet nach einem Durchlauf mit Exitcode 0 bei Erfolg oder 1 bei Fehler. Der wiederholte Betrieb erholt sich beim nächsten Durchlauf von vorübergehenden Lese-/Netzwerkfehlern und einer extern erneuerten Session-Datei. Er führt keine zusätzliche Anmeldung und keine Authentifizierungswiederholung aus.

* `/data/tr-readonly.json`: normalisierter Snapshot mit `as_of`, EUR-Cash, ISIN, Stückzahl und Einstandskurs. Die Positionskurse und Marktwerte fehlen bewusst, wenn die Portfolio-Antwort keine solche Bewertung liefert. Das ist keine handelbare Echtzeit-Kursquelle. Eine vollständige Transaktionshistorie kommt weiterhin aus dem separaten Import.
* `/data/tr-readonly.status.json`: `state`, Prüfzeitpunkt und letzter Erfolg dieses Worker-Laufs sowie eine generische Diagnose. Ein Fehler ersetzt den letzten erfolgreichen Snapshot nicht. Nach einem Neustart kann `last_success` zunächst unbekannt sein; maßgeblich bleibt `as_of` im vorhandenen Snapshot.

Der Snapshot-Ordner wird für die Webanwendung **nur lesbar** eingebunden. Zugang zur Ansicht setzt weiterhin die eigene App-Anmeldung voraus. Depotdaten werden nicht an OpenAI oder andere Analyseanbieter weitergegeben. Für Sicherungen den Ausgabeordner verschlüsselt sichern; Session-Secrets nicht in allgemeine Backups/Logs aufnehmen.

## Prüfung und noch notwendiger Live-Nachweis

```bash
python3 -m unittest discover -s tests -p test_tr_sync.py -v
```

Die Offline-Prüfungen belegen die zwei exakten Lese-Payloads, Ablehnung von Order-/Storno-/unbekannten Payloads, TLS-Konfiguration, Nichtübertragung von Refresh-Tokens, Dateirechte, Cookievalidierung, Schemafehler, atomare Ausgaben und das Erhalten alter Snapshots bei Fehlern. Es wurden keine echten Sitzungen oder Broker-Konten verwendet. Ohne vom Kontoinhaber lokal eingerichtete Session kann die Funktionsfähigkeit der inoffiziellen API für sein Konto nicht behauptet werden. Den ersten Live-Abruf führt der Kontoinhaber nach Einrichtung mit `--once` aus und prüft Bestand/Cash gegen seine App.
