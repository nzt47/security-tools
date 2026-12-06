"""仓库级离线包脚本（build_repo_offline_pack）单测（2026-12-06）

只测纯函数（解析 requirements / 替换 bundle 段），不联网、不下载。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import build_repo_offline_pack as R  # noqa: E402


def test_requirements_items解析版本并跳过注释与选项(tmp_path):
    req = tmp_path / "requirements.txt"
    req.write_text(
        "# 注释\n"
        "flask==3.0.0\n"
        "requests>=2,<3 ; python_version > '3'\n"
        "-r other.txt\n"
        "GPUtil==1.4.0\n"
        "requests>=2,<3\n", encoding="utf-8")
    items = R.requirements_items(req)
    by = {i["name"].lower(): i for i in items}
    assert by["flask"]["required"] == "==3.0.0"
    assert by["gputil"]["required"] == "==1.4.0"
    spec = by["requests"]["required"]
    assert ">=2" in spec and "<3" in spec, "marker 不进 specifier（SpecifierSet 会归一顺序）"
    assert len([i for i in items if i["name"].lower() == "requests"]) == 1, "同包去重"


def test_build_bundle只替换环境与身份(tmp_path):
    template = tmp_path / "bundle.json"
    template.write_text(json.dumps({
        "schema_version": 2,
        "bundle_id": "old",
        "identity": {"name": "old", "tags": []},
        "assembly": {"role": {"template": "x"}},
        "environment": {"items": [{"name": "old"}], "counts": {"declared": 1}},
    }), encoding="utf-8")
    doc = R.build_bundle(template, [{"name": "flask", "required": "==3.0.0"}])
    assert doc["identity"]["name"] == "repo-requirements"
    assert doc["bundle_id"] == "repo-requirements"
    assert doc["environment"]["source"] == "requirements.txt"
    assert doc["environment"]["items"][0]["name"] == "flask"
    assert doc["environment"]["counts"]["declared"] == 1
    assert doc["assembly"] == {"role": {"template": "x"}}, "其余段逐字保留"


def test_找不到模板时返回_none(tmp_path):
    assert R.find_template(str(tmp_path / "nope.json")) is None
