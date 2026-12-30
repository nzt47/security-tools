"""E4-5 会话导入：纯解析层（白名单格式 / 上限 / 指纹 / 预览）。"""
from __future__ import annotations

import io
import json
import zipfile

import pytest

from agent import session_import as si


def _bytes(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False).encode("utf-8")


def _deepseek(*convs) -> bytes:
    return _bytes(list(convs))


def _zip(files: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        for name, payload in files.items():
            archive.writestr(name, payload if isinstance(payload, bytes)
                            else str(payload).encode("utf-8"))
    return buf.getvalue()


class TestFormats:
    def test_deepseek_数组(self):
        doc = si.parse_upload(_deepseek({
            "id": "c1", "title": "编排讨论", "inserted_at": "2026-11-20T10:00:00Z",
            "messages": [
                {"role": "user", "content": "你好", "created_at": "2026-11-20T10:00:00Z"},
                {"role": "assistant", "content": "在", "created_at": "2026-11-20T10:00:05Z"},
            ],
        }), "export.json")
        assert doc["format"] == "deepseek.export.v1"
        assert doc["stats"]["files"] == 1 and doc["stats"]["messages"] == 2
        conv = doc["sessions"][0]
        assert conv["title"] == "编排讨论"
        assert [m["role"] for m in conv["messages"]] == ["user", "assistant"]
        assert conv["messages"][1]["timestamp"] == "2026-11-20T10:00:05Z"

    def test_yunshu_v1_单会话(self):
        doc = si.parse_upload(_bytes({
            "format": "yunshu.session.v1",
            "session": {"title": "往返", "created_at": "2026-11-27"},
            "messages": [{"role": "user", "content": "q"},
                         {"role": "assistant", "content": "a"}],
        }), "s.json")
        assert doc["format"] == "yunshu.session.v1"
        assert doc["sessions"][0]["created_at"] == "2026-11-27"
        assert len(doc["sessions"][0]["messages"]) == 2

    @pytest.mark.parametrize("key", ["conversations", "chats", "data", "items"])
    def test_容器键都接受(self, key):
        doc = si.parse_upload(_bytes({key: [{
            "title": "t", "messages": [{"role": "user", "content": "x"}]}]}), "c.json")
        assert doc["format"] == "deepseek.export.v1"
        assert doc["sessions"][0]["title"] == "t"

    def test_zip_内两种格式混装(self):
        payload = _zip({
            "a.json": _bytes({"format": "yunshu.session.v1",
                              "session": {"title": "云枢"},
                              "messages": [{"role": "user", "content": "1"}]}),
            "b.json": _bytes([{"title": "深度", "messages": [{"role": "user", "content": "2"}]}]),
            "readme.md": "忽略非 json",
        })
        doc = si.parse_upload(payload, "pack.zip")
        assert doc["format"] == "mixed" and len(doc["sessions"]) == 2
        assert doc["stats"]["files"] == 2


class TestRolesAndAliases:
    def test_角色别名与白名单(self):
        doc = si.parse_upload(_deepseek({
            "title": "别名",
            "messages": [
                {"message_role": "human", "text": "问"},
                {"message_role": "ai", "text": "答"},
                {"role": "system", "content": "提示词"},
                {"role": "tool", "content": "原始输出"},
                {"role": "user", "content": "   "},
            ],
        }), "a.json")
        conv = doc["sessions"][0]
        assert [m["role"] for m in conv["messages"]] == ["user", "assistant"]
        assert doc["stats"]["dropped_roles"] == 2
        assert doc["stats"]["dropped_empty"] == 1

    def test_正文是列表或字典(self):
        doc = si.parse_upload(_deepseek({
            "title": "多模态",
            "messages": [
                {"role": "user", "content": ["第一段", {"x": 1}, "第二段"]},
                {"role": "assistant", "content": {"text": "结构化正文"}},
            ],
        }), "a.json")
        bodies = [m["content"] for m in doc["sessions"][0]["messages"]]
        assert bodies == ["第一段\n第二段", "结构化正文"]

    def test_只有系统消息等于没会话(self):
        with pytest.raises(si.ImportFormatError) as exc:
            si.parse_upload(_deepseek({"title": "空", "messages": [
                {"role": "system", "content": "只有提示词"}]}), "a.json")
        assert exc.value.code == "no_sessions"


class TestTimestamps:
    @pytest.mark.parametrize("value,expected", [
        (1763623200, "2025-11-20T07:20:00+00:00"),
        (1763623200000, "2025-11-20T07:20:00+00:00"),
        ("1763623200", "2025-11-20T07:20:00+00:00"),
        ("2026-08-01", "2026-08-01"),
        ("2026-08-01 09:00:00", "2026-08-01 09:00:00"),
        ("不是时间", ""),
        ("", ""),
        (None, ""),
    ])
    def test_归一(self, value, expected):
        assert si._iso(value) == expected

    def test_消息时间戳透传_缺失为空(self):
        doc = si.parse_upload(_deepseek({"messages": [
            {"role": "user", "content": "a", "timestamp": "2026-08-01T00:00:00Z"},
            {"role": "assistant", "content": "b"},
        ]}), "a.json")
        assert [m["timestamp"] for m in doc["sessions"][0]["messages"]] == [
            "2026-08-01T00:00:00Z", ""]


class TestLimits:
    def test_正文超长截断并计数(self, monkeypatch):
        monkeypatch.setattr(si, "MAX_CONTENT_CHARS", 4)
        doc = si.parse_upload(_deepseek({"messages": [
            {"role": "user", "content": "0123456789"}]}), "a.json")
        assert doc["sessions"][0]["messages"][0]["content"] == "0123"
        assert doc["stats"]["truncated_messages"] == 1

    def test_单会话条数上限(self, monkeypatch):
        monkeypatch.setattr(si, "MAX_MESSAGES_PER_SESSION", 2)
        doc = si.parse_upload(_deepseek({"messages": [
            {"role": "user", "content": str(i)} for i in range(5)]}), "a.json")
        assert len(doc["sessions"][0]["messages"]) == 2
        assert doc["stats"]["capped_sessions"] == 1

    def test_会话数上限(self, monkeypatch):
        monkeypatch.setattr(si, "MAX_SESSIONS_PER_IMPORT", 1)
        doc = si.parse_upload(_deepseek(
            {"title": "a", "messages": [{"role": "user", "content": "1"}]},
            {"title": "b", "messages": [{"role": "user", "content": "2"}]},
        ), "a.json")
        assert len(doc["sessions"]) == 1
        assert doc["stats"]["truncated_sessions"] == 1

    def test_文件内重复指纹只留一份(self):
        same = {"title": "重复", "messages": [{"role": "user", "content": "同"}]}
        doc = si.parse_upload(_deepseek(dict(same), dict(same)), "a.json")
        assert len(doc["sessions"]) == 1
        assert doc["stats"]["duplicates_in_file"] == 1

    def test_标题默认与截断(self, monkeypatch):
        monkeypatch.setattr(si, "MAX_TITLE_CHARS", 3)
        doc = si.parse_upload(_deepseek({"title": "abcdef", "messages": [
            {"role": "user", "content": "x"}]}), "a.json")
        assert doc["sessions"][0]["title"] == "abc"
        doc2 = si.parse_upload(_deepseek({"messages": [{"role": "user", "content": "y"}]}), "a.json")
        assert doc2["sessions"][0]["title"] == "导入会话"


class TestFingerprintPreview:
    def test_指纹只看角色与正文(self):
        a = {"title": "甲", "messages": [{"role": "user", "content": "x"}]}
        b = {"title": "乙", "messages": [{"role": "user", "content": "x"}]}
        c = {"title": "甲", "messages": [{"role": "user", "content": "y"}]}
        assert si.fingerprint(a) == si.fingerprint(b)
        assert si.fingerprint(a) != si.fingerprint(c)
        assert len(si.fingerprint(a)) == 16

    def test_预览不回正文(self):
        doc = si.parse_upload(_deepseek({
            "title": "敏感正文", "messages": [
                {"role": "user", "content": "秘密内容", "timestamp": "2026-08-01T00:00:00Z"},
                {"role": "assistant", "content": "答复"}]}), "a.json")
        row = si.preview(doc)["sessions"][0]
        assert "秘密内容" not in json.dumps(row, ensure_ascii=False)
        assert row["messages"] == 2 and row["chars"] == 6
        assert row["first_ts"] == "2026-08-01T00:00:00Z" and row["duplicate"] is False

    def test_预览标记重复(self):
        doc = si.parse_upload(_deepseek({
            "messages": [{"role": "user", "content": "x"}]}), "a.json")
        known = {si.fingerprint(doc["sessions"][0])}
        body = si.preview(doc, known=known)
        assert body["duplicates"] == 1 and body["sessions"][0]["duplicate"] is True


class TestErrors:
    def test_空文件(self):
        with pytest.raises(si.ImportFormatError) as exc:
            si.parse_upload(b"", "a.json")
        assert exc.value.code == "empty_file"

    def test_后缀白名单(self):
        with pytest.raises(si.ImportFormatError) as exc:
            si.parse_upload(_bytes([]), "a.txt")
        assert exc.value.code == "unsupported_format"

    def test_坏_json(self):
        with pytest.raises(si.ImportFormatError) as exc:
            si.parse_upload(b"{not json", "a.json")
        assert exc.value.code == "bad_json"

    def test_无法识别的形状(self):
        with pytest.raises(si.ImportFormatError) as exc:
            si.parse_upload(_bytes({"foo": "bar"}), "a.json")
        assert exc.value.code == "unsupported_format"
        assert "yunshu.session.v1" in exc.value.detail

    def test_超过体积上限(self, monkeypatch):
        monkeypatch.setattr(si, "MAX_UPLOAD_BYTES", 4)
        with pytest.raises(si.ImportFormatError) as exc:
            si.parse_upload(b"12345", "a.json")
        assert exc.value.code == "too_large"

    def test_坏_zip(self):
        with pytest.raises(si.ImportFormatError) as exc:
            si.parse_upload(b"PK-not-really-a-zip", "a.zip")
        assert exc.value.code == "bad_zip"

    def test_zip_内没有_json(self):
        with pytest.raises(si.ImportFormatError) as exc:
            si.parse_upload(_zip({"a.md": "x"}), "a.zip")
        assert exc.value.code == "no_sessions"

    def test_zip_条目过多(self, monkeypatch):
        monkeypatch.setattr(si, "MAX_ZIP_ENTRIES", 1)
        payload = _zip({"a.json": _bytes([]), "b.json": _bytes([])})
        with pytest.raises(si.ImportFormatError) as exc:
            si.parse_upload(payload, "a.zip")
        assert exc.value.code == "too_many_files"

    def test_zip_内_json损坏(self):
        with pytest.raises(si.ImportFormatError) as exc:
            si.parse_upload(_zip({"a.json": "{"}), "a.zip")
        assert exc.value.code == "bad_json"


def _jsonl(*records) -> bytes:
    return ("\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n").encode("utf-8")


class TestDshJsonl:
    def test_dsh_v4_jsonl_只取人类与assistant正文(self):
        payload = _jsonl(
            {"type": "session", "version": 4, "id": "session-12345678", "createdAt": 1798370776999,
             "cwd": "C:\\work", "isSeeded": False, "delegationDepth": 0},
            {"type": "user/message", "seq": 0, "time": 1798370777030,
             "data": {"id": "u1", "role": "user", "content": [{"type": "text", "text": "人类提问"}],
                      "source": {"kind": "user"}}, "surfaceOp": "append"},
            {"type": "user/message", "seq": 1, "time": 1798370777031,
             "data": {"role": "user", "content": [{"type": "text", "text": "<system-reminder>上下文</system-reminder>"}],
                      "source": {"kind": "runtime-context"}}, "surfaceOp": "append"},
            {"type": "assistant/message", "seq": 2, "time": 1798370777032,
             "data": {"message": {"role": "assistant", "content": [
                 {"type": "text", "text": "回答正文"},
                 {"type": "tool-call", "id": "t1", "name": "run_code", "arguments": "{}"}]}}},
            {"type": "assistant/message", "seq": 3, "time": 1798370777033,
             "data": {"message": {"role": "assistant", "content": [
                 {"type": "tool-call", "id": "t2", "name": "run_code", "arguments": "{}"}]}}},
            {"type": "session/title", "seq": 4, "time": 1798370777034,
             "data": {"title": "DSH 标题", "messageSeqs": [], "source": {"kind": "user"}}},
        )
        doc = si.parse_upload(payload, "session.v4.jsonl")
        assert doc["format"] == "dsh.session.v1"
        conv = doc["sessions"][0]
        assert conv["title"] == "DSH 标题"
        assert [m["role"] for m in conv["messages"]] == ["user", "assistant"]
        assert conv["messages"][0]["content"] == "人类提问"
        assert conv["messages"][1]["content"] == "回答正文"
        assert conv["messages"][0]["timestamp"].startswith("2026-12-27")
        assert doc["stats"]["files"] == 1 and doc["stats"]["messages"] == 2

    def test_dsh_zstd_解压(self):
        zstandard = pytest.importorskip("zstandard")
        payload = _jsonl(
            {"type": "session", "version": 4, "id": "session-abcdef01", "createdAt": 1798370776999},
            {"type": "user/message", "seq": 0, "time": 1798370777030,
             "data": {"role": "user", "content": [{"type": "text", "text": "压缩日志"}],
                      "source": {"kind": "user"}}, "surfaceOp": "append"},
        )
        compressed = zstandard.ZstdCompressor().compress(payload)
        doc = si.parse_upload(compressed, "session.v4.jsonl.zstd")
        assert doc["format"] == "dsh.session.v1"
        assert doc["sessions"][0]["messages"][0]["content"] == "压缩日志"

    def test_dsh_无人类消息返回_no_sessions(self):
        payload = _jsonl(
            {"type": "session", "version": 4, "id": "session-abcdef01", "createdAt": 1798370776999},
            {"type": "user/message", "seq": 0, "time": 1798370777030,
             "data": {"role": "user", "content": [{"type": "text", "text": "注入"}],
                      "source": {"kind": "auto-work-mode"}}, "surfaceOp": "append"},
        )
        with pytest.raises(si.ImportFormatError) as exc:
            si.parse_upload(payload, "session.v4.jsonl")
        assert exc.value.code == "no_sessions"


class TestClaudeJsonl:
    def test_claude_jsonl文本与标题剥离上下文(self):
        payload = _jsonl(
            {"type": "ai-title", "sessionId": "s1", "aiTitle": "AI 标题"},
            {"type": "custom-title", "sessionId": "s1", "customTitle": "人工标题"},
            {"type": "user", "sessionId": "s1", "timestamp": "2026-06-23T08:56:38.502Z",
             "message": {"role": "user", "content": [
                 {"type": "text", "text": "<ide_opened_file>IDE 提示</ide_opened_file>\n真实提问"},
                 {"type": "text", "text": "<system-reminder>系统提示</system-reminder>"}]}},
            {"type": "user", "sessionId": "s1", "timestamp": "2026-06-23T08:56:39.000Z",
             "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "结果"}]}},
            {"type": "assistant", "sessionId": "s1", "timestamp": "2026-06-23T08:56:40.000Z",
             "message": {"role": "assistant", "content": [
                 {"type": "thinking", "thinking": "思考"},
                 {"type": "text", "text": "回答"},
                 {"type": "tool_use", "id": "t1", "name": "Read", "input": {}}]}},
            {"type": "assistant", "sessionId": "s1", "isSidechain": True, "timestamp": "2026-06-23T08:56:41.000Z",
             "message": {"role": "assistant", "content": [{"type": "text", "text": "子代理发言"}]}},
        )
        doc = si.parse_upload(payload, "session-s1.jsonl")
        assert doc["format"] == "claude.session.v1"
        conv = doc["sessions"][0]
        assert conv["title"] == "人工标题"
        assert [m["role"] for m in conv["messages"]] == ["user", "assistant"]
        assert conv["messages"][0]["content"] == "真实提问"
        assert conv["messages"][1]["content"] == "回答"
        assert conv["messages"][0]["timestamp"] == "2026-06-23T08:56:38.502Z"
        assert all("子代理" not in m["content"] for m in conv["messages"])

    def test_zip_内_jsonl也支持(self):
        payload = _zip({"session.v4.jsonl": _jsonl(
            {"type": "session", "version": 4, "id": "session-12345678", "createdAt": 1798370776999},
            {"type": "user/message", "seq": 0, "time": 1798370777030,
             "data": {"role": "user", "content": [{"type": "text", "text": "zip 内会话"}],
                      "source": {"kind": "user"}}, "surfaceOp": "append"},
        )})
        doc = si.parse_upload(payload, "dsh-session.zip")
        assert doc["format"] == "dsh.session.v1"
        assert doc["sessions"][0]["messages"][0]["content"] == "zip 内会话"

    def test_无法识别的jsonl被拒收(self):
        payload = _jsonl({"hello": "world"})
        with pytest.raises(si.ImportFormatError) as exc:
            si.parse_upload(payload, "x.jsonl")
        assert exc.value.code == "unsupported_format"


def _write_dsh_file(path, records) -> None:
    import zstandard
    payload = ("\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n").encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(zstandard.ZstdCompressor().compress(payload))


class TestLocalSources:
    def test_dsh_本机扫描只取顶层且过滤注入(self, tmp_path):
        root = tmp_path / "dsh"
        ws = root / "ws"
        header = {"type": "session", "version": 4, "id": "session-abc", "createdAt": 1798370776999,
                  "delegationDepth": 0}
        _write_dsh_file(ws / "session-abc" / "session.v4.jsonl.zstd", [
            header,
            {"type": "user/message", "seq": 0, "time": 1798370777030,
             "data": {"role": "user", "content": [{"type": "text", "text": "本机提问"}],
                      "source": {"kind": "user"}}, "surfaceOp": "append"},
            {"type": "user/message", "seq": 1, "time": 1798370777031,
             "data": {"role": "user", "content": [{"type": "text", "text": "<system-reminder>注入</system-reminder>"}],
                      "source": {"kind": "runtime-context"}}, "surfaceOp": "append"},
            {"type": "assistant/message", "seq": 2, "time": 1798370777032,
             "data": {"message": {"role": "assistant", "content": [
                 {"type": "text", "text": "本机回答"},
                 {"type": "tool-call", "id": "t1", "name": "run_code", "arguments": "{}"}]}}},
            {"type": "session/title", "seq": 3, "time": 1798370777033,
             "data": {"title": "本地标题", "messageSeqs": [], "source": {"kind": "user"}}},
        ])
        sub_header = {"type": "session", "version": 4, "id": "session-sub",
                      "createdAt": 1798370776999, "delegationDepth": 1, "origin": "subagent"}
        _write_dsh_file(ws / "session-sub" / "session.v4.jsonl.zstd", [
            sub_header,
            {"type": "user/message", "seq": 0, "time": 1798370777030,
             "data": {"role": "user", "content": [{"type": "text", "text": "子代理提问"}],
                      "source": {"kind": "user"}}, "surfaceOp": "append"},
        ])
        doc = si.parse_local("dsh", dsh_root=root)
        assert doc["format"] == "dsh.session.v1"
        assert len(doc["sessions"]) == 1
        conv = doc["sessions"][0]
        assert conv["title"] == "本地标题"
        assert [m["role"] for m in conv["messages"]] == ["user", "assistant"]
        assert conv["messages"][0]["content"] == "本机提问"
        assert conv["messages"][1]["content"] == "本机回答"
        assert doc["stats"]["files"] == 1

    def test_claude_本机扫描只取顶层(self, tmp_path):
        root = tmp_path / "claude"
        project = root / "proj"
        project.mkdir(parents=True)
        lines = [
            {"type": "custom-title", "sessionId": "s1", "customTitle": "本地 Claude"},
            {"type": "user", "sessionId": "s1", "timestamp": "2026-06-23T08:56:38.502Z",
             "message": {"role": "user", "content": [
                 {"type": "text", "text": "<ide_opened_file>IDE</ide_opened_file>\n本机问题"}]}},
            {"type": "assistant", "sessionId": "s1", "timestamp": "2026-06-23T08:56:40.000Z",
             "message": {"role": "assistant", "content": [{"type": "text", "text": "本机答案"}]}},
        ]
        (project / "s1.jsonl").write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in lines), encoding="utf-8")
        sub = project / "s1" / "subagents"
        sub.mkdir(parents=True)
        (sub / "a.jsonl").write_text(json.dumps(lines[-1], ensure_ascii=False), encoding="utf-8")
        doc = si.parse_local("claude", claude_root=root)
        assert doc["format"] == "claude.session.v1"
        assert len(doc["sessions"]) == 1
        assert doc["sessions"][0]["title"] == "本地 Claude"
        assert [m["content"] for m in doc["sessions"][0]["messages"]] == ["本机问题", "本机答案"]

    def test_trae_复用读取器并按会话聚合(self, monkeypatch):
        from types import SimpleNamespace
        import agent.memory_import.readers.trae as trae_reader
        records = [
            SimpleNamespace(session_id="trae-prompts-2026-01-01", ts="2026-01-01T10:00:00", role="user", text="Trae 问题一"),
            SimpleNamespace(session_id="trae-prompts-2026-01-01", ts="2026-01-01T10:01:00", role="assistant", text="Trae 回答"),
            SimpleNamespace(session_id="trae-prompts-2026-01-02", ts="2026-01-02T10:00:00", role="user", text="Trae 问题二"),
        ]
        monkeypatch.setattr(trae_reader, "read_trae", lambda **kwargs: SimpleNamespace(records=records))
        doc = si.parse_local("trae")
        assert doc["format"] == "trae.session.v1"
        assert len(doc["sessions"]) == 2
        assert [m["role"] for m in doc["sessions"][0]["messages"]] == ["user", "assistant"]
        assert doc["sessions"][0]["title"].startswith("Trae · ")
        assert doc["sessions"][0]["messages"][0]["content"] == "Trae 问题一"

    def test_本机来源探测(self, tmp_path, monkeypatch):
        from types import SimpleNamespace
        import agent.memory_import.readers.trae as trae_reader
        dsh_root = tmp_path / "dsh"
        (dsh_root / "ws" / "session-a").mkdir(parents=True)
        (dsh_root / "ws" / "session-a" / "session.v4.jsonl.zstd").write_bytes(b"x")
        claude_root = tmp_path / "claude"
        (claude_root / "p1").mkdir(parents=True)
        (claude_root / "p1" / "s1.jsonl").write_text("{}", encoding="utf-8")
        monkeypatch.setattr(trae_reader, "find_trae_roots", lambda appdata=None: [tmp_path / "Trae CN"])
        avail = si.local_source_availability(dsh_root=dsh_root, claude_root=claude_root)
        by_id = {row["id"]: row for row in avail}
        assert [row["id"] for row in avail] == ["dsh", "claude", "trae"]
        assert by_id["dsh"]["sessions"] == 1 and by_id["dsh"]["available"] is True
        assert by_id["claude"]["sessions"] == 1 and by_id["claude"]["available"] is True
        assert by_id["trae"]["available"] is True and "仅" in by_id["trae"]["label"]
        # dummy result var to keep linter quiet
        assert isinstance(SimpleNamespace(), object)

    def test_未知来源拒收(self):
        with pytest.raises(si.ImportFormatError) as exc:
            si.parse_local("unknown")
        assert exc.value.code == "bad_source"

