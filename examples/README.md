# Loopwright 示例与验证用例

[项目说明](../README.md) · [建模技能](../.agents/skills/loopwright/SKILL.md) · [逐区工具](../.agents/skills/loopwright/references/cli.md)

球体和灵长类头部由[示例生成器](make_fixtures.py)计算生成。球体沿纬圈分布 5,120 个三角面。头部用曲面网格构成颅面和两个独立的眼部曲面，共 24,576 个四边面、三个连通壳体和四个开口，用来检查减面后是否保留细小开口和独立部件。

执行 `python examples/make_fixtures.py runs/fixtures` 可在新目录重建这两份 OBJ。分享示例时请排除 `runs/` 和本地私有配置。

## 调整原创角色的五官

```sh
python .agents/skills/loopwright/scripts/rt.py create --brief "Short-haired traveler" --face-pins examples/face-pins.json --output runs/design-face
```

复制[正侧脸标记](face-pins.json)，按[点位说明](../.agents/skills/loopwright/references/character.md#可选的正侧脸标记点)换成设计稿上的实际坐标。样例使用 400 像素颅高。检查 `result.json` 的 `workflow.face_fit`、正面近景和侧面。数值用于建形，样例没有外部照片可供还原度验收。三视图入口也可使用同一参数。

## 用已有模型检查面型与预算

在项目根目录执行。第一个例子明确允许对练习套筒减面，目标是 192 个四边面。第二个只检查球体的三角面预算，保留原拓扑。

```sh
python .agents/skills/loopwright/scripts/rt.py edit examples/sleeve_high.obj --mode mesh --topology quads --reduce --faces 192 --face-tolerance 0 --formats obj --output runs/sleeve
python .agents/skills/loopwright/scripts/rt.py edit examples/sphere_high.obj --mode audit --max-triangles 5120 --output runs/check
```

核对 `runs/sleeve/result.json` 中的实际面数与 `artifacts`。将其中的 OBJ 路径交给本目录的 `exercise.py sleeve`，检查两端开口和偏心方向。球体检查应报告 5120 个三角面。程序检查与外观复核分别记录。

## 批量任务

第一份清单包含偏心套筒和球体重拓扑，以及灵长类头部的只读检查。第二份清单由生成器创建，包含独立的头部拟合与带骨架服装适配任务。生成器需要一个尚不存在的目标目录。

```sh
python .agents/skills/loopwright/scripts/rt.py batch examples/jobs.json --output runs/mixed
python examples/prepare.py runs/samples
python .agents/skills/loopwright/scripts/rt.py batch runs/samples/jobs.json --output runs/fitting
python .agents/skills/loopwright/scripts/rt.py progress --run runs/fitting
```

最后一条命令列出子任务路径。重新执行已完成的批次无需重复生成样本。

## 逐区手工布线

本组用例验证边界保留、闭合曲面拟合与局部布线规划。偏心套筒和球体提供固定输入、施工计划、分步命令及 OBJ 结构检查。灵长类头部用于检验自主规划能力。

| 输入模型 | 验证重点 | 预期结果 |
|---|---|---|
| [偏心套筒](sleeve_high.obj) | 保留原生开口和偏心轮廓 | 192 个四边面，216 个顶点。上下口各 24 个顶点，上口中心相对下口沿 +X 偏移 |
| [球体](sphere_high.obj) | 封闭两极并控制拟合误差 | 144 个四边面，146 个顶点，无开放边界 |
| [灵长类头部](primate_head_high.obj) | 分配眼周、口周和耳根的面数 | 目标约 1500 个四边面。复核环线连续性、形体偏差及原生开口 |

## 环境与执行条件

在项目根目录启动 PowerShell。下列初始化命令配置 UTF-8 输入输出，建立独立的运行路径，检查本机环境及套筒输入模型。重新执行同一用例前应生成新的 `$lab` 路径。

```powershell
$OutputEncoding = [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$rt = ".\.agents\skills\loopwright\scripts\rt.py"
$lab = Join-Path ".\runs" ("lesson-" + [guid]::NewGuid().ToString('N'))
python -B -X utf8 "$rt" doctor
python -X utf8 ".\examples\exercise.py" source ".\examples\sleeve_high.obj"

function Invoke-LoopwrightStep {
    param([string]$ToolName, [string]$Body = '{}')
    $outputText = $Body | python -B -X utf8 "$rt" detail tool --run "$run" $ToolName - --json
    if ($LASTEXITCODE -ne 0) { throw "请先检查本步错误和运行状态。" }
    $observation = $outputText | Out-String | ConvertFrom-Json
    if (-not $observation.ok) { throw $observation.error }
    $outputText
}
```

`Invoke-LoopwrightStep` 每次调用一个工具，同时检查进程退出码与返回对象的 `ok` 字段。逐条执行命令，核对每步返回值和渲染结果。出现错误时，先确认当前阶段和已保存版本，再决定是否重试。示例坐标仅适用于配套高模。其他模型应根据 `chains` 返回的 `ref` 定位边界。

## 用例一　偏心套筒

### 约束与计划

原始曲面的上下口均为设计边界。上口较窄，中心沿 +X 偏移。对筒壁执行左右镜像会破坏该偏移。采用[筒壁计划](sleeve.plan.json)，禁用镜像并保留两端开口。

`--face-tolerance 0` 要求四边面数量与目标值完全一致。`--face-limit 192` 将总面数限制在 192 以内。`--strict-quads` 要求每个面均为四边面。

```powershell
$run = Join-Path $lab 'sleeve'
python -B -X utf8 "$rt" detail start ".\examples\sleeve_high.obj" --run "$run" --faces 192 --face-tolerance 0 --face-limit 192 --strict-quads --focus "筒壁，保留两端开口和偏心"
python -B -X utf8 "$rt" detail plan-render --run "$run"
python -B -X utf8 "$rt" detail plan-set --run "$run" ".\examples\sleeve.plan.json"
```

### 截面与桥接

截面位于开口内侧，避免切平面与边界重合。每次桥接插入 3 圈中间环线，生成 4 行四边面。每行 24 面，两次桥接共生成 192 面。

```powershell
Invoke-LoopwrightStep add_contour '{"plane_co":[-0.22,0,-0.998],"plane_no":[0,0,1],"n":24}'
Invoke-LoopwrightStep add_contour '{"plane_co":[0,0,0],"plane_no":[0,0,1],"n":24}'
Invoke-LoopwrightStep chains
Invoke-LoopwrightStep bridge_chains '{"a":[0.73,0,-0.998],"b":[0.86,0,0],"cuts":3}'
Invoke-LoopwrightStep checkpoint '{"tag":"lower-wall"}'
Invoke-LoopwrightStep add_contour '{"plane_co":[0.22,0,0.998],"plane_no":[0,0,1],"n":24}'
Invoke-LoopwrightStep bridge_chains '{"a":[0.86,0,0],"b":[0.99,0,0.998],"cuts":3}'
Invoke-LoopwrightStep chains
Invoke-LoopwrightStep get_stats
Invoke-LoopwrightStep render '{"views":["front","top"],"display":"raw"}'
```

核验 `open_chains = 2`，且每条边界均为 24 个顶点的闭环。若上半段截面位置或桥接方向有误，执行 `Invoke-LoopwrightStep rollback '{"tag":"lower-wall"}'` 恢复下半段完成时的检查点。修正并复测后，按实际结果提交本轮摘要。

```powershell
Invoke-LoopwrightStep finish '{"summary":"完成筒壁的两次桥接，保留上下开口，请核查上口偏心与轮廓。"}'
```

### 每轮复核规程

每次 `finish` 后均执行本节规程。将当轮 `critic_prompt.md` 和 `review.json` 相对于项目根目录的路径交给未参与本轮建模的 Codex 子代理。评审者需逐张核对渲染图，检查操作记录、面数预算和几何指标，并返回单个 JSON 对象。主会话将原始评审结论保存为本轮目录下的 `response.json`。

| 字段 | 类型及校验要求 |
|---|---|
| `review_id` | 当前 `review.json` 中的唯一评审编号，原样返回 |
| `revision` | 当前网格版本号，保留原整数值 |
| `sha256` | 当前网格的完整校验值字符串，原样返回 |
| `passed` | 布尔值，表示整模是否通过评审 |
| `score` | 0 至 10 的数值 |
| `summary` | 非空字符串，概括评审结论及依据 |
| `issues` | 可选的问题对象数组。含 `high` 级问题时不得通过 |
| `next_focus` | 尚需施工时指定下一轮唯一目标区域 |

独立评审和自评均须提交前三项标识。任何一项缺失或不匹配，系统均拒绝该结论。网格版本变化后必须重新评审，禁止替换旧结论中的标识后再次提交。

以下命令适用于第一轮。后续轮次应使用对应的 `round02`、`round03` 等目录。

```powershell
python -B -X utf8 "$rt" detail verdict --run "$run" "$run\round01\response.json" --source codex
python -B -X utf8 "$rt" detail status --run "$run"
```

无法安排独立评审时，依据[复核指南](../.agents/skills/loopwright/roles/critic.md)执行自评，并使用 `--source self` 登记。无法核实版本或证据不足时，执行 `rt detail verdict --run "$run" --unavailable "具体原因"`。仅该模式免交版本标识，该轮不得通过验收。

### 导出与结构核验

复核要求返工时，先完成修复和复测。通过验收或提前终止任务后，导出网格并检查 OBJ 结构。结构检查只验证本用例规定的几何条件，最终验收状态以 `result.json` 中的 `accepted` 为准。

```powershell
python -B -X utf8 "$rt" detail export --run "$run"
python -X utf8 ".\examples\exercise.py" sleeve "$run\retopo.obj"
```

## 用例二　闭合球体

### 第一轮　构建球身

[球体计划](sphere.plan.json)依次构建球身、下极和上极。第一轮建立两条各含 16 个顶点的纬线环，在两环之间插入 6 圈，形成 7 行共 112 个四边面。

```powershell
$run = Join-Path $lab 'sphere'
python -B -X utf8 "$rt" detail start ".\examples\sphere_high.obj" --run "$run" --faces 144 --face-tolerance 0 --strict-quads
python -B -X utf8 "$rt" detail plan-render --run "$run"
python -B -X utf8 "$rt" detail plan-set --run "$run" ".\examples\sphere.plan.json"
Invoke-LoopwrightStep add_contour '{"plane_co":[0,0,-0.7],"plane_no":[0,0,1],"n":16}'
Invoke-LoopwrightStep add_contour '{"plane_co":[0,0,0.7],"plane_no":[0,0,1],"n":16}'
Invoke-LoopwrightStep bridge_chains '{"a":[0,0,-0.7],"b":[0,0,0.7],"cuts":6}'
Invoke-LoopwrightStep chains
Invoke-LoopwrightStep finish '{"summary":"球身已桥接，上下极仍需封口。"}'
```

### 第二轮　封闭下极

按第一轮复核规程登记结论。原始球体为闭合曲面，当前两条开放边界均属于未完成区域，整模尚不满足验收条件。`next_focus` 指定下极后，使用 4 × 4 四边面补片封闭 16 点边界，并在相同中心和半径下测量松弛前后的局部拟合误差。

```powershell
Invoke-LoopwrightStep fill_chain '{"chain":[0,0,-1]}'
Invoke-LoopwrightStep shape_check '{"center":[0,0,-1],"radius":0.9}'
Invoke-LoopwrightStep checkpoint '{"tag":"south-filled"}'
Invoke-LoopwrightStep relax '{"center":[0,0,-1],"radius":0.9,"iterations":4}'
Invoke-LoopwrightStep shape_check '{"center":[0,0,-1],"radius":0.9}'
Invoke-LoopwrightStep finish '{"summary":"下极已补片并局部松弛，上极仍开口。"}'
```

### 第三轮　封闭上极

完成第二轮复核，确认下极轮廓与环线满足要求。仅在 `next_focus` 指定上极后执行以下操作。

```powershell
Invoke-LoopwrightStep fill_chain '{"chain":[0,0,1]}'
Invoke-LoopwrightStep checkpoint '{"tag":"north-filled"}'
Invoke-LoopwrightStep get_stats
Invoke-LoopwrightStep relax '{"center":[0,0,1],"radius":0.9,"iterations":4}'
Invoke-LoopwrightStep get_stats
Invoke-LoopwrightStep render '{"views":["top","bottom"],"display":"raw"}'
Invoke-LoopwrightStep finish '{"summary":"上极已补片并局部松弛，请复查两极形状、朝向和全模面数。"}'
```

### 误差比较与导出

对比松弛前后两次 `get_stats` 返回的 `shape_chamfer_rel`、`shape_hausdorff95_rel` 和 `surface_dev_max_rel`，评估固定面数下的整体与局部拟合偏差。若松弛导致形状偏差扩大，在复核后的修复轮恢复 `north-filled` 检查点并调整松弛参数。完成最终复核后导出。

```powershell
python -B -X utf8 "$rt" detail export --run "$run"
python -X utf8 ".\examples\exercise.py" sphere "$run\retopo.obj"
```

## 用例三　灵长类头部自主规划

本用例不预设施工计划。使用独立运行目录，在项目根目录向 Codex 提交以下任务。

> 使用 `$loopwright` 对 `examples/primate_head_high.obj` 执行手工重拓扑，目标约 1500 个四边面。优先构建眼眶环线，保留口角变形所需的连续布线和原生开口。核查左右结构差异后确定镜像策略。逐轮复核当前网格，最终报告四边面数量、相对目标偏差、拟合误差最大的局部区域及需要人工确认的结构。

核查眼周、耳根与口周环线的顶点数是否满足桥接要求。对默认视角遮挡的高误差区域补充渲染。比较不同预算方案时，保持输入模型与评审标准一致，分别设置面数容差或总面数上限，记录局部密度和形状指标的变化。

## 复现偏心套筒输入

[exercise.py](exercise.py) 仅依赖 Python 标准库。`generate` 创建高模并核验 4704 个顶点、9216 个三角面及两个各含 96 个顶点的开口。若目标文件已存在，程序拒绝覆盖。`source`、`sphere` 和 `sleeve` 均执行只读检查，失败时返回非零退出码。

```powershell
python -X utf8 ".\examples\exercise.py" generate ".\examples\my-sleeve.obj"
```
