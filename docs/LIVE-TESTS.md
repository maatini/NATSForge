# Live-Tests mit echten LLMs

**Standard: Vorschau, 0 Modellaufrufe.** Die Live-Suite benutzt den lokalen [Qualitätskatalog v4](QUALITY.md), nicht die fremden Zielprojekte von [SWE-bench](BENCHMARKS.md). Sie ist kein CI-Job und kein automatisches Apply. Die Aufgaben sind öffentlich und daher keine Garantie gegen Trainingskontamination.

## Ohne Provider ausprobieren

```bash
mise run bench:live:smoke
mise run bench:live:regression
mise run bench:live:full
mise run bench:live:compare -- --repeats 3
mise exec -- python -m pytest -q tests/test_live_suite.py -m 'not integration'
```

| Befehl | Umfang bei einer Wiederholung |
|---|---|
| `smoke` | 5 Starts: Unicode-Suche, stabile Deduplizierung, Refactoring von `labels`, isolierte Tests für `clamp`, CLI-Dokumentation für `export` |
| `regression` | Erste 10 Aufgaben des Katalogs, zwei je Strategie |
| `full` | 30 Aufgaben, sechs je Strategie |
| `compare` | 30 Aufgaben × zwei unterschiedliche Profile, abwechselnd A/B und B/A. Drei Wiederholungen ergeben 180 Starts. |
| `report` | Lokale Auswertung eines abgeschlossenen oder kontrolliert gestoppten Laufs, keine Container oder Modelle |

Die Vorschau benötigt weder Docker noch NATS oder Schlüssel. Mit `--config` prüft sie zusätzlich das Format. `--repeats` erlaubt 1–10. Ein Start besteht in der Regel aus mehreren kostenpflichtigen SDK-Sitzungen. Vorab auch den möglichen Aufwand von Reparaturen einplanen.

## Einmalige Vorbereitung für echte Läufe

1. Docker mit Linux-Containern und BuildKit verwenden. Beide Images aus **demselben geprüften Stand** bauen und die IDs notieren. Nur Python-Quellen und die gepinnten Anforderungen gehören in den Build-Kontext. Keine `.env`, Providerprofile oder Arbeitsverzeichnisse kopieren.

```bash
docker build -f benchmarks/Live.Dockerfile --target runner -t nf-live-runner .
docker build -f benchmarks/Live.Dockerfile --target judge -t nf-live-judge .
docker image inspect --format '{{.Id}}' nf-live-runner nf-live-judge
```

2. Einen **dedizierten Anthropic-kompatiblen Modell-Gateway** bereitstellen. Dieser ist nicht im Repository enthalten. Er muss die erlaubten Modelle unterstützen, einen kurzlebigen Token akzeptieren und ein hartes Gesamtlimit für die Serie durchsetzen. Der Provider-Schlüssel verbleibt beim Gateway. Eine normale `.env` mit Provider-Key reicht nicht und wird nicht in den Container kopiert. Beispiel für ein bereits provisioniertes Gateway `llm-gateway` mit internem Port 8080:

```bash
docker network create --driver bridge --internal natsforge-live
docker network connect natsforge-live llm-gateway
```

   Nur das Gateway darf vor dem Start mit dieser internen Bridge verbunden sein. Keine Ports zum Host freigeben. Direkte Provider-URLs, öffentliche Netzwerke, Fallbacks und ein allgemeiner Web-Proxy sind nicht vorgesehen. Gateway auf freigegebene Endpunkte und Modelle beschränken. Die Recherche wird für normale Aufgaben deaktiviert, `research-only` bleibt eine eigene Strategie. Die Katalogaufgaben verlangen lokale Quellen.

3. Außerhalb des Repositories [die Vorlage](../benchmarks/live.example.json) kopieren. `runner` und `judge` durch die vollständigen lokalen Image-IDs inkl. `sha256:` ersetzen. `gateway` muss den Containernamen als Host enthalten. Für jede Rolle exakte Modell-ID und Effort einsetzen. Bei `compare` ein weiteres, anderes Profil `B` hinzufügen. Je Modell **positive USD-Preise pro Million Tokens** für Eingabe, Ausgabe, Cache-Lesen und Cache-Schreiben eintragen. Im Zweifel konservative Obergrenzen verwenden. `limit_usd` auf den genehmigten Betrag setzen. `budget` sind Operator-Vorgaben für Turns, Sekunden pro Stufe und Reparaturen; die normalen Rollenuntergrenzen gelten weiterhin. Die Image-IDs, Modellbelegung und Preise werden im Protokoll festgehalten. Kein Schlüssel gehört in das JSON.

```bash
umask 077
series="$(mktemp -d)"
cp benchmarks/live.example.json "$series/config.json"
# Vorlage bearbeiten. Die unveränderte Vorlage ist absichtlich nicht ausführbar.
mise run bench:live:smoke -- --config "$series/config.json"
```

## Bewusst kostenpflichtig starten

