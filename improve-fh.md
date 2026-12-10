# Sinnvolle Verbesserungen für NATSForge

Der Monitor ist eine **Evidence-Ansicht** („nur was auf JetStream steht, zählt“) mit erster **Leitwarte**-Funktionalität. Weitere Interaktivität soll dazukommen, ohne die Beweiskette zu verwässern.

## Grundprinzip

- Der `FACTORY`-Stream bleibt append-only und die einzige Wahrheit.
- Neue Aktionen werden als neue Events sichtbar, z. B. `factory.command.requested`, `factory.command.rejected`, `factory.task.cancelled`, `factory.human.decision`.
- Keine stillen Schreibzugriffe des Monitors auf Worktrees/Dateien. Worktree-Änderungen laufen über `orchestrator.main`/`orchestrator.apply`.
- Der Monitor schreibt nur an vier Stellen: Ticket-Sidecar `_tickets/`, Prozesslog und Run-Register `_runs/` sowie Command-/Kontroll-Events über NATS. Das Run-Register ist Betriebszustand, keine Evidence. Ziel-Repos und Worktrees bleiben unberührt.
- Im Queue-Modus schreibt der Worker nur Run-Register, Prozesslog, sein Command-Ledger `_worker/commands.json` und Rejections über NATS. Er startet dieselben isolierten `orchestrator.main`-Prozesse wie die UI im Subprocess-Modus.

## Priorisierte Liste

| # | Erweiterung | Nutzen | Aufwand | Voraussetzung | Status |
|---|---|---|---|---|---|
| 1 | Diff-/Artifact-Viewer | Statt nur Pfad+Hash die tatsächlichen Änderungen je Datei sehen (`git diff` aus dem Worktree), inkl. neu/geändert/gelöscht | klein | nur lesend, Worktree liegt lokal vor | umgesetzt (Diff-Ansicht, commit `f21ea80`) |
| 2 | Apply-/Dry-run-Button | „Geprüften Stand übernehmen“ direkt aus der Detailseite, erst mit Vorschau, dann bestätigen | klein–mittel | Aufruf von `orchestrator.apply` mit Task-ID/Receipt | umgesetzt (commit `f21ea80`) |
| 3 | Neuer-Lauf-Formular | Ticket als Markdown einfügen/hochladen, Repo wählen, Researcher/Review-Mode/Max-Turns/Timeout setzen | mittel | Orchestrator als Subprozess starten oder Queue | umgesetzt (`POST /tasks`, Repo-Allowlist, Subprozess, Run console; commit `acbd48b`) |
| 4 | Test- und Fehlerausgabe | Volle Gate-/Testausgabe, Stacktraces und Reviewer-Begründung direkt in der Stage-Karte statt nur im Event-Payload | klein | Gate-Event trägt aktuell nur die letzten 2000 Zeichen; ggf. Artefakt-Event ergänzen | umgesetzt (`factory.output.published`, volle Ausgabe unter `_meta/<task>/outputs`; commit `acbd48b`) |
| 5 | Orchestrator als Worker/Queue | UI startet/überwacht viele Läufe, statt pro Klick einen CLI-Prozess zu spawnen | mittel–groß | Command-Kanal existiert; `orchestrator.worker` muss `factory.command.requested` per durablem Consumer abarbeiten | umgesetzt (`orchestrator.worker`, durabler Consumer, Ack nach `task.created`, Queue-Modus `mise run ui:queue`) |
| 6 | Start/Stopp/Pause/Repair | Lauf abbrechen, pausieren, manuell erneut reparieren | mittel–groß | Command-Kanal und In-Memory-RunRegistry vorhanden; Cancel-Endpoint, Persistenz und sauberes Beenden der Prozessgruppe fehlen | umgesetzt (Cancel/Pause/Resume, persistiertes Run-Register, SIGTERM-Cleanup der Agenten-/Test-Gruppen, Repair als neuer Lauf) |
| 7 | Human-in-the-Loop-Gate | Reviewer kann `needs_human` liefern; Mensch entscheidet „freigeben/abnehmen“ mit Begründung, Entscheidung wird als Event protokolliert | mittel | Review-Modus `needs_human` + `factory.human.decision`; Apply bleibt receipt-gebunden | umgesetzt (`REVIEW: NEEDS_HUMAN`, Human-Decision-Formular, an Review-Event + Changeset-Hash gebundenes Apply) |
| 8 | Klärungsfragen / Agent-Anweisung | Bei unklarem Ticket oder nach Gate-Reject gezielt eine kurze, protokollierte Anweisung an einen Agenten schicken | mittel–groß | strikte Isolation beachten: nur über Orchestrator, niemals direkter Memory-Zugriff | offen |
| 9 | Suche/Filter/Dashboard | Tasks nach Status, Repo, Zeitraum filtern; fehlgeschlagene Läufe gruppieren | klein–mittel | reine UI-Projektion auf dem bestehenden `EventIndex` | umgesetzt (`monitor/dashboard.py`, Filterformular, Status-Zähler, Fehlergruppen) |
| 10 | GitHub-/Git-Integration | Ticket aus Issue erzeugen, versiegelten Worktree als Branch/PR vorschlagen, Webhook-Trigger | groß | neue Integrationsschicht + Auth | offen |
| 11 | Notifications | Desktop/Webhook/CI-Benachrichtigung bei `gate`/`review` | klein–mittel | nur Konsument auf dem Stream | umgesetzt (`monitor/notifications.py`, durabler Consumer `factory-notifier`, Log/Desktop/Webhook, `mise run notify`) |
| 12 | Auth/ACL | Sobald die UI nicht mehr nur `127.0.0.1` ist, Rollen für Ansehen/Starten/Freigeben | mittel | vor jeder Remote-Freigabe nötig | offen |

