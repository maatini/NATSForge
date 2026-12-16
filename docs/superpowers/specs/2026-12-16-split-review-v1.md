# Split Review v1 — verbindliche technische und fachliche Prüfung

## Entscheidung

16.12.2026: Der Operator akzeptiert die bisherigen Offline-Prüfungen als Grundlage
und beauftragt ausdrücklich die Umsetzung der Zweiteilung. Damit wird die im
[QS-Plan](../plans/2026-12-14-unabhaengige-qualitaetssicherung.md) vorgesehene
Reihenfolge geändert: Ein nachgewiesener Zusatznutzen aus einem echten
Modellvergleich ist **keine vorgetäuschte Voraussetzung** dieser Aktivierung.
Es gibt weiterhin keinen solchen Nachweis. Unabhängige Szenarien und bestätigte
atomare Vertragsvorschläge werden dadurch nicht automatisch Produktionsbelege.

Die Änderung betrifft die bestehende Review-Stage von Merge-Strategien. Keine
neue Agentenrolle, Strategie, Eventart, UI oder Startmöglichkeit. CLI, Worker und
Monitor starten weiterhin ausschließlich über `RunSpec`. Output-Strategien
bleiben unverändert.

## Ablauf und Budgets

Der bestehende Reviewer-Prozess führt zwei getrennte SDK-`query`-Aufrufe aus,
jeweils mit frischem Kontext, eigenem Systemprompt und eigenem Textsammler:

1. **Code Review:** Architektur, Wartbarkeit, Regressionen, Sicherheit und
   Testintegrität. Kriterien dienen als bestätigte Änderungsabsicht.
2. **Acceptance Review:** jedes bestätigte Kriterium, Randfälle und unerwünschte
   Erweiterungen. Vollständige `results` auch bei `rejected`.

Beide sehen denselben Diff, dieselben Kriterien und ausschließlich denselben
Gate-Pass. Keine Builder-Konversation, kein Plan, keine gegenseitigen Urteile
oder Werkzeugprotokolle. Transkripte werden erst nach beiden Aufrufen außerhalb
des Worktrees gespeichert. Die gemeinsame Policy aus `agents/harness.py` erlaubt
beiden ausschließlich `Read`, `Glob`, `Grep`, ohne Bash, Schreibwerkzeuge, MCP
oder Projekt-/Benutzereinstellungen. Das ist Prozesspolicy, keine OS-Sandbox.

Beide verwenden das bestehende Modellrouting `reviewer`, einschließlich dessen
konfiguriertem Provider-Fallback und Effort. Das bisherige Gesamt-Turn-Budget wird
geteilt: Code erhält `floor(n/2)`, Acceptance den Rest. Unter zwei Turns wird
gesperrt. Das bestehende Stage-Timeout gilt für beide zusammen. Es gibt keinen
Fallback auf ein einzelnes Review. Zwei Modellaufrufe können trotz gleichem
Turn-Budget mehr Eingabetokens kosten; keine Live-Läufe sind Teil der Umsetzung.

Vor jedem Aufruf und danach werden Git-Basis, Changeset und aktueller Gate-Pass
geprüft. Ein neuer Gate-Pass mit anderer Event-ID, Gate-Rücknahme, Reparatur,
Changeset-Event oder Datei-/Basisänderung macht die Prüfung ungültig. Eine
Änderung nach den Reviews wird zusätzlich vor Siegel und Apply geprüft.

## Evidence-Vertrag

`order_record` friert `reviewProtocol: "split-v1"` ein. Der Task-Ursprung trägt
denselben Marker; er ist über den bestehenden `orderHash` an den Auftrag gebunden.
Es gibt keine konfigurierbare Abschwächung und keinen zusätzlichen CLI-Schalter.

Die vorhandenen `factory.review.passed`, `.rejected`, `.needs_human` enthalten
bei einer vollständigen Doppelprüfung ein geschlossenes `reviewPair`:

- `protocol`, `taskId`, neue `roundId`, `gateEventId`, `baseCommit`,
  `changesetHash`, `contractHash`;
- `criteria`: IDs und verbindlicher Pflichtstatus des bestätigten Vertrags;
- `reviews`: genau zwei Einträge in Reihenfolge `code`, `acceptance`;
- je Teilurteil: `perspective`, `binding`, `verdict`, `reason`,
  `changesetHash`, `results` (Code leer, Acceptance vollständig).

`binding` ist SHA-256 des Kontextes und der Perspektive. Das gesamte Objekt wird
zusätzlich über `reviewProofHash` im Siegel gebunden. Die Teilurteile werden
**atomar im selben Review-Event** gespeichert: keine Teil-Pass-Events, die der
Monitor oder ein bestehender Consumer als Gesamtfreigabe missverstehen könnte.
Ein Absturz nach dem ersten Aufruf hinterlässt keine Freigabe. Die vorhandene
Top-Level-`acceptance` ist exakt die fachliche Ergebnismenge aus dem Paar.

