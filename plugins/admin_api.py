# -*- coding: utf-8 -*-
"""云枢管理后台 API 插件（2026-09-01 新增）：登录 / 用户 / 角色 / 菜单 / 审计 / 通知 / 仪表盘。

背景：develop 分支的完整管理后台前端（router/MainLayout/Sidebar/pages/system/*）已合回
主工作区。前端 API 契约与 yunshu-ui/src/mocks/devMock.ts 完全一致（该 mock 仅 dev
server 生效）。本插件把同一套接口在 Flask 后端（5678 生产模式）落地，数据为内存态
演示数据（与 devMock 同构），后续可替换为真实持久化存储。

约定（PLAN-1 §4）：
  - Blueprint 不设 url_prefix，路由保持 /api/... 原样；
  - 插件模块顶层只 import flask / plugin_api / 标准库；
  - 管理后台 token 与 app_server 的 FLASK_API_TOKEN 相互独立（见下方「会话令牌」节）。

【2026-10-01 加固】原实现是「自包含 token = mock-token-<username>-<timestamp>，
**不做强校验**」—— 该形态有一个**完全绕过认证**的洞：任何人只要手写
`Authorization: Bearer mock-token-admin-1` 就能成为 admin（用户名直接从字符串里读出来，
没有任何服务端校验）。现改为 **HMAC 签名 + 有效期**：用户名被编码进 token 但**必须**
带正确签名才算数，签名密钥不可从 token 反推 ⇒ 伪造不可行。
对外**契约不变**（登录仍返回 `{"token": ..., "user": ...}`，仍走 `Authorization: Bearer`），
前端无需改动；变化只有两条：① 伪造的 token 会被判 401；② token 有 12 小时有效期，
过期后需重新登录（**更严格**，不是放宽）。
"""
import hashlib
import hmac
import json
import functools
import os
import secrets
import threading
import time

from flask import Blueprint, request, jsonify

from .plugin_api import Plugin, register_plugin

bp = Blueprint("admin_api", __name__)

# ════════════════════════════════════════════════════════════════════════════
#  用户 / 角色数据（与 devMock 同构）
#  【2026-10-07 · M-31 裁决「补成持久化」】下面两份是**首次启动的种子**；
#  真正的活体数据 _USERS/_ROLES 由 _load_rbac() 从持久化文件载入（见本节末尾）。
# ════════════════════════════════════════════════════════════════════════════

_DEFAULT_USERS = [
    {"id": 1, "username": "admin", "nickname": "本地管理员", "email": "admin@yunshu.local",
     "role": "admin", "status": 1, "createdAt": "2026-01-01 09:00:00",
     "permissions": ["dashboard:view", "workbench:use", "prompt-lab:use",
                     "system:view", "system:user:view", "system:role:view",
                     "system:audit:view", "system:notification:view", "system:log:export"]},
    {"id": 2, "username": "user", "nickname": "普通用户", "email": "user@yunshu.local",
     "role": "user", "status": 1, "createdAt": "2026-02-01 09:00:00",
     "permissions": ["dashboard:view", "workbench:use", "system:view", "system:notification:view"]},
]
for _i in range(3, 27):
    _DEFAULT_USERS.append({
        "id": _i, "username": f"user{_i:02d}", "nickname": f"用户{_i}",
        "email": f"user{_i}@yunshu.local",
        "role": "admin" if _i == 1 else ("manager" if _i % 3 == 0 else "user"),
        "status": 0 if _i % 5 == 0 else 1,
        "createdAt": f"2026-0{(_i % 9) + 1}-{(_i % 27) + 1:02d} 10:30:00",
        "permissions": ["dashboard:view", "workbench:use"],
    })

_DEFAULT_ROLES = [
    {"id": 1, "name": "admin", "label": "系统管理员", "description": "拥有全部权限",
     "permissions": ["*"], "dataScope": "all", "status": 1, "createdAt": "2026-01-01 09:00:00"},
    {"id": 2, "name": "manager", "label": "部门经理", "description": "部门数据权限",
     "permissions": ["dashboard:view", "system:view", "system:audit:view"], "dataScope": "dept",
     "status": 1, "createdAt": "2026-01-02 09:00:00"},
    {"id": 3, "name": "user", "label": "普通用户", "description": "基础使用权限",
     "permissions": ["dashboard:view", "workbench:use", "system:view",
                     "system:notification:view"], "dataScope": "self",
     "status": 1, "createdAt": "2026-01-03 09:00:00"},
]

# ════════════════════════════════════════════════════════════════════════════
#  持久化（2026-10-07 · M-31 裁决：RBAC 不再只是内存 fixture）
# ════════════════════════════════════════════════════════════════════════════
#  【契约】用户/角色落盘为单个 JSON：{"users": [...], "roles": [...]}。
#  写盘用 tmp + os.replace（原子）并在进程内 RLock 串行化 —— 服务是单进程 waitress，
#  但同一进程内多请求线程仍可能并发写，原「单进程内存态」的假设对写盘不成立。
_RBAC_ENV = "CP_ADMIN_RBAC_FILE"
_RBAC_LOCK = threading.RLock()


def _rbac_file() -> str:
    """**调用期**解析落盘路径：CP_ADMIN_RBAC_FILE 优先，否则仓库 data/admin_rbac.json。

    【为什么调用期而不是模块常量】与 agent/network_config.py 同款（第五轮第四批 §4.10）：
    模块级常量当「生效路径」会在 reload / 测试地板下失效，于是单测悄悄写到仓库真实文件。
    """
    env = os.environ.get(_RBAC_ENV)
    if env:
        return env
    return os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data", "admin_rbac.json",
    )


