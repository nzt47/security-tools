"""带走包「内容目录」——两种 profile 的单一真源（2026-12-05）

## 为什么要有这一层

此前 agent/subagent/takeaway.py 里有 5 组并列的白名单常量（_DATA_ALWAYS /
_DATA_FULL_HISTORY / _DATA_FULL_OPTIONAL / _DATA_CLONE / _DATA_NEVER），
UI 里又有一份 5 个布尔开关的文案。结果是：

* 用户看不到「包里到底有什么」（只能看构建完的 manifest）；
* 想少带一样东西必须改代码或加一个新的 --with-* 开关；
* 新增白名单条目要同时改后端常量、CLI 参数、UI 文案三处 —— 正是本仓反复踩的漂移形态。

本模块把白名单收敛成一张条目表（id / label / group / globs / required /
default_full / default_clone / risk / notes），三种消费者同源：

1. takeaway.py 按条目解析文件（takeaway_resolve_selection）；
2. GET /api/takeaway/catalog 把条目 + 本机实测体积下发给前端（前端不许手写清单）；
3. scripts/build_takeaway_pack.py 按选择结果复制并写进 manifest。

## 条目字段（口径）

| 字段 | 含义 |
|---|---|
| id | 稳定标识（进请求体与 manifest，不要改名） |
| label / notes | 给用户看的一行标题 / 一句说明 |
| group | 分组（见 GROUPS；UI 按组展示） |
| globs | tracked：git 跟踪路径（精确 / 目录前缀 / * 兜底）；fs：仓库内相对路径（目录递归） |
| required | 必须项：前后端都不可取消（代码骨架 / 前端产物 / 启动配置） |
| default_full / default_clone | 两种 profile 的默认勾选（必须与升级前的产物逐项一致） |
| risk | secret（含密钥/私钥）/ large（体积大、构建慢）/ 空 |
| source | tracked（按 git 跟踪清单取）/ fs（按路径取，含未跟踪的运行期数据）/ env（.env 单独处理） |

## 体积为什么是「后台实测 + 缓存」

本机 data/lifetrace 有 31.4 万文件，Python 完整走一遍约 76 秒（Windows 冷缓存）。
挂在 GET 里会让页面等到超时。做法：

* 体积写进 data/exports/takeaway/catalog_sizes.json（带 measured_epoch，TTL 6 小时）；
* 请求只读缓存；缺项时起一个 daemon 线程在后台量，响应里 measuring=true、该项
  size_state=pending；前端轮询直到 complete；
* 量体积只读文件系统，不写仓库、不联网；refresh=1 强制重量。

不假装量过：缺项时 bytes 为 null（不是 0），前端显示「测量中…」。
"""
from __future__ import annotations

import fnmatch
import glob as _glob
import json
import os
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from agent.utils import proc as _proc

__all__ = [
    "CATALOG_FORMAT",
    "GROUPS",
    "ITEMS",
    "ITEM_IDS",
    "ITEM_BY_ID",
    "REQUIRED_IDS",
    "PROFILES",
    "CODE_EXCLUDE",
    "DATA_NEVER",
    "DATA_TOP_LEVEL_BASELINE",
    "DATA_TOP_LEVEL_FORMAT",
    "data_top_level_unclaimed",
    "fold_data_top_level",
    "load_data_top_level_baseline",
    "decide_new_top_level",
    "reload_data_never",
    "takeaway_data_gate",
    "CatalogItem",
    "SelectionError",
    "default_selection",
    "normalize_selection",
    "tracked_files",
    "measure_items",
    "catalog_payload",
    "load_size_cache",
    "ensure_measurement",
]

CATALOG_FORMAT = "yunshu.takeaway.catalog.v1"
PROFILES: Tuple[str, ...] = ("full", "clone")

#: 代码里永远不带的顶层目录（测试/CI 产物/派生报告/编辑器缓存）
CODE_EXCLUDE = (
    "tests/", ".ci_logs/", ".superpowers/", ".github/", ".claude/",
    ".worktrees/", ".pytest_cache/", ".ruff_cache/", ".mypy_cache/",
    "node_modules/", "reports/", "_tmp_rootcause_probe/", "htmlcov/",
    "coverage_report/", "__pycache__/", "Yunshu.egg-info/",
)

#: 任何 profile 都不带（日志/导出/截图/临时/缓存）。条目里不许出现这些前缀。
DATA_NEVER = (
    "data/logs", "data/exports", "data/snapshots",
    "data/cache", "data/mock", "data/_shots", "data/_shots_light",
    "data/_shots_ui_merge", "data/_ci_art", "data/_runtime", "data/_backup",
    "data/planning", "data/ask", "data/assets",
    # 2026-12-06 为「data/ 兜底」补齐的噪声面（否则 full 会把测试/备份/报告也带走）：
    # 下划线开头一律是临时脚本/CI 产物（data/_probe*.py、_ciart*、_junit* …）
    "data/_",
    "data/backups", "data/reports", "data/benchmark", "data/maintenance",
    "data/sim_results", "data/mock_sft", "data/eval", "data/evals", "data/traces",
    "data/stress_test_lifetrace", "data/test_lifetrace", "data/test_integration_lifetrace",
    "data/demo_knowledge",
    # 2026-12-06 实测这些是测试快照/自检/备份（17 MB，内容多为 test:"convenience"），不属于运行状态：
    "data/state", "data/demo", "data/failures", "data/rag_selftest", "data/probe_test",
    "data/test_enhanced_recorder", "data/events_demo", "data/simulation", "data/monitoring",
    "data/blackbox", "data/skill_merge_backups", "data/llm_monitor_last",
    "data/skills_digest_events", "data/capability_manifest.json.bak",
    # ── 2026-12-07 逐条归类（174 个未归类顶层名）：测试/演示/备份/派生报告一律永不带走 ──
    # 通配条目见 _is_excluded：`*` 也匹配 `/`，所以 `data/test_*` 同时覆盖目录与里面的文件。
    "data/test_*", "data/baseline_test", "data/quality", "data/descriptors_s1_02",
    "data/trace_v2_demo.db", "data/s2_03_demo_trace.db",        # demo 脚本产物
    "data/manager_users.json", "data/manager_notifications.json",  # 早期 demo 用户/通知（全仓 0 引用）
    "data/llm_monitor_last.json",   # 监控缓存（原条目是目录前缀，实际从未命中 .json）
    "data/audit_chain.db",          # 0 字节残留；真链在 data/audit/audit_chain.db
    "data/stress_report_*", "data/extreme_alias_test_report.json", "data/leak_test_history.jsonl",
    "data/cicd_report.json",
    "data/eval_report.json", "data/eval_scores.json", "data/eval_set*", "data/last_eval*",
    "data/reranker_*.jsonl", "data/rag_manifest.json", "data/rag_probe",
    "data/.embedding_probe", "data/evolution_lineage_export.csv",
    "data/*.bak*", "data/*.lock",   # 备份/锁（含 .bak / .bak. 时间戳 / .bak_时间戳 三种写法）
    # 2026-12-10 Owner 定：用户保存的分身模板**随包带走**（见 CatalogItem subagent_templates），
    # 故不再登记在 DATA_NEVER —— 这里留一行说明，避免下一个人又把它加回来。
    # 2026-12-09 新增盘点一键处理（Owner 确认）：
    "data/role_prompt_templates.json",
)

#: 分组（UI 按此顺序展示；id 进 payload，label 给用户看）
GROUPS: Tuple[Tuple[str, str], ...] = (
    ("code", "代码与启动"),
    ("frontend", "前端"),
    ("docs", "文档"),
    ("settings", "设置与身份"),
    ("history", "会话与记忆"),
    ("ops", "审计与观测"),
    ("offline", "离线与运行时"),
    ("env", "环境与密钥"),
)

SOURCE_TRACKED = "tracked"
SOURCE_FS = "fs"
SOURCE_ENV = "env"
#: 离线包内容（wheelhouse / CPython）：构建时从**选中的已构建离线包**复制，
#: 仓库根通常没有 offline/，所以既不能按 tracked 也不能按仓库内 fs 展开。
SOURCE_OFFLINE = "offline"


@dataclass(frozen=True)
class CatalogItem:
    """一个内容条目（目录的单一真源）"""

    id: str
    label: str
    group: str
    source: str
    globs: Tuple[str, ...]
    required: bool = False
    default_full: bool = False
    default_clone: bool = False
    risk: str = ""
    notes: str = ""


