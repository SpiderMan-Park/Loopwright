# 逐区手工布线模式
先明确用户需要保留的轮廓、变形位置、原生开口和预算。Codex 负责规划、建模与复核，Blender 在本机执行几何操作。一个输入任务使用一个独立运行目录。

## 开工前

在项目根目录执行。下文 `rt` 是启动脚本的简写。PowerShell 使用 `python -B -X utf8 ".\.agents\skills\loopwright\scripts\rt.py"`，macOS 和 Linux 使用 `python3 -B ./.agents/skills/loopwright/scripts/rt.py`。

先运行 `rt doctor` 检查环境，必要时按 [本地配置示例](../.env.example) 设置 `BLENDER_BIN`。用 `rt detail tools` 查看实际工具参数。建模过程使用 CLI 管理的 Blender 进程，保留原始输入。

| 用户说法 | 启动参数 |
|---|---|
| 大约 1500 个四边面 | `--faces 1500` |
| 1500 个四边面，上下浮动 10% | `--faces 1500 --face-tolerance 10` |
| 总面数最多 1500 | `--faces 1500 --face-limit 1500` |
| 全部必须是四边面 | 追加 `--strict-quads` |
| 先做嘴，嘴角要方便变形 | `--focus "先做嘴，嘴角保留连续环线"` |

启动逐区布线必须指定四边面目标。根据已确认的预算和变形需求制定计划，不能从目标数推断用户允许减面。若约束互相矛盾，说明冲突并确认取舍。

## 施工流程

1. **启动**　`rt detail start <高模> --faces N --run <新目录>`，按任务添加参数。`--ui` 显示 Blender，`--resume <已有低模>` 用于从已有成果开始新任务。
2. **规划**　按[规划指南](../roles/planner.md)运行 `rt detail plan-render --run <目录>`。查看每个视角，首区遵循用户重点。用 `rt detail plan-set` 提交有序计划，或用 `rt detail plan-reuse` 复用兼容计划。
3. **建模**　按[执行指南](../roles/executor.md)操作。每轮只处理一个区域，每条编辑命令只放一个元素。查看返回结果和图片后再决定下一步。坐标遵循[读图约定](../roles/common.md)。用 `finish` 提交本轮小结。
4. **复核**　按[复核指南](../roles/critic.md)优先委托新的 Codex 子代理，核对叠加图、真实低模图、过程记录和指标。独立复核和自评都须原样返回当轮 `review.json` 的唯一评审编号 `review_id`、数值 `revision` 与完整 `sha256`，自评必须明确登记。需要继续时按复核指定的一个区域返工或推进。
5. **导出**　完成验收、轮次耗尽或提前结束时运行 `rt detail export --run <目录>`。核对 `result.json` 和其中 `output` 指向的 OBJ。即使导出成功，也要按真实验收状态汇报。

## 不可跨越的边界

- 只用登记的建模工具逐步构造低模，禁止自动重网格、减面代替手工布线、铺大片网格或修改高模。
- 用 `checkpoint` 保存风险操作前的版本。违规编辑须先按提示回滚，不能通过换轮掩盖。
- 只提交真实复核。评审通过和程序验收同时成立时，才能称为已验收。
- 始终通过 CLI 管理状态、计划和版本。旧评审不得套用到新版本。只有 `rt detail verdict --unavailable` 无须回传版本字段，该轮无法通过。

## 中断与交付

先用 `rt detail status --run <目录>` 确认阶段。建模阶段用 `rt detail brief` 找回任务。若进程断开或自动保存失败，停止编辑，按提示用 `rt detail revive` 恢复最近成功保存的版本。核实恢复内容后再继续。

每轮简报区域、覆盖率和待处理问题。交付时列出文件路径、实际四边面数与总面数、预算偏差、复核来源、验收结果和未解决问题。附上最后一轮关键视图。部分成果要说明还缺什么。命令、阈值及常见故障参见 [CLI 手册](cli.md)。
