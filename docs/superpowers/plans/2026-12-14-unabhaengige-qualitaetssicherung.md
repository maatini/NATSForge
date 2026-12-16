# NATSForge · Unabhängige Qualitätssicherung

**Planungsstand:** 14.12.2026 · **Basis:** `e962a7d` · **Entscheidung 16.12.2026:** Operator-GO für die verbindliche Zweiteilung auf Grundlage der durchgeführten Offline-Prüfungen; kein GO für kostenpflichtige Modellserien.

**Aktuelle Abweichung vom ursprünglichen Ablauf:** Der Operator verzichtet auf den vorgeschalteten echten Modellvergleich als Aktivierungsvoraussetzung. [Split Review v1](../specs/2026-12-16-split-review-v1.md) implementiert zwei unabhängige Prüfaufträge innerhalb der bestehenden Review-Stage samt Auftrag-, Siegel-, Replay- und Receipt-Bindung. Das belegt keinen empirischen Zusatznutzen und erklärt QS-1/QS-2/QS-3 nicht nachträglich für abgeschlossen.

**Historischer Umsetzungsstand vor diesem GO:** [Offline-Kalibrierung und A–D-Probelauf](../../REVIEW-CALIBRATION.md) implementiert und wiederholt. Vertragsbestätigung, verdeckte Testfamilien, Modellvergleich und verbindliche Integration stehen aus.

