#!/usr/bin/env python3
"""离线包自检 —— 回答「这个包在**这台**机器上能不能装」（目标机 / CI 都能跑）

【为什么单独一个入口】
    scripts/build_offline_pack.py 是**构建侧**（联网机，会 pip download）；本脚本是
    **消费侧**：零网络、零安装，只读包内文件 + 比对校验和 + 比对目标解释器/平台，
    把"缺什么、坏在哪、这台机器匹不匹配"一次说清。装不上的时候不要让人去读 pip 报错猜。

【它检查什么（逐条都要过）】
    ① 包清单 pack_manifest.json 在不在、格式版本认不认识；
    ② bundle.json / requirements.lock 的 sha256 与清单一致（防半包、防改包）；
    ③ wheelhouse 逐文件与 wheelhouse_manifest.json 的 sha256 一致（防截断）；
    ④ 覆盖度：bundle 声明的依赖哪些没进 wheelhouse（逐条给名字）；
    ⑤ 目标匹配：包面向的 Python / 平台与本机是否一致（不匹配只警告，--strict-target 才失败）；
    ⑥ 构建时的「离线可装自证」状态（ok / failed / skipped，原样转述，不美化）。

用法：
    python scripts/verify_offline_pack.py --pack demo-verify.tar.gz
    python scripts/verify_offline_pack.py --pack out/demo-verify --json
    python scripts/verify_offline_pack.py --pack demo-verify.tar.gz --strict-target

退出码：0 可用；2 不是包/参数错；6 缺件或损坏；7 目标不匹配（仅 --strict-target）。
"""
from __future__ import annotations

import argparse
import json
import os
import sys


if os.path.dirname(os.path.dirname(os.path.abspath(__file__))) not in sys.path:  # pragma: no cover
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="离线包自检（零网络、零安装）")
    parser.add_argument("--pack", required=True, help="离线包 tar.gz 或已解包目录")
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    parser.add_argument("--strict-target", action="store_true",
                        help="目标 Python/平台不匹配即失败（默认只警告）")
    return parser


def _human(result):
    target = result.get("target") or {}
    lines = [
        "== 离线包自检 ==",
        "结果    : %s%s" % ("可用" if result.get("ok") else "不可用",
                          "" if result.get("ok") else "（%s）" % (result.get("code") or "?")),
        "包      : %s（格式版本 %s，构建于 %s）" % (result.get("name") or "?",
                                                   result.get("format") or "?",
                                                   result.get("built_at") or "?"),
        "目标    : Python %s / %s / ABI %s" % (target.get("python") or "?",
                                              target.get("platform") or "?",
                                              target.get("abi") or "?"),
        "wheel   : %s 个 / %.1f MB" % (result.get("wheels") or 0,
                                       (result.get("bytes") or 0) / (1024.0 * 1024.0)),
        "覆盖    : 声明 %s 条 / 已覆盖 %s / 缺 %s" % (result.get("declared") or 0,
                                                    result.get("covered") or 0,
                                                    len(result.get("missing") or [])),
        "自证    : %s" % (result.get("verified_offline") or "unknown"),
        "本机匹配: %s" % ("是" if result.get("target_match") else "否"),
    ]
    if result.get("detail"):
        lines.append("说明    : %s" % result["detail"])
    if result.get("missing"):
        lines.append("缺件    : %s" % ", ".join(result["missing"]))
    if result.get("corrupt"):
        lines.append("损坏    : %s" % ", ".join(result["corrupt"]))
    for warning in result.get("warnings") or []:
        lines.append("警告    : %s" % warning)
    return "\n".join(lines)


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    from agent.subagent.offline_pack import verify_pack_archive, verify_pack_dir

    path = str(args.pack or "").strip()
    if os.path.isdir(path):
        result = verify_pack_dir(path, strict_target=args.strict_target)
    elif os.path.isfile(path):
        result = verify_pack_archive(path, strict_target=args.strict_target)
    else:
        print("包不存在：%s" % path, file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(_human(result))
    if result.get("ok"):
        return 0
    if result.get("code") == "E_PACK_TARGET_MISMATCH":
        return 7
    if result.get("code") in ("E_PACK_MANIFEST_MISSING", "E_PACK_MANIFEST_INVALID",
                              "E_PACK_NOT_A_DIR", "E_PACK_NOT_BUILT",
                              "E_PACK_BAD_ARCHIVE"):
        return 2
    return 6


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