## Was der aktuelle Stand bereits liefert

- **Command-Kanal:** `factory.command.requested` (mit Repo, Ticket-Pfad, Review-Mode, Max-Turns, Timeout, Researcher-Flag; bei Repair zusätzlich `repairOf`/`repairReason`) und `factory.command.rejected`. Der Monitor publiziert vor dem Start; die Task-ID wird vorab vergeben, damit die UI sofort verlinken kann. Im Queue-Modus konsumiert `orchestrator.worker` die Commands über den durablem Consumer `orchestrator-worker`; der Monitor spawnt dann keinen Prozess mehr (`mise run ui:queue`).
- **Worker/Queue:** Der Worker validiert Task-ID, Ticketpfad unterhalb von `_tickets/`, Repo-Allowlist und Limits erneut, dedupliziert über Command-`eventId`, vorhandene `task.created`-Events und ein persistentes Ledger und ackt ein Command erst nach `factory.task.created`. Abgelehnte Commands erscheinen als `factory.command.rejected` mit `source: worker`; ein Worker-Neustart erkennt laufende oder verwaiste Vorversuche und verhindert Doppelstarts. Die UI reiht bis zu 50 wartende Commands ein, der Worker begrenzt die Ausführung (Default 3 parallel).
- **Lauf-Kommandos:** `factory.task.cancelled`, `factory.task.paused`, `factory.task.resumed` mit `source: monitor`, PID, Grund und Exit-Code. Cancel beendet die Prozessgruppe des Orchestrators per SIGTERM/SIGKILL; der Orchestrator räumt beim SIGTERM seine registrierten Agenten- und Test-Gruppen ab. Pause/Resume nutzen SIGSTOP/SIGCONT.
- **Run-Registry:** `monitor.runs.RunManager` hält Prozesshandle, Ticket-Pfad, Repo, PID und Log-Pfad, begrenzt parallele Subprocess-Läufe (Default 3) und liefert Log-Tail für die Run console. Im Queue-Modus schreibt der Worker PID, Status und Exit-Code in dasselbe Register; die UI liest sie bei jedem Poll. Das Register `_runs/<taskId>.json` überlebt einen UI-Neustart; verwaiste Läufe werden als `lost` markiert. Das Register ist Betriebszustand, keine Evidence.
- **Manueller Repair:** ein neuer Lauf mit `--repair-reason`/`--repair-of`. Der Orchestrator veröffentlicht `factory.repair.started` (`manual: true`) vor dem Tester und gibt die Begründung an den ersten Builder-Versuch.
- **Output-Artefakte:** `factory.output.published` trägt Pfad, Zeichenzahl, SHA-256 und Truncation-Flag; der Text liegt unter `_meta/<taskId>/outputs/`. Der Monitor liest ausschließlich unterhalb von `_meta/`.
- **Aufräumen:** Artefakte verschwinden mit `_meta/<taskId>` (z. B. bei `--cleanup`); ein eigener Retention-Job existiert noch nicht.
- **Dashboard/Filter:** `monitor/dashboard.py` filtert die `TaskSummary`-Liste nach Status (`running`, `awaiting human`, `failed`, `done`, `cancelled`), Repo, Zeitraum (24 h/7 d/30 d) und Freitext; fehlgeschlagene Läufe werden nach `gate rejected`, `review rejected` usw. gruppiert. Die Startseite zeigt Zähler und Gruppen, das Polling übernimmt die aktiven Filter. Keine Schreibzugriffe.
- **Human-Gate:** `REVIEW: NEEDS_HUMAN <Grund>` wird zu `factory.review.needs_human`. Der Orchestrator versiegelt den Stand (`factory.run.sealed` mit `awaitingHuman: true`), kopiert aber nichts. Die Detailseite bietet **Approve/Reject** mit Pflicht-Begründung; die Entscheidung erscheint als `factory.human.decision` (Agent `human`) mit `reviewEventId` und `changesetHash`. Apply akzeptiert ein `needs_human`-Receipt nur mit einer passenden Genehmigung; `rejected` und abweichende Bindungen bleiben gesperrt.
- **Notifications:** `monitor/notifications.py` konsumiert `gate.*`, `review.*` und `factory.human.decision` über den durablen Consumer `factory-notifier`. Ausgabe geht an Log, optional Desktop (`osascript`/`notify-send`) und optional Webhook (`FACTORY_NOTIFY_WEBHOOK`); Dedupe über `eventId`, Zustellung best effort, Ack nach dem Versand.

## Empfohlene nächste Schritte

1. **Klärungsfragen / Agent-Anweisung (Nr. 8):** Nach einem Gate-Reject oder bei unklarem Ticket eine kurze, protokollierte Anweisung an genau einen Agenten schicken; ausschließlich über den Orchestrator, nie direkt in dessen Memory.
2. **Retention/Aufräumen:** Ein kleiner Job, der `_meta/<taskId>` und `_runs/<taskId>.*` nach einer Frist entfernt, ohne Stream-Evidence anzutasten.
3. **Auth/ACL (Nr. 12) und GitHub-Integration (Nr. 10):** Erst nach einer belastbaren Retention- und Rollenentscheidung; beide vergrößern die Angriffsfläche deutlich.
