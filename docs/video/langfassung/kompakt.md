# Pomodoro um das Profil „Kompakt“ ergänzen

Ergänze in der bestehenden Timer-App die Schaltfläche „Kompakt“ mit der Profilkennung `compact`. Sie nutzt wie die vorhandenen Profile `POST /timer/preset`.

- Im Leerlauf zeigt die Auswahl 20:00 Minuten Fokus und markiert „Kompakt“ als aktiv.
- Nach den ersten drei Fokusphasen folgen jeweils 05:00 Minuten Pause. Nach der vierten folgen 15:00 Minuten lange Pause. Anschließend beginnt Runde 1.
- Während der Timer läuft oder mitten in einer Phase pausiert ist, hat ein Profilwechsel keine Wirkung.
- „Klassik“ bleibt beim ersten Start aktiv. Die bisherigen Profile und ihre Zeiten bleiben unverändert.

Schreibe neue automatisierte Tests unter `tests/` für die Auswahl im Browserfragment und die Phasenfolge mit kontrollierter Zeit. Prüfe auch den Wechsel zurück zu „Klassik“. Bestehende Tests, Routen und Abhängigkeiten bleiben unverändert.