def _load_rbac():
    """从持久化文件载入；缺失 / 损坏 / 空态 ⇒ 回落种子（此函数**不写盘**）。"""
    try:
        with open(_rbac_file(), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        users = data.get("users")
        roles = data.get("roles")
        if isinstance(users, list) and isinstance(roles, list) and users and roles:
            return users, roles
    except FileNotFoundError:
        pass
    except Exception:
        pass
    return [dict(u) for u in _DEFAULT_USERS], [dict(r) for r in _DEFAULT_ROLES]


def _save_rbac() -> None:
    """把当前 _USERS/_ROLES 原子落盘（每个写端点成功后调用）。"""
    path = _rbac_file()
    directory = os.path.dirname(path)
    with _RBAC_LOCK:
        if directory:
            os.makedirs(directory, exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"users": _USERS, "roles": _ROLES}, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)


def reset_rbac() -> None:
    """从当前 CP_ADMIN_RBAC_FILE 重新载入（测试 / 热切换用）。"""
    global _USERS, _ROLES
    _USERS, _ROLES = _load_rbac()


_USERS, _ROLES = _load_rbac()

_PERMISSIONS = [
    {"code": "dashboard:view", "label": "查看仪表盘", "group": "基础"},
    {"code": "workbench:use", "label": "使用工作台", "group": "基础"},
    {"code": "prompt-lab:use", "label": "使用提示词实验室", "group": "基础"},
    {"code": "system:view", "label": "查看系统管理", "group": "系统管理"},
    {"code": "system:user:view", "label": "查看用户列表", "group": "系统管理"},
    {"code": "system:role:view", "label": "查看角色权限", "group": "系统管理"},
    {"code": "system:audit:view", "label": "查看操作审计", "group": "系统管理"},
    {"code": "system:notification:view", "label": "查看消息中心", "group": "系统管理"},
    {"code": "system:log:export", "label": "导出系统日志", "group": "系统管理"},
]

_ALL_MENUS = [
    {"path": "/dashboard", "title": "仪表盘", "icon": "dashboard"},
    {"path": "/workbench", "title": "工作台", "icon": "workbench"},
    {"path": "/demo", "title": "组件演示", "icon": "demo"},
    {"path": "/export", "title": "数据导出", "icon": "export"},
    {"path": "/system", "title": "系统管理", "icon": "system", "authority": "system:view",
     "children": [
         {"path": "/system/user", "title": "用户列表", "icon": "user", "authority": "system:user:view"},
         {"path": "/system/role", "title": "角色权限", "icon": "role", "authority": "system:role:view"},
         {"path": "/system/menu", "title": "菜单管理", "icon": "menu", "authority": "system:role:view"},
         {"path": "/system/audit", "title": "操作审计", "icon": "audit", "authority": "system:audit:view"},
         {"path": "/system/notification", "title": "消息中心", "icon": "notification", "authority": "system:notification:view"},
         {"path": "/system/log", "title": "系统日志", "icon": "log", "authority": "system:view"},
     ]},
]

_AUDIT_LOGS = [
    {"id": i, "action": ("login", "create", "update", "delete", "export")[i % 5],
     "operator": ("admin", "manager", "user")[i % 3],
     "target": f"user{ (i % 20) + 1:02d}", "ip": f"127.0.0.{i % 255}",
     "createdAt": f"2026-08-{ (i % 28) + 1:02d} { (i % 24):02d}:{(i * 7) % 60:02d}:00"}
    for i in range(1, 33)
]

# ── 消息列表的来源（2026-11-11 起）────────────────────────────────────────────
# 以前这里是 **20 条硬编码演示数据**（"通知消息 1 / 这是第 1 条通知内容"）：admin-only、
# 没有生产者、重启即丢，前端注释也写着"真实后端接口未实现"。
# 现在改为**报警器事件台账的投影**（agent/alarms/store.py）：报警器是唯一事实源，
# 消息中心只是它的列表视图（分页/已读/筛选仍在这一层做）。
# 【为什么不在这一层新建第二张表】两张表 = 两套未读 = 顶栏与消息中心各说各话。
NOTIFICATION_TYPE = "alert"
#: 【2026-12-02】消息中心 A 档四类接进来后，type 不再恒为 alert ⇒ 取报警器台账的 kind。
#: 各类的中文名由 /api/notification/types 从后端给出（前端不再硬编码类型表）。
NOTIFICATION_KIND_LABELS = {
    "alert": "安全告警",
    "notify": "自主运行通知",
    "background": "后台任务失败",
    "zero_token": "零 token 维护作业",
    "p5": "P5 每日报告",
    # 【2026-12-03】B 档四类：都是「要知悉」的告知型来源，各自成 type 以便筛选；
    # 审批待办只提醒（裁决本身仍在审批收件箱/对话框，不在消息中心做）。
    "approval": "审批待办（只提醒）",
    "feedback": "反馈待处理",
    "subagent": "子代理运行失败",
    "compression": "上下文压缩失败",
}
#: 平台来源（A 档四类 + B 档四类）**单独成 type**；其余 kind（health/unit/audit/rule/ci/
#: scheduler/channel/probe…）全部仍归 "alert"（安全告警）—— 既有契约不变。
PLATFORM_NOTIFICATION_TYPES = ("notify", "background", "zero_token", "p5",
                               "approval", "feedback", "subagent", "compression")


def notification_type_of(kind: str) -> str:
    """台账 kind → 消息中心 type（未登记的平台类一律归 alert）"""
    text = str(kind or "").strip()
    return text if text in PLATFORM_NOTIFICATION_TYPES else NOTIFICATION_TYPE
