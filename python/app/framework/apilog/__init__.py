"""API 访问日志与错误日志：记录的组装（请求参数脱敏与截断、路由元数据、异常列）与异步写入。不依赖 Starlette，
HTTP 层的接入在 `framework/web/apilog*.py`，写入由 infra 实现 `ApiLogWriter`。"""
