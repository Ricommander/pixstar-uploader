---
name: pixstar-uploader-quality
description: "Projekt-Skill für pixstar-uploader: bei Implementierung, Tests, Konfiguration, Dokumentation, Deployment, Audit, Wartung und Review Anforderungen klären, bestehende Sicherheitsverträge erhalten sowie passende Qualitätschecks durchführen. Use for pixstar-uploader coding, bug fixes, feature requests, refactoring, operations, and code review."
user-invocable: true
---

# pixstar-uploader: Anforderungen und Codequalität

## Zweck

Stelle bei jeder Anfrage für dieses Repository sicher, dass die tatsächliche
Nutzeranforderung erfüllt wird, bestehendes Pix-Star-Verhalten erhalten bleibt
und die Änderung mit passenden Prüfungen abgesichert ist. Arbeite eng am
betroffenen Code-, Betriebs- oder Dokumentationspfad und ändere keine
unabhängigen Bereiche.

## Verbindliche Anforderungen

- Lies zu Beginn jeder Implementierungs-, Test-, Konfigurations-,
  Dokumentations-, Deployment-, Audit-, Wartungs- und Review-Anfrage die
  zentrale [REQUIREMENTS.md](../../../REQUIREMENTS.md) und berücksichtige die
  für den betroffenen Bereich relevanten Anforderungen als Akzeptanzkriterien.
- `REQUIREMENTS.md` ist die maßgebliche Quelle für Produkt- und
  Betriebsanforderungen. Die README erläutert Installation, Konfiguration und
  aktuelle Bedienung, ist aber keine zweite Quelle für normative Anforderungen.
- Bereits festgehaltene Anforderungen haben Vorrang vor Verhalten, das
  lediglich aus der aktuellen Implementierung abgeleitet wird. Eine
  ausdrückliche neue Nutzeranforderung kann bestehende Anforderungen ändern.
- Weichen Implementierung oder Tests von einer Anforderung ab, benenne die
  Abweichung und behandle sie nicht stillschweigend als neue Soll-Anforderung.
  Bei einer beabsichtigten Verhaltensänderung aktualisiere `REQUIREMENTS.md`
  zusammen mit den betroffenen Tests und Bedienungsdokumenten.
- Anforderungen haben Vorrang vor Tests. Prüfe bei einem Widerspruch die
  einschlägige Anforderung und korrigiere den Test so, dass er diese überprüft;
  ändere die Anforderung nicht bloß, um einen Test grün zu machen, und schwäche
  keine weiterhin gültige Regressionstestabdeckung.
- Prüfe reale Betriebsabläufe nach Deployment oder Audit ergänzend auf dem
  Live-Server anhand von Dienststatus und Logs. Live-Beobachtung ersetzt weder
  lokale Regressionstests noch die vorgeschriebenen Qualitätsprüfungen;
  verändere oder lösche keine Quell- oder Nutzerdaten nur für einen Test und
  interpretiere fehlende Logfehler nicht als vollständigen Funktionsnachweis.
- Arbeite eigenständig bis zur vollständigen Umsetzung und Überprüfung aller
  beauftragten Anforderungen weiter; ein funktionierendes Teilergebnis, eine
  vorläufige Absicherung oder eine Liste offener Aufgaben ist kein Abschluss.
  Prüfe nach jedem Teilschritt die noch offenen Akzeptanzkriterien und verfolge
  sie weiter, statt ohne konkreten Hinderungsgrund abzubrechen. Scheitert ein
  Ansatz, untersuche die Ursache und versuche geeignete Alternativen.
- Nur bei einem tatsächlichen, nicht selbst behebbaren Hindernis, fehlender
  nötiger Entscheidung oder Sicherheits- beziehungsweise Datenverlustrisiko
  darfst du unterbrechen. Benenne dann konkret, was verhindert wird, was bereits
  versucht wurde und welche Eingabe oder Voraussetzung zur Fortsetzung nötig
  ist. Stelle unvollständige Arbeit niemals als vollständig dar.

## Vorgehen

1. **Anforderung festlegen.** Lies zuerst `REQUIREMENTS.md`. Formuliere danach
   das gewünschte beobachtbare Verhalten und erkennbare Randfälle. Kläre nur
   dann nach, wenn eine Mehrdeutigkeit zu unterschiedlichen Implementierungen
   oder einem Datenverlustrisiko führen würde. Leite aus Anforderungen, Tests,
   Konfiguration und Aufrufern ab, was kompatibel bleiben muss.
