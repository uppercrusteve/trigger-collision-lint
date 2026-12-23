#!/usr/bin/env python
"""trigger-collision-lint 的回归测试。"""

import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr

import collision


SKILL = """---
name: {name}
description: {desc}
---

# {name}
"""


def write_skill(root, slug, name=None, desc=None, body="ok"):
    d = os.path.join(root, slug)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "SKILL.md"), "w", encoding="utf-8") as f:
        f.write(
            SKILL.format(name=name or slug, desc=desc or f"处理 {slug} 相关流程")
            + "\n"
            + body
        )
    return d


def run(args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = collision.main(args)
    return code, out.getvalue(), err.getvalue()


class TokenizeTests(unittest.TestCase):
    def test_english_words_lowercased(self):
        toks = collision.tokenize("Extract PDF tables with CamelCase")
        self.assertIn("extract", toks)
        self.assertIn("tables", toks)
        self.assertIn("camelcase", toks)

    def test_english_stopwords_dropped(self):
        toks = collision.tokenize("the and for with that this you")
        self.assertEqual({}, toks)

    def test_cjk_bigrams_and_trigrams(self):
        toks = collision.tokenize("提取表格")
        self.assertIn("提取", toks)
        self.assertIn("表格", toks)
        self.assertIn("提取表", toks)
        self.assertIn("取表格", toks)

    def test_cjk_stopwords_dropped(self):
        toks = collision.tokenize("可以用于")
        self.assertNotIn("可以", toks)
        self.assertNotIn("用于", toks)

    def test_slug_tokens_boosted(self):
        toks = collision.tokenize("process", "pdf-split")
        self.assertAlmostEqual(toks["pdf"], 2.0)
        self.assertAlmostEqual(toks["split"], 2.0)

    def test_short_slug_parts_skipped(self):
        toks = collision.tokenize("x", "a-bc-defg")
        self.assertNotIn("bc", toks)
        self.assertIn("defg", toks)

    def test_repetition_capped(self):
        toks = collision.tokenize(" ".join(["invoice"] * 9))
        self.assertEqual(3.0, toks["invoice"])


class ScoreTests(unittest.TestCase):
    def _pair(self, a_desc, b_desc, a_name="alpha", b_name="beta"):
        a = collision.Skill(a_name, "a/SKILL.md", a_desc)
        b = collision.Skill(b_name, "b/SKILL.md", b_desc)
        idf, _ = collision.idf_map([a, b])
        return collision.score_pair(a, b, idf)

    def test_identical_scores_one(self):
        score, _ = self._pair("提取 pdf 表格", "提取 pdf 表格")
        self.assertAlmostEqual(1.0, score)

    def test_disjoint_scores_zero(self):
        score, shared = self._pair("量子 化学 配位", "乐队 巡演 票务")
        self.assertEqual(0.0, score)
        self.assertEqual([], shared)

    def test_shared_tokens_listed_sorted(self):
        _, shared = self._pair("pdf 表格 提取", "pdf 表格 合并")
        self.assertEqual(sorted(shared), shared)
        self.assertEqual({"pdf", "表格"}, set(shared))

    def test_score_symmetric(self):
        s1, _ = self._pair("pdf 表格 提取 批量", "pdf 表格")
        s2, _ = self._pair("pdf 表格", "pdf 表格 提取 批量")
        self.assertAlmostEqual(s1, s2)

    def test_common_token_devalued_by_idf(self):
        a = collision.Skill("a", "a", "workflow pdf")
        b = collision.Skill("b", "b", "workflow sheet")
        fillers = [
            collision.Skill(f"f{i}", f"f{i}", "workflow extra") for i in range(6)
        ]
        idf, df = collision.idf_map([a, b] + fillers)
        self.assertGreater(df["workflow"], df["pdf"])
        self.assertGreater(idf["pdf"], idf["workflow"])


class CollisionTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)

    def test_empty_tree_is_clean(self):
        code, out, _ = run(["--root", self.root])
        self.assertEqual(0, code)
        self.assertIn("扫了 0 个", out)

    def test_single_skill_no_pair(self):
        write_skill(self.root, "solo")
        code, _, _ = run(["--root", self.root])
        self.assertEqual(0, code)

    def test_identical_descriptions_collide(self):
        desc = "从 pdf 里提取表格并合并单元格"
        write_skill(self.root, "pdf-extract", desc=desc)
        write_skill(self.root, "pdf-pull", desc=desc)
        code, out, _ = run(["--root", self.root])
        self.assertEqual(1, code)
        self.assertIn("pdf-extract", out)

    def test_distinct_descriptions_clean(self):
        write_skill(self.root, "pdf-extract", desc="提取 pdf 表格与合并单元格")
        write_skill(self.root, "chart-render", desc="渲染折线柱状图与配色")
        code, _, _ = run(["--root", self.root])
        self.assertEqual(0, code)

    def test_high_threshold_suppresses(self):
        write_skill(self.root, "pdf-extract", desc="提取 pdf 表格 批量 合并")
        write_skill(self.root, "pdf-pull", desc="提取 pdf 表格 切片")
        code, _, _ = run(["--root", self.root, "--threshold", "0.99"])
        self.assertEqual(0, code)

    def test_min_shared_filters_thin_overlap(self):
        write_skill(self.root, "pdf-extract", desc="pdf 表格 批量 合并 切片 加密")
        write_skill(self.root, "pdf-pull", desc="pdf 幻灯片 母版 主题 版式 动画")
        code, _, _ = run(["--root", self.root, "--min-shared", "3"])
        self.assertEqual(0, code)

    def test_min_shared_one_allows_single_token(self):
        write_skill(self.root, "pdf-extract", desc="pdf 表格 批量 合并 切片 加密")
        write_skill(self.root, "pdf-pull", desc="pdf 幻灯片 母版 主题 版式 动画")
        code, _, _ = run(
            ["--root", self.root, "--min-shared", "1", "--threshold", "0.05"]
        )
        self.assertEqual(1, code)

    def test_json_shape(self):
        write_skill(self.root, "a", desc="相同 描述 完全 一致")
        write_skill(self.root, "b", desc="相同 描述 完全 一致")
        code, out, _ = run(["--root", self.root, "--json"])
        self.assertEqual(1, code)
        data = json.loads(out)
        self.assertEqual(
            {
                "root",
                "skills",
                "threshold",
                "min_shared",
                "holder_min",
                "collisions",
                "drowned",
                "skipped",
            },
            set(data),
        )
        self.assertEqual(2, data["skills"])
        self.assertEqual(1, len(data["collisions"]))

    def test_order_deterministic(self):
        for slug, desc in (
            ("zeta", "表格 提取 pdf"),
            ("alpha", "表格 提取 pdf"),
            ("mid", "表格 提取 pdf"),
        ):
            write_skill(self.root, slug, desc=desc)
        _, first, _ = run(["--root", self.root, "--json"])
        _, second, _ = run(["--root", self.root, "--json"])
        self.assertEqual(first, second)


class SkippedTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)

    def _raw(self, slug, text):
        d = os.path.join(self.root, slug)
        os.makedirs(d)
        with open(os.path.join(d, "SKILL.md"), "w", encoding="utf-8") as f:
            f.write(text)

    def test_missing_frontmatter_skipped(self):
        self._raw("bare", "# 只有标题\n")
        code, out, _ = run(["--root", self.root])
        self.assertEqual(0, code)
        self.assertIn("缺 frontmatter", out)

    def test_unclosed_frontmatter_skipped(self):
        self._raw("broken", "---\nname: broken\ndescription: 无收尾\n")
        _, out, _ = run(["--root", self.root])
        self.assertIn("缺 frontmatter", out)

    def test_missing_name_skipped(self):
        self._raw("noname", "---\ndescription: 有描述没名字\n---\n")
        _, out, _ = run(["--root", self.root])
        self.assertIn("缺 name", out)

    def test_empty_description_skipped(self):
        self._raw("nodesc", "---\nname: nodesc\ndescription:\n---\n")
        _, out, _ = run(["--root", self.root])
        self.assertIn("缺 description", out)

    def test_duplicate_name_skipped(self):
        write_skill(self.root, "one", name="same", desc="甲")
        write_skill(self.root, "two", name="same", desc="乙")
        _, out, _ = run(["--root", self.root])
        self.assertIn("name 重复", out)

    def test_strict_makes_skip_fail(self):
        self._raw("bare", "# nope\n")
        code, _, _ = run(["--root", self.root, "--strict"])
        self.assertEqual(1, code)

    def test_strict_without_skips_clean(self):
        write_skill(self.root, "fine")
        code, _, _ = run(["--root", self.root, "--strict"])
        self.assertEqual(0, code)


class FrontmatterTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)

    def _raw(self, slug, text):
        d = os.path.join(self.root, slug)
        os.makedirs(d)
        with open(os.path.join(d, "SKILL.md"), "w", encoding="utf-8") as f:
            f.write(text)

    def test_folded_description_parsed(self):
        self._raw("fold", "---\nname: fold\ndescription: >-\n  提取 pdf\n  表格\n---\n")
        skills, skipped = collision.load_skills(self.root)
        self.assertEqual([], skipped)
        self.assertIn("pdf", skills[0].desc)
        self.assertIn("表格", skills[0].desc)

    def test_quoted_description_unwrapped(self):
        self._raw("q", '---\nname: q\ndescription: "提取表格"\n---\n')
        skills, _ = collision.load_skills(self.root)
        self.assertEqual("提取表格", skills[0].desc)

    def test_crlf_frontmatter_parsed(self):
        self._raw("crlf", "---\r\nname: crlf\r\ndescription: 提取表格\r\n---\r\n")
        skills, skipped = collision.load_skills(self.root)
        self.assertEqual([], skipped)
        self.assertEqual(1, len(skills))


class DrownTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)

    def test_fully_shadowed_skill_reported(self):
        weak = "提取 表格 合并 批量"
        write_skill(self.root, "pdf-extract", desc=weak + " 切片 加密 水印 校正")
        write_skill(self.root, "pdf-pull", desc=weak)
        report = collision.scan(self.root)
        names = [d["skill"] for d in report["drowned"]]
        self.assertIn("pdf-pull", names)
        self.assertEqual(1.0, report["drowned"][0]["ratio"])

    def test_strong_skill_not_drowned(self):
        weak = "提取 表格 合并 批量"
        write_skill(self.root, "pdf-extract", desc=weak + " 切片 加密 水印 校正")
        write_skill(self.root, "pdf-pull", desc=weak)
        report = collision.scan(self.root)
        self.assertNotIn("pdf-extract", [d["skill"] for d in report["drowned"]])

    def test_depth_under_four_tokens_suppresses(self):
        write_skill(self.root, "rich", desc="提取 表格 合并 批量 切片 加密")
        write_skill(self.root, "thin", desc="提取 表格 合并 批量")
        self.assertTrue(collision.scan(self.root, depth=6)["drowned"])
        self.assertFalse(collision.scan(self.root, depth=2)["drowned"])

    def test_unrelated_long_description_does_not_drown(self):
        write_skill(self.root, "short", desc="提取 表格 合并 批量")
        write_skill(
            self.root, "long", desc="渲染 折线 柱状 配色 图表 坐标 刻度 图例 标题"
        )
        self.assertEqual([], collision.scan(self.root)["drowned"])

    def test_drowning_reported_without_collision(self):
        # 阈值设到 1.0：只有完全包含才算撞车，淹没仍然要报出来
        write_skill(self.root, "rich", desc="提取 表格 合并 批量 切片 加密 水印 校正")
        write_skill(self.root, "thin", desc="提取 表格 合并 批量 裁剪")
        report = collision.scan(self.root, threshold=1.0)
        self.assertEqual([], report["collisions"])
        self.assertEqual(0.8, report["drowned"][0]["ratio"])
        code, _, _ = run(["--root", self.root, "--threshold", "1"])
        self.assertEqual(0, code)


class ArgTests(unittest.TestCase):
    def test_missing_root_usage(self):
        code, _, err = run(
            ["--root", os.path.join(tempfile.gettempdir(), "definitely-not-here-xyz")]
        )
        self.assertEqual(2, code)
        self.assertIn("不是目录", err)

    def test_bad_threshold_usage(self):
        code, _, err = run(["--threshold", "1.5"])
        self.assertEqual(2, code)
        self.assertIn("0 到 1", err)

    def test_zero_min_shared_usage(self):
        code, _, err = run(["--min-shared", "0"])
        self.assertEqual(2, code)


class FixtureTests(unittest.TestCase):
    HERE = os.path.dirname(os.path.abspath(__file__))

    def test_collide_fixture_exits_one(self):
        code, out, _ = run(["--root", os.path.join(self.HERE, "fixtures", "collide")])
        self.assertEqual(1, code)
        self.assertIn("pdf-extract", out)

    def test_clean_fixture_exits_zero(self):
        code, out, _ = run(["--root", os.path.join(self.HERE, "fixtures", "clean")])
        self.assertEqual(0, code)
        self.assertIn("互抢装载位 0 对", out)


if __name__ == "__main__":
    unittest.main()
