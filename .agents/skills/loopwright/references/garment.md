<!-- SPDX-License-Identifier: MIT -->

# 衣装与装备适配

`garment` 修正已对齐衣装与人体之间的间距，保留分件、面连接、UV 和面材质索引。有带权重的参考人体时，会重建衣装的变形权重并绑定参考骨架。

## 先核对输入

- 确认衣装和人体的单位、朝向与静止姿势一致。用 `--object` 选衣装，`--target-object` 选人体，可重复。源和参考同文件时，必须显式选择互不重叠的两组对象。
- 选用同一套骨架和已有变形权重的人体。只需躯干时排除头发、眼球和其他衣装。若人体已有生效的拟合形态键，先在副本中烘焙当前体形，保留静置网格、骨架与权重。
- 先在副本中处理衣装共享网格、衣装形态键、多重骨骼修改器和可见的非骨骼修改器。检查零缩放、相邻面朝向和开口。
- 胸章、金属扣或护甲片列入 `rigid_parts`。这些分件只做整体平移，蒙皮时绑定到累计参考权重最高的一根骨骼。跨关节硬件应拆成独立分件。

## 背心示例

在项目根目录将以下内容存为 `vest.json`。示例的背心分为前后两片与胸章，下摆有意嵌入人体。

```json
{
  "rigid_parts": ["Badge"],
  "pose_bones": ["Spine", "Pelvis"],
  "pose_degrees": 15
}
```

生成器需要新目录。以下命令要求每个顶点最多四根骨骼，并额外交付 GLB 和 FBX。

```sh
python examples/prepare.py runs/outfit
python .agents/skills/loopwright/scripts/rt.py edit runs/outfit/vest.blend --mode garment --target runs/outfit/body.blend --target-object Torso --options "@vest.json" --require-uv --require-rig --max-influences 4 --formats glb,fbx --output runs/vest
```

## 拟合参数

长度使用导入后的世界坐标单位。D 为所选人体网格世界包围盒的对角线长度。各次尝试都从原衣装开始，逐步增加预留间距。

| 参数 | 默认值 | 含义 |
|---|---|---|
| `clearance` | 0.002 × D | 人体到衣装内侧的最小间距 |
| `thickness` | 0 | 在最小间距上再预留一半厚度，不创建内外层。已有实体厚度时通常保留 0 |
| `fit_distance` | 0.09 × D | 只收紧限定范围内的衣装。整个分件都过远时会拒绝处理 |
| `fit_strength` | 0.25 | 取 0 到 1。设为 0 保留宽松轮廓，仍修正穿模 |
| `max_shift` | 0.08 × D | 限制顶点总位移 |
| `seam_tolerance` | 0.0005 × D | 跨软衣分件匹配互为最近点的边界。刻意留缝时减小，0 关闭 |
| `shell_radius` | 0.005 × D 与 1.5 倍厚度中的较大值 | 同件内朝向相反的近邻层共享位移，0 关闭 |
| `iterations` | 首次 7 次，自动增至最多 11 次 | 单次接触修正次数，可指定 1 至 30 |
| `rigid_parts` | 空列表 | 刚性分件的精确对象名 |
| `pose_bones` | 最多两根有实际权重的骨骼 | 可指定最多六根，指定后要求可验证的蒙皮 |
| `pose_degrees` | 15 | 各骨骼分别绕局部 X 轴正负试动，取 1 至 90 度 |
| `require_rig` | false | 设为 true 或传入 `--require-rig` 时，缺少绑定判定失败 |

## 验收

1. 查看 `worn_*.png` 和 `metrics.before`、`metrics.after`。比较 `triangle_hits`、`penetrating_samples`、`clearance_misses` 和 `min_gap`。采样覆盖顶点、边中点和三角形重心，容差为 0.00001 × D。人体未闭合时依赖局部外法线，需检查开口附近。
2. `seam_pairs`、`seam_after` 和 `shell_drift` 只反映实际配对的边界和双层点。零配对仍需目检接缝。适配不焊接边界、不补布料，也不模拟布料自碰撞。
3. 软衣权重按人体最近三角形做重心插值，保留最多四根变形骨并归一化。核对 `bound`、`max_influences` 和 `rigid_bindings`。缺少权重、无有效试动、试动穿模、接缝分离或刚件边长变化超过 0.1% 均会报错。
4. `pose_status` 为 `untested` 时，姿态尚未验证。无骨架且未要求绑定时只能作静态判断。即使 `verified_poses` 达标，完整动作、极限姿势和装备间碰撞也要另测。
