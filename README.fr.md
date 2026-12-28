# Loopwright

[English](README.md) · [Deutsch](README.de.md) · [Español](README.es.md) · [Français](README.fr.md) · [Italiano](README.it.md) · [日本語](README.ja.md) · [한국어](README.ko.md) · [Polski](README.pl.md) · [Português do Brasil](README.pt-BR.md) · [Русский](README.ru.md) · [简体中文](README.zh-CN.md)

**Modélisation de personnages dans Blender avec Codex.** Partez d’une description écrite, d’une planche de vues de face, de profil et de dos ou d’un maillage à modifier. Loopwright préserve les fichiers sources et enregistre les rendus, les mesures et l’historique des vérifications de chaque exécution.

| Point de départ | Commande | Possibilités |
| --- | --- | --- |
| Une idée de personnage | `create` | Définissez la taille, la corpulence, la coiffure et les couleurs d’un personnage modifiable. |
| Des images de référence | `reference` | Ajustez les proportions d’après les vues alignées et vérifiez la silhouette sous chaque angle. |
| Un modèle existant | `edit` | Inspectez le maillage, ajustez les parties sélectionnées ou modifiez la topologie en respectant le nombre maximal de faces. |

## Démarrer dans Codex

Ouvrez le dossier racine du projet dans Codex. Appelez la [compétence du projet](.agents/skills/loopwright/SKILL.md) avec `$loopwright` et précisez ce que vous souhaitez modifier et conserver.

> `$loopwright` Utilise les vues de face, de profil et de dos en pièces jointes. Vise 100 000 quadrilatères sans simplifier le maillage. Compare le visage, les cheveux et les vêtements aux originaux et montre les écarts les plus importants qui subsistent.

Codex peut répartir le travail entre [cinq rôles](.agents/skills/loopwright/references/team.md) chargés de la planification, des références, de la modélisation, de l’art technique et de la vérification indépendante. Blender s’exécute en local. L’interface en ligne de commande (CLI) autonome ne lance pas d’équipe d’agents et ne fait appel à aucun modèle dans le cloud.

## Configurer Blender et Python

Utilisez Python 3.10 ou une version ultérieure ainsi que Blender. Le projet a été testé avec Blender 4.2.15 LTS. Depuis la racine du projet, installez les dépendances et vérifiez l’environnement.

```sh
python -m pip install -r requirements.txt
python .agents/skills/loopwright/scripts/rt.py doctor --json
```

Si votre système utilise `python3`, employez cette commande dans tous les exemples. Assurez-vous que `blender` est accessible via `PATH` ou copiez [.env.example](.agents/skills/loopwright/.env.example) sous le nom `.env` dans le même dossier. Les chemins indiqués dans ce fichier sont relatifs au dossier qui le contient. Gardez ce fichier confidentiel. Pour lancer la CLI, utilisez les raccourcis `.\loopwright.cmd` sous Windows et `sh ./loopwright` sous macOS et Linux.

## Essayer les trois flux de travail

Le premier exemple crée un voyageur. Pour le deuxième, fournissez trois images alignées. Le troisième utilise la sphère fournie et autorise explicitement la réduction du maillage à 2 000 triangles. Ajoutez `--plan` à une commande de modélisation pour vérifier les paramètres avant de lancer Blender.

```sh
python .agents/skills/loopwright/scripts/rt.py create --brief "Traveler" --hair short --primary "#335C9B" --accent "#A83640" --topology quads --no-reduce --formats glb --output runs/traveler
python .agents/skills/loopwright/scripts/rt.py reference --front front.png --side side.png --back back.png --output runs/from-views
python .agents/skills/loopwright/scripts/rt.py edit examples/sphere_high.obj --topology triangles --faces 2000 --reduce --formats obj --output runs/sphere
python .agents/skills/loopwright/scripts/rt.py progress --run runs/traveler
```

Le modèle de départ fourni représente un voyageur stylisé avec des éléments distincts, des matériaux de base et des coordonnées UV. Les particularités anatomiques, les portraits réalistes, les vêtements détaillés et le rigging nécessitent un travail supplémentaire de modélisation et de vérification.

### Réglages du maillage

