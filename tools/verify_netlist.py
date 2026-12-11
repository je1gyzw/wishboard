"""逐引脚比对：EDA 网表 vs ir.json（薄封装，逻辑在 wishboard.schematic）。

用法：python tools/verify_netlist.py [netlist.json] [ir.json]
退出码：0 完全一致；1 有差异。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from wishboard.schematic import diff_netlist, load_actual, load_expected  # noqa: E402


def main() -> int:
    netlist = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "design/WishBoard-Practice555/netlist-v3.json"
    case = Path(sys.argv[2]).resolve().parent if len(sys.argv) > 2 else ROOT / "cases" / "practice-555"

    expected, noconnect = load_expected(case)
    result = diff_netlist(expected, noconnect, load_actual(netlist))

    print(
        f"IR 端点 {result['total']} 个；网表一致 {result['matched']} 个；"
        f"未连 {len(result['missing'])} 个；名字不符 {len(result['wrong'])} 个；"
        f"悬空脚被误连 {len(result['badNoConnect'])} 个；多出 {len(result['extra'])} 个"
    )
    for item in result["missing"]:
        print(f"  [未连] {item['ref']}.{item['pin']} 期望 {item['want']}")
    for item in result["wrong"]:
        print(f"  [不符] {item['ref']}.{item['pin']} 期望 {item['want']} 实际 {item['got']}")
    for item in result["badNoConnect"]:
        print(f"  [悬空] {item['ref']}.{item['pin']} 连到了 {item['got']}")
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
