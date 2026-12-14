# -*- coding: utf-8 -*-
"""摘要规格 v2：交接级六项 + 状态卡 + MUST_KEEP（memory/summarizer.py）。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from memory import summarizer as S  # noqa: E402


class _FakeLLM:
    def __init__(self, reply='ok-summary'):
        self.calls = []
        self.reply = reply

    def summarize(self, messages, max_tokens=None, system_prompt='', tools=None):
        self.calls.append({'messages': messages, 'max_tokens': max_tokens,
                           'system_prompt': system_prompt, 'tools': tools})
        return self.reply


def test_默认规格含六项与状态卡(monkeypatch):
    monkeypatch.delenv(S.SUMMARY_SPEC_ENV, raising=False)
    llm = _FakeLLM()
    out = S.Summarizer(llm).compress([{'role': 'user', 'content': 'hi'}],
                                     must_keep=['记住我用 Vue2'])
    assert out == 'ok-summary'
    prompt = llm.calls[0]['messages'][0]['content']
    assert '## 任务状态卡' in prompt and '原始目标' in prompt
    assert 'MUST_KEEP' in prompt and '记住我用 Vue2' in prompt


def test_关掉规格回退旧一句式但仍带_must_keep(monkeypatch):
    monkeypatch.setenv(S.SUMMARY_SPEC_ENV, '0')
    llm = _FakeLLM()
    S.Summarizer(llm).compress([{'role': 'user', 'content': 'hi'}], must_keep=['记住 X'])
    prompt = llm.calls[0]['messages'][0]['content']
    assert prompt.startswith('将以下对话总结为核心要点')
    assert '任务状态卡' not in prompt
    assert '记住 X' in prompt


def test_前缀复用路径把指令放最后一条且前缀不变(monkeypatch):
    monkeypatch.delenv(S.SUMMARY_SPEC_ENV, raising=False)
    llm = _FakeLLM()
    prefix = {'system_prompt': 'SYS', 'tools': [{'x': 1}],
              'messages': [{'role': 'user', 'content': 'q'}, {'role': 'assistant', 'content': 'a'}]}
    S.Summarizer(llm).compress([{'role': 'user', 'content': 'hi'}], prefix=prefix)
    call = llm.calls[0]
    assert call['system_prompt'] == 'SYS' and call['tools'] == [{'x': 1}]
    assert call['messages'][:2] == prefix['messages']
    assert '任务状态卡' in call['messages'][-1]['content']


def test_合并摘要保留状态卡与_must_keep(monkeypatch):
    monkeypatch.delenv(S.SUMMARY_SPEC_ENV, raising=False)
    llm = _FakeLLM('merged')
    out = S.Summarizer(llm).merge_summaries('旧摘要X', '新摘要Y', must_keep=['记住 Z'])
    assert out == 'merged'
    content = llm.calls[0]['messages'][0]['content']
    assert '旧摘要X' in content and '新摘要Y' in content
    assert '任务状态卡' in content and '记住 Z' in content


def test_空摘要不调用模型():
    llm = _FakeLLM()
    s = S.Summarizer(llm)
    assert s.compress([]) == ''
    assert llm.calls == []
