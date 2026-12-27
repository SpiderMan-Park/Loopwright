# 逐区手工布线命令手册

在项目根目录执行。`rt` 代表 `python3 -B ./.agents/skills/loopwright/scripts/rt.py` 或 Windows 的 `python -B -X utf8 .\.agents\skills\loopwright\scripts\rt.py`。`rt doctor` 和 `rt detail tools` 不依赖运行目录。其余命令都提供 `--run <目录>`。同一目录的操作按顺序执行。运行目录保留本机连接凭证，交付时仅分享需要的模型、图片和报告。

## Windows PowerShell

```powershell
$OutputEncoding = [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$rt = ".\.agents\skills\loopwright\scripts\rt.py"
$run = ".\runs\head"
python -B -X utf8 "$rt" doctor --json
python -B -X utf8 "$rt" detail tools --json
```

若检查没有找到 Blender，设置 `$env:BLENDER_BIN` 指向可执行文件，或在技能目录内的 `.env` 中配置。运行前替换下列示例中的模型路径。

```powershell
python -B -X utf8 "$rt" detail start ".\models\head.obj" --run "$run" --faces 1500 --focus "先做口周"
python -B -X utf8 "$rt" detail plan-render --run "$run"
```

建模阶段通过标准输入传 JSON，保留 PowerShell 中的双引号。

```powershell
'{"views":["front","back"],"display":"raw"}' | python -B -X utf8 "$rt" detail tool --run "$run" render -
```

## 命令与阶段

| 阶段 | 命令 | 作用 |
|---|---|---|
| 检查 | `rt doctor [--json]`、`rt detail tools [--json]` | 检查本机环境，列出工具签名 |
| 新任务 | `rt detail start MESH --faces N` | 导入高模，创建空低模。`--resume OBJ` 从已有低模起步，`--ui` 显示窗口 |
| 规划 | `rt detail plan-render` | 渲染各视角，生成 `plan/planner_prompt.md`。重新渲染后需重新登记参考图 |
| 规划 | `rt detail plan-overlay --view V IMAGE` | 登记对应视角的 PNG、JPEG 或 WebP。用 `--remove` 替代图片路径取消登记 |
| 规划 | `rt detail plan-set FILE` | 校验并提交计划。`symmetry` 取 `x` 或 `none`。`build_steps` 是非空数组，每项含从 1 递增的 `step`、具体 `region` 和编辑动作 `move` |
| 规划 | `rt detail plan-reuse DIR` | 传入早先任务的 `plan/` 目录。检查模型、用户重点、视角、分辨率、预算和文件完整性 |
| 建模 | `rt detail brief`、`rt detail tool NAME [JSON]` | 查看本轮任务，执行一个动作。`rt detail tool` 可用 `--json` 返回结构化结果，或以 `-` 从标准输入读取参数 |
| 建模 | `rt detail tool finish` | 参数为含非空 `summary` 的对象。保存本轮，生成指标、叠加图和评审文件。已有面时另附至少一张原始低模视图 |
| 复核 | `rt detail verdict FILE [--source codex]` | 登记独立 Codex 复核。自评改用 `--source self`。无可用复核时用 `rt detail verdict --unavailable "原因"` |
| 导出 | `rt detail export` | 写入模型和 `result.json`。通常导出为 `retopo.obj`。提前结束也要写明未通过的原因 |
| 恢复 | `rt detail status [--json]`、`rt detail revive`、`rt detail stop` | 查看阶段、从已保存版本重启或关闭本任务的 Blender |

`rt detail start` 支持 `--views front,left,three_quarter` 等逗号分隔视角、`--rounds`（默认 25）、`--steps`（每轮调用预算，0 使用 500 步保护上限）和 `--focus`。完整参数以 `rt detail <命令> --help` 为准。

## 23 个工具

| 用途 | 工具 |
|---|---|
| 检查整体与局部 | `get_stats`、`shape_check`、`bounds` |
| 观察与定位 | `render`、`pick_points` |
| 检查边链 | `chains`、`chain_points` |
| 建立主线 | `add_contour`、`add_ring`、`add_loop`、`add_strip` |
| 生长与连接 | `extrude_chain`、`bridge_chains`、`fill_chain`、`add_quad` |
| 清理与修形 | `merge_by_distance`、`move_vertex`、`delete_region`、`relax`、`symmetrize` |
| 版本与轮次 | `checkpoint`、`rollback`、`finish` |

