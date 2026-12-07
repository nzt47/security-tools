#!/usr/bin/env python3
"""
用户反馈闭环模块

功能：
- 收集用户点赞/点踩反馈
- 将用户反馈关联到具体的 trace_id
- 负面反馈自动进入失败模式分析
- 正面反馈作为优质案例存入知识库
- 反馈数据驱动 Prompt 优化
- 结构化日志输出（包含 trace_id、module_name、action、duration_ms）
"""

import os
import json
import time
import sqlite3
import logging
import threading
from datetime import datetime
from enum import Enum
from dataclasses import dataclass, field, asdict
from typing import Optional, Dict, Any, List, Tuple
from agent.logging_utils import log_dict

logger = logging.getLogger(__name__)


class FeedbackNotFound(ValueError):
    """反馈不存在（路由翻 404）"""


class FeedbackAlreadyResolved(PermissionError):
    """已标记解决 ⇒ 不允许再编辑（路由翻 409）

    【为什么不是"静默放过"】已解决意味着结论已经落地（可能进了知识/优质案例），
    再改原文会让"当时的结论"和"现在的内容"对不上；要改就新提一条反馈。
    """


class FeedbackType(Enum):
    """反馈类型枚举"""
    LIKE = "like"           # 点赞（正面反馈）
    DISLIKE = "dislike"     # 点踩（负面反馈）
    REPORT = "report"       # 举报
    SUGGESTION = "suggestion"  # 建议


class FeedbackStatus(Enum):
    """反馈处理状态"""
    PENDING = "pending"           # 待处理
    ANALYZED = "analyzed"         # 已分析
    RESOLVED = "resolved"         # 已解决
    ARCHIVED = "archived"         # 已归档


class FeedbackCategory(Enum):
    """反馈分类"""
    QUALITY = "quality"           # 质量问题
    ACCURACY = "accuracy"         # 准确性问题
    RELEVANCE = "relevance"       # 相关性问题
    COMPLETENESS = "completeness" # 完整性问题
    SPEED = "speed"               # 速度问题
    SAFETY = "safety"             # 安全问题
    USABILITY = "usability"       # 可用性问题
    OTHER = "other"               # 其他


@dataclass
class FeedbackRecord:
    """用户反馈记录

    skill_id / workflow_id 用于将反馈绑定到具体技能或工作流，
    驱动 SkillEnhancer 的参数优化与状态升降级。
    """
    feedback_id: str
    trace_id: str
    feedback_type: str
    rating: int = 0
    comment: str = ""
    category: str = "other"
    user_id: str = ""
    session_id: str = ""
    status: str = "pending"
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    analyzed_at: Optional[float] = None
    resolved_at: Optional[float] = None
    analysis_result: Dict[str, Any] = field(default_factory=dict)
    context: Dict[str, Any] = field(default_factory=dict)
    metadata: Dict[str, Any] = field(default_factory=dict)
    # 技能/工作流绑定字段（向后兼容，默认空字符串表示未绑定）
    skill_id: str = ""
    workflow_id: str = ""

    def to_dict(self) -> dict:
        d = asdict(self)
        d['created_at_iso'] = datetime.fromtimestamp(self.created_at).isoformat()
        d['updated_at_iso'] = datetime.fromtimestamp(self.updated_at).isoformat()
        if self.analyzed_at:
            d['analyzed_at_iso'] = datetime.fromtimestamp(self.analyzed_at).isoformat()
        if self.resolved_at:
            d['resolved_at_iso'] = datetime.fromtimestamp(self.resolved_at).isoformat()
        return d


@dataclass
class QualityCase:
    """优质案例（正面反馈归档）"""
    case_id: str
    trace_id: str
    user_id: str = ""
    feedback_id: str = ""
    title: str = ""
    content_summary: str = ""
    tags: List[str] = field(default_factory=list)
    quality_score: float = 0.0
    created_at: float = field(default_factory=time.time)
    context: Dict[str, Any] = field(default_factory=dict)
    metadata: Dict[str, Any] = field(default_factory=dict)
    # 关联技能/工作流（驱动 SkillEnhancer 自动晋升 PUBLISHED）
    skill_id: str = ""
    workflow_id: str = ""

    def to_dict(self) -> dict:
        d = asdict(self)
        d['created_at_iso'] = datetime.fromtimestamp(self.created_at).isoformat()
        return d


