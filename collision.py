#!/usr/bin/env python
"""trigger-collision-lint — 找互抢装载位的触发词重叠，并列出被淹没的 skill。

只读 SKILL.md 的 frontmatter description 与 name，不联网、不碰 git。
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

FRONT = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.S)
NAME_KEY = re.compile(r"^name\s*:\s*(.*)$", re.M)
DESC_KEY = re.compile(r"^description\s*:\s*(.*)$", re.M)
WORD = re.compile(r"[a-z][a-z0-9+#._-]{2,}")
CJK = re.compile(r"[\u4e00-\u9fff]+")
ABS_PATH = re.compile(r"(\b[A-Za-z]:[\\/]|(?:^|\s)/[A-Za-z])")

STOP_EN = {
    "the",
    "and",
    "for",
    "with",
    "that",
    "this",
    "you",
    "your",
    "use",
    "used",
    "using",
    "when",
    "then",
    "from",
    "into",
    "any",
    "all",
    "out",
    "not",
    "but",
    "are",
    "was",
    "were",
    "have",
    "has",
    "its",
    "their",
    "user",
    "users",
    "skill",
    "skills",
    "tool",
    "tools",
    "agent",
    "agents",
    "work",
    "works",
    "可以",
    "用于",
    "用来",
    "这是",
    "一个",
    "需要",
    "支持",
    "基于",
    "通过",
}

STOP_CJK = {
    "可以",
    "用于",
    "用来",
    "这是",
    "一个",
    "需要",
    "支持",
    "基于",
    "通过",
    "以及",
    "或者",
    "并且",
    "然后",
    "如果",
    "时候",
    "什么",
    "怎么",
    "如何",
    "我们",
    "你们",
    "他们",
    "自己",
    "进行",
    "提供",
    "帮助",
    "任务",
    "内容",
    "场景",
    "情况",
    "相关",
    "对应",
    "所有",
    "任何",
    "已经",
    "正在",
    "还会",
}

EXIT_CLEAN = 0
EXIT_COLLIDE = 1
EXIT_USAGE = 2


class Skill:
    __slots__ = (
        "name",
        "path",
        "desc",
        "tokens",
        "desc_tokens",
        "name_tokens",
        "top",
        "reach",
    )

    def __init__(self, name, path, desc):
        self.name = name
        self.path = path
        self.desc = desc
        self.desc_tokens = tokenize(desc)
        self.name_tokens = {
            p: 2.0 for p in name.lower().split("-") if len(p) >= 3 and p not in STOP_EN
        }
        self.tokens = dict(self.desc_tokens)
        for p, w in self.name_tokens.items():
            self.tokens[p] = self.tokens.get(p, 0.0) + w
        self.top = []
        self.reach = 0.0

    @property
    def slug(self):
        return self.name


class Skipped:
    __slots__ = ("path", "why")

    def __init__(self, path, why):
        self.path = path
        self.why = why


def _unwrap_value(block, key_rx):
    """取 frontmatter 里某个键的值，支持折行块（>、|、>-）与引号。"""
    m = key_rx.search(block)
    if not m:
        return None
    inline = m.group(1).strip()
    if inline and inline[0] not in ">|":
        return _unquote(inline)
    # 折行块：取后续缩进行
    rest = block[m.end() :]
    lines = []
    for line in rest.splitlines():
        if not line.strip():
            lines.append("")
            continue
        if line[:1] in (" ", "\t"):
            lines.append(line.strip())
            continue
        break
    joined = " ".join(x for x in lines if x).strip()
    return joined or None


def _unquote(v):
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        return v[1:-1]
    return v


def tokenize(text, name=""):
    """把描述拆成加权 token：英文词、中文 2/3-gram，slug 词 ×2。"""
    weights = {}
    low = text.lower()
    for w in WORD.findall(low):
        if w in STOP_EN:
            continue
        weights[w] = min(weights.get(w, 0.0) + 1.0, 3.0)
    for run in CJK.findall(text):
        for n in (2, 3):
            for i in range(len(run) - n + 1):
                g = run[i : i + n]
                if g in STOP_CJK:
                    continue
                weights[g] = min(weights.get(g, 0.0) + 1.0, 3.0)
    for part in name.lower().split("-"):
        if len(part) >= 3 and part not in STOP_EN:
            weights[part] = weights.get(part, 0.0) + 2.0
    return weights


def idf_map(skills):
    n = len(skills)
    df = {}
    for s in skills:
        for t in s.tokens:
            df[t] = df.get(t, 0) + 1
    return {t: math.log((n + 1) / (d + 0.5)) for t, d in df.items()}, df


def weighted_sum(tokens, idf):
    return sum(w * idf.get(t, 1.0) for t, w in tokens.items())


def score_pair(a, b, idf):
    """描述侧的对称包含度；另一个 skill 同名 slug 词再加一点分。"""
    shared = set(a.desc_tokens) & set(b.desc_tokens)
    name_shared = set(a.name_tokens) & set(b.name_tokens)
    score = 0.0
    if shared:
        wi = min(weighted_sum(a.desc_tokens, idf), weighted_sum(b.desc_tokens, idf))
        if wi > 0:
            num = sum(
                min(a.desc_tokens[t], b.desc_tokens[t]) * idf.get(t, 1.0)
                for t in shared
            )
            score = num / wi
    score += 0.15 * len(name_shared)
    return min(score, 1.0), sorted(shared | name_shared)


def find_collisions(skills, idf, threshold=0.45, min_shared=3):
    out = []
    ordered = sorted(skills, key=lambda s: s.name)
    for i, a in enumerate(ordered):
        for b in ordered[i + 1 :]:
            score, shared = score_pair(a, b, idf)
            if len(shared) < min_shared or score < threshold:
                continue
            out.append(
                {
                    "a": a.name,
                    "b": b.name,
                    "score": round(score, 3),
                    "shared": shared,
                }
            )
    return out


def find_drowned(skills, idf, depth=6, ratio_min=0.6, holder_min=0.3):
    """高权重触发词若几乎都落在「有资格盖住它的」更强 skill 手里，就是被淹没。

    holder_min 挡住「长描述什么词都有」造成的假盖：上位者必须先跟本 skill 有实质重叠。
    """
    order = sorted(skills, key=lambda x: x.name)
    scores = {}
    for i, a in enumerate(order):
        for b in order[i + 1 :]:
            scores[(a.name, b.name)] = score_pair(a, b, idf)[0]

    def pair(a, b):
        return (
            scores.get((a.name, b.name))
            if a.name < b.name
            else scores.get((b.name, a.name), 0.0)
        )

    for s in skills:
        s.reach = weighted_sum(s.desc_tokens, idf)
        s.top = [
            t
            for t in sorted(
                s.desc_tokens, key=lambda t: (-s.desc_tokens[t] * idf.get(t, 1.0), t)
            )[:depth]
        ]
    out = []
    for s in order:
        if len(s.top) < 4:
            continue
        dead, shadows = [], set()
        for t in s.top:
            holders = [
                o
                for o in skills
                if o is not s
                and t in o.tokens
                and o.reach > s.reach
                and pair(s, o) >= holder_min
            ]
            if holders:
                dead.append(t)
                shadows.add(max(holders, key=lambda o: o.reach).name)
        ratio = len(dead) / len(s.top)
        if ratio >= ratio_min and shadows:
            out.append(
                {
                    "skill": s.name,
                    "ratio": round(ratio, 3),
                    "shadowed_by": sorted(shadows),
                    "tokens": dead,
                }
            )
    return sorted(out, key=lambda r: (-r["ratio"], r["skill"]))


def load_skills(root):
    skills, skipped = [], []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        if "SKILL.md" not in filenames:
            continue
        path = os.path.join(dirpath, "SKILL.md")
        rel = os.path.relpath(path, root).replace("\\", "/")
        try:
            raw = open(path, encoding="utf-8", errors="replace").read()
        except OSError as e:
            skipped.append(Skipped(rel, f"读取失败: {e.strerror}"))
            continue
        m = FRONT.match(raw)
        if not m:
            skipped.append(Skipped(rel, "缺 frontmatter"))
            continue
        block = m.group(1)
        name = _unwrap_value(block, NAME_KEY)
        desc = _unwrap_value(block, DESC_KEY)
        if not name:
            skipped.append(Skipped(rel, "缺 name"))
            continue
        if not desc:
            skipped.append(Skipped(rel, "缺 description"))
            continue
        if any(s.name == name for s in skills):
            skipped.append(Skipped(rel, f"name 重复: {name}"))
            continue
        skills.append(Skill(name, rel, desc))
    return skills, skipped


def scan(root, threshold=0.45, min_shared=3, depth=6, holder_min=0.3):
    skills, skipped = load_skills(root)
    idf, _ = idf_map(skills)
    return {
        "root": root.replace("\\", "/"),
        "skills": len(skills),
        "threshold": threshold,
        "min_shared": min_shared,
        "holder_min": holder_min,
        "collisions": find_collisions(skills, idf, threshold, min_shared),
        "drowned": find_drowned(skills, idf, depth, holder_min=holder_min),
        "skipped": [{"path": s.path, "why": s.why} for s in skipped],
    }


def render_text(report):
    lines = [
        f"扫了 {report['skills']} 个 skill（阈值 {report['threshold']:.2f}，最少共享 {report['min_shared']} 词）"
    ]
    col = report["collisions"]
    lines.append("")
    lines.append(f"## 互抢装载位 {len(col)} 对")
    if not col:
        lines.append("（无）")
    for c in col:
        lines.append(f"- {c['a']} <-> {c['b']}  {c['score']:.2f}")
        lines.append(f"  共享: {', '.join(c['shared'][:8])}")
    dro = report["drowned"]
    lines.append("")
    lines.append(f"## 被淹没 {len(dro)} 个")
    if not dro:
        lines.append("（无）")
    for d in dro:
        lines.append(
            f"- {d['skill']}  淹没度 {d['ratio']:.2f}  被 {', '.join(d['shadowed_by'])} 盖住"
        )
        lines.append(f"  失守: {', '.join(d['tokens'])}")
    if report["skipped"]:
        lines.append("")
        lines.append(f"## 跳过 {len(report['skipped'])} 个")
        for s in report["skipped"]:
            lines.append(f"- {s['path']}: {s['why']}")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description="skill 触发词冲突自检")
    ap.add_argument("--root", default=".", help="skill 树根目录（默认当前目录）")
    ap.add_argument("--threshold", type=float, default=0.45, help="重叠分门限 0-1")
    ap.add_argument(
        "--min-shared", type=int, default=3, help="至少共享多少个 token 才算"
    )
    ap.add_argument(
        "--depth", type=int, default=6, help="每个 skill 取前几个高权重词算淹没"
    )
    ap.add_argument(
        "--holder-min", type=float, default=0.3, help="上位者至少要先跟它重叠到这个分"
    )
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--strict", action="store_true", help="有跳过文件也算失败")
    args = ap.parse_args(argv)

    if not os.path.isdir(args.root):
        print(f"不是目录: {args.root}", file=sys.stderr)
        return EXIT_USAGE
    if not 0 <= args.threshold <= 1:
        print("--threshold 要在 0 到 1 之间", file=sys.stderr)
        return EXIT_USAGE
    if args.min_shared < 1 or args.depth < 1:
        print("--min-shared / --depth 至少为 1", file=sys.stderr)
        return EXIT_USAGE

    report = scan(
        args.root, args.threshold, args.min_shared, args.depth, args.holder_min
    )
    print(
        json.dumps(report, ensure_ascii=False, indent=2)
        if args.json
        else render_text(report)
    )
    if report["collisions"]:
        return EXIT_COLLIDE
    if args.strict and report["skipped"]:
        return EXIT_COLLIDE
    return EXIT_CLEAN


if __name__ == "__main__":
    sys.exit(main())
