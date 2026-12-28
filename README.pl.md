# Loopwright

[English](README.md) · [Deutsch](README.de.md) · [Español](README.es.md) · [Français](README.fr.md) · [Italiano](README.it.md) · [日本語](README.ja.md) · [한국어](README.ko.md) · [Polski](README.pl.md) · [Português do Brasil](README.pt-BR.md) · [Русский](README.ru.md) · [简体中文](README.zh-CN.md)

**Modelowanie postaci w Blenderze z pomocą Codex.** Zacznij od opisu postaci, zestawu widoków z przodu, z boku i z tyłu lub siatki do edycji. Loopwright zachowuje oryginał bez zmian i zapisuje wyniki każdego uruchomienia wraz z renderami, pomiarami i historią przeglądów.

| Punkt wyjścia | Polecenie | Co możesz zrobić |
| --- | --- | --- |
| Pomysł na postać | `create` | Ustaw wzrost, budowę ciała, fryzurę i kolory postaci, którą możesz dalej edytować. |
| Obrazy referencyjne | `reference` | Dopasuj proporcje do wyrównanych widoków i sprawdź sylwetkę z każdej strony. |
| Istniejący model | `edit` | Sprawdź siatkę, dostosuj wybrane części lub zmień topologię w ramach limitu ścian. |

## Pierwsze kroki w Codex

Otwórz katalog główny projektu w Codex. Wywołaj [umiejętność projektu](.agents/skills/loopwright/SKILL.md) poleceniem `$loopwright` i opisz, co zmienić, a co pozostawić bez zmian.

> `$loopwright` Wykorzystaj załączone widoki z przodu, z boku i z tyłu. Cel to 100 000 czworokątów bez redukcji siatki. Porównaj twarz, włosy i ubranie z oryginałami i pokaż, gdzie nadal występują największe różnice.

Codex może rozdzielić pracę między [pięć ról](.agents/skills/loopwright/references/team.md) obejmujących planowanie, przygotowanie materiałów referencyjnych, modelowanie, techniczne aspekty grafiki 3D i niezależny przegląd. Blender działa lokalnie. Samodzielny interfejs wiersza poleceń (CLI) nie uruchamia zespołu ani nie wywołuje modelu w chmurze.

## Konfiguracja Blendera i Pythona

Potrzebujesz Pythona w wersji 3.10 lub nowszej oraz Blendera. Projekt przetestowano z Blenderem 4.2.15 LTS. W katalogu głównym projektu zainstaluj zależności i sprawdź środowisko.

```sh
python -m pip install -r requirements.txt
python .agents/skills/loopwright/scripts/rt.py doctor --json
```

Jeśli w Twoim systemie używa się polecenia `python3`, stosuj je we wszystkich przykładach. Dodaj katalog z programem `blender` do zmiennej `PATH` lub skopiuj plik [.env.example](.agents/skills/loopwright/.env.example) pod nazwą `.env` do tego samego katalogu. Ścieżki w tym pliku są określane względem katalogu, w którym się znajduje. Nie udostępniaj tego pliku. Aby uruchomić CLI skrótem, użyj `.\loopwright.cmd` w systemie Windows lub `sh ./loopwright` w systemach macOS i Linux.

## Wypróbuj trzy sposoby pracy

W pierwszym przykładzie powstaje postać podróżnika. Do drugiego przygotuj trzy wyrównane obrazy. Trzeci wykorzystuje dołączony model sfery i jawnie zezwala na redukcję siatki do 2 000 trójkątów. Dodaj `--plan` do polecenia modelowania, aby sprawdzić ustawienia przed uruchomieniem Blendera.

```sh
python .agents/skills/loopwright/scripts/rt.py create --brief "Traveler" --hair short --primary "#335C9B" --accent "#A83640" --topology quads --no-reduce --formats glb --output runs/traveler
python .agents/skills/loopwright/scripts/rt.py reference --front front.png --side side.png --back back.png --output runs/from-views
python .agents/skills/loopwright/scripts/rt.py edit examples/sphere_high.obj --topology triangles --faces 2000 --reduce --formats obj --output runs/sphere
python .agents/skills/loopwright/scripts/rt.py progress --run runs/traveler
```

Wbudowany model bazowy to stylizowana postać podróżnika z oddzielnymi częściami, podstawowymi materiałami i mapowaniem UV. Odwzorowanie indywidualnych cech anatomicznych, tworzenie realistycznych portretów, dopracowanie szczegółów ubioru i przygotowanie rigu wymagają dalszego modelowania i weryfikacji.

### Ustawienia siatki

