# Betrieb: Apply, Wiederherstellung und Aufräumen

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