ITEMS: Tuple[CatalogItem, ...] = (
    # ── 代码与启动（必须项：少了就起不来 / 不是完整的云枢）──
    CatalogItem(
        "code_backend", "后端与插件代码（agent/、plugins/）", "code", SOURCE_TRACKED,
        ("agent/", "plugins/"), required=True, default_full=True, default_clone=True,
        notes="工作台的业务逻辑与工具实现；少了它装完起不来",
    ),
    CatalogItem(
        "code_entry", "启动与依赖（app_server.py / config.yaml / requirements 等）", "code",
        SOURCE_TRACKED,
        ("app_server.py", "config.py", "config.yaml", "main.py",
         "requirements.txt", "requirements-test.txt", "requirements-monitor.txt",
         "requirements-dev.txt", "pyproject.toml", "setup.py", "pytest.ini",
         ".env.example", "AGENTS.md"),
        required=True, default_full=True, default_clone=True,
        notes="启动入口与依赖清单；其余根目录文件由「其余仓库文件」兜底",
    ),
    CatalogItem(
        "code_scripts", "运维脚本（scripts/）", "code", SOURCE_TRACKED,
        ("scripts/",), required=True, default_full=True, default_clone=True,
        notes="构建/部署/派生/巡检脚本；带走后仍可重派生与部署",
    ),
    CatalogItem(
        "code_ui_src", "前端源码（yunshu-ui/，不含 node_modules）", "frontend",
        SOURCE_TRACKED, ("yunshu-ui/",), required=True, default_full=True,
        default_clone=True, notes="只在要改界面时需要；直接运行用的是 static/ 构建产物",
    ),
    CatalogItem(
        # 【2026-12-09 实伤】只带 static/ 不带 templates/yunshu.html ⇒ 装完打开 /chat 得到
        # 「工作台尚未构建」：/chat 读的是 templates/yunshu.html（自 2026-10-14 起不进版本控制），
        # 而 static/ 里只有 assets。两者必须同进同出，否则包"看起来有前端、实际打不开"。
        "static", "前端构建产物（static/ + templates/yunshu.html）", "frontend", SOURCE_FS,
        ("static/", "templates/yunshu.html"),
        required=True, default_full=True, default_clone=True,
        notes="工作台直接可用，目标机不必再 npm build；缺 templates/yunshu.html 时 /chat 只会提示「工作台尚未构建」",
    ),
    CatalogItem(
        "code_other", "其余仓库文件（部署/监控/工作区/工具链）", "code", SOURCE_TRACKED,
        ("*",), required=True, default_full=True, default_clone=True,
        notes="兜底条目：保证不因为「没列到」而漏带（按 git 跟踪清单取）",
    ),
    # ── 文档 ──
    CatalogItem(
        "docs_ui", "页面说明与 UI 口径（docs/ui/）", "docs", SOURCE_TRACKED,
        ("docs/ui/",), default_full=True, default_clone=True,
        notes="封装规范、页面说明、调色板；改界面的人需要",
    ),
    CatalogItem(
        "docs_handoff", "交接记忆（docs/handoff/）", "docs", SOURCE_TRACKED,
        ("docs/handoff/",), default_full=True, default_clone=True,
        notes="口径、交接文档、证据；接手的人需要",
    ),
    CatalogItem(
        "docs_all", "其余文档（docs/ 全量）", "docs", SOURCE_TRACKED, ("docs/",),
        default_full=True, default_clone=False,
        notes="全量设计记忆；分身包只带 docs/ui + docs/handoff",
    ),
    # ── 设置与身份 ──
    CatalogItem(
        "settings_ui", "界面与工具开关（ui_settings / tools_config）", "settings",
        SOURCE_FS, ("data/ui_settings.json", "data/tools_config.json"),
        default_full=True, default_clone=True,
        notes="设置覆盖层与工具启停；没有它新环境是默认外观/默认工具集",
    ),
    CatalogItem(
        "settings_runtime", "运行期配置（模型网关 / 调度 / 告警源 / 能力清单）", "settings",
        SOURCE_FS,
        ("data/llm_gate_config.json", "data/scheduler_overrides.json",
         "data/alarms_sources.json", "data/descriptors.json",
         "data/skills_mgmt.json", "data/capability_manifest.json"),
        default_full=True, default_clone=False,
        notes="母体迁移要带上；分身包由首跑自检重新生成",
    ),
    CatalogItem(
        "tool_definitions", "工具定义（data/tool_definitions）", "settings", SOURCE_FS,
        ("data/tool_definitions",), default_full=True, default_clone=True,
        notes="动态注册的工具描述；少了工具列表会变短",
    ),
    CatalogItem(
        "skills_repo", "技能仓库（data/skills_repo）", "settings", SOURCE_FS,
        ("data/skills_repo",), default_full=True, default_clone=False,
        notes="已安装的技能包；分身包默认不带（可在目标机重装）",
    ),
    CatalogItem(
        "subagent_templates", "分身模板（用户保存的 data/subagent_templates）", "settings", SOURCE_FS,
        ("data/subagent_templates",), default_full=True, default_clone=True,
        notes="Owner 2026-12-10 定：用户自己存的模板随包带走；不带则新机器「我保存的模板」为空（内置 4 条随代码走）",
    ),
    CatalogItem(
        "bundle", "分身身份（bundle.json）", "settings", SOURCE_FS,
        ("bundle.json", "data/subagent_bundle.json"), default_full=True,
        default_clone=True,
        notes="clone 至少要有一个身份（没有会提示目标机自建）；full 作为可导入样本",
    ),
    # ── 会话与记忆（只有 full 带）──
    CatalogItem(
        "sessions", "会话历史（messages.jsonl / session_events）", "history",
        SOURCE_FS, ("data/messages.jsonl", "data/session_events"),
        default_full=True, default_clone=False,
        notes="不带则新环境的对话从空白开始（P5 灰度数据也在这里）",
    ),
    CatalogItem(
        "work_todos", "任务计划清单（todos.json）", "history",
        SOURCE_FS, ("data/todos.json",),
        default_full=True, default_clone=False,
        notes="todo_write 按会话落盘的计划清单；full 迁移保留进行中的计划，clone 不带（那是别人的会话态）",
    ),
    CatalogItem(
        "memory", "记忆与技能向量（memory / memory_data / skill_vectors）", "history",
        SOURCE_FS, ("data/memory", "memory_data", "data/skill_vectors"),
        default_full=True, default_clone=False,
        notes="长期记忆与向量索引；不带则相当于「失忆」",
    ),
    CatalogItem(
        "knowledge", "知识库（knowledge/ / data/rag）", "history", SOURCE_FS,
        ("knowledge", "data/rag"), default_full=True, default_clone=False,
        notes="知识卡与 RAG 索引；不带则知识问答为空",
    ),
    CatalogItem(
        "digestion", "消化与经验（digestion / ingestion / experience / policies）",
        "history", SOURCE_FS,
        ("data/digestion", "data/ingestion", "data/experience", "data/policies"),
        default_full=True, default_clone=False,
        notes="消化队列与策略；不带则新环境要从零积累",
    ),
    CatalogItem(
        "feedback", "反馈与告警台账（feedback / alarms / ci）", "history", SOURCE_FS,
        ("data/feedback", "data/alarms", "data/ci"),
        default_full=True, default_clone=False,
        notes="反馈库、告警源数据、CI 同步状态",
    ),
    # ── 审计与观测 ──
    CatalogItem(
        "audit", "审计链（data/audit）", "ops", SOURCE_FS, ("data/audit",),
        default_full=True, default_clone=False, risk="secret",
        notes="含 9 万+ 条操作审计与审计签名私钥 audit_signing_key.pem",
    ),
    CatalogItem(
        "lifetrace", "长期记忆 lifetrace（data/lifetrace）", "ops", SOURCE_FS,
        ("data/lifetrace",), risk="large",
        notes="本机 31 万文件 / 140 MB，打包明显变慢；不带则新环境没有旧轨迹",
    ),
    CatalogItem(
        "health", "健康历史（data/health）", "ops", SOURCE_FS, ("data/health",),
        risk="large",
        notes="约 85 MB 的健康快照；不带则趋势从空白开始",
    ),
    CatalogItem(
        "replays", "回放现场（data/replays）", "ops", SOURCE_FS, ("data/replays",),
        notes="排障现场；一般不必带",
    ),
    # 2026-12-16 Owner 拍板：协作台账只进每日备份，不随普通带走包默认带走
    CatalogItem(
        "collab", "协作台账（data/collab）", "ops", SOURCE_FS, ("data/collab",),
        notes="DSH ↔ 云枢 共享协作台账与已读回执；默认不随带走包（只在带走包每日备份的额外条目中包含）",
    ),
    # ── 设置与身份（2026-12-06「完整备份」补齐：Owner 勾选全加进 full 默认）──
    CatalogItem(
        "prompt_persona", "提示词与人格（system_prompt / persona / prompts）", "settings",
        SOURCE_FS, ("data/system_prompt_config.json", "data/system_prompt.txt",
                    "data/personality.json", "data/persona", "data/prompts"),
        default_full=True, default_clone=False,
        notes="不带则新机器的提示词/人格回默认（用户会感到「不是同一个我」）",
    ),
    CatalogItem(
        "governance", "治理策略与工具路由（权限 / 白名单 / 工具索引）", "settings",
        SOURCE_FS, ("data/permission_policies.json", "data/process_whitelist_custom.json",
                    "data/dangerous_commands.json", "data/skill_callability.yaml",
                    "data/skills.json", "data/skills_classes.json",
                    "data/tool_index.json", "data/tool_router*.json"),
        default_full=True, default_clone=False,
        notes="不带则权限策略/进程白名单/工具路由全部回默认（行为悄悄变了）",
    ),
    CatalogItem(
        "scheduled_tasks", "调度任务（scheduled_tasks / schedules / 历史）", "settings",
        SOURCE_FS, ("data/scheduled_tasks.json", "data/schedules.json",
                    "data/schedule_history.jsonl"),
        default_full=True, default_clone=False,
        notes="不带则**定时任务全丢**（目前只带 scheduler_overrides 这个开关覆盖层）",
    ),
    CatalogItem(
        "ui_layout", "界面布局与守卫基线（window_config / 基线 JSON）", "settings",
        SOURCE_FS, ("data/window_config.json", "data/page_docs_baseline.json",
                    "data/ui_primitive_baseline.json"),
        default_full=True, default_clone=False,
        notes="不带则窗口布局回默认；两个基线可重派生（但重派生要跑守卫）",
    ),
    CatalogItem(
        "extensions", "已装插件包（data/extensions）", "settings", SOURCE_FS,
        ("data/extensions",), default_full=True, default_clone=False,
        notes="不带则扩展包要重新安装/导入",
    ),
    # ── 会话与记忆 ──
    CatalogItem(
        "session_index", "会话索引与摘要（sessions / summary / session_index）", "history",
        SOURCE_FS, ("data/sessions", "data/summary*.txt", "data/summary_versions",
                    "data/session_index.db"),
        default_full=True, default_clone=False,
        notes="消息在、索引没了 ⇒ 会话列表/分组/摘要看不到（要重建索引）",
    ),
    CatalogItem(
        "learning", "学习与进化台账（learning / reflection / evolution）", "history",
        SOURCE_FS, ("data/learning", "data/reflection", "data/evolution",
                    "data/evolution*.jsonl", "data/learned_workflows*",
                    "data/visual_workflows.json", "data/workflow_rules.json"),
        default_full=True, default_clone=False,
        notes="不带则能跑，但「从零开始学」：反思/进化历史为空",
    ),
    CatalogItem(
        "uploads", "用户上传的附件（data/uploads）", "history", SOURCE_FS,
        ("data/uploads",), default_full=True, default_clone=False,
        notes="不带则会话里引用的附件在原机之外打不开",
    ),
    CatalogItem(
        "knowledge_reports", "知识健康报告（data/knowledge）", "history", SOURCE_FS,
        ("data/knowledge",), default_full=True, default_clone=False,
        notes="报告可重新生成；不带只是少了历史趋势",
    ),
    # ── 审计与观测 ──
    CatalogItem(
        "event_sourcing", "事件溯源（data/events / data/agent_lines）", "ops", SOURCE_FS,
        ("data/events", "data/agent_lines"), default_full=True, default_clone=False,
        notes="P5 事件溯源历史；不带则 Phase D 的灰度数据没了（对拍基数从零）",
    ),
    CatalogItem(
        "subagent_ledger", "子代理台账（任务板 / 委派 / 计划 / goals）", "ops", SOURCE_FS,
        ("data/subagent_task_board.jsonl", "data/subagent_delegations.jsonl",
         "data/subagent_runs", "data/goals", "data/plans", "data/plan_mode"),
        default_full=True, default_clone=False,
        notes="不带则任务板、委派历史、计划模式记录全部丢",
    ),
    # ── 运行期状态（2026-12-07 逐条归类：原来都靠 data_rest 静默兜底）──
    CatalogItem(
        "runtime_state", "编排 / 自愈 / 子代理运行态（orchestration、saga、healing…）", "ops",
        SOURCE_FS, ("data/orchestration", "data/saga", "data/healing_incidents",
                    "data/transforms", "data/subagents", "data/liveshare",
                    "data/session_import", "data/inbox", "data/descriptors",
                    "data/orchestrator_config.db*", "data/task_history.jsonl",
                    "data/async_tasks.jsonl", "data/subagent_runs.json",
                    "data/approval_records.jsonl", "data/context_session_compress_base.json",
                    "data/cost_brake_state.json", "data/heartbeat_history.json",
                    "data/resource_monitor_history.jsonl", "data/search_performance.json",
                    "data/trace_stats.json", "data/acr_snapshot.json", "data/utc_snapshot.json",
                    "data/status_config.json", "data/dynamic_tools.json"),
        default_full=True, default_clone=False,
        notes="不带则编排/自愈事故/子代理运行记录与成本刹车状态全丢（告警源也会读不到）",
    ),
    CatalogItem(
        "tool_learning", "工具检索资产（负样本 / few-shot / 审批用量）", "ops",
        SOURCE_FS, ("data/tool_negative_samples.json", "data/tool_negative_samples_expanded.json",
                    "data/tool_fewshot.db", "data/tool_approval_uses.jsonl"),
        default_full=True, default_clone=False,
        notes="工具检索的负样本与 few-shot 样本；不带会让工具命中率退回出厂水平",
    ),
    CatalogItem(
        "experiment_state", "实验与调参状态（auto_tuning / ab_testing）", "ops",
        SOURCE_FS, ("data/auto_tuning", "data/ab_testing"),
        default_full=True, default_clone=False,
        notes="自动调参与 A/B 实验库；不带则调参结果/实验分组历史归零",
    ),
    CatalogItem(
        "skill_ledgers", "技能台账与动态（使用/评估/合并/复核）", "history",
        SOURCE_FS, ("data/skill_usage_events*.jsonl", "data/skills_assessment_events*.jsonl",
                    "data/skills_digest_events*.jsonl", "data/skills_mgmt_review_audit*.jsonl",
                    "data/skills_descriptions_overlay.json", "data/skill_conflict_decisions.jsonl",
                    "data/skill_conflict_plan.json", "data/skill_few_shot",
                    "data/skill_merge_backups.jsonl", "data/feedback_agent_audit.jsonl",
                    "data/ui_guard_history.jsonl", "data/slo_report_audit.jsonl"),
        default_full=True, default_clone=False,
        notes="技能中心的「动态中心」与评估/合并/复核历史；不带则迁移后只剩空时间线",
    ),
    CatalogItem(
        "handoff_state", "交接台账（handoff_next / handoff_state）", "settings",
        SOURCE_FS, ("data/handoff_next.json", "data/handoff_state.json"),
        default_full=True, default_clone=False,
        notes="交接卡与未完成清单的机器可读状态（新会话接手先读它）",
    ),
    CatalogItem(
        "media_outputs", "语音合成产物（data/audio）", "history",
        SOURCE_FS, ("data/audio",), default_full=True, default_clone=False,
        notes="TTS 生成的音频文件；不带则历史语音消息只有文本",
    ),
    CatalogItem(
        "data_rest", "其余运行期状态（data/ 兜底）", "history", SOURCE_FS, ("data/",),
        default_full=True, default_clone=False,
        notes="**兜底条目**：只接「没被任何条目认领、且不在 DATA_NEVER」的 data/ 文件；"
              "顶层新增名会先被归类闸点名（构建告警 / CI 硬闸），别把它当长期归宿",
    ),
    # ── 离线与运行时（默认不带：体积大、且取决于目标平台）──
    CatalogItem(
        "offline_wheelhouse", "离线依赖（wheelhouse + requirements.lock）", "offline",
        SOURCE_OFFLINE, ("offline/wheelhouse", "offline/requirements.lock"),
        # 【2026-12-09 口径修正（Owner 指出原理由不成立）】原来 clone 默认不带，理由是
        # "分身与母体同机/同环境，重复带一份依赖只是体积翻倍"。但端口固定 5678 ⇒ 母体与分身
        # **不能同机同时跑**，分身的正常用法就是拿到另一台机器上独立跑 —— 那里没有母体的
        # Python 环境，不带离线包就等于"装完还得联网 pip"。
        default_full=True, default_clone=True,
        notes="**两种包都默认带**（装完即用，空机可跑）；构建时自动复用最新可用离线包；"
              "目标机本来就有环境、想省 460 MB 时再手动取消",
    ),
    CatalogItem(
        "offline_runtime", "随包 CPython（offline/runtime，仅 Windows x64）", "offline",
        SOURCE_OFFLINE, ("offline/runtime",),
        # 同上：分身默认也带运行时 —— 否则目标机还得先装 Python 3.12，才算"装完能独立干活"。
        default_full=True, default_clone=True,
        notes="**两种包都默认带**：目标机免装 Python；缺 python.exe 的包按「半包」报错，不假装可用",
    ),
    # ── 环境与密钥 ──
    CatalogItem(
        "env", "环境变量（.env，明文密钥）", "env", SOURCE_ENV, (".env",),
        default_full=True, default_clone=True, risk="secret",
        notes="**两种包都默认带**（不带就得在目标机手配令牌/模型密钥）；"
              "分身包会轮换 FLASK_API_TOKEN，模型/通道密钥保留",
    ),
)

