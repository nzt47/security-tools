"""会话任务管理（重构 Phase 0+，设计见 docs/plan/2027-01-01-会话任务管理重构方案.md）。

模块：model（纯状态机）、store（SQLite 存储）、service（命令/查询/恢复）、recovery（启动扫描/看护/重建）。
默认开关 CP_TASK_LEDGER_ENABLED 关闭；关闭时挂接方不调用服务、不产生任务库写入。
"""
