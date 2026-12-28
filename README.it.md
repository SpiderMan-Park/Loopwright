# Loopwright

[English](README.md) · [Deutsch](README.de.md) · [Español](README.es.md) · [Français](README.fr.md) · [Italiano](README.it.md) · [日本語](README.ja.md) · [한국어](README.ko.md) · [Polski](README.pl.md) · [Português do Brasil](README.pt-BR.md) · [Русский](README.ru.md) · [简体中文](README.zh-CN.md)

**Modellazione di personaggi in Blender con Codex.** Puoi partire da una descrizione scritta, da una tavola con viste frontale, laterale e posteriore o da una mesh da modificare. Loopwright mantiene intatti i materiali di partenza e salva i rendering, le misurazioni e la cronologia delle revisioni di ogni esecuzione.

| Punto di partenza | Comando | Cosa puoi fare |
| --- | --- | --- |
| Un’idea per un personaggio | `create` | Definisci altezza, corporatura, capelli e colori di un personaggio modificabile. |
| Immagini di riferimento | `reference` | Adatta le proporzioni alle viste allineate e controlla la silhouette da ogni angolazione. |
| Un modello esistente | `edit` | Esamina la mesh, modifica le parti selezionate o cambia la topologia rispettando il limite di facce. |

## Primi passi in Codex

Apri la cartella radice del progetto in Codex. Richiama la [skill del progetto](.agents/skills/loopwright/SKILL.md) con `$loopwright` e descrivi cosa vuoi modificare e cosa vuoi conservare.

> `$loopwright` Usa le viste frontale, laterale e posteriore allegate. Punta a 100.000 quadrilateri senza ridurre la mesh. Confronta il viso, i capelli e gli abiti con gli originali e mostra le maggiori differenze ancora presenti.

Codex può suddividere il lavoro tra [cinque ruoli](.agents/skills/loopwright/references/team.md) dedicati alla pianificazione, alle immagini di riferimento, alla modellazione, alla parte tecnica della produzione artistica e alla revisione indipendente. Blender viene eseguito in locale. L’interfaccia a riga di comando (CLI) autonoma non avvia un gruppo di agenti e non richiama modelli nel cloud.

## Configurare Blender e Python

Servono Python 3.10 o una versione successiva e Blender. Il progetto è stato testato con Blender 4.2.15 LTS. Dalla cartella radice del progetto, installa le dipendenze e verifica l’ambiente.

```sh
python -m pip install -r requirements.txt
python .agents/skills/loopwright/scripts/rt.py doctor --json
```

Se il tuo sistema usa `python3`, utilizza questo comando in tutti gli esempi. Assicurati che `blender` sia accessibile tramite `PATH` oppure copia [.env.example](.agents/skills/loopwright/.env.example) nella stessa cartella con il nome `.env`. I percorsi indicati nel file sono relativi alla cartella che lo contiene. Mantieni il file privato. Per avviare la CLI puoi usare le scorciatoie `.\loopwright.cmd` su Windows e `sh ./loopwright` su macOS e Linux.

## Provare i tre flussi di lavoro

Il primo esempio crea un viaggiatore. Per il secondo, fornisci tre immagini allineate. Il terzo usa la sfera inclusa e autorizza esplicitamente la riduzione della mesh a 2.000 triangoli. Aggiungi `--plan` a un comando di modellazione per controllare le impostazioni prima di avviare Blender.

```sh
python .agents/skills/loopwright/scripts/rt.py create --brief "Traveler" --hair short --primary "#335C9B" --accent "#A83640" --topology quads --no-reduce --formats glb --output runs/traveler
python .agents/skills/loopwright/scripts/rt.py reference --front front.png --side side.png --back back.png --output runs/from-views
python .agents/skills/loopwright/scripts/rt.py edit examples/sphere_high.obj --topology triangles --faces 2000 --reduce --formats obj --output runs/sphere
python .agents/skills/loopwright/scripts/rt.py progress --run runs/traveler
```

Il modello di partenza incluso è un viaggiatore stilizzato con parti separate, materiali di base e coordinate UV. I tratti anatomici distintivi, i ritratti realistici, gli abiti dettagliati e il rigging richiedono ulteriore lavoro di modellazione e revisione.

### Controlli della mesh