ITEM_IDS: Tuple[str, ...] = tuple(i.id for i in ITEMS)
ITEM_BY_ID: Dict[str, CatalogItem] = {i.id: i for i in ITEMS}
REQUIRED_IDS: Tuple[str, ...] = tuple(i.id for i in ITEMS if i.required)
GROUP_LABELS: Dict[str, str] = dict(GROUPS)

#: 单项测量的文件数上限（防御：目录被挂成超大树时也别把后台线程拖死）
MAX_FILES_PER_ITEM = 600_000
#: 体积缓存有效期（秒）：数据会增长，但不必每次开页面重量
SIZE_CACHE_TTL = 6 * 3600


class SelectionError(ValueError):
    """条目选择非法（带稳定错误码；路由把它翻成 400/409，不回 str(e)）"""

    def __init__(self, message: str, *, code: str = "E_TAKEAWAY_BAD_ITEM") -> None:
        super().__init__(message)
        self.code = str(code or "E_TAKEAWAY_BAD_ITEM")

# ════════════════════════════════════════════════════════════════════
#  基础读取（文件系统 / git）
# ════════════════════════════════════════════════════════════════════

def _norm(path: str) -> str:
    return str(path or "").replace("\\", "/").strip("/")


def _is_excluded(rel: str, prefixes: Iterable[str]) -> bool:
    """路径是否落在某个前缀（或通配模式）下

    【下划线前缀的例外】`data/_` 这类"临时文件统称"要匹配 `data/_sh3.log`、
    `data/_ciart…/`（文件名本身以 _ 开头，不是"目录 + /"），所以前缀以 `_` 结尾时
    按纯 startswith 判。否则噪声会绕过黑名单进包（2026-12-06 实测 509 MB）。

    【通配条目（2026-12-07）】黑名单此前只认**字面前缀** ⇒ `data/llm_monitor_last`
    永远匹配不到 `data/llm_monitor_last.json`（条目形同虚设，噪声照样进包）。
    含 `* ? [` 的条目按 fnmatch 判：fnmatch 的 `*` 也匹配 `/`，所以
    `data/test_*` 同时命中目录本身与它下面的文件，不必逐个拼祖先。
    """
    rel = _norm(rel)
    for raw in prefixes:
        p = _norm(raw)
        if not p:
            continue
        if _has_glob(p):
            if fnmatch.fnmatch(rel, p):
                return True
            continue
        if p.endswith("_"):
            if rel == p or rel.startswith(p):
                return True
        elif rel == p or rel.startswith(p + "/"):
            return True
    return False


