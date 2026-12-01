"""EnvConfigManager — .env 文件配置管理器

职责:
- 管理 .env 文件的读写（单一敏感数据来源）
- 提供线程安全的 get/set/delete 操作
- 写入后自动更新 os.environ（热重载）
- 保留 .env 文件原有注释和格式

设计原则（三义）:
- 【不易】.env 是唯一敏感数据存储，不加密，依赖文件系统权限保护
- 【变易】所有修改都写入 .env 文件（UI 修改 → .env → os.environ → 代码读取）
- 【简易】原子写入：写临时文件 → rename，防止写入中断导致文件损坏

替代 SecureConfigManager:
- 取消加密存储中间层
- .env 文件作为唯一敏感数据来源
- UI 修改直接写入 .env，热重载到 os.environ

P1 安全加固:
- .env 文件创建/写入后自动设置权限为 600（仅 owner 可读写）
- Unix: os.chmod(path, 0o600)
- Windows: icacls /inheritance:r 移除继承 + 仅授权当前用户与 SYSTEM
- 失败降级为 warning，不阻塞主流程

P3 配置审计:
- 所有 set/delete 操作自动写入 logs/config_audit.jsonl
- 敏感 key（API_KEY/TOKEN/WEBHOOK/SECRET 等）的值自动脱敏
- 审计日志独立于业务日志，便于合规审计与事后溯源
"""

import getpass
import json
import logging
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

from agent.logging_utils import log_dict

# 【为什么模块级导入唯一锁原语（TASK-S8-02 步骤 3，不易）】本模块此前**自带一份**
# OS 文件锁平台分支（Windows `LK_LOCK` 字节锁 / POSIX `flock` 阻塞整文件锁，
# **无超时**），与 `agent/self_healing/watchdog_singleton.py`、`agent/knowledge/ingest.py`
# 是**手抄关系**。现在三处共用 `agent.utils.cross_process_lock`：本模块不再出现任何
# 平台分支（`platform.locking` / `flock` 这类调用只应存在于原语里）。
# 原语只依赖标准库（无反向依赖），可安全模块级导入。
from agent.utils.cross_process_lock import CrossProcessLock, LockUnavailable

logger = logging.getLogger(__name__)


# 【C-6-B4 2026-11-04 口径修正】日志里**不派生**密钥相关标识符：
#   先前写成"打 sha256 指纹"，但 CodeQL 按 py/weak-sensitive-data-hashing 判成
#   "拿口令做弱哈希"（high）—— 对凭据来说指纹方案反而更糟。正确做法是整段去掉：
#   只记"改了一项配置"，不出现变量名、不出现值、不出现指纹。

#: 跨进程锁的有限等待上限（秒）——**兜底值**，正常从 observability_config 读取。
#: 【为什么是 10s（不易）】写 .env 本身是毫秒级操作；10s 只可能来自"另一个进程
#: 卡住"。取 10s 既不会让正常并发写入被误伤，又保证卡死场景**有限**失败
#: （改写前是无限阻塞等待）。
DEFAULT_ENV_LOCK_TIMEOUT_SEC = 10.0

#: 覆盖 `.env` **目标文件**的环境变量（未设置时行为与以往完全一致）
#:
#: 【2026-09-13 新增 —— 修 P0：测试把真实 `.env` 写掉】
#: 原实现下 `get_env_config_manager()` 是**懒加载单例且无路径覆盖**，
#: 于是任何走到 `NetworkConfigManager.update()` 的测试都会写**仓库根的真实 `.env`**。
#: 实测：`tests/unit/test_network_config.py::TestNetworkConfigEncryption::`
#: `test_no_secure_manager_warning` 会把 `LLM_API_KEY` 覆盖成 `sk-test-key`
#: ⇒ 正在运行的服务随即对模型 401、响应退化成兜底文案，
#: **极易把"答得对"误判为"不达成"**（S9-01 的验证就被这样误导过）。
#: `.env.backups/` 已有数百次覆盖记录（2026-08-15 事故）⇒ 属**复发问题**。
#:
#: 本变量让测试把目标指向临时文件：**保留真实文件 I/O 契约**（比 mock 更好，
#: 审计日志/权限等契约仍可验证），但**永不触碰仓库 `.env`**。
ENV_FILE_OVERRIDE_VAR = "CP_ENV_FILE"

#: --------------------------------------------------------------------------
#: 【W1 / TASK-01】UUID 形态变量名检测：**CI / 测试期检查**，写入期不强制
#:
#: 事故形态（实测）：生产 .env 被写入 **1801** 行
#:   LLM_<UUID>_API_KEY / SEARCH_<UUID>_API_KEY（LLM 923 / SEARCH 878），
#:   每组只有 5 个不同取值（sk-test-key / sk-instance-key-12345 /
#:   sk-real-key-12345 / sk-real-key-original / 空值）=> 测试占位符。
#:
#: 来源：agent/network_config.py 在**未提供实例 id** 时用 str(uuid.uuid4())
#:   现造 id（第 347 / 352 / 706 / 745 / 1189 行），再经 _save_secure ->
#:   _key_to_env_var（第 253-272 行）把 id 拼进环境变量名，最终落到 set()。
#:
#: 【为什么**不**在 set() 里硬拒绝（重要，含实测回归）】
#:   初版守卫在 set() 抛 InvalidEnvVarName。但"实例 id 是 UUID"是**既有数据
#:   模型**：agent/data/network_config.json 现存 3 个 search_instances 的 id
#:   全为 UUID；validate_llm_instance 不要求 id（network_config.py:1616-1619）；
#:   POST /api/llm/instances 也不注入 id（routes_config.py:263-267）。
#:   而 _save_secure 把异常吞成一条 error 日志（network_config.py:405-409），
#:   路由仍返回 {"ok": true}（routes_config.py:270）=> 硬拒绝的实际后果是
#:   **静默丢失 API Key**。实测：初版守卫下
#:   tests/unit/test_instance_key_persistence_ui_path.py 有 4 个用例变红
#:   （UI 新建 LLM/搜索实例、存量 UUID 实例更新 Key、脱敏值不覆盖）。
#:   故改为"修源头 + 测试期检查"，见下。
#:
#: 【本组函数的定位】纯函数、无副作用，供**测试与巡检脚本**调用；
#:   **写入路径不调用它们**（set() 里没有任何校验调用）。
#:   对应检查：tests/unit/test_dotenv_no_uuid_pollution.py（生产 .env 现状锁 +
#:   生产者产出可读性）与 tests/unit/test_instance_key_persistence_ui_path.py
#:   （"返回成功 ⇒ Key 必须落盘"契约）。
#:
#: 【为什么只识别"UUID 形态"而不是所有连字符】历史上存在合法的连字符变量名
#:   （tests/unit/test_env_hot_reload.py:258 断言 LLM_TEST-MULTI-NEW_API_KEY），
#:   禁全体连字符会误伤既有契约 => 只精准识别 8-4-4-4-12 的 UUID 段。
#: --------------------------------------------------------------------------

