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

`orchestrator.main --cleanup` ist davon unabhängig: Die Option verwirft nach
dem Lauf ausdrücklich den Worktree **und** die Metadaten, auch bei Fehlern.
Für einen späteren Review oder Apply diese Option weglassen.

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
  Register ein Checkpoint mit `stage: done`. Aktive und unbekannte Zustände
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
  oder gelöscht. Die Aufbewahrung in JetStream ist unabhängig vom lokalen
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
Linux-Peak-RSS umfasst den gesamten Python-Testprozess seit dem Start.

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
