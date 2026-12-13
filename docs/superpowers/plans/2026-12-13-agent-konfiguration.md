# Agentenkonfiguration und Aufwandsklassen

Ziel ist eine durchgängige Übergabe des Thinking-Budgets und ein zweiter
Provider für die sechs vorhandenen LLM-Rollen. Gate, Review-Regeln,
Strategien und Ereignisschema bleiben unverändert.

## Reihenfolge und Abnahme

1. Die echten Argumentparser mit den Pipeline-Argumenten für alle Rollen
   und Klassen prüfen. Fehler beim Researcher und abgesenkte Rollenwerte
   zuerst mit fehlschlagenden Tests belegen.
2. Die Mindestwerte aus der Klassifikation mit dem aufgelösten Rollenwert
   kombinieren. Die Triage läuft vor der Klassifikation. Beim Researcher
   müssen SDK und Startereignis denselben Wert erhalten.
3. Das gemischte Profil mit expliziter Triage, getrennten Primärmodellen
   für Builder und Reviewer und gegenseitigem Provider-Fallback testen.
   Die lokale, ignorierte Datei an das Profil anpassen. Keine Schlüssel
   speichern oder in Testausgaben aufnehmen.
4. Projektregeln und Betriebsdokumentation an den tatsächlichen Ablauf
   anpassen. Lint, Typprüfung und schnelle Tests ausführen.

## Grenzen und Rückweg

Die Prüfung nutzt lokale Testdaten. Sie belegt die Auswahl der Endpunkte,
keine Verfügbarkeit oder Qualitätssteigerung. Bei einem Providerwechsel
können beide Rollen dasselbe Modell verwenden. Ein Live-Vergleich sollte
identische Changesets mit bekannten Fehlern und fehlerfreien Kontrollen
verwenden und übersehene Fehler, Fehlalarme und Ausfälle getrennt erfassen.

Für einen Betrieb ausschließlich über den globalen Provider kann
`FACTORY_MODELS` auf einen nicht vorhandenen Dateipfad gesetzt werden.
Dann gelten die globalen Einstellungen und etwaige Rollenvariablen.

## Ergebnis am 13.12.2026

Alle vier Schritte sind lokal umgesetzt. Vor der Korrektur schlugen 16
der 55 gezielten Tests fehl, danach bestanden alle 55. Die schnelle Suite
bestand mit 984 Tests, davon 38 neu. Ruff und mypy waren fehlerfrei.
Die 91 Integrationstests und ein Live-Vergleich der Modelle wurden nicht
ausgeführt. Das aktive lokale Profil entspricht den Einstellungen in
`models.mixed.example.toml`.
