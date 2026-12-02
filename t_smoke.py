#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
t_smoke.py —— 自检：证明“分割线不会被当成数据行”，以及三条规则都生效

跑法：
    python3 t_smoke.py

它会自己在临时目录里造样例、跑转换、断言结果，不依赖 samples/ 里已有的文件。
"""

from __future__ import annotations

import csv
import subprocess
import sys
import tempfile
from pathlib import Path

import make_sample as sample
import rpt2csv


def test_separator_detector():
    """最核心的一条：拆开像 8 列的分割线，必须被判成分割线。"""
    cases = [
        sample.DASH_LINE,
        "  ----  ----  ----  ----  ----  ----  ----  ----",
        "=" * 78,
        "*" * 40,
        "- - - - - - - -",
        "|------|------|------|------|",
        "─" * 40,
        "·" * 30,
    ]
    for line in cases:
        assert rpt2csv.is_separator(line), "没认出来: %r" % line

    # 反证：对齐的分割线拆成“连续空白”后确实有 8 段 —— 说明拦住它靠的是
    # 分割线判断，而不是碰巧列数不够。
    assert len(rpt2csv.split_line(sample.DASH_LINE, "ws")) == 8
    assert len(rpt2csv.split_line("  ----  ----  ----  ----  ----  ----  ----  ----", "ws")) == 8

    # 这些是数据/说明行，绝不能误杀
    keeps = [
        "  001   1     VDD_1P8        V      1.710   1.890   1.800  PASS",
        "Report ID : RPT-20241202-001     Lot : LOT-A17     Station : ST-03",
        "| 001 | 1 | VDD_1P8 | V | 1.710 | 1.890 | 1.800 | PASS |",
    ]
    for line in keeps:
        assert not rpt2csv.is_separator(line), "误杀: %r" % line

    # 页眉页脚：整行是页脚的必须认出来。中文页脚变体尤其容易漏——
    # 早期正则把“第 1 页 / 共 1 页”漏判过，宽空格版页脚还被拆成 7 列
    # 混进了 CSV（7 列够 6 列门槛！），所以这里把所有变体都钉死。
    footers = [
        "Page 1 of 2", "3/4", "- 5 -",
        "第 1 页", "第1页", "第 1 页 / 共 1 页", "第1页/共1页",
        "第 1 页，共 2 页", "第 1 页 共 2 页", "第 1 页 / 2 页",
        "第      2      页      /      共      2      页",   # 空白对齐的页脚
    ]
    for s in footers:
        assert rpt2csv.is_furniture(s), "页脚没认出来: %r" % s
    # 带正文的行不是页脚，不能误杀
    for s in ["第 3 页 检测项 8 V", "Report ID : RPT-20241202-001"]:
        assert not rpt2csv.is_furniture(s), "页脚误杀: %r" % s


def test_ws_report():
    """空白对齐的报告：10 行数据，表头/分割线/页脚一个都不能混进来。"""
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        rpt = td / "ws.rpt"
        rpt.write_text("\n".join(sample.build_ws_report()) + "\n", encoding="utf-8")
        out = td / "ws.csv"
        info = rpt2csv.convert(rpt, out)

        assert info["rows"] == 10, "行数不对: %d" % info["rows"]
        assert info["lines"] == 33, "样例总行数变了: %d（规格定的是 33 行）" % info["lines"]
        assert info["stats"]["separator"] >= 4, "分割线没被抓到: %s" % info["stats"]
        with out.open(encoding="utf-8-sig") as f:
            rows = list(csv.reader(f))

        assert len(rows) == 10
        assert rows[0][0] == "001", "第一行不是数据（可能有表头混进来了）: %r" % rows[0]
        for r in rows:
            assert len(r) == 8, "列数不对: %r" % (r,)
            assert r[3] in ("V", "uA", "MHz", "mOhm", "nA", "mV"), "把别的行收进来了: %r" % (r,)

        # 端到端防退化：空白对齐的中文页脚必须被归到页眉页脚。
        # 它按“连续空白”能拆成 7 列、够 6 列门槛，正则一旦漏判就会混进数据。
        lines = sample.build_ws_report()
        lines[lines.index("Page 2 of 2")] = "第      2      页      /      共      2      页"
        rpt.write_text("\n".join(lines) + "\n", encoding="utf-8")
        info2 = rpt2csv.convert(rpt, td / "ws_cn.csv")
        assert info2["stats"]["furniture"] == 2, \
            "中文页脚没被归到页眉页脚: %s" % dict(info2["stats"])
        assert info2["rows"] == 10, "中文页脚混进数据了: %d 行" % info2["rows"]


def test_gbk_report():
    """GBK 编码的中文报告要能认出来。"""
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        rpt = td / "gbk.rpt"
        rpt.write_bytes(("\n".join(sample.build_ws_report()) + "\n").encode("gbk"))
        info = rpt2csv.convert(rpt, td / "gbk.csv")
        assert info["encoding"] in ("gbk", "gb18030"), info["encoding"]
        assert info["rows"] == 10


def test_tab_and_pipe():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        for name, builder, kind in (
            ("tab", sample.build_tab_report, "tab"),
            ("pipe", sample.build_pipe_report, "pipe"),
        ):
            rpt = td / (name + ".rpt")
            rpt.write_text("\n".join(builder()) + "\n", encoding="utf-8")
            out = td / (name + ".csv")
            info = rpt2csv.convert(rpt, out)
            assert info["delim"] == kind, "%s 猜成了 %s" % (name, info["delim"])
            assert info["rows"] == 10, "%s 行数 %d" % (name, info["rows"])
            with out.open(encoding="utf-8-sig") as f:
                rows = list(csv.reader(f))
            assert all(len(r) == 8 for r in rows), "%s 列数不对: %r" % (name, rows[:2])


def test_min_fields_rule():
    """把阈值抬到 9 列，所有 8 列的数据行就该被丢掉 → 0 行。"""
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        rpt = td / "ws.rpt"
        rpt.write_text("\n".join(sample.build_ws_report()) + "\n", encoding="utf-8")
        info = rpt2csv.convert(rpt, td / "ws.csv", min_fields=9)
        assert info["rows"] == 0, "阈值没生效: %d" % info["rows"]


def test_cli_end_to_end():
    """命令行整体跑一遍，确认退出码和产物。"""
    # 用绝对路径起子进程：t_smoke 从哪个目录跑都能找到这两个脚本
    here = Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        code = subprocess.call([sys.executable, str(here / "make_sample.py"), str(td / "samples")])
        assert code == 0
        code = subprocess.call(
            [sys.executable, str(here / "rpt2csv.py"), str(td / "samples" / "report_ws.rpt")],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        assert code == 0
        out = td / "samples" / "report_ws.csv"
        assert out.exists(), "没生成 CSV"
        with out.open(encoding="utf-8-sig") as f:
            assert len(list(csv.reader(f))) == 10


def main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    fails = 0
    for t in tests:
        try:
            t()
            print("  ✓ %s" % t.__name__)
        except AssertionError as e:
            fails += 1
            print("  ✗ %s  →  %s" % (t.__name__, e))
    print("\n%d 项测试，%d 项失败" % (len(tests), fails))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
