# SPDX-License-Identifier: MIT
"""Loopwright 示例课。仅用 Python 标准库生成练习高模或只读核对导出的 OBJ。"""

from __future__ import annotations

import argparse
import math
from collections import Counter, defaultdict
from pathlib import Path


def sleeve(path: Path) -> None:
    """沿 Y 轴生成上窄下宽的偏心套筒。两端刻意留开，OBJ 的 +Y 对应 Blender +Z。"""
    sides, levels = 96, 48
    with path.open("x", encoding="utf-8", newline="\n") as out:
        out.write("# Loopwright exercise, Y up, both rims open\no OffsetSleeve\n")
        for row in range(levels + 1):
            h = 2 * row / levels - 1
            for col in range(sides):
                angle = math.tau * col / sides
                x = 0.22 * h + (0.86 - 0.09 * h) * math.cos(angle)
                depth = (0.76 - 0.06 * h) * math.sin(angle)
                out.write(f"v {x:.8f} {h:.8f} {-depth:.8f}\n")
        for row in range(levels):
            for col in range(sides):
                a = row * sides + col + 1
                b = row * sides + (col + 1) % sides + 1
                out.write(f"f {a} {b} {b + sides}\nf {a} {b + sides} {a + sides}\n")
    print(f"已生成 {path}，共 {(levels + 1) * sides} 个顶点、{2 * levels * sides} 个三角面、两个原生开口。")


def require(condition: bool, reason: str) -> None:
    if not condition:
        raise ValueError(reason)


def check(path: Path, lesson: str) -> None:
    """核对指定练习的几何计数、边方向、边界环和偏心方向，不替代实际评审。"""
    vertices = []
    directed = Counter()
    faces = 0
    source = lesson == "source"
    width = 3 if source else 4
    with path.open(encoding="utf-8-sig") as stream:
        for line_no, line in enumerate(stream, 1):
            parts = line.partition("#")[0].split()
            if not parts:
                continue
            if parts[0] == "v":
                xyz = tuple(map(float, parts[1:4]))
                require(len(xyz) == 3 and all(map(math.isfinite, xyz)), f"第 {line_no} 行坐标无效")
                vertices.append(xyz)
            elif parts[0] == "f":
                ids = [int(p.split("/")[0]) for p in parts[1:]]
                require(len(ids) == len(set(ids)) == width, f"第 {line_no} 行应有 {width} 个互异顶点")
                require(all(0 < i <= len(vertices) for i in ids), f"第 {line_no} 行需要已定义的正顶点索引")
                directed.update(zip(ids, ids[1:] + ids[:1]))
                faces += 1
            elif parts[0] in ("l", "p"):
                raise ValueError(f"第 {line_no} 行有残留线段或孤点")

    expected_v, expected_f, rings = {
        "sphere": (146, 144, []),
        "sleeve": (216, 192, [24, 24]),
        "source": (4704, 9216, [96, 96]),
    }[lesson]
    require(faces == expected_f, f"预期 {expected_f} 面，实际 {faces} 面")
    require(len(vertices) == expected_v, f"预期 {expected_v} 顶点，实际 {len(vertices)} 顶点")
    require(max(directed.values()) == 1, "同一条边被多个面同向使用，检查绕序和重复面")
    graph = defaultdict(set)
    boundary = {}
    for a, b in directed:
        graph[a].add(b)
        graph[b].add(a)
        if (b, a) not in directed:
            require(a not in boundary, "边界分叉")
            boundary[a] = b
    seen = {1}
    pending = [1]
    while pending:
        cur = pending.pop()
        fresh = graph[cur] - seen
        seen.update(fresh)
        pending.extend(fresh)
    require(len(seen) == len(vertices), "存在孤立顶点或不相连的网格")
    rims = []
    while boundary:
        start = cur = next(iter(boundary))
        loop = []
        while True:
            require(cur in boundary, "边界没有闭合成环")
            loop.append(vertices[cur - 1])
            cur = boundary.pop(cur)
            if cur == start:
                break
        rims.append(loop)
    lengths = sorted(map(len, rims))
    require(lengths == rings, f"预期开口环的点数为 {rings}，实际 {lengths}")
    if rims:
        centers = sorted((sum(p[1] for p in ring) / len(ring), sum(p[0] for p in ring) / len(ring))
                         for ring in rims)
        require(centers[0][0] < -0.98 and centers[1][0] > 0.98, "两个开口应分别接近下端和上端")
        require(centers[1][1] - centers[0][1] > 0.35, "上口的中心应明显偏向 +X，请检查是否误镜像")
    print(f"练习结构通过，{len(vertices)} 顶点，{faces} 面，开口环点数 {lengths}。仍需检查形状、法线和走线。")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("generate", "source", "sleeve", "sphere"),
                        help="generate 新建套筒高模，source 检查其输入，sleeve 或 sphere 检查对应练习导出")
    parser.add_argument("obj", type=Path, help="OBJ 文件路径")
    args = parser.parse_args()
    try:
        if args.mode == "generate":
            sleeve(args.obj)
            check(args.obj, "source")
        else:
            check(args.obj, args.mode)
    except (OSError, ValueError) as error:
        parser.exit(1, f"练习检查未通过，{error}\n")


if __name__ == "__main__":
    main()
