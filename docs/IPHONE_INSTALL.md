# Vom iPhone auf einem eigenen Linux-Server installieren

Nach der Einrichtung läuft die Anwendung auf deinem Server, auch wenn Codex, ChatGPT und dein iPhone geschlossen sind. Safari ist nur die Oberfläche. Die Anwendung führt weiterhin ausschließlich Paper Trades aus und erstellt Vorschläge für eine manuelle Order bei deinem Broker.

Du brauchst einen eigenen VPS mit Ubuntu 24.04 LTS, SSH-Zugang, eine Domain/Subdomain und deren DNS-Verwaltung. Ein kleiner Server mit 1 vCPU, 1 GB RAM und mindestens 15 GB SSD genügt für eine kleine Watchlist; 2 GB RAM bieten mehr Reserve. Als grobe Planungsgröße sind etwa 4 bis 10 EUR pro Monat für einen kleinen VPS plus Domainkosten realistisch. Das ist keine aktuelle Anbieterpreis-Zusage; Region, Steuern und Backups ändern den Preis. Hier wird kein Server gekauft oder provisioniert.

## 1. Server und Domain vorbereiten

Erstelle beim Anbieter deiner Wahl einen Ubuntu-24.04-Server. Erlaube eingehend TCP 22 für SSH sowie TCP 80 und TCP/UDP 443 für HTTPS. Port 3000 wird nicht öffentlich freigegeben. Setze einen DNS-A-Eintrag, zum Beispiel `trading.deine-domain.de`, auf die öffentliche IPv4-Adresse des Servers. Einen AAAA-Eintrag nur setzen, wenn IPv6 ebenfalls richtig zum Server geroutet wird.

Installiere auf dem iPhone einen SSH-Client, zum Beispiel Termius oder Blink. Verbinde dich mit der Server-IP und deinem eigenen SSH-Schlüssel bzw. den Zugangsdaten des Anbieters. Prüfe den SSH-Fingerabdruck mit der Anbieter-Konsole. Gib Serverpasswörter und private Schlüssel ausschließlich dort ein, niemals in ChatGPT. Die folgenden Befehle gehen von einer Root-SSH-Sitzung aus; bei einem normalen Benutzer jeweils `sudo` für Installations- und Dockerbefehle verwenden.

## 2. Projekt und Docker einrichten

Diese Befehle einzeln in der SSH-App einfügen. Sie verwenden den Entwicklungsbranch `codex/openai-paper-trading` mit der neuen Anwendung. Nach dem Merge von PR #1 kann stattdessen `main` verwendet werden:

```bash
apt-get update
apt-get install -y git ca-certificates
cd /opt
git clone --branch codex/openai-paper-trading https://github.com/timjafari2004-design/day-trader-skill.git daytrader
cd /opt/daytrader
cat scripts/server_setup.sh
bash scripts/server_setup.sh
```

Das lesbare Setupskript richtet die offizielle, signierte Docker-APT-Quelle ein und prüft den Docker-GPG-Fingerabdruck. Es führt kein heruntergeladenes Shellskript aus. Docker wird für den automatischen Start beim Serverboot aktiviert. Es verändert keine SSH-Regeln.

## 3. Eigene Domain eintragen

```bash
cp .env.example .env
nano .env
```

In der Datei `DOMAIN=trading.example.com` durch deine echte Domain ersetzen. `DAYTRADER_MODE=production` verwendet echte öffentliche Marktdaten bei weiterhin virtuellem Startkapital von 500 EUR. Für rein erfundene Kurse `DAYTRADER_MODE=demo` verwenden. Beide Modi sind passwortgeschützt. Ein späterer Wechsel zwischen diesen Modi verwendet getrennte Paper-Datenbanken.

`MONITOR_INTERVAL_SECONDS` leer lassen: Dann gilt das im Dashboard gespeicherte Abfrageintervall. Ein expliziter Wert ist ein serverseitiger Override. Das Standardintervall von 300 Sekunden hält Last und Datenabrufe gering. In nano mit Strg+O, Eingabe, Strg+X speichern und schließen; SSH-Apps bieten dafür eine Zusatztastatur.

```bash
bash deploy/bootstrap.sh
docker compose config --quiet
docker compose up -d --build
docker compose ps
```