**Ergänzung 16.12.2026:** [Reproduktionsbündel v1](../specs/2026-12-16-review-calibration-bundle.md) automatisiert die doppelte Offline-Kalibrierung samt Quell- und Berichtshashes. Es bestätigt keine Verträge, führt keine echten Modelle aus und aktiviert QS-4 nicht. Die [Abnahmetabelle](../../REVIEW-CALIBRATION.md#noch-erforderliche-abnahmen) trennt vorhandene Werkzeuge von offenen Nachweisen.

**Ziel:** Fehler erkennen, die trotz grünem Gate und plausibler Implementierung beim Nutzer ankommen würden. Für jede Pflichtanforderung soll nachvollziehbar sein, *was* geprüft wurde, *an welchem Stand* und *wodurch* das Ergebnis belegt ist. Ob zwei Reviewer dafür besser sind als einer, wird gemessen, nicht vorausgesetzt.

**Erste Entscheidung:** Zunächst den heutigen Reviewer und den unabhängigen Prüfmaßstab an denselben Änderungen vergleichbar machen. Danach atomare Kriterien und prüfbare Nachweise erproben. Erst wenn ein kontrollierter Vergleich einen Zusatznutzen zeigt, die technische und die fachliche Prüfung als getrennte Modellaufrufe in den Freigabepfad aufnehmen.

## 1. Ausgangslage und Grenzen

| Heute vorhanden | Was noch nicht belegt ist |
|---|---|
| [Abnahmevertrag v1](../specs/2026-12-13-acceptance-v1.md): Freitextzeilen und explizite Kriterien, Pflichtstatus, `review`/`contains`, Pfadgrenzen und Vertragshash | In [18 Merge-Tickets](../../ANALYSE.md#drei-reproduzierte-befunde) stehen 18 Vertragskriterien 78 unabhängigen Prüfkriterien gegenüber. Das ist ein Unterschied der Auflösung, kein Nachweis von 60 übersehenen Anforderungen. |
| [Verifier](../../../agents/verifier.py) und [Reviewer](../../../agents/reviewer.py): mechanisches Gate, danach ein lesender Reviewer mit Diff, Architekturhinweis, Kriterien und Gate-Nachweis | Ein grüner Testlauf belegt nicht jeden Randfall. Ein Status pro ID ist noch keine überprüfte Referenz auf einen einzelnen Test. |
| [Freigabe](../../../orchestrator/outcome.py), [Siegel](../../../orchestrator/sealing.py) und [Apply](../../../orchestrator/apply.py) binden den geprüften Stand und seine Referenzen | Hashgleichheit beweist weder fachliche Richtigkeit noch die Identität des Ausstellers. |
| [Qualitätskatalog v4](../../QUALITY.md): 30 Referenzen angenommen, 243 fehlerhafte Varianten abgewiesen, davon 132 Negativkontrollen der Merge-Strategien | Das kalibriert den externen Auswerter, nicht den Live-Reviewer. Die simulierten Freigaben sind keine Modellmessung. |

**Umfang:** `implement`, `refactor`, `docs`. `test-only` und `research-only` bleiben Output-Strategien ohne Merge-Freigabe. Kein neuer Reparaturpfad, kein Task-DAG, keine neue UI, kein vierter Startweg. Die bestehenden Modellprofilserien mit 20 bzw. 180 Läufen aus [QUALITY.md](../../QUALITY.md#modellvergleich-offline-vorbereiten) bleiben ein eigenes Experiment.

## 2. Wer prüft was?

| Instanz | Verantwortung und zulässiger Kontext | Grenze |
|---|---|---|
| Auftraggeber | Bestätigt Anforderungen, Priorität und fachliche Beispiele vor dem Lauf. | Nur er klärt Mehrdeutigkeiten oder ändert das Soll. |
| Verifier | Testvertrag, Pfade, Tester-Lock, mechanische Kriterien und kanonischer Changeset. | Bleibt deterministisch und verpflichtend. |
| Code Review | Architektur, Wartbarkeit, Regressionen, Sicherheit, Testintegrität. Liest Diff, Repository, technische Regeln und relevante Änderungsabsicht. | Keine Bewertung anhand des Builder-Plans. |
| Acceptance Review | Erfüllung jeder Anforderung, Randfälle, unerwünschte Erweiterungen. Liest bestätigte Kriterien, Diff, Repository und freigegebene Prüfbelege. | Keine eigenen Shell-Aufrufe, keine selbst bescheinigten Testläufe. |
| Szenario-Prüfung | Führt unabhängig erstellte Verhaltensproben auf einer separaten Kopie aus. | Darf weder das geprüfte Artefakt verändern noch selbst freigeben. |
| Control Plane | Validiert Herkunft, Bindung und Vollständigkeit; führt Urteile nach festen Regeln zusammen. | Kein Modell stimmt über ein rotes Gate oder fehlende Pflichtbelege ab. |

Die beiden Review-Perspektiven sind zunächst **Prüfaufträge**, keine neuen Agentenrollen. Sie sehen weder Builder-Konversation noch gegenseitige Urteile. Derselbe Stand bedeutet dieselbe Basisrevision plus denselben geprüften Changeset, nicht nur denselben Diff-Text.

**Zwei getrennte Szenariensätze:** Betriebsprüfungen dürfen später die Freigabe beeinflussen und begrenztes Fehlerfeedback liefern. Ein zurückgehaltener Satz dient ausschließlich der Erfolgsmessung. Dessen Fälle, Sollwerte und Labels bleiben für Produktion, Reviewer und Reparatur unsichtbar. Er wird erst nach Fixierung der Urteile ausgewertet. Offline-Berichte verändern niemals Events, Receipts oder Freigaben.

## 3. Arbeitspakete und Abnahme

### QS-0 · Referenz und Messprotokoll einfrieren — zuerst, ohne Modelle

- [x] Pilot und Vollkontrollen gemäß [Anleitung](../../QUALITY.md#pilot-wiederholen) je zweimal offline ausführen. Version, Commit, Eingabe- und Berichtshashes festhalten. Bei Abweichungen erst den Auswerter klären. Erneut vollständig reproduziert am 16.12.2026; [Bericht und Hashes](../../REVIEW-CALIBRATION.md#wiederholung-vom-16122026).
- [ ] Für die 18 Merge-Aufgaben eine Prüftabelle anlegen: Ticketstelle → fachliche Teilanforderung → Prüfmethode → positive und negative Variante → erwarteter Befund. Alle 78 Katalogkriterien zuordnen. Zusätzliche Annahmen des Auswerters ausdrücklich kennzeichnen, nicht stillschweigend zu Anforderungen machen.
- [ ] Technische Fehler, die der fachliche Katalog nicht erfasst, durch separat versionierte Paare ergänzen, etwa eine verhaltensgleiche Änderung mit bzw. ohne Verstoß gegen eine vorab festgelegte Architekturregel. Zwei Personen bewerten strittige Fälle unabhängig und ohne Kenntnis der Modellurteile; ungelöste Fälle bleiben ungeklärt.
- [ ] Pro Kandidat dokumentieren, ob er das echte Gate erreicht und besteht. Nur Gate-Pässe mit vollständigem Prüfkontext zählen zum primären Reviewer-Vergleich. Bereits am Gate erkannte Fehler separat ausweisen. Keine fiktiven Gate-Pässe als Betriebsdaten verwenden.
- [ ] Entwicklungs- und zurückgehaltene Fälle nach Aufgabenfamilie trennen, nicht nach Mutante. Bekannte v4-Beispiele sind Kalibrierung, keine geheimen Tests. Neue, bisher ungesehene Fälle vor dem Vergleich reservieren.

**Abnahme:** Reproduzierbare v4-Kontrollen, vollständig begründete Zuordnung, getrennte technische und fachliche Sollurteile und ein eingefrorenes Vergleichsprotokoll. Kein Modellbudget erforderlich. **Stopp**, wenn Gate-Pässe, Negativfälle oder eindeutige Sollurteile für eine belastbare Aussage fehlen; zuerst den Prüfbestand ergänzen.

### QS-1 · Anforderungen einzeln prüfbar machen — nach QS-0

- [ ] Zuerst mit dem vorhandenen `acceptance-v1`-Block arbeiten. Pro Aussage stabile ID, Originalbezug, Pflichtstatus und geeigneten Nachweis festlegen. Bedingungen, Grenzwerte und verbotene Nebenwirkungen einzeln formulieren. Die Zuordnung zum Original außerhalb des v1-Formats dokumentieren, keine unbekannten Felder einschleusen.
- [ ] Zusammengesetzte Freitextzeilen nicht zusätzlich zu ihren Einzelkriterien als Sammelpflicht stehen lassen. Umformulierte Tickets als eigene, vom Auftraggeber bestätigte Version behandeln. Keine automatische Löschung, Herabstufung oder Ergänzung von Anforderungen durch ein Modell.
- [ ] Beispiel `search`: Unicode-Suche mit `casefold`, Originalreihenfolge, Duplikate, leere Suchanfrage, unveränderte Eingaben und wirksame Regressionstests getrennt bewerten. Eine korrekte Suche ohne geforderte Tests ist keine vollständige Lieferung.
- [ ] Tests zuerst in [test_acceptance.py](../../../tests/test_acceptance.py): doppelte IDs, fehlende Pflichten, optionale Kriterien, geänderter Vertrag bei Resume und unveränderte Pfadgrenzen. Nur bei belegten Lücken eine neue Vertragsversion entwerfen.

**Abnahme:** Jede verbindliche Ticketstelle ist auf mindestens ein bestätigtes Kriterium zurückführbar und umgekehrt. Unklarheiten gehen vor dem Start an den Auftraggeber. Geänderte Tickets erhalten neue Identitäten; Vergleichspaare werden über den Kandidaten, nicht durch Wiederverwendung einer Freigabe gebildet.

### QS-2 · Unabhängige Verhaltensproben und Nachweise — parallel zu QS-1 vorbereiten

- [ ] [Katalog](../../../scripts/quality/catalog.py), [Prüfungen](../../../scripts/quality/checks.py) und [Gegenbeispiele](../../../scripts/quality/examples.py) wiederverwenden. `implement`: Grenzwerte und Eingabeinvarianten; `refactor`: API- und Verhaltensäquivalenz; `docs`: Beispiel, Standardwert und tatsächliches Verhalten abgleichen. Je Prüfung mindestens eine korrekte und eine gezielt falsche Variante.
- [ ] Zunächst ausschließlich vertrauenswürdige lokale Kontrollstände offline prüfen. Für fremden Code vorab isolierte Ausführung nachweisen: unveränderliche Eingabe, flüchtiger Schreibbereich, keine Secrets, kein Netzwerk oder JetStream-Zugriff, Ressourcenlimits. Sollwerte und Auswertung außerhalb des Kandidatenprozesses halten. Der bestehende Docker-Modus für den Testbefehl reicht dafür nicht aus.
- [ ] Im Entwurf pro Kriterium festlegen, welcher Beleg erforderlich ist. Beispiel: `AC-UNICODE` → versionierte Szenario-ID → Ausführungsreferenz → beobachtetes Ergebnis. Quellbelege mit Pfad, Dateihash und Zeilenbereich am Snapshot prüfen. Ein Quellverweis ersetzt keinen vorgeschriebenen Lauf; ein Testname im Modelltext ist kein Ausführungsbeleg.
- [ ] Bindung an Task, Prüfrunde, Basis, Gate-ID, `changesetHash`, `contractHash` und Prüfversion testen. Fehlende, alte, widersprüchliche oder fremde Belege, leere Testauswahl, Timeout und Infrastrukturfehler von reproduzierbar falschem Verhalten unterscheiden. Erstere sperren, Letzteres ist ein fachlicher Fehler.

**Abnahme:** Eine fehlerhafte Suche mit grünen Produktionstests scheitert unabhängig, die Referenz besteht. Ein fingierter Testpass, ein Beleg eines anderen Stands und ein abgebrochener Prüflauf können keine Freigabe begründen. Bevor Prüfungen verbindlich werden, müssen Ausführung und Herkunft der Belege gemäß [Threat Model](../../THREAT-MODEL.md) abgesichert sein. Host-Prozesse und lokales JetStream allein leisten das nicht.

### QS-3 · Zusatznutzen der Reviewer messen — nach QS-1 und QS-2, nur mit separatem GO

Gepaarter Vergleich an eingefrorenen Kandidaten. Zuerst mit Testdoubles Protokoll und Auswertung prüfen. Danach nur mit freigegebenem Modell, Preisbasis, Gesamtlimit beim Anbieter und Abbruchregeln reale Reviews durchführen. Kein Apply. Bei unbekannten Kosten, Modellwechsel oder ausgeschöpftem Limit stoppen.

| Variante | Vertrag | Prüfbelege im Kontext | Review | Vergleichsfrage |
|---|---|---|---|---|
| A | heutiges Ticket | heutiger Stand | kombiniert | Welche Fehler entgehen dem heutigen Reviewer? |
| B | atomar | wie A | kombiniert | Was bringt allein der präzisere Vertrag? |
| C | wie B | zusätzlich unabhängige Betriebsprüfungen | kombiniert | Was bringen ausführbare Nachweise? |
| D | wie B | wie C | technisch und fachlich getrennt | Was bringt die Trennung gegenüber C? |

- [ ] Je Variante frischen Kontext und passende, neu gebundene Gate-Evidence verwenden. Modellversion, Effort, Werkzeugrechte, Repository und Gesamtbudget pro Kandidat konstant halten; bei D das Budget aufteilen. Reihenfolge ausbalancieren, mindestens drei Wiederholungen je Kandidat und Variante vorsehen. Keine Ergebnisse zwischen Varianten teilen.
- [ ] Die Entscheidung jeder Variante vor Auflösung der unabhängigen Sollurteile speichern. Fehlerursache trennen: Vertragslücke, falscher Prüfmaßstab, Gate, Review, fehlender Beleg oder Infrastruktur. Übereinstimmende Fehlurteile beider Reviewer gesondert untersuchen.
- [ ] Vorab Mindestverbesserung, zulässige Mehrablehnungen, Eskalationsquote, Laufzeit- und Kostenobergrenze mit dem Operator festlegen. Absolutzahlen und gepaarte Differenzen mit Unsicherheitsintervallen nach Aufgabenfamilie berichten. Wiederholungen und Varianten desselben Tickets sind keine unabhängigen Tickets.

**Abnahme:** Für jeden Vergleich liegt ein Bericht mit Fehlfällen und Entscheidung vor. D nur weiterverfolgen, wenn es gegenüber C die vereinbarte Verbesserung innerhalb aller Grenzen erreicht. Bei unklarer Datenlage keine Umstellung. Ein Review-Vergleich belegt noch keine höhere Lieferquote der gesamten Fabrik.

### QS-4 · Freigabepfad absichern — erst nach Auswahl der Variante

**Vor jedem Eingriff:** [Projektregeln](../../../AGENTS.md) und Scope-Freeze beachten. Protokoll, Berechtigungen, Migration und Rücknahme in `docs/superpowers/specs/` festlegen und das Threat Model ergänzen, insbesondere vor neuen Rollen oder Eventtypen. Bestehende Startwege und `RunSpec` beibehalten. Keine neue verbindliche Evidence aus Dateien oder Monitorzustand ableiten.

- [ ] Die erforderlichen Prüfungen vor dem Lauf deterministisch festlegen und im Auftrag einfrieren. Für D beide Prüfungen innerhalb der bestehenden Review-Stage auf demselben schreibgeschützten Stand ausführen. Keine Herabstufung bei Ausfall eines Reviewers.
- [ ] Eine reine Aggregationsfunktion ergänzen. Bestehende Regeln in `acceptance_review`, `checked_review` und `decide_outcome` wiederverwenden. Die folgende Tabelle gilt in Reihenfolge; nur vollständige, gültige Urteile dürfen fachlich aggregiert werden.

| Erste zutreffende Bedingung | Entscheidung | Folge |
|---|---|---|
| Gate nicht bestanden oder zurückgezogen | gesperrt | Kein Review-Pass, kein Siegel |
| Pflichtprüfung fehlt, ist ungültig, abgebrochen oder falsch gebunden | `unavailable` | Kein Siegel, keine manuelle Umgehung |
| Mindestens ein `rejected`, Pflicht-`FAILED` oder nachgewiesener Pflichtverstoß | `rejected` | Keine Freigabe, auch nicht bei gleichzeitigem `needs_human` |
| Mindestens ein `needs_human` oder fachliches Pflicht-`NOT_VERIFIED` bei vollständigen Belegen | `needs_human` | Nur wartendes Siegel; keine automatische Übernahme |
| Alle verlangten Urteile explizit `passed`, alle Pflichten `VERIFIED` | `passed` | Reguläre Siegel- und Receipt-Prüfung, Apply nur auf Anforderung |

- [ ] In `events/schema.py` das geschlossene Protokoll, in `orchestrator/stages_review.py` die Koordination und in `orchestrator/sealing.py`, `evidence.py`, `checkpoint.py` und `apply.py` die Referenzkette bis zum Receipt prüfen. Das Gesamturteil muss auf die konkreten Teilurteile und Belege verweisen. Menschliche Zustimmung nur zum gebundenen wartenden Urteil, nie anstelle eines Pflichtbelegs.
- [ ] Nach Änderung des Artefakts Gate und nachgelagerte Prüfungen verwerfen; bei geändertem Auftrag neu starten. Kein Mischen von Teilurteilen über Reparaturen oder Resume. CLI, Worker und Monitor müssen dieselbe Entscheidung projizieren; der Monitor erfindet keine Belege.
- [ ] Testmatrix: alle Urteilspaare einschließlich fehlender Ergebnisse, verspätete Dubletten, falsche IDs/Hashes, Mutation zwischen Prüfungen, Absturz nach erstem Urteil, fehlende Historie, unpassende menschliche Entscheidung und geänderter Stand vor Apply. Auch den separaten Receipt-basierten CLI-Apply und unveränderte Output-Pfade prüfen.

**Abnahme und Rücknahme:** Zuerst nur parallel beobachten, ohne die bestehende Freigabe zu verändern. Vor Aktivierung alle Sperrfälle nachweislich ohne Übernahme, identische Entscheidungen bei Replay und Resume und gesondertes Operator-GO. Bei Abweichungen neue Starts stoppen, Belege sichern und nur für neue Tasks zur vorherigen Version zurückkehren. Alte Receipts und offene Aufträge nie als neue Prüfungen umdeuten.

## 4. Messgrößen und gemeinsame Abschlussprüfung

| Messgröße | Zähler / Nenner |
|---|---|
| Fehlannahmerate | fälschlich bestandene / alle nachweislich fehlerhaften Kandidaten |
| Fehleranteil unter Freigaben (`false_approvals` in v4) | fehlerhafte Freigaben / alle unabhängig geprüften Freigaben |
| Fehlablehnungsrate | explizit abgelehnte korrekte / alle nachweislich korrekten Kandidaten |
| Eskalation und Ausfall | `needs_human` bzw. `unavailable` jeweils / alle gestarteten Reviews |
| Präzision und Trefferquote | bestätigte eindeutige Befunde / alle gemeldeten Befunde bzw. / alle bekannten Fehler |
| Anforderungsabdeckung | unabhängig nachgewiesene Pflichten / alle bestätigten Pflichten |
| Aufwand | Tokens, Kosten und Wandzeit je Variante einschließlich Ausfällen; im späteren End-to-End-Vergleich Gesamtkosten aller Starts / korrekte Lieferungen |

Je Strategie und Prüfvariante ausweisen. Ungeklärte Sollurteile und ungeprüfte Freigaben separat zählen. Ein leerer Nenner bedeutet „nicht bestimmbar“. Keine Verbesserung durch bloßes Eskalieren: zusätzlich die automatisch bestandenen korrekten Kandidaten unter allen korrekten Kandidaten berichten.

Für spätere Umsetzung jedes Paket **Test zuerst**, schnelle Tests ohne NATS mit `tests/fakes/`, dann `mise run lint`, `mise run typecheck`, `mise run test`. Vor verbindlichen Änderungen zusätzlich `mise run coverage` und `mise run test:all` mit isoliertem JetStream. Reale Modellläufe, Wave 5 und Host-UI sind nicht freigegeben.

**Historischer nächster Schritt vor dem Operator-GO vom 16.12.2026:** nur QS-0 beauftragen. Ergebnis sind Prüftabelle, reproduzierbarer Kontrollbericht und ein Vorschlag für die Vergleichsgrenzen. Erst auf dieser Grundlage über die Vertragsvarianten und die Kosten eines Reviewer-Experiments entscheiden.