Nur nach separater Freigabe und mit bestätigter anbieterseitiger Begrenzung. Den kurzlebigen Gateway-Token als `LIVE_GATEWAY_TOKEN` aus einem Secret-Manager in die Umgebung laden. **Keinen dauerhaften Provider-Key einsetzen.** `LIMIT` muss den gleichen USD-Betrag wie die geprüfte Konfiguration enthalten. Bei einem Wiederholungsversuch immer einen neuen, noch nicht existierenden Ausgabeordner benutzen.

```bash
mise run bench:live:smoke -- --config "$series/config.json" \
  --output "$series/smoke" --execute --provider-cap-confirmed \
  --confirm-limit-usd "$LIMIT"
unset LIVE_GATEWAY_TOKEN
mise run bench:live:report -- --output "$series/smoke"
```

`full`, `regression` und `compare` erfordern dieselben Freigaben. Keine Automatik wechselt von Smoke auf eine größere Serie. Die Bestätigung ist eine Erklärung des Operators. Die Suite kann das Konto beim Provider **nicht** kontrollieren. Die Kostenschätzung erfolgt nach jedem Start, kann den laufenden Start nicht abbrechen und ist keine Rechnung. Nicht in Tokenpreisen enthaltene Gebühren sind nicht erfasst. Unbekannte oder inkonsistente Nutzung, beobachtete Modellabweichungen, ausgeschöpftes Limit, ungeprüfte Ergebnisse und Fehlfreigaben stoppen weitere Starts. Container-Timeouts führen zum Entfernen des benannten Containers, nicht zu einem automatischen erneuten Versuch.

## Was passiert bei einem Start?

- Frische Runner-Umgebung mit lokalem JetStream, genau einem Ticket und dessen Basis. `RunSpec` baut den Aufruf von `orchestrator.main`, ohne Fake-Agenten, ohne Apply, mit automatischer Triage und strengem Review. Die Modellkonfiguration kommt ausschließlich aus dem Serienprofil, nicht aus dem lokalen `models.toml`. Das Gateway-Token kommt über stdin, nie als Docker-Argument.
- Der private `FACTORY`-Stream ist auf 64 MiB begrenzt, damit im 512-MiB-`tmpfs` des Runners Platz für Projekt und Tests bleibt. Das Limit gilt nur für den CLI-Prozess und seine Kinder. Fehlt der Stream beim Auslesen, schlägt die Prüfung fehl, statt einen neuen Stream anzulegen.
- Das Runner-Image enthält keine Kataloglösungen. Es prüft den Abschluss, die Event-Historie, den Changeset-Hash und je nach Lieferart Siegel/Receipt oder Output-Artefakte. Die Rückgabe enthält einen begrenzten Text-Snapshot und Metadaten, keine kompletten Modellprotokolle. Der Operator startet für jeden Snapshot einen zweiten, netzlosen Container. Dieser bewertet die Einreichung mit den v4-Proben. Es gibt keine Rückmeldung an den Builder.
- Lokale Dateien: `protocol.json` für die Reihenfolge, eine JSON-Datei je Task-ID, `series.json` mit Hashes und `report.json`. Der `report`-Befehl prüft die gespeicherten Hashes und aggregiert die Bewertungen erneut, ohne generierten Code auszuführen. Er führt keine erneute Verhaltensprüfung durch. Vollständige Worktrees, JetStream-Logs und Modellantworten werden nicht persistiert. Ohne `series.json` ist ein unterbrochener Lauf nicht vergleichbar.
- `total.end_to_end` zählt fachlich korrekte und intern gelieferte Ergebnisse unter **allen gestarteten** Aufgaben. `false_approvals` betrifft nur freigegebene Merge-Aufträge; `test-only` und `research-only` liefern Output ohne Freigabe. Quoten sind `[Zähler, Nenner]`, `[0,0]` ist undefiniert. `token_totals` gruppiert beobachtete Tokens nach Profil und Rolle. Details enthalten Laufzeit, Reparaturen, Gate, Review und Gegenbeispiele. Nur vollständige, nicht gestoppte A/B-Serien sind als `comparable` markiert. Keine statistische Siegerentscheidung aus einem einzelnen Lauf ableiten.
- Exit `0`: Vorschau oder alle Lieferungen erfolgreich; `1`: Fehlversuch oder kontrollierter Stopp (Bericht lesen); `2`: Konfiguration, Ausführungsumgebung oder Bericht ungültig. Die Standardtests und die CLI-Integration verwenden keine kostenpflichtigen Modelle.

**Vertrauensgrenze:** Docker und Gateway sind vertrauenswürdige Infrastruktur. Innerhalb des Runners teilen Agenten, Zielcode und lokaler Broker eine Umgebung; dort sind Daten, Token und diagnostische SDK-Zähler nicht manipulationssicher. Nur für die kontrollierten eigenen Katalogaufgaben verwenden. Weitere Grenzen im [Threat Model](THREAT-MODEL.md).
