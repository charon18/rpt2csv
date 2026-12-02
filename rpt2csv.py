#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
rpt2csv.py —— 把 .rpt 文本报告转成 CSV（零依赖，只用标准库）

三条规则（用户定的）：
  1. 一行拆出来的字段数 >= --min-fields（默认 6）才算“数据行”，才写进 CSV；
     字段太少的（标题、说明、页眉页脚）一律丢。
  2. CSV 不写表头，第一行就是数据。
  3. 分割线（---- ==== **** 之类）绝对不许被当成数据行 —— 哪怕拆开来
     它有 8 段、看起来像 8 列。判断分割线发生在“拆列”之前。

用法：
    python3 rpt2csv.py report.rpt                 # 生成 report.csv
    python3 rpt2csv.py report.rpt -o out.csv      # 指定输出
    python3 rpt2csv.py *.rpt --concat all.csv     # 多个文件合成一个
    python3 rpt2csv.py report.rpt --report        # 逐行打印判断过程（调试用）

想严格“超过 6 个”就用 --min-fields 7；默认 6 表示“>= 6 列”。
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
from collections import Counter
from pathlib import Path

# --------------------------------------------------------------------------
# 1. 读文件：自动认编码
# --------------------------------------------------------------------------

# 按顺序试这些编码。utf-8 先试（现在大多数报告是 utf-8），
# 失败再试 gb18030（它能覆盖 GBK/GB2312，中文报告最常见），最后兜底 latin-1。
ENCODINGS = ("utf-8-sig", "utf-8", "gb18030")


def read_lines(path):
    """返回 (行列表, 用了哪个编码)。"""
    data = Path(path).read_bytes()
    for enc in ENCODINGS:
        try:
            text = data.decode(enc)
        except UnicodeDecodeError:
            continue
        # 常见坑：文件里混了 NUL 字节（不是文本），别硬当文本处理
        if "\x00" in text:
            text = text.replace("\x00", "")
        return text.splitlines(), enc
    # 实在认不出，用 latin-1：它永远不会抛错，只是中文会变乱码
    return data.decode("latin-1").splitlines(), "latin-1"


# --------------------------------------------------------------------------
# 2. 判断每一行“是什么”
# --------------------------------------------------------------------------

# 会被当成“分割线”材料的字符：横线、等号、星号、波浪线、井号、点、
# 竖线，以及各种制表框线（─ │ ┼ ═ ║ 等）。
SEP_CHARS = set(
    "-=_*~#.+·—–―‥…│┃┼├┤┬┴┌┐└┘╔╗╚╝║═╠╣╦╩╬─━┄┈┊|"
)

# 页眉页脚里的“第 1 页 / Page 1 of 3 / 1/3”这种噪声（整行只有它才算）
FURNITURE_PATTERNS = [
    # 中文页脚写法很多：“第 1 页”、“第1页/共1页”、“第 1 页，共 2 页”、“第 1 页 / 2 页”。
    # 分隔部分必须写成 [/共,，]? 加 共?——早期写成 [/共] 只吃一个字符，
    # “第 1 页 / 共 1 页”这种最常见写法反而漏判；宽空格对齐的页脚一旦漏判，
    # 会被“连续空白”拆成 7 列（够 6 列门槛！）混进数据。修过的坑，别退化。
    re.compile(r"^第\s*\d+\s*页(\s*[/共,，]?\s*共?\s*\d+\s*页)?$"),
    re.compile(r"^Page\s+\d+(\s+of\s+\d+)?$", re.I),
    re.compile(r"^\d+\s*/\s*\d+$"),
    re.compile(r"^-\s*\d+\s*-$"),
]


def is_blank(line):
    return not line.strip()


def is_separator(line):
    """
    这行是不是一条“分割线”？

    判据：把空格去掉以后，>=85% 的字符是分隔符材料。
    例：'----  ----  ----' 去掉空格是 '------------'，100% 是 '-' → 分割线
        '001  1  VDD_1P8  V  1.71  1.89  1.800  PASS' 里数字字母多 → 不是
    """
    s = line.strip()
    if not s:
        return False
    core = re.sub(r"\s+", "", s)  # 去掉所有空白（含全角空格）
    if len(core) < 3:
        return False
    sep_like = sum(1 for ch in core if ch in SEP_CHARS)
    ratio = sep_like / len(core)
    if ratio >= 0.85:
        return True
    # 混合型兜底：整行只由“线材 + 空白”构成，但混了字符集外的线框字符时
    # （典型：圆角框 '╭──────╮'——╭╮ 不在上面的集合里，占比只有 0.75，
    #   够不到 0.85 那条），只要结构上整行都是线框材料，放宽到 0.6 也认。
    # 含数字的（'===== 5 ====='）进不了这条（fullmatch 过不了），由上面 0.85 接住。
    if len(s) >= 4 and re.fullmatch(r"[-=_*~#.+·—–\u2500-\u257f|\s]+", s):
        return ratio >= 0.6
    return False