`render` 的 `display` 取 `overlay` 或 `raw`。对照两者检查贴合后不易察觉的真实轮廓问题。`shape_check` 与 `add_ring` 可用 `center`，也可用 `view` 加一个 `xy` 坐标，例如 `[0.5, 0.5]`。`pick_points`、`add_loop`、`add_strip` 的图像输入使用点列表。开放路径至少给两个点，闭环至少给三个不同点。`relax` 的 `factor` 大于 0 且不超过 1，局部修形时同时给 `center` 和 `radius`。

## 预算与验收

`rt detail start` 必须用 `--faces N` 指定正整数四边面目标。未给容差时按目标规划密度。`--face-tolerance P` 要求实际四边面数在目标的 ±P% 内，P 取 0 至 100，0 要求完全相等。`--face-limit N` 限定全部面数。`--strict-quads` 要求所有面都是四边面。三种约束可组合，分别计算。

| 项目 | 验收条件 |
|---|---|
| 高模顶点和面积覆盖 | `coverage` 和 `coverage_area` 均 ≥ 0.97 |
| 拓扑 | 至少一个四边面，`quad_ratio` ≥ 0.97，`pole_ratio` ≤ 0.10，严格模式检查总面数等于四边面数 |
| 边界 | `open_chains` 不超过高模原有值，复核时还须确认开口位置和用途 |
| 结构 | `non_manifold_edges`、`wire_edges`、`winding_conflicts`、`degenerate_faces`、`loose_verts` 均为 0 |
| 形状 | 顶点覆盖达标后，`surface_dev_max_rel` ≤ 0.015，`shape_chamfer_rel` ≤ 0.005，`shape_hausdorff95_rel` ≤ 0.01，`shape_normal_consistency` ≥ 0.85 |
| 朝向 | 对闭合高模，顶点覆盖达标后 `reversed_ratio` ≤ 0.01 |

面数增长超过 `max(128, round(目标四边面数 × 0.04))` 的单次建模操作会触发过程检查，回滚和镜像除外。即使未触发，复核仍须确认一轮一区、一次一个元素的要求。

## 编辑工作区

`detail` 的每次运行独占一个 Blender 工作区。主机记录预算、步骤和已保存版本，工作区管理只读参考对象、可编辑网格和输出目录。图像拾点和正交渲染共用一套相机参数。投影、边界追踪、面片构建、局部修复和双向表面测量分别处理几何任务。

建模工具在世界坐标下编辑独立网格副本。验证通过后才替换当前对象的数据。恢复后如果某个操作失败，系统比较操作前后的实际几何，避免因 OBJ 重排线段而误判修改。导出仍以通过复核的原文件摘要为准。若无法证明失败操作没有改动网格，请先执行 `rt detail revive --run <目录>`。

## 版本、失败与复核

- `checkpoint` 使用唯一 `tag` 命名检查点，避开 `round` 和 `before-` 前缀。`round0`、`roundN` 和自定义标签可跨重启恢复。出现违规时使用程序提示的 `before-<步号>` 标签执行 `rollback`，确认恢复后的几何再继续。
- 自动保存失败会阻止后续编辑。`rt detail revive` 只能回到已持久化版本。不要依据失败前屏幕中的未保存内容继续。
- 导出时按摘要校验快照、本轮 OBJ、已导出模型和自动保存文件。最新版本损坏而只能导出旧版本时，已有的 `retopo.obj` 会保留，回退的草稿写入 `retopo.draft.obj`。以 `result.json` 中的 `output`、`exported_revision`、`status` 为准。此时仍在运行的 Blender 会保持打开，核实后再用 `rt detail stop` 结束。
- 提交前检查本轮 `critic_prompt.md`。独立评审和自评必须从同目录的 `review.json` 原样带回唯一评审编号 `review_id`、数值 `revision` 和完整字符串 `sha256`，缺项或不符将被拒绝。只有 `--unavailable` 免交这三项。评审对象还必须有布尔型 `passed`、0 至 10 的数值 `score`、非空 `summary`。可选 `issues` 为对象数组。`passed` 为真时不能含 `high` 级问题。未完成时在 `next_focus` 中给出一个具体区域。参见[复核指南](../roles/critic.md)。
- 工具的观察错误可能返回退出码 0，自动化时用 `rt detail tool --json` 检查 `ok`。收到错误时先读返回内容和 `rt detail status`，查明当前版本与阶段。切勿手改 `session.json`、覆盖已登记的图片或把上轮评审用于新网格。