def _walk_files(root: str, rel_dir: str, skip_dirs: Sequence[str] = ()) -> List[str]:
    """目录下的相对文件路径（不跟随符号链接；按字典序）"""
    base = os.path.join(root, rel_dir)
    out: List[str] = []
    if not os.path.isdir(base):
        return out
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = sorted(d for d in dirnames if d not in (".git", "__pycache__"))
        rel_dirpath = _norm(os.path.relpath(dirpath, root))
        if skip_dirs and _is_excluded(rel_dirpath, skip_dirs):
            dirnames[:] = []
            continue
        for name in sorted(filenames):
            out.append(_norm(os.path.join(rel_dirpath, name)))
    return out


def _has_glob(rel: str) -> bool:
    """路径里有没有通配符（* ? [...]）"""
    return any(ch in str(rel or "") for ch in "*?[")


def _exists(root: str, rel: str) -> bool:
    rel = _norm(rel)
    if _has_glob(rel):
        return bool(_glob.glob(os.path.join(root, rel)))
    return os.path.exists(os.path.join(root, rel))


def _expand(root: str, rel: str) -> List[str]:
    """把「文件或目录」展开成文件清单（目录递归；支持 * ? [...] 通配）

    【为什么需要通配】会话摘要（data/summary*.txt）、进化台账（data/evolution*.jsonl）、
    工具路由（data/tool_router*.json）文件名带随机后缀/版本，无法逐个写死；
    目录条目只认精确路径时这些文件会**静默漏掉**（2026-12-06 补完整备份时发现）。
    """
    rel = _norm(rel)
    if _has_glob(rel):
        out: List[str] = []
        for full in _glob.glob(os.path.join(root, rel)):
            if os.path.isdir(full):
                out.extend(_walk_files(root, _norm(os.path.relpath(full, root))))
            elif os.path.isfile(full):
                out.append(_norm(os.path.relpath(full, root)))
        return sorted(set(out))
    full = os.path.join(root, rel)
    if os.path.isdir(full):
        return _walk_files(root, _norm(rel))
    if os.path.isfile(full):
        return [_norm(rel)]
    return []


def _size(root: str, rels: Sequence[str]) -> int:
    total = 0
    for rel in rels:
        try:
            total += os.path.getsize(os.path.join(root, rel))
        except OSError:
            continue
    return total


def tracked_files(root: str) -> List[str]:
    """git 跟踪文件（不是 git 仓库时回退为遍历，排除代码黑名单目录）

    【必须用 -z】git ls-files 默认对非 ASCII 路径做 C 风格转义并加双引号
    （core.quotepath）⇒ 会得到带引号的假路径，复制时在 Windows 上是非法文件名
    （2026-12-05 实伤）。-z 输出原始字节、以 NUL 分隔。
    """
    try:
        import subprocess
        # 父进程无控制台时，不加 CREATE_NO_WINDOW 的子进程会在 Windows 上弹黑窗（守卫要求字面出现）
        proc = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True,
                              timeout=60, **_proc.hidden_kwargs())
        if proc.returncode == 0:
            raw = proc.stdout.decode("utf-8", "replace")
            return [_norm(x) for x in raw.split("\0") if x.strip()]
    except Exception:  # noqa: BLE001 回退遍历
        pass
    out: List[str] = []
    for name in sorted(os.listdir(root)):
        full = os.path.join(root, name)
        if os.path.isfile(full):
            out.append(name)
        elif os.path.isdir(full) and not _is_excluded(name, CODE_EXCLUDE):
            out.extend(_walk_files(root, name, skip_dirs=CODE_EXCLUDE))
    return out


# ════════════════════════════════════════════════════════════════════
#  选择（默认集 / 校验 / 覆盖）
# ════════════════════════════════════════════════════════════════════

def _check_profile(profile: str) -> str:
    key = str(profile or "").strip().lower()
    if key not in PROFILES:
        raise SelectionError("未知 profile：%r（只支持 full / clone）" % (profile,),
                             code="E_TAKEAWAY_BAD_PROFILE")
    return key


def _check_id(raw: object) -> str:
    iid = str(raw or "").strip()
    if not iid:
        raise SelectionError("条目 id 为空", code="E_TAKEAWAY_BAD_ITEM")
    if iid not in ITEM_BY_ID:
        raise SelectionError("未知条目：%r（可用 id：%s）" % (iid, ", ".join(ITEM_IDS)),
                             code="E_TAKEAWAY_BAD_ITEM")
    return iid


def default_selection(profile: str) -> Dict[str, bool]:
    """某 profile 的默认勾选（= 升级前各白名单常量的并集）"""
    key = _check_profile(profile)
    field = "default_full" if key == "full" else "default_clone"
    return {i.id: bool(getattr(i, field)) for i in ITEMS}


def normalize_selection(profile: str, *, items: Optional[object] = None,
                        exclude: Optional[Sequence[str]] = None) -> Dict[str, bool]:
    """把请求里的 items / exclude 归一到「id → 是否包含」

    Args:
        profile: full / clone
        items:
            · Mapping {id: bool}：逐项覆盖默认值（未提到的保持默认）；
            · 字符串序列：完整选择（列出的为真，其余为假）；
            · None：用 profile 默认值。
        exclude: 要排除的 id（必选项 ⇒ E_TAKEAWAY_REQUIRED，不是静默忽略）。

    Raises:
        SelectionError: 未知 profile / 未知 id / 试图排除必选项。
    """
    base = default_selection(profile)
    if items is not None:
        if isinstance(items, Mapping):
            for raw_id, flag in items.items():
                iid = _check_id(raw_id)
                if ITEM_BY_ID[iid].required and not flag:
                    raise SelectionError(
                        "「%s」是必须项，不能取消（代码骨架/前端产物/启动配置）"
                        % ITEM_BY_ID[iid].label, code="E_TAKEAWAY_REQUIRED")
                base[iid] = bool(flag)
        elif isinstance(items, (list, tuple, set, frozenset)):
            base = {iid: False for iid in ITEM_IDS}
            for raw_id in items:
                base[_check_id(raw_id)] = True
        else:
            raise SelectionError("items 必须是对象或 id 数组", code="E_TAKEAWAY_BAD_ITEM")
    for raw_id in exclude or ():
        iid = _check_id(raw_id)
        if ITEM_BY_ID[iid].required:
            raise SelectionError("「%s」是必须项，不能排除" % ITEM_BY_ID[iid].label,
                                 code="E_TAKEAWAY_REQUIRED")
        base[iid] = False
    for iid in REQUIRED_IDS:
        base[iid] = True
    return base