def is_furniture(line):
    """页眉页脚噪声：第 1 页 / Page 1 of 3 / 1/3 ……"""
    s = line.strip()
    return any(p.match(s) for p in FURNITURE_PATTERNS)


def normalize(line):
    """把一行压成“只保留内容的形状”，用来找重复出现的页表头。"""
    return re.sub(r"\s+", " ", line.strip())


# --------------------------------------------------------------------------
# 3. 拆列：先猜用什么当分隔符
# --------------------------------------------------------------------------

# 候选分隔符。顺序就是优先级：tab / 竖线 / 分号 / 逗号 比“空白”更可信，
# 因为空白太宽松，什么行都能拆出一堆“列”，容易误判。
DELIM_KINDS = ("tab", "pipe", "semicolon", "comma", "ws", "sp")
DELIM_LABEL = {
    "tab": "制表符 \\t",
    "pipe": "竖线 |",
    "semicolon": "分号 ;",
    "comma": "逗号 ,",
    "ws": "连续空白（2 个以上空格/制表符）",
    "sp": "单个空白",
}
DELIM_PRIORITY = {"tab": 5, "pipe": 4, "semicolon": 3, "comma": 2, "ws": 1, "sp": 0}

# 带引号的 CSV 要按 csv 规矩拆；空白类不认引号
QUOTED_DELIMS = {"tab": "\t", "pipe": "|", "semicolon": ";", "comma": ","}


def split_line(line, kind):
    """按 kind 把一行拆成字段列表（顺手 strip 掉两头的空白）。"""
    if kind in QUOTED_DELIMS:
        row = [f.strip() for f in next(csv.reader([line], delimiter=QUOTED_DELIMS[kind]))]
        if kind == "pipe":
            # `| a | b |` 这种表格写法，两头会各多出一个空字段，去掉
            if row and row[0] == "":
                row = row[1:]
            if row and row[-1] == "":
                row = row[:-1]
        return row
    if kind == "ws":  # 两个及以上空白/全角空格 → 切一刀
        return [f.strip() for f in re.split(r"[ \t\u3000]{2,}", line.strip())]
    if kind == "sp":  # 任何空白都切
        return line.split()
    raise ValueError("未知分隔符: %r" % kind)


def _score_delim(lines, kind, min_fields):
    """
    给一个候选分隔符打分，返回 (score, 众数列数, 够格行占比, 众数占比)。

        score = 0.50 * 够格的行占比      # 拆出来 >= min_fields 的算够格
              + 0.35 * 众数占比          # 大部分行列数一样 → 说明拆对了
              + 0.15 * 众数是否够格      # 最常见的列数像不像一张表
              + 极小的“分隔符可信度”加权 # 同分时优先 tab/竖线
    """
    counts = [len(split_line(ln, kind)) for ln in lines]
    if not counts:
        return (0.0, 0, 0.0, 0.0)
    big = sum(1 for c in counts if c >= min_fields) / len(counts)
    mode, freq = Counter(counts).most_common(1)[0]
    consistency = freq / len(counts)
    score = (
        0.50 * big
        + 0.35 * consistency
        + (0.15 if mode >= min_fields else 0.0)
        + DELIM_PRIORITY[kind] * 0.001
    )
    return (score, mode, big, consistency)


def detect_delim(lines, min_fields):
    """猜分隔符，返回 (kind, 众数列数, 够格行占比, 众数占比)。"""
    scored = {k: _score_delim(lines, k, min_fields) for k in DELIM_KINDS}

    # 优先“强分隔符”（tab/竖线/分号/逗号/连续空白）；它们比单空格可信得多。
    strong = ("tab", "pipe", "semicolon", "comma", "ws")
    best_strong = max(strong, key=lambda k: scored[k][0])
    best_strong_big = scored[best_strong][2]

    if best_strong_big >= 0.25:          # 强候选能把 1/4 以上的行拆成够格的行 → 用它
        best = best_strong
    elif scored["sp"][2] >= 0.5:         # 强候选全废、单空格却有半数够格 → 才退回单空格
        best = "sp"
    else:
        best = best_strong

    score, mode, big, consistency = scored[best]
    return best, mode, big, consistency


