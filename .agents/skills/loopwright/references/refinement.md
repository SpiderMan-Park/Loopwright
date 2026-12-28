# 从原始资料到持续返修

在项目根目录，Windows 把下文 `rt` 换成 `.\loopwright.cmd`，其他系统换成 `sh ./loopwright`。使用 Codex 时直接说需求即可，Lead 负责生成配置、调用命令、看图和保存最优版。三种入口共用这个工作方法。辅助命令不改变入口。

## 先固定验收依据

1. 原创先按文字列出可观察的要求，定下比例、轮廓、配色和重点细节。没有对应照片时不报相似率。
2. 参考建模先区分同版实拍、戏服、玩具与宣传图。姿势和视角不同的材料先走[正交化](ortho.md)。原始照片保留文件名和 SHA256。正交辅助图负责建形与量轮廓，角色身份和材质回到原图验。取景、朝向、门槛与复核图在拟合前固定。
3. 编辑保留原件，记录允许移动的对象、禁止改动的对象和关键属性。每轮复查未选部位。若指定面数和面型，每轮同时检查。减面许可单列。
4. 由未参与制作的独立复核者对照原始输入。拒绝使用候选自己的渲染作为真值。重复文件或相同像素检查只能发现部分误用，对裁切、翻转、重绘等情况仍需核对来源。

## 循环规则

每轮保存输入标识、改动、候选、同角度视图、实测数据和保留理由。只允许把相邻版本的**误差**作比较。原始输入始终是比较目标。

| 发生什么 | 下一步 |
|---|---|
| 有改进且未达标 | 从当前保留版继续，校正最大可验证偏差 |
| 退步、翻面、退化或拟合图无法识别人脸 | 撤回该候选，从保留版换步长或局部策略。基线或资源损坏须先修复 |
| 自动策略停滞 | 查看具体视角和区域。截面调不动就修局部结构，点位矛盾就复查照片、相机、姿势和表情。改法后重开一个版本，用同一目标与复核图重测 |
| 用户预算耗尽 | 保留可打开的版本、真实未通过项和续跑路径。未指定预算时不自行设两轮上限 |
| 参考缺失 | 在授权范围查同一造型，存下出处及差异。仍不能确定则索取最有用的具体角度。其余部分继续 |
| 所有数值约束通过 | 复核头发走向、眼神、明暗、服装、材质、遮挡、面型和约定的交付格式。未通过继续修 |

遇到明确冲突且已无可验证的改法，报告受阻原因及解除条件。禁止降低阈值、悄悄移除难图、重复相同输入空转或把轮数当完成度。Lead 负责把一次局部拟合接到下一次修形。CLI 不会自行发起联网、调用另一个模型或替代独立验收。

## 正侧背轮廓

```sh
rt reference --ortho runs/ortho --output runs/body
rt progress --run runs/body
```

默认对每张图分别要求交并比 ≥ 0.995，左右外轮廓平均横向偏差 ≤ 身高的 0.002。可按用户目标在建模前用 `--min-iou`、`--max-outline-error` 设定。`reference` 每轮量取同一高度坐标下的截面，先尝试比例校正，退步后缩步或单区调整，显式指定的比例保持锁定。不会按背景颜色猜测灰模的边界，Blender 预览保留透明通道。

`--attempts N` 只限制当前批次。遇 `batch_budget`，用相同输入、目录和 `--retry --attempts N` 继续。`stalled` 时看 `convergence.local_review` 指出的角度与区域。轮廓不达标，即使 `technical_passed` 为真也保持 `draft`，退出码 3。实际复核与登记按[评审协议](automation.md)执行。

模板不能表达的造型，用任务目录中的 Blender 脚本改造对应分件，另存到新文件。重做后直接核对这份模型，保留清晰的原图和三视图证据。

```sh
rt edit hero.blend --mode audit --require-uv --views front,left,back,three_quarter --output runs/check01
rt compare --run runs/check01 --ortho runs/ortho --output runs/compare01
```

也可用 `--front front.png --side side.png --back back.png --side-view left` 替代 `--ortho`。右侧视图须把两个命令中的 `left` 都改成 `right`。`compare` 读取已验证的同一份 `edit` 审核或编辑结果，输出三张叠加图、`report.json`、最差区域与修复建议。0 只表示默认轮廓门槛通过，3 表示有差距，两者都不会授予外观验收。青色为参考独有，橙色为模型独有，深色为交叠部分。

## 多角度局部拟合

