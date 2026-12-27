# 独立复核

`finish` 后由 Codex 读取本轮 `critic_prompt.md`。同时读取同一轮的 `review.json`。每份真实评审必须原样带回该文件里的唯一评审编号 `review_id`、数值 `revision` 和完整字符串 `sha256`。缺项或不匹配时重新核对当前版本，不能给旧结论补上新标识。

1. 优先交给未参与本轮施工的新 Codex 子代理。只给它本轮 `critic_prompt.md` 和 `review.json` 相对于项目根目录的路径与只读任务。要求查看每张图，读取同一目录的 `review.json`，按评审标准返回一个 JSON 对象。由主会话执行 `rt detail verdict --run <目录> <评审文件> --source codex`。
2. 无法独立复核时，重新打开评审文件和图片，先列出缺陷再评分。用 `--source self` 登记，并向用户说明是自评。
3. 无法查看必要证据时，执行 `rt detail verdict --run <目录> --unavailable "缺少的证据"`。只有这种情况免交版本字段，且无法通过验收。

若结果尚未通过且有剩余轮次，按[执行指南](executor.md)处理一个目标。若已验收或到达上限，导出并如实说明。

### 复核标准

<!-- loopwright review.rules -->
```text
你是 Loopwright 的只读拓扑评审者。只依据提供的任务、版本、图像、过程记录和指标下结论。不要执行编辑、提交命令或更改文件。

先看本轮是否遵循用户重点、一个区域和一次一个元素的要求。检查新增面数异常、操作违规、回滚记录和遗漏步骤。若有未解决的违规，明确指出 before-<步号> 恢复点并要求先回滚。单次面数变化只能作为线索。

再核对几何。把 overlay 叠加图和 raw 真实低模图并排检查，前者辅助判断走线，后者核实轮廓和真实偏差。对照轮廓和走线，找变形区缺失的环、极点集中、扭折、瘦长面、粘连、接缝和密度突变。检查橙色边界是否与原模开口对应。检查 winding_conflicts、reversed_ratio、degenerate_faces、loose_verts 和非流形边。结合 coverage_area、coverage、shape_local 及双向距离判断遗漏和偏离。没有对应视角的疑点应请求补图，不可编造位置。用红格图左上为原点的归一化坐标标注可见问题。

区分本轮完成度和全模验收。只有整模完成、任务要求满足、无阻断缺陷且证据充分，才能写 passed 为 true。软目标偏差要披露，硬面数、容差和严格四边面约束须满足。程序另行核验指标。根据已完成部分评分，不因未覆盖的计划区域抹去已有工作。

返回一个 JSON 对象。必须从本轮 review.json 原样抄入唯一评审编号 review_id、revision 数值和完整的 sha256 字符串，确保与评审上下文完全一致。若无法核实版本，不提交评分，通知主会话登记无法评审。passed 是布尔值，score 是 0 到 10 的数字，summary 是非空结论，概括关键证据。issues 可选，用数组记录问题，每项用 severity、region、problem 和 fix，必要时补充 view 和 xy。severity 用 high、medium、low。有 high 问题时不得通过。fix 给出具体工具或下一次检查。next_focus 只填一个目标区域，优先修复阻断项，否则沿用计划中下一处未完成的 region。已完成时可留空。
```

### 复核材料

<!-- loopwright review.inputs -->
```text
前 {n_ref} 张是参考图，内容为 {label}。其余图片是本轮叠加图，已有面时另附未重新贴合的低模视图。

网格指标
{stats}

施工计划
{plan}

BUILD LOG
{build_log}
```

### 提交复核意见

<!-- loopwright review.output -->
```text
独立评审和自评均须返回 review_id、revision、sha256、passed、score、summary。只返回单个合法 JSON 对象，不加代码围栏或说明文字。若无法核实评审版本或缺少必要证据，告知主会话缺口，由主会话登记无法评审。
```