# --------------------------------------------------------------------------
# 4. 主流程：一个文件 → 一个 CSV
# --------------------------------------------------------------------------

def convert(path, out_path, min_fields=6, delim=None, drop_repeat=2,
            keep_furniture=False, report=False, out_encoding="utf-8-sig"):
    """
    跑完一个文件，返回统计信息 dict（给命令行打印用）。
    """
    lines, encoding = read_lines(path)

    # 先把“肯定是垃圾”的行挑出去，剩下的才参与猜分隔符
    kept = []
    stats = Counter()
    fate = {}  # 行号 -> (最终去向, 原始行)；--report 模式最后按行号顺序统一打印
    for no, line in enumerate(lines, 1):
        if is_blank(line):
            stats["blank"] += 1
            fate[no] = ("空白", line)
            continue
        if is_separator(line):
            # 关键：分割线在这里就被拦下，后面的“拆列”根本碰不到它
            stats["separator"] += 1
            fate[no] = ("分割线", line)
            continue
        if not keep_furniture and is_furniture(line):
            stats["furniture"] += 1
            fate[no] = ("页眉页脚", line)
            continue
        kept.append((no, line))

    drop = {}  # 行号 -> 丢掉的原因

    # a) 重复出现的“页表头”：同一行字出现 >= drop_repeat 次、且整行没有数字 → 丢掉
    if drop_repeat:
        seen = Counter(normalize(ln) for _, ln in kept)
        for no, line in kept:
            if seen[normalize(line)] >= drop_repeat and not any(ch.isdigit() for ch in line):
                drop[no] = "repeat_header"
                fate[no] = ("重复表头", line)

    # b) 表头：紧跟着一条分割线、而且本行没有数字 → 它是列标题，不是数据
    #    最典型的报告排版就是：  列标题
    #                            --------  --------  --------
    for no, line in kept:
        nxt = lines[no] if no < len(lines) else ""
        if no not in drop and nxt.strip() and is_separator(nxt) \
                and not any(ch.isdigit() for ch in line):
            drop[no] = "header_line"
            fate[no] = ("表头", line)

    for reason in drop.values():
        stats[reason] += 1

    content = [(no, ln) for no, ln in kept if no not in drop]

    # 猜分隔符（只拿内容行来投票）；强制指定时也照常算统计，摘要才不会显示成 0
    content_lines = [ln for _, ln in content]
    if delim is None:
        kind, mode, big, consistency = detect_delim(content_lines, min_fields)
    else:
        kind = delim
        _, mode, big, consistency = _score_delim(content_lines, kind, min_fields)

    rows = []
    histogram = Counter()
    for no, line in content:
        fields = split_line(line, kind)
        histogram[len(fields)] += 1
        if len(fields) < min_fields:
            stats["too_few_fields"] += 1
            fate[no] = ("跳过(%d 列)" % len(fields), line)
            continue
        rows.append(fields)
        fate[no] = ("收下(%d 列)" % len(fields), line)

    if report:
        # 每行此刻都有了最终去向；按行号排序统一打印，才能和原文件一行行对上。
        # 分割线、页眉页脚、表头被丢时也必须看得见——验收条款就是这么定的。
        for no in sorted(fate):
            label, raw = fate[no]
            print("  L%-5d %s %s" % (no, label, raw[:70]), file=sys.stderr)

    # 写 CSV
    out_path = Path(out_path)
    with out_path.open("w", newline="", encoding=out_encoding) as f:
        w = csv.writer(f, lineterminator="\r\n")
        for fields in rows:  # 不写表头！
            w.writerow(fields)

    return {
        "input": str(path),
        "output": str(out_path),
        "encoding": encoding,
        "delim": kind,
        "delim_label": DELIM_LABEL[kind],
        "mode_columns": mode,
        "fit_ratio": big,
        "consistency": consistency,
        "rows": len(rows),
        "lines": len(lines),
        "histogram": histogram.most_common(6),
        "stats": stats,
    }


def print_summary(info):
    st = info["stats"]
    print("  文件      : %s" % info["input"])
    print("  编码      : %s" % info["encoding"])
    print("  分隔符    : %s（最常见的列数 %s）" % (info["delim_label"], info["mode_columns"]))
    print("  总行数    : %d" % info["lines"])
    print("  丢掉      : 空行 %d · 分割线 %d · 页眉页脚 %d · 重复表头 %d · 表头 %d · 列数不足 %d"
          % (st["blank"], st["separator"], st["furniture"],
             st["repeat_header"], st["header_line"], st["too_few_fields"]))
    hist = "、".join("%d列×%d" % (c, n) for c, n in info["histogram"])
    print("  列数分布  : %s" % (hist or "（无）"))
    print("  写出      : %d 行 → %s" % (info["rows"], info["output"]))