`refine` 在本机用固定正交相机把照片像素换算为模型尺度的投影偏差。`face` 用检测点调整脸部，`pins` 用人工确认的相同顶点调整发梢、衣襟、护腕等。`pins` 只计算实际顶点投影，不会自动判断遮挡。人工标记时只选各图都可见并对应同一实体的点。正交或弱透视近似适合距离较远的小视场，强透视和镜头畸变需要单独校正。

要求 Blender 世界单位 1 米、单用户本地静态网格。已绑定、关联库、修改器或形态键网格应先在副本上处理并另验保护项。只修改 `objects` 内几何，不会自动绑定、减面或转换面型。校正前后核对贴图及外链。每次运行使用独立目录，素材和资产留在目录外。

### 已有标定相机

简化的 `pins` 示例如下。标记、比例、相机和文件名都应换成实际测量。真实任务使用多个有空间分布的标记。各视图的物体、顶点、分区和顺序必须一致。

```json
{
  "mode": "pins",
  "objects": ["Collar"],
  "topology": "quads",
  "mean_mm": 1.5,
  "region_mm": 3,
  "step_mm": 1.5,
  "max_total_mm": 5,
  "radius_mm": 17,
  "views": [
    {"camera":"A","role":"fit","source":"photos/a.png","centre":[512,512],"pixels_per_m":2500,
      "pins":[{"object":"Collar","vertex":123,"group":"lapel","xy":[315,448]}]},
    {"camera":"B","role":"fit","source":"photos/b.png","centre":[506,512],"pixels_per_m":2400,
      "pins":[{"object":"Collar","vertex":123,"group":"lapel","xy":[344,453]}]},
    {"camera":"C","role":"check","source":"photos/c.png","centre":[500,512],"pixels_per_m":2600,
      "pins":[{"object":"Collar","vertex":123,"group":"lapel","xy":[376,442]}]}
  ]
}
```

- `centre` 是正交取景框中心在原图的像素坐标，左上为原点，向右、向下为正。`pixels_per_m` 是原图每米对应的像素数。Blender 相机无偏移、无反射和剪切，正交跨度取相机自身的 `ortho_scale`。保持输入与相机的方向一致。
- 至少两个相互分离的 `fit` 方向。留出至少一张 `check` 作复核。后者只评估误差，不驱动形变、拟合候选排名或步长选择。无独立图时保持未验状态。
- `faces` 可锁定全场景网格总面数，`topology` 可取 `quads`、`triangles` 或 `keep`。`symmetry_x` 仅适用于以世界 X=0 为对称面的角色。`step_mm` 限单步位移，`max_total_mm` 限相对本次输入的总位移，`radius_mm` 决定平滑范围。
- 某处已由可靠侧照定形时可加 `"protect":[{"centre_m":[0,-0.12,1.72],"radii_mm":[7,18,32],"feather":0.7}]`。每个椭球按世界坐标中心和三个轴半径保护原始顶点，边缘外 0.7 个归一化半径内平滑放开。保护区仍须评分，不会降低目标。换人物时必须重新量位置。
- `mean_mm` 限各角度与各区等权平均误差，`region_mm` 限任一视角最差分区的平均误差。拟合和复核分别统计。`weights` 按图调整求解权重，不改变计分。一个区域中各点按二维欧氏距离计分，毫米数只在投影和给定标尺下成立。

```sh
rt refine hero.blend --spec marks.json --output runs/lapel --plan
rt refine hero.blend --spec marks.json --output runs/lapel
rt refine hero.blend --spec marks.json --output runs/lapel --status
```

跨机器交接时，清单中的 `source` 用相对文件名，逐图填写真实的 `sha256`。用 `refine … --sources 原图目录` 可在新位置读取相同原图。命令会拒绝超出目录、丢失摘要或与原图不符的文件。

### 没有相机

先标定原图。把上例的顶层加上 `"span_m": 0.306` 等实际取景跨度，各图的 `centre` 与 `pixels_per_m` 替换为 `anchors` 数组。每个元素形如 `{"xyz":[-0.032,-0.091,1.744],"xy":[368,195]}`，分别表示世界米坐标和原图像素。每图至少 6 个不同的非共面锚点，像素位置不能共线。覆盖不同深度和图像各方向，避开会随表情或布料移动的锚点。`anchors` 用来定相机，`pins` 用来改网格，两者作用不同。

