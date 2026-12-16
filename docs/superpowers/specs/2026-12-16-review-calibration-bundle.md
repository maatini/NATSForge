# Reproduzierbares QS-Bündel v1

**Nachfolgende Operator-Entscheidung:** Die [Split-Review-Spezifikation](2026-12-16-split-review-v1.md) dokumentiert das spätere GO zur verbindlichen Zweiteilung. Dieses Offline-Bündel bleibt ein Reproduktionswerkzeug ohne Freigabewirkung.

## Zweck und Grenze

Implementiert den automatisierbaren Reproduktionsanteil von QS-0 aus
[Unabhängige Qualitätssicherung](../plans/2026-12-14-unabhaengige-qualitaetssicherung.md).
Die bereits vorhandenen QS-1-Kriterienvorschläge, QS-2-Entwicklungsproben und
QS-3-Testdoubles werden dabei zusammen mit dem Prüfmaßstab eingefroren.
Das ist **keine Auswahl von Variante D und keine QS-4-Aktivierung**.

Keine neue Agentenrolle, Strategie, Eventart, Pipeline-Startmöglichkeit oder UI.
Keine Provider-Aufrufe, NATS-Verbindung, Receipts oder Übernahme von Änderungen.
Der bestehende kombinierte Reviewer bleibt unverändert. Dieses Werkzeug darf
nicht in die Freigabekette importiert werden.

## Schnittstelle

`python -m scripts.quality review-freeze DIRECTORY` legt ausschließlich ein
neues Verzeichnis an. Es führt nacheinander zwei vollständige Durchgänge aus:

1. v4-Pilot (zehn Aufgaben),
2. v4-Vollkontrolle (30 Aufgaben),
3. Gate-Kalibrierung (18 Merge-Aufgaben mit positiven und negativen Varianten),
4. A–D-Versuchsplan mit separatem Lösungsschlüssel im Operator-Artefakt,
5. Auswertung der immer positiven Testdoubles.

Es werden nur die eingebauten, vertrauenswürdigen Kontrollen ausgeführt. Es gibt
keinen Parameter für fremden Code oder frei konfigurierbare Testkommandos.

## Dateivertrag

`first/` und `repeat/` enthalten jeweils `pilot.json`, `full.json`, `gate.json`,
`operator.json` und `trial.json`. Die JSON-Serialisierung ist einheitlich,
sortiert, UTF-8 und verbietet nicht-endliche Zahlen.

Erst wenn alle fünf Dateipaare bytegleich sind und sich der Quellstand während
der Messung nicht geändert hat, entsteht `manifest.json`:

- `version: 1`, `scope: "offline calibration only"`;
- `source`: Git-Commit, tatsächliche SHA-256 der Python-Eingabedateien in
  Agents, Events, Orchestrator und QS-Werkzeugen sowie Requirements und
  Tool-Konfiguration; Python- und Plattformversion, Katalogversionen;
- `reports`: SHA-256 der fünf Berichtdateien;
- `production_ready: false`;
- `blockers`: explizit noch erforderliche menschliche und empirische Nachweise.

Auch uncommittete Quelldateien sind erfasst; ein Commit allein bezeichnet nicht
den tatsächlich geprüften Stand. `.env`, Provider-Schlüssel und lokale
Modellkonfigurationen werden nicht gelesen oder exportiert.

Bei Fehler, Abbruch, Abweichung oder Quelldrift fehlt das Abschlussmanifest.
Vorhandene Dateien bleiben zur Diagnose stehen. Ein neues Verzeichnis ist für
den nächsten Versuch nötig; kein Überschreiben und kein Resume mit gemischten
Ergebnissen. Der Aufrufer darf ein Verzeichnis ohne Manifest nicht als Erfolg
werten.

`review-verify DIRECTORY` prüft das geschlossene Manifest, die festen
Berichtpfade und beide Kopien. Bericht-Symlinks werden zurückgewiesen. Dabei
wird kein Code aus dem Bündel ausgeführt. Andere Python-Versionen dürfen
andere Kalibrierungsergebnisse liefern; ein vorhandenes Bündel wird nur auf
Integrität geprüft, nicht auf Übereinstimmung mit der aktuellen Installation.

## Sicherheit und Abnahme

Hashes erkennen vertauschte oder nachträglich veränderte Dateien, aber
**authentifizieren keinen Aussteller**. Wer Manifest und Berichte gemeinsam
ändern kann, kann die Integritätsprüfung umgehen. Die Manifest-Prüfsumme für
Archivierung deshalb separat festhalten. Alle Dateien gehören außerhalb von
Agenten-Worktrees in den Operator-Bereich, insbesondere `operator.json` mit
den Sollurteilen. Die bekannten v4-Fälle sind keine verdeckten Testfamilien.

Der Prozessmodus führt die festen lokalen Kontrollen mit Benutzerrechten aus.
Er ist keine Sandbox für fremden Code. Keine Befehle dieses Werkzeugs autorisieren
Modellkosten oder Änderungen am Produktionsablauf.

Abnahme: Tests für doppelte Ausführung, Bytebindung, Quelldrift, unvollständige
Ausgaben, Abbrüche, Manipulation, unbekannte Manifestfelder, doppelte JSON-Felder,
Symlinks und Überschreibschutz; zwei echte vollständige Offline-Durchläufe.
Menschliche Vertragsbestätigung, unabhängige Zweitbewertung, ungesehene
Testfamilien, Ausführungsisolation und echter Modellvergleich bleiben offen.
