# JetStream im Einzelplatzbetrieb

[Zur Betriebsanleitung](OPERATIONS.md#jetstream)

## Vorab festgelegtes Messprotokoll vom 13. Dezember 2026

Zielgerät ist ein Mac Studio mit M1 Max (10 CPU-Kerne, 32 GiB RAM) und
lokalem Dateispeicher. Für die Planung nehmen wir 60 Tasks pro Tag und
30 Tage gewünschte Historie an. Dazu rechnen wir 25 % zusätzliche Last
für Spitzen ein. Die Annahmen sind synthetisch und keine Betreiberangaben.

- Die Referenz verwendet die bisherigen fünf Größen von 2.000 bis
  1.000.000 kleinen Events einmal. Für diese Skalierungsreihe gilt als
  Ziel ein Kaltstart in höchstens 5 Sekunden je angefangene 100.000 Events.
- Je Nutzlastprofil messen wir zweimal mit frischem Stream und 120 Tasks
  à 100 Events (zwei simulierte Tage). Zehn Ausgaben pro Task mit je
  256 Byte, 4 KiB oder 128 KiB ASCII stehen für klein, typisch und groß.
  Im Mix wechseln pro zehn Tasks fünf kleine, vier typische und ein großer.
  Die Größen testen die Empfindlichkeit gegenüber langen Ausgaben. Sie
  bilden keine beobachtete Verteilung echter Modellantworten ab.
- Für jedes Nutzlastprofil gelten höchstens 2 s für den Neuaufbau und
  insgesamt 500 ms für Wiederverbindung mit Nachlauf von 100 Events.
  Über alle Messreihen gelten 100 ms p95 für das Dashboard und das
  Task-Replay, 5 ms p95 für bestätigte Publishes sowie 1 GiB Spitzen-RSS
  im Python-Testprozess. Für den warmen Zugriff auf zwischengespeicherte
  Events gilt 1 ms p95. Für die Profilbewertung zählt der schlechtere Lauf.
- Der Test läuft über `mise run bench:stream` im temporären JetStream
  von pytest. Batch 256, Cache für 100 abgeschlossene Tasks, Historienseite
  mit 50 Einträgen. Der Monitor läuft im Testprozess über ASGI.
  Die Messung erfasst weder Browser noch Modell- oder Netzwerkdienste
  außerhalb des Testaufbaus.

## Reproduktion und Auswertung

Der vollständige Aufruf `mise run bench:stream` enthält die fünf
Referenzgrößen und die acht Nutzlastläufe. Die Reihen lassen sich einzeln
ausführen. Jeder pytest-Prozess erzeugt einen eigenen temporären Server,
jedes Testbeispiel einen frischen Stream.

```bash
mise exec -- python -m pytest -q -s tests/bench_stream.py -k test_load
mise exec -- python -m pytest -q -s tests/bench_stream.py -k test_payload
mise exec -- python -m pytest -q tests/test_stream_performance.py -k retention
```

Der Test nutzt das konfigurierte Nachrichtenlimit der jeweiligen Testgröße
plus 100. Zur Reichweitenrechnung dienen immer die Standardlimits von
`FACTORY`. Die simulierten Tasks enthalten Start, Tool-Aufrufe, zehn
`agent.finished` mit künstlichem Ausgabefeld und Abschluss. Für die
Referenz entfallen die zehn Ausgabefelder mitsamt den zugehörigen
Agentenmeldungen zugunsten weiterer Tool-Aufrufe.

- Der Kaltstart umfasst den vollständigen Neuaufbau des Index bei laufendem
  JetStream. Publish umfasst pro Profil die ersten zehn Publishes von zehn
  Tasks einschließlich Event-Erstellung und Bestätigung. Der Rest läuft
  parallel mit bis zu 200 Publishes pro Gruppe. Die Referenz misst die
  ersten 100 Publishes in Folge.
- Je 20 Messungen liefern die p95-Werte für Task-Replay über JetStream,
  zweiten Zugriff über `EventIndex.details` mit bereits geladenen Events
  und die warme HTML-Antwort von `/partials/tasks`. Für alle p95-Werte
  interpoliert Python mit `statistics.quantiles(method="inclusive")`.
- Nach dem Schließen des Monitor-Clients veröffentlicht ein weiterer Client
  einen vollständigen zusätzlichen Task mit 100 Events. Im Mix ist dieser
  Task klein. Die Verbindungszeit reicht bis einschließlich Streamprüfung.
  Danach messen wir den Abgleich ab Cursor. Die Prüfung umfasst die
  Zusammenfassungen aller Tasks sowie die Events des nachgeholten Tasks
  im Vergleich zum vollständigen Neuaufbau.
- `peak_process_mib` ist der bisherige Höchststand des pytest-Prozesses laut
  `getrusage` vor dem zusätzlichen Kontroll-Replay. Darin können Spitzen
  früherer Testfälle inklusive ihrer Kontroll-Replays enthalten sein.
  Für einen isolierten Wert einen einzelnen Fall im frischen Prozess wählen,
  etwa mit `-k 'test_payload and typical and 1'`. Der Server hat eigenen RAM.
  `stored_bytes` ist die von JetStream gemeldete Belegung vor dem
  Verbindungsabbruch. Dateisystem-, Log- und Backupbedarf kommen hinzu.

## Verdrängung bei unterbrochener Verbindung

Der Integrationstest `test_retention_during_disconnect_blocks_partial_tasks`
legt vier Task-Anfänge zuerst ab. Während der Monitor getrennt ist,
verfallen genau diese vier Events. Je ein Lauf setzt eine knappe
Nachrichtenzahl, eine knappe Byte-Grenze oder zwei Sekunden Lebensdauer.
Die jeweils anderen Grenzen bleiben deutlich außerhalb der Testlast. Nach
Wiederverbindung stimmen die Zusammenfassungen und die erhaltenen Events
der vier Tasks mit einem vollständigen Replay überein.

Betroffen sind ein aktiver Task, ein offenes Review, ein versiegelter Task
vor Zustellung seines Abschlusses und ein zuvor freigegebener Task.
Alle vier zeigen unvollständige Evidenz. Es bleibt weder eine Freigabe
noch eine offene Entscheidung. Die ausstehende Zustellung wird im Test
durch das Zurückhalten des Abschlusses simuliert. Die Historie hat ihren
Ursprung verloren. Ein vollständiger Ablauf ist damit nicht mehr belegbar.

Die Prüfung vor der Nachlieferung vergleicht den Replay mit den
Prüfsummen aus dem vollständigen Stand vor der Unterbrechung.
`completion_present` findet keinen Abschluss. `verify_history`
verweigert die Fortsetzung bei allen drei Verdrängungsarten.

## Messwerte vom 13. Dezember 2026

**Umgebung.** M1 Max wie oben, Darwin 27.2.0 arm64, Python 3.11.18,
nativer NATS Server 2.10.26, lokaler temporärer Dateispeicher.
Ausgangsstand `0a3ac11` mit laufender Weiterentwicklung. Die bisherige
Referenz wurde per `mise run bench:stream` gestartet. Die ergänzten
Nutzlastprofile liefen über den separaten Aufruf mit `-k test_payload`.
Beide Messreihen und weitere lokale Tests überlappten zeitweise, mit
getrennten JetStream-Instanzen. Dadurch schwanken Laufzeiten und
Latenzen. Rückschlüsse auf einen unbelasteten Rechner oder einen
Leistungsunterschied zu älteren Versionen sind hieraus nicht möglich.

### Kleine Referenznachrichten

Die bisherige Referenz erfasste unter macOS weder Spitzen-RSS noch die
Zugriffszeit auf bereits geladene Events. Der aktualisierte Benchmark
erfasst beide. Nachlauf bedeutet in dieser Reihe einen einzelnen Publish
mit anschließendem Abgleich bei bestehender Verbindung.

| Events | Bytes | Kaltstart s | Publish p95 ms | Task p95 ms | Dashboard p95 ms | Nachlauf ms | Verfehlte Ziele der gemessenen Zeiten |
|---:|---:|---:|---:|---:|---:|---:|---|
| 2.000 | 816.210 | 0,559 | 1,21 | 43,26 | 9,76 | 7,53 | keine |
| 20.000 | 8.204.490 | 9,175 | 2,60 | 81,63 | 10,14 | 7,96 | Kaltstart |
| 100.000 | 41.330.890 | 49,722 | 3,71 | 76,10 | 15,25 | 4,49 | Kaltstart |
| 500.000 | 207.239.883 | 402,578 | 1,30 | 1.129,96 | 5,63 | 4,80 | Kaltstart, Task-Replay |
| 1.000.000 | 417.302.876 | 361,553 | 16,01 | 465,21 | 63,70 | 25,21 | Kaltstart, Publish, Task-Replay |

Die ersten vier Referenzgrößen liefen im ursprünglichen Benchmark durch.
Nach einem Abbruch beim Befüllen wegen hoher Rechnerlast wurde die letzte
Größe mit `mise run bench:stream -- -k 1000000` auf einem frischen
Testserver mit dem ergänzten Benchmark nachgeholt. Bei 5.000 Tasks und
1.000.000 Events erreichten der warme Zugriff mit 0,041 ms p95 und der
Spitzen-RSS mit 106,8 MiB ihre Ziele. Der Kaltstart überschritt die
geplanten 50 Sekunden deutlich. Die unterschiedliche Parallelbelastung
und die unterschiedliche Zahl an Events pro Task erlauben keinen direkten
Laufzeitvergleich mit dem vorherigen Messpunkt.

### Nutzlastprofile

Je Zeile ein Lauf. Alle Zeiten außer dem Kaltstart in Millisekunden.
Publish, Task-Replay, warmer Zugriff und Dashboard sind p95.
Verbindung und Nachlauf werden je Durchlauf einmal gemessen.

| Profil | Lauf | Kaltstart s | Publish | Task-Replay | Warm | Dashboard | Verbindung | Nachlauf | Spitze MiB |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Klein | 1 | 20,120 | 10,792 | 269,860 | 0,031 | 16,906 | 24,234 | 247,892 | 86,7 |
| Klein | 2 | 22,621 | 12,327 | 290,157 | 0,027 | 13,873 | 4,050 | 194,355 | 103,2 |
| Typisch | 1 | 14,636 | 14,511 | 296,902 | 0,049 | 9,860 | 16,795 | 90,783 | 125,0 |
| Typisch | 2 | 16,770 | 8,276 | 171,644 | 0,029 | 11,845 | 10,667 | 327,511 | 146,3 |
| Groß | 1 | 18,839 | 8,788 | 328,022 | 0,035 | 12,801 | 25,591 | 244,764 | 334,7 |
| Groß | 2 | 23,134 | 14,829 | 419,647 | 0,032 | 26,138 | 11,902 | 231,937 | 528,6 |
| Mix | 1 | 4,844 | 0,440 | 117,211 | 0,022 | 9,291 | 2,609 | 68,215 | 553,2 |
| Mix | 2 | 3,871 | 0,405 | 16,859 | 0,019 | 4,502 | 1,993 | 13,879 | 553,2 |

Alle acht Läufe bestanden den Replay-Vergleich. Der warme Zugriff, das
Dashboard, die Wiederverbindung mit Nachlauf und der bisherige Spitzen-RSS
lagen immer im Zielbereich. Klein, typisch und groß verfehlten jeweils die
Ziele für Kaltstart, Publish und Task-Replay. Der Mix verfehlte den
Kaltstart und im ersten Lauf auch das Task-Replay. Die Spannweite von
16,859 bis 117,211 ms zwischen den beiden p95-Werten im Mix zeigt die
Streuung. Aus zwei Wiederholungen lässt sich keine stabile Rangfolge
ableiten. Der gemeinsame Spitzenwert im Mix kann aus dem Kontroll-Replay
des großen Profils stammen.

### Reichweite

Für jedes Profil teilen wir gemessene Nachrichten und JetStream-Bytes
durch die Anzahl der Tasks und multiplizieren mit 60 Tasks pro Tag.
Die Reichweite ist das Minimum aus 500.000 geteilt durch Nachrichten pro
Tag, 2.147.483.648 geteilt durch Bytes pro Tag und 30 Tagen. Für die
Reserve erhöhen wir beide Tagesmengen um 25 %. Das Alterslimit bleibt
gleich. Die Belegung war pro Nutzlastprofil in beiden Läufen identisch.

| Profil | Bytes im Test | Nachrichten/Tag | Bytes/Tag | Tage nach Anzahl | Tage nach Bytes | Erste Grenze | Tage normal | Tage mit Reserve |
|---|---:|---:|---:|---:|---:|---|---:|---:|
| Klein | 5.238.921 | 6.000 | 2.619.460,5 | 83,33 | 819,82 | Alter | 30 | 30 |
| Typisch | 9.846.921 | 6.000 | 4.923.460,5 | 83,33 | 436,17 | Alter | 30 | 30 |
| Groß | 162.218.121 | 6.000 | 81.109.060,5 | 83,33 | 26,48 | Bytes | 26,48 | 21,18 |
| Mix | 22.780.041 | 6.000 | 11.390.020,5 | 83,33 | 188,54 | Alter | 30 | 30 |
| Referenz 2.000 | 816.210 | 6.000 | 2.448.630 | 83,33 | 877,01 | Alter | 30 | 30 |
| Referenz 20.000 | 8.204.490 | 12.000 | 4.922.694 | 41,67 | 436,24 | Alter | 30 | 30 |
| Referenz 100.000 | 41.330.890 | 12.000 | 4.959.706,8 | 41,67 | 432,99 | Alter | 30 | 30 |
| Referenz 500.000 | 207.239.883 | 30.000 | 12.434.392,98 | 16,67 | 172,71 | Anzahl | 16,67 | 13,33 |
| Referenz 1.000.000 | 417.302.876 | 12.000 | 5.007.634,512 | 41,67 | 428,84 | Alter | 30 | 30 |

**Empfehlung.** Bei 100 Events pro Task genügen 225.000 Nachrichten für
30 Tage einschließlich Reserve. Bei 500 Events pro Task wären es
1.125.000 Nachrichten. Das Byte-Limit reicht in drei der vier
Nutzlastprofile. Das große Profil benötigt rund 3,042 Milliarden Bytes,
also aufgerundet 2,84 GiB. Erst bei entsprechendem realem Bedarf eine
Erweiterung auf 4 GiB prüfen. Bei 3 GiB wäre mit eingerechneter Reserve
schon der Warnwert von 80 % überschritten. Vorher mit der tatsächlichen
Verteilung von Ausgaben und offenen Tasks erneut messen. Die 120
abgeschlossenen Tasks belegen weder das Startzeit- noch das RAM-Ziel für
einen vollen Stream. Das Nachladen einzelner Tasks aus JetStream und das
Replay unter paralleler Last verdienen besondere Aufmerksamkeit. Siehe
[Warnzeichen und Rückweg](OPERATIONS.md#reichweite-und-rückweg).

## Linux-Nachmessung vom 13. Dezember 2026

Stand: Änderungen auf Basis von `c5a27b5`, Linux aarch64, Python 3.11.18,
nats-py 2.17.0, nativer nats-server 2.15.3, isolierter JetStream. Die
13 Fälle von `mise run bench:stream` bestanden. Die Zielwerte gelten hier
als Vergleichsmaßstab, **nicht als Abnahme des Mac Studio**. Parallel liefen
zeitweise weitere Tests. Keine Stream-Limits im Betrieb geändert.

Das Profil des bisherigen Verfahrens zeigte höhere Kosten beim batchweisen
Abruf als bei der Dekodierung. Für den vollständigen Neuaufbau oberhalb einer
Charge auf Streams mit `Limits`-Retention liefert ein temporärer Push-Consumer
jeweils maximal eine Charge vorab. Der Monitor bestätigt die Charge für diesen
Consumer, nicht den fachlichen Abschluss. Eine lokale Queue allein reichte nicht:
Bei einer Million Events erreichte ein Vorversuch 1.167,9 MiB. Die serverseitige
Begrenzung auf 256 unbestätigte Nachrichten hält auch den Client-Puffer klein.
Zählung, Sequenzprüfung, obere Sequenzgrenze und Timeout bleiben wirksam. Die
neue Projektion ersetzt die alte erst nach abgeschlossenem Replay. Für einzelne
Tasks, Cursor-Nachlauf und andere Retention-Modi bleibt der Pull-Abruf erhalten.

Je Größe ein Durchlauf; p95 und Nachlauf in ms, kumulierter Prozesshöchststand
in MiB. Die ersten drei Größen wurden vor der Umstellung auf demselben System
mit derselben Testkonfiguration gemessen. Keine Hochrechnung für größere Läufe.

| Events | Vorher s | Jetzt s | Publish p95 | Task p95 | Warm p95 | Dashboard p95 | Nachlauf | Spitze |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2.000 | 0,078 | 0,041 | 0,252 | 5,554 | 0,009 | 3,175 | 1,628 | 68,2 |
| 20.000 | 0,788 | 0,417 | 0,245 | 11,956 | 0,008 | 9,441 | 2,008 | 100,3 |
| 100.000 | 3,922 | 2,161 | 0,460 | 10,401 | 0,017 | 7,333 | 2,002 | 132,8 |
| 500.000 | – | 11,466 | 0,298 | 19,830 | 0,026 | 13,648 | 5,807 | 216,7 |
| 1.000.000 | – | 24,453 | 0,265 | 10,410 | 0,020 | 24,114 | 7,108 | 262,4 |

Nutzlastprofile mit jeweils 12.000 Events, zwei Durchläufe. Je Messgröße der
höhere Wert. Wiederverbindung enthält den Nachlauf von 100 Events.

| Profil | Start s | Publish p95 | Task p95 | Warm p95 | Dashboard p95 | Wiederverbindung ms | Spitze MiB | Tage mit Reserve |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Klein | 0,394 | 0,386 | 5,332 | 0,015 | 6,274 | 6,153 | 295,6 | 30 |
| Typisch | 0,264 | 0,362 | 5,588 | 0,015 | 6,657 | 6,467 | 335,9 | 30 |
| Groß | 0,821 | 0,771 | 10,765 | 0,017 | 7,956 | 12,139 | 629,2 | 21,18 |
| Gemischt | 0,312 | 0,419 | 9,543 | 0,016 | 6,184 | 6,572 | 773,4 | 30 |

Alle Zeit- und RAM-Ziele wurden auf dieser Umgebung erreicht. Die Reichweite
bleibt bei großen Ausgaben (21,18 Tage) und 500 Events pro Task (13,33 Tage)
unter den gewünschten 30 Tagen. Vor einer Betriebsfreigabe die Messung mit
realer Last auf dem Zielgerät wiederholen; kein Anlass für pauschal höhere Limits.

### Noch ausstehende Abnahme auf dem Mac Studio

Die Linux-Referenz ist **kein Zielgerätenachweis**. M1 Max mit 32 GiB, Commit,
Versionen, Batchgröße, Cache und Hintergrundlast vorab notieren. Nur isoliert
mit `mise run bench:stream`; die fünf Größen (2.000 bis 1.000.000 Events) und
vier Profile je zweimal messen. Je Profil zählt der schlechtere Lauf. Kaltstart
höchstens 5 s je angefangene 100.000 Events bzw. 2 s je Profil, Wiederverbindung
inklusive 100 Events höchstens 500 ms. p95 Dashboard und Task-Replay jeweils
höchstens 100 ms, Publish 5 ms, warmer Zugriff 1 ms; Spitzen-RSS höchstens
1 GiB. Abweichungen und Reichweiten unter 30 Tagen gesondert dokumentieren,
keine pauschale Limiterhöhung. Vor dem Dauerlauf Befunde klären.
