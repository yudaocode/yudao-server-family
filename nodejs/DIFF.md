# Node.js 与 Java 契约差异

本文件只记录 Node.js 实现与固定 Java 契约之间已经核实的差异。路径与行为以 `/Users/yunai/Java/yudao-boot-mini-jdk17` 的 `9be291b8976509ce2e5efd57f71c51f6abb2a510` 为基线。

## App 文件接口暂不登记

| Java 契约 | Node.js 首版 | 判定 |
| --- | --- | --- |
| `GET /app-api/infra/file/presigned-url` | 未登记 | 有意差异 |
| `POST /app-api/infra/file/create` | 未登记 | 有意差异 |
| `POST /app-api/infra/file/upload` | 未登记 | 有意差异 |

Java 证据是 `yudao-module-infra/src/main/java/cn/iocoder/yudao/module/infra/controller/app/file/AppFileController.java`。该控制器提供上述三条 `/infra/file` 方法，路径由 App 端前缀组成 `/app-api/infra/file/*`。Java 的全局认证管线要求这些接口使用会员令牌，匿名请求返回 401，管理员令牌访问 App 路径返回 403。

Node.js 的 `src/infra/file/file.controller.ts` 保留同一组文件服务能力，但只登记 `/admin-api/infra/file/{upload,presigned-url,create}`。Node.js 首版没有会员登录模块，`nodejs/AGENTS.md` 约定 App 端只提供三个匿名接口，因此不登记需要会员令牌的三条 App 文件接口。这样避免把管理员令牌错误地当成会员令牌，也避免提供一个无法完成会员认证的伪 App 接口。

这不是生成脚本漏项。Node 的 `src/framework/apilog/routes.generated.ts` 由 Java 控制器生成 Node 已登记路由的子集，当前 App 元数据只包含三个匿名接口。`src/app-routes.spec.ts` 验证全部已登记 `/admin-api`、`/app-api` 路由均有 Java 元数据，当前通过。

### 后续收口条件

如果 Family 后续加入会员登录，应按 Java 契约新增三条 `/app-api/infra/file/*` 路由、会员令牌类型校验、权限和 E2E，然后重建 `routes.generated.ts`。在此之前，这三条接口保持“Java 有、Node 首版有意未提供”，不能标成 Node 已实现。
