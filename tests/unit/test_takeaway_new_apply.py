"""data/ 顶层新增一键处理：源码插入 / 基线写入 / ask_owner 不自动碰（纯 tmp 目录）"""
from __future__ import annotations

import ast
import json
import os
import shutil

import pytest

from agent.subagent import takeaway_catalog as cat


def _mk_repo(tmp_path):
    root = str(tmp_path)
    os.makedirs(os.path.join(root, "config"), exist_ok=True)
    with open(os.path.join(root, "config", "takeaway_data_top_level.json"),
              "w", encoding="utf-8") as fh:
        json.dump({"format": cat.DATA_TOP_LEVEL_FORMAT, "fold": "digits",
                   "names": []}, fh)
    for rel in ("data/tmp_noise_a/x.log", "data/biz_b/y.json",
                "data/code_c/z.py"):
        path = os.path.join(root, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(b"{}")
    os.makedirs(os.path.join(root, "data", "empty_d"), exist_ok=True)
    return root


def test_render_只插一次且语法可解析():
    src = 'DATA_NEVER = (\n    "data/logs",\n)\n'
    once = cat.render_data_never_source(src, ["tmp_noise_a"])
    assert '"data/tmp_noise_a"' in once
    ast.parse(once)
    twice = cat.render_data_never_source(once, ["tmp_noise_a"])
    assert twice == once




def test_render_再插一个新名字不重复注释头():
    """2026-12-10 实伤：每处理一批新名字就多插一行「2026-12-09 新增盘点…」注释。

    幂等性不能只测"同一个名字插两次"（那被 existing 过滤掉了），要测**不同名字的第二次插入**。
    """
    src = 'DATA_NEVER = (\n    "data/logs",\n)\n'
    once = cat.render_data_never_source(src, ["tmp_noise_a"])
    twice = cat.render_data_never_source(once, ["tmp_noise_b"])
    assert '"data/tmp_noise_b"' in twice
    header = '2026-12-09 新增盘点一键处理'
    assert twice.count(header) == 1, "注释头只该出现一次（重复即说明插入不是幂等的）"
    ast.parse(twice)


def test_render_拒绝路径穿越():
    with pytest.raises(cat.SelectionError) as ei:
        cat.render_data_never_source("DATA_NEVER = ()\n", ["../etc"])
    assert ei.value.code == "E_TAKEAWAY_BAD_ITEM"


def test_apply_落地_noise_与_baseline_不碰_ask_owner(tmp_path):
    root = _mk_repo(tmp_path)
    tmpcat = os.path.join(root, "catalog_copy.py")
    shutil.copyfile(cat.__file__, tmpcat)
    res = cat.apply_new_top_level(
        root, ["tmp_noise_a", "biz_b"], catalog_path=tmpcat,
        baseline_path=os.path.join(root, "config", "takeaway_data_top_level.json"),
        update_memory=False, verify=False)
    assert res["data_never"] == ["tmp_noise_a"]
    assert res["baseline"] == ["biz_b"]
    assert set(res["needs_owner"]) == {"code_c", "empty_d"}
    src = open(tmpcat, encoding="utf-8").read()
    assert '"data/tmp_noise_a"' in src
    base = json.load(open(os.path.join(root, "config", "takeaway_data_top_level.json"),
                          encoding="utf-8"))
    assert base["names"] == ["biz_b"]
    assert "code_c" not in base["names"]


def test_apply_未知名字直接拒绝(tmp_path):
    root = _mk_repo(tmp_path)
    with pytest.raises(cat.SelectionError) as ei:
        cat.apply_new_top_level(root, ["not_real"], verify=False)
    assert ei.value.code == "E_TAKEAWAY_BAD_ITEM"


def test_apply_只剩_ask_owner_时要求拍板(tmp_path):
    root = _mk_repo(tmp_path)
    with pytest.raises(cat.SelectionError) as ei:
        cat.apply_new_top_level(root, ["code_c"], verify=False)
    assert ei.value.code == "E_TAKEAWAY_NEEDS_OWNER"

def test_impact_扫描上限_不让目录页被大树拖死(tmp_path):
    root = str(tmp_path)
    base = os.path.join(root, "data", "big_new")
    os.makedirs(base)
    for i in range(cat.NEW_IMPACT_MAX_FILES + 5):
        with open(os.path.join(base, "f%04d.bin" % i), "wb") as fh:
            fh.write(b"x")
    imp = cat.new_top_level_impact(root, "big_new")
    assert imp["files"] == cat.NEW_IMPACT_MAX_FILES
    assert imp["truncated"] is True

