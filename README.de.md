# Loopwright

[English](README.md) · [Deutsch](README.de.md) · [Español](README.es.md) · [Français](README.fr.md) · [Italiano](README.it.md) · [日本語](README.ja.md) · [한국어](README.ko.md) · [Polski](README.pl.md) · [Português do Brasil](README.pt-BR.md) · [Русский](README.ru.md) · [简体中文](README.zh-CN.md)

**Charaktermodellierung in Blender mit Codex.** Als Ausgangspunkt dienen eine schriftliche Beschreibung, eine Vorlage mit Vorder-, Seiten- und Rückansicht oder ein Mesh, das du bearbeiten möchtest. Loopwright lässt das Ausgangsmaterial unverändert und speichert für jeden Durchlauf die Renderbilder, Messwerte und den Prüfverlauf.

| Ausgangspunkt | Befehl | Möglichkeiten |
| --- | --- | --- |
| Eine Charakteridee | `create` | Lege Körpergröße, Körperbau, Haare und Farben einer bearbeitbaren Figur fest. |
| Referenzbilder | `reference` | Passe die Proportionen anhand der ausgerichteten Ansichten an und prüfe die Silhouette aus jedem Blickwinkel. |
| Ein vorhandenes Modell | `edit` | Untersuche das Mesh, bearbeite ausgewählte Teile oder ändere die Topologie innerhalb eines vorgegebenen Polygonbudgets. |

## Einstieg in Codex

Öffne das Stammverzeichnis des Projekts in Codex. Rufe den [Projekt-Skill](.agents/skills/loopwright/SKILL.md) mit `$loopwright` auf und beschreibe, was sich ändern und was erhalten bleiben soll.

> `$loopwright` Verwende die angehängte Vorder-, Seiten- und Rückansicht. Strebe 100.000 Vierecke an, ohne das Mesh zu reduzieren. Vergleiche Gesicht, Haare und Kleidung mit den Originalen und zeige, wo es noch die größten Abweichungen gibt.

Codex kann die Arbeit auf [fünf Rollen](.agents/skills/loopwright/references/team.md) für Planung, Referenzmaterial, Modellierung, Technical Art und unabhängige Prüfung verteilen. Blender läuft lokal. Die eigenständige CLI startet kein Team und ruft kein Cloud-Modell auf.

## Blender und Python einrichten

Du benötigst Python 3.10 oder neuer und Blender. Das Projekt wurde mit Blender 4.2.15 LTS getestet. Installiere die Abhängigkeiten im Stammverzeichnis des Projekts und überprüfe dort die Umgebung.

```sh
python -m pip install -r requirements.txt
python .agents/skills/loopwright/scripts/rt.py doctor --json
```

Wenn dein System `python3` verwendet, nutze diesen Befehl durchgängig. Sorge dafür, dass `blender` über `PATH` erreichbar ist, oder kopiere [.env.example](.agents/skills/loopwright/.env.example) im selben Ordner nach `.env`. Die Pfade in dieser Datei sind relativ zu ihrem Verzeichnis. Halte die Datei privat. Als Kurzbefehle für die CLI dienen `.\loopwright.cmd` unter Windows und `sh ./loopwright` unter macOS und Linux.

## Die drei Arbeitsabläufe ausprobieren

Das erste Beispiel erstellt einen Reisenden. Für das zweite benötigst du drei aufeinander ausgerichtete Bilder. Das dritte verwendet die mitgelieferte Kugel und erlaubt ausdrücklich eine Reduktion auf 2.000 Dreiecke. Ergänze einen Modellierungsbefehl um `--plan`, um die Einstellungen vor dem Start von Blender zu prüfen.

```sh
python .agents/skills/loopwright/scripts/rt.py create --brief "Traveler" --hair short --primary "#335C9B" --accent "#A83640" --topology quads --no-reduce --formats glb --output runs/traveler
python .agents/skills/loopwright/scripts/rt.py reference --front front.png --side side.png --back back.png --output runs/from-views
python .agents/skills/loopwright/scripts/rt.py edit examples/sphere_high.obj --topology triangles --faces 2000 --reduce --formats obj --output runs/sphere
python .agents/skills/loopwright/scripts/rt.py progress --run runs/traveler
```

Das mitgelieferte Ausgangsmodell ist ein stilisierter Reisender mit separaten Teilen, einfachen Materialien und UV-Koordinaten. Individuelle anatomische Merkmale, realistische Porträts, detailreiche Kleidung und Rigging erfordern weitere Modellierungsarbeit und Prüfungen.

### Mesh-Einstellungen

