#!/usr/bin/env python3
"""按 plain-chinese.md 第六节的黑话词典扫描中文文本，列出命中的词和换法。

用法：
  python wait-what/scripts/check.py 文件1.md 文件2.html ...   扫描文件
  echo "账本全绿" | python wait-what/scripts/check.py -       从标准输入读
  python wait-what/scripts/check.py --dupes                    检查词典里重复出现的词
  python wait-what/scripts/check.py --list                     打印解析出的全部词条

命中不等于必须改：词典第六节开头说了，词在这句里有具体所指就保留。
单字词条（挂、拿、上、落）误报太多，默认不扫，加 --all 才扫。
退出码：有命中返回 1，没有返回 0，可以接进 git pre-commit hook。
"""
import argparse
import pathlib
import re
import sys

DICT = pathlib.Path(__file__).resolve().parent.parent / "references" / "plain-chinese.md"
PAREN = re.compile(r"（[^）]*）|\([^)]*\)")


def parse_dictionary(path=DICT):
    """返回 [(词, 换法, 小节, 词典行号)]。只读第六节里的表格行。"""
    entries = []
    section = None
    in_six = False
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if line.startswith("## "):
            in_six = line.startswith("## 六")
            continue
        if not in_six:
            continue
        if line.startswith("### "):
            section = line[4:].split("（")[0].strip()
            continue
        if not line.startswith("|") or line.startswith("|---"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 2 or cells[0] in ("黑话", "词"):
            continue
        jargon, plain = cells[0], cells[1]
        # 「本体（上游项目本体、条目 1 本体）」：括号里是用法举例，括号外是词本身
        for term in PAREN.sub("", jargon).split("、"):
            term = term.strip().strip("「」`")
            if term:
                entries.append((term, plain, section, lineno))
    return entries


def scan(text, entries, include_single):
    hits = []
    for lineno, line in enumerate(text.splitlines(), 1):
        for term, plain, section, _ in entries:
            if len(term) < 2 and not include_single:
                continue
            if term in line:
                hits.append((lineno, term, plain, section))
    return hits


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="*", help="要扫描的文件，- 表示标准输入")
    ap.add_argument("--all", action="store_true", help="连单字词条也扫")
    ap.add_argument("--dupes", action="store_true", help="列出词典里重复的词")
    ap.add_argument("--list", action="store_true", help="打印全部词条")
    args = ap.parse_args()
    entries = parse_dictionary()

    if args.list:
        for term, plain, section, lineno in entries:
            print(f"{lineno}\t{section}\t{term}\t{plain}")
        return 0

    if args.dupes:
        seen = {}
        for term, _, section, lineno in entries:
            seen.setdefault(term, []).append(f"{lineno}行（{section}）")
        dupes = {t: where for t, where in seen.items() if len(where) > 1}
        for term, where in sorted(dupes.items()):
            print(f"{term}：{'、'.join(where)}")
        print(f"共 {len(entries)} 个词，重复 {len(dupes)} 个", file=sys.stderr)
        return 1 if dupes else 0

    if not args.files:
        ap.print_help()
        return 0

    total = 0
    for name in args.files:
        text = sys.stdin.buffer.read().decode("utf-8") if name == "-" else pathlib.Path(name).read_text(encoding="utf-8")
        for lineno, term, plain, section in scan(text, entries, args.all):
            print(f"{name}:{lineno}: 「{term}」 → {plain}  [{section}]")
            total += 1
    print(f"共命中 {total} 处", file=sys.stderr)
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main())
