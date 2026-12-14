# SWE-bench Lite · Offline-Prüfstand für NATSForge

[Plan](superpowers/plans/2026-12-14-reproduzierbare-benchmark-tests.md) · [Manifest](../benchmarks/lite-v1.json) · [Testvertrag](TARGET-CONTRACT.md) · [Sicherheitsgrenzen](THREAT-MODEL.md)

**Stand 14.12.2026: fünf Kandidaten, keine validierte Live-Suite.** Die Werkzeuge importieren Daten, erzeugen Prüfaufträge und werten archivierte Ergebnisse aus. Sie starten weder die Fabrik noch Container oder Modelle. Insbesondere bedeutet `bench:smoke` **nur Planung**. Kein Apply. Keine neue Evidence-Quelle für die Fabrik.

## 1. Was jetzt ohne Provider möglich ist

Im eingerichteten Projekt mit mise, auf einer vertrauenswürdigen Operator-Maschine:

```bash
mise exec -- python -m pytest -q tests/test_benchmarks.py
umask 077
base="$(mktemp -d)"
archive="$base/operator"
mise run bench:import -- "$archive" --download
mise run bench:import -- "$base/replay" --archive "$archive"
diff -qr "$archive" "$base/replay"
```

Der erste Import lädt über die Hugging-Face-Rows-API jeweils 300 Testinstanzen aus [Princeton Lite](https://huggingface.co/datasets/princeton-nlp/SWE-bench_Lite/tree/6ec7bb89b9342f664a54a6e0a6ea6501d3437cc2) und [SWE-bench Lite](https://huggingface.co/datasets/SWE-bench/SWE-bench_Lite/tree/b0dde1093fe417d83b7184254edf8199c1f0dff5). Der zweite Import ist offline. Die API liefert den aktuellen Stand; eine andere Revision, abgeschnittene Zellen oder abweichende SHA-256-Werte sperren den Import. Für eine Wiederholung `dataset.json` und `tasks.json` archivieren. Neue Versionen nicht unter alten IDs übernehmen. Die beiden Revisionen ergänzen sich: Erst die zweite enthält `eval_script`, `log_parser`, `image` und `eval_type` für den [gepinnten Harness](https://github.com/SWE-bench/SWE-bench/tree/02e7a74ffd0b707aab73d203fe87bdc7c76afc8e).

**Das Archiv enthält Lösungen und Testdaten.** Außerhalb aller Repositories und für Agenten unerreichbar aufbewahren. Nicht veröffentlichen. Die Dataset-Karte der ersten Revision enthält keine eindeutige Lizenzfreigabe. Nutzungsrechte und Weitergabe pro Projekt und Provider vor Betrieb klären. Nur das bestätigte `ticket.md` und die getrennt bereitgestellte saubere Basis gehen an die Fabrik, nie das Archiv, das Dossier, das Harness-Image oder dessen Git-Historie.

| Reihenfolge | Aufgabe | Fehler / Bestand |
|---|---|---:|
| 1 | `django__django-13220` · Gleichheit von Validierungsfehlern | 4 / 1 |
| 2 | `sympy__sympy-18621` · Blockdiagonalmatrix mit einem Block | 1 / 15 |
| 3 | `django__django-15202` · Fehlerart bei ungültiger URL | 2 / 6 |
| 4 | `astropy__astropy-12907` · Separierbarkeit verschachtelter Modelle | 2 / 13 |
| 5 | `sympy__sympy-11400` · C-Ausgabe für `sinc` | 2 / 29 |

Die Auswahl folgt SHA-256 von `natsforge-lite-v1:` + ID, maximal zwei Fälle pro Repo. Keine Modellselektion. Original, Basis, beide Patches und Test-IDs stimmen für die fünf Fälle zwischen den Quellen überein. `source_anchors` nennt je Ticketzeile die zugehörige Originalstelle. Der Vertrag wird mit `contract_for` neu berechnet. Die Tickets sind Entwürfe, kein offizielles Leaderboard. Bei ungeeigneten Fällen Ausschlüsse dokumentieren, nach der festen Reihenfolge nachrücken und ein **neues** Manifest prüfen, nicht die laufende Serie verändern.

## 2. Voraussetzungen und Grenzen

`bench:jobs` muss beim frischen Import mit Exit 2 stoppen. `isolation.json` ist eine **Operator-Bestätigung, keine Sandbox**. Erst außerhalb des Hosts eine Wegwerfumgebung für alle Rollen und ein getrenntes, netzloses Prüfsystem ohne Host-Mounts, Secrets oder JetStream provisionieren. Mit Kontrollmarkern u. a. Zugriff auf Host, andere Läufe, Antwortschlüssel und Netz ausschließen. Modellzugriff nur über begrenzten Vermittler. CPU-, RAM-, Platten- und Zeitlimits erzwingen und testen. Den eigenen JetStream der Fabrik isolieren. `FACTORY_SANDBOX=docker` reicht nicht aus.

Pro Basis `HEAD`, sauberen Arbeitsbaum, eingefrorene Abhängigkeiten, interne grüne Bestandstests und den eingebauten pytest-RED-Vertrag nachweisen. Django und SymPy verwenden extern eigene Testprogramme; daraus folgt **keine** interne pytest-Kompatibilität. Bei fehlender Eignung stoppen. Die Image-Hinweise der Quelle sind x86_64 und teilweise `:latest`; nicht mit beweglichen Tags ausführen. Plattform und echte Digest-Werte der vorab geprüften Images festhalten. Keine Ausführung im normalen Dev-Checkout.

- `isolation.json`: Erst nach erfolgreicher Prüfung alle erforderlichen `probes` bestätigen, `limits` mit positiven ganzen Zahlen ausfüllen und den SHA-256 des Prüfberichts in `evidence_sha256` eintragen. Prüfer und Zeitpunkt im Bericht festhalten. Hashfelder immer 64 kleine Hex-Zeichen, ohne `sha256:`.
- `settings.json`: `images` je Aufgabe auf den unveränderlichen Digest setzen. `regression` verlangt eine vorhandene `instance_id`, den SHA-256 eines separat archivierten Kontrollpatches und die Liste `failures` der dadurch gezielt verletzten `PASS_TO_PASS`-IDs. Dieser Patch muss das Issue lösen und genau diese Regression bewirken.

## 3. Kalibrierung ohne Modelle

```bash
mise run bench:jobs -- "$archive" > "$base/jobs.json"
# Extern ermittelte 22 Einzelbeobachtungen als JSON-Array in controls.json ablegen.
mise run bench:validate -- "$archive" > "$base/calibration.json"
```

Pro Fall je zweimal unveränderte Basis (`empty`, Patch-Anwendung im Harness überspringen, nicht als leere Vorhersage herausfiltern lassen) und Referenz (`reference.json`), zusätzlich zweimal die Regression. Jede Ausführung in einer frischen Umgebung. Nur den einzelnen Auftrag, das passende `task.json` und genau den gewünschten Patch an den externen Prüfer geben. Keine weiteren Kandidaten oder Modellzugriffe. Der Operator muss Image, Basis, erfolgreiche Patch-Anwendung und unveränderte Testinfrastruktur unabhängig kontrollieren. Die Docker-Standardeinstellungen des Harness sind kein Isolationsnachweis.

**Beobachtung aus dem offiziellen Log:** In der getrennten vertrauenswürdigen Auswertung mit sauberem, oben gepinntem SWE-bench-Git-Checkout und dessen bereits provisionierter Python-Umgebung `python -m scripts.benchmarks.bridge ARCHIV RUN_ORDNER` mit dem NATSForge-Quellbaum im Python-Pfad verwenden. Das ist kein Bestandteil der Fabrik-venv. Der Adapter liest `job.json` (ein Objekt aus der Jobliste), `patch.diff` (bei `empty` null Bytes), `test_output.txt` und `metadata.json` aus dem Laufordner. Metadaten: eindeutige `run_id`, beobachtete `instance_id`, `image_sha256`, `base_commit`, `status` (`completed` nur nach regulärem Testlauf, sonst z. B. `timeout`); beim Kandidaten zusätzlich der unabhängig rekonstruierte `changeset_hash`. Kein Rückschluss aus einem grünen Gesamt-Exit allein.

Jede Beobachtung enthält `binding` (Job), `run_id`, `status`, `log_sha256` und `tests` als Liste von `[Test-ID, Status]`. Für beide Gruppen ausschließlich `PASSED` oder `FAILED`. Fehlende, zusätzliche, doppelte, übersprungene oder instabile Ergebnisse sind kein fachliches Urteil. Keine Auswertung allein anhand von `report.json`: Der offizielle Parser kann z. B. ausgelassene Bestandstests anders behandeln. Doppelte Einträge, die der Upstream-Parser bereits zu einem Dictionary zusammenfasst, lassen sich nachträglich nicht erkennen. Rohlogs separat sichern. Der Adapter beglaubigt weder Herkunft noch Vollständigkeit des Logs.

## 4. Fünf Starts vorbereiten und unabhängig auswerten

Nur nach separatem Operator-GO und beim Anbieter erzwungenem Gesamtlimit. `config.json`: vollständiger sauberer Factory-Commit, `budget`, positives `limit_usd`, `approvals_sha256` des schriftlichen Freigabeprotokolls (Modelle, Effort, Preisbasis, Grenzen und Abbruchregeln). `models_sha256` im vorgesehenen Fabrikprofil mit `mise exec -- python -c 'from orchestrator.checkpoint import fingerprint, model_settings; print(fingerprint(model_settings()))'` ermitteln. Kein Schlüssel im Archiv. Bei Fallback, abweichendem Modell, unbekannten Kosten oder erreichtem Limit stoppen. Die Werkzeuge erzwingen kein Providerlimit.

```bash
mise run bench:smoke -- "$archive"
# protocol_sha256 aus der Ausgabe separat aufbewahren. Kein Modell wurde gestartet.
```

Für jeden Eintrag in `protocol.json` einmal die bestehende CLI mit der jeweiligen `--task-id`, `--strategy auto --review-mode strict --research-mode off` und den festgelegten `--max-turns`, `--max-repairs`, `--timeout` verwenden. Kein Apply, kein Cleanup, kein Resume. Nur in der abgeschotteten Fabrik. Nach Abschluss:

1. `mise run bench:export -- WORKTREE STATE_JSON AUSGABE_DIFF` innerhalb dieser Umgebung. Diff auch bei abgelehnten Kandidaten sichern. Export verwendet keine Index-Schreiboperationen. Nur UTF-8-Diffs ohne Symlinks im Pilot. Im Operatorarchiv unter `<task_id>/` als `candidate.diff` zusammen mit `state.json`, ggf. `receipt.json` und `events.json` ablegen. Letzteres ist das geordnete JSON-Array aller Task-Events aus JetStream bis einschließlich Abschluss, nicht JSONL und keine Monitorprojektion. Den echten Stand vor der externen Bewertung einfrieren.
2. `mise run bench:candidate -- "$archive" TASK_ID --protocol-sha256 HASH` erzeugt einen Job für zwei unabhängige Prüfungen. In der isolierten Prüfung Kandidaten-Diff auf einer frischen Originalbasis rekonstruieren. **Vor** `test_patch` mit `mise run bench:recheck -- WORKTREE JOB_JSON` Basis, Änderungen, Überschneidungen und Diff-Hash prüfen. Bei Konflikten abbrechen. Nie die geschützten Pfade oder den Job an Agenten geben.
3. Beide Beobachtungen nach Abschnitt 3 als Array `results.json` im Task-Ordner sichern. Bei einem abgebrochenen Prüflauf keinen Pass erfinden. `run.json` je Start z. B. `{"task_id":"…","commit":"…","seconds":45,"cost_usd":null,"tester":null}`. `tester` ist die separate Operator-Auswertung der eigenen Tests auf Basis, Referenz und Kandidat (`true` nur für RED, GREEN, GREEN; `null` wenn nicht prüfbar). Ohne Kandidat `failure` mit Begründung ergänzen, nicht den Start wegfallen lassen. Effektive Rollenbudgets, Fallbacks und Tokens zusätzlich archivieren.
4. `mise run bench:report -- "$archive" --protocol-sha256 HASH` prüft die Serie erneut. Jeder geplante Start zählt. `decision`, `gate` und `review` enthalten je eine eigene Matrix A/B/C/D gemäß Plan. `[0,0]` ist undefiniert. `stop` und Exit 1 bei ungeprüften Fällen, Abweichungen zwischen Abnahme und externer Prüfung oder Kostenstopp. Bei ungültigem Protokoll, fehlenden Dateien oder widersprüchlicher Evidence Exit 2, kein Vergleich. Ein Bericht verändert keine Fabrikentscheidung.

**Messgrenze:** Hashes erkennen vertauschte oder nachträglich veränderte Daten relativ zu den gesicherten Referenzen. Sie ersetzen weder eine unabhängige Vertrauenskette noch eine Betriebssystem-Isolation. Die größeren Suiten und Profilvergleiche folgen erst nach einer ausgewerteten Pilotserie.
