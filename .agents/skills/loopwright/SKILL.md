---
name: loopwright
description: Use for Blender character modeling from an original brief, front/side/back reference images, or an existing mesh. Use when users ask for 三视图建模、原创角色、修改模型、人脸拟合、衣装适配、三角面、四边面、面数预算、可选减面、拓扑检查 or local export and visual review. Coordinate the project agents and use the local Loopwright workflow.
---

# Loopwright 角色建模

在项目根目录工作。Windows 用 `.\loopwright.cmd`，其他平台用 `sh ./loopwright`，下文记作 `rt`。先运行 `rt doctor --json`，核对 Python、Blender 和本次需要的模块。运行数据只保存在项目任务目录。不要覆盖输入或全局安装技能。

## 参考图预处理

先检查是否为同一版造型、同姿势、无明显透视、齐头齐脚的正面、纯侧面和背面。剧照、海报、手办、斜拍或缺失视角必须先走[正交化流程](references/ortho.md)。参考分析师核对原图，缺关键证据时按用户授权检索同一角色、同一版本的公开资料，仍不清楚再向用户索取。用图像工具根据原图制作新的正交建模参考，运行 `ortho` 分离和等比对齐，目检通过后再建形。不要把透视图简单拉伸、把模型回渲图替换成输入或用合成图自证还原度。

## 从需求到任务

1. 确认原始输入、可改和保留的部分、构图和比例、面型、面数单位、减面许可、交付格式与验收场景。沿用已确认约束。直接推进可逆步骤。
2. 按[团队流程](references/team.md)分派。Lead 汇总，规划师、参考分析师、建模师、技术美术和独立复核者按项目角色执行。全开时五个角色都要收到明确任务，槽位不足分批。CLI 只执行本地工作，`steps` 只描述分工。
3. 将用户自然语言拆成设计、控制参数和网格约束。`--brief` 留存设计并识别少数体型、发长和配色词，用显式参数表达关键设计。`--prompt` 只放受支持的短网格指令，例如 `"四边面，最多 3 万面，不减面"`。复杂需求由 Codex 阅读后按造型分件处理。无法确认的要求标注待核实。
4. 先用 `--plan` 预检，再用新 `--output runs/任务名` 执行。省略目录时读返回路径，原参数和目录可续跑。只有输入或设定改变时需另开版本。

| 入口 | 首次动作 | 后续 |
|---|---|---|
| `create --brief "短发，蓝色外套，红围巾"` | 建可编辑的风格化人形底稿 | 对照设定调整轮廓、头脸、发束、服装和材质 |
| `reference --front 正.png --side 侧.png --back 背.png` | 确认站姿、侧视方向、画面留白和遮挡 | 从参考中提取服装、发色和肤色，明确传入色板。查看截面、分区叠图与面部近景，按[角色方法](references/character.md)校正 |
| `edit 文件 --mode audit` | 先看对象、UV、形态键、绑定和预算 | 对指定分件用 `edit 文件 --object 名称` 修改，拟合和重建按下文分流 |

原创和三视图都要读[角色方法](references/character.md)。参数模板无法表达的角色，在任务目录生成独立 Blender 脚本，用工程几何模块或自定义截面和分件实现。脚本保存新的 BLEND，经 `edit` 审核和导出。禁止把模板的配色变化当作完成整个设计。

## 人脸和五官