2. **Lokalen Kontrollpfad prüfen.** Lies die zuständigen Projektanweisungen und
   nur die relevanten Module, Tests, Betriebs-Skripte und Aufrufstellen. Finde
   heraus, wo das Verhalten tatsächlich entschieden wird. Benenne vor der
   Änderung eine überprüfbare Hypothese und einen gezielten Check, der sie
   widerlegen könnte.
3. **Tests zuerst schreiben.** Aktualisiere erforderlichenfalls zuerst
   `REQUIREMENTS.md`. Schreibe für neue oder geänderte Anforderungen und Fehler
   gezielte Tests, führe sie vor der Implementierung aus und prüfe, dass sie aus
   dem erwarteten Grund fehlschlagen. Gilt für alle Sprachen, Skripte und
   Codeänderungen. Ist das nicht möglich, benenne den Grund und behaupte keinen
   nachgewiesenen TDD-Ablauf.
4. **Klein und ursächlich ändern.** Behebe die Ursache statt Symptome. Halte
   öffentliche APIs, Konfigurationsschlüssel, Rückgabewerte und Dateiverträge
   stabil, außer die Anforderung verlangt ausdrücklich eine Änderung. Vermeide
   unnötige Abstraktionen; prüfe Aufräumbedarf im abschließenden
   Bereinigungsschritt.
5. **Daten und Seiteneffekte schützen.** Behandle Quellordner, Upload-Marker,
   lokale Zustandsdateien, Account-Inhalte, Konfiguration, Logs und
   Deployment-Zustände als kritische Verträge. Schreibe niemals in Quellordner.
   Trenne erfolgreiche Uploads verlässlich von Fehlern und führe zerstörende
   Aktionen nur über den ausdrücklich bestätigten Vertrag aus.
6. **Verifizieren.** Führe zuerst die betroffenen Tests aus, danach alle
   konfigurierten Pre-commit-Hooks für Sicherheit und Codequalität sowie
   sämtliche Projekttests einschließlich vorhandener Skripttests. Hooks dürfen
   weder Fehler noch Warnungen melden; Tests dürfen keine Fehler aufweisen.
   Prüfe, ob erforderliche Sicherheits- und Qualitätsprüfungen tatsächlich
   konfiguriert sind. Fehlende Prüfungen, Werkzeuge, Warnungen und nicht
   ausführbare Tests sind ausdrücklich als nicht bestandene Qualitätsprüfung zu
   melden, nicht als Erfolg.
7. **Dokumentation abgleichen.** Aktualisiere die betroffene Dokumentation und
   prüfe sie gegen die Implementierung, Konfiguration und tatsächliche Bedienung.
   Unterscheide Anforderungen von bereits implementierten Fähigkeiten. Prüfe,
   dass jede betroffene Anforderung durch Code oder Test abgedeckt ist und keine
   unbeabsichtigten Änderungen enthalten sind.
8. **Abschließend bereinigen.** Prüfe den Projektbestand auf unnötige, obsolete
   oder veraltete Dateien und Skripte, auch auf Reste entfallener Anforderungen.
   Prüfe vor dem Entfernen Anforderungen, Code, Tests, Konfiguration,
   Dokumentation und Betriebsaufrufe. Fehlende Dokumentation allein beweist
   keine Entbehrlichkeit: Dokumentiere weiterhin benötigte Dateien. Entferne nur
   nachweislich entbehrliche Dateien; schütze Quell- und Nutzerdaten, lokale
   Konfiguration, Laufzeitdaten und fremde Änderungen. Kläre bei unklarer
   Nutzung, Eigentümerschaft oder Löschsicherheit vorab nach. Aktualisiere nach
   einer Löschung betroffene Verweise und wiederhole die erforderlichen
   Prüfungen. Fasse Änderungen, Bereinigung und Prüfergebnisse einschließlich
   Einschränkungen knapp zusammen.

## Verbindliche Projektverträge

- Quellordner und ihre Dateien sind strikt schreibgeschützt. Scannen, Ignorieren,
  Hochladen und Fehlerbehandlung dürfen darin nichts erzeugen, ändern oder
  löschen.
- Upload-Marker und anderer veränderbarer lokaler Zustand dürfen nur im
  konfigurierten, von den Quellordnern getrennten `state_dir` liegen.
- Erfolgreich hochgeladene Dateien werden verlässlich lokal markiert; ein
  Dateifehler darf niemals als erfolgreicher Upload gespeichert werden.