class FeedbackManager:
    """用户反馈管理器

    收集、分析、处理用户反馈，形成闭环优化。

    用法:
        manager = FeedbackManager()
        manager.submit_feedback(
            trace_id="trace_123",
            feedback_type="dislike",
            comment="回答不准确",
            category="accuracy"
        )
    """

    def __init__(self, storage_path: str = None):
        self.storage_path = storage_path or os.path.join(
            os.path.dirname(__file__), '..', 'data', 'feedback'
        )
        os.makedirs(self.storage_path, exist_ok=True)
        self._db_path = os.path.join(self.storage_path, 'feedback.db')
        self._local = threading.local()
        self._write_lock = threading.Lock()
        self._initialized = False

        logger.info(log_dict({'module_name': 'feedback', 'action': 'init', 'storage_path': self.storage_path, 'level': 'INFO'}))

    def _get_conn(self) -> sqlite3.Connection:
        if not hasattr(self._local, 'conn') or self._local.conn is None:
            os.makedirs(os.path.dirname(self._db_path), exist_ok=True)
            self._local.conn = sqlite3.connect(
                self._db_path, check_same_thread=False
            )
            self._local.conn.row_factory = sqlite3.Row
        return self._local.conn

    def initialize(self):
        if self._initialized:
            return

        with self._write_lock, self._get_conn() as conn:
            cursor = conn.cursor()

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS feedback (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    feedback_id TEXT NOT NULL UNIQUE,
                    trace_id TEXT NOT NULL,
                    feedback_type TEXT NOT NULL,
                    rating INTEGER DEFAULT 0,
                    comment TEXT DEFAULT '',
                    category TEXT DEFAULT 'other',
                    user_id TEXT DEFAULT '',
                    session_id TEXT DEFAULT '',
                    status TEXT DEFAULT 'pending',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    analyzed_at REAL,
                    resolved_at REAL,
                    analysis_result TEXT DEFAULT '{}',
                    context TEXT DEFAULT '{}',
                    metadata TEXT DEFAULT '{}',
                    skill_id TEXT DEFAULT '',
                    workflow_id TEXT DEFAULT ''
                )
            """)

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS quality_cases (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    case_id TEXT NOT NULL UNIQUE,
                    trace_id TEXT NOT NULL,
                    user_id TEXT DEFAULT '',
                    feedback_id TEXT DEFAULT '',
                    title TEXT DEFAULT '',
                    content_summary TEXT DEFAULT '',
                    tags TEXT DEFAULT '[]',
                    quality_score REAL DEFAULT 0,
                    created_at REAL NOT NULL,
                    context TEXT DEFAULT '{}',
                    metadata TEXT DEFAULT '{}',
                    skill_id TEXT DEFAULT '',
                    workflow_id TEXT DEFAULT ''
                )
            """)

            # 兼容老库：通过 PRAGMA + ALTER TABLE 增量补列（已存在则跳过）
            self._migrate_add_columns(cursor, "feedback",
                                      ["skill_id", "workflow_id"])
            self._migrate_add_columns(cursor, "quality_cases",
                                      ["skill_id", "workflow_id"])

            cursor.execute("CREATE INDEX IF NOT EXISTS idx_feedback_trace ON feedback(trace_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_feedback_type ON feedback(feedback_type)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_feedback_status ON feedback(status)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_feedback_user ON feedback(user_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_feedback_time ON feedback(created_at)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_feedback_skill ON feedback(skill_id) WHERE skill_id != ''")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_feedback_workflow ON feedback(workflow_id) WHERE workflow_id != ''")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_quality_trace ON quality_cases(trace_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_quality_tags ON quality_cases(tags)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_quality_time ON quality_cases(created_at)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_quality_skill ON quality_cases(skill_id) WHERE skill_id != ''")

            conn.commit()

        self._initialized = True
        logger.info(log_dict({'module_name': 'feedback', 'action': 'initialize', 'level': 'INFO'}))

    @staticmethod
    def _migrate_add_columns(cursor, table: str, columns: List[str]) -> None:
        """兼容老库：补齐缺失的列（已存在则跳过）

        Args:
            cursor: 数据库游标
            table: 表名
            columns: 待补列名列表（默认空字符串）
        """
        cursor.execute(f"PRAGMA table_info({table})")
        existing = {row[1] for row in cursor.fetchall()}
        for col in columns:
            if col not in existing:
                cursor.execute(
                    f"ALTER TABLE {table} ADD COLUMN {col} TEXT DEFAULT ''"
                )

    def submit_feedback(self, trace_id: str, feedback_type: str,
                        rating: int = 0, comment: str = "",
                        category: str = "other", user_id: str = "",
                        session_id: str = "",
                        context: Dict[str, Any] = None,
                        skill_id: str = "",
                        workflow_id: str = "") -> FeedbackRecord:
        """提交用户反馈

        Args:
            trace_id: 关联的追踪ID
            feedback_type: 反馈类型（like/dislike/report/suggestion）
            rating: 评分（1-5）
            comment: 反馈评论
            category: 反馈分类
            user_id: 用户ID
            session_id: 会话ID
            context: 上下文信息
            skill_id: 关联技能ID（驱动技能自进化）
            workflow_id: 关联工作流ID

        Returns:
            FeedbackRecord 反馈记录

        Raises:
            ValueError: rating 不在 0-5 范围或 feedback_type 非法时
        """
        # 边界显性化：参数校验
        if not trace_id:
            raise ValueError("trace_id 不能为空")
        if rating < 0 or rating > 5:
            raise ValueError(f"rating 必须在 0-5 之间，当前: {rating}")
        valid_types = {t.value for t in FeedbackType}
        if feedback_type not in valid_types:
            raise ValueError(
                f"feedback_type 非法: {feedback_type}，合法值: {valid_types}"
            )

        self.initialize()
        start_time = time.time()

        import uuid
        feedback_id = str(uuid.uuid4())[:8]

        record = FeedbackRecord(
            feedback_id=feedback_id,
            trace_id=trace_id,
            feedback_type=feedback_type,
            rating=rating,
            comment=comment,
            category=category,
            user_id=user_id,
            session_id=session_id,
            context=context or {},
            skill_id=skill_id,
            workflow_id=workflow_id,
        )

        try:
            with self._write_lock, self._get_conn() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """INSERT INTO feedback
                       (feedback_id, trace_id, feedback_type, rating, comment,
                        category, user_id, session_id, status, created_at,
                        updated_at, analysis_result, context, metadata,
                        skill_id, workflow_id)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (record.feedback_id, record.trace_id, record.feedback_type,
                     record.rating, record.comment, record.category,
                     record.user_id, record.session_id, record.status,
                     record.created_at, record.updated_at,
                     json.dumps(record.analysis_result, ensure_ascii=False),
                     json.dumps(record.context, ensure_ascii=False),
                     json.dumps(record.metadata, ensure_ascii=False),
                     record.skill_id, record.workflow_id)
                )
                conn.commit()

            # 自动处理：负面反馈进入失败分析，正面反馈存入优质案例
            if feedback_type == FeedbackType.DISLIKE.value:
                self._process_negative_feedback(record)
            elif feedback_type == FeedbackType.LIKE.value:
                self._process_positive_feedback(record)

            # TASK-03: 学习度量——反馈均分趋势数据源（rating 已持久化；埋点异常不影响主链路）
            try:
                from agent.learning_metrics import get_learning_metrics
                get_learning_metrics().record_feedback(record.rating)
            except Exception:
                pass

            duration_ms = (time.time() - start_time) * 1000
            logger.info(log_dict({'module_name': 'feedback', 'action': 'submit_feedback', 'feedback_id': feedback_id, 'feedback_type': feedback_type, 'category': category, 'skill_id': skill_id, 'workflow_id': workflow_id, 'level': 'INFO'}))

            return record
        except Exception as e:
            logger.error(log_dict({'module_name': 'feedback', 'action': 'submit_feedback', 'error': str(e), 'level': 'ERROR'}))
            raise

    def _process_negative_feedback(self, record: FeedbackRecord):
        """处理负面反馈：自动进入失败模式分析"""
        try:
            from agent.cognitive.failure_analysis import (
                report_failure, FailureType, FailureSeverity
            )

            # 映射反馈分类到失败类型
            failure_type_map = {
                "accuracy": FailureType.LOGIC_ERROR,
                "quality": FailureType.DATA_INVENTION,
                "relevance": FailureType.CONTEXT_LOSS,
                "completeness": FailureType.FLOW_SKIP,
                "other": FailureType.UNKNOWN,
            }

            failure_type = failure_type_map.get(record.category, FailureType.UNKNOWN)

            # 报告失败
            report_failure(
                trace_id=record.trace_id,
                message=f"用户负面反馈: {record.comment[:200]}",
                source="user_feedback",
                context={
                    "feedback_id": record.feedback_id,
                    "category": record.category,
                    "rating": record.rating,
                    "user_id": record.user_id,
                    "feedback_type": record.feedback_type,
                    "skill_id": record.skill_id,
                    "workflow_id": record.workflow_id,
                },
                evidence=[record.comment] if record.comment else []
            )

            # 更新反馈分析结果
            analysis_result = {
                "auto_analyzed": True,
                "failure_type": failure_type.value,
                "severity": FailureSeverity.MEDIUM.value,
                "entered_failure_analysis": True,
                "analysis_note": "负面反馈自动进入失败模式分析流程",
                "skill_id": record.skill_id,
                "workflow_id": record.workflow_id,
            }

            self._update_analysis(record.feedback_id, analysis_result)

            logger.info(log_dict({'module_name': 'feedback', 'action': '_process_negative_feedback', 'feedback_id': record.feedback_id, 'failure_type': failure_type.value, 'skill_id': record.skill_id, 'level': 'INFO'}))

        except Exception as e:
            logger.warning(log_dict({'module_name': 'feedback', 'action': '_process_negative_feedback', 'warning': f'处理负面反馈失败: {e}', 'feedback_id': record.feedback_id, 'level': 'WARNING'}))

    def _process_positive_feedback(self, record: FeedbackRecord):
        """处理正面反馈：存入优质案例知识库"""
        try:
            import uuid
            case_id = str(uuid.uuid4())[:8]

            title = f"优质案例 - {record.category}"
            content_summary = record.comment[:200] if record.comment else "用户点赞的回答"

            tags = [record.category, "positive_feedback"]

            quality_case = QualityCase(
                case_id=case_id,
                trace_id=record.trace_id,
                user_id=record.user_id,
                feedback_id=record.feedback_id,
                title=title,
                content_summary=content_summary,
                tags=tags,
                quality_score=float(record.rating) if record.rating > 0 else 4.5,
                context={
                    "session_id": record.session_id,
                    "feedback_comment": record.comment
                },
                skill_id=record.skill_id,
                workflow_id=record.workflow_id,
            )

            self._save_quality_case(quality_case)

            # 更新反馈分析结果
            analysis_result = {
                "auto_analyzed": True,
                "archived_as_quality_case": True,
                "case_id": case_id,
                "analysis_note": "正面反馈已归档为优质案例"
            }

            self._update_analysis(record.feedback_id, analysis_result)

            logger.info(log_dict({'module_name': 'feedback', 'action': '_process_positive_feedback', 'feedback_id': record.feedback_id, 'case_id': case_id, 'level': 'INFO'}))

        except Exception as e:
            logger.warning(log_dict({'module_name': 'feedback', 'action': '_process_positive_feedback', 'warning': f'处理正面反馈失败: {e}', 'feedback_id': record.feedback_id, 'level': 'WARNING'}))

    def _save_quality_case(self, case: QualityCase):
        """保存优质案例"""
        with self._write_lock, self._get_conn() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """INSERT INTO quality_cases
                   (case_id, trace_id, user_id, feedback_id, title,
                    content_summary, tags, quality_score, created_at,
                    context, metadata, skill_id, workflow_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (case.case_id, case.trace_id, case.user_id, case.feedback_id,
                 case.title, case.content_summary,
                 json.dumps(case.tags, ensure_ascii=False),
                 case.quality_score, case.created_at,
                 json.dumps(case.context, ensure_ascii=False),
                 json.dumps(case.metadata, ensure_ascii=False),
                 case.skill_id, case.workflow_id)
            )
            conn.commit()

    def _update_analysis(self, feedback_id: str, analysis_result: Dict[str, Any]):
        """更新反馈分析结果"""
        with self._write_lock, self._get_conn() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """UPDATE feedback
                   SET status = 'analyzed', analyzed_at = ?,
                       analysis_result = ?, updated_at = ?
                   WHERE feedback_id = ?""",
                (time.time(), json.dumps(analysis_result, ensure_ascii=False),
                 time.time(), feedback_id)
            )
            conn.commit()

    def get_feedback(self, feedback_id: str) -> Optional[FeedbackRecord]:
        self.initialize()

        with self._get_conn() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM feedback WHERE feedback_id = ?",
                (feedback_id,)
            )
            row = cursor.fetchone()

        if not row:
            return None

        return self._row_to_feedback(row)

    @staticmethod
    def _feedback_filter_sql(feedback_type: str = None, status: str = None,
                             category: str = None, user_id: str = "",
                             trace_id: str = "", skill_id: str = "",
                             workflow_id: str = "") -> Tuple[str, List[Any]]:
        """把筛选条件编成 (WHERE 片段, 参数)。

        列表与计数**必须共用这一份**（口径 §21）：`total` 若另写一套条件，
        迟早出现「共 N 条」与筛出来的行对不上，而且这种错不会报错。
        """
        where = " WHERE 1=1"
        params: List[Any] = []

        if feedback_type:
            where += " AND feedback_type = ?"
            params.append(feedback_type)

        if status:
            where += " AND status = ?"
            params.append(status)

        if category:
            where += " AND category = ?"
            params.append(category)

        if user_id:
            where += " AND user_id = ?"
            params.append(user_id)

        if trace_id:
            where += " AND trace_id = ?"
            params.append(trace_id)

        if skill_id:
            where += " AND skill_id = ?"
            params.append(skill_id)

        if workflow_id:
            where += " AND workflow_id = ?"
            params.append(workflow_id)

        return where, params

    def list_feedback(self, feedback_type: str = None, status: str = None,
                      category: str = None, user_id: str = "",
                      trace_id: str = "", skill_id: str = "",
                      workflow_id: str = "",
                      limit: int = 50,
                      offset: int = 0) -> List[FeedbackRecord]:
        self.initialize()

        where, params = self._feedback_filter_sql(
            feedback_type=feedback_type, status=status, category=category,
            user_id=user_id, trace_id=trace_id, skill_id=skill_id,
            workflow_id=workflow_id)

        sql = "SELECT * FROM feedback" + where + " ORDER BY created_at DESC LIMIT ? OFFSET ?"
        params = list(params) + [limit, offset]

        with self._get_conn() as conn:
            cursor = conn.cursor()
            cursor.execute(sql, params)
            rows = cursor.fetchall()

        return [self._row_to_feedback(row) for row in rows]

    def count_feedback(self, feedback_type: str = None, status: str = None,
                       category: str = None, user_id: str = "",
                       trace_id: str = "", skill_id: str = "",
                       workflow_id: str = "") -> int:
        """与 `list_feedback` 同条件的**真总数**（COUNT(*)，不是本页条数）。

        【2026-12-05】此前 `/api/feedback/list` 直接把 `len(records)` 当 total ⇒
        反馈中心永远显示「共 ≤50 条」，无论库里有多少。分页参数 offset 也因此
        没有可用的总数。
        """
        self.initialize()

        where, params = self._feedback_filter_sql(
            feedback_type=feedback_type, status=status, category=category,
            user_id=user_id, trace_id=trace_id, skill_id=skill_id,
            workflow_id=workflow_id)

        with self._get_conn() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) AS n FROM feedback" + where, params)
            row = cursor.fetchone()

        return int(row["n"] if row is not None else 0)

    def _row_to_feedback(self, row: sqlite3.Row) -> FeedbackRecord:
        return FeedbackRecord(
            feedback_id=row['feedback_id'],
            trace_id=row['trace_id'],
            feedback_type=row['feedback_type'],
            rating=row['rating'],
            comment=row['comment'],
            category=row['category'],
            user_id=row['user_id'],
            session_id=row['session_id'],
            status=row['status'],
            created_at=row['created_at'],
            updated_at=row['updated_at'],
            analyzed_at=row['analyzed_at'],
            resolved_at=row['resolved_at'],
            analysis_result=json.loads(row['analysis_result']),
            context=json.loads(row['context']),
            metadata=json.loads(row['metadata']),
            skill_id=row['skill_id'] if 'skill_id' in row.keys() else "",
            workflow_id=row['workflow_id'] if 'workflow_id' in row.keys() else "",
        )

    def get_feedback_by_trace(self, trace_id: str) -> List[FeedbackRecord]:
        return self.list_feedback(trace_id=trace_id)

    def get_feedback_by_skill(self, skill_id: str,
                              feedback_type: str = None,
                              limit: int = 100,
                              offset: int = 0) -> List[FeedbackRecord]:
        """按技能ID查询所有反馈

        Args:
            skill_id: 技能ID
            feedback_type: 可选过滤反馈类型
            limit: 返回上限
            offset: 偏移量

        Returns:
            List[FeedbackRecord] 该技能收到的反馈列表
        """
        return self.list_feedback(
            feedback_type=feedback_type,
            skill_id=skill_id,
            limit=limit,
            offset=offset,
        )

    def get_skill_feedback_summary(self, skill_id: str,
                                   days: int = 30) -> Dict[str, Any]:
        """单技能反馈聚合统计 — 驱动 SkillEnhancer 参数优化

        Args:
            skill_id: 技能ID
            days: 统计窗口（天）

        Returns:
            {
                skill_id, total, like_count, dislike_count,
                satisfaction_rate_percent, avg_rating,
                by_category, quality_cases_count,
                recent_dislike_comments, recommended_action
            }
        """
        self.initialize()
        start_time = time.time()
        since = time.time() - days * 86400

        with self._get_conn() as conn:
            cursor = conn.cursor()

            cursor.execute(
                """SELECT feedback_type, COUNT(*) as cnt
                   FROM feedback
                   WHERE skill_id = ? AND created_at >= ?
                   GROUP BY feedback_type""",
                (skill_id, since)
            )
            by_type = {row['feedback_type']: row['cnt']
                       for row in cursor.fetchall()}

            cursor.execute(
                """SELECT AVG(rating) as avg_r, COUNT(*) as total
                   FROM feedback
                   WHERE skill_id = ? AND created_at >= ?
                     AND rating > 0""",
                (skill_id, since)
            )
            row = cursor.fetchone()
            avg_rating = float(row['avg_r']) if row and row['avg_r'] is not None else 0.0
            total_rated = int(row['total']) if row else 0

            cursor.execute(
                """SELECT category, COUNT(*) as cnt
                   FROM feedback
                   WHERE skill_id = ? AND created_at >= ?
                   GROUP BY category ORDER BY cnt DESC""",
                (skill_id, since)
            )
            by_category = {row['category']: row['cnt']
                           for row in cursor.fetchall()}

            cursor.execute(
                "SELECT COUNT(*) as cnt FROM quality_cases WHERE skill_id = ? AND created_at >= ?",
                (skill_id, since)
            )
            quality_cases = cursor.fetchone()['cnt']

            cursor.execute(
                """SELECT comment, category, rating
                   FROM feedback
                   WHERE skill_id = ? AND feedback_type = 'dislike'
                     AND comment != ''
                   ORDER BY created_at DESC LIMIT 5""",
                (skill_id,)
            )
            recent_dislike = [
                {"comment": r['comment'], "category": r['category'],
                 "rating": r['rating']}
                for r in cursor.fetchall()
            ]

        like_count = by_type.get('like', 0)
        dislike_count = by_type.get('dislike', 0)
        total = like_count + dislike_count
        satisfaction = (like_count / total * 100) if total > 0 else 0.0

        # 推荐动作 — 由 SkillEnhancer 进一步解释与执行
        if total == 0:
            action = "no_data"
        elif satisfaction >= 90 and total >= 5:
            action = "promote_to_published"
        elif satisfaction < 50 and total >= 5:
            action = "consider_deprecate_or_merge"
        elif avg_rating and avg_rating < 3.0:
            action = "improve_params"
        else:
            action = "keep"

        duration_ms = (time.time() - start_time) * 1000
        logger.info(log_dict({'module_name': 'feedback', 'action': 'get_skill_feedback_summary', 'skill_id': skill_id, 'total': total, 'satisfaction_rate': round(satisfaction, 2), 'level': 'INFO'}))

        return {
            "skill_id": skill_id,
            "time_range_days": days,
            "total_feedback": total,
            "total_rated": total_rated,
            "like_count": like_count,
            "dislike_count": dislike_count,
            "satisfaction_rate_percent": round(satisfaction, 2),
            "avg_rating": round(avg_rating, 2),
            "by_type": by_type,
            "by_category": by_category,
            "quality_cases_count": quality_cases,
            "recent_dislike_comments": recent_dislike,
            "recommended_action": action,
        }

    def get_feedback_summary(self, days: int = 7) -> Dict[str, Any]:
        self.initialize()
        start_time = time.time()

        since = time.time() - days * 86400

        with self._get_conn() as conn:
            cursor = conn.cursor()

            cursor.execute(
                "SELECT COUNT(*) as cnt FROM feedback WHERE created_at >= ?",
                (since,)
            )
            total = cursor.fetchone()['cnt']

            cursor.execute(
                """SELECT feedback_type, COUNT(*) as cnt
                   FROM feedback WHERE created_at >= ?
                   GROUP BY feedback_type""",
                (since,)
            )
            by_type = {row['feedback_type']: row['cnt'] for row in cursor.fetchall()}

            cursor.execute(
                """SELECT status, COUNT(*) as cnt
                   FROM feedback WHERE created_at >= ?
                   GROUP BY status""",
                (since,)
            )
            by_status = {row['status']: row['cnt'] for row in cursor.fetchall()}

            cursor.execute(
                """SELECT category, COUNT(*) as cnt
                   FROM feedback WHERE created_at >= ?
                   GROUP BY category ORDER BY cnt DESC LIMIT 10""",
                (since,)
            )
            by_category = {row['category']: row['cnt'] for row in cursor.fetchall()}

            cursor.execute(
                "SELECT COUNT(*) as cnt FROM quality_cases WHERE created_at >= ?",
                (since,)
            )
            quality_cases = cursor.fetchone()['cnt']

        like_count = by_type.get('like', 0)
        dislike_count = by_type.get('dislike', 0)
        total_votes = like_count + dislike_count
        satisfaction_rate = (like_count / total_votes * 100) if total_votes > 0 else 0.0

        result = {
            "time_range_days": days,
            "total_feedback": total,
            "by_type": by_type,
            "by_status": by_status,
            "by_category": by_category,
            "quality_cases_count": quality_cases,
            "satisfaction_rate_percent": round(satisfaction_rate, 2),
            "like_count": like_count,
            "dislike_count": dislike_count,
        }

        duration_ms = (time.time() - start_time) * 1000
        logger.info(log_dict({'module_name': 'feedback', 'action': 'get_feedback_summary', 'days': days, 'total': total, 'satisfaction_rate': round(satisfaction_rate, 2), 'level': 'INFO'}))

        return result

    @staticmethod
    def _quality_case_filter_sql(tags: List[str] = None,
                                 skill_id: str = "") -> Tuple[str, List[Any]]:
        """优质案例的 (WHERE 片段, 参数)，列表与计数共用（口径 §21）。"""
        where = " WHERE 1=1"
        params: List[Any] = []
        if tags:
            for tag in tags:
                where += " AND tags LIKE ?"
                params.append(f'%{tag}%')
        if skill_id:
            where += " AND skill_id = ?"
            params.append(skill_id)
        return where, params

    def count_quality_cases(self, tags: List[str] = None,
                            skill_id: str = "") -> int:
        """与 `list_quality_cases` 同条件的真总数。"""
        self.initialize()

        where, params = self._quality_case_filter_sql(tags=tags, skill_id=skill_id)

        with self._get_conn() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) AS n FROM quality_cases" + where, params)
            row = cursor.fetchone()

        return int(row["n"] if row is not None else 0)

    def list_quality_cases(self, tags: List[str] = None,
                           skill_id: str = "",
                           limit: int = 50, offset: int = 0) -> List[QualityCase]:
        self.initialize()

        where, params = self._quality_case_filter_sql(tags=tags, skill_id=skill_id)

        sql = "SELECT * FROM quality_cases" + where + " ORDER BY quality_score DESC, created_at DESC LIMIT ? OFFSET ?"
        params = list(params) + [limit, offset]

        with self._get_conn() as conn:
            cursor = conn.cursor()
            cursor.execute(sql, params)
            rows = cursor.fetchall()

        results = []
        for row in rows:
            results.append(QualityCase(
                case_id=row['case_id'],
                trace_id=row['trace_id'],
                user_id=row['user_id'],
                feedback_id=row['feedback_id'],
                title=row['title'],
                content_summary=row['content_summary'],
                tags=json.loads(row['tags']),
                quality_score=row['quality_score'],
                created_at=row['created_at'],
                context=json.loads(row['context']),
                metadata=json.loads(row['metadata']),
                skill_id=row['skill_id'] if 'skill_id' in row.keys() else "",
                workflow_id=row['workflow_id'] if 'workflow_id' in row.keys() else "",
            ))

        return results

    def resolve_feedback(self, feedback_id: str,
                         resolution: str = "",
                         resolver: str = "") -> bool:
        """标记反馈为已解决"""
        self.initialize()
        start_time = time.time()

        feedback = self.get_feedback(feedback_id)
        if not feedback:
            raise ValueError(f"反馈不存在: {feedback_id}")

        try:
            with self._write_lock, self._get_conn() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """UPDATE feedback
                       SET status = 'resolved', resolved_at = ?,
                           updated_at = ?,
                           metadata = json_set(metadata, '$.resolution', ?,
                                              '$.resolver', ?)
                       WHERE feedback_id = ?""",
                    (time.time(), time.time(), resolution, resolver, feedback_id)
                )
                conn.commit()

            duration_ms = (time.time() - start_time) * 1000
            logger.info(log_dict({'module_name': 'feedback', 'action': 'resolve_feedback', 'feedback_id': feedback_id, 'resolver': resolver, 'level': 'INFO'}))
            return True
        except Exception as e:
            logger.error(log_dict({'module_name': 'feedback', 'action': 'resolve_feedback', 'error': str(e), 'level': 'ERROR'}))
            raise

    #: 可编辑字段 → 数据库列（**白名单**：列名是拼进 SQL 的，绝不接受调用方给的列名）
    EDITABLE_COLUMNS: Dict[str, str] = {
        "comment": "comment",
        "category": "category",
        "rating": "rating",
    }

    def update_feedback(self, feedback_id: str, *,
                        comment: Optional[str] = None,
                        category: Optional[str] = None,
                        rating: Optional[int] = None) -> FeedbackRecord:
        """编辑一条**未解决**的反馈（评论 / 分类 / 评分）

        Args:
            feedback_id: 反馈 id
            comment/category/rating: 只更新传了的字段（None = 不动）

        Raises:
            FeedbackNotFound: 不存在
            FeedbackAlreadyResolved: 已解决（含并发：更新语句本身带 status != 'resolved' 条件）
            ValueError: 没有可更新字段 / rating 非法
        """
        self.initialize()
        feedback = self.get_feedback(feedback_id)
        if not feedback:
            raise FeedbackNotFound("反馈不存在: %s" % feedback_id)
        if feedback.status == FeedbackStatus.RESOLVED.value:
            raise FeedbackAlreadyResolved("已标记解决的反馈不能再编辑（要补充请新提一条）")

        sets: List[str] = []
        params: List[Any] = []
        if comment is not None:
            sets.append(self.EDITABLE_COLUMNS["comment"] + " = ?")
            params.append(str(comment))
        if category is not None:
            sets.append(self.EDITABLE_COLUMNS["category"] + " = ?")
            params.append(str(category))
        if rating is not None:
            try:
                value = int(rating)
            except (TypeError, ValueError) as exc:
                raise ValueError("rating 必须是 0-5 的整数") from exc
            if value < 0 or value > 5:
                raise ValueError("rating 必须是 0-5 的整数")
            sets.append(self.EDITABLE_COLUMNS["rating"] + " = ?")
            params.append(value)
        if not sets:
            raise ValueError("没有可更新的字段（只支持 comment / category / rating）")

        with self._write_lock, self._get_conn() as conn:
            cursor = conn.cursor()
            # 条件里再判一次 status：并发"先编辑后标记解决"时，后到的编辑不许覆盖结论
            cursor.execute(
                "UPDATE feedback SET " + ", ".join(sets) + ", updated_at = ? "
                "WHERE feedback_id = ? AND status != ?",
                (*params, time.time(), feedback_id, FeedbackStatus.RESOLVED.value),
            )
            conn.commit()
            if cursor.rowcount == 0:
                raise FeedbackAlreadyResolved("已标记解决的反馈不能再编辑（要补充请新提一条）")

        updated = self.get_feedback(feedback_id)
        logger.info(log_dict({'module_name': 'feedback', 'action': 'update_feedback',
                              'feedback_id': feedback_id, 'fields': sorted(
                                  k for k, v in (("comment", comment), ("category", category),
                                                 ("rating", rating)) if v is not None),
                              'level': 'INFO'}))
        return updated

    def generate_feedback_report(self, days: int = 7) -> Dict[str, Any]:
        """生成反馈分析报告

        包含：满意度趋势、TOP问题分类、优质案例、优化建议等
        """
        self.initialize()
        start_time = time.time()

        summary = self.get_feedback_summary(days=days)

        # 获取负面反馈详情
        negative_feedback = self.list_feedback(
            feedback_type="dislike", limit=20
        )

        # 获取优质案例
        quality_cases = self.list_quality_cases(limit=10)

        # 生成优化建议
        suggestions = self._generate_optimization_suggestions(summary)

        report = {
            "report_period_days": days,
            "generated_at": time.time(),
            "generated_at_iso": datetime.now().isoformat(),
            "summary": summary,
            "top_issues": self._get_top_issues(negative_feedback),
            "quality_cases": [c.to_dict() for c in quality_cases],
            "optimization_suggestions": suggestions,
            "negative_feedback_count": len(negative_feedback),
        }

        duration_ms = (time.time() - start_time) * 1000
        logger.info(log_dict({'module_name': 'feedback', 'action': 'generate_feedback_report', 'days': days, 'suggestion_count': len(suggestions), 'level': 'INFO'}))

        return report

    def _get_top_issues(self, feedback_list: List[FeedbackRecord]) -> List[Dict[str, Any]]:
        """提取主要问题"""
        category_count = {}
        for fb in feedback_list:
            cat = fb.category
            category_count[cat] = category_count.get(cat, 0) + 1

        sorted_cats = sorted(category_count.items(), key=lambda x: x[1], reverse=True)

        issues = []
        for cat, count in sorted_cats[:5]:
            sample_comments = [
                fb.comment for fb in feedback_list
                if fb.category == cat and fb.comment
            ][:3]

            issues.append({
                "category": cat,
                "count": count,
                "sample_comments": sample_comments,
                "description": self._get_category_description(cat)
            })

        return issues

    def _get_category_description(self, category: str) -> str:
        descriptions = {
            "quality": "质量问题：回答内容质量不高",
            "accuracy": "准确性问题：回答内容不准确或有错误",
            "relevance": "相关性问题：回答与问题不相关",
            "completeness": "完整性问题：回答不完整或过于简略",
            "speed": "速度问题：响应速度太慢",
            "safety": "安全问题：涉及不安全或违规内容",
            "usability": "可用性问题：界面或交互不好用",
            "other": "其他问题",
        }
        return descriptions.get(category, "其他问题")

    def _generate_optimization_suggestions(self, summary: Dict[str, Any]) -> List[Dict[str, Any]]:
        """根据反馈数据生成优化建议"""
        suggestions = []

        by_category = summary.get('by_category', {})
        total = summary.get('total_feedback', 0)

        if total == 0:
            return suggestions

        # 按问题比例生成建议
        for category, count in sorted(by_category.items(), key=lambda x: x[1], reverse=True):
            ratio = count / total * 100
            if ratio > 15:
                priority = "high"
            elif ratio > 5:
                priority = "medium"
            else:
                continue

            suggestion = {
                "category": category,
                "count": count,
                "ratio_percent": round(ratio, 2),
                "priority": priority,
                "description": self._get_category_description(category),
                "suggestions": self._get_category_suggestions(category)
            }
            suggestions.append(suggestion)

        # 满意度建议
        satisfaction = summary.get('satisfaction_rate_percent', 0)
        if satisfaction < 60:
            suggestions.append({
                "category": "overall",
                "priority": "high",
                "description": f"用户满意度较低（{satisfaction}%），建议全面排查质量问题",
                "suggestions": [
                    "增加质量校验环节",
                    "优化 Prompt 提升回答质量",
                    "增加人工审核机制",
                    "建立用户反馈快速响应流程"
                ]
            })

        return suggestions

    def _get_category_suggestions(self, category: str) -> List[str]:
        suggestions_map = {
            "accuracy": [
                "增加事实核查步骤",
                "优化知识库检索精度",
                "增加多轮验证机制",
                "对关键信息添加引用来源"
            ],
            "quality": [
                "优化系统提示词",
                "增加输出格式规范",
                "提高 Critic 质量阈值",
                "增加多示例学习"
            ],
            "relevance": [
                "优化问题理解模块",
                "增加对话上下文保持机制",
                "改进意图识别算法",
                "增加话题漂移检测"
            ],
            "completeness": [
                "增加回答完整性检查",
                "优化 Prompt 要求详细回答",
                "增加输出结构模板",
                "提供追问机制"
            ],
            "speed": [
                "优化模型参数减少响应时间",
                "增加流式输出",
                "优化缓存策略",
                "使用更快的模型"
            ],
            "safety": [
                "加强内容安全过滤",
                "增加敏感词检测",
                "优化安全策略规则",
                "增加人工复核环节"
            ],
        }
        return suggestions_map.get(category, ["持续收集更多反馈，分析具体问题"])


_global_feedback_manager = None  # 保留作为 fallback

try:
    from agent.utils.singleton_manager import register_singleton, get_singleton
    _SINGLETON_AVAILABLE = True
except ImportError:
    _SINGLETON_AVAILABLE = False
    register_singleton = None
    get_singleton = None


def _create_feedback_manager(config=None):
    """FeedbackManager 工厂函数（供 SingletonManager 使用）"""
    obj = FeedbackManager()
    obj.initialize()
    return obj


def get_feedback_manager() -> FeedbackManager:
    global _global_feedback_manager
    if _SINGLETON_AVAILABLE:
        return get_singleton("feedback_manager")
    if _global_feedback_manager is None:
        _global_feedback_manager = _create_feedback_manager()
    return _global_feedback_manager


if _SINGLETON_AVAILABLE:
    register_singleton("feedback_manager", _create_feedback_manager)


__all__ = [
    'FeedbackType', 'FeedbackStatus', 'FeedbackCategory',
    'FeedbackRecord', 'QualityCase', 'FeedbackManager',
    'get_feedback_manager'
]
