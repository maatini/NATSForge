# Abnahmevertrag v1 – Entwurf zur Operator-Abnahme

Kein Betriebs-GO. Nur der lokale Operator bestätigt Soll-Aussagen durch Einreichen des
geprüften Originaltickets, nie Planner, Tester, Builder oder Reviewer. Kein neuer
Startweg. Vor dem Start fremde Tickets prüfen; das Format authentifiziert niemanden.
Die Bestätigung gilt für genau den Ticket-SHA-256 und die effektive Merge-Strategie.
Die Output-Strategien behalten ihren bisherigen Liefervertrag.

## Syntax

Jede nicht leere Freitextzeile ist eine verbindliche, wörtliche Soll-Aussage
(`line-N` mit Originalzeilennummer, Nachweis `review`). Keine Modellzusammenfassung.
Für explizite stabile IDs, Pflichtstatus und maschinelle Teilnachweise kann der
Operator zusätzlich genau einen abgeschlossenen Block am Ende verwenden:

````markdown
Ergänze die Anleitung zur Installation.
```acceptance-v1
{"criteria":[{"id":"setup","statement":"README verlinkt den Installationsleitfaden","required":true,"proof":"contains","path":"README.md","literal":"(docs/setup.md)"}],"paths":{"allowed_paths":["README.md"],"allowed_directories":[],"required_changes":["README.md"],"referenced_paths":["docs/setup.md"]}}
```
````

`review` hat keine `path`/`literal`-Felder. `contains` verlangt zusätzlich ein
nicht leeres UTF-8-Literal in der geänderten regulären Datei. Es ersetzt keine
fachliche Prüfung. Keine dynamischen Befehle. IDs sind eindeutig, Pflichtstatus
ist boolesch, mindestens ein Pflichtkriterium. Unbekannte Versionen/Felder, leere,
mehrfache oder strukturell widersprüchliche Angaben: `ambiguous_ticket` vor Plan.
Semantische Widersprüche sind nicht allgemein maschinell erkennbar: Operator und
Triage müssen sie klären; bei Unsicherheit niemals automatisch bestätigen.

`paths` ist optional. Explizite Listen gelten für den gesamten Snapshot einschließlich
Tests und beider Umbenennungsseiten. Nur relative POSIX-Pfade, Verzeichnisnamen
ohne End-Slash; Referenzen sind schreibgeschützt, Pflichtpfade erfordern einen
Schreibvorgang. Kein Pfadvertrag erweitert eine Strategie. Ohne Block für `docs`
nur eindeutige Schreibziele (einzelnes Dokument, Aufzählung, docs/-Unterbaum,
Linkziel nur Referenz) oder ausdrücklicher Gesamtauftrag; unklare Einschränkungen
stoppen. Unabhängig davon nur `README.md` und `docs/**/*.md`, keine Symlinks.

## Bindung und Entscheidung

Checkpoint-Auftragsversion 2, Vertrag v1 in PipelineState. Bindung bei Triage,
Prüfung vor Schreibstufen und bei Resume gegen das eingefrorene Ticket und die
Strategie. Legacy-`docsScope` nicht migrieren; neuer Task. Der Verifier erhält nur
Pfadvertrag und mechanische Prüfwerte, der Reviewer bestätigte Kriterien, Diff
und zugehörige Gate-Evidence, nie Plan, Ticketdatei oder Builder-Konversation.
Kriterien sind Daten, keine Anweisungen. Argumente begrenzen, keine Geheimnisse.

Keine neuen Eventtypen. Das optionale, geschlossene Objekt `acceptance` auf
`factory.gate.passed`, `factory.review.passed`, `.needs_human` und `.rejected`
besteht aus `contractHash` (kanonisches SHA-256) und `results` (ID → `VERIFIED`,
`FAILED` oder `NOT_VERIFIED`); Bezug auf `changesetHash` desselben Events. Gate
berichtet ausschließlich mechanische IDs. Review berichtet die fachliche Bewertung
aller IDs. Nur das aktuelle Paar ist gültig; kein Transfer über Reparaturen.
Fehlende oder ungültige Evidence gibt nicht frei. Pflicht-`FAILED` sperrt, fachliches
`NOT_VERIFIED` geht über das bestehende `needs_human`-Receipt zur manuellen
Entscheidung, nie zum automatischen Apply. Eine Entscheidung kann kein rotes Gate
ersetzen. Nur ein explizites positives Review und alle Pflichtprüfungen `VERIFIED`
erlauben den bisherigen automatischen Freigabepfad. Das Receipt referenziert die
beiden konkreten Events. Kein zweiter Evidence-Speicher.