Caddy beschafft und erneuert das HTTPS-Zertifikat automatisch. DNS muss vorher korrekt auf den Server zeigen. Nur Caddy veröffentlicht Ports; App und Worker laufen ohne Root-Rechte, ohne zusätzliche Linux-Capabilities und mit schreibgeschütztem Image-Dateisystem. Der Worker nutzt ein dauerhaftes Datenvolume und startet nach Prozessfehlern bzw. Serverneustart automatisch. Ein lediglich als `unhealthy` markierter Container wird von Docker nicht automatisch neu gestartet; Status und Logs deshalb bei Störungen prüfen.

## 4. Eigenen Zugangscode lesen und am iPhone anmelden

```bash
docker compose exec app cat /data/auth/access-code.txt
```

Kopiere diesen zufällig erzeugten, starken Zugangscode in einen Passwortmanager. Öffne in Safari `https://deine-domain` und melde dich an. Der Code gehört nur zu dieser Anwendung, nicht zu Trade Republic. Er wird nicht in die URL geschrieben. Sitzungen laufen nach acht Stunden ab. In Safari kannst du über Teilen → Zum Home-Bildschirm einen direkten Einstieg anlegen; die Weboberfläche ist mobil bedienbar und benötigt keine App-Store-Installation.

Bei Bedarf den App-Code ersetzen und alle vorhandenen Sitzungen widerrufen:

```bash
docker compose exec app python -m daytrader.auth --data-dir /data/auth --rotate-code
docker compose exec app cat /data/auth/access-code.txt
```

## 5. Dauerbetrieb mit niedrigen Kosten

Der öffentliche Datenabruf benötigt keinen KI-Schlüssel. Die Anwendung bleibt auch bei einem KI-Limit nutzbar. In den Einstellungen nur eine kleine Watchlist beobachten, das Abfrageintervall zunächst bei fünf Minuten belassen und Tageslimits für KI-Aufrufe und geschätzte Kosten niedrig setzen. KI ist standardmäßig deaktiviert; ohne Aktivierung entstehen durch die Anwendung keine OpenAI-Aufrufe. Öffentliche Kursquellen sind inoffiziell und können ausfallen oder verzögert sein. Vor einer manuellen Brokerorder Geld-/Briefkurs, Währung, ISIN, Handelsplatz, Handelszeit und Kosten beim Broker prüfen.

Optional einen eigenen OpenAI-API-Schlüssel direkt auf dem Server hinterlegen. Die folgenden Befehle im Projektverzeichnis als Root in einer Bash-Sitzung ausführen. Die Eingabe wird nicht angezeigt und steht nicht als Schlüsseltext im Shellverlauf:

```bash
read -r -s -p 'Optionaler OpenAI-API-Schlüssel: ' TASK_OPENAI_KEY
printf '\n'
printf '%s' "$TASK_OPENAI_KEY" > secrets/openai_api_key
unset TASK_OPENAI_KEY
chown 10001:10001 secrets/openai_api_key
chmod 0400 secrets/openai_api_key
docker compose up -d --force-recreate monitor
```

Nur der Monitor bekommt diese Datei. Der Webserver und Caddy erhalten keinen API-Schlüssel. Der lokale Kostenzähler dient als Schutzgrenze und Schätzung; im OpenAI-Projekt zusätzlich eigene Ausgabenlimits setzen. Schlüssel und Sessiondateien bleiben außerhalb von Git und Image. Docker-Compose-Secrets sind hier lokale, geschützte Dateien, kein verschlüsselter Secret-Manager des Hosts.

## 6. Optional Trade Republic ausschließlich lesend synchronisieren

Die Grundinstallation benötigt keine Trade-Republic-Anmeldung. Ein vorhandener, gültiger Sessionexport kann einem getrennten Worker gegeben werden. Die Erstellung und Erneuerung dieser Session erfolgt bewusst außerhalb der Weboberfläche. Es gibt keine nachgewiesenen serverseitig auf Nur-Lesen beschränkten TR-Zugangsdaten; der Worker begrenzt die erlaubten Nachrichten im Anwendungscode. Die [Quellcodeprüfung](TRADE_REPUBLIC_REVIEW.md) und die [Importhinweise](IMPORT.md) erläutern diese Grenze.

Sitzungsdatei und Depotnummer per sicherer Dateiübertragung in `secrets/tr_session` und `secrets/tr_account` ablegen. Die Dateien nur auf deinem Server bearbeiten; keine PIN, Cookies oder Sessioninhalte in Chat, `.env`, Git oder Screenshots einfügen. Formatanforderungen stehen in der Trade-Republic-Sync-Dokumentation. Danach:

```bash
chown 10001:10001 secrets/tr_session secrets/tr_account
chmod 0400 secrets/tr_session secrets/tr_account
nano .env
```

