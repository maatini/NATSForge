# Testvertragsprüfung und begrenzte Reparatur v1

## Anlass und Entscheidung

Der Pomodoro-Lauf `e01f08c0-9fd5-4fe5-9060-0449f31fd2b7` verlangte in
`tests/test_app.py:532–533` zugleich die Abwesenheit von `Sitzung` und die
Anwesenheit von `Noch keine abgeschlossenen Sitzungen`. Der RED-Nachweis konnte
diesen widersprüchlichen Prüfmaßstab nicht erkennen. Vier Builder-Versuche
führten zu keiner zulässigen Freigabe; ein zwischenzeitlich grüner Testlauf
hatte geschützte Tests verändert und wurde am Gate abgelehnt.

Die Fabrik soll den beobachteten Widerspruch vor dem Builder erkennen und
Reparaturen beenden, wenn geschützte Tests verändert wurden oder kein Fortschritt
am selben fehlerhaften Changeset vorliegt. Keine automatischen Testkorrekturen,
keine neuen Rollen, Eventtypen, Startwege oder UI. Kein zusätzliches Modellbudget.

## Statische Prüfung

`orchestrator/test_contract.py` enthält die gemeinsame, nicht ausführende Prüfung.
Sie liest Python-Testdateien als AST, importiert oder startet sie aber nicht.
Geprüft werden `test_*`-Funktionen und Klassenmethoden. Innerhalb eines geraden
Blocks von Assertions wird ein Widerspruch gemeldet, wenn:

- beide Aussagen denselben einfachen Namen oder Attributpfad betreffen;
- eine literale Zeichenfolge enthalten sein muss;
- eine Teilzeichenfolge davon gleichzeitig ausgeschlossen wird.

Die Reihenfolge der beiden Assertions ist unerheblich. Meldungen nennen Datei
und beide Zeilen. Die Analyse unterstellt dabei gewöhnliche, stabile Stringwerte;
sie ist kein Beweis über benutzerdefinierte `__contains__`-Methoden oder zustands-
verändernde Property-Getter. Ein Fund erfordert eine unabhängige Prüfung und
gegebenenfalls einen neuen Auftrag, keine automatische Änderung der Tests.

Zuweisungen, Aufrufe, Schleifen und Verzweigungen unterbrechen die gemeinsame
Annahmenmenge. Zweige werden getrennt geprüft; `try`/`with`-Blöcke und lokale
Hilfsfunktionen werden nicht als Assertion-Kette analysiert, da dort ein
`AssertionError` absichtlich erwartet werden kann. Grenzen: 512 KiB pro Datei,
50.000 AST-Knoten. Umgeleitete/unlesbare Dateien oder überschrittene Grenzen
sperren die Prüfung. Syntaxfehler bleiben Aufgabe des bestehenden RED-Vertrags.

Das ist eine eng begrenzte Konsistenzprüfung, keine allgemeine semantische
Testabnahme. Regex-Abhängigkeiten, beliebige Kontrollflüsse und andere Sprachen
werden nicht als korrekt bescheinigt. Insbesondere wird die fehleranfällige
Teilstring-Prüfung `Sitzung 1` versus `Sitzung 10` nicht allgemein als logischer
Widerspruch gewertet. Der Tester-Prompt fordert dafür strukturierte Prüfungen
von IDs/DOM-Knoten sowie die Prüfung tatsächlich gesendeter UI-Formularfelder.
Ein fehlerfreier Scan ersetzt weder RED, Gate noch die beiden Reviewer.

## Einbindung und Evidence

- Tester-Stage: Prüfung geänderter Python-Dateien unter den erlaubten Testwurzeln
  **vor RED-Ausführung** sowie erneut nach RED vor dem Einfrieren des Locks.
  Ein Konflikt veröffentlicht die bestehende `factory.gate.rejected`-Evidence
  mit `test contract conflict: ...`. Builder und Review werden nicht gestartet.