#: 允许的变量名字符集（沿用历史契约：字母/数字/下划线/连字符）
ENV_VAR_NAME_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_-]*$')

#: 仓库根 .env 的**真实**路径（新增批量写入口的 fail-closed 判据）
#:
#: 【为什么单开这一条守卫（2026-11-14，alarm-channel-env-sync）】批量写入口
#: apply_many 是**新的**写路径（通道配置页用它把通道值镜像进 .env）。2026-08-15 事故是
#: 「测试把真实 .env 写掉 1801 行」，此前的防线只有 CP_ENV_FILE 的会话级地板。
#: 地板挡的是"忘了重定向"，挡不住"有人直接把目标指向仓库 .env 再写"。
#: 故这里再加一道：**测试进程 + 目标是仓库根 .env ⇒ 直接拒绝**（fail-closed）。
#: 只加在新入口上（不改 set/delete 的既有契约，避免动到存量用例的判据）。
_REPO_ENV_PATH = Path(__file__).resolve().parent.parent / ".env"


class EnvWriteRefused(PermissionError):
    """拒绝对仓库根 .env 的写操作（测试进程的 fail-closed 守卫）"""


def _running_under_pytest() -> bool:
    """当前进程是否在跑测试（判据用 sys.modules，不新增 env 开关）

    【为什么不读环境变量】本仓的「开关零缺口」门禁用 AST 机械提取全部 env 读取点，
    为测试专用的判断新增一个 env 键会把它判成未登记开关（channel_health.py 踩过）。
    """
    return "pytest" in sys.modules or "_pytest" in sys.modules

#: UUID 形态段（8-4-4-4-12 十六进制）——命中即判定为机器生成的实例 id 泄漏
_UUID_SEGMENT_RE = re.compile(
    r'[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}'
    r'-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}'
)


class InvalidEnvVarName(ValueError):
    """变量名未通过校验（空 / 非法字符 / 含 UUID 形态段）

    仅供测试与巡检脚本使用；写入路径不会抛它（见模块顶部说明）。
    """


def is_uuid_shaped_var_name(name: str) -> bool:
    """变量名是否含 UUID 形态段（PREFIX_UUID_SUFFIX 形态）"""
    return bool(name) and bool(_UUID_SEGMENT_RE.search(str(name)))


def validate_env_var_name(name) -> str:
    """校验变量名；不合法抛 InvalidEnvVarName（**测试/巡检用，写入路径不调用**）

    返回规范化后的名字（去除首尾空白）。

    【为什么不接进 set()】见模块顶部"为什么不在 set() 里硬拒绝"一节：
    硬拒绝 + _save_secure 吞异常 = 静默丢失 API Key。
    """
    if not isinstance(name, str) or not name.strip():
        raise InvalidEnvVarName(f'环境变量名不能为空: {name!r}')
    candidate = name.strip()
    if not ENV_VAR_NAME_RE.match(candidate):
        raise InvalidEnvVarName(
            f'环境变量名含非法字符（仅允许 [A-Za-z0-9_-]，且不得以数字开头）: {candidate!r}')
    if is_uuid_shaped_var_name(candidate):
        raise InvalidEnvVarName(
            f'拒绝 UUID 形态环境变量名（机器生成的实例 id 泄漏，'
            f'来源见 agent/network_config.py:706/:745/:1183）: {candidate!r}')
    return candidate


