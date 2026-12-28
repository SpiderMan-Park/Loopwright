# Loopwright

[English](README.md) · [Deutsch](README.de.md) · [Español](README.es.md) · [Français](README.fr.md) · [Italiano](README.it.md) · [日本語](README.ja.md) · [한국어](README.ko.md) · [Polski](README.pl.md) · [Português do Brasil](README.pt-BR.md) · [Русский](README.ru.md) · [简体中文](README.zh-CN.md)

**用 Codex 在 Blender 中制作角色。** 你可以从一段设定、正侧背三视图或已有模型开始。Loopwright 会保留原件，把每次运行的渲染图、测量数据和评审记录单独保存。

| 从哪里开始 | 命令 | 可以做什么 |
| --- | --- | --- |
| 原创角色设定 | `create` | 为可编辑的角色设置身高、体型、发型和配色。 |
| 角色参考图 | `reference` | 根据对齐后的视图拟合身体比例，逐个角度检查轮廓。 |
| 已有模型 | `edit` | 检查网格，修改指定部件，或在面数预算内转换拓扑。 |

## 在 Codex 中开始

用 Codex 打开项目根目录，输入 `$loopwright` 调用[项目技能](.agents/skills/loopwright/SKILL.md)，说明要改什么、保留什么。

> `$loopwright` 根据附件里的正面、侧面和背面图建模。目标 10 万个四边面，不减面。对照原图检查脸、发型和服装，标出目前差异最大的地方。

Codex 可将规划、参考图分析、建模、技术美术和独立复核分给[五个角色](.agents/skills/loopwright/references/team.md)。Blender 在本机运行。单独使用命令行时不会启动代理团队，也不会调用云端模型。

## 配置 Blender 和 Python

需要 Python 3.10 或更高版本及 Blender。项目已在 Blender 4.2.15 LTS 上测试。请在项目根目录安装依赖并检查环境。

```sh
python -m pip install -r requirements.txt
python .agents/skills/loopwright/scripts/rt.py doctor --json
```

如果系统使用 `python3`，请将下文的 Python 命令一并替换。将 `blender` 加入 `PATH`，或把 [.env.example](.agents/skills/loopwright/.env.example) 复制为同目录下的 `.env`。文件中的相对路径从该目录算起，请勿公开本地配置。Windows 可用 `.\loopwright.cmd`，macOS 和 Linux 可用 `sh ./loopwright`。

## 试用三种建模流程

第一条命令创建一名旅行者。第二条需要你准备三张已对齐的参考图。第三条用项目自带的球体，明确允许将它减到 2,000 个三角面。在建模命令后加上 `--plan`，即可在启动 Blender 前检查参数。

```sh
python .agents/skills/loopwright/scripts/rt.py create --brief "Traveler" --hair short --primary "#335C9B" --accent "#A83640" --topology quads --no-reduce --formats glb --output runs/traveler
python .agents/skills/loopwright/scripts/rt.py reference --front front.png --side side.png --back back.png --output runs/from-views
python .agents/skills/loopwright/scripts/rt.py edit examples/sphere_high.obj --topology triangles --faces 2000 --reduce --formats obj --output runs/sphere
python .agents/skills/loopwright/scripts/rt.py progress --run runs/traveler
```

内置起始模型是一名风格化旅行者，带有独立部件、基础材质和 UV。独特的身体结构、写实肖像、精细服装和骨骼绑定仍需进一步制作与复核。

### 控制拓扑和面数

- `--topology keep` 保留原拓扑。指定 `triangles` 或 `quads` 可请求转换为三角面或四边面。
- `--faces` 设定目标面数，`--face-limit` 限制多边形总数，`--max-triangles` 限制三角化后的面数。
- 默认不减面。允许减面时，请同时给出 `--reduce` 和面数预算。只指定面数不会开启减面。
- `--prompt` 支持简短的中文或英文网格处理指令。任何语言环境下都可以直接指定命令行参数。

### 参考图和人脸拟合

如果照片带有透视或拍摄角度不正，请先按[正交化流程](.agents/skills/loopwright/references/ortho.md)核对角色版本和姿势，补齐缺失视图，标明推断区域。用 `ortho` 对齐准备好的三视图，复核后把输出目录交给 `reference --ortho`。

保留原照作为测量依据，拟合和复核使用不同的照片。用 `calibrate` 和 `refine` 从多个角度调整同一个头模，用 `retain` 比较不同版本，再用 `occlusion` 检查服装遮挡对测量的影响。自动检测面部关键点需要[可选依赖](requirements-face.txt)和本地检测模型，详见[拟合指南](.agents/skills/loopwright/references/refinement.md)。

原创设定和三视图都可以在 `create` 或 `reference` 后加 `--face-pins examples/face-pins.json`，把[样例坐标](examples/face-pins.json)换成自己的测量值。多张照片表情不一致时，在人脸配置的 `primary_view` 填入主表情对应的 `fit` 相机名。眉、眼、鼻、嘴分别检查，`check` 照片只用来复核。

## 检查结果

打开运行目录下的 `result.json`，查看输出文件 `output`、渲染视图 `views` 和验收依据 `evidence`。`draft` 表示仍有目标未达到，`verified` 表示自动检查通过，`accepted` 需要有正式的验收记录。`failed` 表示本次运行没有产出有效的候选模型。

| 检查内容 | 命令 |
| --- | --- |
| 同一比例下的正面、侧面和背面 | `inspect-ortho MODEL.blend --portable --output runs/views` |
| 人脸拟合后的整头和全身视图 | `portrait --run runs/face --include Head Eyes Hair --output runs/portrait` |
| 单个连通壳体内的自相交、退化三角面和折叠四边面 | `inspect-surfaces MODEL.blend --output runs/surfaces` |
| 按原照像素复核固定机位的颜色和轮廓 | `photo --run runs/face --panels --output runs/pixels` |
| 在拓扑对应的部件间联动同一表情 | `expression neutral.blend --pose posed.blend --include Head Beard --output runs/pose` |

[原照复核与表情指南](.agents/skills/loopwright/references/photo.md) · `--panels` 生成的对照图含原照片段，请勿公开。可在已标定的机位用 `photo --fit-material Head` 另存材质校准副本。RGB 吻合度只衡量该机位的颜色，形状和其他角度需单独复核。

请在 `--include` 后填写模型中实际的网格名称。不同部件之间的穿插需要目视检查。投影误差只能衡量图像平面上的对齐程度，无法证明三维形体完全一致。

可编辑的主文件为 BLEND，另可导出 OBJ、GLB 和 FBX。导出 GLB 时网格会三角化。请在目标软件中检查材质、权重和导入效果。

[角色建模](.agents/skills/loopwright/references/character.md) · [命令行与验收](.agents/skills/loopwright/references/automation.md) · [示例](examples/README.md)

运行 `python -B -X utf8 tests/run_all.py` 执行离线测试。

## 许可证

[MIT](LICENSE)
