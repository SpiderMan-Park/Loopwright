<!-- SPDX-License-Identifier: MIT -->

# 保留拓扑的形体拟合

`native` 用一个已有源网格的点序、UV、权重与表情数据，向可对应的三维参考表面拟合。每次只修一个源网格，原形和拟合形可用形态键切换。

## 选择源网格和参考

下面的练习在项目根目录运行，`runs/heads` 需要是新目录。源头模与三维参考仅在局部轮廓上有差异。

```sh
python examples/prepare.py runs/heads
python .agents/skills/loopwright/scripts/rt.py edit runs/heads/Head.blend --mode native --target runs/heads/Reference.blend --object Head --target-object Reference --output runs/head-fit
```

多分件头模要保留眼球、口腔等邻近分件供接触保护。用 `--object` 指定待改皮肤，`--target-object` 只选对应参考表面。源和参考若在同一文件中，两者必须是独立网格数据。源网格需可编辑、单用户且处于对象模式。

使用静置姿态，关闭“仅显示当前形态键”。程序使用相对形态键的当前混合，在骨架、细分等修改器生效前求解。原本同位的拆分点须保持同位，它们共享位移且不会焊接。真实开口边界、异常连接和锁定区域保持固定。

## 局部保护与对齐

用 `--options "@fit.json"` 提供参数。下例适用于已在世界坐标中对齐的身体，假定源网格已有 `Cuff` 顶点组。

```json
{
  "region": "surface",
  "alignment": "world",
  "lock_groups": ["Cuff"],
  "max_shift": 0.025
}
```

| 选项 | 用法 |
|---|---|
| `source`、`target` | 在所选网格中精确指定对象名 |
| `region` | `auto` 根据头脸名称启用保护。`surface` 用于通用曲面，`face` 用于正立、独立的人头 |
| `alignment` | `world` 沿用世界坐标。`bounds` 对齐包围盒中心与最长轴尺度，要求朝向一致。`landmarks` 估计旋转、平移和统一缩放。`auto` 优先采用对应点，否则人脸辅助对齐，通用曲面沿用世界坐标 |
| `landmarks` | 3 至 128 对不共线的对应点。数组内每项如 `{"source":[0,0,1],"target":[0,1,2]}`，使用世界坐标并保持左右一致 |
| `lock_groups`、`lock_vertices` | 顶点组名数组或从 0 起算的顶点编号数组。正权重组员和同位拆分点一并锁定 |
| `max_shift` | 位移上限默认 0.04，取值大于 0 且不超过 0.08。人脸按头宽计，通用模式按最长轴跨度计 |
| `strength`、`iterations`、`passes` | 首步强度大于 0 且不超过 1。每步平滑 1 至 80 次，重建对应关系 1 至 6 次 |

人脸按 +Z 向上、朝向 −Y 处理。朝向或尺度差异明显时，先配准或给出对应点。眼睑、唇缝、耳颈的自动保护依赖比例和邻近分件，强风格化角色宜用 `surface` 并显式锁定重点。

## 复验

1. 确认 `metrics.preserved`。在主文件中将新增的 `Loopwright_NativeFit` 依次设为 0、0.5、1，对照原貌与变形。已对齐时不添加空键。重做请从原件开始。
2. `residual_before`、`residual_after` 乘以 `unit` 得到活动区的平均世界距离。`improvement` 是相对降幅，`before_p95`、`after_p95` 反映局部较大误差。
3. 核对 `boundary_shift`、`flipped_triangles` 和 `collapsed_triangles`。人脸另查法线过渡，`normal_jump_p95` 应 ≤ 0.08，`normal_jump_max` 应 ≤ 0.24。
4. 查看前额、眼鼻交界、嘴角、下颌和颈部接缝。出现折痕时先检查对应关系、遮挡、尺度与锁定范围。表情和动作极限需单独复验。
