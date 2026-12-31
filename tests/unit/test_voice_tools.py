"""语音 TTS/STT 工具（2027-01-01 P1）：voice_speak / voice_listen / voice_status 接线测试。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from agent import tools as T
from agent.tools import extra_tools


class _Voice:
    def __init__(self):
        self.spoken = []
        self.listened = []
        # VoiceVision.get_voice_status() 的归一化输出（enabled/available/tts/stt/tts_engines）
        self.status = {"enabled": True, "available": True, "tts": True,
                       "stt": False, "tts_engines": ["say"]}

    def speak(self, text, save_to_file=False):
        self.spoken.append((text, save_to_file))
        return {"ok": True, "text": text, "audio_path": None}

    def listen(self, duration):
        self.listened.append(duration)
        return {"ok": True, "text": "听到的内容"}

    def get_voice_status(self):
        return dict(self.status)


@pytest.fixture
def dl():
    voice = _Voice()
    d = SimpleNamespace(voice=voice, _permission=None)
    extra_tools.register_all(d)
    return d


def _h(name, **kw):
    return T.get_handler(name)(**kw)


def test_voice_status_reports_tts_stt(dl):
    r = _h("voice_status")
    assert r["ok"] is True and r["enabled"] is True
    assert r["tts"] is True and r["stt"] is False
    assert r["tts_engines"] == ["say"]


def test_voice_speak_calls_voice_and_validates(dl):
    r = _h("voice_speak", text="你好", save_to_file=False)
    assert r["ok"] is True and dl.voice.spoken == [("你好", False)]
    assert _h("voice_speak", text="  ")["ok"] is False
    assert _h("voice_speak", text="x" * 2001)["ok"] is False


def test_voice_listen_calls_voice_and_validates(dl):
    r = _h("voice_listen", duration=5)
    assert r["ok"] is True and dl.voice.listened == [5]
    assert _h("voice_listen", duration=0)["ok"] is False
    assert _h("voice_listen", duration=16)["ok"] is False
    assert _h("voice_listen", duration="abc")["ok"] is False


def test_voice_tools_registered_with_schemas(dl):
    names = {t["name"] for t in T.list_tools()}
    assert {"voice_speak", "voice_listen", "voice_status"} <= names
    assert T.get_tool_schema("voice_speak")["required"] == ["text"]


def test_voice_tools_when_voice_not_enabled():
    d = SimpleNamespace(voice=None, _permission=None)
    extra_tools.register_all(d)
    assert _h("voice_status")["enabled"] is False
    assert _h("voice_speak", text="hi")["ok"] is False
    assert _h("voice_listen", duration=5)["ok"] is False
