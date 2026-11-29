#!/usr/bin/env python
"""每日回归失败定性：直接读 junit 产物，不打日志。

【为什么】test.yml 的失败日志接口经常被 GitHub 的 log 流中断（2026-11-30 两次都是
"failed to get run log: stream error"），而 junit 产物里每个 testcase 都带
failure / error 节点 —— **唯一失败是哪一条**一读就知道，比 grep 几十 MB 日志快得多。
2026-11-30 就是靠它把"windows 腿天天红"定性成单条用例的。

用法（默认只看，不改任何东西）：

    python scripts/audit/daily_regression_triage.py                 # 最近一次 test.yml run
    python scripts/audit/daily_regression_triage.py --run 46249742417
    python scripts/audit/daily_regression_triage.py --json          # 机读（给看板/脚本用）

退出码：0 = 没有失败 job；1 = 有失败（已逐条列出）；2 = gh / 产物不可用。
"""
from __future__ import annotations

import argparse
import io
import json
import subprocess
import sys
import zipfile
from typing import Any, Dict, Iterable, List, Optional
from xml.etree import ElementTree

#: 只看这个 workflow（每日回归 = test.yml，与 ci.yml 同名但文件不同）
WORKFLOW_FILE = "test.yml"
#: 单元测试产物名前缀（test-results-unit-<os>-py<ver>）
UNIT_ARTIFACT_PREFIX = "test-results-unit-"


# ── 纯函数（无 IO；单测打这里）─────────────────────────────
def pick_unit_artifacts(artifacts: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """挑出单元测试的 junit 产物（按名字排序：windows / ubuntu 各自一份）。"""
    picked = [
        a for a in (artifacts or [])
        if str(a.get("name") or "").startswith(UNIT_ARTIFACT_PREFIX)
    ]
    return sorted(picked, key=lambda a: str(a.get("name") or ""))


def parse_junit_failures(xml_text: str) -> Dict[str, Any]:
    """解析一份 junit XML：返回 {total, failures:[{classname,name,kind,message}]}。

    message 只保留第一行（完整 traceback 在产物里，报告不重复搬运）。
    """
    root = ElementTree.fromstring(xml_text)
    cases = list(root.iter("testcase"))
    failures: List[Dict[str, Any]] = []
    for case in cases:
        for child in case:
            if child.tag not in ("failure", "error"):
                continue
            message = (child.get("message") or child.text or "").strip()
            failures.append({
                "classname": case.get("classname") or "",
                "name": case.get("name") or "",
                "kind": child.tag,
                "message": message.splitlines()[0][:200] if message else "",
            })
    return {"total": len(cases), "failures": failures}


def summarize(per_artifact: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """把多份产物汇总成一份可打印/可机读的报告。"""
    rows: List[Dict[str, Any]] = []
    total = 0
    for artifact_name, parsed in (per_artifact or {}).items():
        total += int(parsed.get("total") or 0)
        for failure in parsed.get("failures") or []:
            rows.append(dict(failure, artifact=artifact_name))
    return {
        "artifacts": sorted((per_artifact or {})),
        "total_cases": total,
        "failures": rows,
        "failed": bool(rows),
    }


def format_report(report: Dict[str, Any], *, run: Optional[Dict[str, Any]] = None) -> str:
    lines: List[str] = ["== 每日回归失败定性（junit 产物）=="]
    if run:
        lines.append("run            : %s  %s  %s" % (
            run.get("databaseId") or run.get("id") or "-",
            str(run.get("headSha") or "")[:9],
            run.get("conclusion") or run.get("status") or ""))
        lines.append("workflow       : %s" % (run.get("workflowName") or WORKFLOW_FILE))
    lines.append("产物 / 用例数  : %s / %d" % (", ".join(report.get("artifacts") or []) or "-",
                                                int(report.get("total_cases") or 0)))
    if not report.get("failed"):
        lines.append("结论           : 没有失败用例（junit 里 0 条 failure/error）")
        return "\n".join(lines)
    lines.append("失败用例（%d 条）：" % len(report["failures"]))
    for row in report["failures"]:
        lines.append("  [%s] %s::%s" % (row.get("artifact"), row.get("classname"), row.get("name")))
        if row.get("message"):
            lines.append("       %s" % row["message"])
    return "\n".join(lines)


# ── gh 侧（薄封装）───────────────────────────────────────
def _gh(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["gh", *args], capture_output=True)


def _gh_json(*args: str) -> Dict[str, Any]:
    proc = subprocess.run(["gh", *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout or "gh 调用失败").strip()[:300])
    return json.loads(proc.stdout or "{}")


def latest_run() -> Dict[str, Any]:
    rows = _gh_json("run", "list", "--workflow", WORKFLOW_FILE, "--limit", "1",
                    "--json", "databaseId,headSha,status,conclusion,workflowName")
    data = rows if isinstance(rows, list) else []
    if not data:
        raise RuntimeError("没有找到 %s 的 run" % WORKFLOW_FILE)
    return data[0]


def run_detail(run_id: int) -> Dict[str, Any]:
    return _gh_json("run", "view", str(run_id), "--json",
                    "databaseId,headSha,status,conclusion,workflowName,jobs")


def list_artifacts(run_id: int) -> List[Dict[str, Any]]:
    data = _gh_json("api", "repos/{owner}/{repo}/actions/runs/%d/artifacts" % run_id)
    return list(data.get("artifacts") or [])


def read_artifact_junit(artifact: Dict[str, Any]) -> Optional[str]:
    """下载一份 artifact（zip）并返回其中的 junit XML 文本；失败回 None。"""
    url = str(artifact.get("archive_download_url") or "")
    if not url:
        return None
    proc = _gh("api", url)
    if proc.returncode != 0 or not proc.stdout:
        return None
    try:
        archive = zipfile.ZipFile(io.BytesIO(proc.stdout))
    except zipfile.BadZipFile:
        return None
    for name in archive.namelist():
        if name.endswith(".xml"):
            try:
                return archive.read(name).decode("utf-8", "replace")
            except KeyError:
                continue
    return None


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="每日回归失败定性（读 junit 产物）")
    parser.add_argument("--run", type=int, default=0, help="run id（默认最近一次 %s）" % WORKFLOW_FILE)
    parser.add_argument("--json", action="store_true", help="机读输出")
    args = parser.parse_args(argv)

    try:
        run = run_detail(args.run) if args.run else latest_run()
        if args.run and not run.get("databaseId"):
            run["databaseId"] = args.run
        artifacts = list_artifacts(int(run.get("databaseId") or args.run))
    except RuntimeError as exc:
        print("gh 不可用：%s" % exc, file=sys.stderr)
        return 2

    per_artifact: Dict[str, Dict[str, Any]] = {}
    for artifact in pick_unit_artifacts(artifacts):
        xml_text = read_artifact_junit(artifact)
        if xml_text is None:
            continue
        try:
            per_artifact[str(artifact.get("name"))] = parse_junit_failures(xml_text)
        except ElementTree.ParseError:
            continue
    report = summarize(per_artifact)
    if args.json:
        print(json.dumps({"run": {k: run.get(k) for k in
                                  ("databaseId", "headSha", "status", "conclusion", "workflowName")},
                          "report": report}, ensure_ascii=False, indent=2))
    else:
        print(format_report(report, run=run))
    return 1 if report["failed"] else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