- `--topology keep` mantiene la topologia originale. Scegli `triangles` o `quads` per richiedere una conversione.
- `--faces` imposta il numero di facce desiderato, `--face-limit` limita il numero di poligoni e `--max-triangles` limita il numero di triangoli dopo la triangolazione.
- La riduzione è disattivata per impostazione predefinita. Per autorizzarla, usa `--reduce` insieme a un limite di facce. Indicare soltanto il numero di facce non autorizza la riduzione.
- `--prompt` accetta brevi istruzioni sulla mesh in inglese o in cinese. Le opzioni esplicite funzionano in qualsiasi lingua.

### Immagini di riferimento e ritratti

Per le foto scattate da angolazioni oblique, segui prima la [guida alla preparazione delle viste ortografiche](.agents/skills/loopwright/references/ortho.md). Controlla la versione e la posa del personaggio, ricostruisci le viste mancanti e indica le aree ricavate per deduzione. Allinea la tavola preparata con `ortho`, quindi passa la cartella verificata a `reference --ortho`.

Conserva le foto originali come riferimento per le misurazioni. Usa viste diverse per l’adattamento e per la verifica. Utilizza `calibrate` e `refine` per adattare uno stesso modello della testa a tutte le viste, `retain` per confrontare le versioni e `occlusion` per controllare come gli abiti influiscono sulle misurazioni. Il rilevamento automatico dei punti di riferimento del viso richiede [dipendenze facoltative](requirements-face.txt) e un rilevatore locale. Consulta la [guida al perfezionamento](.agents/skills/loopwright/references/refinement.md).

Per un disegno o una tavola con più viste, aggiungi `--face-pins examples/face-pins.json` a `create` o `reference`. Sostituisci le [misure di esempio](examples/face-pins.json) con le tue. Se le foto mostrano espressioni diverse, indica in `primary_view` il nome di una camera `fit` nella configurazione del volto. Sopracciglia, occhi, naso e labbra vengono valutati separatamente. Le foto `check` servono solo per la verifica.

## Verificare il risultato

Apri `result.json` nella cartella dell’esecuzione. Controlla il risultato in `output`, le viste renderizzate in `views` e i dati a supporto in `evidence`. Lo stato `draft` indica che almeno un obiettivo non è ancora stato raggiunto. Lo stato `verified` indica che i controlli automatici sono stati superati. Lo stato `accepted` richiede una revisione registrata. Un’esecuzione con stato `failed` non ha prodotto alcun candidato valido.

| Cosa verificare | Comando |
| --- | --- |
| Viste frontale, laterale e posteriore alla stessa scala | `inspect-ortho MODEL.blend --portable --output runs/views` |
| Viste della testa e del corpo dopo l’adattamento del viso | `portrait --run runs/face --include Head Eyes Hair --output runs/portrait` |
| Intersezioni all’interno di ciascuna componente connessa della mesh, triangoli degeneri e quadrilateri ripiegati | `inspect-surfaces MODEL.blend --output runs/surfaces` |
| Confrontare i pixel della foto e del rendering con la camera calibrata | `photo --run runs/face --panels --output runs/pixels` |
| Collegare la stessa espressione su mesh con topologia corrispondente | `expression neutral.blend --pose posed.blend --include Head Beard --output runs/pose` |

[Guida a foto ed espressioni](.agents/skills/loopwright/references/photo.md) · `--panels` include ritagli delle foto originali. Mantienili privati. Con una vista calibrata, `photo --fit-material Head` salva una copia con il materiale corretto. La corrispondenza RGB misura il colore in quella vista. Verifica separatamente la geometria e le altre angolazioni.

Dopo `--include` indica i nomi effettivi delle mesh. Controlla visivamente le sovrapposizioni tra parti separate. Gli errori di proiezione misurano l’allineamento sul piano dell’immagine e non consentono di dimostrare una somiglianza esatta in 3D.

Il file principale modificabile è in formato BLEND. I formati di esportazione facoltativi includono OBJ, GLB e FBX. L’esportazione in GLB triangola la mesh. Verifica i materiali, i pesi e il comportamento in fase di importazione nell’applicazione di destinazione.

[Modellazione di personaggi](.agents/skills/loopwright/references/character.md) · [CLI e revisione](.agents/skills/loopwright/references/automation.md) · [Esempi](examples/README.md)

Esegui `python -B -X utf8 tests/run_all.py` per avviare la suite di test offline.

## Licenza

[MIT](LICENSE)