- 原创建形或正交三视图时，按[正侧脸标记](references/character.md#可选的正侧脸标记点)将实测点传给 `create` 或 `reference` 的 `--face-pins`。分别量内外眼角、睑缘、眉峰、鼻翼、唇缘、额颧、下颌与耳廓。只提供量得到的完整组。区分 `face_fit.measured`、`clipped` 与 `estimated`。没有照片的原创只验造型约束。
- 已有静态头模时，先保留原件并确认可动对象。多张照片表情不同时，在拟合前确定[主表情](references/refinement.md#指定主表情)，在 `face` 清单的 `primary_view` 填入该 `fit` 相机名。留出图只作复核。有自然不对称证据时不要开启镜像。
- `refine` 后按 `feature_progress` 和每个角度的 `features` 对照眉、眼、鼻、嘴。核对 `source_consistency.vector_conflicts`，分清同一几何上的误差、表情冲突、遮挡和取景偏差。复查眼角倾斜、睑缘包覆、鼻翼转折与唇缝，需要核对眼神时用 `portrait --iris` 单独量虹膜与眼角的相对位移，再看原图。不得用平均值代替局部验收或把投影误差换算成身份相似率。
- 用户要逐像素临摹、五官细节或量化相似度时，在几何复核后按[原图复拍与表情](references/photo.md)运行 `photo --run 拟合目录 --panels --output 新目录`。不需要原照片段时省略 `--panels`。用 `portrait` 的 468 点误差、原图像素差及外眼角归一化误差检查形状，用 `photo` 单列颜色和已标注轮廓。明确区域、机位、是否参与过拟合，严禁将颜色吻合度当作身份或全角度还原率。
- 调材质前保存可换灯主模型。仅在需要匹配特定镜头时用 `photo --fit-material 网格名` 生成副本，复核其他角度的退步项。遇到不同口型或下颌姿势时，独立制作同拓扑表情稿，用 `expression` 连接主件和跟随件。保留中性形态，不按相机自动切换。

## 网格和保护项

- 既有网格默认保留。`--topology triangles|quads` 控制面型，`--faces N` 为目标，`--face-tolerance P` 为百分比，`--face-limit N` 和 `--max-triangles N` 分别约束面数和三角形开销。目标默认精确，达不到要保留差异。
- 面数不授予减面许可。只有用户明确要求或允许且指定面型与预算时加 `--reduce`。保留细节用 `--no-reduce`。检查三角等价值和修改器求值结果。重建后逐项检查丢失的属性。
- [命令、预算和报告](references/automation.md) · [四边面重建](references/autoretopo.md) · [保拓扑拟合](references/nativefit.md) · [衣装贴合](references/garment.md)。需逐区布线时才使用 [detail 流程](references/manual.md)和[工具表](references/cli.md)。
- 预览、BLEND 和交换文件分别验收。检查请求范围内的所有对象、材质、UV、绑定、动作与引擎重导。缺少骨架或引擎实测时如实注明。

## 持续收敛

按[持续拟合与复核](references/refinement.md)执行。角色有原图时，锁定输入、取景和误差目标，分开拟合图与复核图。每轮保存 BLEND、同角度渲染和分区误差。以原始资料为验收依据，新图对照上一轮误差只用来判断进退。`reference` 自动修正截面。通过 `calibrate` 和原图标定相机，再用 `refine` 处理局部。局部已由可靠角度定形时用 `protect` 保护并继续计分。自定义模型通过 `edit --mode audit` 和 `compare` 复核三视图。`stalled` 先查 `pending_methods`，有剩余方法则继续，否则转角色修形或解决证据冲突，重跑原例。衣领、帽檐等物体遮挡脸时用 `occlusion` 临时隔离检查。完整着装得分必须保留。改版后用 `retain --runs 旧测量目录 新测量目录` 核对同一标尺下的分区择优。若要合并不同部件，重测合并后的文件。不得把一批结束或技术检查通过当成外观通过。
原创按已确认设定逐项看图返修。编辑同时复核改动区和保留区，不擅自为未指定区域设造型目标。

## 复核与交付

用 `rt progress --run DIR` 读取当前结果，核对 `failures`、`notes`、`evidence`、`views` 与输入版本。三视图额外核对 workflow.confidence 和 workflow.warnings。低置信时逐项说明省略的截面和采用的替代值，外轮廓分数不能代表人物还原率。程序通过为 `verified`。让实际独立复核者打开对应原图和这版渲染，记录比例、轮廓、脸、拓扑、交付格式与未测项。仅有自检时保持未独立验收状态。

有真实复核时按[评审协议](references/automation.md)填写当前 `review_id`、`sha256`、`passed`、`score` 和 `summary`，用 `rt judge --run DIR REVIEW.json` 登记并复查返回版本。视觉问题交还对应角色。未过硬约束、证据冲突或无充分参考时交代限制。向用户提供实际主文件、要求的交换文件、面数与复核结论。

要求五官及整头还原时，先分开主表情与其他表情。新的原照加入拟合后，用同组照片复测以往版本。执行 `portrait --run 拟合目录 --include 头部全部网格名 --output 新复核目录`，查看[整头复核说明](references/refinement.md#五官整头和实模正交)。逐侧检查五官和真实正交渲染，另核耳廓、发型和头颈。只需实模正交实渲可直接用 `inspect-ortho`。

保存交付网格后执行 `inspect-surfaces 成品.blend --output 新目录`。按[表面复核](references/refinement.md#复核四边面和三角面的实际表面)区分确认穿插和待复核项，修复后回读同一文件再验。跨壳穿帮和服装遮挡另验。
