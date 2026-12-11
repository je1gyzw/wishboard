"""按网表聚类：把器件分成功能块，供 PCB 布局与原理图分区共用。

单连通（共享任一信号网就算一块）会把整板串成一块，所以这里用
**模块度贪心合并（CNM）**：只有当两块合并能提高模块度时才并，
这样"电源小电路"和"继电器驱动"不会被一根信号线并到一起。

只看信号网：电源/地连所有器件，用来聚类只会得到一块。
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from .ir import IR

SKIP_NET_KINDS = {"power", "ground", "noconnect"}


@dataclass
class Module:
    name: str
    refs: list[str]
    score: int

    def as_dict(self) -> dict:
        return {"name": self.name, "refs": self.refs, "score": self.score}


def _signal_graph(ir: IR) -> tuple[dict[str, int], dict[tuple[str, str], int]]:
    """返回 (每个器件的加权度, 器件对的共享信号网数)。"""
    degree: dict[str, int] = defaultdict(int)
    edges: dict[tuple[str, str], int] = defaultdict(int)
    for net in ir.nets:
        if net.kind in SKIP_NET_KINDS:
            continue
        refs = sorted({e.ref for e in net.endpoints})
        for i in range(len(refs)):
            for j in range(i + 1, len(refs)):
                a, b = refs[i], refs[j]
                edges[(a, b)] = edges.get((a, b), 0) + 1
                degree[a] += 1
                degree[b] += 1
    return degree, edges


def build(ir: IR) -> list[Module]:
    refs_all = [c.ref for c in ir.components]
    degree, edges = _signal_graph(ir)
    total_weight = sum(edges.values()) or 1

    # 每个器件先自成一社区；合并只在模块度增益为正时发生
    community: dict[str, str] = {ref: ref for ref in refs_all}
    members: dict[str, list[str]] = {ref: [ref] for ref in refs_all}
    comm_degree: dict[str, int] = {ref: degree.get(ref, 0) for ref in refs_all}
    internal: dict[frozenset, int] = {frozenset([ref]): 0 for ref in refs_all}

    def weight_between(a: str, b: str) -> int:
        total = 0
        for ref_a in members[a]:
            for ref_b in members[b]:
                key = (ref_a, ref_b) if ref_a < ref_b else (ref_b, ref_a)
                total += edges.get(key, 0)
        return total

    while True:
        best_gain = 0.0
        best_pair: tuple[str, str] | None = None
        ids = sorted(members)
        for i in range(len(ids)):
            for j in range(i + 1, len(ids)):
                a, b = ids[i], ids[j]
                w = weight_between(a, b)
                if not w:
                    continue
                gain = w / total_weight - (comm_degree[a] * comm_degree[b]) / (2.0 * total_weight * total_weight)
                if gain > best_gain:
                    best_gain = gain
                    best_pair = (a, b)
        if best_pair is None:
            break
        a, b = best_pair
        members[a].extend(members.pop(b))
        comm_degree[a] += comm_degree.pop(b)
        for ref in members[a]:
            community[ref] = a

    modules: list[Module] = []
    groups = sorted(members.values(), key=lambda refs: (-len(refs), sorted(refs)[0]))
    for index, refs in enumerate(groups, start=1):
        core = max(sorted(refs), key=lambda r: (degree.get(r, 0), r))
        modules.append(Module(name=f"M{index}-{core}", refs=sorted(refs), score=sum(degree.get(r, 0) for r in refs)))
    modules.sort(key=lambda m: (-m.score, m.name))
    return modules


def order_refs(modules: list[Module]) -> list[str]:
    ordered: list[str] = []
    for module in modules:
        ordered.extend(module.refs)
    return ordered
