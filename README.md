# Loopwright

[English](README.md) · [Deutsch](README.de.md) · [Español](README.es.md) · [Français](README.fr.md) · [Italiano](README.it.md) · [日本語](README.ja.md) · [한국어](README.ko.md) · [Polski](README.pl.md) · [Português do Brasil](README.pt-BR.md) · [Русский](README.ru.md) · [简体中文](README.zh-CN.md)

**Character modeling in Blender with Codex.** Start from a written brief, a front/side/back turnaround, or a mesh you want to edit. Loopwright keeps the source intact and saves each run with its renders, measurements and review history.

| Start with | Command | What you can do |
| --- | --- | --- |
| A character idea | `create` | Set height, build, hair and colors on an editable character. |
| Reference images | `reference` | Fit proportions to aligned views and check the silhouette from each angle. |
| An existing model | `edit` | Inspect the mesh, adjust selected parts or change topology within a face budget. |

## Start in Codex

Open the project root in Codex. Invoke the [project skill](.agents/skills/loopwright/SKILL.md) with `$loopwright` and describe what should change and what to preserve.

> `$loopwright` Use the attached front, side and back views. Aim for 100,000 quads without reducing the mesh. Compare the face, hair and clothing against the originals and show the largest remaining differences.

Codex can divide the work among [five roles](.agents/skills/loopwright/references/team.md) for planning, references, modeling, technical art and independent review. Blender runs locally. The standalone CLI does not start a team or call a cloud model.

## Set up Blender and Python

Use Python 3.10 or later and Blender. The project has been tested with Blender 4.2.15 LTS. From the project root, install the dependencies and check the environment.

```sh
python -m pip install -r requirements.txt
python .agents/skills/loopwright/scripts/rt.py doctor --json
```

If your system uses `python3`, use that command throughout. Put `blender` on your `PATH` or copy [.env.example](.agents/skills/loopwright/.env.example) to `.env` in the same folder. Paths in that file are relative to its directory. Keep it private. The CLI shortcuts are `.\loopwright.cmd` on Windows and `sh ./loopwright` on macOS and Linux.

## Try the three workflows

The first example builds a traveler. For the second, supply three aligned images. The third uses the included sphere and explicitly allows reduction to 2,000 triangles. Add `--plan` to a modeling command to check the settings before running Blender.

```sh
python .agents/skills/loopwright/scripts/rt.py create --brief "Traveler" --hair short --primary "#335C9B" --accent "#A83640" --topology quads --no-reduce --formats glb --output runs/traveler
python .agents/skills/loopwright/scripts/rt.py reference --front front.png --side side.png --back back.png --output runs/from-views
python .agents/skills/loopwright/scripts/rt.py edit examples/sphere_high.obj --topology triangles --faces 2000 --reduce --formats obj --output runs/sphere
python .agents/skills/loopwright/scripts/rt.py progress --run runs/traveler
```

The built-in starting model is a stylized traveler with separate parts, basic materials and UVs. Distinctive anatomy, realistic portraits, detailed clothing and rigging require additional modeling and review.

### Mesh controls

- `--topology keep` preserves the input topology. Choose `triangles` or `quads` to request conversion.
- `--faces` sets a target, `--face-limit` caps polygons and `--max-triangles` caps the triangulated count.
- Reduction is off by default. Use `--reduce` with a budget to permit it. A face count alone does not authorize reduction.
- `--prompt` accepts short mesh instructions in English or Chinese. Explicit flags work in every language.

### Reference images and portraits

For angled photos, follow [orthographic preparation](.agents/skills/loopwright/references/ortho.md) first. Check the character version and pose, reconstruct the missing views and label inferred areas. Use `ortho` to align the prepared sheet, then pass the reviewed directory to `reference --ortho`.

Keep original photos as measurement targets. Separate fitting views from check views. Use `calibrate` and `refine` to adjust a shared head, `retain` to compare revisions and `occlusion` to check how clothing affects measurements. Automatic face landmarks require [optional dependencies](requirements-face.txt) and a local detector. See the [refinement guide](.agents/skills/loopwright/references/refinement.md).

For a character design or turnaround, pass `--face-pins examples/face-pins.json` to `create` or `reference`. Replace the [sample measurements](examples/face-pins.json) with your own. For photos with different expressions, set `primary_view` to the name of a `fit` camera in the face manifest. The solver checks brows, eyes, nose and lips separately and keeps `check` photos out of the fit.

## Review the result

Open `result.json` in the run directory. Check `output`, the rendered `views` and the supporting `evidence`. A `draft` still misses a target. `verified` means automated checks passed. `accepted` requires a recorded review. A `failed` run has no valid candidate.

| Check | Command |
| --- | --- |
| Front, side and back at a consistent scale | `inspect-ortho MODEL.blend --portable --output runs/views` |
| Head and body views after face fitting | `portrait --run runs/face --include Head Eyes Hair --output runs/portrait` |
| Intersections within each connected shell, collapsed triangles and folded quads | `inspect-surfaces MODEL.blend --output runs/surfaces` |
| Compare original and rendered pixels in calibrated views | `photo --run runs/face --panels --output runs/pixels` |
| Link the same expression across meshes with matching topology | `expression neutral.blend --pose posed.blend --include Head Beard --output runs/pose` |

[Photo and expression guide](.agents/skills/loopwright/references/photo.md) · `--panels` includes original image crops. Keep them private. Use `photo --fit-material Head` with a calibrated view to create a separate appearance study. RGB agreement measures colour in that view. Check geometry and other angles independently.

Use actual mesh names after `--include`. Check overlaps between separate parts visually. Projection errors measure alignment in the image plane and cannot establish an exact 3D likeness.

The editable master is a BLEND file. Optional exports include OBJ, GLB and FBX. GLB triangulates the mesh. Check materials, weights and import behavior in the target application.

[Character modeling](.agents/skills/loopwright/references/character.md) · [CLI and review](.agents/skills/loopwright/references/automation.md) · [Examples](examples/README.md)

Run `python -B -X utf8 tests/run_all.py` for the offline test suite.

## License

[MIT](LICENSE)