# ════════════════════════════════════════════════════════════════════
#  跟踪清单的归属（保证「没有孤儿」：每个跟踪文件都能被一个条目认领）
# ════════════════════════════════════════════════════════════════════

def _match_tracked(rel: str, globs: Sequence[str]) -> bool:
    rel = _norm(rel)
    for g in globs:
        raw = str(g or "")
        if raw.strip() == "*":
            return True
        if raw.endswith("/"):
            if rel.startswith(_norm(raw) + "/"):
                return True
        elif rel == _norm(raw):
            return True
    return False


def _match_fs_glob(rel: str, raw: str) -> bool:
    """数据路径是否落在某条目的 globs 里（目录前缀 / 精确 / 通配）"""
    rel = _norm(rel)
    pattern = str(raw or "")
    if pattern.strip() == "*":
        return True
    if _has_glob(pattern):
        return fnmatch.fnmatch(rel, _norm(pattern))
    # 目录条目（如 "data/lifetrace"）即使没写末尾斜杠也要按前缀认领；
    # 文件条目加 "/" 后不会误伤其它路径。
    return rel == _norm(pattern) or rel.startswith(_norm(pattern) + "/")


def claimed_by_other_items(rel: str) -> bool:
    """这条 data/ 路径是否已被**其它条目**认领（与勾没勾无关）"""
    for item in ITEMS:
        if item.id == "data_rest" or item.source != SOURCE_FS:
            continue
        if item.group == "offline" or item.id == "static":
            continue
        for pattern in item.globs:
            if _match_fs_glob(rel, pattern):
                return True
    return False


def data_rest_files(root: str) -> List[str]:
    """未被任何条目认领、也不是噪声的 data/ 文件（full 的兜底）

    【为什么按 globs 判归属而不是"已选文件的差集"】差集只能算出**已勾选**条目的文件，
    未勾选的可选条目（lifetrace/replays…）会被兜底条目顺手带走 —— 用户取消勾选就失效了。
    """
    out: List[str] = []
    for rel in _walk_files(root, "data"):
        if _is_excluded(rel, DATA_NEVER) or is_secret_path(rel):
            continue
        if claimed_by_other_items(rel):
            continue
        out.append(rel)
    return sorted(out)


# ════════════════════════════════════════════════════════════════════
#  data/ 顶层归类闸（2026-12-07）
# ════════════════════════════════════════════════════════════════════

#: 已确认「可以交给 data_rest 兜底带走」的 data/ 顶层名基线（committed，随仓库走）
DATA_TOP_LEVEL_BASELINE = "config/takeaway_data_top_level.json"
DATA_TOP_LEVEL_FORMAT = "yunshu.takeaway.data_top_level.v1"

DATA_TOP_LEVEL_HINT = (
    "新增 data/ 顶层路径必须**显式**处置：加一条目录条目（include）或进 DATA_NEVER（噪声）；"
    "确认「就该由 data_rest 兜底带走」后重生成基线并提交："
    "python scripts/data_top_level_baseline.py --write"
)


def data_top_level_unclaimed(root: str) -> List[str]:
    """data/ 顶层里「没被任何条目认领、也不在 DATA_NEVER」的名字（排序）

    【为什么按顶层名判，而不是按文件判】data_rest 是**目录级**兜底：某个顶层目录一旦
    不被任何条目认领，里面今后长出来的文件都会被整目录静默带走。按文件判只能事后
    从包里发现（用户已经拿到手）；按顶层名判能在"第一次出现"就提示。
    本机实测（2026-12-07）：2329 个顶层名里 174 个未归类（28 个目录），data_rest 实带 222 个文件。
    """
    base = os.path.join(root, "data")
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return []
    out: List[str] = []
    for name in names:
        rel = "data/" + name
        if _is_excluded(rel, DATA_NEVER) or is_secret_path(rel):
            continue
        if claimed_by_other_items(rel):
            continue
        out.append(name)
    return out


def fold_data_top_level(name: str) -> str:
    """名字里的数字串折成 `*`（按日期滚动的台账每天换名，不该每天报"新增"）

    例：`skill_usage_events-2026-10-28.jsonl` ⇒ `skill_usage_events-*-*-*.jsonl`。
    """
    return re.sub(r"\d+", "*", str(name or ""))


def data_top_level_patterns(names: Iterable[str]) -> List[str]:
    """把基线里「带数字的名字」折成 glob 模式（不含数字的名字折完等于自身，不进模式表）"""
    out = set()
    for name in names:
        folded = fold_data_top_level(name)
        if folded != str(name):
            out.add(folded)
    return sorted(out)


def load_data_top_level_baseline(root: str) -> Dict[str, object]:
    """读 data/ 顶层基线（缺失/坏文件 ⇒ names 空 + error 非空；闸按 fail-closed 判）"""
    path = os.path.join(root, *DATA_TOP_LEVEL_BASELINE.split("/"))
    try:
        with open(path, "r", encoding="utf-8") as fh:
            doc = json.load(fh)
    except OSError as exc:
        reason = getattr(exc, "strerror", None) or type(exc).__name__
        return {"names": [], "patterns": [], "error":
                "读不到基线 %s（%s）" % (DATA_TOP_LEVEL_BASELINE, reason)}
    except ValueError:
        return {"names": [], "patterns": [], "error":
                "基线不是合法 JSON：%s" % DATA_TOP_LEVEL_BASELINE}
    if not isinstance(doc, Mapping):
        return {"names": [], "patterns": [], "error":
                "基线不是 JSON 对象：%s" % DATA_TOP_LEVEL_BASELINE}
    raw_names = doc.get("names")
    if not isinstance(raw_names, list):
        return {"names": [], "patterns": [], "error":
                "基线缺 names 数组：%s" % DATA_TOP_LEVEL_BASELINE}
    names = sorted({str(n).strip() for n in raw_names if str(n).strip()})
    fold = str(doc.get("fold") or "digits").strip().lower()
    if fold in ("digits", "digit"):
        patterns = data_top_level_patterns(names)
    elif fold == "none":
        patterns = []
    else:
        return {"names": names, "patterns": [], "error":
                "基线 fold 只认 digits / none（当前 %r）" % fold}
    return {"names": names, "patterns": patterns, "fold": fold, "error": ""}


def takeaway_data_gate(root: str, *,
                       baseline: Optional[Mapping[str, object]] = None) -> Dict[str, object]:
    """构建前的 data/ 顶层归类闸（只给判据；拦不拦由调用方决定）

    Returns:
        ok：没有新增未归类名、且基线可读；
        unclassified：新增名字（最多 50 个，够人看）；
        counts / baseline / baseline_error / hint：给日志与状态用。
    """
    names = data_top_level_unclaimed(root)
    base = dict(baseline) if baseline is not None else load_data_top_level_baseline(root)
    known = {str(n) for n in (base.get("names") or [])}
    patterns = [str(p) for p in (base.get("patterns") or [])]
    new: List[str] = []
    for name in names:
        if name in known:
            continue
        folded = fold_data_top_level(name)
        if patterns and any(fnmatch.fnmatch(folded, pat) for pat in patterns):
            continue
        new.append(name)
    err = str(base.get("error") or "")
    return {
        "format": DATA_TOP_LEVEL_FORMAT,
        "ok": bool(not new and not err),
        "unclassified": new[:50],
        "new_count": len(new),
        "counts": {"unclaimed": len(names), "baseline": len(known), "new": len(new)},
        "baseline": DATA_TOP_LEVEL_BASELINE,
        "baseline_error": err,
        "fold": "digits",
        "hint": DATA_TOP_LEVEL_HINT,
    }


# ════════════════════════════════════════════════════════════════════
#  新增归类与一键处理（2026-12-09，Owner：默认不调 LLM）
# ════════════════════════════════════════════════════════════════════

#: 噪声同族（DATA_NEVER 现有条目的形态；只用于**建议**，真正落地必须显式确认）
NEW_NOISE_RE = re.compile(
    r"^(?:"
    r"_.*|.*(?:logs?|tmp|temp|cache|caches|exports?|reports?|backups?|snapshots?|shots?"
    r"|artifacts?|art|ci|junit|probe|demo|test|tests|stress|simulation|mock|benchmark"
    r"|traces?|metrics?|monitor|state|planning|maintenance)"
    r".*)$",
    re.IGNORECASE,
)

