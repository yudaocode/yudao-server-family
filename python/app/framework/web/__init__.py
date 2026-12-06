"""HTTP 层的跨业务能力：统一响应、请求绑定与校验、认证与租户守卫、CORS 与异常处理。

Starlette 的 `Request`、`Response` 只出现在本包和各功能的 router 里；service 与 repository 不接触 HTTP 类型。
"""
