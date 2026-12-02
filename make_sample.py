#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
make_sample.py —— 造几份“像真的” .rpt 报告，用来演示和自测 rpt2csv.py

刻意埋的坑（也就是真实报告里最常见的那几种）：
  · 分隔线拆开来有 8 段，看起来像 8 列数据（----  ----  ----  ...）
  · 每页重复一次列表头（Crystal Reports 的典型行为）
  · 页脚“Page 1 of 2”、“第 1 页”这类噪声
  · 表头上下各一条 ==== / ****
  · 一份 GBK 编码的、一份 tab 分隔的、一份竖线分隔的
"""

from __future__ import annotations

import sys
from pathlib import Path

HEADER_CELLS = ["Pin", "Site", "TestName", "Unit", "Min", "Max", "Meas", "Result"]

# 每个文件的数据行（8 列）
DATA = [
    ["001", "1", "VDD_1P8", "V", "1.710", "1.890", "1.800", "PASS"],
    ["002", "1", "VDD_3P3", "V", "3.135", "3.465", "3.310", "PASS"],
    ["003", "1", "IDD_Q", "uA", "0.000", "12.000", "7.820", "PASS"],
    ["004", "2", "VREF", "V", "1.190", "1.210", "1.204", "PASS"],
    ["005", "2", "TCK_FREQ", "MHz", "10.000", "26.000", "25.011", "PASS"],
    ["006", "2", "VIL_IN", "V", "-0.300", "0.300", "0.082", "PASS"],
    ["007", "3", "VIH_IN", "V", "1.400", "1.800", "1.602", "PASS"],
    ["008", "3", "RDSON", "mOhm", "0.000", "85.000", "91.400", "FAIL"],
    ["009", "3", "I_LEAK", "nA", "0.000", "500.000", "188.000", "PASS"],
    ["010", "4", "VOUT_RIP", "mV", "0.000", "15.000", "6.400", "PASS"],
]

DASH_LINE = "  " + "  ".join("-" * len(c) for c in HEADER_CELLS)   # ----  ----  ----


def ws_row(cells):
    """把 8 个字段对齐成“列”的样子（用 2 个以上空格隔开）。"""
    widths = [4, 4, 12, 5, 6, 6, 7, 6]
    return "  " + "  ".join(v.ljust(w) for v, w in zip(cells, widths))


def page(rows, page_no, total_pages):
    """一页：表头 + 分隔线 + 若干数据行 + 页脚。"""
    out = []
    out.append(" " * 18 + "AXIOM ATE 测试汇总 / Test Summary")
    out.append("=" * 78)
    out.append("Report ID : RPT-20241202-001     Lot : LOT-A17     Station : ST-03")
    out.append("=" * 78)
    out.append("")
    out.append(ws_row(HEADER_CELLS))     # 列标题（重复出现在每页）
    out.append(DASH_LINE)                # 关键坑：拆开是 8 段，像 8 列
    for r in rows:
        out.append(ws_row(r))
    out.append(DASH_LINE)
    out.append("")
    out.append("Page %d of %d" % (page_no, total_pages))
    out.append("")
    return out


def build_ws_report():
    """最常见的形态：空白对齐 + 每页重复表头 + 页脚。"""
    lines = []
    lines += page(DATA[:5], 1, 2)
    lines += page(DATA[5:], 2, 2)
    lines.append("End of Report / 报告结束")
    return lines


def build_tab_report():
    """制表符分隔（Excel 粘贴出来常见这种）。"""
    lines = ["\t".join(HEADER_CELLS), "\t".join("-" * 4 for _ in HEADER_CELLS)]
    for r in DATA:
        lines.append("\t".join(r))
    lines.append("第 1 页 / 共 1 页")
    return lines


def build_pipe_report():
    """竖线分隔（数据库导出常见）。"""
    lines = ["| " + " | ".join(HEADER_CELLS) + " |"]
    lines.append("|" + "|".join("-----" for _ in HEADER_CELLS) + "|")
    for r in DATA:
        lines.append("| " + " | ".join(r) + " |")
    return lines


def main(out_dir=None):
    root = Path(out_dir or "samples")
    root.mkdir(parents=True, exist_ok=True)

    ws = build_ws_report()
    (root / "report_ws.rpt").write_text("\n".join(ws) + "\n", encoding="utf-8")

    (root / "report_tab.rpt").write_text("\n".join(build_tab_report()) + "\n", encoding="utf-8")
    (root / "report_pipe.rpt").write_text("\n".join(build_pipe_report()) + "\n", encoding="utf-8")

    # GBK：中文报告在老系统里几乎都是这个编码
    gbk_lines = build_ws_report()
    (root / "report_gbk.rpt").write_bytes(("\n".join(gbk_lines) + "\n").encode("gbk"))

    for p in sorted(root.glob("*.rpt")):
        print("  %-22s %6d 字节" % (p.name, p.stat().st_size))
    print("样例已生成在 %s/" % root)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else None))