- `--topology keep` conserve la topologie d’origine. Choisissez `triangles` ou `quads` pour demander une conversion.
- `--faces` fixe un nombre cible de faces, `--face-limit` limite le nombre de polygones et `--max-triangles` le nombre de triangles après triangulation.
- La réduction du maillage est désactivée par défaut. Pour l’autoriser, utilisez `--reduce` avec une limite de faces. Indiquer uniquement un nombre de faces ne suffit pas à autoriser la réduction.
- `--prompt` accepte de brèves instructions en anglais ou en chinois concernant le maillage. Les options explicites fonctionnent quelle que soit la langue.

### Images de référence et portraits

Pour les photos prises de biais, suivez d’abord le [guide de préparation des vues orthographiques](.agents/skills/loopwright/references/ortho.md). Vérifiez la version et la pose du personnage, reconstituez les vues manquantes et signalez les zones reconstituées par déduction. Alignez la planche préparée avec `ortho`, puis passez le dossier vérifié à `reference --ortho`.

Conservez les photos originales comme références pour les mesures. Utilisez des vues distinctes pour l’ajustement et la vérification. Servez-vous de `calibrate` et `refine` pour ajuster un même modèle de tête à toutes les vues, de `retain` pour comparer les versions et de `occlusion` pour vérifier l’effet des vêtements sur les mesures. La détection automatique des points de repère du visage nécessite des [dépendances facultatives](requirements-face.txt) et un détecteur local. Consultez le [guide d’affinage](.agents/skills/loopwright/references/refinement.md).

Pour un dessin ou une planche de vues, ajoutez `--face-pins examples/face-pins.json` à `create` ou `reference`. Remplacez les [mesures d’exemple](examples/face-pins.json) par les vôtres. Si les expressions varient selon les photos, indiquez le nom d’une caméra `fit` dans `primary_view` dans le fichier de configuration du visage. Les sourcils, les yeux, le nez et les lèvres sont évalués séparément. Les photos `check` servent uniquement au contrôle.

## Vérifier le résultat

Ouvrez `result.json` dans le dossier de l’exécution. Examinez la sortie dans `output`, les vues rendues dans `views` et les éléments justificatifs dans `evidence`. Le statut `draft` indique qu’au moins un objectif reste à atteindre. Le statut `verified` signifie que les contrôles automatiques ont réussi. Le statut `accepted` exige qu’une vérification ait été consignée. Une exécution au statut `failed` n’a produit aucun modèle candidat valide.

| Points à vérifier | Commande |
| --- | --- |
| Vues de face, de profil et de dos à la même échelle | `inspect-ortho MODEL.blend --portable --output runs/views` |
| Vues de la tête et du corps après ajustement du visage | `portrait --run runs/face --include Head Eyes Hair --output runs/portrait` |
| Intersections au sein de chaque composante connexe du maillage, triangles dégénérés et quadrilatères repliés | `inspect-surfaces MODEL.blend --output runs/surfaces` |
| Comparer les pixels de la photo et du rendu à caméra calibrée | `photo --run runs/face --panels --output runs/pixels` |
| Lier une expression sur des maillages de même topologie | `expression neutral.blend --pose posed.blend --include Head Beard --output runs/pose` |

[Guide des photos et expressions](.agents/skills/loopwright/references/photo.md) · `--panels` inclut des extraits des photos originales. Gardez-les confidentiels. Pour une vue calibrée, `photo --fit-material Head` enregistre une copie avec un matériau ajusté. La concordance RVB mesure les couleurs de cette vue. Vérifiez séparément la géométrie et les autres angles.

Indiquez les noms réels des maillages après `--include`. Vérifiez visuellement les chevauchements entre les éléments distincts. Les erreurs de projection mesurent l’alignement dans le plan de l’image et ne permettent pas d’établir une ressemblance exacte en 3D.

Le fichier maître modifiable est au format BLEND. Les formats d’exportation facultatifs comprennent OBJ, GLB et FBX. L’exportation au format GLB triangule le maillage. Vérifiez les matériaux, les poids et le comportement à l’importation dans l’application cible.

[Modélisation de personnages](.agents/skills/loopwright/references/character.md) · [CLI et vérification](.agents/skills/loopwright/references/automation.md) · [Exemples](examples/README.md)

Exécutez `python -B -X utf8 tests/run_all.py` pour lancer la suite de tests hors ligne.

## Licence

[MIT](LICENSE)