- Build-Stage: Lock-Datei, Bindung an den Checkpoint und geschützte Testdateien
  werden vor jedem Builder, danach vor dem Verifier sowie nach dem Verifier
  geprüft. Verletzungen stoppen sofort ohne weitere Builder-Reparatur.
- Eigenständiger Verifier: explizit angegebene fehlende, defekte oder umgeleitete
  Locks sperren statt den Schutz stillschweigend abzuschalten. Integrität und
  Konsistenz werden vor dem Testkommando geprüft. Dabei entstehen keine
  Testausgabe-Artefakte, wenn das Kommando nicht ausgeführt wurde.
- Die nachgelagerte Worktree-Prüfung verwendet denselben Guard, auch wenn die
  Tests rot waren. Ein Integritätsverstoß wird nicht durch `tests failed` überdeckt.

Narrow `write_roots` sind geschlossene Testbereiche: Neben Änderungen und
Löschungen werden auch neue Dateien wie `tests/conftest.py` erkannt. Ephemere
Caches sind von der Prüfung neu hinzugefügter Dateien ausgenommen; bestehende
Lock-Bindungen werden nicht entfernt. Der Orchestrator übergibt die bereits im
Auftrag eingefrorenen Wurzeln als `--protected-test-root` an den Verifier.
Beim direkten Verifier-Aufruf ohne diese Angaben werden nur die expliziten
Lock-Dateien geschützt. Bei `write_roots=["."]` bleibt der vorhandene selektive
Lock bestehen, damit neue Produktionsdateien nicht pauschal blockiert werden.

## Reparaturentscheidung

Nach einer normalen Gate-Ablehnung wird ein Schlüssel aus kanonischem
Changeset-Hash und Fehlerdiagnose gebildet. Ausschließlich die volatile
pytest-Dauer (`in 0.41s`) wird normalisiert. Erscheint derselbe Schlüssel erneut
innerhalb der Build-Schleife, endet der Lauf mit `repair stopped: no progress`.
Bei verändertem Changeset oder anderem Fehler bleibt das normale Budget wirksam.
Es gibt weder eine Herabstufung des Gates noch eine automatische Testkorrektur.
Ein gleicher fehlschlagender Test allein beweist noch keinen Stillstand.

## Migration und Grenzen

`testContractVersion: 1` wird im bestehenden Auftrag und dessen `orderHash`
eingefroren. Alte Checkpoints ohne diese Version dürfen nicht mit dem neuen
Vertrag weiterlaufen; neuer Task erforderlich. Bestehende Laufartefakte und
Tester-Locks werden nicht nachträglich umgeschrieben oder freigegeben.

Die Prozess-Policy ist weiterhin **keine OS-Sandbox**. Diese Änderung macht
Testverzeichnisse nicht physisch schreibgeschützt. Ein Interpreter kann weiter
Schreibversuche ausführen; persistierende Änderungen werden nun vor Gate-
Ausführung erkannt. Gleichzeitige/transiente Änderungen zwischen Prüfpunkten,
Manipulation außerhalb deklarierter Testwurzeln und bösartige Produktionsmodule
werden dadurch nicht generell ausgeschlossen. Vollständige Ausführungsisolation
benötigt einen separaten Entwurf und bleibt eine dokumentierte Grenze.

## Abnahme

Regressionen für den konkreten Widerspruch, vertauschte Assertion-Reihenfolge,
getrennte Werte/Zweige, Zuweisungen, Seiteneffekte, erwartete AssertionErrors,
Klassenmethoden, lokale Hilfsfunktionen, Größen-/Pfadgrenzen, ungültige oder
fehlende Locks, Lock-Austausch, veränderte und neu eingeschleuste Tests,
Mutation während der Verifikation, unveränderte Fehlerdiagnosen mit wechselnder
Laufzeit und fortgesetzte Reparaturen bei tatsächlich verändertem Changeset.

Der Scanner wurde außerdem lesend gegen die unveränderten Dateien des genannten
Pomodoro-Laufs ausgeführt: Befund exakt `tests/test_app.py`, Zeilen 532 und 533.
Es wurden weder dieser Lauf repariert noch seine Tests oder Umgebung verändert.