# --------------------------------------------------------------------------
# 5. 命令行
# --------------------------------------------------------------------------

def build_parser():
    p = argparse.ArgumentParser(
        description="把 .rpt 文本报告转成 CSV：只收“列数够多”的行，自动跳过分割线，不写表头。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("inputs", nargs="+", help="一个或多个 .rpt/.txt 文件")
    p.add_argument("-o", "--out", help="输出 CSV（单个输入时）或输出目录（多个输入时）")
    p.add_argument("-m", "--min-fields", type=int, default=6,
                   help="最少几列才算数据行，默认 6（含）。严格“超过 6 个”用 7")
    p.add_argument("-d", "--delim", choices=DELIM_KINDS,
                   help="强制指定分隔符，不猜。可选：%s" % "、".join(DELIM_KINDS))
    p.add_argument("--drop-repeat", type=int, default=2, metavar="N",
                   help="同一行字出现 N 次以上且不含数字，就当重复页表头丢掉；0=关闭（默认 2）")
    p.add_argument("--keep-furniture", action="store_true", help="保留“第 1 页 / Page 1 of 3”这类行")
    p.add_argument("--encoding-out", default="utf-8-sig",
                   help="输出编码，默认 utf-8-sig（Excel 打开中文不乱码）")
    p.add_argument("--concat", metavar="OUT.csv", help="多个输入合并成一个 CSV")
    p.add_argument("--report", action="store_true", help="逐行打印每行是收还是丢（调试用）")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    inputs = [Path(x) for x in args.inputs]

    for path in inputs:
        if not path.exists():
            print("找不到文件：%s" % path, file=sys.stderr)
            return 2

    # -o 指“每个输入各写一个 CSV 的目录”，--concat 指“全部拼成一个文件”，
    # 两个一起用等于把 -o 静默丢掉，不如直接报错
    if args.concat and args.out:
        print("不要同时指定 -o 和 --concat：合并时输出文件由 --concat 自己给出", file=sys.stderr)
        return 2

    # 多个文件 + --concat：先各转一遍，再拼起来
    if args.concat:
        all_rows = []
        for path in inputs:
            tmp = path.with_suffix(".part.csv")
            info = convert(path, tmp, args.min_fields, args.delim, args.drop_repeat,
                           args.keep_furniture, args.report, args.encoding_out)
            print_summary(info)
            if info["mode_columns"] < args.min_fields:
                print("  提示      : 最常见列数 %d 不到 %d 列，分隔符八成猜错了；"
                      "用 --report 核对，或 -d 强制指定" % (info["mode_columns"], args.min_fields))
            with tmp.open("r", newline="", encoding=args.encoding_out) as f:
                all_rows.extend(list(csv.reader(f)))
            tmp.unlink()
        out = Path(args.concat)
        with out.open("w", newline="", encoding=args.encoding_out) as f:
            w = csv.writer(f, lineterminator="\r\n")
            w.writerows(all_rows)
        print("\n合并完成：%d 行 → %s" % (len(all_rows), out))
        return 0

    # 单个文件 → 一个 CSV
    if len(inputs) == 1:
        out = Path(args.out) if args.out else inputs[0].with_suffix(".csv")
    else:
        out_dir = Path(args.out) if args.out else inputs[0].parent
        # -o 指到的是个已存在的文件时，mkdir 会直接抛裸异常，先拦下来给人话
        if out_dir.exists() and not out_dir.is_dir():
            print("输出目录已存在且是个文件：%s" % out_dir, file=sys.stderr)
            return 2
        out_dir.mkdir(parents=True, exist_ok=True)
        out = None

    for i, path in enumerate(inputs):
        target = out if out is not None else Path(out_dir) / (path.stem + ".csv")
        info = convert(path, target, args.min_fields, args.delim, args.drop_repeat,
                       args.keep_furniture, args.report, args.encoding_out)
        if i:
            print()
        print_summary(info)
        if info["mode_columns"] < args.min_fields:
            print("  提示      : 最常见列数 %d 不到 %d 列，分隔符八成猜错了；"
                  "用 --report 核对，或 -d 强制指定" % (info["mode_columns"], args.min_fields))
    return 0


if __name__ == "__main__":
    sys.exit(main())