`events/review_pair.py` validiert die geschlossene Struktur;
`orchestrator/review_pair.py` enthält die reine gemeinsame Aggregation:

1. unvollständig, ungültig oder falsch gebunden → `unavailable`;
2. irgendein `rejected` oder verpflichtendes `FAILED` → `rejected`;
3. irgendein `needs_human` oder verpflichtendes `NOT_VERIFIED` → `needs_human`;
4. sonst ausschließlich zwei explizite Passes → `passed`.

Bei `unavailable` wird kein vollständiges Paar behauptet. Alle Kriterien müssen
auch bei einer Ablehnung vorliegen; optionale Fehler blockieren nicht von selbst.
Ein positives technisches Urteil kann ein fachliches Problem nicht aufheben.

## Freigabe, Wiederaufnahme und Apply

`checked_review` prüft das Paar gegen Auftrag, Vertrag, Basis und letzten
Gate-Pass. `verified_seal` verwendet dieselbe Aggregation für Monitor und Replay.
Ein neuer Task-Ursprung mit `split-v1` akzeptiert niemals ein altes Einzelreview.
Ein späteres Review mit neuer ID ersetzt das versiegelte Review nicht, auch bei
gleichem Diff. Identische Wiederauslieferung desselben Events bleibt zulässig.

Neue Receipts speichern `reviewProtocol` und das vollständige `reviewPair`.
Das Siegel speichert Protokoll und Hash des Paares. Resume vergleicht Receipt,
Siegel und Auftrag. Der eigenständige Receipt-basierte CLI-Apply prüft beide
Teilurteile auch ohne Monitor oder NATS. Menschliche Zustimmung ist weiterhin
nur für ein gültiges, vollständig gebundenes `needs_human` möglich, niemals als
Ersatz für fehlende Prüfung. Die Git-Basis wird zusätzlich beim Apply geprüft.

Hashes sind keine Authentifizierung: Wer lokale Receipts beliebig ersetzen oder
beliebige NATS-Events publizieren kann, kann weiterhin Evidence fälschen.
Insbesondere kann Offline-Apply ein vollständig als Legacy umgeschriebenes Receipt
nicht von einem echten Legacy-Receipt unterscheiden. Diese bestehende lokale
Vertrauensgrenze wird nicht durch das Zweitreview behoben.

## Migration und Rücknahme

- Neue Aufträge erhalten automatisch `split-v1`.
- Alte Checkpoints ohne diesen eingefrorenen Marker dürfen nicht unter neuer
  Version fortgesetzt werden; neuer Task erforderlich.
- Bereits versiegelte Legacy-Receipts bleiben nach ihren bisherigen Regeln
  nutzbar und werden **nicht** zu Doppelprüfungen umgedeutet.
- Direkte Reviewer-Diagnoseaufrufe ohne Abnahmevertrag behalten den bisherigen
  Einzel-/Demo-Pfad. Sie sind kein Freigabepfad für neue Pipeline-Aufträge.
- Bei Rücknahme zuerst neue Starts stoppen; nur neue Tasks mit alter Software
  starten. Neue offene Aufträge und Receipts nicht umschreiben oder downgraden.

## Prüfung

Testmatrix umfasst Urteilspaare, Pflicht-/optionale Kriterien, unvollständige
Ablehnungen, unbekannte Felder, falsche IDs/Hashes/Prüfrunden, fehlende Teilurteile,
getrennte SDK-Kontexte und Toolrechte, Budgetteilung, Crash des zweiten Aufrufs,
Gate-/Basis-/Dateidrift, verspätete Dubletten, Resume ohne Protokollmarker sowie
Receipt-/Siegelbindung und eigenständiges Apply. Vor Abschluss: Fast-Suite,
Lint, Typprüfung, Coverage und isolierte NATS-Integration ohne echte Modelle.

### Verifikation am 16.12.2026

- `mise run lint`: erfolgreich.
- `mise run typecheck`: erfolgreich, 90 Quelldateien.
- Größen-Ratchets: erfolgreich.
- `mise run test:all`: 1.786 bestanden, 2 übersprungen; isolierter nativer
  NATS-Server, keine Modelle. Die 177 Integrationstests sind enthalten.
- Anschließend ergänzte Tests für vollständiges Receipt-basiertes CLI-Apply und
  unvollständiges Review trotz menschlicher Zustimmung sind in der letzten
  schnellen Suite und Coverage enthalten.
- `mise run test`: 1.611 bestanden, 2 übersprungen, 177 Integrationstests abgewählt.
- `mise run coverage`: ebenfalls 1.611 bestanden; 89,95 % bei einer Grenze von 85 %.

Die lokale Testsuite verwendet Fakes für Modelle. Sie belegt die Protokoll- und
Freigabelogik, nicht eine bessere fachliche Erkennungsrate echter Reviewer.
Es wurden keine Provider-Läufe, Host-UI oder Übernahmen in ein Operator-Zielprojekt
gestartet und keine Commits erstellt.
