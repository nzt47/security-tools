"""并行多线委派工具（``fan_out``）—— 一次把 N 个任务**同时**派给 N 个子代理

【任务定位】
    ``delegate``（``agent/tools/subagent_tools.py``）是**串行单发**：一次调用只起一个
    子代理，且授予集是固定的只读 5 件套（写文件/Shell 刻意不在内）。而云枢的核心诉求是
    「多 Agent，不同的 Agent 各管一条线」——需要**同时**跑多条线，且每条线的子代理拿到
    的工具集应当是**那条主线档案装配出来的**（``data/agent_lines/*.yaml`` →
    ``agent/lines/assembler.py``）。本模块不新造并发原语，只做**接线 + 按主线装配**：

        tasks[]（每项八要素 + 可选 line）
          → 逐个八要素校验（**先全校验、后副作用**：任一不合格即整体拒绝）
          → 每个任务的 line → LineProfile → assemble() → SubAgentToolset.build()
          → SubagentLifecycleManager.delegate_many(specs, max_concurrency=…)
                （逐任务建分身 → DelegationExecutor.execute_many → 统一回收）
          → 逐任务结果汇总（部分成功如实报告）

【不易（四条硬约束）】
    1. **先全校验、后副作用**：所有任务的八要素先经 ``delegation.element_problems``
       逐个判定；任一项不合格 ⇒ 整体拒绝并点名「第几个任务缺哪一项」，**一个子代理都不起**。
       （校验入口与 ``delegate`` 同源，本模块不复制校验逻辑。）
    2. **授权集只来自主线装配**（申请 ∩ 授权 − §7.0 矩阵拒绝，fail-closed）：
       主线不存在/已停用 ⇒ **该任务失败**并说明原因，**绝不**回退成「给全量工具」。
       这条路是唯一的安全防线——``toolset._TOOL_OPERATION_RULES`` 只认 ``memory.read``
       这类抽象点名，对真实工具名（``write_file``）**不设防**，因此**授权清单本身就是防线**。
       （注意 ``LineRegistry.load`` **不**过滤 ``enabled``：主线"已停用"只能由调用方
       自己按 ``profile.enabled`` 判定——本模块就是这么做的。）
    3. **默认不授予 govern 平面工具**（``ext_install``/``generate_tool``/``connect_mcp``
       等会改变云枢自身能力集）：只有主线档案显式 ``allow_govern: true`` 才放行，且放行项
       一律进入 ``needs_approval`` 标注；未开启该开关的线，装配结果里的 govern 项会被
       再过滤一次（双保险，防装配口径漂移）。
    4. **单个子任务失败不得让整体失败**：结果信封恒为「逐任务 results + 计数」，
       执行器异常也在任务内收口，绝不外抛给工具循环。``ok`` 取「**至少有一个成功**」
       （见主流程里对 ok 语义的说明）。

【变易】
    - ``max_concurrency`` clamp 到 ``[1, DEFAULT_MAX_CONCURRENCY]``（§4.2 并发上限）；
    - 单次任务数上限 ``CP_FAN_OUT_MAX_TASKS``（默认 16）——本工具 risk=high，
      成本与副作用都会放大，故设一道明确的成本防线（越界报错而不是静默截断）；
    - 主管线缺省链：``task.line`` → 全局激活主线（``data/agent_lines/_active.json``）
      → 只读默认集（``subagent_tools._DEFAULT_SUBAGENT_TOOLS``）。
【简易】
    零第三方依赖；并发原语、执行器、工具裁剪、主线装配全部复用既有实现；
    handler 内一切异常收口为 ``ok=False``。

【为什么 per-task 授权走工厂参数（而不是 execute_many 的单值参数）】
    ``DelegationExecutor.execute_many(delegations, *, tools=…, authorized_capabilities=…)``
    的这两个参数是**整批共用**的（它逐条转调 ``self.execute(ctx, tools=…,
    authorized_capabilities=…)``），无法按任务区分。**逐任务**参数走与既有
    ``credentials_for`` 同款的**工厂参数**：``tools_for`` / ``authorized_for``
    （按 ctx 现算，见 ``agent/subagent/executor.py`` 的 ``execute_many``）。
    本模块两个工厂同源 = 该任务那条线的装配集，于是 ``SubAgentToolset.build``
    的「申请 ∩ 授权 − 矩阵拒绝」结果恰好等于该任务自己的授权集。
    另外仍把同一份授权集写进 ``ctx.metadata["authorized_capabilities"]``：
    它会随 task_file 物化给子代理（子代理因此知道自己被允许调用什么），
    也是旧版执行器的兜底路径；**权威来源始终是工厂参数**。

【后半程：技能面与提示词片段怎么用装配单（本模块只做"使用"，不做"判定"）】
    装配单（``agent/subagent/assembly.py``）除工具集外还给两样，本模块各按契约落位：

      | 装配单字段 | 落点 | 为什么是这里 |
      |---|---|---|
      | ``skills`` / ``skills_mode`` | ``ctx.metadata``（溯源三件）+ 逐任务信封 | 技能是**授权面**：只下发"允许哪些 id"，**不注入技能正文** |
      | ``prompt_note`` / ``prompt_source`` | ②约束 ``constraints``（追加一条带来源标注的文本）+ ``metadata.prompt_source`` | 子代理 system prompt 是云枢自有固定文本（§5.7 机制 1/2 不得拼接外来内容）；constraints 是父体自撰文本、随 task_file 物化，子代理真能读到 |

    **未装线 / 字段为空 ⇒ 行为与今天逐字一致**：不追加任何约束、metadata 里给空串
    （键始终在，便于消费方不写 ``.get`` 分支）、信封里 ``prompt_note_applied=False``。
    ``prompt_source`` 是"这段文本出自哪份档案"的唯一凭据，故必须来自装配单
    （提示词角色层合成），本模块不自己拼一个形似的来源串。

【为什么经由 ``SubagentLifecycleManager.delegate_many`` 而不是直接调 execute_many】
    分身纪律（``max_subagents`` 容量上限、TTL 取契约⑦、名称唯一性、执行后回收）
    属于生命周期管理器；直接调 ``execute_many`` 会绕过它（分身不可见、容量不受控）。
    ``delegate_many`` 是既有 ``delegate`` 的批量版：建分身 → ``execute_many`` → 回收，
    并发原语仍是既有实现，本模块只负责"按主线装配 + 逐任务结果汇总"。
"""

from __future__ import annotations

import json
import logging
import os
import threading
import uuid
from datetime import datetime
from typing import Any, Dict, List, Mapping, Tuple

from agent import tools as _tools

logger = logging.getLogger(__name__)

#: 单次任务数上限的环境变量覆盖入口（正整数；非法值按默认处理）
_ENV_MAX_TASKS = "CP_FAN_OUT_MAX_TASKS"