def _trae_md() -> bytes:
    return (
        "# 修复示例\n\n- **来源程序**: TRAE SOLO CN\n- **创建时间**: 2026-12-30 10:00:00\n"
        "- **更新时间**: 2026-12-30 10:01:00\n- **消息数量**: 2\n- **对话轮次**: 1 问 / 1 答\n\n---\n\n"
        "## 👤 用户 · 2026-12-30 10:00:00\n\n修复 pytest 断言失败\n\n---\n\n"
        "## 🤖 AI助手 · 2026-12-30 10:00:01\n\n正在分析问题……\n\n"
        "> 🔧 **调用工具**: `Edit`\n>\n> ```json\n> {\"file_path\": \"C:\\\\proj\\\\a.py\", \"old_string\": \"x = 1\", \"new_string\": \"x = 2\"}\n> ```\n\n"
        "<details>\n<summary>📎 工具返回结果</summary>\n\n~~~\n{\"status\": \"success\", \"data\": {\"exit_code\": 0}}\n~~~\n\n</details>\n\n"
        "> 🔧 **调用工具**: `finish`\n>\n> ```json\n> {\"summary\": \"已修复并验证通过。\"}\n> ```\n\n"
        "---\n\n*导出时间: 2026-12-30 10:02:00 · 多程序对话导出工具*\n---\n"
    ).encode("utf-8")


class TestTraeMarkdown:
    def test_parse_trae_md_only_visible(self):
        doc = si.parse_upload(_trae_md(), "trae.md")
        assert doc["format"] == "trae.export.v1"
        conv = doc["sessions"][0]
        assert conv["title"] == "修复示例"
        assert [m["role"] for m in conv["messages"]] == ["user", "assistant"]
        assert conv["messages"][0]["content"] == "修复 pytest 断言失败"
        assert conv["messages"][1]["content"] == "已修复并验证通过。"
        assert "调用工具" not in conv["messages"][1]["content"]

    def test_non_trae_md_rejected(self):
        with pytest.raises(si.ImportFormatError) as exc:
            si.parse_upload(b"# hello\n\nplain markdown", "x.md")
        assert exc.value.code == "unsupported_format"