```sh
rt calibrate hero.blend --spec anchors.json --output runs/cameras
rt refine runs/cameras/calibrated.blend --spec runs/cameras/spec.json --output runs/lapel02
```

`calibrate` 保留原件，把相机写入副本。打开 `report.json` 检查各角度残差、剔除的锚点和尺度。标定误差过大时先修锚点。人脸模式在第二条命令追加检测器参数。

### 人脸自动标定

缺少逐点锚点时，先量模型双眼的位置。对面朝 −Y、Z 向上的中性头部，`mode` 设为 `face`。每张图只需相机名称、真实来源、`role` 和需要的裁切或曝光值。删除逐图 `anchors`、`pins`、`centre` 和 `pixels_per_m`。顶层写 `"span_m": 0.306` 和 `"face_frame":{"eye_midpoint_m":[0,-0.0843,1.744],"eye_distance_mm":64.6}`，数值为示例。每只眼取内外眼角的中点，再量左右眼中点的中点和距离。不要直接照搬示例身高或眼距。

```sh
rt calibrate hero.blend --spec photos.json --detector models/face_landmarker.task --output runs/cameras02
rt refine runs/cameras02/calibrated.blend --spec runs/cameras02/spec.json --detector models/face_landmarker.task --output runs/head02
```

从拟合图推断 468 个共享空间点，结果在 `report.json` 的 `guide.xyz_m`。每张照片按可用的分布式锚点估计取景，复核图只标定自身。该点集可用于初始雕刻和对位，不能当成扫描或独立真值。检查每张相机报告与原图，姿势冲突、检测失败和极侧脸改用手工锚点方式。

### 指定主表情

如果希望保留某张原照的神态，把 `"primary_view": "Front"` 放在 `mode` 同级，`Front` 换成清单内一个 `role` 为 `fit` 的相机名。推荐清晰、无遮挡、角度接近正面的照片。此字段只用于 `face`，不接受 `check` 相机。手工标定和自动标定都可用，`calibrate` 生成的 `spec.json` 会保留选择。不指定时，多张拟合图按共识估计眼口开合。

- 使用 `face_frame` 并指定主图时，标定从额头、眼角、鼻梁与鼻尖选取最多 17 个较稳定的锚点。各拟合角度对齐后取多视图中值，再以眼角和嘴角为局部基准，恢复主图左右眉眼及嘴唇的相对投影。修形只作用于主图像平面，深度仍来自多视图估计。仅有两幅拟合图时，中值是两者均值，无法单独排除一个错误的深度估计。
- 在 `guide.expression.regions` 核对使用、跳过的索引和最大修正。超出裁切范围、角点不可靠或位移超过设定眼距四分之一的点不强制贴合。极侧脸、强透视和遮挡仍需手工核对。留出图仅用于标定各自相机和复核。
- 已有相机时直接用 `refine`。在原有清单上追加主图名称即可，无需更换照片或相机。未设 `symmetry_x` 时左右独立。若有不对称依据，应保留这一默认值。

### 人脸检测与拟合