#: 顶层名里混了这些扩展名 ⇒ 不该按"运行期数据"静默兜底（规则判不了，交人/LLM）
NEW_CODE_EXTS = (".py", ".ps1", ".sh", ".bat", ".cmd", ".exe", ".dll", ".js", ".ts", ".tsx")

#: 影响面扫描上限：目录页 GET 里不能为一个新顶层名走 30 万文件（lifetrace 量级）
NEW_IMPACT_MAX_FILES = 2000

_NEW_APPLY_LOCK = threading.Lock()


def new_top_level_impact(root: str, name: str) -> Dict[str, object]:
    """一个 data/ 顶层新增名的真实影响面（文件数 / 字节 / 是否含代码）"""
    rel = "data/" + str(name)
    base = os.path.join(os.path.abspath(root), "data", str(name))
    files: List[str] = []
    truncated = False
    if os.path.isfile(base):
        files = [rel]
    else:
        stop = False
        for dirpath, _dirnames, filenames in os.walk(base):
            for fn in filenames:
                full = os.path.join(dirpath, fn)
                r = os.path.relpath(full, root).replace(os.sep, "/")
                if _is_excluded(r, DATA_NEVER) or is_secret_path(r):
                    continue
                files.append(r)
                if len(files) >= NEW_IMPACT_MAX_FILES:
                    truncated = True
                    stop = True
                    break
            if stop:
                break
    nbytes = 0
    for r in files:
        try:
            nbytes += os.path.getsize(os.path.join(root, *r.split("/")))
        except OSError:
            pass
    return {"files": len(files), "bytes": nbytes, "truncated": truncated,
            "has_code": any(os.path.splitext(r)[1].lower() in NEW_CODE_EXTS for r in files)}


def classify_new_top_level(name: str, impact: Mapping[str, object]) -> str:
    """无 LLM 三档：noise / ask_owner / baseline"""
    if NEW_NOISE_RE.match(str(name)):
        return "noise"
    if impact.get("has_code") or int(impact.get("files") or 0) == 0:
        return "ask_owner"
    return "baseline"


def new_top_level_report(root: str) -> Dict[str, object]:
    """新增 data/ 顶层名 + 每条的规则建议（与 scripts/takeaway_new_report.py 同源）"""
    gate = takeaway_data_gate(root)
    rows: List[Dict[str, object]] = []
    for name in list(gate.get("unclassified") or []):
        imp = new_top_level_impact(root, str(name))
        bucket = classify_new_top_level(str(name), imp)
        rows.append({"name": str(name), **imp, "suggestion": bucket})
    counts = {"noise": 0, "baseline": 0, "ask_owner": 0}
    for row in rows:
        counts[str(row["suggestion"])] += 1
    return {
        "ok": bool(gate.get("ok")),
        "baseline": gate.get("baseline"),
        "baseline_error": gate.get("baseline_error"),
        "new_count": int(gate.get("new_count") or 0),
        "rows": rows,
        "counts": counts,
        "hint": gate.get("hint"),
    }


def render_data_never_source(source: str, names: Sequence[str]) -> str:
    """把名字追加进 DATA_NEVER = (...)（返回新源码；调用方负责原子写）

    只做**行级插入**，随后 ast.parse 复核；任何异常都不返回半成品。
    已存在的名字跳过（幂等）；空名字/非顶层名（含 / ..）直接拒绝。
    """
    import ast as _ast
    tree = _ast.parse(source)  # 先证明输入可解析，再谈插入
    tuple_node = None
    for node in tree.body:
        if (isinstance(node, _ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], _ast.Name)
                and node.targets[0].id == "DATA_NEVER"
                and isinstance(node.value, _ast.Tuple)):
            tuple_node = node
            break
    if tuple_node is None:
        raise SelectionError("DATA_NEVER 不是顶层元组赋值", code="E_TAKEAWAY_IO")
    existing = {str(e.value) for e in tuple_node.value.elts
                if isinstance(e, _ast.Constant) and isinstance(e.value, str)}
    wanted: List[str] = []
    for raw in names:
        name = str(raw or "").strip()
        if not name or "/" in name or "\\" in name or name in (".", ".."):
            raise SelectionError("非法的 data/ 顶层名：%r" % raw, code="E_TAKEAWAY_BAD_ITEM")
        entry = "data/" + name
        if entry in existing or entry in wanted:
            continue
        wanted.append(entry)
    if not wanted:
        return source
    lines = source.splitlines(keepends=True)
    starts = [i for i, line in enumerate(lines) if line.strip() == "DATA_NEVER = ("]
    if len(starts) != 1:
        raise SelectionError("DATA_NEVER 定义不是唯一的顶层元组", code="E_TAKEAWAY_IO")
    start = starts[0]
    ends = [i for i in range(start + 1, len(lines)) if lines[i].rstrip() == ")"]
    if not ends:
        raise SelectionError("DATA_NEVER 元组没有闭合行", code="E_TAKEAWAY_IO")
    end = ends[0]
    # 幂等：注释头只在该区段还没有时插一次 —— 否则每处理一批新名字就多一行重复注释
    # （2026-12-10 实伤：DATA_NEVER 里出现了连续两行同样的注释）
    header = "    # 2026-12-09 新增盘点一键处理（Owner 确认）：\n"
    insert = [] if header in lines[start:end] else [header]
    insert += ['    "%s",\n' % entry for entry in wanted]
    new_source = "".join(lines[:end] + insert + lines[end:])
    _ast.parse(new_source)  # 语法闸：宁可 500，也不写坏模块
    return new_source


def _write_text_atomic(path: str, text: str) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    os.replace(tmp, path)


