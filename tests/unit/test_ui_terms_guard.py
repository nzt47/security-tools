# -*- coding: utf-8 -*-
"""退役词守卫（ui_terms_guard）—— 单测

## 这个文件防的是什么

2026-10-31 改导航名时只改了一层：卡片、帮助、评审页标题都留着旧词，
同一个入口在界面上三套叫法。补上守卫之后，风险换成另一种形态：
**守卫自己写错**（把注释里的词算成命中 ⇒ 天天噪音；或把字符串里的词漏掉 ⇒ 假绿）。
所以这里锁四件事：

1. 禁词表只从术语表读，缺标记块要**明确报错**（不能静默变成"没有禁词"）；
2. 剥注释要认字符串：http://x 里的 // 不许被当注释吃掉后半行（那是典型假绿）；
3. 命中判定：注释里的旧词不算，字符串/JSX 里的旧词要算；长子串命中后遮蔽，
   不许「吞噬生成的草稿」再额外算一次「吞噬」；
4. 扫描范围：只扫 .ts/.tsx，排除 *.test.tsx（用例名不是用户可见文案）。
"""
from __future__ import annotations

from scripts.audit import ui_terms_guard as G


def test_禁词表只从术语表读且按词长降序(tmp_path):
    md = tmp_path / "术语表.md"
    md.write_text(
        "# x\n\n<!-- terms:forbidden -->\n"
        "| 退役词 | 替换为 | 生效日期 |\n|---|---|---|\n"
        "| 吞噬 | 能力获取 | 2026-10-31 |\n"
        "| 吞噬生成的草稿 | 能力获取生成的草稿 | 2026-12-10 |\n"
        "<!-- /terms:forbidden -->\n", encoding="utf-8")
    rows = G.load_forbidden(str(md))
    assert [r[0] for r in rows] == ["吞噬生成的草稿", "吞噬"]  # 长的在前
    assert rows[0][1] == "能力获取生成的草稿"


def test_缺标记块要报错而不是当成没有禁词(tmp_path):
    md = tmp_path / "空的.md"
    md.write_text("# 没有标记块\n", encoding="utf-8")
    try:
        G.load_forbidden(str(md))
    except ValueError as exc:
        assert "terms:forbidden" in str(exc)
    else:
        raise AssertionError("缺标记块必须报错")


def test_剥注释但保留字符串里的内容():
    src = 'const a = 1; // 吞噬\nconst u = "http://x/吞噬";\n/* 吞噬\n 吞噬 */\nconst b = "吞噬";'
    out = G.strip_comments(src)
    assert "// 吞噬" not in out          # 行注释被抹掉
    assert "/*" not in out               # 块注释被抹掉
    assert out.count("吞噬") == 2        # 字符串里的两个还在
    assert "http://x/吞噬" in out        # URL 没被吃掉


def test_命中判定_注释不算_字符串与JSX算_且长子串只报一次():
    forbidden = [("吞噬生成的草稿", "能力获取生成的草稿", "2026-12-10"),
                 ("吞噬", "能力获取", "2026-10-31")]
    text = '// 吞噬\nexport const A = () => <div>吞噬生成的草稿</div>\n'
    clean = G.strip_comments(text)
    hits = G.scan_text(clean, forbidden)
    assert [h["term"] for h in hits] == ["吞噬生成的草稿"]   # 只报长的那条
    assert hits[0]["line"] == 2
    assert hits[0]["replacement"] == "能力获取生成的草稿"


def test_只扫ts与tsx_且排除用例文件(tmp_path):
    src = tmp_path / "src"
    (src / "pages").mkdir(parents=True)
    (src / "pages" / "a.tsx").write_text("export const A = '吞噬'", encoding="utf-8")
    (src / "pages" / "a.test.tsx").write_text("it('吞噬', () => 1)", encoding="utf-8")
    (src / "pages" / "a.md").write_text("吞噬", encoding="utf-8")
    files = [f.replace("\\", "/").rsplit("/", 1)[-1] for f in G.iter_sources(str(src))]
    assert files == ["a.tsx"]


def test_真实术语表可读且映射合法():
    """判据放在"映射是否合法"上，不逐字钉某个替换值 —— 替换值会被产品口径微调
    （例：本机能力获取源 → 能力获取源，因为 7 字在窄列折行），钉死它只会让用例
    跟着改文案一起红，反而掩盖真正的错误。
    """
    rows = G.load_forbidden()
    mapping = {t: r for t, r, _ in rows}
    assert mapping.get("吞噬") == "能力获取"      # 主映射是稳定的
    assert "本机可吞噬源" in mapping               # 关键短语必须登记
    assert mapping["本机可吞噬源"]                 # 且必须有替换
    assert len(rows) >= 5
    # 替换值自身不许再含退役词（否则"改了等于没改"，这是这类映射最常见的错）
    terms = set(mapping)
    for term, repl in mapping.items():
        for other in terms:
            if other == term:
                continue
            assert other not in repl, "替换值 %r 里仍含退役词 %r（%r）" % (repl, other, term)


def test_页面说明标题里的旧名要红_正文历史陈述不扫(tmp_path):
    """H1 是"这页在哪"的现行坐标 ⇒ 写旧桶名就是错的；正文写"重组前"是历史，不该判红"""
    docs = tmp_path / "页面说明"
    docs.mkdir()
    (docs / "bad.md").write_text(
        "# 经验库（治理与运营 → 业务看板）\n\n"
        "> 2026-11-21 重构前，这是「治理与运营」桶里的五个独立叶子。\n", encoding="utf-8")
    (docs / "ok.md").write_text("# 经验库（观测（只读） → 业务看板）\n", encoding="utf-8")
    rows = [("治理与运营", "观测（只读）/ 操作（可改）", "2026-10-31")]
    hits = G.scan_doc_titles(str(docs), rows)
    assert len(hits) == 1, hits
    assert hits[0]["file"].endswith("bad.md")
    assert hits[0]["scope"] == "doc-title"


def test_真实仓库当前是干净的():
    """与 ui:check 里的同一条判据：仓库现在没有用户可见的退役词。"""
    report = G.run()
    assert report["ok"] is True, [f["file"] + ":" + str(f["line"]) + f["term"] for f in report["findings"]]