可选依赖用 `python -m pip install -r requirements-face.txt` 安装到项目环境。按 [MediaPipe Face Landmarker 说明](https://ai.google.dev/edge/mediapipe/solutions/vision/face_landmarker)取得[本地检测模型](https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task)。工具不自动下载，检测在本机完成。使用时注意素材授权。

复用本机环境时，可在技能根目录的 `.env` 填 `LOOPWRIGHT_FACE_TASK`，以后省略 `--detector`。命令行参数优先。仅当用 `pip --target` 把依赖安装到受信任的独立目录时，才设置 `LOOPWRIGHT_FACE_LIBS`。两项均可填写相对于 `.env` 所在目录的路径。`doctor --json` 分开报告 NumPy、MediaPipe、检测器文件和渲染脚本。

把 `mode` 改为 `face`，列出共同移动的脸、眼睑、眼球、眉毛、胡须等对象，删除各图的 `pins`。原图多人或人脸太小时指定 `crop: [x,y,宽,高]`，保留全图坐标。暗图可加 `exposure` 作为检测增益。`size` 控制方形试渲尺寸，`samples` 控制采样。`weights` 可按 `brows`、`eyes`、`nose`、`cheeks`、`jaw`、`mouth` 调整。

```sh
rt refine hero.blend --spec face.json --detector models/face_landmarker.task --output runs/face
```

每轮从不可变的输入重放已保留的形变，增加一次新修正，按原相机渲染并复测。新版本使用新运行目录。`pins` 保持原有分区与排序。`face` 在检测到的 468 点中选 139 个控制位，包含四个眼角、内外唇和下巴。

1. 用所有拟合图估计标记在三维中的位置。根据跨视角投影不一致的程度降低离群点影响。分别比较两眼和唇缝的开合变化，眨眼和说话造成的偏差对相关形变影响较小。主图在自身像平面上具有较高权重。所有测量仍按原始照片计分。
2. `broad` 先修整体。`contour` 用带正则项的紧支撑径向基函数修相邻轮廓。`shape` 去掉各区整体平移后修内部形状。仍未改善时缩步、尝试误差最大的区域和细调，再逐区尝试轮廓、眼睑或内唇开合和其他局部平移。`opening:eyes`、`opening:mouth` 沿上下边界的分离方向修形，限制闭合量。完全重合的点无法靠一个连续位移场分开，需检查网格结构。
3. 原六区均差与五官均差分别对照 `mean_mm`。指定主图时，该图两项均差也必须单独通过。任一视角的原分区、24 个细分区域均差和 20 对关键点的向量误差都不能超过 `region_mm`。向量误差同时反映长度和方向，例如同宽但眼尾倾斜错误也会报警。拟合与留出分开统计。
4. `features.groups_mm` 按眉、眼、鼻、嘴分别统计，每项取该部位各轮廓均差的平均与各点对向量误差平均的算术平均，四项再等权平均。只用拟合图择优。人脸候选不能让拟合组的原六区均差或五官均差上升。选定主图时，也不能让主图原均差或四项中的任一项上升。通过这些保护后，先选达到全部门槛的候选。其余按原均差加最差原分区均差的 0.12 倍排序，人脸再加五官均差，有主图时再加主图两项均差的平均值。相同状态下人脸排序值须改善超过 0.002 毫米才更新。`feature_progress` 对照初始和保留版，单次运行与 `retain` 使用相同的判断。
5. `source_consistency.conflicts` 和 `vector_conflicts` 列出原图之间的冲突。`vectors` 下的 `pair_bound_mm` 是一对相机在共同投影方向上，固定三维线段所能达到的最差向量误差下界。比如上下唇点的差值矛盾，即使整嘴均差尚可，一个静态头也可能无法同时满足张口与闭口照。核对相机、标记、遮挡和表情，保留原分数与门槛。所有可用方法均未改善才返回 `stalled`。

此处采用多视角共用形体与局部标记的思路，参见 [FaceBuilder 对多视角标记的说明](https://keentools.io/help/faqs-and-links)、[密集人脸标记拟合研究](https://arxiv.org/abs/2204.02776)与[表情和身份细节分离研究](https://arxiv.org/abs/2012.04012)。实现使用本地标记和数值求解，未集成外部雕刻插件或上述论文的训练模型。

每轮还检查被选网格写入 Blender 单精度坐标后的实际三角划分。极细的边缘可能在四边面面积仍为正时压扁其中一个三角形。仅当原三角形有效、顶点可移动、变化近似刚性平移时，才允许统一平移来保留原细节。允许的舍入修正最多为四个浮点间距且不超过 0.0005 毫米，仍受单步和总位移约束。`precision_repairs` 按对象记录涉及的三角形数。无法安全保留则撤回候选。最后仍要通过 `inspect-surfaces` 检查交叉和翻折。

`--rounds N` 限制本次尝试数，含首次基线与被拒候选。`batch_budget` 或中断后在同一目录重复原命令即可继续。`--status` 复查证据。若结果列出 `pending_methods`，直接用原命令跑剩下的区域。文件、阈值或相机变动须另开新版本。`result.json` 指向当前最佳文件，`state.json` 保存历史，候选目录保留测量与请求。切勿默认交最后一轮。

`needs_review` 表示两组数值门槛通过，仍要外观复核。`no_check` 缺留出图，`check_failed` 需检查独立视角，`stalled` 需换方法。除预检和状态查询外，只有 `needs_review` 返回 0，其他有效未通过结果返回 3。`refine` 的 `accepted` 始终为假。最后用 `edit --mode audit` 回读和检查交付模型，另记录独立复核结论。

显存不足时可让 `refine` 用 CPU 渲染。PowerShell 当前窗口设置 `$env:LOOPWRIGHT_DEVICE="CPU"` 和 `$env:LOOPWRIGHT_THREADS="12"`。默认 `AUTO` 尝试 OptiX，不可用时使用 CPU。硬件切换和去噪可能产生细小差异，比较时尽量保持环境相同。

## 跨雕刻版本保留最佳结果

模板无法解决的发型、眼睑、服装或其他结构交给建模角色修。先保留当前版，从同一套原始证据出发，在新目录重测。不能只比较最后一次试渲。

```sh
rt refine sculpt-A.blend --spec face.json --output runs/headA
rt refine sculpt-B.blend --spec face.json --output runs/headB
rt retain --runs runs/headA runs/headB
```

`retain` 只读取已有测量。先给当前保留版，再按顺序给新版本。它重算各目录的历史判断，核对源文件、照片、原始点位、标定、约束、检测器与候选文件。条件有变会拒绝比较。改变相机后必须将旧版和新版一并重测。须安装人脸检测器时，沿用上文的 `--detector` 或本地配置执行两次 `refine`。

输出的 `model` 和 `sha256` 是所测区域的推荐结果。跨版与单次运行共用拟合排序，差异小于最小有效变化时保留在先的版本。复核图只报告结果，不选版本。若更好的头部和更好的服装在不同版本，合并后重新测量，不能套用此前任何一个分数。`retain` 返回 0 表示完成比较，不表示外观通过。最终文件仍须经网格回读、三视图和原照复核。

## 遮挡引发的误差

同一分区在不同方向的测量发生冲突，先看照片与同角度图。有衣领、发片或护具遮挡时，复用已测的保留版，在单独的 Blender 进程临时隐藏这些网格。以下对象名是示例，按实际场景替换。

```sh
rt occlusion --run runs/headB --hide Collar Hood --output runs/checkVisibility
```

限 `face` 模式。沿用原始相机、原照片点位、采样参数和检测器。禁止隐藏参与拟合的对象，不写回原文件，也不修改历史。`report.json` 的 `views` 下按视图和分区列出 `full_mm`、`hidden_mm`、`delta_mm`。`features` 把眉眼鼻嘴、细分轮廓与点对向量同样拆开比较。缺测时对应差值保留为空。负值表示隐藏后误差变小，可能来自遮挡、投影、光影或检测波动。把两张图一起看，检查姿势和材质再决定修哪个部位。0 表示诊断完整，3 表示部分视图未测得。始终以正式服装和完整场景复测，不把临时隐藏的结果用于排名或验收。

## 五官、整头和实模正交

用户要求“像本人”“整头还原”或“尽量接近 1:1”时，先确定主表情。主表情图属于拟合组。正面约束两侧眉眼、鼻翼宽度、口角和发际线，侧面约束眼球包覆、鼻尖、唇部突出量、下颌及头颈交界。后脑和耳后用能看到的角度判断。原图无法证实的区域要标记推断。不要把同一剧照的不同裁切分作拟合与复核。

**新增照片**要先验内容、重复帧和版本，登记原文件摘要。若用新图修形，添加新的校准相机，重开一组拟合，对照旧版时将旧版也放在这组原图和相机下测。之前的复核图继续单独保留。不要将张口与闭口的误差混成一个好看的比例。主表情、其他表情和各自未通过的区域分列。追加角度不能重写此前的分数。

**一条命令复核**。先有 `refine` 的人脸运行目录。以下假定已标定模型朝 −Y、头顶为 +Z，`Head Eyes Lids Ears Hair Beard` 需要替换成该 BLEND 中的实际网格名。列齐所有面部件和发型。分体颈部按构图决定是否加入，整头须为全身的真子集。输出目录使用新路径。

```sh
rt portrait --run runs/face --include Head Eyes Lids Ears Hair Beard --size 1280 --body-size 1920 --samples 24 --output runs/portrait
```

程序读取本轮保留的 BLEND，重新验证摘要，以材质和灯光实渲 `Head` 和 `Body`，各自使用同中心、同屏幕比例的正、侧、背三个正交机位。头部与全身的取景范围不同。每组都检查正交投影、相机轴、分辨率、比例、地平线、垂直范围和裁切。默认 `--side-view left` 从世界 −X 看向 +X，见人物自身右侧。`--side-view right` 看人物左侧。输出为原始透明 PNG 和相对路径报告。

**原照精度与表情**。从 `views.*.all_landmarks` 看原照像素均差、1 毫米内点数和外眼角间距归一化误差。对照 `landmarks_by_role` 的分组和缺测项。跨机位检查时，另用 [photo 和 expression](photo.md) 量固定原图区域、头发和耳廓外缘，按需把同拓扑的第二个表情做成独立滑块。颜色与几何单独报告。颜色拟合副本只用于对应镜头，留出图的退步必须保留。

**虹膜位置复核**可在上述命令末尾加 `--iris`。程序用该次拟合的本地检测器、原始裁切和同相机的保留版渲染复查 478 个点。前 468 点必须与历史测量在 0.01 像素内一致，否则中止，避免混用不同版本。自动拟合不把后 10 个虹膜点拉进头部骨相。

- `iris.views` 逐侧记录虹膜中心相对原照的偏差 `center_delta_mm`，以及减去内外眼角中点运动后的 `relative_delta_mm`。向画面右、下为正。`apparent_diameter_delta_mm` 只比较可见投影直径。原图虹膜直径仅几像素或边缘被眼睑遮住时，要回看原图。
- 缺测单列在 `iris.unmeasured_views`。相对偏差的模或直径差绝对值大于 `region_mm` 时，列入 `iris.over_threshold_views`。要求此检查时，任一缺测或超限都返回 3，不参与拟合择优。投影点无法确定真实三维注视方向。跨照片视线不同时，保持头部身份，用独立眼球控制或单独版本修视线。

**已有同版实渲**时可直接复查，不再重渲。`MODEL.blend` 必须与 `refine` 选中的文件逐字节相同。`inspect-ortho` 也可单独用于原创或编辑成品。固定取景时同时给 `--span-m` 和 `--center-m X Y Z`，换角度后仍须保证无截断。

```sh
rt inspect-ortho MODEL.blend --include Head Eyes Lids Ears Hair Beard --portable --output runs/head
rt inspect-ortho MODEL.blend --portable --output runs/body
rt portrait --run runs/face --head runs/head --body runs/body --output runs/check
```

- `report.json` 中 `original_scores` 延用拟合与复核的原门槛。`views` 记录各相机的眉眼、眼角、鼻梁、鼻尖、鼻翼、上下唇、嘴角、颊、下颌和下巴。左右以人物自身为准。查看均值、第 90 百分位、最大偏差与 `lengths`。长度差为模型投影减原图投影，单位为标定后的模型毫米。`vector_errors_mm` 则是两点之间的投影向量之差的模，`over_vectors` 列出超限点对。
- `over_threshold_views` 列出任一原始或细分区域、点对向量超限，或原始分组均差 (`over_mean`)、五官均差 (`over_features`)、独立 468 点整体均差 (`over_all_landmarks`) 超限的图。这三种均差分别与 `mean_mm` 比较。`unmeasured_views` 和 `missing_check` 单列缺测和无有效复核。命令返回 3 表示存在这些缺口，报告仍会保留。返回 0 仅表示这些检查未报警。投影吻合不能证明真实三维表面相同，`accepted` 不会自动改为真。
- 对照完整着装、无遮挡整头、左右侧面及固定原照角度。额发、发顶、耳廓、胡须与后脑要用原始轮廓或人工读点另验。观察皮肤和眼球在中性光、斜光下的体积，不用改变灯光、镜头或裁切来获取更低误差。静态网格、动作布线、绑定与引擎实测分开报告。
- 未过时按实际症状选择修形。先修跨角度都支持的体积，再修眼睑、唇缝、耳轮等细部。换方法后重跑原图、原相机和原门槛。若有互相矛盾的表情、被遮挡部位或浮动的轮廓点，保留冲突及受影响的复核结果。

## 复核四边面和三角面的实际表面

```sh
rt inspect-surfaces MODEL.blend --output runs/surfaces
rt inspect-surfaces MODEL.blend --include Hair Beard --output runs/groom
```

默认检查当前视图层的全部网格。读取当前帧应用修改器和形态键后的 Blender 实际三角划分。`report.json` 记录文件哈希、原始与求值面数、三角数、连通壳数、逐对象问题和面号。面号和点号从 0 开始，指向求值后的网格。按对象修正后保存新版本，复验同一范围。

- `issues_found` 表示确认有同壳非邻面相交或零面积三角形。每对面只计一次，另记三角对数。
- `needs_review` 仅有待复核项，含切触、共面重叠、极小三角形和两个子三角形法线夹角超过 90° 的四边面。两种报警都返回 3。
- `no_findings` 返回 0。此检查跳过共顶点的面、不同连通壳和不同对象。它不能替代闭壳、法线、UV、服装穿帮或导出格式检查。切换发型、改姿态或导出时重新划分四边面后，按新状态复核。