def apply_new_top_level(root: str, names: Optional[Sequence[str]] = None, *,
                        allow_owner: bool = False,
                        decisions: Optional[Mapping[str, str]] = None,
                        catalog_path: Optional[str] = None,
                        baseline_path: Optional[str] = None,
                        update_memory: bool = True,
                        verify: bool = True) -> Dict[str, object]:
    """按规则落地 noise / baseline 两类新增（不碰 ask_owner）

    安全边界：
      * 只接受**当前报告里真实存在**的顶层名（客户端不能编名字）；
      * 先写临时文件再 os.replace；任一步失败回滚两个文件与内存；
      * ask_owner 永远不自动处理（除非 allow_owner=True，由调用方显式承担）。
    """
    root = os.path.abspath(root)
    report = new_top_level_report(root)
    rows = {str(r["name"]): r for r in report["rows"]}
    requested = None
    if names is not None:
        requested = {str(n).strip() for n in names if str(n).strip()}
        unknown = sorted(requested - set(rows))
        if unknown:
            raise SelectionError("未知的 data/ 顶层名：%s" % "、".join(unknown[:5]),
                                 code="E_TAKEAWAY_BAD_ITEM")
    forced: Dict[str, str] = {}
    for raw_name, raw_decision in (decisions or {}).items():
        name = str(raw_name).strip()
        decision = str(raw_decision).strip()
        if name not in rows:
            raise SelectionError("未知的 data/ 顶层名：%s" % name, code="E_TAKEAWAY_BAD_ITEM")
        if decision not in ("baseline", "data_never"):
            raise SelectionError("人工处置只认 baseline / data_never",
                                 code="E_TAKEAWAY_BAD_ITEM")
        forced[name] = decision
    chosen = [r for name, r in rows.items() if requested is None or name in requested]

    def bucket_of(row: Mapping[str, object]) -> str:
        name = str(row["name"])
        if name in forced:
            return "data_never" if forced[name] == "data_never" else "baseline"
        return str(row.get("suggestion") or "")

    noise = [str(r["name"]) for r in chosen if bucket_of(r) in ("noise", "data_never")]
    baseline = [str(r["name"]) for r in chosen if bucket_of(r) == "baseline"]
    owner = [str(r["name"]) for r in report["rows"]
             if r.get("suggestion") == "ask_owner" and str(r["name"]) not in forced]
    if allow_owner:
        baseline += owner
        owner = []
    if not noise and not baseline:
        if owner:
            raise SelectionError("这些新增规则判不了，需要 Owner/LLM 拍板：%s"
                                 % "、".join(owner[:8]), code="E_TAKEAWAY_NEEDS_OWNER")
        return {"ok": True, "applied": [], "data_never": [], "baseline": [],
                "needs_owner": [], "changed": [], "verify": report}

    cat_path = catalog_path or os.path.abspath(__file__)
    base_path = baseline_path or os.path.join(root, *DATA_TOP_LEVEL_BASELINE.split("/"))
    with _NEW_APPLY_LOCK:
        src_old = None
        base_old = None
        try:
            if noise:
                with open(cat_path, "r", encoding="utf-8", newline="") as fh:
                    src_old = fh.read()
                _write_text_atomic(cat_path, render_data_never_source(src_old, noise))
            if baseline:
                base = load_data_top_level_baseline(root)
                if base.get("error"):
                    raise SelectionError(str(base["error"]), code="E_TAKEAWAY_IO")
                try:
                    with open(base_path, "r", encoding="utf-8", newline="") as fh:
                        base_old = fh.read()
                except OSError:
                    base_old = None
                names_now = sorted({str(n) for n in (base.get("names") or [])} | set(baseline))
                doc = {
                    "format": DATA_TOP_LEVEL_FORMAT,
                    "note": ("这些 data/ 顶层名当前都交给 data_rest 兜底带走（已确认可接受）。"
                             "新增顶层名默认告警：要么加目录条目（include），要么进 DATA_NEVER，"
                             "确认就该兜底后再 --write 重生成并提交。"),
                    "fold": str(base.get("fold") or "digits"),
                    "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                    "names": names_now,
                }
                _write_text_atomic(base_path,
                                   json.dumps(doc, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
            if update_memory and noise:
                global DATA_NEVER
                DATA_NEVER = tuple(DATA_NEVER) + tuple("data/" + n for n in noise)
        except Exception:
            # 回滚：文件恢复原字节；内存不动（写成功后才改）
            if src_old is not None:
                try:
                    _write_text_atomic(cat_path, src_old)
                except OSError:
                    pass
            if base_old is not None:
                try:
                    _write_text_atomic(base_path, base_old)
                except OSError:
                    pass
            raise
    after = new_top_level_report(root) if verify else report
    return {
        "ok": True,
        "applied": noise + baseline,
        "data_never": noise,
        "baseline": baseline,
        "needs_owner": owner,
        "changed": ([os.path.relpath(cat_path, root).replace(os.sep, "/")] if noise else [])
                   + ([os.path.relpath(base_path, root).replace(os.sep, "/")] if baseline else []),
        "commit_required": True,
        "verify": after,
    }

def decide_new_top_level(root: str, name: str, decision: str, *,
                         catalog_path: Optional[str] = None,
                         baseline_path: Optional[str] = None,
                         update_memory: bool = True) -> Dict[str, object]:
    """人工处置一个 ask_owner 新增：baseline（兜底带走）/ data_never（永不带走）"""
    report = new_top_level_report(root)
    row = next((r for r in report["rows"] if str(r["name"]) == str(name)), None)
    if row is None:
        raise SelectionError("未知的 data/ 顶层名：%s" % name, code="E_TAKEAWAY_BAD_ITEM")
    if str(row.get("suggestion")) != "ask_owner":
        raise SelectionError("这个新增不需要人工处置（规则已能判断）",
                             code="E_TAKEAWAY_BAD_ITEM")
    return apply_new_top_level(root, [name], decisions={str(name): str(decision)},
                               catalog_path=catalog_path, baseline_path=baseline_path,
                               update_memory=update_memory, verify=True)

def reload_data_never() -> Tuple[str, ...]:
    """从磁盘重新读取 DATA_NEVER（一键到底在**另一个进程**里改了源码，本进程要跟上）

    只做 AST 常量提取，不 exec 整个模块；失败时保留旧值并抛错，由调用方决定是否忽略。
    """
    global DATA_NEVER
    import ast as _ast
    with open(os.path.abspath(__file__), "r", encoding="utf-8", newline="") as fh:
        tree = _ast.parse(fh.read())
    for node in tree.body:
        if (isinstance(node, _ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], _ast.Name)
                and node.targets[0].id == "DATA_NEVER"
                and isinstance(node.value, _ast.Tuple)):
            values = tuple(str(e.value) for e in node.value.elts
                           if isinstance(e, _ast.Constant) and isinstance(e.value, str))
            DATA_NEVER = values
            return values
    raise ValueError("DATA_NEVER 不是顶层元组赋值")

def is_secret_path(rel: str) -> bool:
    """密钥类文件：绝不当代码带走（.env 只走 env 条目；.example 除外）"""
    rel = _norm(rel)
    if rel == ".env" or (rel.startswith(".env.") and not rel.endswith(".example")):
        return True
    return rel == ".secure_config.json"


def tracked_pool(tracked: Sequence[str], *, section: str) -> List[str]:
    """把跟踪清单分成 code 池 / docs 池（并剔除 CODE_EXCLUDE 与密钥文件）

    section="code"：非 data/、非 docs/ 的跟踪文件；
    section="docs"：docs/ 下的跟踪文件。
    """
    out: List[str] = []
    for raw in tracked:
        rel = _norm(raw)
        if not rel or _is_excluded(rel, CODE_EXCLUDE) or is_secret_path(rel):
            continue
        if section == "docs":
            if rel.startswith("docs/"):
                out.append(rel)
        else:
            # static/ 由 static 条目按**文件系统**展开（构建产物多数未跟踪）；
            # 跟踪清单里的 static 文件不再进代码池，避免 app/static 与 static/ 两份
            if rel.startswith("data/") or rel.startswith("docs/") or rel.startswith("static/"):
                continue
            out.append(rel)
    return out


def assign_tracked(tracked: Sequence[str], *, section: str) -> Dict[str, List[str]]:
    """跟踪文件 → 条目（按 ITEMS 顺序，先到先得；* 兜底）"""
    pool = tracked_pool(tracked, section=section)
    ids = [i.id for i in ITEMS
           if i.source == SOURCE_TRACKED and (
               i.group == "docs" if section == "docs" else i.group in ("code", "frontend"))]
    out: Dict[str, List[str]] = {iid: [] for iid in ids}
    for rel in pool:
        for iid in ids:
            if _match_tracked(rel, ITEM_BY_ID[iid].globs):
                out[iid].append(rel)
                break
    return out


# ════════════════════════════════════════════════════════════════════
#  实测体积
# ════════════════════════════════════════════════════════════════════

def offline_pack_source_dir(root: str) -> str:
    """最近一次构建的离线包**根目录**（wheelhouse/runtime 所在层；没有 ⇒ ""）

    构建工作区是 data/exports/_offline_build/<分身>/pack：wheelhouse / requirements.lock /
    runtime 直接在 pack 下（**不是** pack/offline/，2026-12-06 端到端实测纠正）。
    仓库根本身通常没有 offline/，所以「离线依赖/随包运行时」两条的体积只能从这里量。
    """
    base = os.path.join(os.path.abspath(root), "data", "exports", "_offline_build")
    if not os.path.isdir(base):
        return ""
    best: Optional[Tuple[float, str]] = None
    try:
        names = os.listdir(base)
    except OSError:
        return ""
    for name in names:
        folder = os.path.join(base, name, "pack")
        if not os.path.isdir(folder):
            continue
        # 只认"真的像离线包"的目录：上次失败的构建可能留了空 pack
        if not (os.path.isdir(os.path.join(folder, "wheelhouse"))
                or os.path.isdir(os.path.join(folder, "runtime"))):
            continue
        try:
            stamp = os.path.getmtime(folder)
        except OSError:
            continue
        if best is None or stamp > best[0]:
            best = (stamp, folder)
    return best[1] if best else ""


def _offline_files(root: str, item: CatalogItem) -> List[str]:
    """离线条目 → 文件清单（绝对路径；从最近构建的离线包里量）"""
    source = offline_pack_source_dir(root)
    if not source:
        return []
    out: List[str] = []
    for raw in item.globs:
        part = _norm(raw)
        if part.startswith("offline/"):
            part = part[len("offline/"):]
        full = os.path.join(source, part)
        if os.path.isdir(full):
            for dirpath, dirnames, filenames in os.walk(full):
                dirnames[:] = sorted(x for x in dirnames if x != "__pycache__")
                for name in filenames:
                    out.append(os.path.join(dirpath, name))
        elif os.path.isfile(full):
            out.append(full)
    return sorted(set(out))


def item_files(root: str, item: CatalogItem,
               tracked: Optional[Sequence[str]] = None) -> List[str]:
    """条目 → 文件清单（相对仓库的路径；离线条目返回绝对路径，见 _offline_files）"""
    if item.id == "data_rest":
        return data_rest_files(root)
    if item.source == SOURCE_ENV:
        return [rel for rel in item.globs if _exists(root, rel)]
    if item.source == SOURCE_OFFLINE:
        return _offline_files(root, item)
    if item.source == SOURCE_FS:
        out: List[str] = []
        for rel in item.globs:
            if _is_excluded(rel, DATA_NEVER):
                continue
            out.extend(_expand(root, rel))
        return out
    files = tracked if tracked is not None else tracked_files(root)
    section = "docs" if item.group == "docs" else "code"
    assigned = assign_tracked(files, section=section)
    return list(assigned.get(item.id, []))


def measure_items(root: str, *, tracked: Optional[Sequence[str]] = None,
                  items: Optional[Sequence[CatalogItem]] = None
                  ) -> Dict[str, Dict[str, object]]:
    """逐条目实测（文件数 + 字节数）；纯读文件系统

    truncated=True 表示该条目超过 MAX_FILES_PER_ITEM 后停止（体积少算，
    必须如实标注，不许当成完整值）。
    """
    root = os.path.abspath(root)
    if tracked is None:
        tracked = tracked_files(root)
    out: Dict[str, Dict[str, object]] = {}
    for item in (items or ITEMS):
        files = item_files(root, item, tracked)
        truncated = len(files) > MAX_FILES_PER_ITEM
        if truncated:
            files = files[:MAX_FILES_PER_ITEM]
        out[item.id] = {"files": len(files), "bytes": int(_size(root, files)),
                        "truncated": bool(truncated)}
    return out


# ── 体积缓存（磁盘 + 内存；后台线程量）────────────────────────────────

_CACHE_LOCK = threading.Lock()
_MEASURING: set = set()
_MEMORY: Dict[str, Tuple[float, Dict[str, Dict[str, object]]]] = {}


def repo_root() -> str:
    """仓库根（本模块位于 <repo>/agent/subagent/）"""
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def size_cache_path(root: str) -> str:
    return os.path.join(os.path.abspath(root), "data", "exports", "takeaway",
                        "catalog_sizes.json")


def load_size_cache(root: str) -> Dict[str, Dict[str, object]]:
    """读体积缓存（坏文件按没有缓存处理；不抛）"""
    path = size_cache_path(root)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError):
        return {}
    raw_items = doc.get("items") if isinstance(doc, Mapping) else None
    if not isinstance(raw_items, Mapping):
        return {}
    out: Dict[str, Dict[str, object]] = {}
    for iid, entry in raw_items.items():
        if iid not in ITEM_BY_ID or not isinstance(entry, Mapping):
            continue
        out[str(iid)] = dict(entry)
    return out