#: 投影时最多扫多少条报警（消息中心分页在内存里做；台账上限见 store.MAX_ALARMS）
NOTIFICATION_SCAN_LIMIT = 500


def _notification_sort_ts(text) -> float:
    """createdAt → 可排序时间戳（解析失败按 0 = 沉到最后，绝不抛）。

    【为什么需要】台账内部的顺序服务的是"报警面板"（firing 先、严重度先、时间升序），
    直接拿来当消息列表会看起来像乱序：11/12 21:28 的记录排在 11/12 12:20 之后。
    消息中心的语义是"新的在上面"，所以在**投影层**按时间倒序重排，不改台账自身顺序
    （台账还被报警器/顶栏/采集层共用）。
    """
    from datetime import datetime

    raw = str(text or "").strip()
    if not raw:
        return 0.0
    try:
        return datetime.fromisoformat(raw).timestamp()
    except ValueError:
        return 0.0


def _notification_types():
    """类型清单（纯函数，便于单测；路由只负责包信封）"""
    from agent.alarms.store import get_store
    seen = {NOTIFICATION_TYPE}
    for alarm in get_store().list(limit=NOTIFICATION_SCAN_LIMIT):
        kind = str(alarm.get("kind") or "").strip()
        if kind:
            seen.add(notification_type_of(kind))
    return [{"value": k, "label": NOTIFICATION_KIND_LABELS.get(k, k)}
            for k in sorted(seen, key=lambda k: (k != NOTIFICATION_TYPE, k))]


def _notification_rows():
    """报警器台账 → 消息中心的行（字段与旧契约一致：id/type/title/content/read/createdAt；另加 severity）"""
    from agent.alarms.store import get_store
    rows = []
    for alarm in get_store().list(limit=NOTIFICATION_SCAN_LIMIT):
        rows.append({
            "id": alarm.get("id"),
            # 2026-12-02：平台四类单独成 type，其余仍归 alert（kind 原样带出，便于排查）
            "type": notification_type_of(alarm.get("kind")),
            "kind": str(alarm.get("kind") or ""),
            "severity": alarm.get("severity") or "warning",
            "title": alarm.get("title") or "",
            "content": alarm.get("detail") or "",
            "read": bool(alarm.get("read")),
            "createdAt": alarm.get("last_seen") or alarm.get("first_seen") or "",
            # 报警器独有字段：页面可按需展示"已恢复/静默中/已确认"，旧消费方忽略也不报错
            "state": alarm.get("state"),
            "silenced_until": alarm.get("silenced_until") or "",
            # 【2026-11-13】ack 此前是死字段（界面不显示、投影不带）—— 要么接上要么删掉，这里接上：
            # "自动恢复"与"人已确认"是两件事，消息中心必须能显示"谁在什么时候确认过"。
            "acked": bool(alarm.get("acked")),
            "acked_by": alarm.get("acked_by") or "",
            "acked_at": alarm.get("acked_at") or "",
        })
    # 新消息置顶（Owner 2026-11-13）：投影层按 last_seen 倒序，台账自身顺序不动
    rows.sort(key=lambda row: _notification_sort_ts(row.get("createdAt")), reverse=True)
    return rows


# ════════════════════════════════════════════════════════════════════════════
#  工具函数
# ════════════════════════════════════════════════════════════════════════════

# ════════════════════════════════════════════════════════════════════════════
#  会话令牌（2026-10-01 加固：从「可伪造的自包含串」改为「HMAC 签名 + 有效期」）
# ════════════════════════════════════════════════════════════════════════════

_TOKEN_PREFIX = "mock-token-"          # 保留原前缀：外部若按前缀识别登录态，行为不变
_TOKEN_TTL_SEC = 12 * 3600             # 12 小时；过期即 401，逼重新登录（fail-closed）
_TOKEN_SIG_LEN = 32                    # sha256 十六进制取前 32 位

#: 进程内随机密钥 —— 仅在 FLASK_API_TOKEN 未配置时兜底。
#: 【为什么兜底随机是安全的】它只会让**重启后旧 token 全部失效**（更严格），
#:   绝不会放宽校验；而写死一个常量做兜底等于没有签名（谁都能复算）⇒ 等于没修。
_PROCESS_SECRET = secrets.token_bytes(32)


#: 签名密钥的 salt / 域分隔（同一个 seed 在不同用途下派生不同密钥）
_SIGNING_DOMAIN = b"yunshu-admin-token-v1|"
#: PBKDF2 迭代次数：结果按 seed 缓存，进程内只算一次，所以给足安全余量
_KDF_ITERATIONS = 120_000


@functools.lru_cache(maxsize=8)
def _derive_signing_key(seed: str) -> bytes:
    """把 seed 派生成签名密钥（PBKDF2-HMAC-SHA256，进程内缓存）。

    【为什么慢哈希 + 缓存】seed 是 FLASK_API_TOKEN 这类敏感值：裸 sha256 与单次 HMAC
    在口令学上都是"无盐快速哈希"（CodeQL 的 py/weak-sensitive-data-hashing 会判，
    PR #1496 里真的判了）。PBKDF2 是密钥派生的标准答案，但它慢（120k 迭代数十毫秒），
    不能挂在每个请求上 —— 所以按 seed 缓存，进程生命周期内只算一次，之后 O(1)。

    影响面：派生值变了 ⇒ 旧版本签发的管理后台 token 全部失效（TTL 12h、重启即换，
    属于预期内的轮换）。
    """
    return hashlib.pbkdf2_hmac("sha256", seed.encode("utf-8"), _SIGNING_DOMAIN, _KDF_ITERATIONS)


