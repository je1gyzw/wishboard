"""逐引脚比对：EDA 网表 vs ir.json。

用法：python tools/verify_netlist.py <netlist.json> [ir.json]
退出码：0 完全一致；1 有差异（差异逐条打印）。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_actual(path: Path) -> dict[tuple[str, str], str]:
    data = json.loads(path.read_text(encoding="utf-8"))
    actual: dict[tuple[str, str], str] = {}
    for _uid, comp in (data.get("components") or {}).items():
        ref = (comp.get("props") or {}).get("Designator") or ""
        for pin, info in (comp.get("pinInfoMap") or {}).items():
            actual[(ref, str(pin))] = (info.get("net") or "").strip()
    return actual


def load_expected(path: Path) -> tuple[dict[tuple[str, str], str], set[tuple[str, str]]]:
    """返回 (期望网络表, 悬空脚集合)。

    noconnect 网络的语义是"这个脚不接"，所以网表里应当是空网络，不是连到 NC1。
    """
    ir = json.loads(path.read_text(encoding="utf-8"))
    expected: dict[tuple[str, str], str] = {}
    noconnect: set[tuple[str, str]] = set()
    for net in ir["nets"]:
        for e in net["endpoints"]:
            key = (e["ref"], e["pin"])
            if net["kind"] == "noconnect":
                noconnect.add(key)
            else:
                expected[key] = net["name"]
    return expected, noconnect


def main() -> int:
    netlist = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "design/WishBoard-Practice555/netlist.json"
    ir_path = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "cases/practice-555/ir.json"
    actual = load_actual(netlist)
    expected, noconnect = load_expected(ir_path)

    bad_nc = [k for k in sorted(noconnect) if actual.get(k, "")]
    missing, wrong = [], []
    for key, want in sorted(expected.items()):
        got = actual.get(key, "")
        if got == "":
            missing.append((key, want))
        elif got != want:
            wrong.append((key, want, got))

    extra = []
    for key, got in sorted(actual.items()):
        if got and key not in expected:
            extra.append((key, got))

    total = len(expected) + len(noconnect)
    ok = total - len(missing) - len(wrong) - len(bad_nc)
    print(f"IR 端点 {total} 个；网表一致 {ok} 个；未连 {len(missing)} 个；名字不符 {len(wrong)} 个；"
          f"悬空脚被误连 {len(bad_nc)} 个；多出 {len(extra)} 个")
    if missing:
        print("\n[未连] 引脚没有网络：")
        for (ref, pin), want in missing:
            print(f"  {ref}.{pin} 期望 {want}")
    if wrong:
        print("\n[不符] 网络名不对：")
        for (ref, pin), want, got in wrong:
            print(f"  {ref}.{pin} 期望 {want} 实际 {got}")
    if bad_nc:
        print("\n[悬空] 标了 noconnect 却连上网络：")
        for ref, pin in bad_nc:
            print(f"  {ref}.{pin} = {actual.get((ref, pin))}")
    if extra:
        print("\n[多出] 网表里有、IR 里没有：")
        for (ref, pin), got in extra:
            print(f"  {ref}.{pin} = {got}")
    return 0 if not (missing or wrong or bad_nc) else 1


if __name__ == "__main__":
    raise SystemExit(main())
