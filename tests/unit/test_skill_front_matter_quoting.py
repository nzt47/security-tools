"""技能 front matter 必须能被自家解析器读回（2026-12-05 实伤）

背景：摄取写 skill.md 时把 description 裸写成 `description: {文本}`。描述里出现 `": "`
（例如 "Use when: (1) a command fails"）时整段 front matter 变成非法 YAML ⇒
`_split_front_matter` 报 ScannerError 并**返回空 meta** ⇒ 文件轨索引跳过该技能 ⇒
双轨检查报「孤儿」、能力卡里也看不到它（实例：data/skills_repo/self-improving-agent/skill.md）。

判据：写入方产出的 front matter，用**同一个解析器**读回来必须零 warning、字段逐字一致。
"""
from agent.ingestion.drafts import _skill_front_matter
from agent.ingestion.models import NormalizedSkill
from agent.skills_mgmt.claude_import import _split_front_matter
from agent.skills_mgmt.transform.learning import _front_matter as learning_front_matter


TRICKY = 'Use when: (1) a command fails unexpectedly, (2) user says "no, that\'s wrong" — then log it.'


class TestIngestionFrontMatter:
    def _skill(self, description=TRICKY):
        return NormalizedSkill(id="self-improving-agent", name='自我改进 "v2"',
                               description=description, body="# body\n",
                               author="yunshu-ingestion", category="ingested",
                               source="ingestion:openclaw", tags=["ingested", "openclaw"],
                               version="3.0.10")

    def test_description_with_colon_and_quotes_round_trips(self):
        text = _skill_front_matter(self._skill())
        meta, _body, warnings = _split_front_matter(text)
        assert warnings == []
        assert meta["description"] == TRICKY[:200]
        assert meta["name"] == '自我改进 "v2"'
        assert meta["id"] == "self-improving-agent"
        assert meta["version"] == "3.0.10"

    def test_newlines_are_flattened(self):
        text = _skill_front_matter(self._skill("第一行\n第二行: 带冒号"))
        meta, _body, warnings = _split_front_matter(text)
        assert warnings == []
        assert meta["description"] == "第一行 第二行: 带冒号"

    def test_plain_description_still_parses(self):
        text = _skill_front_matter(self._skill("普通描述"))
        meta, _body, warnings = _split_front_matter(text)
        assert warnings == [] and meta["description"] == "普通描述"


class TestLearningFrontMatter:
    def test_description_with_colon_round_trips(self):
        text = learning_front_matter(skill_id="learn_x", name="学习: 技能",
                                     description="Use when: user corrects you",
                                     tags=["a"], version="0.1.0", source="session:1")
        meta, _body, warnings = _split_front_matter(text)
        assert warnings == []
        assert meta["description"] == "Use when: user corrects you"
        assert meta["name"] == "学习: 技能"