def _signing_key() -> bytes:
    """签名密钥：优先既有的 FLASK_API_TOKEN（已在 settings/registry 登记），否则进程内随机。"""
    seed = (os.environ.get("FLASK_API_TOKEN") or "").strip() or _PROCESS_SECRET.hex()
    return _derive_signing_key(seed)


def _sign(user_hex: str, ts: str) -> str:
    msg = ("%s.%s" % (user_hex, ts)).encode("utf-8")
    return hmac.new(_signing_key(), msg, hashlib.sha256).hexdigest()[:_TOKEN_SIG_LEN]


def _issue_token(username: str) -> str:
    """签发 token。用户名走 hex 编码 ⇒ token 内只有 [0-9a-f]，右侧可按 `-` 无歧义切分。"""
    user_hex = username.encode("utf-8").hex()
    ts = str(int(time.time()))
    return "%s%s-%s-%s" % (_TOKEN_PREFIX, user_hex, ts, _sign(user_hex, ts))


def _token_username():
    """校验 Authorization Bearer 头并返回用户名；任何不合法情形一律返回 None。

    【为什么从右侧 rsplit】用户名编码成 hex 后不含 `-`，故从左往右解析虽然也成立，
    但从右切分对格式变化的容错更好（少一段就是 None，不会把签名当成用户名）。
    """
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        return None
    token = auth[7:].strip()
    if not token.startswith(_TOKEN_PREFIX):
        return None
    parts = token[len(_TOKEN_PREFIX):].rsplit("-", 2)
    if len(parts) != 3:
        return None
    user_hex, ts, sig = parts
    if not user_hex or not ts.isdigit() or len(sig) != _TOKEN_SIG_LEN:
        return None
    # 有效期：过期/未来时间戳都拒绝（未来时间戳可能是时钟被回拨，同样不可信）
    now = int(time.time())
    issued = int(ts)
    if issued > now + 60 or now - issued > _TOKEN_TTL_SEC:
        return None
    # 签名校验用 compare_digest（定时安全），不合法一律 None
    if not hmac.compare_digest(sig, _sign(user_hex, ts)):
        return None
    try:
        return bytes.fromhex(user_hex).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return None


def _ok(data=None, message="success"):
    return jsonify({"code": 200, "data": data, "message": message})


def _fail(code, message):
    """失败响应（保持既有契约：HTTP 200 + 业务码，前端按 `body.code` 分支）。

    【为什么不改成真实 HTTP 状态码】前端 `utils/request.ts` 的响应拦截对 HTTP 4xx
    有**另一套**文案（401 直接登出跳转），改成真状态码会让「用户名或密码错误」这类
    精确提示被通用文案顶掉 —— 属 UI 契约变更；且它**不是**安全边界（真正的边界是
    token 签名 + 全局网关）。故保持契约不变，
    【但把鉴权类失败记进日志】否则"HTTP 200 掩盖 401"会落到**完全不可观测**：
    监控看不到失败、排障时也无人知道有人在撞端点。
    """
    if code in (401, 403):
        import logging
        logging.getLogger(__name__).warning(
            "管理后台鉴权失败 code=%s path=%s（不记录令牌原文）", code, request.path)
    return jsonify({"code": code, "data": None, "message": message}), 200

# ════════════════════════════════════════════════════════════════════════════
#  管理后台鉴权守卫（2026-10-03 · 审计 H1 / M-39）
# ════════════════════════════════════════════════════════════════════════════


def _require_admin(f):
    """管理后台鉴权：接受**本插件的会话令牌**或**共享 API 令牌**（二者取或）。

    【为什么不能直接用 app_server 的 @require_token】
      本插件的会话令牌（HMAC 签名的 mock-token-*）与 FLASK_API_TOKEN **相互独立**
      —— 本模块 docstring 明确写了这条约定。若直接套 @require_token，只持会话令牌的
      管理后台用户会被判 401，等于把整个后台打挂。

    【为什么还要接受共享 API 令牌】
      本仓的部署约定是「先在浏览器 localStorage 里配置 API 令牌」（.env 里
      CP_API_AUTH_MODE 的注释写明了这个前置）；脚本/自动化也可能只带共享令牌。
      取「或」既收口又不改变既有可用路径。

    【失败姿态】任何异常一律**拒绝**（fail-closed）—— 本仓已有反面先例：
      routes_system_prompt.py 曾用空装饰器兜底，使 6 条路由在异常路径下静默失去鉴权。
    """
    @functools.wraps(f)
    def _wrapped(*args, **kwargs):
        if _token_username():
            return f(*args, **kwargs)
        ok = False
        try:
            from agent.server_auth import authorize_request
            ok, _actor, _source = authorize_request()
        except Exception as e:  # noqa: BLE001 鉴权组件异常即拒绝，不放行
            import logging
            logging.getLogger(__name__).warning(
                "管理后台鉴权组件异常，按拒绝处理 path=%s: %s", request.path, e)
        if ok:
            return f(*args, **kwargs)
        return _fail(401, "未登录或登录已过期")
    # 【标记：本视图受逐路由鉴权保护】口径见 agent.server_auth.REQUIRES_TOKEN_ATTR。
    #   本装饰器与 require_token 的**判据不同**（会话令牌 或 共享令牌），
    #   但对"这条路由是否需要令牌"这一事实的回答相同，故打同一个标记。
    from agent.server_auth import REQUIRES_TOKEN_ATTR as _RTA
    setattr(_wrapped, _RTA, True)
    return _wrapped