Erst nach unabhängiger Prüfung, dass das Konto und seine Werte in EUR vorliegen, in `.env` `TR_CONFIRM_EUR=true` setzen. Ohne diese ausdrückliche Bestätigung verweigert der Worker den Start.

```bash
docker compose --profile trade-republic up -d --build tr-sync
docker compose --profile trade-republic logs --tail=30 tr-sync
```

Nur dieser optionale Worker erhält Session und Depotnummer. Er schreibt einen separaten Snapshot, den die App nur lesend einbindet. Die App kann daraus keine Orders senden. Abgelaufene Sessions müssen außerhalb der Anwendung erneuert werden. Auch ohne Sync bleiben manuelle Transaktionsimporte im Produktionsmodus verfügbar.

## 7. Betrieb, Aktualisierung und Fehlersuche

```bash
docker compose ps
docker compose logs --tail=50 app monitor proxy
curl --fail --silent https://deine-domain/api/health
```

Der Health-Endpunkt verrät keine Depotdaten oder Zugangscodes. Der Monitor-Healthcheck prüft seinen letzten Heartbeat; ein laufender Prozess bedeutet nicht, dass eine externe Datenquelle aktuelle Kurse geliefert hat. Den Zeitpunkt und Datenstatus im Dashboard zusätzlich prüfen. Der Container-Neustart nach einem Fehler setzt keine Guthaben zurück. Mit dem Not-Aus im Dashboard lassen sich Vorschläge sperren, ohne historische Daten zu verlieren.

Vor Aktualisierungen ein Backup anlegen. Dann im Projektverzeichnis:

```bash
git pull --ff-only
docker compose build --pull
docker compose up -d
docker compose ps
```

Für den optionalen Sync dieselben Befehle mit `--profile trade-republic` verwenden. Neue Base-Images werden erst durch einen Neubau übernommen; für regelmäßige Sicherheitsupdates selbst einen Wartungstermin vorsehen.

## 8. Backup und Wiederherstellung

Backups enthalten Finanzdaten und App-Anmeldeinformationen. Außerhalb des Servers verschlüsselt sichern. OpenAI-/TR-Secrets liegen absichtlich nicht im Datenvolume-Backup; sie separat in deinem Passwortmanager bzw. einer verschlüsselten Sicherung aufbewahren. Ein Provider-Snapshot kann die zusätzlich getrennten Caddy- und TR-Snapshot-Volumes sichern.

Alle Schreiber vor dem Backup stoppen. Die SQLite-Backup-API sichert jede Datenbank konsistent; die Pause stellt zusätzlich Konsistenz zwischen mehreren Datenbanken her. Die folgenden Befehle verändern keine Brokerdaten:

```bash
mkdir -p backups
chmod 0700 backups
docker compose stop app monitor tr-sync
TASK_BACKUP=backups/daytrader-$(date -u +%Y%m%d-%H%M%S).tar.gz
umask 077
docker compose run --rm --no-deps -T --entrypoint python app /app/deploy/backup.py backup > "$TASK_BACKUP"
docker compose start app monitor
```

Wenn der TR-Sync aktiv war, zusätzlich `docker compose --profile trade-republic start tr-sync` ausführen. In deiner SSH-App die Datei aus `/opt/daytrader/backups/` sicher herunterladen. Bei einem fehlgeschlagenen Backup Dienste wieder starten und die Fehlermeldung prüfen; eine leere Datei ist kein brauchbares Backup.

Wiederherstellung auf derselben oder einer neu vorbereiteten Installation: `.env`, Secrets und Docker-Konfiguration zuerst wie oben einrichten. Nur ein eigenes geprüftes Backup verwenden. Die Wiederherstellung überschreibt vorhandene Dateien im Datenvolume und erfordert deshalb eine bewusste Auswahl:

```bash
docker compose stop app monitor tr-sync
docker compose run --rm --no-deps -T --entrypoint python app /app/deploy/backup.py restore < backups/DEINE-DATEI.tar.gz
docker compose up -d app monitor proxy
docker compose exec app python -m daytrader.auth --data-dir /data/auth --rotate-code
docker compose exec app cat /data/auth/access-code.txt
```

Die Wiederherstellung prüft Archivpfade und SQLite-Integrität und verwirft gespeicherte Sitzungen. Der neue Zugangscode widerruft zusätzlich den Code aus dem alten Backup. Währenddessen bleiben echte Brokerkonten unberührt. `docker compose down -v` nicht zur normalen Wartung verwenden: `-v` löscht die dauerhaften Volumes.