- `--topology keep` erhält die ursprüngliche Topologie. Wähle `triangles` oder `quads`, um eine Umwandlung anzufordern.
- `--faces` legt einen Zielwert fest, `--face-limit` begrenzt die Anzahl der Polygone und `--max-triangles` die Anzahl der Dreiecke nach der Triangulierung.
- Die Reduktion ist standardmäßig deaktiviert. Mit `--reduce` und einem Polygonbudget erlaubst du sie. Die Angabe einer Flächenzahl allein erlaubt keine Reduktion.
- `--prompt` akzeptiert kurze Anweisungen zum Mesh auf Englisch oder Chinesisch. Explizit angegebene Optionen funktionieren in jeder Sprache.

### Referenzbilder und Porträts

Befolge bei schräg aufgenommenen Fotos zunächst die [Anleitung zur Vorbereitung orthografischer Ansichten](.agents/skills/loopwright/references/ortho.md). Prüfe Version und Pose der Figur, rekonstruiere fehlende Ansichten und kennzeichne Bereiche, die auf Annahmen beruhen. Richte das vorbereitete Referenzblatt mit `ortho` aus und übergib anschließend das geprüfte Verzeichnis an `reference --ortho`.

Behalte die Originalfotos als Messreferenzen bei. Verwende für die Anpassung und die Kontrolle unterschiedliche Ansichten. Passe mit `calibrate` und `refine` ein gemeinsames Kopfmodell für alle Ansichten an, vergleiche mit `retain` die Bearbeitungsstände und prüfe mit `occlusion`, wie sich Kleidung auf die Messungen auswirkt. Die automatische Erkennung markanter Punkte im Gesicht erfordert [optionale Abhängigkeiten](requirements-face.txt) und einen lokalen Detektor. Weitere Hinweise findest du im [Leitfaden zur Verfeinerung](.agents/skills/loopwright/references/refinement.md).

Bei einem Entwurf oder einer Dreiseitenansicht kannst du `create` oder `reference` mit `--face-pins examples/face-pins.json` aufrufen. Ersetze die [Beispielwerte](examples/face-pins.json) durch eigene Messungen. Bei unterschiedlicher Mimik gib im Gesichtsmanifest unter `primary_view` den Namen einer `fit`-Kamera an. Brauen, Augen, Nase und Lippen werden einzeln geprüft. Fotos mit `check` dienen nur der Kontrolle.

## Ergebnis prüfen

Öffne `result.json` im Verzeichnis des Durchlaufs. Prüfe die Ausgabe unter `output`, die gerenderten Ansichten unter `views` und die zugehörigen Belege unter `evidence`. Bei `draft` ist mindestens ein Ziel noch nicht erreicht. `verified` bedeutet, dass die automatischen Prüfungen bestanden wurden. `accepted` setzt eine dokumentierte Prüfung voraus. Bei `failed` hat der Durchlauf keinen gültigen Modellvorschlag ergeben.

| Prüfpunkte | Befehl |
| --- | --- |
| Vorder-, Seiten- und Rückansicht im selben Maßstab | `inspect-ortho MODEL.blend --portable --output runs/views` |
| Ansichten von Kopf und Körper nach der Gesichtsanpassung | `portrait --run runs/face --include Head Eyes Hair --output runs/portrait` |
| Selbstdurchdringungen innerhalb jeder zusammenhängenden Mesh-Komponente, degenerierte Dreiecke und gefaltete Vierecke | `inspect-surfaces MODEL.blend --output runs/surfaces` |
| Originalfoto und Rendering pixelgenau vergleichen | `photo --run runs/face --panels --output runs/pixels` |
| Einen Ausdruck auf Teile mit übereinstimmender Topologie übertragen | `expression neutral.blend --pose posed.blend --include Head Beard --output runs/pose` |

[Fotos und Gesichtsausdrücke](.agents/skills/loopwright/references/photo.md) · `--panels` enthält Ausschnitte der Originalfotos. Diese bitte vertraulich behandeln. `photo --fit-material Head` speichert für eine kalibrierte Ansicht eine separate Materialvariante. Die RGB-Übereinstimmung bewertet die Farbe dieser Ansicht. Geometrie und weitere Blickwinkel getrennt prüfen.

Gib nach `--include` die tatsächlichen Mesh-Namen an. Prüfe Überschneidungen zwischen separaten Teilen visuell. Projektionsfehler messen die Übereinstimmung in der Bildebene. Sie können keine exakte dreidimensionale Ähnlichkeit belegen.

Die bearbeitbare Originaldatei hat das BLEND-Format. Optional kannst du unter anderem in OBJ, GLB und FBX exportieren. Beim GLB-Export wird das Mesh trianguliert. Prüfe Materialien, Gewichtungen und das Importverhalten in der Zielanwendung.

[Charaktermodellierung](.agents/skills/loopwright/references/character.md) · [CLI und Prüfung](.agents/skills/loopwright/references/automation.md) · [Beispiele](examples/README.md)

Führe `python -B -X utf8 tests/run_all.py` aus, um die Offline-Tests zu starten.

## Lizenz

[MIT](LICENSE)