def _save_size_cache(root: str, entries: Mapping[str, Mapping[str, object]]) -> None:
    path = size_cache_path(root)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    doc = {
        "format": CATALOG_FORMAT + ".sizes",
        "measured_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "items": {iid: dict(entry) for iid, entry in entries.items()},
    }
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=1)
        fh.write("\n")
    os.replace(tmp, path)


def _entry_fresh(entry: Mapping[str, object], ttl: int) -> bool:
    try:
        measured = float(entry.get("measured_epoch"))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False
    return (time.time() - measured) <= max(0, int(ttl))


def _entry_epoch(entry: Mapping[str, object]) -> float:
    try:
        return float(entry.get("measured_epoch") or 0)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0


def _offline_cache_stale(sizes: Mapping[str, Mapping[str, object]],
                         newest_pack: float) -> bool:
    """离线包比缓存新 ⇒ 离线两条的旧体积不可信（刚构建完曾显示 0 B）"""
    if newest_pack <= 0:
        return False
    return any(_entry_epoch(sizes.get(iid, {})) < newest_pack
               for iid in ("offline_wheelhouse", "offline_runtime"))


def _measure_worker(root: str, ttl: int) -> None:
    try:
        tracked = tracked_files(root)
        measured = measure_items(root, tracked=tracked)
        stamp = time.time()
        entries = {iid: {**val, "measured_epoch": stamp} for iid, val in measured.items()}
        with _CACHE_LOCK:
            _MEMORY[root] = (stamp, measured)
        _save_size_cache(root, entries)
    except Exception:  # noqa: BLE001 后台线程不许把进程带走
        pass
    finally:
        with _CACHE_LOCK:
            _MEASURING.discard(root)


def ensure_measurement(root: str, *, ttl: int = SIZE_CACHE_TTL,
                       force: bool = False) -> bool:
    """确保体积在后台被测量（单飞）；返回 True 表示「正在测量」"""
    root = os.path.abspath(root)
    if not force:
        cached = load_size_cache(root)
        if cached and all(_entry_fresh(cached.get(iid, {}), ttl) for iid in ITEM_IDS):
            return False
    with _CACHE_LOCK:
        if root in _MEASURING:
            return True
        _MEASURING.add(root)
    threading.Thread(target=_measure_worker, args=(root, ttl),
                     name="takeaway-catalog-measure", daemon=True).start()
    return True


def is_measuring(root: str) -> bool:
    with _CACHE_LOCK:
        return os.path.abspath(root) in _MEASURING


# ════════════════════════════════════════════════════════════════════
#  下发给 UI 的目录（条目 + 实测体积 + 两种 profile 的默认集）
# ════════════════════════════════════════════════════════════════════

def human_bytes(n: Optional[int]) -> str:
    """人类可读体积（None ⇒ 破折号，不假装是 0）"""
    if n is None:
        return "—"
    value = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return ("%.0f %s" if unit == "B" else "%.1f %s") % (value, unit)
        value /= 1024
    return "%.1f GB" % value


def catalog_payload(root: str, *, sizes: Optional[Mapping[str, Mapping[str, object]]] = None,
                    measure: bool = True, refresh: bool = False,
                    ttl: int = SIZE_CACHE_TTL) -> Dict[str, object]:
    """目录 payload（条目 + 体积 + 默认集）

    Args:
        root: 仓库根
        sizes: 测试注入（id → {files, bytes}）；缺省读磁盘缓存
        measure: 缓存缺失/过期时是否在后台起测量（测试传 False）
        refresh: 强制重量（起后台线程）
        ttl: 缓存有效期（秒）
    """
    root = os.path.abspath(root)
    # 离线包比缓存新 ⇒ 旧体积不可信（刚构建完曾显示 0 B / "本机无"）
    source = offline_pack_source_dir(root)
    try:
        newest_pack = os.path.getmtime(source) if source else 0.0
    except OSError:
        newest_pack = 0.0
    if sizes is None:
        cached = load_size_cache(root)
        sizes = cached
        offline_stale = _offline_cache_stale(cached, newest_pack)
        if measure and (refresh or offline_stale or not cached or
                        not all(_entry_fresh(cached.get(iid, {}), ttl) for iid in ITEM_IDS)):
            ensure_measurement(root, ttl=ttl, force=refresh or offline_stale)
    items_out: List[Dict[str, object]] = []
    by_id: Dict[str, Dict[str, object]] = {}
    for item in ITEMS:
        raw = (sizes or {}).get(item.id) or {}
        if item.group == "offline" and raw and _entry_epoch(raw) < newest_pack:
            raw = {}  # 包比缓存新：按"没量过"下发（bytes=None ⇒ 前端轮询到重测完成）
        try:
            nbytes = int(raw.get("bytes")) if raw.get("bytes") is not None else None  # type: ignore[arg-type]
        except (TypeError, ValueError):
            nbytes = None
        try:
            nfiles = int(raw.get("files")) if raw.get("files") is not None else None  # type: ignore[arg-type]
        except (TypeError, ValueError):
            nfiles = None
        entry = {
            "id": item.id,
            "label": item.label,
            "group": item.group,
            "group_label": GROUP_LABELS.get(item.group, item.group),
            "source": item.source,
            "required": bool(item.required),
            "default_full": bool(item.default_full),
            "default_clone": bool(item.default_clone),
            "risk": item.risk,
            "secret": item.risk == "secret",
            "large": item.risk == "large",
            "notes": item.notes,
            "globs": list(item.globs),
            "files": nfiles,
            "bytes": nbytes,
            "size_text": human_bytes(nbytes),
            "available": bool(nfiles) if nfiles is not None else None,
            # ok=有实测值 / pending=还没量过 / stale=有旧值（会在后台重量）
            "size_state": ("ok" if nbytes is not None and _entry_fresh(raw, ttl)
                           else ("stale" if nbytes is not None else "pending")),
        }
        items_out.append(entry)
        by_id[item.id] = entry

    profiles_out: Dict[str, Dict[str, object]] = {}
    for prof in PROFILES:
        field = "default_full" if prof == "full" else "default_clone"
        ids = [i.id for i in ITEMS if getattr(i, field)]
        known = [by_id[i]["bytes"] for i in ids if by_id[i]["bytes"] is not None]
        complete = len(known) == len(ids)
        profiles_out[prof] = {
            "items": ids,
            "total_bytes": int(sum(known)) if known else 0,
            "total_text": human_bytes(int(sum(known))) if known else "—",
            "complete": complete,
            "has_secret": any(by_id[i]["secret"] for i in ids),
        }
    return {
        "format": CATALOG_FORMAT,
        "groups": [{"id": gid, "label": glabel} for gid, glabel in GROUPS],
        "items": items_out,
        "profiles": profiles_out,
        "required": list(REQUIRED_IDS),
        # data/ 顶层归类闸（只读判据；构建时按它提示"新增未归类会被兜底带走"）
        "data_top_level": takeaway_data_gate(root),
        "measuring": is_measuring(root),
        "complete": all(e["bytes"] is not None for e in items_out),
        "ttl_seconds": int(ttl),
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
