# 自动任务与交付检查

在项目根目录执行。下文 `rt` 代表 `python -B -X utf8 .agents/skills/loopwright/scripts/rt.py`。原创与三视图建形见[技能说明](../SKILL.md)。已有模型从 `edit` 开始，支持 BLEND、OBJ、FBX、GLB、glTF、PLY 和 STL。

```sh
python .agents/skills/loopwright/scripts/rt.py doctor --json
python .agents/skills/loopwright/scripts/rt.py edit examples/sphere_high.obj --mode audit --max-triangles 5120 --output runs/check
python .agents/skills/loopwright/scripts/rt.py edit examples/sphere_high.obj --prompt "三角面，减到 2000 面" --formats obj --output runs/tri
python .agents/skills/loopwright/scripts/rt.py progress --run runs/tri
```

## 工作流程

`create`、`reference` 和 `edit` 分别处理设定、视图和已有网格。它们共用预算校验、候选管理、渲染、复核与导出。自动任务由独立 Blender 进程执行。需要逐区控制走线时，可在[交互工作区](cli.md#编辑工作区)从原始网格或已保存的低模继续操作。

保留原生开口的四边面减面会先检查网格能否按连通关系还原细分前的面片。通过后按整条边带调节面数，再检查壳体数量、开口、形状误差和法向。目标面数、硬上限和允许减面分别生效。

## 按需求选择模式

| `edit` 模式 | 用途 | 关键输入 |
|---|---|---|
| `mesh`（默认） | 保持拓扑、转换面型或按允许的预算减面 | 见下表与[四边面重建](autoretopo.md) |
| `audit` | 只检查网格、预算与属性，输出报告和视图 | 不传 `--formats`。用 `--face-limit` 或 `--max-triangles` 查上限 |
| [`native`](nativefit.md) | 保留拓扑，按三维参考修形 | `--target` 指向参考模型 |
| [`garment`](garment.md) | 对齐好的衣装贴合人体、转移权重 | `--target` 指向参考人体 |

`--object NAME` 和 `--target-object NAME` 可重复，使用导入后的对象名。先查 `before.objects`。源和参考在同一文件时，两组对象都要指定且互不重叠。专项设置用 `--options "@fit.json"` 读取 UTF-8 JSON 对象。`--focus` 记录视觉复核重点。

单件任务加 `--plan` 可先验证参数并预览步骤，不写模型。`edit` 的 `mesh` 模式支持指定分件后用 `--color "#326579"` 替换材质、用 `--scale X Y Z` 围绕局部包围盒中心缩放，或用 `--offset X Y Z` 按局部坐标平移。

## 网格面型、面数和减面

`--prompt` 只接收短网格指令。造型、尺寸、材质等要求单独处理。短句超出支持范围时改传结构化参数。

| 参数 | 含义 |
|---|---|
| `--topology keep` | 默认保留混合面。面数仅用于检查 |
| `--topology triangles` | 全三角面。默认只拆面，保留顶点 |
| `--topology quads` | 全四边面。默认仅合并兼容三角面，不能全部配对时保留草稿 |
| `--faces N` | 选中分件的总多边形目标。默认精确匹配，不自动加面 |
| `--face-tolerance P` | 允许目标上下浮动 P%，取 0 至 100。短句中的“约”默认 ±5% |
| `--face-limit N`、`--max-triangles N` | 多边形总数硬上限、三角化后总数硬上限 |
| `--no-reduce` | 默认禁止减面。两个三角面可合成一个四边面，顶点数与三角化后数量保持不变 |
| `--reduce` | 仅在明确允许时使用。需指定三角面或四边面及预算，按需折叠三角面或重建四边面 |

需要改动网格时，遇到绑定、顶点组、形态键、修改器、共享或不可编辑网格会中止该项。保点转换仍需复核对角线、UV 接缝和着色。四边面重建可能丢失 UV、面材质分配和顶点色，逐件核对 `metrics.parts[].lost_attributes`。

在 `result.json` 中对照 `mesh_policy` 的授权与实际减面结果。`before` 和 `after` 是基础网格，`evaluated` 是修改器生效后的网格。处理后的基础网格与求值网格都要符合限制。`tri_faces` 是实际三角面数，`triangles` 是所有面三角化后的总数。

## 资产约束与格式

- `--max-materials` 合计材质槽，重复槽分别计数。`--max-influences` 限制单顶点变形骨骼数，无骨架时计非零顶点组。
- `--require-uv` 检查每件是否有 UV 层，布局与贴图需另查。`--require-rig` 要求每件都有骨架且无未加权顶点。`--strict-quads` 要求全部为四边面。
- `--profile examples/rigged.profile.json` 可统一设定硬约束。字段用下划线，数值上限取较小者，必查项任一方要求即启用。
- `--views` 用逗号分隔 `front,left,three_quarter,back,right,top,bottom` 中所需视角。视角应覆盖用户重点、开口和遮挡区。
- 创建或编辑模型默认只输出 BLEND 主文件，程序回读主文件并校验几何与属性摘要。`--formats obj,glb,fbx` 追加交换文件。OBJ 为静态网格且不带材质。GLB 会三角化，GLB 和 FBX 均不导出动画片段。严格点序或四边面要求以主文件为准，交换结果需另行重导检查。

## 批处理与恢复

`rt batch examples/jobs.json --output runs/jobs` 逐项执行已有资产清单，也可用目录递归扫描。清单内路径相对清单文件，命令行路径相对当前目录。分件用 `objects` 和 `target_objects` 数组，`formats` 用数组，`options` 用对象。同场景的不同精度模型按对象分别检查。

```json
[
  {"input":"prop.blend","mode":"audit","objects":["Prop_LOD0"],"max_triangles":20000},
  {"input":"prop.blend","mode":"audit","objects":["Prop_LOD1"],"max_triangles":5000}
]
```

清单条目覆盖命令默认值。显式只读检查、保留拓扑和禁止减面的约束不能被条目放宽。冲突项失败后继续其余任务。`queue.json` 记录子任务目录，`rt progress --run runs/jobs` 核对各项进度。

- 用 `--output DIR` 指定同一目录可续跑匹配的任务。省略时每次创建新目录。改动源文件、参考、参数、工具版本或外链资源后使用新目录。glTF 和 GLB 的本地外部图像和缓冲区参与校验，远程或缺失资源会被拒绝。
- `reference` 默认按三张图各自的 `--min-iou 0.995` 和 `--max-outline-error 0.002` 持续校正。`--attempts N` 限定当前批次，正整数，不设固定总轮数。`create` 与 `edit` 的自动尝试默认 3 次，单纯检查只跑一次。`--timeout` 每进程默认 900 秒，`--retries` 默认每轮异常重启一次。`--retry` 可为已结束的任务追加尝试，保留此前候选。
- `--detach` 返回进程号和日志路径。用 `progress` 跟踪至结束，异常时查 `state.json` 与各候选的 `blender.log`。

## 读报告与复核

`result.json` 的 `output` 指向选中的主文件或检查报告，`artifacts` 列出模型，`views` 和 `evidence` 列出证据。先核对 `failures`、`notes`、`errors` 及各模式的 `metrics`，再逐张检查原始与输出视图。`score` 只用于同任务候选排序。

| 状态 | 结论 |
|---|---|
| `verified` | 已通过程序检查，尚无视觉通过记录 |
| `accepted` | 本候选的程序检查和已登记复核均通过 |
| `draft` | 有未通过的检查或复核 |
| `failed` | 无有效候选，查错误与日志 |

使用 `rt judge --run DIR REVIEW.json` 登记本次真实复核，或用 `-` 从标准输入读取。批处理传单项运行目录。从当前报告原样取 `review_id` 与 `sha256`，填写布尔值 `passed`、0 至 10 的数值 `score` 和非空 `summary`。可附 `issues` 数组。存在高等级问题或程序检查失败时不得通过。登记后核对返回的候选编号，切换候选须重新看图。证据不足时保留未验状态。

`reference` 必须逐图达标才能脱离 `draft`。同一候选的 `convergence.technical_passed` 仍可为真，表示网格检查已过。`batch_budget` 用 `--retry` 续跑，`stalled` 按 `local_review` 换方法做局部返修。审查通过还须提供 `"independent": true` 和 `"original_evidence"`。直接三视图传三份原图的文件名或摘要。用 `--ortho` 时传实际核对的原始文件名、SHA256 或可唯一对应的编号（如 `"#01"`）。禁止只核对合成图。更多见[持续拟合](refinement.md)。

同步任务退出码 0 表示程序检查通过，1 表示执行失败，2 表示参数错误，3 表示草稿。批处理的失败优先于草稿。`progress` 和 `judge` 的退出码只表示命令是否成功，验收看 JSON。
