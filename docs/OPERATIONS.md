# Betrieb: Apply, Recovery, Cleanup und JetStream

[Dokumentation](README.md) · [Monitor](MONITOR.md) · [JetStream](#jetstream) · [Migration](#konfiguration-und-migration) · [Lasttest](#reproduzierbarer-lasttest)

Befehle im Projektstamm in der mise-Umgebung ausführen. Ohne aktivierte Shell `python` durch `mise exec -- python` ersetzen. Für die Beispiele `TASK_ID`, `WORKTREE` und `ZIEL` durch die tatsächlichen Werte ersetzen.

| Vorgang | Wirkung |
|---|---|
| `mise run nats:down` | Stoppt Compose, das Volume bleibt erhalten. |
| `mise run nats:reset` | Löscht das Compose-Volume einschließlich Stream. Kein regulärer Neustart. |
| `mise run cleanup` | Zeigt alte lokale Artefakte an. Verändert keine JetStream-Limits. |
| **Delete** im Monitor | Entfernt die gespeicherten Events und lokalen Artefakte des gewählten Laufs, nicht die bereits kopierten Zieldateien. |
| `--recover` | Bearbeitet ein Apply-Journal, nicht die Ereignishistorie. |

## Einen geprüften Stand aufbewahren

Ein Receipt enthält die Liste und Hashes der geprüften Änderungen, **nicht**
die zu kopierenden Dateiinhalte. Für ein späteres Apply müssen der Worktree
und `_meta/<taskId>/receipt.json` zusammen erhalten bleiben. Das gilt auch
für `needs_human`. Die menschliche Freigabe erfolgt im Monitor und ist an
Review-Event und Changeset-Hash gebunden.

Mit `orchestrator.main --cleanup` werden nach einem endgültigen und bestätigten
Abschluss Worktree **und** Metadaten verworfen. Auch ein endgültig abgelehnter
Lauf kann diese Bedingung erfüllen. Bei offener Zustellung, unklarem Apply
oder fehlgeschlagener Wiederaufnahme bleiben die Nachweise erhalten.

`cleanup deferred` bedeutet: Lieferdateien (`test-only`, `research-only`), offene
Triage- oder Review-Entscheidungen sowie fehlgeschlagene oder unterbrochene Apply-
Vorgänge behalten Worktree und Metadaten. Nach einem erfolgreichen Review ohne
`--apply` löscht ein ausdrücklich angefordertes `--cleanup` dagegen die lokale
Grundlage für eine spätere Übernahme. Bei `cleanup incomplete` die angezeigten
Pfade prüfen; die Zustellung des Abschlusses wird dadurch nicht wiederholt.

Für eine spätere Prüfung oder Übernahme
`--cleanup` weglassen. Vor dem Löschen den Worktree und das gesamte
Metadatenverzeichnis zusammen sichern. Bei `research-only` gehören dazu
`research.md` und `plan.md`, bei `test-only` die relativen Testdateien
im Worktree und `tester.lock.json`. Beim erneuten Start prüft die Pipeline
Dateipfade und Prüfsummen. Der Monitor zeigt die historisch belegte
Lieferung auch dann, wenn Dateien inzwischen gelöscht wurden.

## Einen unterbrochenen Auftrag fortsetzen

Für einen Prozessneustart dieselbe Task-ID, das ursprüngliche Ticket,
das Ziel und dasselbe Arbeitsverzeichnis angeben. Vorher prüfen, dass
der frühere Prozess beendet ist. Ein Beispiel für eine lokale CLI-Task
mit den Shell-Variablen `TASK_ID`, `TICKET`, `ZIEL` und `ROOT` ist

```bash
mise exec -- python -m orchestrator.main --task-id "$TASK_ID" \
  --ticket "$TICKET" --repo "$ZIEL" --worktree-root "$ROOT"
```

Der Prozess braucht Zugriff auf dieselbe JetStream-Historie und dieselbe
Modellkonfiguration. Ausgelassene Optionen übernehmen die gespeicherten
Werte. Das gilt auch für ein ursprünglich beauftragtes `--apply`. Wer
Apply später hinzufügen will, verwendet den [separaten Dry-Run und
Apply](#abgebrochenes-apply) mit einem passenden Receipt. Änderungen an
Ticket, Testvertrag, Budgets, Rollen oder Strategie erfordern eine neue
Task-ID. Die Diagnose nennt das betroffene Feld. Die Resume-Schaltfläche
im Monitor setzt einen pausierten Prozess mit SIGCONT fort. Der Worker
behandelt eine wiederholte Queue-Nachricht als Duplikat.

`_meta/<taskId>/state.json` enthält die Auftragsversion `order.version`,
die letzte abgeschlossene Stufe im Format `v1/<Stufe>`, die Einstellungen
je Rolle und die Hashes der gebundenen Dateien und Events. Die originale
Ticketkopie liegt daneben in `ticket.md`. Den Ordner wie den Auftrag selbst
vertraulich behandeln. Schlüssel bleiben in der lokalen Providerkonfiguration.

| Checkpoint | Verhalten beim Neustart |
|---|---|
| `completion` ist leer | Die Pipeline prüft die Eingaben und führt die nächste offene Stufe aus. |
| `completion` vorhanden, `delivered: false` | Der Prozess prüft die ursprüngliche Event-ID samt Inhalt und bestätigt oder sendet genau dieses Event. Dieser Aufruf startet keine Agenten. |
| `delivered: true`, Stufe `v1/done` | Der Prozess prüft das belegte Ergebnis und gibt es erneut aus. |
| `delivered: true`, frühere Stufe | Der abgeschlossene Versuch ist fehlgeschlagen. Ein weiterer Aufruf kann nach der letzten gültigen Stufe fortsetzen, sofern der Worktree noch dazu passt. |
| `applying: true` | Alle vom Receipt benannten Ziele und das Journal prüfen. Nur ein vollständig passender Zielstand wird automatisch bestätigt. Bei Unklarheit stoppt die Pipeline ohne erneutes Kopieren. |

Fehlen Herkunft oder Teile der gebundenen Historie, die Automatik stoppen.
Vor der Klärung weder den Checkpoint umschreiben noch ein Siegel neu
erzeugen. Nach einem Abbruch innerhalb einer schreibenden Stufe kann der
Worktree vom letzten gültigen Stand abweichen. Den ursprünglichen Stand aus
einer bekannten Sicherung wiederherstellen oder eine neue Task-ID verwenden.

### Versionswechsel und Rücknahme

1. Neue Starts anhalten. Die Register in `_runs`, die Checkpoints in
   `_meta` und offene Apply-Journale inventarisieren. Alte Aufträge nach
   Möglichkeit mit ihrer bisherigen Version abschließen. Für einen Altstand
   ohne gebundenen Auftrag eine neue Task-ID anlegen. Die alten Daten zur
   Einsicht erhalten.
2. CLI, Worker und Monitor gemeinsam aktualisieren. Die versionierten
   Stufennamen verhindern, dass alte Worker den neuen Checkpoint
   weiterverarbeiten. Testagenten und einen isolierten Stream für die
   Abnahme verwenden. `tests/test_checkpoint_process.py` prüft die
   Startargumente aller drei Wege mit echten Prozessabbrüchen.
3. Bei Rücknahme neue Starts wieder anhalten. Offene Zustellungen mit der
   passenden Software klären. Worktrees, Checkpoints und Receipts sichern.
   Bei unsicherem Apply vor jeder weiteren Übernahme Zielstand, Receipt und
   Journal abgleichen. Nur kompatible Aufträge mit alter Software betreiben.

## Abgebrochenes Apply

1. Keine weiteren Applies oder manuellen Änderungen im selben Ziel starten.
   Sicherstellen, dass der frühere Prozess beendet ist.
2. Task-ID und Ziel aus der Fehlermeldung prüfen. Unvollständige Übernahmen
   liegen in `<ziel>/.factory-apply-staging/<taskId>/`.
3. Mit den tatsächlichen Werten für `TASK_ID` und `ZIEL` ausführen:

   ```bash
   python -m orchestrator.apply --recover TASK_ID --repo ZIEL
   ```

4. Zielstand prüfen. Bei einem Abbruch der Wiederherstellung denselben Befehl
   wiederholen. Nach erfolgreicher Bereinigung ist er wirkungslos.
5. Vor einem neuen Apply den Dry-Run ausführen:

   ```bash
   python -m orchestrator.apply --worktree WORKTREE --task-id TASK_ID --repo ZIEL --dry-run
   ```

**Was passiert?** Solange das Journal nicht `done` ist, wird der ursprüngliche
Stand wiederhergestellt. `done` bedeutet, dass die Übernahme abgeschlossen ist;
der Befehl räumt nur die verbliebenen Arbeitsdateien auf. Ein erneutes Apply
derselben Task prüft vor der Konfliktprüfung auf Überreste und führt ggf.
Recovery aus. Ein Dry-Run ändert nichts und löst keine Recovery aus.

Fehlt das Journal, ist es unlesbar oder sind seit dem Abbruch andere Inhalte
am Ziel entstanden, kann der Vorgang anhalten. **Staging und Backups erhalten**,
Ziel und Staging separat sichern und die abweichenden Dateien manuell prüfen.
Kein paralleler Schreibbetrieb im selben Ziel. Das Journal ist keine
Dateisystemtransaktion und ersetzt kein Backup.

## Alte Laufartefakte aufräumen

```bash
# Vorschau (Standard: 30 Tage)
mise run cleanup -- --older-than-days 30
# Erst nach Prüfung ausführen
mise run cleanup -- --older-than-days 30 --execute
```

- Grundlage ist ein abgeschlossener Registereintrag oder bei CLI-Läufen ohne
  Register ein abgeschlossener Checkpoint. Bei Version 1 müssen `v1/done`
  und die Zustellbestätigung vorliegen, auch mit abgeschlossenem Register.
  Aktive und unbekannte Zustände
  sowie beschädigte Register werden übersprungen. Das Alter wird pro Artefakt
  anhand der letzten Änderung bestimmt.
- Standardmäßig bleiben `_meta` und Receipts erhalten. Bei einem versiegelten
  Ergebnis ohne im Checkpoint vermerkte Übernahme bleibt auch der Lauf mit
  Worktree, Logs und Ticket erhalten. Ein separates CLI- oder Monitor-Apply
  schreibt diesen Pipeline-Checkpoint nicht fort. Daher kann das Ergebnis auch
  nach einer solchen Übernahme weiterhin geschützt sein.
- **Nur zum endgültigen Verwerfen**: `--include-receipts` in der Vorschau
  ergänzen, dann ggf. zusätzlich `--execute`. Damit können auch ausstehende
  Ergebnisse und die gesamten alten Metadaten entfernt werden. Danach ist ein
  späteres Apply aus diesem Lauf nicht mehr möglich.
- Unvollständige Apply-Journale werden nicht durch Cleanup wiederhergestellt
  oder gelöscht. Auch die zugehörigen lokalen Laufdateien bleiben bei bekanntem
  Ziel selbst mit `--include-receipts` geschützt. Für abgeschlossene Output-Läufe
  gilt der separate Alters-Cleanup: vorher die Lieferdateien sichern. Die Aufbewahrung in JetStream ist unabhängig vom lokalen
  Cleanup; lokale Dateien verlängern die Stream-Retention nicht.

## JetStream

`FACTORY` ist ein rollierendes Log, kein Archiv. Alle Tasks teilen sich die
Limits. Das **erste** erreichte Limit verdrängt einzelne alte Nachrichten,
auch wenn der zugehörige Task läuft oder auf eine Freigabe wartet. Der
Monitor kann sie weder reservieren noch nach ihrem Verfall rekonstruieren.
Bei 6.000 Events/Tag sind für 30 Tage mindestens 180.000 Nachrichten plus
Reserve nötig. Zusätzlich die tatsächlich belegten Bytes/Tag und Platz für
JetStream-Overhead, Worktrees und Logs einplanen.

### Konfiguration und Migration

Alle Werte sind positive ganze Zahlen in `.env`. Bei identischem NATS-Server
für CLI, Worker, Agenten und Monitor dieselben Stream-Limits verwenden.

| Variable | Standard | Wirkung |
|---|---:|---|
| `FACTORY_STREAM_MAX_MSGS` | 500000 | Nachrichten im gesamten Stream |
| `FACTORY_STREAM_MAX_BYTES` | 2147483648 | 2 GiB Streamgröße |
| `FACTORY_STREAM_MAX_AGE_DAYS` | 30 | Alter seit Speicherung, maximal 106751 Tage |
| `FACTORY_REPLAY_BATCH` | 256 | Nachrichten pro Pull, maximal 4096 |
| `FACTORY_MONITOR_EVENT_CACHE_TASKS` | 100 | ruhende abgeschlossene Tasks mit vollständigen Eventdaten |
| `FACTORY_MONITOR_HISTORY_PAGE_SIZE` | 50 | Historie pro Seite, maximal 1000 |

Die ersten drei Werte gelten automatisch **nur bei Neuanlage**. Ein bisheriger
Stream mit 10.000 Nachrichten und sieben Tagen bleibt bis zur Migration so
konfiguriert. Bei bestehenden Streams:

1. Mit `mise run nats:limits` das Ziel laut `NATS_URL` prüfen. Ausgabe je
   Grenze `[alt, neu]`, `max_age` in Sekunden. Das Werkzeug erstellt keinen
   Stream. Bei abweichendem Ziel `-- --nats-url nats://…` verwenden.
2. Für die Änderung alle Schreiber anhalten, JetStream selbst weiterlaufen
   lassen. Datenbestand sichern und ausreichend freien Speicher bestätigen.
3. Erst nach Prüfung `mise run nats:limits -- --execute` ausführen. Bestehende
   endliche Grenzen werden nicht verkleinert. Ein erstmaliges Byte-Limit ist
   nur oberhalb der aktuellen Belegung zulässig. Unbegrenzte Nachrichtenanzahl
   oder Lebensdauer werden nicht automatisch begrenzt. Keine Neuanlage, kein Reset.
4. Vorschau wiederholen, dann Prozesse mit der abgestimmten Konfiguration
   starten. Bereits verdrängte Nachrichten kommen durch größere Limits nicht zurück.

### Betrieb und Diagnose

- **System health** zeigt den zuletzt abgerufenen Stand. Bei 80 % des Mengen-
  oder Byte-Limits bzw. alten offenen Entscheidungen zeitnah Freigaben klären,
  Zufuhr drosseln oder Kapazität erhöhen. Regelmäßig die älteste Nachricht prüfen.
- **Incomplete evidence**: keine Freigabe aus einem Restbestand ableiten. Fehlt
  der Task-Ursprung oder eine referenzierte Gate-/Review-ID, wird die Aktion
  blockiert. Im Zweifel einen neuen Lauf starten. Ein vollständiger Ablauf ist
  nicht für jede beliebige Löschung nachweisbar. Ein vollständig verfallener
  Task verschwindet aus der Projektion. Ein noch vorhandenes Receipt und das
  eigenständige CLI-Apply ändern daran nichts.
- Beim Start werden Nachrichten in Batches bis zum ermittelten Stream-Stand
  gelesen. Timeouts gelten nicht als erfolgreiches Ende. Der Live-Consumer
  beginnt an der nächsten Sequenz. Abgleich alle fünf Sekunden und vor Monitor-
  Freigabe/Apply. Bei Unterbrechung wird vom Cursor fortgesetzt; nach Neuanlage
  oder Löschungen im Inneren ist ein kompletter Neuaufbau möglich.
- Der Monitor hält Zusammenfassungen und Sequenznummern für alle sichtbaren
  Läufe. Aktive Läufe, offene Freigaben und gerade gelesene Details sind von
  der Cache-Grenze ausgenommen. Sie ist **kein** festes RAM-Limit. Alte Details
  benötigen einen erreichbaren Server. RSS ist der aktuelle Linux-Prozesswert;
  nicht verfügbare Messungen erscheinen als `—`.
- Sequenzdifferenz vor dem Abgleich ist keine exakte Nachrichtenanzahl bei
  Löschungen. p95 im Monitor bezieht sich auf höchstens 128 lokale Messungen
  (Dashboard-Berechnung ohne HTML und ausschließlich Monitor-Publishes).

### Reproduzierbarer Lasttest

`mise run bench:stream` nutzt den isolierten Testserver (nativ oder Docker),
nicht `NATS_URL`. Genügend freien temporären Speicher einplanen. Der Test
gehört nicht zur normalen Suite. Fünf Größen von 2.000 bis 1.000.000 kleinen
synthetischen Events, frische Streams, 100 serielle bestätigte Publishes,
danach paralleles Befüllen. Je 20 Task-Replays und warme Dashboard-Partial-
Antworten im Prozess. Kein Browser, LLM oder Produktionsnetz. Die eine
Nachricht zum Schluss misst manuelles Nachholen, nicht die Live-SSE-Latenz.
Die Spitzen-RSS unter Linux und macOS umfasst den gesamten Python-Testprozess
seit dem Start. Zusätzlich vergleicht der Test vier Nutzlastprofile mit
je zwei Durchläufen. Nach einer unterbrochenen Verbindung prüft er den
nachgeholten Stand gegen ein vollständiges Replay. Die folgende ältere
Referenz umfasst nur die fünf Größen.

Beispielmessung unter Linux arm64, Python 3.11.18, lokaler NATS Server 2.11.17,
Replay-Batch 256, Cache 100, Historienseite 50. Die Tests setzen das
Nachrichtenlimit jeweils auf die Testgröße plus 100. Diese Werte sind keine
Produktionsgarantie; insbesondere lange Tool-Ausgaben, viele offene Tasks und
langsamer Datenträger können Startzeit und Speicherverbrauch erhöhen.

| Tasks | Events | Kaltstart s | Publish p95 ms | Task-Replay p95 ms | Dashboard p95 ms | Peak MiB |
|---:|---:|---:|---:|---:|---:|---:|
| 20 | 2.000 | 0,075 | 0,24 | 5,18 | 1,86 | 67,5 |
| 100 | 20.000 | 0,759 | 0,21 | 8,22 | 3,10 | 99,5 |
| 500 | 100.000 | 3,905 | 0,24 | 8,73 | 4,45 | 132,0 |
| 1.000 | 500.000 | 19,582 | 0,27 | 18,94 | 5,58 | 215,8 |
| 5.000 | 1.000.000 | 41,897 | 0,22 | 9,22 | 20,42 | 261,3 |

Die vorletzte Zeile hat 500 statt 200 Events je Task. Der Kaltstart liest
das gesamte noch verfügbare Log; Wiederverbindungen holen im Normalfall nur
die späteren Sequenzen nach.

### Reichweite und Rückweg

Die [Messreihe zur Aufbewahrung](RETENTION.md) rechnet mit 60 Tasks zu
je 100 Events pro Tag. Bei kleinen, typischen und gemischten Ausgaben
greift zuerst das Alter von 30 Tagen. Bei zehn Ausgaben zu je 128 KiB pro Task reichen
2 GiB für **26,48 Tage**, bei 25 % Zusatzlast für **21,18 Tage**.
Für 30 Tage mit dieser Reserve werden rechnerisch 225.000 Nachrichten
und aufgerundet 2,84 GiB benötigt. Die 500.000 Nachrichten genügen.
Bei dauerhaft großen Ausgaben 4 GiB Streamgröße prüfen. So bliebe die
Belegung auch mit Reserve unter 80 %. Die Standardwerte bleiben unverändert.
Auch die Zahl der Events pro Task beobachten. Bei 500 kleinen Events
pro Task greift die Nachrichtengrenze mit Reserve bereits nach 13,33 Tagen.

Beim Warnwert von 80 %, einem zu jungen ältesten Event oder steigendem
Nachlauf die offenen Reviews und unbestätigten Abschlüsse prüfen.
Neue Starts bei Bedarf drosseln. Vor einer Erweiterung reale Tagesmengen
messen, Speicherplatz und Sicherung prüfen und den Kaltstart mit der
geplanten Größe testen. Schon bei 12.000 Events verfehlten die
Nutzlastprofile unter paralleler Testlast das Ziel von zwei Sekunden.

Für den Rückweg bei Problemen neue Starts anhalten, Checkpoints,
Receipts und Stream sichern und die letzte getestete Software mit
kompatiblen Aufträgen einsetzen. Ein erhöhtes Limit am vorhandenen
Stream beibehalten, bis eine getrennt geplante Rücknahme möglich ist.
Die Migration verkleinert keine endlichen Limits. Weder das Zurücksetzen
der Umgebung noch eine spätere Erweiterung stellt verdrängte Evidenz
wieder her.

## Auftragsbindung und Recovery-Protokoll (Entwurf, kein Betriebs-GO)

Ab `order.version = 2` vor dem Einreichen das [Abnahmeformat](superpowers/specs/2026-12-13-acceptance-v1.md)
prüfen. Die Versionsnummer der Stufen bleibt separat `v1`. Unklare Vorgaben
führen vor dem Build zu `ambiguous_ticket`; neues, eindeutiges Ticket und neue
Task-ID statt den Checkpoint zu ändern. Keine Migration von `docsScope`.
`FAILED` bei Pflichtkriterien blockiert. Bei `NOT_VERIFIED` nur nach fachlicher
Prüfung über die zum Review und Changeset gehörige Entscheidung fortfahren.
Ein fehlender Gate-Nachweis oder ein fehlgeschlagener Test ist nicht überstimmbar.

### Recovery v1

Die Grundregeln von [Recovery v1](superpowers/specs/2026-12-16-recovery-v1.md)
gelten weiter. Für offene ältere Aufträge keine Migration und kein
Editieren von `state.json`. Bereits versiegelte Receipts bleiben unverändert.

- Alle Startwege müssen dieselbe geschützte Worktree-Wurzel nutzen. `_owners/`
  enthält stabile Sperrdateien. Ihr Vorhandensein ist kein Aktivitätsnachweis;
  nicht während des Betriebs löschen. Bei Konkurrenz nicht mit anderem Root starten.
- `recovery.counts`, `failures`, `rounds` und `active` im Checkpoint dienen der
  Diagnose. Bei offener Reservierung zuerst Kindprozesse, Register, Auftrag und
  Evidence abgleichen. Nur eine offene Abschlusszustellung darf identisch nachgeholt
  werden. Nicht blind neu starten; nach Klärung ggf. **neue Task-ID** beauftragen.
- Worker-Claims ohne bestätigten Start bedürfen der Klärung. Eine erneute Zustellung
  oder ein fehlender Prozess ist keine Startfreigabe. Ein expliziter Abbruch bleibt
  bindend. Auch nach Ablauf der Frist keine Budgetänderung im Checkpoint.
- Das gemeinsame Zusatzbudget (`--max-repairs`, auch `0`) umfasst Gate und Review.
  Bei jeder Reparatur verfallen die bisherigen Freigaben. Der Test-Lock bleibt
  unverändert. Bei einem Konflikt unter Testvertrag v1 Sollverhalten mit dem
  Auftraggeber klären, niemals Tests entsperren oder ersetzen.
- Ein konfigurierter Provider-Fallback läuft höchstens einmal je SDK-Anfrage und
  nicht nach einem potenziell verändernden Werkzeugaufruf. Bei 401/403 braucht
  er andere Zugangsdaten. Die Gesamtfrist begrenzt neue Prozessaufrufe und
  schließt Wartezeiten ein; keine Token- oder Kostenobergrenze.
- Apply und Journal-Recovery verwenden dieselbe lokale Zielsperre im Elternordner
  des Ziels. Nicht durch Entfernen der Datei umgehen. Bei unsicherem Apply gilt
  ausschließlich [Abgebrochenes Apply](#abgebrochenes-apply).

### Recovery v2

**Umstellung:** Neue Aufträge verwenden [Recovery v2](superpowers/specs/2026-12-16-recovery-v2.md)
mit `order.version = 4`. Offene v1-Aufträge vor dem Wechsel mit der bisherigen
Version abschließen. Keine Änderung gespeicherter Budgets, Freigaben oder Receipts.

Die CLI und das Worker-Prozesslog enthalten `Handoff:`. Für bestätigte Läufe
ist derselbe Text im Feld `payload.handoff` von `factory.task.completed` zu
finden. Die Task-ID und der Ticket-Hash identifizieren den Auftrag. Ereignis-IDs
verweisen auf Gate- und Review-Befunde. `diff` beschreibt eine Auswahl von
Produktpfaden des jeweiligen Gesamtstands, keine behauptete Fehlerursache.
Beispiel (gekürzt):

```text
example | implement | stagnation | stage=build_gate | milestone=test
Gate=rejected G3 | review=not reached | release=no | apply=not applied
Repairs reserved: 2/3. Next: Developer: reproduce the unchanged finding ...
Initial build target=ticket [...] diff=list.py; failed tests (1): test_list.py::test_empty; event=G1
```

- `cycle`: identischer Befund am gleichen Stand, auch nach zwischenzeitlichen Änderungen.
  `stagnation`: derselbe vergleichbare Befund nach zwei Korrekturen an verschiedenen
  Ständen. `budget` und `deadline`: Versuchs- bzw. Zeitgrenze. Nicht automatisch
  neu einreichen. Fehlende Sollvorgabe klären oder Entwickler den letzten Befund
  reproduzieren lassen. Bei `--cleanup` bleiben offene Klärungen erhalten.
- Der eingebaute Host-pytest kann bis zu 64 vollständige fehlgeschlagene Test-IDs
  melden. Parameterwerte werden gehasht. Bei Abbruch, nicht unterstützten IDs oder
  Docker steht keine solche Liste zur Verfügung. Dann gelten weiterhin Zyklus-,
  Zeit- und Versuchsschutz. Ein Hinweis beweist nie eine erfolgreiche Reparatur.
- `unconfirmed` ist nur eine lokale Warnung. Keine erneute Ausführung auf Verdacht.
  Bei unterbrochener Zustellung mit derselben Task-ID ausschließlich die gespeicherte
  Completion abgleichen. Bei Prozessverlust zunächst reservierte Arbeit und Register
  prüfen. Bei unklarem Apply das [Journal prüfen](#abgebrochenes-apply).
  `release=yes` ist nicht `apply=applied`. Maßgeblich bleiben Siegel und Evidence.

### Offline-Befund P2.3 (Linux aarch64, Python 3.11.18)

Die schnelle Suite prüft unter anderem abgebrochenen Indexersatz, Lücken beim
Nachlauf, Streamwechsel, festgehaltene Detailansichten und fehlenden Ursprung.
Der Worker wird mit simulierten Prozessen auf verlorene Bestätigungen,
Startfehler, Timeout vor `task.created`, Prozessende, Shutdown und erneute
Zustellung geprüft. Ein ungelöster Sequenzsprung im Live-Abo verlangt nun ein
neues Abo statt den Cursor vorzusetzen. Gemessene Zeilenabdeckung der schnellen
Suite: Index 89,1 %, Worker 86,7 %, insgesamt 90,06 %. Die automatischen
Mindestwerte beider Module liegen bei 85 %. Einzeltests belegen keine
Dauerbetriebsfestigkeit.

### Dauerlauf: erst nach der Zielgeräte-Matrix

Kein Dauerlauf in dieser Umgebung. Nach erfolgreicher Mac-Studio-Messung und
Abnahme der Index- und Worker-Tests mindestens 72 Stunden mit einem schreibenden
Operator, isoliertem JetStream, Testagenten und temporären Repos. Ausschließlich
injizierte Monitor-App; keine Host-UI. Pro Tag 60 Tasks (einer alle 24 Minuten),
kleine, typische, große und gemischte Nutzlasten abwechseln. Jeden zehnten
Auftrag mit offener Entscheidung belassen. Je Tag einen Fehlerblock einplanen:

1. Verbindung trennen, Nachlauf prüfen, Worker nach persistiertem Start vor
   Empfangsbestätigung neu starten. Kein zweiter Start desselben Auftrags.
2. Apply unterbrechen, nach obigem Verfahren wiederherstellen, unmittelbar vor
   Cleanup abbrechen; offene Entscheidungen und Journale erhalten.
3. Evidence im isolierten Stream verdrängen. Nachlauf und vollständigen
   Wiederaufbau für denselben Streamstand vergleichen. Keine automatische
   Freigabe bei unvollständiger Historie.

Vor und nach jeder Störung Zeitpunkt, Task-ID, Register, Checkpoint, Event-IDs,
Dateihashes, Receipt, Zielzustand und Monitorstatus abgleichen. Stündlich und
bei Fehlern RSS, Plattenverbrauch, Verzögerungen und manuelle Eingriffe notieren.
Bei ungeklärtem Wachstum, verlorenem Zustand, doppelter Übernahme oder
unerklärlichem Unterschied stoppen. Die Einzeltests in `test_checkpoint_process`,
`test_apply`, `test_cleanup` und `test_stream_performance` ersetzen weder den
kombinierten Dauerlauf noch den Nachweis von 30 Tagen Historie.
