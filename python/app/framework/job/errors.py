"""Cron 表达式的公开异常。"""


class CronParseError(ValueError):
    """表达式不能解析（Quartz `ParseException`），消息与 Java 相同。"""


class CronEvaluationError(RuntimeError):
    """计算下一次触发时间时 Quartz 抛出了运行时异常（例如某个字段的取值集合为空）。"""
