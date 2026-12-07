# Trade Republic nur auf dem iPhone lesen

Dieser Weg benötigt keinen Computer, keinen bezahlten Server und keinen Cloud-Login. Python läuft in der kostenlosen App **iSH** direkt auf deinem iPhone. Telefonnummer, PIN und Freigabecode werden ausschließlich dort verdeckt abgefragt. Sie und die Cookies bleiben nur im Arbeitsspeicher. Sie werden nicht in Dateien gespeichert oder an einen Projektserver, GitHub oder ChatGPT übertragen; allein Trade Republic erhält die für seine reguläre Anmeldung nötigen Eingaben.

Die Verbindung geht vom iPhone direkt zu Trade Republic. Sie erlaubt nur lesende Abfragen von Depot, Guthaben und Transaktionen, keine Orders. Ein echter Depotabruf wurde hier nicht auf einem physischen iPhone getestet; er lässt sich erst durch deine Anmeldung auf deinem Gerät bestätigen.

## 1. Kostenlose App installieren

Installiere [iSH Shell aus dem deutschen App Store](https://apps.apple.com/de/app/ish-shell/id1436902243) und öffne die App. Es erscheint ein Terminal.

## 2. Python vorbereiten

Füge diese Befehle in iSH ein. Sie enthalten keine Zugangsdaten:

```sh
apk update && apk add python3 py3-pip git ca-certificates tzdata
python3 -m pip install --user 'websocket-client==1.8.0'
python3 -c 'import sys, ssl, websocket; print("Python:", sys.version.split()[0]); print("WebSocket:", websocket.__version__)'
```

Die stabile iSH-Version verwendet standardmäßig Alpine 3.14 mit Python 3.9. Der separate lokale Leser unterstützt diese Python-Version. Aktuelle Versionen von `pytr` und `trclient` benötigen neuere Python-Versionen und werden für diesen Ablauf nicht installiert.

Falls eine spätere Alpine-Version beim Installieren `externally-managed-environment` meldet, nutze stattdessen eine virtuelle Umgebung:

```sh
python3 -m venv ~/.venvs/daytrader
. ~/.venvs/daytrader/bin/activate
python3 -m pip install 'websocket-client==1.8.0'
```

Keine TLS-Prüfung und keinen Paketmanagerschutz abschalten.

## 3. Projekt herunterladen

Bei einer neuen Installation:

```sh
mkdir -p ~/code
cd ~/code
git clone --branch codex/openai-paper-trading --single-branch https://github.com/timjafari2004-design/day-trader-skill.git
cd day-trader-skill
```

Falls du diesen Branch bereits in iSH heruntergeladen hast, wiederhole den
Download nicht: `cd ~/code/day-trader-skill && git pull --ff-only`.

## 4. Einen echten Leseabruf starten

```sh
python3 -m daytrader.tr_local
```

Gib Telefonnummer, PIN und Freigabecode nur ein, wenn der Leser sie im iSH-Terminal abfragt. Die Eingaben bleiben unsichtbar. Trage sie nicht in Befehle, Umgebungsvariablen, Dateien oder einen Chat ein.

Bestätige gegebenenfalls die Anmeldung in deiner Trade-Republic-App und kehre anschließend zügig zu iSH zurück. iOS kann iSH beim App-Wechsel oder Sperren des Displays anhalten; dann kann die Anmeldung ablaufen. Bei einer Zeitüberschreitung starte den Befehl neu. TLS-, WAF- oder Protokollfehler sind ein Abbruchgrund; es gibt keinen Umgehungsmodus.

Erst eine erfolgreiche authentifizierte Depotantwort bestätigt die Anbindung. Der Leser zeigt dein echtes Guthaben, ISINs, Stückzahlen und die ersten zehn Einträge des gelesenen Transaktionsausschnitts ausschließlich im lokalen iSH-Terminal. Vergleiche diese Werte selbst mit der Trade-Republic-App. Die anfänglich auf drei Seiten begrenzte Abfrage ist keine vollständige Transaktionshistorie. Zugangsdaten werden nicht angezeigt.

Unterstützt wird die reguläre V2-Freigabe in der TR-App bzw. ein vom Broker angeforderter Authenticator-Code. Ein unbekannter zweiter Faktor oder eine Browser-Sicherheitsprüfung wird nicht umgangen. Bei `UNSUPPORTED_2FA` endet der Versuch, statt einen anderen Code-Endpunkt zu erraten.

Für eine Rückmeldung hier genügt „erfolgreich“ oder der angezeigte Fehlercode. Teile keine Depotwerte, Zugangsdaten oder Screenshots des Ergebnisses.

## Erneut lesen

Nach dem ersten Abruf bleibst du im selben angemeldeten Prozess. Drücke `r`
für einen weiteren Abruf, `W` für regelmäßiges Lesen oder `q` zum Beenden.
Ein einzelner Abruf mit anschließendem Beenden ist alternativ möglich:

```sh
python3 -m daytrader.tr_local --once
```

Für Aktualisierungen alle 120 Sekunden, solange iSH aktiv bleibt:

```sh
python3 -m daytrader.tr_local --watch --interval 120
```

Das ist kein verlässlicher 24/7-Hintergrunddienst auf iOS. Auch eine Sitzung kann ablaufen und eine neue Anmeldung benötigen.

Für einen kurzen Funktionsnachweis lass `W` etwa zehn Minuten bei geöffnetem
iSH laufen. `read_success_count` und `observed_read_duration_seconds` müssen
steigen. `refresh_count` zeigt die regulären Erneuerungen; der Leser erneuert
spätestens nach 240 Sekunden oder bei bekanntem Cookie-Ablauf in höchstens
60 Sekunden. Der untersuchte Quellcode beschreibt das Session-Cookie mit
ungefähr fünf Minuten Lebensdauer. Die tatsächlichen Cookie-Zeiten und ein
auslesbarer, ausdrücklich unverifizierter JWT-Ablaufhinweis werden lokal
angezeigt. Das ist keine Zusicherung einer festen maximalen Sitzungsdauer.

Bei abgelaufenem/abgelehntem Refresh-Cookie, Widerruf, einer vom Broker
verlangten neuen Freigabe oder einem Neustart dieses Programms ist eine neue
lokale Anmeldung nötig. Das Programm speichert keine Fortsetzungsdatei.
Beenden verwirft lokale Cookies; es ist keine serverseitige Abmeldung.
Aktive Sitzungen kannst du bei Bedarf über die offizielle TR-Verwaltung
deiner angemeldeten Geräte beenden.

## Optional: Finanzdaten lokal speichern

Der Standardablauf speichert keine Depotdatei. Wenn du ausdrücklich einen lokalen Snapshot möchtest, wähle einen privaten Dateipfad außerhalb des Git-Verzeichnisses:

```sh
python3 -m daytrader.tr_local --once --save-data ~/.local/share/daytrader-tr-local/depot.json
```

Die Datei wird nur für ihren Besitzer lesbar angelegt (0600). Sie enthält ausschließlich ausgewählte normalisierte Finanzfelder, keine Cookies, Rohantworten, Pagination-Cursor oder vorab signierten Dokumentzugangslinks. Deaktiviere dafür auch das iCloud-Backup der iSH-App in den iPhone-Einstellungen und kopiere die Datei nicht in iCloud Drive oder das Repository. Ohne `--save-data` entsteht diese Datei nicht.

Ein erfolgreicher Login auf der offiziellen Trade-Republic-Website in Safari bestätigt nur den Zugang zur Broker-Website. Er bestätigt keine Verbindung dieses Python-Lesers.

## Quellen und Prüfgrenze

Für diesen Ausbau wurden ausschließlich 41 kurze, gezielte Prüfungen für
Anmeldung, Sitzungsablauf, TLS-/Hostbindung, Lesebeschränkung, Datenformate
und lokale Ausgabe/Speicherung ausgeführt. Dabei kamen nur erfundene
Antworten zum Einsatz, keine Konto-Anmeldedaten oder Brokeraufrufe.
Der Code ist auf Python-3.9-Syntax geprüft; eine Ausführung auf einem
physischen iPhone wird dadurch nicht ersetzt.

Die geprüfte Protokollgrundlage ist
[trclient Revision 3b4892e](https://github.com/abuaz01/trclient/tree/3b4892e6883272c8599b05567d8c005a7fdac27d).
Die MIT-Nachweise stehen in `licenses/trclient-MIT.txt`. Die bisherige
Snapshot-Schnittstelle wurde nicht als erfolgreicher Kontonachweis gewertet.

- [iSH: Ausführung lokal auf iOS und dauerhaft kostenlose App](https://ish.app/)
- [iSH-Bedienung und Alpine-Paketmanager](https://github.com/ish-app/ish/wiki/Using-iSH)
- [iSH: Python, pip und HTTPS laut Projekt-Wiki](https://github.com/ish-app/ish/wiki/What-works%3F)
- [iSH: Einschränkungen beim Betrieb im Hintergrund](https://github.com/ish-app/ish/wiki/Running-in-background)
- [Alpine 3.14: Python 3.9](https://github.com/alpinelinux/aports/blob/3.14-stable/main/python3/APKBUILD)
- [websocket-client 1.8.0: Python ab 3.8, keine obligatorischen Zusatzpakete](https://github.com/websocket-client/websocket-client/blob/v1.8.0/setup.py)

Die Dokumentation und Paketanforderungen wurden geprüft. Eine echte Anmeldung und ein Depotabruf auf deinem iPhone bleiben der erforderliche Praxistest. Keine Broker-Zugangsdaten wurden für diese Prüfung eingegeben.
