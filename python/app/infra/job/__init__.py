"""定时任务领域。

任务管理、执行日志与 Excel 导出由本包提供，调度和处理器执行由
``app.framework.job`` 提供。具体的处理器在 ``infra/logger`` 与
``system/job`` 注册，启动和停机由应用生命周期统一管理。
"""