- `--topology keep` zachowuje topologię wejściową. Aby ją przekonwertować, wybierz `triangles` lub `quads`.
- `--faces` określa docelową liczbę ścian, `--face-limit` wyznacza górny limit wielokątów, a `--max-triangles` ogranicza liczbę trójkątów po triangulacji.
- Redukcja jest domyślnie wyłączona. Aby na nią zezwolić, użyj `--reduce` i podaj limit. Samo podanie liczby ścian nie zezwala na redukcję.
- `--prompt` przyjmuje krótkie instrukcje dotyczące siatki po angielsku lub chińsku. Jawnie podane opcje działają niezależnie od języka.

### Obrazy referencyjne i portrety

W przypadku zdjęć zrobionych pod kątem zacznij od [przygotowania widoków ortograficznych](.agents/skills/loopwright/references/ortho.md). Sprawdź wersję postaci i jej pozę, uzupełnij brakujące widoki i zaznacz, które fragmenty opierają się na przypuszczeniach. Poleceniem `ortho` wyrównaj widoki na przygotowanej planszy, a po ich sprawdzeniu przekaż katalog do `reference --ortho`.

Zachowaj oryginalne zdjęcia jako punkt odniesienia dla pomiarów. Do dopasowania i do weryfikacji używaj oddzielnych zestawów widoków. Polecenia `calibrate` i `refine` służą do dopasowania jednego modelu głowy do wszystkich widoków, `retain` do porównania wersji, a `occlusion` do sprawdzenia, jak ubranie wpływa na pomiary. Automatyczne wykrywanie punktów charakterystycznych twarzy wymaga [opcjonalnych zależności](requirements-face.txt) i lokalnego detektora. Zobacz [wskazówki dotyczące dopracowania modelu](.agents/skills/loopwright/references/refinement.md).

W przypadku projektu postaci lub rysunku w kilku rzutach dodaj `--face-pins examples/face-pins.json` do polecenia `create` lub `reference`. Zastąp [przykładowe pomiary](examples/face-pins.json) własnymi. Jeśli mimika na zdjęciach się różni, w polu `primary_view` konfiguracji twarzy podaj nazwę kamery `fit`. Brwi, oczy, nos i usta są oceniane oddzielnie. Zdjęcia `check` służą wyłącznie do weryfikacji.

## Sprawdź wynik

Otwórz plik `result.json` w katalogu danego uruchomienia. Sprawdź wynik w polu `output`, wyrenderowane widoki w `views` i dane potwierdzające wynik w `evidence`. Status `draft` oznacza, że co najmniej jeden cel pozostaje nieosiągnięty. Status `verified` oznacza, że kontrole automatyczne zakończyły się pomyślnie. Status `accepted` wymaga udokumentowanego przeglądu. Status `failed` oznacza, że nie uzyskano żadnej poprawnej wersji modelu.

| Co sprawdzić | Polecenie |
| --- | --- |
| Widoki z przodu, z boku i z tyłu w tej samej skali | `inspect-ortho MODEL.blend --portable --output runs/views` |
| Widoki głowy i całej postaci po dopasowaniu twarzy | `portrait --run runs/face --include Head Eyes Hair --output runs/portrait` |
| Samoprzecięcia w obrębie każdej spójnej powłoki siatki, zdegenerowane trójkąty i załamane czworokąty | `inspect-surfaces MODEL.blend --output runs/surfaces` |
| Porównanie pikseli zdjęcia i renderu ze skalibrowanej kamery | `photo --run runs/face --panels --output runs/pixels` |
| Powiązanie mimiki na siatkach o zgodnej topologii | `expression neutral.blend --pose posed.blend --include Head Beard --output runs/pose` |

[Poradnik dotyczący zdjęć i mimiki](.agents/skills/loopwright/references/photo.md) · `--panels` zawiera fragmenty oryginalnych zdjęć. Zachowaj ich prywatność. Dla skalibrowanego widoku `photo --fit-material Head` zapisuje osobną kopię z dopasowanym materiałem. Zgodność RGB mierzy kolor w danym ujęciu. Geometrię i inne kąty sprawdzaj oddzielnie.

Po `--include` podaj rzeczywiste nazwy siatek. Sprawdź wizualnie, czy oddzielne części nie przenikają się nawzajem. Błędy rzutowania mierzą zgodność na płaszczyźnie obrazu i nie pozwalają potwierdzić dokładnego podobieństwa w 3D.

Główna wersja modelu do edycji jest zapisana w pliku BLEND. Opcjonalnie możesz wyeksportować model do formatów OBJ, GLB i FBX. Przy eksporcie do GLB siatka podlega triangulacji. W aplikacji docelowej sprawdź materiały, wagi wierzchołków i wynik importu.

[Modelowanie postaci](.agents/skills/loopwright/references/character.md) · [CLI i weryfikacja](.agents/skills/loopwright/references/automation.md) · [Przykłady](examples/README.md)

Aby uruchomić zestaw testów offline, wykonaj polecenie `python -B -X utf8 tests/run_all.py`.

## Licencja

[MIT](LICENSE)