#: 全局放行「需确认」工具（A 级开关；默认关 = 派发前必须逐任务显式授权）
_ENV_ALLOW_APPROVAL_TOOLS = "CP_SUBAGENT_FANOUT_ALLOW_APPROVAL_TOOLS"

#: 单次 fan_out 最多派发的任务数（本工具 risk=high：每个任务都是一个真实子代理）
_DEFAULT_MAX_TASKS = 16

#: 审批扣留台账（运行期观测；data/monitoring 在 DATA_NEVER 里 ⇒ 不进带走包、
#: 也不会被 data 顶层归类闸当「新增名」点名——与 shadow 台账同一处口径）。
WITHHELD_LEDGER_RELPATH = os.path.join("data", "monitoring", "fan_out_withheld.jsonl")
_WITHHELD_LEDGER_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    WITHHELD_LEDGER_RELPATH)


def record_withheld_observation(items, *, path=None) -> bool:
    """把「这一批 fan_out 扣下了哪些需确认工具」落一行台账（best-effort）

    【为什么要有它】「审批闸门默认收窄是否长期保留」这个决定，之前只能靠翻对话记忆；
    口径 §29 的教训是同一条：**观察 N 天再决定的事，观察值必须落盘**，否则等于没观察。

    每次调用都写一行（含「没有扣留」的那种）——有了分母才知道「扣留频率」，
    只记扣留样本会把比率算成 100%。写失败只记 debug，绝不影响委派本身。
    """
    try:
        rows = []
        tools = set()
        total = 0
        with_withheld = 0
        for item in items or []:
            if not isinstance(item, Mapping):
                continue
            total += 1
            withheld = [str(x) for x in (item.get("withheld_approval") or [])]
            if withheld:
                with_withheld += 1
                tools.update(withheld)
            rows.append({"index": item.get("index"),
                         "line": str(item.get("line") or ""),
                         "tools": withheld})
        record = {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "tasks": total,
            "tasks_with_withheld": with_withheld,
            "withheld_tools": sorted(tools),
            "withheld_by_task": rows,
        }
        target = str(path or _WITHHELD_LEDGER_PATH)
        parent = os.path.dirname(target)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(target, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        return True
    except Exception as e:  # noqa: BLE001 旁路观测：失败不打断委派
        logger.debug("[fan_out] 扣留台账写入失败（不影响委派）: %s", e)
        return False


def read_withheld_observations(*, path=None) -> List[Dict[str, Any]]:
    """读扣留台账（只读；坏行跳过；文件不存在返回空表）。"""
    target = str(path or _WITHHELD_LEDGER_PATH)
    out: List[Dict[str, Any]] = []
    try:
        with open(target, encoding='utf-8', errors='replace') as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    out.append(row)
    except OSError:
        return []
    return out


def summarize_withheld_observations(rows=None, *, path=None) -> Dict[str, Any]:
    """汇总扣留台账（只读）：调用数 / 任务数 / 带扣留任务占比 / 工具与主线分布 / 按日。

    口径（Owner 等 1–2 周后据这些数判定是否恢复默认放宽）：
      - 比率 = sum(tasks_with_withheld) / sum(tasks)（分母含没有扣留的调用，
        否则只记扣留样本会把比率算成 100%）；
      - withheld_tools = 各工具被扣留的**任务次数**（同一任务扣多个工具各记一次）；
      - withheld_by_line = 带扣留任务所属主线分布；
      - 坏行 / 缺字段按 0 计，不抛。
    """
    if rows is None:
        rows = read_withheld_observations(path=path)
    calls = 0
    calls_with = 0
    tasks = 0
    tasks_with = 0
    tool_tasks: Dict[str, int] = {}
    line_tasks: Dict[str, int] = {}
    by_day: Dict[str, Dict[str, int]] = {}
    timestamps: List[str] = []

    def _int(value: Any) -> int:
        try:
            return max(0, int(value or 0))
        except (TypeError, ValueError):
            return 0

    for row in rows or ():
        if not isinstance(row, Mapping):
            continue
        calls += 1
        n_tasks = _int(row.get('tasks'))
        n_with = _int(row.get('tasks_with_withheld'))
        if n_tasks:
            n_with = min(n_tasks, n_with)
        elif n_with:
            n_tasks = n_with
        tasks += n_tasks
        tasks_with += n_with
        if n_with:
            calls_with += 1
        ts = str(row.get('ts') or '')
        if ts:
            timestamps.append(ts)
        day = ts[:10] if len(ts) >= 10 else ''
        if day:
            bucket = by_day.setdefault(
                day, {'calls': 0, 'tasks': 0, 'tasks_with_withheld': 0})
            bucket['calls'] += 1
            bucket['tasks'] += n_tasks
            bucket['tasks_with_withheld'] += n_with
        detail = row.get('withheld_by_task')
        if isinstance(detail, list) and detail:
            for entry in detail:
                if not isinstance(entry, Mapping):
                    continue
                tools = [str(t) for t in (entry.get('tools') or []) if str(t or '')]
                for tool in tools:
                    tool_tasks[tool] = tool_tasks.get(tool, 0) + 1
                if tools:
                    line = str(entry.get('line') or '(none)')
                    line_tasks[line] = line_tasks.get(line, 0) + 1
        else:
            for tool in [str(t) for t in (row.get('withheld_tools') or []) if str(t or '')]:
                tool_tasks[tool] = tool_tasks.get(tool, 0) + 1
    return {
        'calls': calls,
        'calls_with_withheld': calls_with,
        'tasks': tasks,
        'tasks_with_withheld': tasks_with,
        'withheld_ratio': round(tasks_with / tasks, 4) if tasks else None,
        'withheld_tools': dict(sorted(
            tool_tasks.items(), key=lambda kv: (-kv[1], kv[0]))),
        'withheld_tools_spread': len(tool_tasks),
        'withheld_by_line': dict(sorted(
            line_tasks.items(), key=lambda kv: (-kv[1], kv[0]))),
        'by_day': dict(sorted(by_day.items())),
        'first_ts': timestamps[0] if timestamps else '',
        'last_ts': timestamps[-1] if timestamps else '',
        'source': str(path or WITHHELD_LEDGER_RELPATH),
    }


#: 并发上限的合法下界（上界取 ``executor.DEFAULT_MAX_CONCURRENCY``）
MIN_CONCURRENCY = 1

#: 任务不是对象时的伪要素键（让它能出现在同一份 problems 里）
_STRUCTURE_KEY = "__task__"

#: 错误码
E_FAN_OUT_NO_TASKS = "E_FAN_OUT_NO_TASKS"
E_FAN_OUT_TOO_MANY_TASKS = "E_FAN_OUT_TOO_MANY_TASKS"
E_FAN_OUT_LINE_UNAVAILABLE = "E_FAN_OUT_LINE_UNAVAILABLE"
E_FAN_OUT_BATCH_FAILED = "E_FAN_OUT_BATCH_FAILED"
E_FAN_OUT_NO_RESULT = "E_FAN_OUT_NO_RESULT"


# 【为什么这里没有异常类】"点名的主线不可用 ⇒ 该任务失败、不回退成全量授权"这条语义
# 与**装配单**同源：`agent/subagent/assembly.py::LineUnavailable`。本模块不再自带一份
# ——同一语义两处定义，迟早会在两条路径上分叉。


# ════════════════════════════════════════════════════════════
#  内部辅助（纯函数 + 只读装配；不产生任何副作用）
# ════════════════════════════════════════════════════════════


def _max_tasks() -> int:
    """单次任务数上限（``CP_FAN_OUT_MAX_TASKS`` 覆盖内置默认）"""
    raw = os.environ.get(_ENV_MAX_TASKS)
    if raw is None or not str(raw).strip():
        return _DEFAULT_MAX_TASKS
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        logger.warning("[fan_out] %s=%r 非整数，按默认上限 %d 处理",
                       _ENV_MAX_TASKS, raw, _DEFAULT_MAX_TASKS)
        return _DEFAULT_MAX_TASKS
    if value <= 0:
        logger.warning("[fan_out] %s=%r 非正数，按默认上限 %d 处理",
                       _ENV_MAX_TASKS, raw, _DEFAULT_MAX_TASKS)
        return _DEFAULT_MAX_TASKS
    return value


def _clamp_concurrency(raw: Any) -> Tuple[int, str]:
    """把 ``max_concurrency`` 收敛到合法区间 ``[1, DEFAULT_MAX_CONCURRENCY]``

    Returns:
        (生效并发数, 收敛说明)。说明为空串表示无需收敛。
    """
    from agent.subagent.executor import DEFAULT_MAX_CONCURRENCY

    upper = int(DEFAULT_MAX_CONCURRENCY)
    if raw is None:
        return upper, ""
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return upper, (f"max_concurrency 非法（{raw!r} 不是整数），已用默认 {upper}")
    if isinstance(raw, float) and not float(raw).is_integer():
        return upper, (f"max_concurrency 非法（{raw!r} 不是整数），已用默认 {upper}")
    value = int(raw)
    if value < MIN_CONCURRENCY:
        return MIN_CONCURRENCY, (
            f"max_concurrency={value} 越界（下限 {MIN_CONCURRENCY}），已收敛为 {MIN_CONCURRENCY}")
    if value > upper:
        return upper, (
            f"max_concurrency={value} 越界（上限 DEFAULT_MAX_CONCURRENCY={upper}，§4.2），"
            f"已收敛为 {upper}")
    return value, ""


def _available_tool_names() -> List[str]:
    """宿主**真实注册**的工具名（主线装配的候选池）

    注册表为空 ⇒ 返回空列表：装配结果随之是空集（fail-closed），**不**退回 YAML 全量
    ——「无法证明可用」不等于「可以用」。
    """
    names: List[str] = []
    for item in _tools.list_tools():
        if not isinstance(item, Mapping):
            continue
        name = str(item.get("name") or "").strip()
        if name and name not in names:
            names.append(name)
    if not names:
        logger.warning("[fan_out] 宿主工具注册表为空 ⇒ 任何主线的装配结果都是空集（fail-closed）")
    return names


#: 进程级共享并发屏障（懒建单例；见 :func:`_shared_barrier`）
_SHARED_BARRIER: Any = None
_SHARED_BARRIER_LOCK = threading.Lock()


def _shared_barrier() -> Any:
    """取**进程级共享**并发屏障（懒建单例；单测可 monkeypatch 本函数替换）

    【为什么必须是进程级】每次 `fan_out` 调用都会 `build_executor()` 新建执行器，
    而执行器缺省自建屏障 ⇒ 两个并发调用各自可跑 `DEFAULT_MAX_CONCURRENCY` 个，
    §4.2 的"并发上限 N"就退化成"**每次调用** N"（全局并发= 调用数 × N，无上界）。
    把屏障提到进程级并注入执行器后，全局在途子代理数受**同一个信号量**约束；
    超出即在屏障上回压（纯回压：不设 `queue_timeout` ⇒ 排队等待而**不静默失败**）。

    【不易】屏障只在**本模块内**共享：`delegate` 单发路径与其它执行器不共用它，
    避免把"多线派发的并发预算"偷偷变成全仓调度器（那是 §4.2 调度层的职责）。
    """
    global _SHARED_BARRIER
    with _SHARED_BARRIER_LOCK:
        if _SHARED_BARRIER is None:
            from agent.subagent.barrier import ConcurrencyBarrier
            from agent.subagent.executor import DEFAULT_MAX_CONCURRENCY

            _SHARED_BARRIER = ConcurrencyBarrier(
                max_concurrency=int(DEFAULT_MAX_CONCURRENCY), name="fan_out")
        return _SHARED_BARRIER


def _build_executor(llm: Any) -> Any:
    """构造批量执行器（**注入点**：单测据此替换为 mock，不启真实进程/LLM）

    注入 `_shared_barrier()`：并发上限因此是**进程级**的，而不是"每调用一份"。
    """
    from agent.subagent.executor import build_executor

    return build_executor(llm=llm, barrier=_shared_barrier())


def _format_problems(problems: Mapping[str, str]) -> str:
    """{要素名: 原因} → 可读文案（带①②…序号，缺哪一项一眼可见）"""
    from agent.subagent.delegation import ELEMENT_LABELS

    parts = []
    for name, reason in problems.items():
        if name == _STRUCTURE_KEY:
            parts.append(str(reason))
        else:
            parts.append(f"{ELEMENT_LABELS.get(name, name)}（{reason}）")
    return "、".join(parts)


def _elements_of(task: Any) -> Dict[str, Any]:
    """任务 → 归一化八要素（非对象任务返回 ``{}``，由校验器点名缺失）

    归一化口径与 ``delegate`` 完全同源（``subagent_tools._collect_elements``：
    字符串 strip、列表/数值原样透传、八个键始终出现），因此「未声明」与「声明为空」
    在两个工具里的判定一致。
    """
    from agent.tools.subagent_tools import _collect_elements

    if not isinstance(task, Mapping):
        return {}
    return dict(_collect_elements(task))


def _task_problems(task: Any, elements: Mapping[str, Any]) -> Dict[str, str]:
    """单个任务的八要素不合格项（``{}`` = 合格）"""
    from agent.subagent.delegation import element_problems

    if not isinstance(task, Mapping):
        return {_STRUCTURE_KEY: f"任务必须是对象（含八要素），实际为 {type(task).__name__}"}
    return element_problems(elements)


def _flag_true(value: Any) -> bool:
    """宽容布尔：1/true/yes/on 为真（字符串 false 不算真）"""
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def _allow_approval_tools_default() -> bool:
    """全局放行「需确认」工具（``CP_SUBAGENT_FANOUT_ALLOW_APPROVAL_TOOLS``，A 级，默认关）

    【为什么留这个开关】2026-12-11 的闸门默认收窄：工程类 fan_out 任务会失去
    shell / 写 / git。过渡期需要一个「整机放行」的开关（A 级、可热改、每次派发都读），
    而不是把默认值改回去——改默认值会让闸门等于没有。

    任务级 ``allow_approval_tools`` 仍是**逐任务**的显式授权；两者是 OR：任一为真即放行。
    """
    return _flag_true(os.environ.get(_ENV_ALLOW_APPROVAL_TOOLS))


def _resolve_line(line_id: str, registry: Any) -> str:
    """解析任务生效主线：显式 ``line`` > **会话绑定** > 全局激活指针；都没有 → ``""``

    为什么要有会话这一层：母体若绑定了主线，派出去的分身必须落同一条线，否则
    同一会话里母体跑 A 线、分身跑全局 B 线，两套装配在 trace 上说不清。
    """
    if line_id:
        return line_id
    try:
        from agent.lines import current_session_line as _current_line
        _session_line = _current_line()
        if _session_line:
            return str(_session_line)
    except Exception:  # noqa: BLE001 取不到会话主线 ⇒ 回退全局
        pass
    try:
        return str(registry.get_active() or "")
    except Exception as e:  # noqa: BLE001  激活指针读不到按「未装线」处理
        logger.warning("[fan_out] 读取全局激活主线失败（按未装线处理）: %s", e)
        return ""




def _resolve_workspace_id() -> str:
    """解析本次批量委派应写进 ctx.metadata 的 workspace_id（P7.1-19 不变量）

    优先级：
      1. 当前 TraceContext 的 workspace_id（编排任务已有工作区时，这是权威值）；
      2. derive_workspace_id(os.getcwd())（与 agent/security/tenant.py::server_tenant_id
         同一口径：仓库活的工作区 = 启动目录哈希）；
      3. 都取不到 ⇒ 空串（如实留空，绝不臆造）。

    目的：fan_out 的 ctx 补上 workspace_id 后，执行器经 metadata 取它构造子
    TraceContext（executor.py 的 _enter_child_trace），子 Trace 才能落库
    （缺 workspace_id 是 P7.1-19 的显式降级路径）。fail-soft：解析失败留空，
    绝不影响派发。
    """
    try:
        from agent.observability.trace_v2 import TraceContext, derive_workspace_id

        active = TraceContext.current()
        value = str(getattr(active, "workspace_id", "") or "").strip()
        if value:
            return value
        return str(derive_workspace_id(os.getcwd()) or "")
    except Exception as e:  # noqa: BLE001 workspace 解析失败不阻断派发
        logger.debug("[fan_out] workspace_id 解析失败（留空）: %s", e)
        return ""


def _prompt_constraint(prompt_source: str, prompt_note: str) -> str:
    """把本线 prompt_note 包成**一条约束文本**（带来源标注）；无片段 ⇒ 空串

    【为什么进 constraints 而不是子代理的 system prompt】
      1. 子代理的 system prompt 是云枢自有固定文本
         （agent/subagent/executor.py::DELEGATE_SYSTEM_PROMPT），§5.7 机制 1/2
         明令不得把外来内容拼进去——主线档案是**配置**，不是云枢本体；
      2. constraints 是**父体自撰的内部文本**，本来就随 task_file 物化给子代理
         （DelegationContext.to_dict → task_file），子代理真能读到；
      3. "应该怎么交付"在本工具里正是 ②约束（ELEMENT_CONSTRAINTS）的位置，
         放进别的要素会与八要素契约的语义打架。
    来源标注形如 [主线 engineering]，取自装配单的 prompt_source（line:<id>，
    由提示词角色层合成，不是本模块自己拼的形似字符串）。
    """
    if not prompt_note:
        return ""
    source = str(prompt_source or "")
    label = source.split(":", 1)[1] if ":" in source else source
    return f"[主线 {label}] {prompt_note}"


def _tokens_used(outcome: Any) -> int:
    """该任务实际消耗的令牌（来自执行器成本记账；取不到按 0，不臆造）"""
    cost = getattr(outcome, "cost", None)
    total = getattr(cost, "total_tokens", 0)
    if isinstance(total, int) and not isinstance(total, bool):
        return max(0, total)
    return 0


def _task_result(
    index: int,
    line_id: str,
    *,
    status: str,
    summary: str = "",
    outcome: Any = None,
    error_code: str = "",
    error: str = "",
    tools_granted: Any = (),
    needs_approval: Any = (),
    withheld_approval: Any = (),
    toolset_note: str = "",
    executed: bool = False,
    budget_tokens: int = 0,
    timeout_seconds: float = 0.0,
    tokens_used: int = 0,
    skills_granted: Any = (),
    skills_mode: str = "",
    prompt_source: str = "",
    prompt_note_applied: bool = False,
) -> Dict[str, Any]:
    """逐任务结果条目（字段名与任务书约定一致；额外字段只加叶子标量）

    后半程四个字段（skills_granted / skills_mode / prompt_source /
    prompt_note_applied）与逐任务授权集**同源**：都来自该任务的装配单
    （agent/subagent/assembly.py）。主线不可用（该任务失败）时保持"空/False"
    ——**如实汇报**"它没拿到任何东西"，而不是留白让人误以为"没查"。
    """
    item: Dict[str, Any] = {
        "index": int(index),
        "line": str(line_id or ""),
        "status": str(status),
        "summary": str(summary or ""),
        "outcome": outcome,
        "error_code": str(error_code or ""),
        "tools_granted": list(tools_granted),
        "needs_approval": list(needs_approval),
        "withheld_approval": list(withheld_approval),
        "executed": bool(executed),
        "budget_tokens": int(budget_tokens),
        "timeout_seconds": float(timeout_seconds),
        "tokens_used": int(tokens_used),
        "skills_granted": list(skills_granted),
        "skills_mode": str(skills_mode or ""),
        "prompt_source": str(prompt_source or ""),
        "prompt_note_applied": bool(prompt_note_applied),
    }
    if error:
        item["error"] = str(error)
    if toolset_note:
        item["toolset_note"] = str(toolset_note)
    return item


def _budget_summary(results: List[Dict[str, Any]]) -> Dict[str, Any]:
    """汇总预算与超时（**总额度 vs 实际消耗**，二者不可混为一谈）"""
    return {
        "allotted_tokens": sum(int(r.get("budget_tokens") or 0) for r in results),
        "allotted_timeout_seconds": round(
            sum(float(r.get("timeout_seconds") or 0.0) for r in results), 2),
        "executed_allotted_tokens": sum(
            int(r.get("budget_tokens") or 0) for r in results if r.get("executed")),
        "consumed_tokens": sum(int(r.get("tokens_used") or 0) for r in results),
    }


# ════════════════════════════════════════════════════════════
#  主流程（顺序即契约：先全校验 → 前置能力 → 逐任务装配 → 并发执行 → 汇总）
# ════════════════════════════════════════════════════════════


def _run_fan_out(dl: Any, kwargs: Mapping[str, Any]) -> Dict[str, Any]:
    """并行派发主流程"""
    # 惰性导入：工具注册发生在编排器初始化期，此处避免包级重依赖提前介入
    from agent.subagent.delegation import (
        E_DELEGATION_INCOMPLETE,
        ELEMENT_LABELS,
        DelegationContext,
    )
    from agent.subagent.toolset import SubAgentToolset
    from agent.tools.subagent_tools import (
        E_DELEGATION_NO_CHANNEL,
        _model_id,
        _result_from_outcome,
    )

    # ── 步骤 1：tasks 形态 ──
    raw_tasks = kwargs.get("tasks")
    if not isinstance(raw_tasks, (list, tuple)) or len(raw_tasks) == 0:
        return {
            "ok": False,
            "error_code": E_FAN_OUT_NO_TASKS,
            "error": ("tasks 必须是非空数组：每项是一个子代理的任务对象"
                      "（可选 line + 八要素齐全）"),
        }
    tasks: List[Any] = list(raw_tasks)
    limit = _max_tasks()
    if len(tasks) > limit:
        logger.warning("[fan_out] 任务数 %d 超过上限 %d，拒绝派发", len(tasks), limit)
        return {
            "ok": False,
            "error_code": E_FAN_OUT_TOO_MANY_TASKS,
            "error": (f"tasks 有 {len(tasks)} 项，超过单次上限 {limit}"
                      f"（成本放大防线，可用环境变量 {_ENV_MAX_TASKS} 调整）："
                      f"请拆成多批 fan_out 调用"),
        }

    # ── 步骤 2：**先全校验**（零副作用；任一任务不合格 ⇒ 整体拒绝）──
    elements_by_index = [_elements_of(task) for task in tasks]
    problems_by_index = [
        (idx, _task_problems(task, elements_by_index[idx]))
        for idx, task in enumerate(tasks)
    ]
    rejected = [(idx, problems) for idx, problems in problems_by_index if problems]
    if rejected:
        detail = "；".join(
            f"第 {idx + 1} 个任务：{_format_problems(problems)}"
            for idx, problems in rejected)
        logger.warning("[fan_out] 八要素不合格，整体拒绝（%d/%d 个任务）: %s",
                       len(rejected), len(tasks), [idx + 1 for idx, _ in rejected])
        return {
            "ok": False,
            "error_code": E_DELEGATION_INCOMPLETE,
            "error": (f"tasks 中有 {len(rejected)}/{len(tasks)} 个任务八要素不合格，"
                      f"已整体拒绝（未启动任何子代理）：{detail}"),
            "tasks_problems": [
                {
                    "index": idx,
                    "problems": dict(problems),
                    "missing_labels": [
                        ELEMENT_LABELS.get(name, name) for name in problems
                    ],
                }
                for idx, problems in rejected
            ],
        }

    # ── 步骤 3：前置能力（管理器 / 执行通道；都不跑注定失败的空执行）──
    manager = getattr(dl, "_subagent_mgr", None)
    if manager is None:
        logger.error("[fan_out] 子代理生命周期管理器不可用（dl._subagent_mgr 为空）")
        return {"ok": False, "error": (
            "子代理生命周期管理器不可用: dl._subagent_mgr 为空"
            "（subagent.enabled=False 或核心系统未初始化）")}
    if not callable(getattr(manager, "delegate", None)):
        logger.error("[fan_out] 生命周期管理器缺少 delegate(): %s", type(manager).__name__)
        return {"ok": False, "error": (
            f"子代理生命周期管理器不可用: {type(manager).__name__} 未提供 delegate()")}

    llm = getattr(dl, "_llm", None)
    from agent.subagent.channel import default_agent_cli

    local_on = False
    try:
        from agent.subagent.local_inference import local_backend_enabled
        local_on = bool(local_backend_enabled())
    except Exception:  # noqa: BLE001 本地档探测失败按"未开启"处理
        local_on = False

    if llm is None and not default_agent_cli() and not local_on:
        logger.error("[fan_out] 未配置执行通道：既无 LLM 也无外部 agent CLI，本地推理档也未开启")
        return {"ok": False, "error_code": E_DELEGATION_NO_CHANNEL, "error": (
            "未配置执行通道（既无 LLM 也无外部 agent CLI）: dl._llm 为空且环境变量 "
            "CP_SUBAGENT_AGENT_CLI 未设置；请先完成 LLM 配置或配置外部 agent CLI"
            "（或开启本地推理档 CP_SUBAGENT_LOCAL_ENABLED）")}

    concurrency, concurrency_note = _clamp_concurrency(kwargs.get("max_concurrency"))

    # ── 步骤 4：逐任务按主线装配工具集（只读；失败的任务不执行、不回退）──
    # 装配算法已收敛到 agent/subagent/assembly.py（唯二出口：只读默认集 / LineUnavailable），
    # 本模块只负责"取候选池 → 逐任务取装配单 → 交给执行器"。
    from agent.lines import get_line_registry, load_tool_meta
    from agent.subagent.assembly import LineUnavailable, resolve_subagent_assembly

    registry = get_line_registry()
    meta = load_tool_meta()
    available = _available_tool_names()

    parent_trace_id = ""
    try:  # 有编排 Trace 时串上父链；无则留空（不阻断派发）
        from agent.monitoring.tracing import get_trace_id

        parent_trace_id = str(get_trace_id() or "")
    except Exception:  # noqa: BLE001  Trace 不可用不影响派发
        parent_trace_id = ""

    short = uuid.uuid4().hex[:8]
    # P4 共享任务看板：workspace_id 逐任务写进 ctx.metadata（见 _resolve_workspace_id），
    # fan_out_batch_id 让同一批的逐任务记录可归组（与 delegation_id 的 fan-<short>-<i> 同源）。
    workspace_id = _resolve_workspace_id()
    fan_out_batch = f"fan-{short}"
    results: List[Any] = [None] * len(tasks)
    line_cache: Dict[str, Dict[str, Any]] = {}
    prepared: List[Dict[str, Any]] = []

    for idx, task in enumerate(tasks):
        elements = elements_by_index[idx]
        requested = str(task.get("line") or "").strip() if isinstance(task, Mapping) else ""
        line_id = _resolve_line(requested, registry)

        entry = line_cache.get(line_id)
        if entry is None:
            try:
                # 装配单的唯一入口（agent/subagent/assembly.py）：本模块不再自己算,
                # 免得"容器委派/单发 delegate"等其它分身入口各抄一份装配算法。
                entry = {"ok": True,
                         "assembly": resolve_subagent_assembly(
                             line_id, registry, meta, available)}
            except LineUnavailable as e:
                # C-6 安全出口：领域异常只回自定义属性 message（不回 str(e) 派生串）
                entry = {"ok": False, "error": getattr(e, "message", "") or "主线不可用"}
            line_cache[line_id] = entry

        # 显式标注 Dict[str, Any]：混合取值会被推成 dict[str, object]，
        # 后面把 base["budget_tokens"] 传给 typed 形参就会报 arg-type（mypy 实测踩过）
        base: Dict[str, Any] = {
            "index": idx,
            "line": line_id,
            "budget_tokens": int(elements["budget_tokens"]),
            "timeout_seconds": float(elements["timeout_seconds"]),
            # P4/P5 二次派发：逐任务可选的「上一轮 delegation_id」（批量跟单）。
            # 校验在步骤 5 做；不合格的任务如实失败，不拖垮同批其余任务。
            "previous_delegation_id": (str(task.get("previous_delegation_id") or "").strip()
                                       if isinstance(task, Mapping) else ""),
        }
        if not entry["ok"]:
            logger.warning("[fan_out] 第 %d 个任务主线不可用: %s", idx + 1, entry["error"])
            results[idx] = _task_result(
                idx, line_id, status="failed",
                summary=entry["error"], error_code=E_FAN_OUT_LINE_UNAVAILABLE,
                error=entry["error"],
                budget_tokens=base["budget_tokens"],
                timeout_seconds=base["timeout_seconds"])
            continue

        assembly = entry["assembly"]
        # 三重交集：申请 ∩ 授权 − §7.0 矩阵拒绝（两者都用**同一份**真实工具名）
        # 审批闸门 2026-12-11：派发前显式授权、默认收窄
        # needs_approval 在母体是闸门，在分身侧没有闸门（子代理独立进程自己执行）；
        # fail-closed：任务没有 allow_approval_tools=true 时一律不授予需确认的工具，
        # 被扣下的逐项回显 withheld_approval，不静默。
        allow_approval = _allow_approval_tools_default() or _flag_true(
            task.get("allow_approval_tools") if isinstance(task, Mapping) else None)
        grant_tools = list(assembly.tools)
        withheld: List[str] = []
        if not allow_approval:
            hesitant = set(assembly.needs_approval)
            withheld = [t for t in grant_tools if t in hesitant]
            grant_tools = [t for t in grant_tools if t not in hesitant]
        toolset = SubAgentToolset.build(
            grant_tools, grant_tools, actor=f"sub_agent:fan_out-{idx + 1}")
        visible = list(toolset.visible_tools())
        base["tools_granted"] = visible
        base["needs_approval"] = list(assembly.needs_approval)
        base["withheld_approval"] = withheld
        base["note"] = assembly.note
        # 后半程：技能面（授权面，随契约下发）+ 提示词片段（进 ②约束，见 _prompt_constraint）。
        # 都取自**同一个装配单对象**（line_cache 复用），逐任务只是读它的字段——
        # 因此同一主线被多个任务复用时不会各算一份、也不会互相串。
        base["skills_granted"] = list(assembly.skills)
        base["skills_mode"] = assembly.skills_mode
        base["prompt_source"] = assembly.prompt_source
        base["prompt_note"] = assembly.prompt_note
        base["prompt_constraint"] = _prompt_constraint(
            assembly.prompt_source, assembly.prompt_note)
        prepared.append(base)

    # 审批闸门观测（2026-12-12）：这一批扣下了什么，落一行台账再往下走。
    #   「默认收窄是否长期保留」要看**扣留频率**，而它此前只活在返回体里（无分母、无历史）。
    record_withheld_observation(prepared)

    # ── 步骤 5：构造委派上下文 + 分身配置（预算/超时逐任务透传给 ctx）──
    from agent.subagent.container import SubagentConfig
    from agent.subagent.lifecycle import SUB_REASON_SUBAGENT_UNAVAILABLE

    specs: List[Tuple[Any, Any]] = []
    item_by_index: Dict[int, Dict[str, Any]] = {}
    ctx_by_index: Dict[int, Any] = {}
    for item in prepared:
        idx = item["index"]
        elements = elements_by_index[idx]
        # ②约束：**先复制再追加**（elements 里的列表是调用方入参透传来的同一对象，
        # 就地 append 会改写调用方的 tasks 参数；而且同一装配单被两个任务复用时，
        # 就地改也会让第 2 个任务看到第 1 个任务追加过的内容——"重复追加 + 串线"）。
        constraints = list(elements["constraints"])
        if item["prompt_constraint"]:
            constraints.append(item["prompt_constraint"])
        ctx = DelegationContext(
            goal=elements["goal"],
            constraints=constraints,
            prior_artifacts=elements["prior_artifacts"],
            prohibitions=elements["prohibitions"],
            artifact_format=elements["artifact_format"],
            budget_tokens=elements["budget_tokens"],
            timeout_seconds=elements["timeout_seconds"],
            callback_url=elements["callback_url"],
            trace_id=parent_trace_id,
            delegation_id=f"fan-{short}-{idx + 1}",
            metadata={
                # 逐任务授权集：权威来源是下面的 authorized_for 工厂，这里同时写进
                # metadata（会随 task_file 物化给子代理，也是旧执行器的兜底路径）
                "authorized_capabilities": list(item["tools_granted"]),
                "line": item["line"],
                "fan_out_index": idx,
                # 溯源三件（**只放标识不放原文**，与 metadata 的既有约定一致）：
                # 子代理拿到 skills 集合就知道自己"被允许用哪些技能"（授权面），
                # skills_mode 说明本线有没有收紧，prompt_source 说明②约束里那条
                # [主线 x] 文本出自哪份档案。原文（prompt_note）只在 constraints 里，
                # 因为它就是父体自撰的约束文本本体。
                "skills": list(item["skills_granted"]),
                "skills_mode": item["skills_mode"],
                "prompt_source": item["prompt_source"],
                # P4 共享任务看板：工作区标识（P7.1-19 不变量，缺它子 Trace 降级）
                # 与批量标识（看板按 fan_out_batch_id 归组同一批的逐任务记录）。
                "workspace_id": workspace_id,
                "fan_out_batch_id": fan_out_batch,
            },
        )
        # ── 二次派发（批量跟单）：把本轮挂到上一轮同一 task_id 上（母体唯一写板者）──
        prev_id = str(item.get("previous_delegation_id") or "").strip()
        if prev_id:
            try:
                # 【不变量】task_board 的静态导入方只允许母体侧白名单
                # （lifecycle / container / routes_subagent）——工具层直接 import 会
                # 打破 tests/unit/test_subagent_task_board.py 的守卫，故走 lifecycle 的读板代理。
                from agent.subagent.lifecycle import find_board_delegation
                from agent.subagent.rounds import (link_follow_up, validate_previous)

                previous = find_board_delegation(prev_id)
                validate_previous(previous, tenant_id=getattr(ctx, "tenant_id", "default"),
                                  subject_id=getattr(ctx, "subject_id", ""),
                                  previous_delegation_id=prev_id)
                ctx = link_follow_up(ctx, previous)
            except Exception as e:  # noqa: BLE001 跟单失败只该任务失败，不拖垮整批
                code = str(getattr(e, "code", "") or "E_ROUND_LINK_FAILED")
                logger.warning("[fan_out] 第 %d 个任务跟单不合格: %s", idx + 1, e)
                results[idx] = _task_result(
                    idx, item["line"], status="failed",
                    summary=str(e), error_code=code, error=str(e),
                    budget_tokens=item["budget_tokens"],
                    timeout_seconds=item["timeout_seconds"])
                continue
        specs.append((SubagentConfig(name=f"fan-out-{short}-{idx + 1}",
                                     model_id=_model_id(llm)), ctx))
        item_by_index[idx] = item
        ctx_by_index[idx] = ctx

    # 逐任务工具集工厂：``execute_many`` 的 ``tools`` / ``authorized_capabilities`` 是
    # **整批共用**的单值，逐任务只能靠 ``tools_for`` / ``authorized_for``（与既有的
    # ``credentials_for`` 同款工厂语义）。这里申请与授权同源：都是该任务那条线的装配集。
    # 只收**真正进了 specs 的**任务：跟单不合格的任务被 skip（results[idx] 已如实标记），
    # 它的 index 不在 ctx_by_index 里 —— 不过滤就会 KeyError。
    authorized_by_delegation = {
        ctx_by_index[item["index"]].delegation_id: tuple(item["tools_granted"])
        for item in prepared
        if item["index"] in ctx_by_index
    }

    def _tools_for(ctx: Any) -> Tuple[str, ...]:
        return authorized_by_delegation.get(str(getattr(ctx, "delegation_id", "")), ())

    # ── 步骤 6：并发执行（分身纪律走既有生命周期管理器；并发原语走 execute_many）──
    if specs:
        executor = _build_executor(llm)
        logger.info("[fan_out] 并发派发 %d 个子代理（max_concurrency=%d）",
                    len(specs), concurrency)
        try:
            # manager.delegate_many：逐任务建分身（守 max_subagents 上限 + TTL 取契约⑦）
            # → executor.execute_many 并发执行 → 统一回收；结果与 specs 等长同序
            outcomes = list(manager.delegate_many(
                specs, executor=executor, llm=llm, max_concurrency=concurrency,
                tools_for=_tools_for, authorized_for=_tools_for, source="fan_out"))
        except Exception as e:  # noqa: BLE001  批量入口异常 → 逐任务失败，不外抛
            logger.error("[fan_out] 批量执行入口异常: %s", e, exc_info=True)
            outcomes = []
            for idx, item in item_by_index.items():
                results[idx] = _task_result(
                    idx, item["line"], status="failed",
                    error_code=E_FAN_OUT_BATCH_FAILED, error=f"批量执行异常: {e}",
                    summary=f"批量执行异常: {e}",
                    tools_granted=item["tools_granted"],
                    needs_approval=item["needs_approval"],
                    toolset_note=item["note"],
                    budget_tokens=item["budget_tokens"],
                    timeout_seconds=item["timeout_seconds"],
                    # 失败也如实带回"它本来被授权了什么"（与 tools_granted 同款口径）
                    skills_granted=item["skills_granted"],
                    skills_mode=item["skills_mode"],
                    prompt_source=item["prompt_source"],
                    prompt_note_applied=bool(item["prompt_constraint"]))

        for item, outcome in zip(prepared, outcomes):
            idx = item["index"]
            mapped = _result_from_outcome(outcome, ctx_by_index[idx])
            sub_reason = str(getattr(outcome, "sub_reason", "") or "")
            results[idx] = _task_result(
                idx, item["line"],
                status="ok" if bool(getattr(outcome, "ok", False)) else "failed",
                summary=str(mapped.get("result") or mapped.get("error") or ""),
                outcome=mapped,
                error_code=str(mapped.get("error_code") or ""),
                error=str(mapped.get("error") or ""),
                tools_granted=item["tools_granted"],
                needs_approval=item["needs_approval"],
                withheld_approval=item.get("withheld_approval") or [],
                toolset_note=item["note"],
                # 建分身失败（容量上限等）没有真正进入执行器 ⇒ 如实标注 executed=False
                executed=sub_reason != SUB_REASON_SUBAGENT_UNAVAILABLE,
                budget_tokens=item["budget_tokens"],
                timeout_seconds=item["timeout_seconds"],
                tokens_used=_tokens_used(outcome),
                skills_granted=item["skills_granted"],
                skills_mode=item["skills_mode"],
                prompt_source=item["prompt_source"],
                prompt_note_applied=bool(item["prompt_constraint"]))

    # ── 步骤 7：汇总（部分成功如实报告；单个失败不让整体失败）──
    final: List[Dict[str, Any]] = []
    for idx in range(len(tasks)):
        item = results[idx]
        if item is None:
            item = _task_result(
                idx, item_by_index.get(idx, {}).get("line", ""), status="failed",
                error_code=E_FAN_OUT_NO_RESULT,
                error="执行器未返回该任务的结果（批次被中断）",
                summary="执行器未返回该任务的结果（批次被中断）")
        final.append(item)

    succeeded = sum(1 for r in final if r["status"] == "ok")
    failed = len(final) - succeeded
    if failed == 0:
        status = "all_succeeded"
    elif succeeded == 0:
        status = "all_failed"
    else:
        status = "partial"

    # 【ok 的语义（刻意取「至少有一个成功」）】本工具一次派发 N 个**互相独立**的任务，
    # 单个子任务的失败不该让整次调用被当成"没干活"（那会让成功的产物被调用方丢弃）。
    # 因此 ok = succeeded > 0；部分失败由 status/partial/succeeded/failed + 逐任务
    # error 如实表达，全部失败时另给顶层 error_code/error（与 delegate 的失败口径一致）。
    govern_granted = sorted({
        t for item in prepared for t in item["tools_granted"]
        if t in meta and meta[t].plane == "govern"
    })
    failed_items = [r for r in final if r["status"] != "ok"]
    envelope: Dict[str, Any] = {
        "ok": succeeded > 0,
        "status": status,
        # 部分成功（既非全成也非全败）——单独给一个布尔位，避免调用方靠数数判断
        "partial": 0 < succeeded < len(final),
        "total": len(final),
        "succeeded": succeeded,
        "failed": failed,
        "max_concurrency": concurrency,
        "budget": _budget_summary(final),
        "results": final,
        "needs_approval": sorted({t for item in final for t in item["needs_approval"]}),
        "govern_tools_granted": govern_granted,
        "notes": [
            note for note in [
                concurrency_note,
                ("子代理按各自主线的装配集授权（results[*].tools_granted）；逐任务额度与"
                 "实际消耗见 results[*].tokens_used 与 budget"),
                ("分身由既有生命周期管理器批量创建/回收（受 subagent.max_subagents 约束，"
                 "TTL 取各任务契约⑦）"),
            ] if note
        ],
    }
    if failed:
        envelope["error_summary"] = (
            f"{failed}/{len(final)} 个子任务失败：" + "；".join(
                f"第 {r['index'] + 1} 个（{r['error_code'] or '未知错误'}："
                f"{(r.get('error') or r.get('summary') or '无原因')[:120]}）"
                for r in failed_items))
    if succeeded == 0 and failed_items:
        envelope["error_code"] = str(failed_items[0]["error_code"] or "")
        envelope["error"] = "全部子任务失败：" + str(
            failed_items[0].get("error") or failed_items[0].get("summary") or "")
    logger.info("[fan_out] 派发完成: total=%d succeeded=%d failed=%d status=%s",
                envelope["total"], succeeded, failed, status)
    return envelope


# ════════════════════════════════════════════════════════════
#  工具注册
# ════════════════════════════════════════════════════════════


def register_all(dl):
    """注册并行多线委派工具（``fan_out``）

    Args:
        dl: DigitalLife / LifecycleManager 实例（工具注册方传入的 self）；
            经 ``dl._subagent_mgr`` 取**既有**生命周期管理器（能力前置校验），
            经 ``dl._llm`` 取**既有** LLM。
    """

    @_tools.register("fan_out",
        "并行派发多条主线（fan_out / parallel delegate / multi-agent）：一次调用把 N 个任务"
        "**同时**发给 N 个子代理，每个子代理按 task.line 指定的主线档案（data/agent_lines/*.yaml）"
        "装配自己的工具集。tasks 中每一项都必须写全八要素——①目标 ②约束 ③已有成果 ④禁止事项 "
        "⑤产物格式 ⑥预算令牌 ⑦超时 ⑧回调地址：任一任务缺一项即**整体拒绝**（不会只跑通过的那部分）；"
        "③已有成果、④禁止事项确实没有时传空列表 []（「声明为空」与「未声明」是两件事），②约束不得为空列表。"
        "line 可选：缺省用全局激活主线，没有激活主线时只给只读默认集；主线不存在或已停用会让**该任务失败**"
        "（绝不回退成全量授权）。govern 平面工具（改云枢自身能力集的那些）默认不授予子代理，"
        "只有该主线显式 allow_govern: true 才放行并标注 needs_approval。"
        "单个子任务失败不会让整个 fan_out 失败：返回里 succeeded/failed 如实计数，逐任务结果在 results。"
        "Dispatch N tasks to N subagents concurrently, each with its own line-assembled toolset.",
        schema={
            "type": "object",
            "properties": {
                "tasks": {
                    "type": "array",
                    "description": "并发派发的任务清单：每项对应一个子代理，每项都必须写全八要素（可选 line 指定主线）。任一项不合格即整体拒绝，一个子代理都不会启动。示例：[{\"line\": \"engineering\", \"goal\": \"把 docs/zh 下 12 篇设计稿抽取为可复现步骤序列\", \"constraints\": [\"只读仓库\"], \"prior_artifacts\": [], \"prohibitions\": [], \"artifact_format\": \"JSON Lines：每行 {name, steps[]}\", \"budget_tokens\": 20000, \"timeout_seconds\": 600, \"callback_url\": \"internal://fan_out\"}]",
                    "items": {
                        "type": "object",
                        "properties": {
                            "line": {"type": "string", "description": "主线 id（已有 7 条：assistant / dev / digital_life / engineering / harness / knowledge / recon）。缺省用全局激活主线；无激活主线时只给只读默认集（读文件/检索类，写入与 Shell 不在内）。主线不存在或已停用 ⇒ 该任务失败，不会降级成全量授权"},
                            "previous_delegation_id": {"type": "string", "description": "可选：上一轮委派的 delegation_id（批量二次派发/校验轮跟单）。给了就要求它真实上过板、同租户同主体、且尚未被取代——不合格会让**该任务失败**（fail-closed，不降级成普通第一轮）；缺省 = 普通第一轮"},
                            "goal": {"type": "string", "description": "①目标：子代理要达成的结果，必须具体可判定（至少 8 字符）。含糊目标会被拒绝——80% 的委派失败源于此"},
                            "constraints": {"type": "array", "items": {"type": "string"}, "description": "②约束：必须遵守的边界条件，字符串列表且**不得为空列表**（无约束的委派等同于未声明边界）。示例：[只读仓库，不得修改任何文件, 不得访问网络]"},
                            "prior_artifacts": {"type": "array", "items": {"type": "string"}, "description": "③已有成果：子代理可直接复用的既有产物引用（文件路径/URL/标识）。确实没有时传空列表 []，**不得省略该字段**"},
                            "prohibitions": {"type": "array", "items": {"type": "string"}, "description": "④禁止事项：明确不许做的事项。确实没有时传空列表 []，**不得省略该字段**。示例：[不得删除任何文件, 不得对外发送数据]"},
                            "artifact_format": {"type": "string", "description": "⑤产物格式：子代理必须交付的形态，需可机器判定。示例：JSON Lines：每行 {name, steps[]}"},
                            "budget_tokens": {"type": "integer", "description": "⑥预算令牌：本任务允许消耗的令牌上限，正整数且大于 0（逐任务透传给该子代理的委派契约，并计入汇总预算）"},
                            "timeout_seconds": {"type": "integer", "description": "⑦超时：本任务的最长执行秒数，正整数且大于 0（执行器据此设执行超时并据此时长回收分身）"},
                            "callback_url": {"type": "string", "description": "⑧回调地址：结果投递目标，非空字符串（如 internal://fan_out 或 https://…）。空串/纯空白等同于未声明，会被拒绝"},
                        },
                        "required": [
                            "goal", "constraints", "prior_artifacts", "prohibitions",
                            "artifact_format", "budget_tokens", "timeout_seconds",
                            "callback_url",
                        ],
                    },
                },
                "max_concurrency": {"type": "integer", "description": "并发上限（§4.2）：合法区间 1..DEFAULT_MAX_CONCURRENCY（当前 4），缺省 4；越界会被 clamp 到区间内并在返回的 notes 里说明"},
            },
            "required": ["tasks"],
        })
    def _fan_out(**kwargs):
        """并行派发（逐任务八要素校验 → 按主线装配 → execute_many；异常一律收口）"""
        try:
            return _run_fan_out(dl, kwargs)
        except Exception as e:  # noqa: BLE001  工具链路上绝不外抛异常
            logger.error("[fan_out] 并行委派执行异常: %s", e, exc_info=True)
            return {"ok": False, "error": f"并行委派执行异常: {e}"}


__all__ = ["register_all"]
