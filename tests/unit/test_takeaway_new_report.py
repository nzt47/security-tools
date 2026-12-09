"""takeaway_new_report：无 LLM 归类规则（只测纯逻辑，不依赖本机产物）"""
from __future__ import annotations

import json
import os

from scripts import takeaway_new_report as rep


def test_classify_noise_family():
    for name in ("logs", "tmp_export", "cache_v2", "_probe", "junit_x", "backups"):
        assert rep.classify(name, {"files": 3, "has_code": False}) == "noise"


def test_classify_baseline_business_name():
    assert rep.classify("audio_new", {"files": 2, "has_code": False}) == "baseline"


def test_classify_ask_owner_on_code_or_empty():
    assert rep.classify("my_module", {"files": 1, "has_code": True}) == "ask_owner"
    assert rep.classify("empty_dir", {"files": 0, "has_code": False}) == "ask_owner"


def _mk_root(tmp_path, names):
    root = str(tmp_path)
    os.makedirs(os.path.join(root, "data"), exist_ok=True)
    os.makedirs(os.path.join(root, "config"), exist_ok=True)
    with open(os.path.join(root, "config", "takeaway_data_top_level.json"),
              "w", encoding="utf-8") as fh:
        json.dump({"format": "yunshu.takeaway.data_top_level.v1", "fold": "digits",
                   "names": []}, fh)
    for name in names:
        os.makedirs(os.path.join(root, "data", name), exist_ok=True)
        with open(os.path.join(root, "data", name, "a.bin"), "wb") as fh:
            fh.write(b"x" * 10)
    return root


def test_build_report_buckets_and_impact(tmp_path):
    root = _mk_root(tmp_path, ["weird_logs_2026", "audio_new"])
    doc = rep.build_report(root)
    rows = {r["name"]: r for r in doc["data_top_level"]["new"]}
    assert rows["weird_logs_2026"]["suggestion"] == "noise"
    assert rows["audio_new"]["suggestion"] == "baseline"
    assert rows["audio_new"]["files"] == 1
    assert rows["audio_new"]["bytes"] == 10
    assert doc["data_top_level"]["counts"] == {"noise": 1, "baseline": 1, "ask_owner": 0}


def test_render_mentions_each_new_name(tmp_path):
    root = _mk_root(tmp_path, ["tmp_x"])
    text = rep.render(rep.build_report(root))
    assert "data/tmp_x" in text
    assert "DATA_NEVER" in text