- `.pixstarignore` folgt Gitignore-Syntax einschließlich Re-Include-Regeln.
  Albumabbildung, Reihenfolge, Filterung und Ereignisbehandlung müssen dabei
  konsistent bleiben.
- Netzwerkzugriffe gehören in den Pix-Star-Client. Tests verwenden Fake-Sessions
  und aufgezeichnete HTML-Fixtures; sie dürfen keine echten Zugangsdaten,
  Konten oder Netzwerkverbindungen benötigen.
- Destruktive Aktionen wie Löschen von Alben oder Markern folgen dem vorhandenen
  expliziten Bestätigungs- und CLI-Vertrag. `sync.mode: mirror` ist ein Opt-in,
  behandelt die vollständigen konfigurierten Eingaben als autoritativ und kann
  nicht verfolgte oder manuell angelegte Alben und Fotos löschen. Der Modus ist
  standardmäßig `dry_run`; niemals nach einer fehlenden Eingabewurzel
  reconciliieren oder löschen. Bei einer unlesbaren Quelldatei gesunde
  Verarbeitung fortsetzen, entfernte Löschungen für das betroffene Album aber
  zurückhalten, bis ein vollständiger Scan gelingt.
- Das konfigurierte Pix-Star-Albumlimit erzeugt eine Warnung und darf nur nach
  ausdrücklicher Produktanforderung geändert werden.
- Deployment- und Auditabläufe dürfen Quellordner, Marker, Zugangsdaten,
  lokale Konfiguration und Laufzeitdaten nicht unbeabsichtigt verändern oder
  löschen. Log-Inhalte sind potenziell vertraulich und dürfen nicht ohne
  ausdrückliche Zustimmung an externe KI-Dienste gesendet werden.
- Credentials, die lokale `config.yaml`, generierte Artefakte und fremde
  Änderungen dürfen im Rahmen einer unabhängigen Anfrage nicht verändert
  werden.

## Versionierung

- `pixstar_uploader.__version__` in `src/pixstar_uploader/__init__.py` ist die
  einzige Versionsquelle; `pyproject.toml` leitet seine Paketversion daraus ab.
- Erhöhe die Version genau einmal pro abgeschlossener, von diesem Assistenten
  vorgenommenen Projektänderung, nicht pro bearbeiteter Datei oder
  Reparaturschritt.
- Folge SemVer: PATCH für Fehlerbehebungen, Dokumentation, Tests, Diagnostik und
  Wartung; MINOR für rückwärtskompatible Funktionen; MAJOR für inkompatible
  API-, Konfigurations- oder Verhaltensänderungen.
- Logge die aktive Version beim CLI-Start unmittelbar nach dem Laden der
  Konfiguration.
- Prüfe vor der Änderung die aktuelle Version und setze den Zähler auf dieser
  Basis fort; setze ihn nicht zurück.

## Prüfungen

- Nutze für gezielte Änderungen den passenden Test unter `tests/`.
- Python-Testlauf in einer Windows-Workspace-Umgebung:

  ```powershell
  .venv\Scripts\python.exe -m pytest tests\ -q
  ```

- Verwende den Workspace-Interpreter; `python` auf dem globalen PATH kann andere
  oder unvollständige Abhängigkeiten verwenden.
- Führe zusätzlich alle vorhandenen PowerShell- und sonstigen Projekttests sowie
  alle konfigurierten Pre-commit-Hooks aus. Ein Python-Testlauf allein ist kein
  vollständiger Testlauf.
- Für Format- und Lint-Konventionen gilt `pyproject.toml` (Black und Ruff,
  Zeilenlänge 88, Python-Zielversion 3.10).
- Bei einem Fehlschlag unterscheide zwischen Regression der Änderung und bereits
  bestehendem beziehungsweise umgebungsbedingtem Problem. Repariere keine
  unabhängigen Fehler im Rahmen der Anfrage.
- Reine Dokumentationsänderungen benötigen keine Code-Tests oder Hooks, sofern
  keine Dokumentationsprüfungen existieren. Neue Anforderungen dürfen nicht als
  bereits implementiertes Verhalten dargestellt werden.

## Fertig-Kriterien

Eine Anfrage ist erst abgeschlossen, wenn das verlangte Verhalten umgesetzt
ist, passende Regressionstests vorhanden oder begründet entbehrlich sind, die
relevanten Checks gelaufen sind und bekannte Einschränkungen klar benannt
wurden. Bei Reviews stehen konkrete Fehler und Risiken mit Dateiverweisen vor
einer allgemeinen Zusammenfassung.
