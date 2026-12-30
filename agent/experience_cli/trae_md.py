# -*- coding: utf-8 -*-
"""Trae SOLO CN 导出 Markdown -> DSH 形状工具记录（经验提炼）。

实测工具口径（2026-12-30，桌面「trae会话」1265 文件 / 182,074 次调用）：
  - 写/改：Write / write_to_file / edit_file_fast_apply / write_refactor_output / write_to_product_document
    -> write；Edit / SearchReplace(old_str/new_str) -> edit；DeleteFile(file_paths[]) -> delete；
  - 命令：Shell / RunCommand / run_command -> pwsh；结果 JSON 的 data.exit_code（0 成功/非 0 失败）、
    data.status（Running/Exited/completed）与顶层 status（success/running/failed）决定 isError；
  - 异步命令：RunCommand 返回 command_id，后续 CheckCommandStatus 的终止结果回填到原命令 callId；
  - finish 的 summary 是用户可见回答（会话导入用），不进经验工具流；
  - Exec {code} 是 JS 代码执行（无逐文件 diff），不进经验；
  - 脱敏/硬阻断/截断/去重/verified 全复用 extract()，本模块只做“形状规范化”。
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional, Tuple

from agent import trae_markdown as _md

_WRITE_NAMES = {"write", "write_to_file", "edit_file_fast_apply", "write_refactor_output",
                "write_to_product_document"}
_EDIT_NAMES = {"edit", "searchreplace"}
_COMMAND_NAMES = {"shell", "runcommand", "run_command"}
_CHECK_NAMES = {"checkcommandstatus", "check_command_status"}
_SKIP_NAMES = {"finish", "todowrite", "compactfake", "no_need_execute", "stopcommand",
               "stop_command", "exec", "edit_file_rename", "taskupdate", "taskcreate",
               "tasklist", "taskget", "entermodeplan", "notifyuser", "replyuser"}


def _command_text(args: Dict[str, Any]) -> str:
    base = str(args.get("command") or "")
    extra = args.get("args")
    if isinstance(extra, str):
        base = (base + " " + extra).strip()
    elif isinstance(extra, list):
        base = (base + " " + " ".join(str(x) for x in extra)).strip()
    return base


def _norm_call(name: str, args: Dict[str, Any]) -> List[Tuple[str, Dict[str, Any]]]:
    """导出工具名 + 参数 -> [(规范化名字, 规范化参数)]（DeleteFile 拆成多个 delete）。"""
    low = name.lower()
    if low in _SKIP_NAMES:
        return []
    if low in _WRITE_NAMES:
        fp = args.get("file_path") or args.get("filename") or args.get("path") or ""
        return [("write", {"file_path": fp, "content": args.get("content") or ""})] if fp else []
    if low in _EDIT_NAMES:
        fp = args.get("file_path") or args.get("path") or ""
        if low == "searchreplace":
            old, new = args.get("old_str"), args.get("new_str")
        else:
            old, new = args.get("old_string"), args.get("new_string")
        return [("edit", {"file_path": fp, "old_string": old or "", "new_string": new or ""})] if fp else []
    if low == "deletefile":
        paths = args.get("file_paths")
        if isinstance(paths, str):
            paths = [paths]
        out: List[Tuple[str, Dict[str, Any]]] = []
        for p in (paths or []):
            if p:
                out.append(("delete", {"file_path": str(p)}))
        return out
    if low in _COMMAND_NAMES:
        return [("pwsh", {"command": _command_text(args), "cwd": args.get("cwd") or ""})]
    if low in _CHECK_NAMES:
        return [("check_command_status", dict(args))]
    return [(low, dict(args))]


def _terminal_error(name: str, res: Any) -> Optional[bool]:
    """工具结果 -> True(失败)/False(成功)/None(未终止/无法判定)。"""
    if not isinstance(res, dict):
        return None
    top = str(res.get("status") or "").strip().lower()
    data = res.get("data") if isinstance(res.get("data"), dict) else {}
    if top in ("running", "pending", "queued"):
        return None
    if top in ("failed", "error", "timeout"):
        return True
    if name == "pwsh":
        dst = str(data.get("status") or "").strip().lower()
        if dst == "running":
            return None
        code = data.get("exit_code")
        if isinstance(code, int) and not isinstance(code, bool):
            return code != 0
        return None
    code = data.get("exit_code")
    if isinstance(code, int) and not isinstance(code, bool):
        return code != 0
    return top not in ("success", "")


def _result_dict(res: Any) -> Optional[Dict[str, Any]]:
    return res if isinstance(res, dict) else None


def _common_cwd(paths: List[str], fallback: str = "") -> str:
    ps = [p for p in paths if p and (os.path.isabs(p) or (len(p) > 2 and p[1] == ":"))]
    if len(ps) == 1:
        return os.path.dirname(ps[0])
    if ps:
        try:
            common = os.path.commonpath(ps)
        except ValueError:
            return fallback
        if common in ps:
            common = os.path.dirname(common)
        if len(common) > 3:
            return common
    return fallback


def trae_records(path: str) -> List[Dict[str, Any]]:
    """读一个 Trae 导出 md，产出 DSH 形状记录（session/user/message/tool/call/tool/result）。"""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError:
        return []
    if not _md.is_trae_export(text):
        return []
    messages = _md.parse_messages(text)
    records: List[Dict[str, Any]] = []
    seq = 0
    turn = 0
    fallback_cwd = ""
    change_paths: List[str] = []
    cmd_to_call: Dict[str, str] = {}
    for mi, msg in enumerate(messages):
        stamp = _md.timestamp_ms(msg.get("timestamp") or "")
        base = {"time": stamp} if stamp is not None else {}
        if msg["role"] == "user":
            turn += 1
            body = _md.visible_text("user", msg["content"])
            if body:
                seq += 1
                records.append({"type": "user/message", "seq": seq, **base, "data": {
                    "content": body, "source": {"kind": "user"}}})
            continue
        calls = _md.parse_tools(msg["content"])
        for ci, tool in enumerate(calls):
            raw_name = str(tool.get("name") or "")
            args = tool.get("args") if isinstance(tool.get("args"), dict) else {}
            norm = _norm_call(raw_name, args)
            if not norm:
                continue
            res = _result_dict(tool.get("result"))
            for si, (name, nargs) in enumerate(norm):
                call_id = "t%d:%d:%d" % (mi, ci, si)
                data0 = (res or {}).get("data") if isinstance((res or {}).get("data"), dict) else {}
                if name == "check_command_status":
                    cid0 = str(nargs.get("command_id") or data0.get("command_id") or "")
                    orig = cmd_to_call.get(cid0)
                    if not orig:
                        continue
                    err = _terminal_error("pwsh", res)
                    if err is not None:
                        seq += 1
                        records.append({"type": "tool/result", "seq": seq, **base, "data": {
                            "turn": turn, "message": {"source": {"kind": "tool", "callId": orig},
                            "content": [{"type": "text", "isError": bool(err)}]}}})
                    continue
                cmd_id = str(data0.get("command_id") or "")
                if name == "pwsh" and cmd_id:
                    cmd_to_call[cmd_id] = call_id
                seq += 1
                records.append({"type": "tool/call", "seq": seq, **base, "data": {
                    "turn": turn, "callId": call_id, "name": name,
                    "arguments": json.dumps(nargs, ensure_ascii=False)}})
                if name in ("write", "edit", "delete"):
                    fp = str(nargs.get("file_path") or "")
                    if fp:
                        change_paths.append(fp)
                if name == "pwsh" and not fallback_cwd:
                    fallback_cwd = str(nargs.get("cwd") or "")
                err = _terminal_error(name, res)
                if err is not None:
                    seq += 1
                    records.append({"type": "tool/result", "seq": seq, **base, "data": {
                        "turn": turn, "message": {"source": {"kind": "tool", "callId": call_id},
                        "content": [{"type": "text", "isError": bool(err)}]}}})
    cwd = _common_cwd(change_paths, fallback_cwd)
    if cwd:
        records.insert(0, {"type": "session", "cwd": cwd})
    return records


__all__ = ["trae_records"]
