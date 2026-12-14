# Monitor und Events

[Dokumentation](README.md) · [Monitor & mise](cheatsheet.html)

## Start und Auftrag

NATS mit JetStream muss erreichbar sein. Im Projektstamm **eine** Betriebsart wählen:

| Modus | Prozesse | Wann sinnvoll? |
|---|---|---|
| Subprocess | `mise run ui` | Standard: Die UI startet den Orchestrator lokal. |
| Queue | `mise run worker` und separat `mise run ui:queue` | Der Worker verarbeitet die Aufträge unabhängig vom Browser. Ohne Worker bleiben sie zunächst in der Queue. |

Öffne [127.0.0.1:8765](http://127.0.0.1:8765/). Mit `MONITOR_PORT` lässt sich der Port ändern. Keine Anmeldung: nur auf einem vertrauenswürdigen Einzelplatz verwenden. Die Seite **New run** ist kein Offline-Simulator. Für einen Versuch ohne API-Key zuerst den [Fake-Lauf](../README.md#3-testlauf-ohne-ki) im Terminal starten.

1. Für ein neues Ziel unter **New project** Projektnamen und Stack wählen. Das Gerüst entsteht unter `targets/<name>`; ein vorhandener Ordner wird nicht überschrieben. [Testvertrag prüfen](TARGET-CONTRACT.md).
2. Unter **New run → Configure run** Markdown eingeben, Datei laden oder Beispielticket auswählen.
3. **Repository** (nur vorhandene Projekte) und Testhinweis prüfen.
4. **strict** wählen. Trotz der Beschriftung „simulated review only“ kann **demo** auch den Reviewer live aufrufen. [Details zum Review](#review-mit-abnahmevertrag). Unter **Advanced options** bei Bedarf Strategie, Research, Turns und Timeout anpassen.
5. Lauf starten und Task-ID notieren. Bei Queue-Betrieb müssen Worker und Monitor dieselben Verzeichnisse, erlaubten Repos und `NATS_URL` verwenden.

## Die richtige Ansicht finden

- **Run overview:** Filter in Sidebar und Karten wählen den Status. Die Suche findet Ticket, Repo oder Task-ID. Zeitraum und Sortierung einschränken, Fehlergruppe auswählen oder mit **Reset** zurücksetzen. Die Seitenzählung gilt für die Historie, nicht für die aktiven Karten. Die Übersicht enthält nur noch verfügbare Läufe.
- **Needs attention:** Offene Entscheidung oder fehlgeschlagenen Lauf direkt öffnen. Eine längere Zeit ohne Events ist ein Hinweis, kein Beweis für einen Absturz.
- **Overview:** Jede Pipeline-Stufe führt zu ihrer Agentenkarte. Der Fortschritt zählt abgeschlossene Stufen, keine Arbeitsminuten. Fehlende Stufen können zur gewählten Strategie passen. Ein weiterer Builder-Versuch im selben Lauf ist ein automatischer Repair.
- **Activity:** Lesbare Zusammenfassung nach Stufe und Versuch. Unter **Show** zwischen Fehlern, Werkzeugaufrufen, Dateiänderungen und Gate/Review wechseln. Der Suchtext schränkt die angezeigten Zeilen weiter ein.
- **Test results:** Bei einem Fehler den ersten betroffenen Versuch öffnen und den Testbefehl sowie die abgelegte Ausgabe prüfen. Ein `gate.rejected` kann auch vom Orchestrator stammen, etwa bei einem ungültigen Plan. Auf `agentId` achten.
- **Changes:** Datei auswählen, nach Pfad oder Änderungsart filtern. **Unified** zeigt Änderungen untereinander, **Split** nebeneinander. Ziel, Löschungen und Checkliste vor Apply prüfen.
- **Sources:** Verfügbare Ticket-, Plan- und Research-Dateien. Fehlt ein Sidecar, kann sein Event trotzdem noch vorhanden sein.
- **Console:** Nur bei registrierten Läufen. Durchsucht einen Logauszug, nicht die gesamte Eventhistorie. Pause/Resume brauchen POSIX-Signale. **Cancel** beendet den Prozess, macht aber keine Übernahme rückgängig.

## Events nachvollziehen

Im Tab **Events** den Bereich **Raw events** öffnen. **Filter events** sucht nach Typ oder Agent. Die Tabelle zeigt die aufgezeichneten Nachrichten, nicht die vollständige Prozessausgabe. Erst den Fehlerfilter verwenden, dann wieder alle Events einblenden und die vorherige Stufe vergleichen. Für einen Export im Projektstamm:

```bash
TASK_ID='ID-aus-dem-Monitor'
mise run monitor -- --task-id "$TASK_ID" --json > "${TASK_ID}.jsonl"
mise run monitor -- --task-id "$TASK_ID" --live
```

`--json` liefert ein Objekt je Zeile, `--live` folgt bis `factory.task.completed`. Für spätere Entscheidungen erneut ohne `--live` abrufen. Lokale Exporte enthalten ggf. Projektpfade und Ausgaben. Sie sind kein Ersatz für das Stream-Original. Der CLI-Replay bevorzugt Task-Subjects; der globale Queue-Auftrag muss deshalb nicht im Export erscheinen.

| Feld | Beispiel | Interpretation |
|---|---|---|
| `taskId` | `demo-42` | Zusammengehörige Nachrichten dieses Laufs |
| `type` | `factory.gate.passed` | Maßgeblicher Typ; Subject hier `factory.demo-42.gate.passed` |
| `agentId` | `verifier` | Meldende Rolle, keine signierte Identität |
| `eventId` | UUID | Referenz für Receipt oder Entscheidung, nicht die Stream-Sequenz |
| `timestamp`, `payload` | ISO-Zeit, JSON-Objekt | Zeitpunkt und typspezifische Details wie Grund oder Hash |

SSE meldet Änderungen; HTMX lädt betroffene Bereiche nach. Bei einer Unterbrechung zuerst **System health · FACTORY** prüfen. Ein großer Erstbestand kann den Indexaufbau verzögern. Bei **Disconnected** sind angezeigte Zahlen der letzte bekannte Stand. [Messwerte und Grenzen](OPERATIONS.md#betrieb-und-diagnose).

## Review mit Abnahmevertrag

Bei `implement`, `docs` und `refactor` versucht der Reviewer mit konfiguriertem Key auch im Modus `demo` ein Live-Review. Ohne Key meldet er `unavailable`. Andere Modellrollen laufen unabhängig vom Review-Modus. Für einen modellfreien Test den [Fake-Aufruf](../README.md#3-testlauf-ohne-ki) verwenden.

Im Tab **Events** das zugehörige `factory.gate.passed` mit dem Review vergleichen. `changesetHash` bezeichnet den geprüften Stand, `acceptance.contractHash` den Abnahmevertrag. Das Gate berichtet in `acceptance.results` nur mechanische Prüfungen. Bei `passed` oder `needs_human` muss der Reviewer alle [Kriterien](TARGET-CONTRACT.md#ticket-formulieren) bewerten.

- `FAILED` bei einem Pflichtkriterium sperrt die Freigabe.
- `NOT_VERIFIED` bei einem Pflichtkriterium erfordert bei ansonsten positivem Review eine menschliche Entscheidung. Erst auf ein gültiges Siegel warten.
- Nur `VERIFIED` für alle Pflichtkriterien **und** ein ausdrückliches `passed` erlauben die automatische Freigabe nach Versiegelung. Ein fehlendes Ergebnis ist kein `NOT_VERIFIED`: Unvollständige Bewertungsdaten erlauben keine Freigabe.

## Entscheidung und Folgelauf

Das Event `factory.task.completed` meldet das Ende des Laufs. Liste und Detailansicht
werten dafür die gesamte verfügbare Historie aus. `outcome="run"` bei der Triage
bedeutet, dass die gewählte Strategie ausgeführt werden soll.

| Befund | Nächster Schritt |
|---|---|
| `Output ready` | Bei `research-only` Recherche und Plan prüfen, bei `test-only` Testdateien und Lock. Die Artefakte stehen mit Pfad und Hash in `outputArtifacts`. Diese Strategien haben keinen Apply-Schritt. |
| `Output incomplete` | Fehlergrund und letzte Stufe prüfen. Auch bei älteren Läufen ohne Artefaktliste bleibt der Erfolg unbelegt. |
| `Cancelled` | Abbruchgrund prüfen. Der abgebrochene Lauf erhält keine Freigabe. |
| `Seal missing or invalid` | Auch nach bestandenem Gate und Review bleibt die Freigabe gesperrt. In den Events den Task-Ursprung, die Verweise auf Gate und Review und die Hashes in `factory.run.sealed` prüfen. |
| Preflight abgelehnt oder Klassifikation ungültig | Ursache in den Events prüfen und zuerst den Fehler im Ziel oder bei der Triage beheben. Eine Freigabe ist ausgeschlossen. |
| Triage mit `needs_human` | Der Lauf ist beendet. Bei `ambiguous_ticket` die Anforderungen präzisieren und mit neuer Task-ID starten. Die CLI meldet Exit `1` und `Merge allowed: no`. |
| `Needs decision` | Diff und Begründung des versiegelten Reviews mit `needs_human` prüfen. Bei passendem lokalem Receipt **Approve** oder **Reject** begründen. Die Genehmigung gilt nur für die referenzierte Review-ID und den versiegelten Änderungsstand. Ein veraltetes Formular wird abgelehnt. Die Seite neu laden und den Diff erneut prüfen. Der ursprüngliche CLI-Exit bleibt bestehen. |
| `Apply failed` | Die Freigabe bleibt bestehen. Den angegebenen Fehler und den Zielstand vor dem nächsten Übernahmeversuch prüfen. |
| `Checks passed` | Bei vorhandenem Worktree und passendem Receipt unter **Changes → Dry run** das Ziel prüfen und bei Bedarf **Apply** bestätigen. Nach Cleanup kann der Worktree bereits fehlen. |
| `rejected` / `unavailable` | Ursache und Testausgabe prüfen. Bei Bedarf **Repair as new run** mit konkreter Begründung; neue ID, keine automatische Übernahme des alten Diffs. |
| `Incomplete evidence` | Fehlende Freigaben nicht aus Logs ableiten. Verbindung, [Retention](OPERATIONS.md#jetstream) und Lauf prüfen; bei Verlust neu starten. |
| `Recovery required` | Weitere Schreibvorgänge stoppen und [Journal wiederherstellen](OPERATIONS.md#abgebrochenes-apply). |

**Freigabe und Übernahme sind getrennt.** Weder das Siegel noch das Abschluss-Event
belegen, ob Dateien ins Ziel kopiert wurden. Für ein angefordertes Apply die lokale
CLI-Ausgabe oder die direkte Antwort im Bereich **Changes** prüfen. Ein fehlgeschlagenes
Apply kann trotz gültiger Freigabe zu CLI-Exit 1 führen.

**Delete** entfernt für zulässige abgeschlossene Läufe lokale Artefakte und Stream-Evidence. Das ist weder ein Filter noch ein Rollback. Für routinemäßige Platzpflege die [Cleanup-Vorschau](OPERATIONS.md#alte-laufartefakte-aufräumen) verwenden.