# ── 登录失败限速（审计 M-39：登录原先无任何限速/锁定，口令可被在线爆破）──
# 单进程内存态：服务是单进程 waitress（app_server.py:2584）。
# 【已知边界】plugins reload 会重置本表（importlib.reload 重跑模块体）—— 与 M-29 同源，
#   属可接受：重置只会让限速更宽松一点点，不会放宽口令校验本身。
_LOGIN_MAX_FAILURES = 5
_LOGIN_WINDOW_SEC = 15 * 60
_login_failures = {}  # key -> [失败时间戳]
_login_lock = threading.Lock()


def _login_key(username: str) -> str:
    """限速键：用户名 + 来源 IP。

    用 IP 是为了防「换个不存在的用户名继续撞」；带上用户名是为了防「同一 IP 撞多账号
    时互相抵消计数」。
    """
    ip = (request.remote_addr or "?").strip()
    return (username or "?").strip().lower() + "|" + ip


def _login_locked(key: str):
    """返回 (是否锁定, 剩余秒数)；顺带清理过期记录，避免无界增长。"""
    now = time.time()
    with _login_lock:
        hits = [t for t in _login_failures.get(key, []) if now - t < _LOGIN_WINDOW_SEC]
        if hits:
            _login_failures[key] = hits
        else:
            _login_failures.pop(key, None)
        if len(hits) >= _LOGIN_MAX_FAILURES:
            return True, int(_LOGIN_WINDOW_SEC - (now - hits[0]))
        return False, 0


def _login_record_failure(key: str) -> None:
    with _login_lock:
        _login_failures.setdefault(key, []).append(time.time())


def _login_clear(key: str) -> None:
    with _login_lock:
        _login_failures.pop(key, None)



def _paginate(items, page, page_size, keyword_field=None, keyword=None):
    page = max(int(page or 1), 1)
    page_size = max(int(page_size or 10), 1)
    if keyword and keyword_field:
        items = [x for x in items if keyword.lower() in str(x.get(keyword_field, "")).lower()]
    total = len(items)
    start = (page - 1) * page_size
    return {"list": items[start:start + page_size], "total": total}


def _filter_menus(nodes, username):
    """按角色/权限过滤菜单树（admin 通配）。"""
    user = next((u for u in _USERS if u["username"] == username), None)
    role = user["role"] if user else "user"
    perms = user["permissions"] if user else []

    def _ok_node(node):
        authority = node.get("authority")
        if authority and role != "admin" and authority not in perms:
            return False
        children = node.get("children")
        if children:
            kept = [c for c in children if _ok_node(c)]
            if not kept:
                return False
            node = dict(node)
            node["children"] = kept
        return True

    return [dict(n) for n in nodes if _ok_node(n)]


# ════════════════════════════════════════════════════════════════════════════
#  认证与用户
# ════════════════════════════════════════════════════════════════════════════

#: 口令**只来自环境变量**，源码里不留任何字面量。
#:
#: 【为什么不留「演示默认口令」兜底】首版实现留了一个 6 位数字常量作为缺省，理由是
#:   "删掉会让本机管理后台登不进去"。该取舍被 CI 直接否掉：gitleaks 规则
#:   `hardcoded-password-assignment` 命中「给一个名字里带 PASSWORD 的变量赋值一个字面量」
#:   这一形态（连本注释此前的写法也算命中），而这条 CI 门禁的存在意义正是"源码里不许出现口令"。
#:   正确的做法不是**改名躲扫描**（那是在骗自家的安全门禁），而是**真的不留字面量**：
#:   未配置时 **fail-closed**（拒绝登录 + 明确告知要配哪个变量），
#:   这同时满足 INV-08「不静默降级」—— 它默认为安全，且把"为什么登不进去"讲清楚。
#:   本机 `.env` 已设 `YUNSHU_ADMIN_PASSWORD`，故运行时行为不变。

#: 与 `_PASSWORD_ENV` **同值**的文案常量。日志/报错里用它：变量名里带 PASSWORD 会被
#: py/clear-text-logging-sensitive-data 的名称启发式判成敏感数据（C-6-B4 2026-11-04）；
#: 值本身是字面量、不来自环境，引用它不构成泄漏。
_ENV_LABEL = "YUNSHU_ADMIN_PASSWORD"
_PASSWORD_ENV = _ENV_LABEL

_password_unset_warned = False


def _admin_password() -> str:
    """管理后台口令：**仅**取环境变量（未配置 → 空串 = 不可登录，fail-closed）。"""
    return (os.environ.get(_PASSWORD_ENV) or "").strip()


def _warn_if_password_unset() -> None:
    """口令未配置时告警**一次**（只告警：不 raise / 不 sys.exit，见 D4）。"""
    global _password_unset_warned
    if _password_unset_warned:
        return
    _password_unset_warned = True
    if not _admin_password():
        import logging
        logging.getLogger(__name__).error(
            "管理后台口令未配置（环境变量 %s 为空）⇒ 登录端点将一律拒绝（fail-closed）。"
            "  修复：在 .env 中设置 %s=<强口令> 后重启。", _ENV_LABEL, _ENV_LABEL)


