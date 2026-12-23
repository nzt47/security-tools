# -*- coding: utf-8 -*-
"""B3：RRULE + IANA 时区排程解析测试（2026-12-24）"""
from datetime import datetime, timezone as dt_timezone

import pytest

from agent import schedule_rrule as R


class TestNormalize:
    def test_rrule_prefix_and_validation(self):
        assert R.normalize_rrule('RRULE:FREQ=DAILY;BYHOUR=9;BYMINUTE=30') == 'FREQ=DAILY;BYHOUR=9;BYMINUTE=30'
        assert R.normalize_rrule("freq=weekly;byday=mo;byhour=8;byminute=0").startswith("freq=weekly")
        for bad, needle in [
            ("", "不能为空"),
            ("BYHOUR=9", "FREQ="),
            ("FREQ=HOURLY", "FREQ"),
            ("FREQ=DAILY;BYSECOND=5", "BYSECOND"),
            ("FREQ=DAILY;BYHOUR=xx", "无法解析"),
        ]:
            with pytest.raises(ValueError) as exc:
                R.normalize_rrule(bad)
            assert needle in str(exc.value)

    def test_timezone_validation(self):
        assert R.normalize_timezone("") == ""
        assert R.normalize_timezone("Asia/Shanghai") == "Asia/Shanghai"
        with pytest.raises(ValueError) as exc:
            R.normalize_timezone("Mars/Olympus")
        assert "timezone" in str(exc.value)


class TestDue:
    def test_daily_due_with_timezone(self):
        rule = "FREQ=DAILY;BYHOUR=9;BYMINUTE=30"
        # 01:30:15 UTC == 09:30:15 Asia/Shanghai
        now = datetime(2026, 12, 24, 1, 30, 15, tzinfo=dt_timezone.utc)
        due = R.is_due_now(rule, "Asia/Shanghai", now)
        assert due == datetime(2026, 12, 24, 9, 30)
        # 同一分钟内仍命中（分钟级调度）
        assert R.is_due_now(rule, "Asia/Shanghai",
                           datetime(2026, 12, 24, 1, 30, 59, tzinfo=dt_timezone.utc)) is not None
        # 下一分钟不命中
        assert R.is_due_now(rule, "Asia/Shanghai",
                            datetime(2026, 12, 24, 1, 31, 0, tzinfo=dt_timezone.utc)) is None
        # 最近一次排程时刻 = 今天 09:30（任务时区本地 naive）
        assert R.most_recent_due(rule, "Asia/Shanghai",
                                 datetime(2026, 12, 24, 2, 0, tzinfo=dt_timezone.utc)) == datetime(2026, 12, 24, 9, 30)

    def test_weekly_byday_and_local_naive(self):
        rule = "FREQ=WEEKLY;BYDAY=MO,WE;BYHOUR=8;BYMINUTE=0"
        # 2026-12-24 是周四 → 不命中；2026-12-23 是周三 → 命中
        assert R.is_due_now(rule, "", datetime(2026, 12, 24, 8, 0)) is None
        assert R.is_due_now(rule, "", datetime(2026, 12, 23, 8, 0)) == datetime(2026, 12, 23, 8, 0)
        # 最近一次（周四 08:05）是周三 08:00
        assert R.most_recent_due(rule, "", datetime(2026, 12, 24, 8, 5)) == datetime(2026, 12, 23, 8, 0)

    def test_missed_since(self):
        rule = "FREQ=DAILY;BYHOUR=9;BYMINUTE=30"
        now = datetime(2026, 12, 24, 1, 31, tzinfo=dt_timezone.utc)  # 09:31 上海
        last_ok = datetime(2026, 12, 24, 1, 26, tzinfo=dt_timezone.utc)  # 09:26 上海
        last_after = datetime(2026, 12, 24, 1, 31, tzinfo=dt_timezone.utc)  # 09:31 上海
        assert R.missed_since(rule, "Asia/Shanghai", last_ok, now) is True
        assert R.missed_since(rule, "Asia/Shanghai", last_after, now) is False
        assert R.missed_since(rule, "Asia/Shanghai", None, now) is False

    def test_to_task_local(self):
        naive = R.to_task_local(datetime(2026, 12, 24, 9, 30), "")
        assert naive == datetime(2026, 12, 24, 9, 30)
        local = R.to_task_local(datetime(2026, 12, 24, 1, 30, tzinfo=dt_timezone.utc), "Asia/Shanghai")
        assert local == datetime(2026, 12, 24, 9, 30)