class EnvConfigManager:
    """.env 文件配置管理器

    线程安全，支持并发读写。
    所有写入操作自动同步到 os.environ（热重载）。

    Usage:
        manager = EnvConfigManager()
        manager.set('LLM_API_KEY', 'sk-xxx')  # 写入 .env + os.environ
        value = manager.get('LLM_API_KEY')     # 从 os.environ 读取
    """

    def __init__(self, env_file_path: str | Path | None = None):
        """初始化

        Args:
            env_file_path: .env 文件路径，默认为项目根目录的 .env
        """
        if env_file_path is None:
            # 【2026-09-13】优先取 `CP_ENV_FILE` 覆盖（测试/隔离用）；
            # 未设置时仍是仓库根 `.env`（与以往行为完全一致）。
            _override = str(os.environ.get(ENV_FILE_OVERRIDE_VAR) or "").strip()
            if _override:
                env_file_path = Path(_override)
            else:
                # 项目根目录（agent/ 的上一级）
                project_root = Path(__file__).resolve().parent.parent
                env_file_path = project_root / ".env"
        self._env_file = Path(env_file_path)
        self._file_lock = threading.Lock()
        # 【CHG-2026-0810】跨进程文件锁（.env.lock）：防多进程并发写 .env
        # 与 _file_lock（进程内线程锁）互补：进程内互斥 + 跨进程互斥
        self._lock_file = Path(str(self._env_file) + '.lock')
        # 【为什么锁对象在 __init__ 就建好（简易）】CrossProcessLock 构造是**无副作用**的
        # （只规范化路径，不建文件、不加锁）；真正的文件创建发生在 acquire() 里。
        # 【为什么不再持有裸句柄（不易）】改写前这里存 `self._lock_fd`（open('a+') 的
        # 文本句柄）：追加模式下 seek 对写无效、句柄生命周期要手工配对，且"同进程跨线程"
        # 完全没被覆盖。现在句柄与解锁都由原语托管，本属性随之删除（仓库内无外部引用）。
        self._cp_lock = CrossProcessLock(
            self._lock_file, name='env_config.lock',
        )
        self._ensure_file_exists()

    def _ensure_file_exists(self):
        """确保 .env 文件存在，不存在则创建空文件并设置权限"""
        if not self._env_file.exists():
            self._env_file.touch()
            logger.info(log_dict({
                'module_name': 'env_config',
                'action': 'env_config.init',
                'message': f'[Env配置] 已创建 .env 文件: {self._env_file}'
            }))
        # 【P1 安全加固】无论新建还是已存在，确保权限为 600
        # 已存在文件可能由其他工具创建（如 vim touch），权限未必符合要求
        self._secure_file_permissions()

    def get(self, key: str, default: str | None = None) -> str | None:
        """从环境变量读取配置值

        Args:
            key: 环境变量名（如 'LLM_API_KEY'）
            default: 默认值

        Returns:
            配置值，未找到返回 default
        """
        return os.getenv(key, default)

    def set(self, key: str, value: str):
        """写入配置到 .env 文件 + 更新 os.environ（热重载）

        Args:
            key: 环境变量名（如 'LLM_API_KEY'）
            value: 配置值
        """
        # 【W1 / TASK-01】此处**刻意不做** UUID 形态校验：硬拒绝会与"实例 id 本就是
        # UUID"的既有数据模型冲突，且 _save_secure 会吞掉异常 ⇒ 变成静默丢 Key。
        # 防御改为"修源头 + 测试期检查"，理由与实测回归见模块顶部说明。
        with self._file_lock:
            # 【P3 配置审计】记录修改前的值（用于审计追踪）
            old_value = os.environ.get(key)
            self._update_env_file(key, value)
            # 同步更新 os.environ（热重载，立即生效）
            os.environ[key] = value
            # 【P3 配置审计】写入审计日志
            # 【C-10：敏感 key 的**值不进审计函数**】即便 _mask_sensitive_value 只返回常量，
            # 把值当实参传进去仍会让"敏感数据流进日志写点"在静态分析里成立（且日后有人
            # 改坏脱敏就真的泄了）。敏感 key 走 _audit_log_sensitive：它**不接收任何值**，
            # 连"有没有旧值"都不记（口径 §4.2：原文/指纹/长度/布尔都不行）。
            if self._is_sensitive_key(key):
                self._audit_log_sensitive('set', key)
            else:
                self._audit_log('set', key, old_value, value)
            # [C-6-B4 2026-11-04] key 是「装着密钥的环境变量名」，与值同一股数据流：
            # 不记变量名、不记指纹，只记"改了一项"
            logger.info(log_dict({
                'module_name': 'env_config',
                'action': 'env_config.set',
                'message': '[Env配置] 已更新一项配置（.env + os.environ）'
            }))

    @property
    def env_file(self) -> Path:
        """.env 文件路径（只读；「重新锁定」要按它识别 #[unlocked] 行）"""
        return self._env_file

    # ──────────────────────────────────────────────────────────────────────────
    # 【2026-12-02 新增】解锁 A/B 级开关：把 .env 里的一行**注释掉**（不删值）
    #
    # 【为什么需要】开关中心的灰项里有一类是"被 .env 锁定"：env 是权威来源 ⇒ UI 不可改。
    # Owner 2026-12-02 拍板：A 级（B 级同样）可以解锁，方式 = **值先写覆盖层，再注释
    # .env 行**。覆盖层（agent/settings/overrides）在 env 缺席时才生效，所以顺序必须是
    # "先写覆盖层 → 再注释"，中间不会出现"两边都没有、值掉回默认"的窗口。
    #
    # 【不易】三条：
    # 1. **只注释不删值**：原行变成 "#[unlocked] KEY=value"，人和脚本都能原样恢复；
    # 2. 走同一个 .env 写入口（本类），保留备份 / 跨进程锁 / 审计 —— 不允许第二个写者；
    # 3. 测试进程 + 仓库根 .env ⇒ fail-closed 拒绝（与会话通道的 apply_many 同口径）。
    # ──────────────────────────────────────────────────────────────────────────

    #: 解锁注释行的固定前缀（便于识别与恢复；不要改格式，恢复逻辑按它精确匹配）
    UNLOCK_COMMENT_PREFIX = '#[unlocked] '

    def comment_out(self, key: str) -> Optional[str]:
        """把 .env 里的 KEY 行注释掉并从 os.environ 移除；返回原值（无该键 ⇒ None）"""
        key = str(key or '').strip()
        if not key:
            return None
        self._refuse_repo_env_under_tests()
        with self._file_lock:
            if not self._env_file.exists():
                return None
            content = self._env_file.read_text(encoding='utf-8')
            lines = content.splitlines()
            old_value: Optional[str] = None
            changed = False
            new_lines: List[str] = []
            for line in lines:
                stripped = line.strip()
                if (not changed and stripped and not stripped.startswith('#')
                        and '=' in stripped
                        and stripped.split('=', 1)[0].strip() == key):
                    old_value = stripped.split('=', 1)[1].strip()
                    new_lines.append(self.UNLOCK_COMMENT_PREFIX + line)
                    changed = True
                    continue
                new_lines.append(line)
            if not changed:
                return None
            self._backup_env_file()
            self._atomic_write(new_lines)
            os.environ.pop(key, None)
            self._audit_log('unlock_comment', key, old_value, None)
            logger.info(log_dict({
                'module_name': 'env_config',
                'action': 'env_config.unlock_comment',
                'message': '[Env配置] 已注释一行（解锁开关；原值保留在注释里）'
            }))
            return old_value

    def uncomment(self, key: str) -> Optional[str]:
        """恢复被 comment_out 注释掉的那一行（并把值写回 os.environ）；返回恢复的值"""
        key = str(key or '').strip()
        if not key:
            return None
        self._refuse_repo_env_under_tests()
        with self._file_lock:
            if not self._env_file.exists():
                return None
            content = self._env_file.read_text(encoding='utf-8')
            lines = content.splitlines()
            restored: Optional[str] = None
            new_lines: List[str] = []
            for line in lines:
                stripped = line.strip()
                marker = self.UNLOCK_COMMENT_PREFIX
                if (restored is None and stripped.startswith(marker)
                        and '=' in stripped):
                    body = stripped[len(marker):]
                    if body.split('=', 1)[0].strip() == key:
                        new_lines.append(body)
                        restored = body.split('=', 1)[1].strip()
                        continue
                new_lines.append(line)
            if restored is None:
                return None
            self._backup_env_file()
            self._atomic_write(new_lines)
            os.environ[key] = restored
            self._audit_log('unlock_restore', key, None, restored)
            logger.info(log_dict({
                'module_name': 'env_config',
                'action': 'env_config.unlock_restore',
                'message': '[Env配置] 已恢复一行（重新锁定开关）'
            }))
            return restored

    def delete(self, key: str):
        """从 .env 文件删除配置 + 从 os.environ 移除

        Args:
            key: 环境变量名
        """
        with self._file_lock:
            # 【P3 配置审计】记录删除前的值（用于审计追踪）
            old_value = os.environ.get(key)
            self._remove_from_env_file(key)
            os.environ.pop(key, None)
            # 【P3 配置审计】写入审计日志（敏感 key 同上：值不进入审计函数）
            if self._is_sensitive_key(key):
                self._audit_log_sensitive('delete', key)
            else:
                self._audit_log('delete', key, old_value, None)
            logger.info(log_dict({
                'module_name': 'env_config',
                'action': 'env_config.delete',
                'message': f'[Env配置] 已删除 {key}'
            }))

    # ──────────────────────────────────────────────────────────────────────────
    # 【2026-11-14 新增】批量写入口（一条原子链：一次读 → 一次备份 → 一次写）
    #
    # 【为什么需要】通道配置页一次要写 6 个键：用单键 set/delete 会把整份文件重写
    # 6 次、留 6 份备份，且中途失败**没有事务**（前 3 个键已落盘、后 3 个没落）。
    # 本方法把"一批键的改动"压成一次读改写，并把 previous 交回调用方用于回滚。
    #
    # 【口径（写死，改要同批改用例）】
    # - 空值 ⇒ **删除该键**（不写 KEY= 空串占位）；upsert 里的空串一律转成删除。
    # - 只写"真的变了"的键：值相同不重写、不产生备份（避免每点一次保存多一份备份）。
    # - 同名重复行：本批碰到的键收敛成一行，未碰到的行原样保留。
    # - 注释与行序原样保留（命中行原地替换/删除，新键追加末尾）。
    # - 审计逐键一条（敏感键只记键名 + 常量，值/长度/布尔都不进日志）。
    # - 测试进程 + 目标是仓库根 .env ⇒ 直接拒绝（fail-closed，见 _REPO_ENV_PATH）。
    # ──────────────────────────────────────────────────────────────────────────

    def apply_many(self, *, upsert: Optional[Mapping[str, str]] = None,
                   delete: Optional[Sequence[str]] = None) -> Dict[str, Any]:
        """批量写 .env（upsert + delete 一次原子落盘）

        Args:
            upsert: 键 → 新值（空串/None 视为删除该键）
            delete: 要删除的键（与 upsert 重叠时以 upsert 为准）

        Returns:
            {"written": [...], "removed": [...], "unchanged": [...],
             "previous": {键: 旧值或 None}, "wrote_file": bool}
            —— previous 用于调用方在后续步骤失败时回滚（值相同/未动的键不在里面）。
        """
        updates: Dict[str, str] = {}
        for raw_key, raw_value in (upsert or {}).items():
            key = str(raw_key).strip()
            if not key:
                continue
            text = '' if raw_value is None else str(raw_value).strip()
            if not text:
                continue                     # 空值 ⇒ 走删除，不写空串占位
            updates[key] = text

        removals: List[str] = []
        for raw_key in (delete or []):
            key = str(raw_key).strip()
            if not key or key in updates or key in removals:
                continue
            removals.append(key)

        result: Dict[str, Any] = {'written': [], 'removed': [], 'unchanged': [],
                                  'previous': {}, 'wrote_file': False}
        if not updates and not removals:
            return result

        self._refuse_repo_env_under_tests()

        with self._file_lock:
            lines: List[str] = []
            if self._env_file.exists():
                content = self._env_file.read_text(encoding='utf-8')
                if content.strip() == '' and self._env_file.stat().st_size > 0:
                    logger.warning(log_dict({
                        'module_name': 'env_config',
                        'action': 'env_config.empty_content_guard',
                        'message': '[Env配置] 警告: .env 存在但内容为空，疑似被误清空（已备份，写入继续）'
                    }))
                lines = content.splitlines()

            # 现有一切键值（同名多行取首个，与 _update_env_file 同口径）
            existing: Dict[str, str] = {}
            for line in lines:
                stripped = line.strip()
                if not stripped or stripped.startswith('#') or '=' not in stripped:
                    continue
                name, value = stripped.split('=', 1)
                existing.setdefault(name.strip(), value.strip())

            changed_upsert = {k: v for k, v in updates.items()
                              if existing.get(k) != v}
            changed_removals = [k for k in removals if k in existing]
            result['unchanged'] = sorted(set(updates) - set(changed_upsert))
            if not changed_upsert and not changed_removals:
                return result

            new_lines: List[str] = []
            handled: List[str] = []
            for line in lines:
                stripped = line.strip()
                if stripped and not stripped.startswith('#') and '=' in stripped:
                    name = stripped.split('=', 1)[0].strip()
                    if name in changed_upsert or name in changed_removals:
                        if name in handled:
                            continue             # 重复行收敛成一行
                        handled.append(name)
                        if name in changed_upsert:
                            new_lines.append(f'{name}={changed_upsert[name]}')
                        continue
                new_lines.append(line)
            # 新增键当成**一个块**追加：只在块前留一个空行。
            # 【为什么】（2026-11-15 实测）逐个追加时每个键前都会补一个空行
            # （上一行已非空）⇒ 一次写 6 个键会多出 6 个空行，.env 越写越松。
            appended = [k for k in changed_upsert if k not in handled]
            if appended:
                if new_lines and new_lines[-1].strip():
                    new_lines.append('')         # 空行分隔（与 _update_env_file 一致）
                for key in appended:
                    new_lines.append(f'{key}={changed_upsert[key]}')
                    handled.append(key)

            self._backup_env_file()
            self._atomic_write(new_lines)
            result['wrote_file'] = True

            # 热重载：写盘后立刻同步进程环境（与 set/delete 同款语义）
            for key, value in changed_upsert.items():
                os.environ[key] = value
            for key in changed_removals:
                os.environ.pop(key, None)

            for key in list(changed_upsert) + list(changed_removals):
                result['previous'][key] = existing.get(key)
                action = 'set' if key in changed_upsert else 'delete'
                if self._is_sensitive_key(key):
                    self._audit_log_sensitive(action, key)
                else:
                    self._audit_log(action, key, existing.get(key),
                                    changed_upsert.get(key))
            result['written'] = list(changed_upsert)
            result['removed'] = list(changed_removals)
            logger.info(log_dict({
                'module_name': 'env_config',
                'action': 'env_config.apply_many',
                'message': (f'[Env配置] 批量写入完成（改 {len(changed_upsert)} 项 / '
                            f'删 {len(changed_removals)} 项）')
            }))
        return result

    def _refuse_repo_env_under_tests(self) -> None:
        """测试进程拒写仓库根 .env（新增入口的 fail-closed 守卫）

        【为什么只在这一条路径上】set/delete 是存量契约（多个用例断言"写入成功"），
        给它们加拒绝会改变既有判据；而 apply_many 是**新增**路径，
        加严不需要动任何人。
        """
        if not _running_under_pytest():
            return
        try:
            target = self._env_file.resolve()
        except OSError:                                   # pragma: no cover
            return
        if target == _REPO_ENV_PATH.resolve():
            raise EnvWriteRefused(
                '测试进程拒绝写仓库根 .env（' + str(target) +
                '）—— 请用 CP_ENV_FILE 把目标重定向到临时文件')

    # ──────────────────────────────────────────────────────────────────────────
    # 【P3 配置审计日志】配置变更追踪
    #
    # 设计原则（三义）:
    # - 【不易】审计日志独立于业务日志，写入 logs/config_audit.jsonl
    #   每行一条 JSON，便于工具化分析与合规审计
    # - 【变易】敏感 key（API_KEY/TOKEN/WEBHOOK/SECRET 等）的值只记常量 ***
    #   （不保留任何前缀/后缀/长度——派生片段也是凭据的一部分，见下方注释）
    # - 【简易】失败降级为 warning，不阻塞主流程（写入已成功，不应回滚）
    # ──────────────────────────────────────────────────────────────────────────

    #: 敏感值在审计日志里的**唯一**形态（常量；不含任何原文片段/长度/指纹）
    REDACTED_VALUE = '***'

    # 敏感 key 匹配模式（大小写不敏感）
    _SENSITIVE_KEY_PATTERN = re.compile(
        r'API_KEY|TOKEN|WEBHOOK|SECRET|PASSWORD|CREDENTIAL',
        re.IGNORECASE
    )

    def _is_sensitive_key(self, key: str) -> bool:
        """key 是否属于敏感类（API_KEY/TOKEN/WEBHOOK/SECRET/PASSWORD/CREDENTIAL）"""
        return bool(self._SENSITIVE_KEY_PATTERN.search(str(key or "")))

    def _mask_sensitive_value(self, key: str, value: str | None) -> str | None:
        """脱敏敏感配置值

        规则:
        - 非敏感 key：原值返回
        - 敏感 key：**一律**只留常量占位 ***（不保留任何派生片段）
        - None 值：返回 None（用于 delete 操作的 new_value）

        【为什么连"前 4 + 后 4"也不给（C-10 py/clear-text-storage）】
        旧规则保留前 4 / 后 4 字符，看着像脱敏，实际把凭据的 8 个字符写进了
        logs/config_audit.jsonl（一个会被打包/取证的文件）——对高熵 Key 来说，
        前缀常常是"sk-xx"/账号段，后 4 位又足以做比对。口径 §4.2 写的是
        「真凭据不进日志：原文 / 指纹 / **长度** / 布尔全都不行」，派生片段同属此列。
        审计要证明的是"这个键被改过"，不是"值长什么样"，所以只留常量。

        Args:
            key: 配置 key（用于判断是否敏感）
            value: 配置值

        Returns:
            脱敏后的值
        """
        if value is None:
            return None
        if not self._SENSITIVE_KEY_PATTERN.search(key):
            return value
        return self.REDACTED_VALUE

    def _get_audit_log_path(self) -> Path:
        """获取审计日志文件路径

        路径: <项目根>/logs/config_audit.jsonl
        目录不存在时自动创建
        """
        project_root = Path(__file__).resolve().parent.parent
        logs_dir = project_root / 'logs'
        logs_dir.mkdir(parents=True, exist_ok=True)
        return logs_dir / 'config_audit.jsonl'

    def _audit_log_sensitive(self, action: str, key: str) -> None:
        """敏感 key 的审计记录：**入口不接收任何值**（只有 action + key）

        【为什么单开一个函数（C-10 py/clear-text-storage，实测）】上一版把值传给
        _audit_log 再在里面脱敏，值仍然流进日志写点的实参，静态分析照样报；更糟的是
        脱敏一旦被改坏就是真泄。这里让敏感值**根本到不了**审计函数：两个值位都写常量，
        连「有没有旧值」都不记（口径 §4.2 把布尔也排除在外）。
        """
        if action == 'delete':
            old_value, new_value = self.REDACTED_VALUE, None
        else:
            old_value, new_value = self.REDACTED_VALUE, self.REDACTED_VALUE
        self._write_audit_entry(action=action, key=key,
                                old_value=old_value, new_value=new_value)

    def _audit_log(self, action: str, key: str, old_value: str | None, new_value: str | None):
        """写入配置变更审计日志（**非敏感 key** 的原值轨）

        Args:
            action: 操作类型（'set' / 'delete'）
            key: 配置 key
            old_value: 修改前的值（非敏感 key 原样记录）
            new_value: 修改后的值（非敏感 key 原样记录）
        """
        self._write_audit_entry(
            action=action, key=key,
            old_value=self._mask_sensitive_value(key, old_value),
            new_value=self._mask_sensitive_value(key, new_value))

    def _write_audit_entry(self, *, action: str, key: str,
                           old_value: str | None, new_value: str | None) -> None:
        """落一行审计（JSONL + 链式审计）；失败只 warning，不阻塞配置写入"""
        try:
            entry = {
                'timestamp': datetime.now().isoformat(),
                'action': action,
                'key': key,
                'old_value': old_value,
                'new_value': new_value,
                'user': getpass.getuser(),
                'pid': os.getpid(),
                'trace_id': os.environ.get('TRACE_ID'),
            }
            log_path = self._get_audit_log_path()
            # JSONL 格式：每行一个 JSON 对象，追加写入
            with open(log_path, 'a', encoding='utf-8') as f:
                f.write(json.dumps(entry, ensure_ascii=False) + '\n')
            # S2-02：配置变更同步写入链式审计表（旧 JSONL 轨保留；UI/Agent 同表）
            try:
                from agent.audit import audit as _audit_facade
                _audit_facade.record(
                    f'config.env_{action}',
                    actor=str(entry.get('user') or 'system'),
                    subject=f'env:{key}',
                    payload={'key': key, 'pid': entry.get('pid'),
                             'trace_id': entry.get('trace_id'),
                             'legacy': 'logs/config_audit.jsonl'},
                    source='agent', status='success')
            except Exception as _ae:  # noqa: BLE001 审计失败不阻塞配置写入
                logger.debug(f'[Env配置] 链式审计留痕失败: {_ae}')
        except Exception as e:
            # 失败降级：仅 warning，不阻塞主流程
            # 原因：审计日志是合规增强，不应破坏配置写入（写入已成功）
            logger.warning(log_dict({
                'module_name': 'env_config',
                'action': 'env_config.audit_log_failed',
                'message': f'[Env配置] 审计日志写入失败（不阻塞主流程）: {e}'
            }))

    def reload(self):
        """重新加载 .env 文件到 os.environ

        用于手动触发重载（如外部修改了 .env 文件后）
        """
        with self._file_lock:
            if not self._env_file.exists():
                return
            content = self._env_file.read_text(encoding='utf-8')
            for line in content.splitlines():
                line = line.strip()
                if not line or line.startswith('#'):
                    continue
                if '=' in line:
                    k, v = line.split('=', 1)
                    k = k.strip()
                    v = v.strip()
                    # 移除可能的引号
                    if (v.startswith('"') and v.endswith('"')) or (v.startswith("'") and v.endswith("'")):
                        v = v[1:-1]
                    os.environ[k] = v
            logger.info(log_dict({
                'module_name': 'env_config',
                'action': 'env_config.reload',
                'message': '[Env配置] 已重新加载 .env 到 os.environ'
            }))

    def _backup_env_file(self):
        """【CHG-2026-0810】写前自动备份 .env 到 .env.backups/（防误清空兜底）

        背景: 并行会话测试/脚本曾把仓库根 .env 覆盖为单 KEY 测试值（事故复盘见
        docs/reports/parallel_session_sync_notice_20260810.md）。
        【不易】.env 是唯一敏感数据来源，任何写入前先留可回滚快照；
        即使被误写/误清空，也能从最近备份一键恢复。
        仅备份非空文件（空文件无可备份内容），避免为每次空写生成无用备份。
        """
        if not self._env_file.exists() or self._env_file.stat().st_size == 0:
            return
        backups_dir = self._env_file.parent / '.env.backups'
        backups_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime('%Y%m%d%H%M%S')
        backup_path = backups_dir / f'env.bak.{stamp}'
        i = 1
        while backup_path.exists():  # 同一秒多次写入：追加序号
            backup_path = backups_dir / f'env.bak.{stamp}_{i}'
            i += 1
        shutil.copy2(self._env_file, backup_path)
        logger.info(log_dict({
            'module_name': 'env_config',
            'action': 'env_config.backup',
            'message': f'[Env配置] 写入前已备份 .env → {backup_path.name}'
        }))
        self._prune_backups(backups_dir)

    @staticmethod
    def _prune_backups(backups_dir: Path, keep: int = 50):
        """保留最近 keep 份备份，清理更旧的（防无限堆积）"""
        try:
            backups = sorted(backups_dir.glob('env.bak.*'),
                             key=lambda p: p.name, reverse=True)
            for old in backups[keep:]:
                old.unlink()
        except OSError:
            pass  # 清理失败不影响主流程

    def _acquire_process_lock(self):
        """获取跨进程文件锁（写 .env 期间与其它进程互斥）

        【变易】锁原语由 `agent.utils.cross_process_lock` 提供（唯一实现）：
        平台分支（Windows 字节区间锁 / POSIX flock 整文件锁）**只在原语里**；
        锁文件仍为独立的 .env.lock（不锁 .env 本体，避免 rename 替换导致锁失效），
        路径与改写前完全一致（运维既有工具/清理脚本无需改动）。
        原语自己处理"空文件补哨兵"（Windows 字节锁要求锁定区域 ≥1 字节）。
        【CHG-2026-0810】日志增强：记录获取耗时，>1s 提示可能锁竞争
        （多进程同时写 .env 时的排查线索）。

        【为什么从"无限阻塞"改成"有限等待 + 显式失败"（TASK-S8-02 步骤 3，不易）】
        改写前用 `LK_LOCK` / `LOCK_EX` 阻塞式加锁、**没有超时**：另一个持锁进程若
        卡住（写盘 hang / 调试器断点 / 被杀在异常路径），本进程会**永远**停在
        `_atomic_write` 里——.env 写不进去、调用方也拿不到任何错误，只能人工介入。
        现在改为原语的有限等待：超过 `_lock_timeout_sec()` **抛 `LockTimeout`**，
        并先留一条 warning（进程内计数 + 审计/事件留痕由原语负责）。
        【为什么不降级为"无锁继续写"（不易）】.env 是唯一敏感数据源，且写入是
        "读→改→临时文件→rename"的非原子复合操作；无锁继续写会**静默丢失**另一个
        进程刚写入的 KEY（比抛错危险得多）。宁可显式失败让调用方/运维看见。
        """
        t0 = time.monotonic()
        logger.info(log_dict({
            'module_name': 'env_config',
            'action': 'env_config.lock_acquire_start',
            'message': f'[Env配置] 尝试获取跨进程锁: {self._lock_file.name}'
        }))
        timeout_s = self._lock_timeout_sec()
        try:
            self._cp_lock.acquire(timeout_s)
        except LockUnavailable as exc:
            # LockTimeout 是 LockUnavailable 的子类：一个 except 覆盖"超时"与
            # "非阻塞被拒"两种语义（原语有意如此设计）。
            elapsed_ms = int((time.monotonic() - t0) * 1000)
            logger.warning(log_dict({
                'module_name': 'env_config',
                'action': 'env_config.lock_timeout',
                'message': (
                    f'[Env配置] 获取跨进程锁失败（等待 {elapsed_ms}ms / 上限 '
                    f'{timeout_s:g}s），疑似其它进程长时间持有 {self._lock_file.name}，'
                    f'本次写入已放弃（不降级为无锁写入，避免静默丢配置）'
                ),
                'lock_wait_ms': elapsed_ms,
                'lock_timeout_sec': timeout_s,
            }))
            raise
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        logger.info(log_dict({
            'module_name': 'env_config',
            'action': 'env_config.lock_acquired',
            'message': f'[Env配置] 已获取跨进程锁（耗时 {elapsed_ms}ms）',
            'lock_wait_ms': elapsed_ms
        }))
        if elapsed_ms > 1000:
            logger.warning(log_dict({
                'module_name': 'env_config',
                'action': 'env_config.lock_contention',
                'message': (
                    f'[Env配置] 锁获取耗时 {elapsed_ms}ms > 1s，'
                    f'疑似其它进程正在写 .env（锁竞争），请排查'
                ),
                'lock_wait_ms': elapsed_ms
            }))

    def _release_process_lock(self):
        """释放跨进程文件锁（与 _acquire_process_lock 配对）

        【不易】原语的 `release()` 幂等且**线程亲和**（只有持有线程能释放），
        句柄关闭与 OS 解锁都在原语内部完成；本方法不再持有裸 fd，
        因此也不会出现"忘记 close 导致句柄泄漏"的路径。
        """
        try:
            self._cp_lock.release()
        finally:
            logger.info(log_dict({
                'module_name': 'env_config',
                'action': 'env_config.lock_released',
                'message': f'[Env配置] 已释放跨进程锁: {self._lock_file.name}'
            }))

    def _lock_timeout_sec(self) -> float:
        """跨进程锁的有限等待上限（秒）

        【为什么读 `knowledge.file_lock_timeout_sec`（简易）】它是云枢目前**唯一**
        的"文件锁超时"配置项（`observability_config` 声明 1-60s）。复用它可以避免
        再开一个只有一处用到的配置面；代价是键名带 knowledge 前缀、语义上更宽泛
        （两者都是"本机文件锁最多等多久"）。
        【为什么必须有兜底（不易）】配置模块不可用/键缺失时**绝不能**退化成
        "无限等待"——那正是本次要消灭的行为。解析失败一律回落 10s
        （实测写 .env 是毫秒级操作，10s 已远超正常等待）。
        """
        fallback = DEFAULT_ENV_LOCK_TIMEOUT_SEC
        try:
            from agent.monitoring.observability_config import get_observability_config

            value = float(get_observability_config().get(
                'knowledge.file_lock_timeout_sec', fallback))
        except Exception as exc:  # noqa: BLE001 配置不可用不阻断加锁
            logger.warning('[Env配置] 读取锁超时配置失败，使用默认 %.1fs: %s',
                           fallback, exc)
            return fallback
        return value if value > 0 else fallback

    def _update_env_file(self, key: str, value: str):
        """更新 .env 文件中的某个 KEY（存在则更新，不存在则追加）"""
        # 【CHG-2026-0810】写前自动备份（防误清空兜底）
        self._backup_env_file()

        lines = []
        found = False

        if self._env_file.exists():
            content = self._env_file.read_text(encoding='utf-8')
            # 【CHG-2026-0810】空内容守卫：文件非空但读出来为空 → 疑似被误清空
            if content.strip() == '' and self._env_file.stat().st_size > 0:
                logger.warning(log_dict({
                    'module_name': 'env_config',
                    'action': 'env_config.empty_content_guard',
                    'message': (
                        f'[Env配置] 警告: .env 存在但内容为空'
                        f'（{self._env_file.stat().st_size} 字节），疑似被误清空，'
                        f'已自动备份，本次写入继续'
                    )
                }))
            lines = content.splitlines()
            for i, line in enumerate(lines):
                stripped = line.strip()
                if stripped and not stripped.startswith('#') and '=' in stripped:
                    k = stripped.split('=', 1)[0].strip()
                    if k == key:
                        lines[i] = f'{key}={value}'
                        found = True
                        break

        if not found:
            # 追加到末尾
            if lines and lines[-1].strip():
                lines.append('')  # 空行分隔
            lines.append(f'{key}={value}')

        self._atomic_write(lines)

    def _remove_from_env_file(self, key: str):
        """从 .env 文件移除某个 KEY"""
        # 【CHG-2026-0810】写前自动备份（防误清空兜底）
        self._backup_env_file()

        if not self._env_file.exists():
            return

        content = self._env_file.read_text(encoding='utf-8')
        lines = content.splitlines()
        new_lines = []
        for line in lines:
            stripped = line.strip()
            if stripped and not stripped.startswith('#') and '=' in stripped:
                k = stripped.split('=', 1)[0].strip()
                if k == key:
                    continue  # 跳过要删除的行
            new_lines.append(line)

        self._atomic_write(new_lines)

    def _atomic_write(self, lines):
        """原子写入：写临时文件 → rename

        防止写入中断导致 .env 文件损坏。
        Windows 兼容：rename 不能覆盖已存在文件，需先删除目标。
        【CHG-2026-0810】全程持有跨进程文件锁，与其它进程写 .env 互斥
        （进程内互斥由调用方的 self._file_lock 保证）。
        """
        # 跨进程文件锁（确保目录存在后锁文件可创建）
        self._env_file.parent.mkdir(parents=True, exist_ok=True)
        t0 = time.monotonic()
        logger.info(log_dict({
            'module_name': 'env_config',
            'action': 'env_config.write_start',
            'message': f'[Env配置] 开始写入 .env（{len(lines)} 行）'
        }))
        self._acquire_process_lock()
        try:
            # 确保目录存在
            self._env_file.parent.mkdir(parents=True, exist_ok=True)

            # 写入临时文件
            tmp_fd, tmp_path = tempfile.mkstemp(
                dir=str(self._env_file.parent),
                prefix='.env_',
                suffix='.tmp'
            )
            try:
                with os.fdopen(tmp_fd, 'w', encoding='utf-8') as f:
                    f.write('\n'.join(lines))
                    if lines:
                        f.write('\n')  # 末尾换行

                # Windows 需要先移除目标文件（os.rename 不能覆盖已存在文件）
                if self._env_file.exists():
                    self._env_file.unlink()

                # rename 临时文件到目标（原子操作）
                os.rename(tmp_path, str(self._env_file))

                # 【P1 安全加固】rename 后权限继承自临时文件（mkstemp 默认 0o600 + umask），
                # 不一定符合 600 要求（特别是 Windows），需显式重设
                self._secure_file_permissions()
            except Exception:
                # 清理临时文件
                if os.path.exists(tmp_path):
                    os.unlink(tmp_path)
                raise
        finally:
            self._release_process_lock()
        logger.info(log_dict({
            'module_name': 'env_config',
            'action': 'env_config.write_done',
            'message': (
                f'[Env配置] 写入 .env 完成（{len(lines)} 行，'
                f'总耗时 {int((time.monotonic() - t0) * 1000)}ms）'
            )
        }))

    def _secure_file_permissions(self):
        """【P1 安全】设置 .env 文件权限为 600（仅 owner 可读写）

        跨平台策略:
        - Unix/Linux: os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
        - Windows: icacls /inheritance:r 移除继承 + /grant:r 仅授权当前用户与 SYSTEM

        设计原则（三义）:
        - 【不易】.env 是唯一敏感数据存储，权限保护是核心安全边界
        - 【变易】跨平台差异通过运行时分支处理
        - 【简易】失败降级为 warning，不阻塞主流程（避免权限设置失败导致写入回滚）
        """
        if not self._env_file.exists():
            return

        try:
            if sys.platform == 'win32':
                # Windows: icacls 限制 ACL
                # /inheritance:r 移除所有继承权限
                # /grant:r 替换式授权（仅保留指定的）
                username = os.environ.get('USERNAME') or os.environ.get('USER', '')
                cmd = ['icacls', str(self._env_file), '/inheritance:r']
                if username:
                    cmd.extend(['/grant:r', f'{username}:F'])
                cmd.extend(['/grant:r', 'SYSTEM:F'])

                # CREATE_NO_WINDOW 避免弹出控制台窗口
                creationflags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
                # 中文 Windows 下 icacls 输出 GBK 编码，默认 utf-8 解码会失败
                # 使用 errors='replace' 容错（我们只关心 returncode，不依赖输出内容）
                result = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    encoding='utf-8',
                    errors='replace',
                    timeout=5,
                    creationflags=creationflags,
                    check=False,
                )
                if result.returncode != 0:
                    logger.warning(log_dict({
                        'module_name': 'env_config',
                        'action': 'env_config.secure_permissions_failed',
                        'message': f'[Env配置] Windows icacls 设置权限失败: {result.stderr.strip()}'
                    }))
                    return
            else:
                # Unix/Linux: chmod 600（仅 owner 可读写）
                os.chmod(self._env_file, stat.S_IRUSR | stat.S_IWUSR)

            logger.info(log_dict({
                'module_name': 'env_config',
                'action': 'env_config.secure_permissions',
                'message': f'[Env配置] 已设置 .env 文件权限为 600（仅 owner 可读写）'
            }))
        except Exception as e:
            # 失败降级：仅 warning，不抛异常
            # 原因：权限设置是安全增强，不应破坏主流程（写入已成功）
            logger.warning(log_dict({
                'module_name': 'env_config',
                'action': 'env_config.secure_permissions_failed',
                'message': f'[Env配置] 设置文件权限失败（不阻塞主流程）: {e}'
            }))


# 模块级单例（懒加载）
_instance: EnvConfigManager | None = None


def get_env_config_manager() -> EnvConfigManager:
    """获取 EnvConfigManager 单例实例"""
    global _instance
    if _instance is None:
        _instance = EnvConfigManager()
    # [mypy 窄化] _instance 全局声明为 EnvConfigManager | None，
    # mypy 无法通过 if 窄化 global 变量类型，assert 显式收窄为 EnvConfigManager
    assert _instance is not None
    return _instance


def reset_env_config_manager() -> None:
    """丢弃单例（**测试/隔离专用**）

    Why 需要它：`get_env_config_manager()` 是懒加载单例，构造时就**定死**了
    `.env` 目标路径。测试若要通过 `CP_ENV_FILE` 把目标重定向到临时文件，
    必须能在每个用例之间重置单例，否则第二个用例仍会写上一个用例的目标
    （若上一个正好是仓库根 `.env`，隔离就失效了）。
    """
    global _instance
    _instance = None