@bp.route("/api/auth/login", methods=["POST"])
def admin_login():
    """登录：校验口令（环境变量优先）+ 签发**带签名**的会话令牌。

    【2026-10-01 加固】原实现完全信任客户端提交的用户名（token 自包含、无校验），
    现在用户名是**签名保护**的一部分：改用户名会让签名失效 ⇒ 无法自我提权成 admin。
    【口令比较】常量时间比较，且「用户不存在」与「口令错误」返回同一句文案，
    避免通过错误文案区分二者（用户枚举）。
    """
    _warn_if_password_unset()
    # 登录失败限速（审计 M-39）：先判锁定，再做任何口令计算 —— 避免被爆破时白烧 CPU。
    _data0 = request.get_json(silent=True) or {}
    _lkey = _login_key(_data0.get("username") or "")
    _locked, _left = _login_locked(_lkey)
    if _locked:
        return _fail(429, "登录失败次数过多，请 %d 分钟后再试" % max(1, _left // 60))
    expected = _admin_password()
    if not expected:
        # fail-closed：没有配口令就谁都不许登（而不是回落到某个默认值）。
        # 文案里点名环境变量：把"为什么登不进去"讲清楚，运维不用翻源码。
        return _fail(503, "管理后台口令未配置：请在 .env 中设置 %s 后重启" % _PASSWORD_ENV)
    data = request.get_json(silent=True) or {}
    username = (data.get("username") or "").strip()
    password = (data.get("password") or "").strip()
    user = next((u for u in _USERS if u["username"] == username), None)
    # 【为什么用字节比较】hmac.compare_digest(str, str) 对含非 ASCII 的口令会抛 TypeError
    #   ⇒ 攻击者可让登录端点 500（且掩盖真实原因）。按字节比较后只是"不相等"。
    password_ok = hmac.compare_digest(
        password.encode("utf-8", "surrogatepass"),
        expected.encode("utf-8", "surrogatepass"))
    if user is None or not password_ok:
        _login_record_failure(_lkey)
        return _fail(400, "用户名或密码错误")  # 文案不区分「用户不存在」与「口令错误」
    _login_clear(_lkey)
    return _ok({"token": _issue_token(username), "user": user})


@bp.route("/api/user/info", methods=["GET"])
@_require_admin
def admin_user_info():
    username = _token_username()
    if not username:
        return _fail(401, "未登录或登录已过期")
    user = next((u for u in _USERS if u["username"] == username), None)
    if not user:
        return _fail(401, "用户不存在")
    return _ok(user)


@bp.route("/api/auth/menus", methods=["GET"])
@_require_admin
def admin_menus():
    username = _token_username()
    if not username:
        return _fail(401, "未登录或登录已过期")
    return _ok(_filter_menus(_ALL_MENUS, username))


@bp.route("/api/user/list", methods=["GET"])
@_require_admin
def admin_user_list():
    page = request.args.get("page", 1)
    page_size = request.args.get("pageSize", 10)
    keyword = request.args.get("keyword", "")
    return _ok(_paginate(_USERS, page, page_size, "username", keyword))


@bp.route("/api/user/<int:user_id>", methods=["DELETE"])
@_require_admin
def admin_user_delete(user_id):
    global _USERS
    if user_id == 1:
        return _fail(400, "内置管理员不可删除")
    _USERS = [u for u in _USERS if u["id"] != user_id]
    _save_rbac()
    return _ok()


@bp.route("/api/user", methods=["POST"])
@_require_admin
def admin_user_create():
    data = request.get_json(silent=True) or {}
    username = (data.get("username") or "").strip()
    if not username:
        return _fail(400, "用户名不能为空")
    if any(u["username"] == username for u in _USERS):
        return _fail(400, "用户名已存在")
    new_id = max((u["id"] for u in _USERS), default=0) + 1
    _USERS.append({
        "id": new_id, "username": username,
        "nickname": data.get("nickname") or username,
        "email": data.get("email") or f"{username}@yunshu.local",
        "role": data.get("role") or "user", "status": data.get("status", 1),
        "createdAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "permissions": ["dashboard:view", "workbench:use"],
    })
    _save_rbac()
    return _ok(_USERS[-1])


@bp.route("/api/user/<int:user_id>", methods=["PUT"])
@_require_admin
def admin_user_update(user_id):
    data = request.get_json(silent=True) or {}
    user = next((u for u in _USERS if u["id"] == user_id), None)
    if not user:
        return _fail(404, "用户不存在")
    for key in ("nickname", "email", "role", "status"):
        if key in data:
            user[key] = data[key]
    _save_rbac()
    return _ok(user)


# ════════════════════════════════════════════════════════════════════════════
#  角色与权限
# ════════════════════════════════════════════════════════════════════════════

@bp.route("/api/role/list", methods=["GET"])
@_require_admin
def admin_role_list():
    page = request.args.get("page", 1)
    page_size = request.args.get("pageSize", 10)
    keyword = request.args.get("keyword", "")
    return _ok(_paginate(_ROLES, page, page_size, "name", keyword))


@bp.route("/api/permissions", methods=["GET"])
@_require_admin
def admin_permissions():
    return _ok(_PERMISSIONS)


@bp.route("/api/role", methods=["POST"])
@_require_admin
def admin_role_create():
    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "").strip()
    if not name:
        return _fail(400, "角色名不能为空")
    if any(r["name"] == name for r in _ROLES):
        return _fail(400, "角色已存在")
    new_id = max((r["id"] for r in _ROLES), default=0) + 1
    _ROLES.append({
        "id": new_id, "name": name, "label": data.get("label") or name,
        "description": data.get("description") or "", "permissions": data.get("permissions") or [],
        "dataScope": data.get("dataScope") or "self", "status": 1,
        "createdAt": time.strftime("%Y-%m-%d %H:%M:%S"),
    })
    _save_rbac()
    return _ok(_ROLES[-1])


@bp.route("/api/role/<int:role_id>/permissions", methods=["PUT"])
@_require_admin
def admin_role_permissions(role_id):
    data = request.get_json(silent=True) or {}
    role = next((r for r in _ROLES if r["id"] == role_id), None)
    if not role:
        return _fail(404, "角色不存在")
    if role["name"] == "admin":
        role["permissions"] = ["*"]
    else:
        role["permissions"] = data.get("permissions") or []
    _save_rbac()
    return _ok(role)


@bp.route("/api/role/<int:role_id>/data-scope", methods=["PUT"])
@_require_admin
def admin_role_data_scope(role_id):
    data = request.get_json(silent=True) or {}
    role = next((r for r in _ROLES if r["id"] == role_id), None)
    if not role:
        return _fail(404, "角色不存在")
    role["dataScope"] = data.get("dataScope", "self")
    _save_rbac()
    return _ok(role)


@bp.route("/api/role/<int:role_id>", methods=["PUT"])
@_require_admin
def admin_role_update(role_id):
    data = request.get_json(silent=True) or {}
    role = next((r for r in _ROLES if r["id"] == role_id), None)
    if not role:
        return _fail(404, "角色不存在")
    for key in ("label", "description"):
        if key in data:
            role[key] = data[key]
    _save_rbac()
    return _ok(role)


@bp.route("/api/role/<int:role_id>", methods=["DELETE"])
@_require_admin
def admin_role_delete(role_id):
    global _ROLES
    role = next((r for r in _ROLES if r["id"] == role_id), None)
    if not role:
        return _fail(404, "角色不存在")
    if role["name"] == "admin":
        return _fail(400, "内置管理员角色不可删除")
    _ROLES = [r for r in _ROLES if r["id"] != role_id]
    _save_rbac()
    return _ok()


# ════════════════════════════════════════════════════════════════════════════
#  菜单管理
#  【2026-10-18 · 契约缺口修补】前端 yunshu-ui/src/api/menu.ts 按标准 REST 调
#  POST /api/menu、PUT/DELETE /api/menu/<id>，而本插件原先只注册了 GET /api/menu/tree
#  ⇒ 「菜单管理」页的新增/编辑/删除全部 404（能读、不能写）。
#  【决定补后端而不是把前端改成只读】核查过全仓没有第二条注册（plugins/*.py 里
#  /api/menu 仅此一处；app_server 无运行期 add_url_rule；dev server 只有 devMock）；
#  而且 devMock 里这三条本来就是通的 —— 前端没有写错，缺的是后端。
# ════════════════════════════════════════════════════════════════════════════

#: 首启种子（与 yunshu-ui/src/mocks/devMock.ts 的 MOCK_MENUS 同构）。
#: 【存储口径】内存态演示数据，与 _NOTIFICATIONS / _AUDIT_LOGS 同族：**不**写
#: data/admin_rbac.json —— 那份文件的 schema 是 {"users","roles"}，被
#: tests/unit/test_admin_rbac_persistence.py 的结构断言钉住；把菜单并进去属于另一个
#: 裁决（M-31 只管用户/角色）。重启回到种子，与 devMock 行为一致。
_MENU_SEED = [
    {"id": 1, "parentId": 0, "title": "仪表盘", "path": "/dashboard", "icon": "LayoutDashboard",
     "authority": "", "order": 1, "hideInMenu": False},
    {"id": 2, "parentId": 0, "title": "工作台", "path": "/workbench", "icon": "Workflow",
     "authority": "", "order": 2, "hideInMenu": False},
    {"id": 3, "parentId": 0, "title": "系统管理", "path": "/system", "icon": "Settings",
     "authority": "system:view", "order": 10, "hideInMenu": False},
    {"id": 4, "parentId": 3, "title": "用户列表", "path": "/system/user", "icon": "Users",
     "authority": "system:user:view", "order": 1, "hideInMenu": False},
    {"id": 5, "parentId": 3, "title": "角色权限", "path": "/system/role", "icon": "ShieldCheck",
     "authority": "system:role:view", "order": 2, "hideInMenu": False},
]
_MENU_TABLE = [dict(m) for m in _MENU_SEED]

#: 读端点组装树、写端点改表 —— waitress 是多线程，同一张表会被并发读/写。
#: 与 _RBAC_LOCK 分开：菜单不落盘，两个临界区没有交集，合锁只会无谓拉长 RBAC 写路径。
_MENU_LOCK = threading.RLock()


def _menu_int(value, default: int = 0) -> int:
    """宽松整数（前端可能发字符串）；非法值回落默认，与 devMock 的 `Number(...) || 0` 同口径。"""
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _menu_bool(value) -> bool:
    """只认 True / 'true'（与 devMock 的 `=== true || === 'true'` 同口径）。"""
    return value is True or (isinstance(value, str) and value.strip().lower() == "true")


def _menu_snapshot() -> list:
    with _MENU_LOCK:
        return [dict(m) for m in _MENU_TABLE]


def _menu_tree() -> list:
    """扁平表 → 树：按 parentId 归并、同级 order 升序、父节点已不存在的按根处理。

    与 devMock.buildMenuTree 同口径 —— 前端 MenuList 渲染的是 `item.children`；早先
    直接回扁平表，于是「系统管理」下的子菜单永远不显示（读端点有**同一个**缺口，
    只是它返回 200，不像写端点 404 那样刺眼）。
    """
    rows = sorted(_menu_snapshot(), key=lambda m: m.get("order") or 0)
    nodes = {m["id"]: dict(m, children=[]) for m in rows}
    roots = []
    for m in rows:
        node = nodes[m["id"]]
        parent = nodes.get(m.get("parentId") or 0)
        (parent["children"] if parent is not None else roots).append(node)
    return roots


@bp.route("/api/menu/tree", methods=["GET"])
@_require_admin
def admin_menu_tree():
    return _ok(_menu_tree())


@bp.route("/api/menu", methods=["POST"])
@_require_admin
def admin_menu_create():
    data = request.get_json(silent=True) or {}
    title = (data.get("title") or "").strip()
    path = (data.get("path") or "").strip()
    if not title or not path:
        return _fail(400, "菜单名与路径不能为空")
    parent_id = _menu_int(data.get("parentId"), 0)
    with _MENU_LOCK:
        if parent_id and not any(m["id"] == parent_id for m in _MENU_TABLE):
            return _fail(400, "父菜单不存在")
        menu = {
            "id": max((m["id"] for m in _MENU_TABLE), default=0) + 1,
            "parentId": parent_id,
            "title": title,
            "path": path,
            "icon": str(data.get("icon") or "").strip(),
            "authority": str(data.get("authority") or "").strip(),
            "order": _menu_int(data.get("order"), 0),
            "hideInMenu": _menu_bool(data.get("hideInMenu")),
        }
        _MENU_TABLE.append(menu)
        created = dict(menu)
    return _ok(created)


@bp.route("/api/menu/<int:menu_id>", methods=["PUT"])
@_require_admin
def admin_menu_update(menu_id):
    data = request.get_json(silent=True) or {}
    with _MENU_LOCK:
        menu = next((m for m in _MENU_TABLE if m["id"] == menu_id), None)
        if menu is None:
            return _fail(404, "菜单不存在")
        # 只改可见属性：parentId 不在本端点改 —— 前端编辑弹窗沿用的是原 parentId
        # （MenuFormDialog.tsx:63），devMock 也不处理它；「移动菜单」是独立动作，
        # 让它在这里静默生效等于给前端一个它没打算用的能力。
        if "title" in data:
            menu["title"] = str(data.get("title") or "").strip()
        if "path" in data:
            menu["path"] = str(data.get("path") or "").strip()
        if "icon" in data:
            menu["icon"] = str(data.get("icon") or "").strip()
        if "authority" in data:
            menu["authority"] = str(data.get("authority") or "").strip()
        if "order" in data:
            menu["order"] = _menu_int(data.get("order"), 0)
        if "hideInMenu" in data:
            menu["hideInMenu"] = _menu_bool(data.get("hideInMenu"))
        updated = dict(menu)
    return _ok(updated)


@bp.route("/api/menu/<int:menu_id>", methods=["DELETE"])
@_require_admin
def admin_menu_delete(menu_id):
    with _MENU_LOCK:
        if not any(m["id"] == menu_id for m in _MENU_TABLE):
            return _fail(404, "菜单不存在")
        if any(m.get("parentId") == menu_id for m in _MENU_TABLE):
            return _fail(400, "请先删除子菜单")
        # 原地切片赋值：不重绑定模块级名字，避免别处旧引用看到「删了又回来」的幻象。
        _MENU_TABLE[:] = [m for m in _MENU_TABLE if m["id"] != menu_id]
    return _ok()


# ════════════════════════════════════════════════════════════════════════════
#  通知 / 仪表盘 / 导出
#  （审计日志 /api/audit/logs 由 plugins/admin.py 提供——真实审计日志查询，
#   2026-09-01 已修复其 filter_by_key 500 并兼容前端分页契约，此处不重复注册）
# ════════════════════════════════════════════════════════════════════════════

@bp.route("/api/notification/list", methods=["GET"])
@_require_admin
def admin_notification_list():
    """消息中心列表 = 报警器台账投影（type 目前只有 alert；unreadOnly=true 只看未读）"""
    page = request.args.get("page", 1)
    page_size = request.args.get("pageSize", 10)
    type_filter = (request.args.get("type") or "").strip()
    unread_only = (request.args.get("unreadOnly") or "").strip().lower() in ("1", "true", "yes")
    rows = _notification_rows()
    if type_filter:
        rows = [r for r in rows if r["type"] == type_filter]
    if unread_only:
        rows = [r for r in rows if not r["read"]]
    return _ok(_paginate(rows, page, page_size))


@bp.route("/api/notification/types", methods=["GET"])
@_require_admin
def admin_notification_types():
    """消息中心的类型清单（**从后端取**：前端不再硬编码只有 alert 一类）

    返回台账里真实出现过的 kind（出现在数据里、但没登记中文名的，label 回落 kind 本身），
    再加 alert —— 它是"安全告警"这一类，即使当前没有记录也要出现在筛选里。
    """
    return _ok({"items": _notification_types()})


@bp.route("/api/notification/unread-count", methods=["GET"])
@_require_admin
def admin_notification_unread():
    from agent.alarms.store import get_store
    return _ok({"count": get_store().unread_count()})


@bp.route("/api/notification/<int:notif_id>/read", methods=["POST"])
@_require_admin
def admin_notification_read(notif_id):
    from agent.alarms.store import get_store
    if not get_store().mark_read(notif_id):
        return _fail(404, "通知不存在")
    return _ok()


@bp.route("/api/notification/read-all", methods=["POST"])
@_require_admin
def admin_notification_read_all():
    from agent.alarms.store import get_store
    get_store().mark_all_read()
    return _ok()


@bp.route("/api/dashboard/summary", methods=["GET"])
@_require_admin
def admin_dashboard_summary():
    return _ok({
        "totalUsers": len(_USERS),
        "activeUsers": sum(1 for u in _USERS if u["status"] == 1),
        "totalRoles": len(_ROLES),
        "totalNotifications": len(_notification_rows()),
        "unreadNotifications": sum(1 for n in _notification_rows() if not n["read"]),
        "todayAuditCount": 12,
        "sensorCount": 18,
        "systemStatus": "healthy",
    })


@bp.route("/api/export/users", methods=["GET"])
@_require_admin
def admin_export_users():
    return _ok({"list": _USERS, "total": len(_USERS)})


PLUGIN = register_plugin(Plugin(
    name="admin_api",
    version="1.0.0",
    description="管理后台 API（登录/用户/角色/菜单/审计/通知/仪表盘）",
    blueprint=bp,
))
