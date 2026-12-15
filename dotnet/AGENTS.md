# .NET 实现约定

继承[根规范](../AGENTS.md)，这里只写 .NET（C#）的做法。契约基线、线格式、租户、事务、测试与运行证据以根规范为准；令牌、提交后副作用这类已在 Rust、Go 确认过的家族约定，以 [Rust 规范](../rust/AGENTS.md)和 [Go 规范](../go/AGENTS.md)的对应章节为准，本文件只写 .NET 的落点和要额外防的坑。

## 1. 现状

- 2026-12-06 按用户指令开工，已有 MySQL 登录纵切：登录前租户接口（get-id-by-name、simple-list、get-by-website）、账号密码登录、权限信息与菜单、刷新、登出、三种验证码（获取、校验、登录二次校验）、跨域、认证与租户拒绝、参数校验响应。解决方案 `Yudao.sln` 有 Server、Framework、Module.System、Module.Infra 与两个测试项目。
- 同日续做 System 与 Infra 管理面：部门、岗位、字典类型与数据、菜单、角色与授权（角色菜单、用户角色、数据范围）、用户管理与个人中心（禁用、删除时吊销令牌）、租户与租户套餐（创建租户在一个事务里，套餐改菜单与换套餐传播到角色菜单）、操作日志（角色与用户的创建、更新、删除、重置密码，提交后写）、登录日志（登录、登出写入，管理端分页与详情）、Infra 参数配置、API 访问日志与错误日志（写入、查询、错误日志处理状态）、文件配置与文件（DB、LOCAL 两种存储，见第 9 节），以及 P1 的通知公告与推送、`/infra/ws` WebSocket、SSE（`/infra/sse/*` 与管理端配置、演示发送，默认关闭，见第 9 节）、站内信模板、发送与「我的站内信」（`Module.System/Notify`，模板参数用 `Framework/Web/Json/JavaJsonValue`）、Redis 监控（`Module.Infra/Redis`，INFO 按 `Framework/Common/JavaProperties` 的 Properties#load 与 ConcurrentHashMap 遍历顺序输出，单测与 Go 同一份 JDK 17 探针逐条一致；StackExchange.Redis 把 INFO 算作管理命令，监控经 `Framework/Redis/RedisAdminConnection` 另建一条开启 `AllowAdmin` 的连接，共用连接不开管理模式；它默认走 RESP3，INFO 回的 verbatim string 转字符串带 `txt:` 前缀，解析前去掉），P2 的地区与 IP（第 9 节）、数据源配置（`Module.Infra/DataSource`，密码按 `Framework/Db/FieldEncryptor` 的 hutool AES 加密存储，连接校验见第 9 节）、OAuth2 管理（`Module.System/OAuth2`：客户端增删改查，列表列按 `Dal/JacksonStringList` 读写；访问令牌分页与强制退出，删除照 Java 走登出、登录日志 LOGOUT_DELETE 202、不更新最后登录信息）、代码生成（`Module.Infra/Codegen`，表结构读取、表定义管理、预览与下载，Scriban 模板生成 C#、菜单 SQL 与 Vue3 Element Plus，见第 9 节）、社交登录（`Module.System/Social`：社交客户端与社交用户管理、授权跳转、社交快捷登录、账号密码登录时绑定、个人中心绑定与解绑，平台请求只经 E2E 的本机钉钉替身验证，见第 9 节）、短信（`Module.System/Sms`：渠道、模板、发送日志与四个渠道回调，发送验证码、短信登录与找回密码，五种渠道客户端只经本机回环的单测验证，见第 9 节）、邮件（`Module.System/Mail`：账号、模板、日志与发送，SMTP 客户端自己实现，正文按 Jsoup 1.24.1 的规则移植，投递只经本机假 SMTP 服务端验证，见第 9 节）；五种部门数据范围接在部门与用户的查询、修改上。单测、真库集成与 HTTP E2E（`e2e/dotnet/`）都在 MySQL 8.4 + Redis 7 上实跑通过，命令见第 11 节。2026-12-14 起主库也可以是 PostgreSQL（`YUDAO_DATABASE_URL=postgres://…`，方言处理见第 6 节）：同一批 HTTP E2E 用 `run.sh --db postgresql` 在 PostgreSQL 17 + Redis 7 上实跑通过（SSE 关闭、开启两轮）；真库集成测试的全部类同样在两种库上实跑（第 10 节）。Vue3 浏览器联调、BCrypt 由 .NET 写入后 Java 校验这一方向都没有验证。下文其余条目是已确认的约定，纵切以外的部分还没有实现。
- 设计来源是后端调研页（`ruoyi-backend-survey.html`，不在本仓库）的 .NET 面板：用户已确认 49/49 项，即 3 个首版确认点、19 项技术选型、27 个模块。目录按「分层」一项确认的宿主加模块类库，即路线 1。页上标为「尚未实测」的，本文件写在第 2 节表格的「落地前要验证」列或对应章节的待验项里。
- 开工条件：按需立项。有明确的使用方之后再开工，并且仓库根 `e2e/` 的共用用例至少覆盖登录、菜单、角色数据权限和租户隔离。在此之前不建解决方案和源码。
- 范围是芋道 Java 后端的 System + Infra，固定基线见根 `README.md`。独立运行，首发单节点：单进程、单实例。先验 Vue3 Element Plus。MySQL 先交付，PostgreSQL 用同一批用例实跑通过后再声明支持。
- 建立解决方案、验收命令或 E2E 入口时，在同一次变更里更新本文件。

## 2. 已确认的选型

| 方面 | 选择 | 落地前要验证 |
| --- | --- | --- |
| 运行时 | .NET 10 LTS、C#，`global.json` 锁定 SDK，中央包版本管理 | — |
| HTTP | ASP.NET Core Controllers、DataAnnotations、自有模型校验响应、认证拒绝响应与异常中间件 | 第 4 节列出的默认行为 |
| 数据访问 | SqlSugar，只作查询构造 | `bit(1)`、零值更新、时间时区；PostgreSQL 序列主键 |
| Redis | StackExchange.Redis | — |
| 令牌 | `Guid.NewGuid().ToString("N")`；自定义 `AuthenticationHandler`；BCrypt.Net-Next | 与 Java 哈希双向互认（未实测） |
| 调度 | Quartz.NET 的 Cron 与内存调度器 | Java Cron 样本对照：2026-12-14 不通过（第 12 节），替代方案待用户选定 |
| 推送 | 进程内 Hub，ASP.NET Core 原生 WebSocket 中间件 + SSE，不用 SignalR | — |
| 验证码 | 服务端自实现，SkiaSharp 出图 | Linux 原生资源包 |
| 日志 | 内置 `ILogger` 输出 JSON，Serilog 备选 | — |
| 接口文档 | Microsoft.AspNetCore.OpenApi（OpenAPI 3） | — |
| 测试 | xUnit 或 NUnit（建仓时定）、`WebApplicationFactory` | — |
| 代码生成 | Scriban（P2） | 生成物通过编译 |

数据访问的备选是 Dapper + MySqlConnector（SQL 全可见，动态条件和两种方言要手写），或 EF Core 10（Pomelo 的 MySQL provider 只支持到 EF Core 9，要先选定 provider）。没有选定的依赖见第 12 节。

## 3. 解决方案与依赖方向

```text
dotnet/
├── Yudao.sln
├── global.json                     # 锁定 SDK
├── Directory.Packages.props        # 中央包版本
├── src/
│   ├── Yudao.Server/               # Program.cs、装配、中间件管道
│   ├── Yudao.Framework/            # 跨业务能力
│   ├── Yudao.Module.System/
│   │   ├── Permission/Role/        # Controller、Service、Repository、Dto
│   │   └── ErrorCodes.cs           # 数值和文案与 Java ErrorCodeConstants 一致
│   └── Yudao.Module.Infra/
│       └── Api/                    # 供 System 调用：参数配置、WebSocket 与 SSE 发送
└── tests/
    ├── Yudao.UnitTests/            # 单测与依赖检查，不连库
    └── Yudao.IntegrationTests/     # 真库集成，单独运行
```

| 项目 | 允许引用的本仓库项目 |
| --- | --- |
| `Yudao.Server` | Module.System、Module.Infra、Framework |
| `Yudao.Module.System` | Framework，以及 Module.Infra 的 `Api` 契约 |
| `Yudao.Module.Infra` | Framework |
| `Yudao.Framework` | 无 |

- 项目引用在编译期挡住反向依赖：Infra、Framework 引用不到 System。
- 可见性：Controller 要被 ASP.NET Core 发现必须是 `public`，MVC 只用 public 构造函数激活它，所以构造函数注入的类型和 Action 签名里的请求、响应 DTO 都得是 `public`（否则 CS0051）。做法是 Controller 注入 `public` 的 Service 接口（如 `IRoleService`），Service 实现类、Repository、实体映射用 `internal`：internal 类的 public 构造函数可以接收 internal 类型。public Service 接口的方法签名只用 public DTO 和 public 的基础或技术类型（如 `long`、`CancellationToken`），不出现 internal 实体和映射类型；Java Service 返回 DO 的方法不照搬到这个接口上（第 5 节）。测试项目经 `InternalsVisibleTo` 访问 internal 类型。模块对外只公开 Controller、DTO、Service 接口、`Api` 契约和供 Server 注册服务的扩展方法。
- System 只能使用 Infra 的 `Api` 命名空间。项目引用拦不住这一条（Infra 的 Controller、DTO 和 Service 接口是 public），用依赖检查守住：在单测项目里写架构测试（候选 NetArchTest 或 ArchUnitNET，建仓时选定），纳入验收命令。
- Framework 计划中的目录有 Web、Security、Tenant、DataScope、Db、Redis、Captcha、Ip、OperateLog、Push、Job，用到时再建。业务表、业务 DTO 和业务流程留在模块里。
- Framework 内部的方向：`Common` 是最底层（`CommonResult`、`ErrorCode`、`PageParam`、`ServiceException`、Java 字符串语义），除 `PageParam` 用到 `Validation` 的校验特性外不引用其它功能目录；功能目录可以引用 `Common`。`ApiLog` 下有两个供各处共用的公开入口：`SafeExceptionText.Of`（应用日志里记录异常的唯一入口，不把异常对象交给 ILogger：`ArchitectureTests.LoggerMessagesTakeNoException` 守住 `[LoggerMessage]` 的参数不含异常，`NoLoggerExtensionCallTakesException` 扫描 Framework、两个模块与 Server 的 IL，守住不直接调用 `LoggerExtensions` 带异常的重载；把 `exception.Message` 之类原文当字符串参数传入不在两条守卫之内，由评审把关）与 `JavaJsonText`（Jackson 默认配置的字符串转义与 `Double#toString`，文件配置的 JSON 也用它）。
- Framework 需要业务能力时（令牌校验、权限判定、租户校验、字典、操作日志和 API 日志的写入），在 Framework 定义接口，由两个模块实现，Server 注册到 DI。
- 不采用 Clean Architecture 四层和 MediatR 管道。不新增项目，有独立复用、独立发布的需要时再提出拆分。
- 不建迁移项目，不预先建空文件或空层。方法名取 Java 方法名的 PascalCase，例如 `createRole` 对应 `CreateRole`。
- 开启 `<Nullable>enable</Nullable>`，构建把警告视为错误。

## 4. Controller、绑定与线格式

- Controller 只做三件事：取参、调用 Service、包装响应。`HttpContext`、`IActionResult` 等 ASP.NET Core 类型只出现在 Controller 和 `Framework/Web`。
- 下列默认行为在 `Framework/Web` 统一处理，第一条纵切用真实请求逐项验证：
  - 模型校验失败默认返回 400 的 ProblemDetails。替换 `ApiBehaviorOptions.InvalidModelStateResponseFactory`，返回 HTTP 200，`code` 为 400，`msg` 是「请求参数不正确:」加首个字段的文案。文案写在 DataAnnotations 特性的 `ErrorMessage` 里，取自 Java VO 的注解。多个字段同时违规时按 DTO 属性声明顺序取第一个（同 Go 第 4 节）；Java 不保证这个顺序，记在第 13 节，共用 E2E 只断言单字段失败（根规范第 6 节）。
  - Vue3 用 qs 的 `allowDots` 发查询参数，数组是 `ids[0]=1` 形式。模型绑定支持下标写法，仍要用真实请求验证点号和下标两种形式，并设定集合下标与参数个数的上限。
  - 标量转换按字段目标类型，以固定 Java DTO 的实际字段和 Jackson 2.21.4 的默认行为对照，不按类型大类统一推断。已核对的空串情形：`String` 字段保持空串；`Long` 字段视为 null（`UserSaveReqVO.deptId`）；`Set<Long>` 字段报「请求参数类型错误」，不转 null（`UserSaveReqVO.postIds`）；`byte[]`、`char[]` 得到空数组；`Object` 保留空串，所以 `NotifyTemplateSendReqVO.templateParams`、`FileConfigSaveReqVO.config`（`Map<String, Object>`）里的 `""` 值原样保留。`Map<String, Object>` 字段本身（同 Go 第 4 节）：`null` 为 null；空串和只含不大于 U+0020 字符的字符串报「请求参数类型错误:」，其它字符串、数字、布尔、数组报「请求参数类型错误:字段」。需要键顺序与值的 Java 类型时（站内信模板参数）字段声明为 `JavaJsonValue`：按 LinkedHashMap 读取（重复的键位置不变、取最后的值；整数按大小为 Integer、Long、BigInteger，小数为 Double），`ToJavaString` 是 Java `toString`，`ToJson` 按 yudao ObjectMapper 写回；读取上限同 Jackson `StreamReadConstraints`（嵌套 1000 层、数字 1000 位、属性名 50000 个 UTF-8 字节、字符串 20,000,000 个码元），超出按系统异常。请求体整体的嵌套上限也是 1000 层。其它类型按实际字段和反序列化器逐个对照。可空值类型 `int?`、`long?`、`bool?` 对应 Java 的盒装 `Integer`、`Long`、`Boolean`，空串、纯空白和字面 `"null"` 都得到 null；非空的 `int`、`long`、`bool` 对应基本类型，得到 0 / false（`Framework/Web/Json/JavaJsonBody.cs`，单测 `JavaJsonBodyBoxedTests`）。数字和布尔与字符串互转按 Jackson 默认：字符串字段收到数字或布尔转成字符串，数值、布尔字段收到对应的字符串转成该类型。实现可以像 Rust `framework::web` 的 `parse_json_body` 那样先按目标类型解析、出错再修正，但不照搬它对可空集合的放宽（Rust「与 Java 的差异」）。System.Text.Json 的 `NumberHandling` 只覆盖从字符串读数字，其余写成按目标类型生效的转换器。
  - 认证和授权的拒绝不经过异常：`AuthenticationHandler` 默认的 challenge、forbid 直接写 HTTP 401、403。重写 `HandleChallengeAsync`、`HandleForbiddenAsync`，权限过滤器的拒绝结果也一样，显式写出根规范第 4 节的响应（HTTP 200，`code` 401 / 403 与 Java 文案）。这一层的拒绝对下载、导出和 SSE 接口同样适用，见下一条。
  - 路由匹配按 Spring MVC：区分大小写、不容忍多余的尾部斜杠。ASP.NET Core 路由不区分大小写，`Framework/Security/RouteMatching.cs` 用匹配到的端点模板再按原始路径精确比对，比不上的按未匹配处理（未登录 401，否则 404「请求地址不存在」）；用户类型（`/admin-api` 管理员、`/app-api` 会员）取自实际匹配的端点，不取自原始路径，类型不符返回 403「没有该操作权限」。
  - 跨域头在响应开始写出时补上（`Response.OnStarting`），所以 401、403、400、业务错误和 500 等异常响应都带合法来源的跨域头，对应 Java 的 `CorsFilter` 在过滤器链最前写头。
- 业务异常和兜底异常由异常中间件转成 HTTP 200 加 `code` / `msg`，不返回 ProblemDetails；异常中间件只处理抛出的异常。拒绝按发生的层次处理，不按成功响应的形式整类排除：认证、权限这一层先拒绝的，下载、导出和 SSE 也照样返回这套 JSON，例如 Java 里未登录的 `/infra/sse/connect` 初始请求被安全管线拦下，返回 HTTP 200 加 `code` 401。进入 Action 之后的分支按 Java 该处理函数的实际状态码和内容类型返回：Java `SseController#connect` 里用户上下文不完整是 HTTP 401、`clientId` 不合法是 HTTP 400、首帧发送或注册失败是 HTTP 503，都是空响应体（固定 Java `SseController#connect`）；下载读取失败、路由边界的错误同样照 Java 实际行为。`/infra/ws` 在 Java 的安全管线里放行，未登录由握手拦截器拒绝，各分支按 Java 握手的实际响应逐一对照，不从 SSE 的结果推导。
- 线格式写成统一的 System.Text.Json 转换器，各 DTO 不各写一套：camelCase，空值输出 `null`（不设忽略空值）；`long` 按根规范第 4 节的边界输出数字或字符串；时间输出毫秒时间戳并使用显式配置的时区，不用默认的 ISO 字符串；空集合输出 `[]`。字段顺序按 Java 类的字段声明顺序（Jackson 默认）：分页响应的 `data` 是 `{"total": …, "list": […]}`（Java `PageResult` 先声明 `total`；修订前 .NET 输出 `list` 在前，任务日志按固定 Java 实跑响应逐字比较 `data` 时发现）。这条只管 `data` 以内：外层 `CommonResult` 的键序 .NET 为 `code`、`data`、`msg`，Java 为 `code`、`msg`、`data`，没有改（JSON 对象无序，E2E 只比较排序后的键集合、`code`、`msg` 与 `data` 的 JSON 文本，`test_infra_job_log.py` 的 `JobLogJavaErrorsTest` 把两边的外层键序打印成 `[evidence]` 记录）。
- 每个 Action 用特性登记 Java 的权限码，字符串与 `@PreAuthorize` 一致，由统一的授权过滤器判定：菜单查不到就拒绝，`super_admin` 放行，免登录的接口显式标出。
- 接口文档用 Microsoft.AspNetCore.OpenApi，第一条纵切通过后导出对照，只比路径、方法、参数位置和鉴权。

## 5. Service 与错误

- Controller 注入的 Service 按第 3 节写成 public 接口加 internal 实现，按接口注册到 DI。Repository 是 internal 具体类，按具体类型注册。
- 模块内部协作（内层 Service 之间传实体、事务句柄）需要 internal 类型时，按实际调用在模块内用 internal 接口或直接注入 internal 实现类，在本模块的注册扩展方法里登记；这些成员不放进 public Service 接口，也不出现在 Controller 签名里。不为此新增项目或层。除上面两条外，接口只用在两种情况：Framework 反向调用业务（第 3 节），或者确实有多个实现，例如文件存储、推送发送器、验证码存储。
- 业务错误抛 Framework 定义的业务异常，带 Java 的错误码和文案，由异常中间件转成响应。Service 不构造 HTTP 响应。
- 写操作先校验后落库，校验拆成 `Validate` 开头的方法。
- Java 没有的缓存不加。缓存名、键格式和失效时机照 Java。
- 异步方法一路 `await`，不用 `.Result`、`.Wait()`。编译器警告 CS4014 只覆盖「在 async 方法里调用返回 Task 的方法却没有 await」；`_ =` 丢弃、非 async 方法里的调用和 `async void` 都不在内。另加异步分析器补上这些情况（候选 Microsoft.VisualStudio.Threading.Analyzers，规则集建仓时定），和警告视为错误一起纳入构建。

## 6. Repository、SqlSugar、租户与数据范围

- SqlSugar 只当查询构造用：读用 `Queryable` 拼条件（`WhereIF` 对应 Java Mapper「有值才加条件」），写用显式的插入、更新并指定要写的列。不用 CodeFirst 建表，不用全局过滤器（`QueryFilter`）和 AOP 改写查询。
- Repository 方法通过参数接收数据库句柄（`ISqlSugarClient`），在连接池和事务上都能运行，自己不开启也不提交事务。
- 第一条纵切先实测三处：MySQL `bit(1)` 列读写、零值更新、时间列与时区。PostgreSQL 的 `<表名>_seq` 主键随 PostgreSQL 验收。主键生成和逻辑删除（查询加 `deleted = 0`，删除写 `deleted = 1`）都经 `Framework/Db` 的统一入口，各 Repository 不自己处理。
- `create_time`、`update_time`、`creator`、`updater` 由应用写入。
- 租户按根规范第 5 节和 Go 第 6 节：Repository 方法必须有租户作用域参数，从 `Framework/Tenant` 的入口取已经加好条件的查询，原生 SQL 和后台任务同样不会漏。ORM 的全局过滤器（含 EF Core 查询过滤器）不用；要在 .NET 上例外采用时先问用户。
- 每个业务模块一份忽略租户的表清单，对应 Java 的 `@TenantIgnore` 实体，逐项写依据。临时忽略租户显式构造并写明原因。
- 数据范围只在 `system_users`、`system_dept` 两个 Repository 里显式拼条件，规则同 Go 第 6 节，不用过滤器或管道改写。缺少登录用户上下文时拒绝请求，关闭数据范围用显式参数并写明原因。
- 业务 SQL 留在所属功能的 Repository 里。`Framework/Db` 只放与业务表无关的方言辅助。
- PostgreSQL 主库（`Framework/Db/DbFactory.FromUrl` 按 URL 的 scheme 选 MySqlConnector 或 Npgsql 与 SqlSugar 的 DbType，根 `sql/postgresql/ruoyi-vue-pro.sql` 建表）：
  - `deleted` 在 PostgreSQL 是 `int2`，其余 `bit(1)` 是 `bool`。实体保持 `bool`，`DbFactory` 的 EntityService 给名为 `deleted` 的 `bool` 列挂 `PostgreSqlDeletedConverter`，条件、插入、更新都按 `smallint` 传参（SqlSugar 默认按 boolean 传参，`smallint = boolean` 报错）。
  - 主键照 Java `@KeySequence`：插入前取序列的 `nextval` 写入主键（`TenantQueries.InsertAsync`）。序列为 `<表名>_seq`，`@KeySequence` 不同名的登记在 `TenantQueries.SequenceName`（9be291b 只有刷新令牌：`system_oauth2_refresh_token` 取 `system_oauth2_access_token_seq`，与访问令牌共用，见第 13 节「PostgreSQL 主库的差异」）。请求里带的编号在 PostgreSQL 上不生效，同 Java（`SelectKeyGenerator` 覆盖）与 Go。
  - 方言辅助在 `Framework/Db/SqlDialects`：标识符引号（`LockingReads` 的列别名）、`FIND_IN_SET` 换成 Java `DbTypeEnum` 的 PostgreSQL 模板 `POSITION(',' || CAST(x AS VARCHAR) || ',' IN ',' || col || ',') > 0`（租户按域名查询）。启动时的表结构检查读 `current_schema()`。
  - 时间列是 `timestamp without time zone`，读写都按服务时区的本地时间，存到微秒（MySQL `datetime` 到秒）。

## 7. 事务与提交后的副作用

- 语义同 Go 第 7 节：最外层 Service 开启事务，把事务句柄作为参数传给内层 Service 和 Repository，任一步失败整体回滚。Java 方法指定了隔离级别时沿用。
- 不用环境事务 `TransactionScope`，也不用特性、过滤器或管道自动包事务。
- 请求中止的 `CancellationToken`（`HttpContext.RequestAborted`）传进数据库调用时，取消发生在提交之前会让事务回滚，按整体回滚处理；已经提交的不受影响。提交之后的清缓存和派发不传这个令牌。Java 在客户端断开时的行为没有实测，不据此声称与 Java 一致。
- 确认提交成功后，最外层 Service 直接清理相关缓存，再派发成功的操作日志和本次写入产生的推送。回滚或提交结果不确定时不派发。不建提交后队列、领域事件和 outbox。
- 事务的清理（`DbFactory.InTransactionAsync`，PostgreSQL 的命名锁事务同样经它）：work 抛出后回滚，回滚本身失败（连接已断开）时仍抛出 work 的原始异常，未提交的写入由数据库随会话结束回滚；提交失败时抛出提交的异常。释放句柄前先摘掉 SqlSugar 挂着的事务对象，因为 SqlSugar 5.1.4.222 的 `Dispose` 会先对它再回滚一次：在断开的连接上抛出时盖住原异常，而且抛出后不再释放连接。摘掉之后，正常结束的连接回到池里，断开的连接由驱动丢弃。`DbTransactionTests` 在 MySQL 8.4 与 PostgreSQL 17 上实跑：修订前，事务里强制断开本会话（库端确认会话已结束）后 work 抛出的 `ArithmeticException`，在 PostgreSQL 上被 `ObjectDisposedException: NpgsqlTransaction` 盖住，在 MySQL 上被 `InvalidOperationException: Connection must be Open; current state is Broken` 盖住；MySQL 单连接池随后取连接超时（All pooled connections are in use），即断开的连接没有归还。修订后两库都收到原异常；单连接池里提交、回滚、再提交用的是同一个会话（连接正常归还），断开后下一个事务换新会话。
- 权限撤销和令牌失效以数据库为准，查询失败时拒绝授权。日志和在线推送尽力交付，进程崩溃时可能丢失。

## 8. 认证、缓存与验证码

- 令牌用 `Guid.NewGuid().ToString("N")`，正好是 32 位小写十六进制。表、Redis 键和租户语义按 Rust 第 9 节：按令牌值识别是全局的，刷新、登出只在令牌所属租户内进行，签发与撤销按同一顺序加行锁。认证用自定义的 `AuthenticationHandler` 查令牌，不用 JwtBearer。
- 密码用 BCrypt.Net-Next，强度与 Java 一致。验收项是双向互认：能校验 Java 写入的 `$2a$` 哈希，Java 也能校验 .NET 写入的哈希，目前没有实测。mock 登录只在开发配置里开启。
- Redis 键名、TTL 和租户后缀照 Java。一次性消费用 `GETDEL`。
- 验证码按家族做法：
  - 支持 `blockPuzzle`、`clickWord`、`pictureWord` 三种模式，默认 `blockPuzzle`，一次部署配置一种。键格式与 Java 一致。
  - 服务端逻辑在 `Framework/Captcha` 自实现：挑战生成、距离或坐标判定、过期、一二级票据的原子消费和登录时的二次校验。AJ-Captcha 官方仓没有 .NET 实现；Java 基线与 AJ-Captcha 示例（含官方 Go 示例）只用来对照接口、图片格式和前端行为，`pictureWord` 按 Java 的 `PictureWordCaptchaServiceImpl`。不用 Lazy.Captcha 一类的字符验证码。
  - 第三方依赖只用于通用的图像合成和字体渲染，用 SkiaSharp，Linux 部署带对应的原生资源包。字体随包内嵌并附许可。
  - 验收覆盖三种模式的获取、校验、登录二次校验，以及失败、过期和重复提交，连接真实 Redis，并与 Vue3 的三种组件联调。

## 9. 调度、推送、文件与日志

- **调度**：任务生命周期、本地模式、执行约束（含手动触发）与集群模式按 Go 第 9 节「调度」「两种模式共用的执行约束」「集群模式」三条。.NET 用 Quartz.NET 计算触发时间并做本地调度：Cron 语法（6 到 7 个字段、`?`、`L`、`W`、`#`、1 到 7 的星期编号）与 Java 同源，仍要用 Java 生成的样本对照下一次触发时间。用内存存储（RAMJobStore），不用 ADO JobStore，不读写 `qrtz_*`。处理器在 Quartz.NET 的线程池里执行，不占用时钟和续租。
  - misfire 指令 DoNothing 只处理进程运行期间错过的触发（线程池占满、暂停后恢复等）。重启后不补历史触发，靠的是启动时从 `infra_job` 重建内存调度、从当前时间算下一次触发，与 DoNothing 无关。
  - 集群模式不用 Quartz.NET 自带的 ADO 集群，认领和执行日志走家族协议。
  - 现状（2026-12-14）：Cron 方案未定（第 12 节），任务定义、调度、执行器与执行日志的写入都还没有实现，`/infra/job/*` 没有路由。执行日志的只读查询先行实现（`Module.Infra/Job`）：`/admin-api/infra/job-log/get`、`/page` 照 Java JobLogController，权限都是 `infra:job:query`，page 带校验；条件照 JobLogMapper#selectPage（job_id、status 相等，handler_name 按 `hasText` 模糊，begin_time 不早于、end_time 不晚于，结束时间为 null 的日志不满足 endTime 条件，按 id 倒序）；beginTime、endTime 是 `@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss") LocalDateTime`，用 `[DateTimeFormat]` 标注后由 `QueryObjectBinder` 先按格式、失败回退 ISO 转换，文案的目标类型带注解（单测 `QueryDateProbeTests.AnnotatedLocalDateTimeScalarMatchesJava`，与 Go 同一份 Spring 实跑探针）。注解文字照 Spring `TypeDescriptor#toString` 按字段上的声明顺序列出：JobLogPageReqVO 的这两个字段先 `@DateTimeFormat` 后 `@Schema`，失败文案为 `[@org.springframework.format.annotation.DateTimeFormat @io.swagger.v3.oas.annotations.media.Schema java.time.LocalDateTime]`（`[DateTimeFormat(Schema = JavaSchemaPosition.AfterFormat)]`；不带 `Schema` 的只列 `@DateTimeFormat`，`BeforeFormat` 为 `@Schema` 在前；单测 `AnnotationTextFollowsJavaFieldOrder` 覆盖三种位置、正常值与错误值，c9279e7 之前漏了 `@Schema`）；`infra_job_log` 是 `@TenantIgnore`，不按租户过滤。`/export-excel`（`infra:job:export`）等 Excel 方案定了再补，现在没有路由。集成测试 `JobLogHttpTests` 与 E2E `test_infra_job_log.py` 在两种库上按执行器的写法直接写入日志后经 HTTP 读取：详情字段顺序与 null、筛选与排序、时间条件的两种写法与绑定错误（E2E 另按 Go 同一组空白与格式写法）、无权限 403、另一租户有权限的用户读到同一条日志。E2E `JobLogJavaContractTest` 另用固定 Java 9be291b8 契约的同一份种子（`project_duibiao/server-family/test/多语言/Java-9be291b8-任务日志HTTP契约与PHP对照.md`：运行中、成功、失败三条，编号 47000001～47000003）写库，4 个 get 与 17 个 page 的响应与 Java 真实 Tomcat 的完整响应（`e2e/dotnet/fixtures/job_log_java_9be291b8.json`，与 PHP 对照的同一份）逐个比较 code、msg 与 data 的 JSON 文本（字段顺序、整数、null 都一致，服务时区 Asia/Shanghai）。`JobLogJavaErrorsTest` 另比较同一 Java 的 7 个错误与空结果响应（`e2e/dotnet/fixtures/job_log_java_9be291b8_errors.json`：get 的 id=abc、pageNo=0、pageSize=0、无效 beginTime、小数秒、status 为文本、无匹配的 handlerName）。库里的日志只能来自其它实现（Java 或其它语言）的执行器或手工写入，本服务自己不会产生日志：执行器、调度联动写入与运行时都没有实现。
- **推送**：Java 的 `/infra/ws` 是原生 WebSocket 加 JSON 消息，用 ASP.NET Core 的 WebSocket 中间件，不用 SignalR（它有自己的协议，Vue3 接不上）；SSE 连接路径 `/infra/sse/connect`，直接写响应流。公告推送按 Java 的 `transport` 参数选择，两套连接分别验收。依赖里不放 MQ 的 SDK，只有进程内发送（`sender-type=local`）。
  - 现状：照 Java 与 Go 第 9 节分成 `Framework/Push/WebSocket`（握手校验顺序、会话登记与 clientId 顶替、消息分发、`WebSocketMessageSender`）与 `Framework/Push/Sse`（`SseOptions`、帧编码、连接登记、发送、`SseEndpointHandler` 与心跳服务），由 `PushExtensions.AddYudaoPush` 注册；Infra 的 `WebSocket/WebSocketController`（`/infra/ws`，任意方法进入握手处理）、`DemoWebSocketMessageListener`、`Sse/SseConnectController`（`/infra/sse/connect`、`/close`，`[SseEnabledOnly]`，SSE 关闭时由 MVC 约定移除）、`Sse/SseController`（`/admin-api/infra/sse/get-config`、`send-demo`），对 System 的发送入口是 `Api/PushSenderApis.cs` 的 `IWebSocketSenderApi`、`ISseSenderApi`；公告在 `Module.System/Notice`。这两条路径不在 `/admin-api` 下，`[NonApiEndpoint]` 让安全守卫跳过租户校验（Java `TenantSecurityWebFilter` 只管 API 前缀）、照常要求登录（`/infra/ws` 按路径放行，握手里没有登录用户时 200 空响应）。
  - 原计划的「定期复核凭据、登出或禁用后断开、有界队列」没有做：与 Java、Go 一样，WebSocket 只在握手时认证，SSE 只在心跳时按连接时令牌的过期时间发 `TOKEN_INVALID`；同一连接的写出串行、单次写出带超时（WebSocket 5 秒后断开，SSE 等锁或写出超过发送超时记一次失败），不排队。要补时另立一项。
  - SSE 配置照 Go：`YUDAO_SSE_ENABLE`（默认 false）、`YUDAO_SSE_HEARTBEAT_INTERVAL`（25s）、`YUDAO_SSE_EMITTER_TIMEOUT`（30m）、`YUDAO_SSE_RETRY_INTERVAL`（5s）、`YUDAO_SSE_SEND_TIMEOUT`（3s）、`YUDAO_SSE_MAX_SEND_FAILURES`（3）；时长写毫秒整数或 `25s`、`500ms`、`1m30s`，不认 Spring 的 `PT25S`、`1d`，小于 1 毫秒或失败次数小于 1 时启动失败。WebSocket 没有开关（`yudao.websocket.enable` 基线为 true）。
- **文件**：`IFileClient` 接口，`storage` 取值和带 `@class` 的配置 JSON 照 Java。P0 先做 DB 和 LOCAL，上传设大小上限。外置存储的一致性照 Rust 第 7 节：先写对象再登记，登记失败补偿删除，删除幂等。
  - 现状（`Module.Infra/File`）：文件配置与文件的管理端接口、上传、前端直传登记、下载、测试上传。DB（`infra_file_content`，读取取同配置同路径 `id` 最大的一行）与 LOCAL（`basePath` 下的普通文件，先写同目录临时文件 `.upload.{随机}.tmp` 再改名替换；路径规整后必须在 `basePath` 之内；目标文件本身是符号链接或链接链、最终指向 `basePath` 之外的按系统异常，这是 Java 之上的加固，只按词法比较，不解析链接目标路径中间的目录链接，也不防检查与打开之间换链接，`basePath` 内不应有不受信的符号链接，见第 13 节）已实现。FTP、SFTP、S3 只有配置管理（`@class` 与字段校验照 Java），文件读写、测试上传、预签名一律按系统异常，客户端库未选（第 12 节）。配置 JSON 照 hutool `toBean` 的转换（数字转字符串按 `BigDecimal#toString`、`Integer` 字段认十六进制与小数截断、`Boolean` 字段认 hutool 的真值表）与 Jackson 输出（`@class` 在前，null 字段照写），`FileClientConfigs` 的规则由 `tests/Yudao.UnitTests/File/FileProbeTests.cs` 与 Go 同一份 Java 探针（452 条，`File/testdata/java_probe.jsonl`）逐条核对。
  - 类型识别在 `File/FileType`：移植 tika-core 3.3.1 的 `MimeTypes` 检测路径（与 Go `file/filetype` 同一路线），内嵌同一份 `tika-mimetypes.xml`（Apache-2.0，见同目录 `NOTICE`）；`tests/Yudao.UnitTests/FileType` 用 Go 的同一批 Java 探针用例表逐条核对（内容识别 2210 条、magic 样本 4235 条、文件名 444 条、扩展名 112 条、XML 根元素 100 条，模型转储的 SHA-256 一致），畸形 XML 的已知近似与 Go 第 13 节相同，没有重跑模糊测试。上传白名单、图片与 `.bin` 的扩展名一致性、补扩展名、路径与文件名校验、`removeUrlQuery`、下载的 `writeAttachment` 响应头照 Java `FileServiceImpl`、`FileTypeUtils`、`HttpUtils`；`FileProbeTests` 与 Go 的 452 条工具函数用例、22243 条「语料 × 文件名」上传与下载用例逐条一致。
  - 下载 `/admin-api/infra/file/{configId}/get/**` 免登录、忽略租户、按路径放行（`[PathPermitAll]`，任意方法都放行，非 GET、HEAD 随后 405）：路径取原始请求 URI 里第一个 `/get/` 之后的部分（去掉查询串），按 `HttpUtils#decodeUrlPath` 解码；文件不存在返回 HTTP 404、空响应体；流式输出，不设 `Content-Length`，不支持 Range；写出途中客户端断开或读取失败时记安全摘要并中止连接。测试上传的图片 `File/erweima.jpg` 取自 Java 资源（MIT，`LICENSE-erweima.txt`），作为嵌入资源进程序集。
  - multipart：ASP.NET Core 解析，每个部分 16 MiB（`FormOptions.MultipartBodyLengthLimit`）、整个请求 32 MiB（Kestrel），超限按 400「上传文件过大，请调整后重试」（`ExceptionMiddleware.IsUploadTooLarge`）。同名的多个 `file` 部分取第一个，多个 `directory` 值逗号连接（Spring `@RequestParam String`）。
  - HEAD：GET 动作同时接受 HEAD（`Web/HeadForGetConvention.cs`），同一处理器、同样的权限码与租户规则。`[PermitAll]` 不覆盖 HEAD（Java `getPermitAllUrlsFromAnnotations` 按映射登记的方法放行，GET 映射不含 HEAD），免登录的 GET 接口收到匿名 HEAD 返回未登录；`[PathPermitAll]`（Java 模块 `AuthorizeRequestsCustomizer` 按路径放行）不限方法。与 Go 第 4 节「HEAD」相同。
- **Excel 与外置存储客户端**：候选是 MiniExcel 或 ClosedXML、AWSSDK.S3 或 Minio、FluentFTP、SSH.NET，都没有选。2026-12-14 Excel 选型探针（MiniExcel 2.0.1、ClosedXML 0.105.1，夹具为 `project_duibiao/server-family/test/excel` 的 Java 原版用户导入模板、空值样例与预期 JSON）：两库的读取与模板写出回读都与预期一致；损坏的工作表两库都不静默跳过，ClosedXML 打开时整体失败、MiniExcel 只在读到该表时失败；两库都没有解压上限，要在交给库之前按 zip 中央目录预检；100 万行读取 MiniExcel 流式约 91 MB 常驻内存、ClosedXML 约 1.33 GB；表头加粗灰底只有 ClosedXML 验证过。证据在本地 `output/dotnet/excel-probe/`（不入库），等用户选定。2026-12-15 外置存储选型探针（本机替身：MinIO RELEASE.2024-11-07 path-style、vsftpd、OpenSSH 8.4 的 SFTP 容器，SFTP 镜像为 amd64 模拟运行；证据在本地 `output/dotnet/storage-probe/REPORT.md`，不入库）：AWSSDK.S3 4.1.4.4 与 Minio 7.0.0 的上传、读回、删除（重复删除不报错）、预签名 PUT 与 GET（24 小时，HttpClient 实际读写）、取消与超时都通过，AWSSDK 的错误码可区分 NoSuchKey、NoSuchBucket、SignatureDoesNotMatch、InvalidAccessKeyId，Minio 的两种凭据错误是同一异常类型；FluentFTP 55.1.0 被动模式上传（自动建多级目录）、读回、删除通过，PASV 回内网地址时改连控制连接地址，重复删除报 550；SSH.NET 2026.0.1 密码认证、不校验主机指纹、上传、读回、删除通过，不能递归建目录，重复删除报路径不存在。登记失败补偿只用「写成功后删除、再确认不存在」与「另一笔已登记则保留」两种库原语模拟，没有接数据库与进程内计数。探针推荐 AWSSDK.S3、FluentFTP、SSH.NET；没有连真实云厂商，没测虚拟主机风格、HTTPS、FTP 主动模式与 FTPS、SFTP 密钥认证、大文件与断网。只保存配置不算读写通过，FTP、SFTP、S3 的读写在 .NET 里仍未实现，库与 AWSSDK 4.x 默认校验和是否改为按需（对应 Java 关闭 chunked）等用户选定。是否进 P1、何时做，在 P1 开工前按 Rust 当时已验收的范围决定（用户已确认的做法），不是 P0、P1 的开工前提。导入时任何一张工作表损坏都整体失败，解压有大小上限。
- **操作日志与 API 日志**：操作日志由 Service 用普通方法生成（`Framework/OperateLog` 的记录与差异），最外层在提交成功后同步写入，不用特性加过滤器（Action 级过滤器表达不了内层方法的日志）。API 访问日志用中间件，不改写原请求体，敏感字段按 Java `ApiAccessLogFilter#SANITIZE_KEYS` 递归脱敏，应用日志只记路径，不带查询串。实现：`Framework/ApiLog`（记录、有界队列分发器、按 Jackson 规则的请求体脱敏、Java HashMap 顺序的参数表、入队前截断）与 `Web/ApiLogMiddleware.cs`（CORS 之后、异常处理之前；缓存 JSON 请求体，`/admin-api`、`/app-api` 请求结束后写访问日志）。安全守卫过了租户校验即视为进入 DispatcherServlet（`ApiLogState.EnterDispatcher`），之后经统一响应写出的 CommonResult 才记结果码；之前登录、租户错误按过滤器直接写出，结果码记 0 与空串、没有处理器信息。路由的模块、操作名与 `@ApiAccessLog` 配置来自 `ApiLog/JavaApiRoutes.g.cs`，由 `python3 dotnet/scripts/gen-apilog-routes.py <Java 根目录>` 从 Java 控制器生成（同 Go `gen_routes.go`），Java 基线变化时重新生成，不手改。系统异常由 `ExceptionMiddleware` 写错误日志（租户取当时的租户，切换租户后是访问的租户；访问日志记用户自己的租户）。写入方 `IApiLogWriter` 由 Infra 的 `Logger/ApiLogService.cs` 实现。
- **地区与 IP**：数据文件用 Java 同版本的 `area.csv` 和 IPv4 v2 `ip2region.xdb`，原样内嵌进 `Yudao.Framework`（`Framework/Ip`，来源见同目录 `NOTICE`）。没有用官方 C# binding，照 Go 自己移植 ip2region 2.7.0 `Searcher` 的 `checkIP` 与二分查找；`Integer#parseInt` 的十进制数字按 JDK 17 的 37 段 BMP 数字表，不用 .NET 自带的 Unicode 数据（版本比 JDK 17 新）。`tests/Yudao.UnitTests/Ip` 与 Go 同一份 Java 实跑结果（196 条）逐条一致。管理端 `/admin-api/system/area/tree`、`get-by-ip` 在 `Module.System/Ip`（只要求登录），IP 不合法时按系统异常；用户 App 的地区树与 Go 一样首版不登记。部门子树每次查库。
- **数据源配置**：照 Go `infra/db`。编号 0 是本服务的主库，由 `YUDAO_DATABASE_URL` 转成 `jdbc:mysql://主机:端口/库名`，只保留 `charset`、`timezone` 等白名单参数，不展示密码；保存的配置只用于展示与代码生成选择，本服务不切换数据源。密码按 Java `EncryptTypeHandler`（hutool AES/ECB/PKCS5Padding，写入标准 Base64，读取先认十六进制再按 hutool 宽松 Base64）加密，密钥 `YUDAO_ENCRYPTOR_PASSWORD`（默认同 Java，16、24、32 字节，启动时检查），`tests/Yudao.UnitTests/DataSource` 与 Go 同一组 hutool 实跑用例一致。连接校验（`DataSource/JdbcConnections`）只认 `jdbc:mysql://`（MySqlConnector）与 `jdbc:postgresql://`（Npgsql，为此新增的依赖），地址写法、`sslMode`/`useSSL` 与 `sslmode`/`ssl` 的换算、多主机依次尝试与 5 秒总超时同 Go；其它驱动的地址、连不上、认证失败一律「数据源配置不正确」。
- **代码生成**（P2）：用 Scriban，备选是 Razor 或 C# 原始字符串。先迁一套前端模板和 C# 后端模板，生成物通过编译后再开放。
  - 已实现（`Module.Infra/Codegen`，规则照 Go `internal/infra/codegen`）：11 个 `/admin-api/infra/codegen/*` 接口与权限同 Java。表结构经数据源配置读取，编号 0 用本服务主库的连接，其它数据源每次新建连接（`DataSource/JdbcConnections.OpenAsync`，MySQL 读 `information_schema`，PostgreSQL 读 `pg_catalog`），排除表、类型推导、`CodegenBuilder` 默认值同 Go。`infra_codegen_table`、`infra_codegen_column` 为 `@TenantIgnore`，用 `QueryableNoTenant`、`UpdateableNoTenant`。
  - 模板（`Codegen/Templates/*.tpl`，嵌入资源）统一用 `<% %>` 分隔，加载时转成 Scriban：文字放进 `{%{ }%}` 原样块（紧挨块边界的 `-`、`~` 改成字符串表达式，否则被当作空白控制符），`<%x%>` 换成 `{{x}}`；只含控制语句的行（`if`、`else`、`end`、`for`、赋值、`#` 注释等）去掉行首尾空白与换行，模拟 Velocity 的指令行。渲染开 `StrictVariables`，成员名不改写（`MemberRenamer = m => m.Name`）。`sql.tpl`、`vue3-*.tpl` 由 Go 模板转换，与 Java 9be291b8 的 `codegen/sql/sql.vm`、`codegen/vue3/**` 连同 `prettyCode` 逐字节一致（单测 `Codegen/CodegenTests` 的 56 组夹具对照 Java 实跑 SHA-256，与 Go 同一份 testdata）。
  - 生成的 C# 文件：`dotnet/src/Yudao.Module.{模块}/{业务}/{类名}DO.cs`、`Dtos.cs`、`Service.cs`、`Controller.cs`、`ErrorCodes.cs`，对应 Java 的 DO、VO、Mapper 与 Service、Controller、错误码，用本仓库的 `TenantQueries`、`PageQueries`、`RequestParam`、`PreAuthorize`，按租户读写，删除写删除人；错误码编号留 TODO，服务注册与 RequiredColumns 由使用者按注释接入。文件顺序：C# 五个文件、`sql/sql.sql`、`index.vue`、表单、API。`scripts/codegen-check.sh` 把 56 组夹具生成的全部 C# 放进只引用 Yudao.Framework 的独立项目，按本仓库的分析器与格式规则构建、格式检查（命名空间加 `.Cnn` 后缀）。
  - 下载按预览的同一组文件打 ZIP（DEFLATE，不含目录项），文件名 `codegen.zip`，经 `FileAttachments.WriteAsync` 写出。
- **社交登录**（P2，`Module.System/Social`，规则照 Go `internal/system/social` 与 Go 第 9 节「社交登录」）：
  - 社交客户端照 `SocialClientController`：按租户；同租户、平台、用户类型唯一（库里多行时取编号最小的一行）；企业微信要 agentId、支付宝小程序要 publicKey；与 Java 一样返回密钥。小程序订阅消息（`send-subscribe-message`）不在首版。
  - 授权：`/admin-api/system/auth/social-auth-redirect`（免登录）只用本租户管理员类型、已启用的社交客户端，state 为 `Guid.ToString("N")`，存 Redis `social_auth_state:{state}` 24 小时，值为「租户:用户类型:平台:社交客户端编号」；`social-login`（免登录）比较一致才原子删除 state（Lua），向平台换码取用户并保存社交用户（按 type + openid 取编号最小的一行更新，否则插入），已绑定时签发令牌并记 101 登录日志，未绑定报 1_002_000_005，同时写 10 分钟的接续记录（`social_auth_continuation:{租户}:{用户类型}:{平台}:{sha256(code\nstate)}`，值为社交用户编号与客户端凭据指纹）。
  - 绑定：账号密码登录带社交参数时，密码与状态通过后先 `GETDEL` 同一 code、state 的接续记录（凭据指纹不一致报授权失败），没有时再向平台换码；个人中心 `/system/social-user/bind` 只换码。平台请求在事务外，事务里锁定用户（本租户、未删除、未停用），删除该社交用户已有的绑定与该用户在同一平台的绑定后插入新绑定。`unbind` 照 Java 删本人在该平台的全部绑定；绑定、解绑、绑定列表按登录用户自己的租户（不随 visit-tenant-id 切换）。
  - 平台请求层 `Social/Provider`：移植 JustAuth 1.16.7 的授权地址（钉钉新版、企业微信扫码、微信开放平台、公众号、Gitee、QQ、微博）与钉钉新版、企业微信、公众号、小程序的换码取用户，不引入第三方 SDK，用 `HttpClient`（`SocketsHttpHandler`：不跟随重定向、不走代理，连接 10 秒、整体 30 秒，响应体上限 8 MiB）。错误、日志、凭据字段过滤与 Go 相同：平台错误只给本地文案与合法的平台错误码，网络错误日志只记固定分类，`raw_token_info`、`raw_user_info` 去掉凭据字段、键按字典序、超过 1024 个字符换成 `{"truncated":true}`。授权地址与 Go 同一份 JustAuth 实跑探针（`tests/Yudao.UnitTests/Social/testdata/authorize-probe.txt`）逐条一致，换码用内存 `HttpMessageHandler` 与本机回环端口的单测验证，没有连过真实平台。
  - 测试开关 `YUDAO_SOCIAL_API_BASE_OVERRIDE`（默认空）：平台请求改发到 `http://127.0.0.1:端口`（只接受这个形式，Host 头保留平台域名，启动时打一条 WARN）。E2E 的 `run.sh` 先启动本机替身 `e2e/dotnet/social_fake.py`（与 Go 同一份，只实现钉钉新版的换码与取用户，只绑 127.0.0.1 随机端口），再把地址传给服务并以 `E2E_SOCIAL_FAKE_URL` 传给用例。

- **短信**（P2，`Module.System/Sms`，规则照 Go `internal/system/sms` 与 Go 第 9 节「短信」）：
  - 管理端：渠道（`SmsChannelController`，删除前校验没有模板）、模板（校验渠道存在且开启、编码唯一、渠道侧模板，参数名按 `\{(.*?)}` 解析）、测试发送（`send-sms`）与发送日志；四个回调 `/admin-api/system/sms/callback/{aliyun,tencent,huawei,qiniu}` 免登录、忽略租户，请求体上限 2 MiB，华为云、七牛云照 `@RequestBody String` 空体报 400，表单 POST 的请求体按 Spring 先读参数表再重拼（`ServletParameters.FormPostBodyAsync`）。
  - 发送照 `SmsSendServiceImpl`：模板 → 渠道 → 手机号 → 参数；模板或渠道关闭只记 IGNORE 日志；否则写 INIT 日志后由 `SmsSendQueue`（托管服务，停机时等待进行中的发送）在请求之外建客户端并发送，单次 2 分钟；建不出客户端时只记应用日志、日志停在 INIT（同 Java，异常在 try 之外）。渠道与模板每次查库、每次新建客户端。
  - 渠道客户端 `SmsClients.cs`：阿里云（ACS3-HMAC-SHA256）、腾讯云（TC3-HMAC-SHA256）、华为云（SDK-HMAC-SHA256）、七牛云（Qiniu 签名）、钉钉调试机器人，不引入厂商 SDK，共用 `SmsTransport`（`SocketsHttpHandler`：连接 10 秒、整体 30 秒、不跟随重定向、按环境变量走代理，响应体上限 8 MiB）。请求与签名逐字节对照 Java 实测向量（与 Go 同一份）；Hutool JSON 的解析、输出与 getter 语义在 `HutoolJson.cs`，JDK 的 HashMap 顺序、字符串切分、数字与时间解析在 `SmsJava.cs`，`tests/Yudao.UnitTests/Sms` 与 Go 同一份 Java 探针（`testdata/javamap_probe.tsv`）逐条核对；渠道请求只经本机回环的假渠道服务验证，没有连过真实渠道。
  - 验证码照 `SmsCodeServiceImpl`、`SmsCodeRedisDAO`：发送间隔按手机号 + 场景，当日条数、IP 每日与每小时额度用 Redis Lua 原子占用（小时额度不足时归还当日额度），同一手机号的签发串行：10 秒的 Redis 锁 `sms_code_send_lock:{手机号}` 先挡住并发请求，「读最新记录 → 判断间隔与条数 → 写入」整段在持有同名数据库命名锁的读已提交事务里执行（`Framework/Db/DbNamedLock.InLockedTransactionAsync`，做法同 Go `db.WithNamedLock`）：MySQL 在一条不进连接池的独占连接上 `GET_LOCK(SHA1(CONCAT(DATABASE(), ':', 名称)), 0)`（锁名带库名，同一服务器上其它应用库的同名签发互不影响），取锁、读、写与提交都在这条连接上，提交或回滚成功后 `RELEASE_LOCK` 并关闭连接（显式释放后返回时同名锁已可再取；连接断开、回滚失败时锁随会话结束由服务器异步收回，测试按 `NamedLockProbe.WaitReleasedAsync` 等待，不在返回后立即断言）；PostgreSQL 在连接池事务里 `pg_try_advisory_xact_lock(hashtextextended(名称, 0))`，事务结束释放。锁跟随会话、不按时间过期，库端排队或慢查询超过 Redis 租期时后来者取不到它同样报发送过快；连接中途断开时未提交的写入由数据库回滚、锁同时收回，本次签发以数据库错误失败。取锁结果分三态：1 / true 取到，0 / false 锁忙（发送过快），GET_LOCK 返回 NULL（数据库出错）按系统异常，不报发送过快。Redis 解锁在写入之后，Redis 故障与命令超时（`RedisTimeoutException` 不是 `RedisException`，按 `Framework/Redis/RedisFailures` 判定）只记警告、照常发送，没删掉的锁由 TTL 收回（`tests/Yudao.IntegrationTests/SmsCodeIssueTests.cs`）；验证码绑定签发租户，错误次数 5 次。认证接口 `send-sms-code`、`sms-login`（登录日志 103）、`reset-password` 在 `Auth`。范围由 `YUDAO_SMS_CODE_BEGIN`、`YUDAO_SMS_CODE_END` 配置（默认 100000～999999，见第 13 节），其余参数固定为 Java 默认值。
  - Excel 导出不登记。

- **邮件**（P2，`Module.System/Mail`，规则照 Go `internal/system/mail` 与 Go 第 9 节「邮件」）：
  - 管理端照 Java 的 `MailAccountController`、`MailTemplateController`、`MailLogController`，路由与权限码同 Go；三张表忽略租户（`QueryableNoTenant`），账号密码明文存取（同 Java）。删除账号前校验没有模板，批量删除不校验存在；模板保存只校验编码唯一（不校验账号），参数名取标题的（可重复）再接内容里标题没有的。日志的 `toMail` 按 Hutool `StrUtil.isNotBlank`（`JavaText.IsBlank`）决定是否加条件，按 `db.FindInSet` 精确匹配。收件人列按 `StringListTypeHandler` 读取（与租户 `websites` 同一个 `TenantWebsites.Parse`）。
  - 发送照 `MailSendServiceImpl`：模板 → 账号 → 参数 → 收件人。当前管理员的邮箱（按请求租户经 `AdminUserService.GetUserAsync` 读取、不套数据权限）排在收件人最前，非法地址按 Hutool `Validator.isEmail`（`MailTemplateParams.IsEmail`，`[GeneratedRegex]` 非回溯）丢弃，收件、抄送、密送各自去重（`MailAddressSet`：按 `String#equals` 判重、保持首次出现的顺序，同 Java `LinkedHashSet`；列表加哈希集合，名单长度线性，单测 `AddValidIsLinearForLongLists`），没有收件人报 1_002_025_001，这些校验都在写日志之前。`toMails`、`ccMails`、`bccMails` 的 null 成员按 `[KeepNullMembers]` 保留后被当作非法地址丢弃（第 13 节开头的通用约定之外的例外）。模板开启写 INIT 日志后交给 `MailSendQueue`（托管服务）在请求之外发送，关闭只写 IGNORE；后台读不到账号时只记日志、日志停在 INIT。标题替换参数后按 Java 的替换链反转义实体；正文替换参数后经 `Jsoup.FormatHtml`。
  - SMTP（`MailSmtp.cs`、`MailMessages.cs`，按 Go `smtp.go`、`header.go` 记录的 Hutool 6.0.0-M22 + Angus Mail 2.0.5 实跑行为独立实现）：`TcpClient` + `SslStream`，不引入 SMTP 库（`System.Net.Mail.SmtpClient` 不支持隐式 TLS，也给不出分步时限与失败分类；MailKit 未引入）。`sslEnable` 为隐式 TLS，只开 `starttlsEnable` 时服务端声明才升级，TLS 1.2 起、校验证书链与主机名（系统信任库；测试经 `MailSmtpOptions.TrustedRoots` 追加根证书：系统信任库始终有效，链按系统信任库校验失败时才改用这些根重建，主机名不符在任何配置下都拒绝。单测 `TrustedRootDoesNotBypassHostName` 在隐式 TLS 与 STARTTLS 两种配置下对照：本机受信根签发、主机名匹配的证书正常认证；同一根签发、只含 `mail.example.com` 的证书在隐式 TLS 下报「SMTP 连接失败：服务器证书校验失败」、在 STARTTLS 下报「SMTP STARTTLS 失败：服务器证书校验失败」，都不发认证与 MAIL）。校验主机名同固定 Java：Angus Mail 2.0.5 `SocketFetcher#configureSSLSocket` 读 `mail.smtp.ssl.checkserveridentity` 时默认 true，按 LDAPS 规则校验，隐式 TLS 与 STARTTLS 都经它；Java 9be291b8 的 `MailSendServiceImpl#buildMailAccount` 只设发件人、认证、用户名密码、主机端口、`sslEnable`、`starttlsEnable` 与 `timeout`，Hutool 6.0.0-M22 `MailAccount#getSmtpProps` 新建属性表、只并入未设置的自定义属性，项目配置里也没有 `mail.smtp.*`，所以没有覆盖。信任库不同：Java 为 JDK 默认信任库。认证、账号回退、RCPT 顺序、折行宽度 76、每步按账号 `timeout`（0 时 60 秒）限时、整次 10 分钟上限、QUIT 最多等 5 秒、Message-ID 与 `send_exception` 的写法都同 Go。按步截止（截止时间在该步开始时定下，步内的底层读写只用剩下的时间，读到数据不重新计时）是两边共同的做法，步骤的划分不同，以各自源码为准：.NET 在每次 `Session.BeginStep` 开一步，即 TCP 连接、每次 TLS 握手（隐式 TLS 与 STARTTLS 升级）、问候、每一条命令（写出与它的整条应答，含多行续行；EHLO 失败后的 HELO、STARTTLS 后重发的 EHLO、AUTH LOGIN 的用户名与密码、DATA 命令各算一条）、正文（写出与结束应答）；Go `smtp.go` 在每次调用 net/smtp 前设一次连接 deadline，隐式 TLS 握手与问候共用一个，`Hello`（含 HELO 回退）、`StartTLS`（命令、握手与重发 EHLO）、`Auth`（认证的全部往返）、`Mail`、每个 `Rcpt` 各一个，`Data` 从 DATA 命令到正文写完、收到结束应答共用一个，TCP 连接用 `net.Dialer` 的 Timeout。所以多次往返的认证与 DATA 在 .NET 上每段各有完整的单步时限，在 Go 上共用一个。整次上限取 10 分钟与单步时限中较大的一个：管理端只收 0～65535 毫秒（同 Java `@Max(65535)`），所以经接口保存的账号总是 10 分钟；直接写进库的值超过 600000 毫秒时总时限随之放大，单独一步就能用满。库里的负数按 0 处理（60 秒）。时钟可替换（`MailSmtpOptions.Time`），单测用手动推进的时钟对本机 SMTP 证明这三点（`StepDeadlineDoesNotRestartOnRead`、`AccountTimeoutBoundsGreeting`、`OverallLimitWithMaximumAccountTimeout`），连同正常投递后发 QUIT、超时后不发 QUIT 直接关闭；推进时机按服务端停住的位置与客户端此时等待中的计时器选（`ManualTime.WaitForPendingTimerAsync`），不按计时器的创建序号，因为每次底层读写各建一个计时器，一条应答读几次取决于 TCP 分段（c9279e7 的 `StepDeadlineDoesNotRestartOnRead` 按序号 7 + i 选，隐含问候、EHLO 与 MAIL 各行都一次读完）。应答逐行读：单行不超过 4096 字节，一条应答（含多行续行）最多 100 行、累计 64 KiB（`MailSmtpOptions.MaxReplyLines`、`MaxReplyBytes`，单测用小限额），超出时不再读后续的行，按「服务器应答无法解析」失败并关闭连接；只有 EHLO 保留各行文字（解析扩展），其它命令与 QUIT 只留应答码。停止服务时 `MailSendQueue` 先封闭入队（之后的 `Run` 不派发，记警告，日志保持 INIT；释放后同样），再等后台发送，到主机停止时限后取消仍在进行的发送（关闭连接，日志保持 INIT），再最多等 1 秒。
  - `Jsoup*.cs` 由 Go `jsoup.go` 翻译（Jsoup 1.24.1，MIT），实体表来自 Go 标准库 `html`（BSD），邮箱正则取自 Hutool 5.8.48（木兰宽松许可证第 2 版），来源与许可全文在 `Mail/NOTICE`。单测 `tests/Yudao.UnitTests/Mail`：Jsoup 8743 条与 Hutool `isEmail` 5039 条 Java 实跑样本（与 Go 同一份 testdata）逐条一致，SMTP 对进程内假服务端覆盖认证机制、STARTTLS、隐式 TLS、证书校验、各阶段失败、超时、取消与 QUIT 收尾，以及多行应答在小限额下恰好到达上限通过、多 1 行或 1 字节失败，无休止续行（问候、EHLO、MAIL 短行与长行）按默认上限很快失败、QUIT 超限不影响结果，停止与释放后的派发不执行（`MultiLineReplyLimits`、`EndlessContinuationFailsFast`、`SendQueueClosedAfterStop`）。

## 10. 测试

- 单测和第 3 节的依赖检查放在单测项目里，不连数据库。校验、数据范围计算、序列化、验证码判定这些纯逻辑在这里测。
- 真库集成测试放在独立的集成测试项目里，HTTP 层用 `WebApplicationFactory`，连接专用的 MySQL 或 PostgreSQL 和 Redis。只读取显式提供的专用库连接配置，缺少时报错退出，不回退到其它库。只跑单测项目时不报告集成测试通过。数据库不用内存替身，不指向开发库或生产库。
- 覆盖要求同 Go 第 10 节：带租户的表至少一个两租户用例；数据范围覆盖五种取值；Controller 测试断言 HTTP 状态、`code` 和 `msg`，至少包含一个单字段校验失败和一个无权限；事务测试覆盖提交后才派发、回滚时没有成功日志和推送。
- PostgreSQL 与 Go 一样由 HTTP E2E 验收：`e2e/dotnet/run.sh --db postgresql` 新建专用 PostgreSQL 容器跑同一批用例，用例里按 MySQL 写的 SQL 由 `e2e_support.run_sql` 改写（规则同 `e2e/go`），只在记录的方言差异处（第 13 节「PostgreSQL 主库的差异」）按 `is_postgres()` 分支断言。真库集成测试项目的全部类也在两种库上跑同一批用例（`TESTDB_DB_KIND=postgresql scripts/integration-test.sh`），不按方言跳过：用例里按 MySQL 写的造数与核对 SQL 经 `ServerFixture.Sql`（`TestSql`，规则同 `e2e_support.postgres_sql`：`b'0'`/`b'1'`、`NOW()`、`IFNULL`、`GROUP_CONCAT`、`列 + 0`，不带 `id` 的 INSERT 按 Java `@KeySequence` 补 `nextval('表_seq')`）改写，`AdminSeed.InsertAsync` 在 PostgreSQL 上 `RETURNING id`；参数类型由用例给对（可空的 bigint、时间列按类型传参，PostgreSQL 不把 text 参数隐式转成 bigint、timestamp）；MySQL 专有的系统视图（`information_schema.PROCESSLIST`）在用例里按方言换成 `pg_stat_activity`。只在记录的方言契约处分支断言：请求带 `id` 的创建、库生成编号的 JSON 形式（`AdminSeed.AssertJavaLong` 按值判定数字或字符串）、驱动异常摘要。实际取到的编号写进运行目录的 `evidence.log`。汇报写明是否实跑；没有实跑记录不声明支持。
- E2E 按根规范第 6 节：共用的 HTTP 黑盒用例、断言和夹具在仓库根 `e2e/`（目前只有 `e2e/rust/`，共用部分尚未抽出），`e2e/dotnet/` 只放发布、启动、就绪检查和 .NET 专属的用例或夹具，有需要时才建。每轮独立起库。服务要能监听 `127.0.0.1` 的随机端口，并在日志里输出实际地址。
- 汇报按四层分开写：单测、真库集成、HTTP E2E、Vue3 浏览器，每层写明实际连接的数据库和配置。

## 11. 验收命令

在 `dotnet/` 下执行。SDK 装在本目录 `.dotnet/`（`scripts/install-sdk.sh` 按 `global.json` 安装），`scripts/dotnet.sh` 把 CLI 家目录与 NuGet 缓存放在本目录，不写用户全局配置：

```bash
scripts/install-sdk.sh                                    # 首次
scripts/dotnet.sh format Yudao.sln --verify-no-changes
scripts/dotnet.sh build Yudao.sln                          # 警告视为错误，含异步分析器
scripts/dotnet.sh test --project tests/Yudao.UnitTests     # 单测与依赖检查，不连库
scripts/codegen-check.sh                                   # 代码生成的 C# 编译与格式检查（先 build；产物在 artifacts/codegen-check/）
scripts/testdb-selftest.sh                                 # testdb.sh 导入后脚本的读取与核对（替身查询，不启动容器）
scripts/integration-test.sh                                # 真库集成：新建专用 MySQL、Redis 后运行 tests/Yudao.IntegrationTests
TESTDB_DB_KIND=postgresql scripts/integration-test.sh      # 同一批集成测试换专用 PostgreSQL 17 与 Redis 再跑（全部类）
../e2e/dotnet/run.sh                                       # HTTP E2E：发布服务、新建专用库、三个验证码实例
../e2e/dotnet/run.sh --db postgresql                       # 同一批 HTTP E2E，主库换成专用 PostgreSQL 17
```

- 测试运行器是 Microsoft.Testing.Platform（`global.json` 的 `test.runner`），所以 `dotnet test` 用 `--project` 指定项目。不在解决方案根直接跑 `dotnet test`，它会连带运行集成测试项目。
- 集成测试只读 `YUDAO_IT_DATABASE_URL`、`YUDAO_IT_REDIS_URL`，缺少时失败，不回落到其它库；`scripts/integration-test.sh` 用 `scripts/testdb.sh` 新建随机端口、随机凭据的容器并在结束时删除，日志在 `artifacts/integration/<时间>-<随机后缀>/`（每轮唯一，可用 `YUDAO_IT_RUN_DIR` 指定，相对路径按当前目录解析）。脚本把运行目录转成绝对路径、经 `YUDAO_IT_RUN_DIR` 传给测试进程（测试运行器会切换工作目录），`AdminSeed.Evidence` 写 `evidence.log`、`CodegenDateHttpTests` 预览不一致时写 `codegen-date/` 都在这里；结束时打印实际的运行目录与其中的证据文件，没有 `evidence.log` 时明说。重复使用同一个显式目录时，脚本在开跑前把目录里已有的条目（`prior-*` 除外）整体移进 `prior-<时间>-<随机后缀>/` 并打印，旧证据保留，结束时列出的 `evidence.log`、`codegen-date/`、`codegen-num/` 只来自本轮（修订前直接在原文件上追加，旧轮记录会混进本轮）。修订前脚本没有把默认运行目录传给测试进程，标准入口的各轮都不会生成 `evidence.log`（用例断言照常执行，2569773 的两库 86/86 不受影响），当时文中引用的编号来自手工指定 `YUDAO_IT_RUN_DIR` 的运行。直接运行 `dotnet test` 时不设这个变量就不记证据。集成测试类共用同一个库和种子账号，按程序集串行运行（`ServerFixture.cs` 的 `CollectionBehavior`）。
- `e2e/dotnet/run.sh --help` 列出选项；每轮另起本机社交平台替身，服务经 `YUDAO_SOCIAL_API_BASE_OVERRIDE` 访问它（第 9 节「社交登录」），`--server-env` 不能覆盖这个变量；`--server-env YUDAO_CAPTCHA_ENABLE=false` 时用例按关闭验证码断言。`test_infra_sse.py` 按服务是否开启 SSE 只跑对应的一组：默认跑关闭组，`--server-env YUDAO_SSE_ENABLE=true --server-env YUDAO_SSE_HEARTBEAT_INTERVAL=1s` 跑开启组与心跳用例；改动推送时两轮都跑。

## 12. 首版范围与待定事项

- P0：登录、刷新、登出、权限信息与菜单（第一条纵切，直接对着共用 E2E 的租户查询和登录两组），验证码（先关闭验证码打通登录，再接引擎），用户与个人资料、角色、菜单、授权、部门、岗位、字典、租户与套餐（创建租户在一个事务里），五种数据范围，参数配置，文件（DB、LOCAL），登录日志，用户与角色共 7 处操作日志。
- P1：API 访问与错误日志、通知公告与推送、站内信、Redis 监控、定时任务与执行日志、`/infra/ws` 与 `/infra/sse/connect` 长连接、`/infra/sse/close`。
- P2：地区与 IP、数据源配置、代码生成、邮件与短信、社交登录与 OAuth2 管理。
- P0 不含 S3、FTP、SFTP、Excel、邮件、短信、社交登录和 MQ 广播。外置存储与 Excel 在 P1 开工前按 Rust 当时已验收的范围决定是否纳入。
- 待定，实现到对应模块时再定，定了补进本文件：
  - 已定（2026-12-06）：测试用 xUnit v3 + Microsoft.Testing.Platform；依赖检查用 NetArchTest.Rules（`tests/Yudao.UnitTests/ArchitectureTests.cs`）；异步分析器 Microsoft.VisualStudio.Threading.Analyzers 默认规则集，加 `AnalysisLevel` latest-recommended，例外写在 `.editorconfig`；专用库连接变量 `YUDAO_IT_DATABASE_URL`、`YUDAO_IT_REDIS_URL`；服务配置与 Go、Rust 同名（`YUDAO_DATABASE_URL`、`YUDAO_REDIS_URL`、`YUDAO_SERVER_ADDR`、`YUDAO_TIME_ZONE`、`YUDAO_CAPTCHA_*`、`YUDAO_LOG_LEVEL`、`YUDAO_DATABASE_MAX_OPEN_CONNS`、`YUDAO_ACCESS_LOG_ENABLE`（默认 true，只管 API 访问日志，错误日志总是记录）、`YUDAO_SSE_*`（第 9 节）、`YUDAO_SMS_CODE_BEGIN`、`YUDAO_SMS_CODE_END`（第 9 节「短信」））。数据访问用 SqlSugarCoreNoDrive + MySqlConnector，不用 SqlSugarCore 自带的旧驱动。
  - 租户是否例外采用 ORM 全局过滤器（默认不用，见第 6 节），需要单独问用户。
  - Quartz.NET 是否最终采用，取决于与 Java 样本的对照。对照不通过时，换用哪种方案要问用户。2026-12-14 用 Go 的 9740 条 Quartz 2.5.2 实跑样本（`go/internal/framework/job/testdata/quartz_probe.tsv.gz`）对照：Quartz.NET 4.10.0 不一致 614 条（Java 非法而接受 275、Java 合法而拒绝 102、触发时间不同 237），3.22.14 不一致 228 条（按 `mismatch-3.22.14.tsv` 的唯一 ID 复算：触发时间不同 219、Java 合法而拒绝 4、随机字符表达式超过 2 秒不返回 5，这 5 条已计入 228，不是另外的 5 条）；去掉本机 tzdata 与 JDK 不同的 Africa/Casablanca 后仍分别有 523、137 条（137 = 时间不同 128 + 拒绝 4 + 挂起 5），`W`/`LW`、夏令时附近与范围写法都有差异。两个版本都不通过，任务（定义、调度、执行）与执行日志的写入在用户选定替代方案前不实现（建议同 Go：按 Apache-2.0 移植 Quartz 2.5.2 CronExpression，本地调度自己实现）；不依赖 Cron 的执行日志只读查询按用户安排先行实现（第 9 节「调度」的现状）。证据与探针源码在本地 `output/dotnet/quartz-cron-diff/`（不入库）。
  - 已定：邮件的 SMTP 客户端自己实现，不新增依赖（第 9 节「邮件」）。
  - 已定：IP 库自己读取（第 9 节「地区与 IP」）。
  - 已定：PostgreSQL 驱动用 Npgsql（数据源配置的连接校验，第 9 节「数据源配置」；2026-12-14 起也用于主库）。主库 URL 写成 `postgres://用户:密码@主机:端口/库名`（或 `postgresql://`），查询参数只认 `sslmode`（disable、allow、prefer、require、verify-ca、verify-full，默认 prefer）与 `application_name`，其它参数启动失败；`YUDAO_ENCRYPTOR_PASSWORD`（`mybatis-plus.encryptor.password`，默认同 Java）。
  - 已定：代码生成模板引擎 Scriban 7.6.1（第 9 节「代码生成」）。
  - Excel、S3、FTP、SFTP 的库；静态分析器的规则集；浏览器 E2E 工具。

## 13. 与 Java 的差异

登录纵切已有的差异（各条注明了覆盖的测试，没有注明的只按源码核对；登录时绑定社交账号见下面「社交登录的差异」）：

- JSON 请求体上限 32 MiB，超出返回 400「请求体过大，请调整后重试」（家族统一）；Java 没有同值的限制。
- 请求体的集合字段含 `null` 成员时按系统异常（500）拒绝，Java 会保存 `null` 成员。`List<Long>` 一类的成员是 `""` 时 Jackson 同样得到 `null` 成员，.NET 也按这条拒绝。例外是 Java 对 `null` 成员有确定结果、不会存进库的字段，DTO 把元素声明为 `long?` 保留 `null` 成员、由接口照 Java 处理：`assign-role-menu` 的 `menuIds` 按租户菜单过滤时去掉 `null`，`assign-user-role` 的 `roleIds` 含 `null` 时整体按系统异常且不写库（Java 插入 `role_id` 为 NULL 失败后回滚）。`assign-role-data-scope` 的 `dataScopeDeptIds` 含 `null` 仍按系统异常拒绝（Java 会把 `null` 存进 JSON 列），但先照 Java 校验角色：角色不存在报 1002002000、内置角色报 1002002003，之后才拒绝 `null` 成员，不写库（`ReviewRegressionHttpTests.RoleDataScopeValidatesRoleBeforeNullMembers` 覆盖）。邮件发送的 `toMails`、`ccMails`、`bccMails` 是 `List<String>`，Java 按 `Validator.isEmail` 过滤时丢弃 `null` 成员，DTO 用 `[KeepNullMembers]` 保留后照 Java 丢弃（`MailFormatTests.SendRequestKeepsNullMailMembers` 与 E2E 覆盖）。
- 请求体的 `LocalDateTime` 字段（如租户 `expireTime`）照 yudao `TimestampLocalDateTimeDeserializer`：空白为 `null`，`-?\d+` 按配置时区的毫秒时间戳，含 `T` 按 ISO_DATE_TIME（带偏移时换算到配置时区）。其余文本只认 Hutool `DateUtil.parse` 的常用格式子集（与 Go 相同）：`yyyy-MM-dd HH:mm:ss`、`yyyy-MM-dd HH:mm`、`yyyy-MM-dd`、`yyyy/MM/dd HH:mm:ss`、`yyyy/MM/dd`；Hutool 能解析的其它写法（如带毫秒、中文日期）这里按系统异常。ISO 年份只认 4 位、不认 `[区域]` 后缀；小数秒截到 100 纳秒；超出 .NET 年份 1～9999 的时间戳按系统异常（Java 能解析，写库时同样失败）。单测 `JavaJsonBodyDateTimeTests` 覆盖。
- 登录日志的用户名、IP 截到 50 个字符，User-Agent 截到 512 个字符，`system_users.login_ip` 同样按列宽截断；Java 超长时写库失败。

System 管理面的差异（由 `tests/Yudao.IntegrationTests` 与 `e2e/dotnet/test_system_admin.py`、`test_infra_config.py` 实跑覆盖，另注明的除外）：

- 管理侧按名称、编码查重（部门、岗位、字典、菜单、角色、参数配置，以及租户名称、套餐名称和用户的账号、手机、邮箱）取第一行；Java `selectOne` 遇到多行报系统异常。只有库里已存在重复数据时才不同：.NET 返回对应的「已存在」业务错误（或在第一行就是自己时放行），Java 返回 500。参数配置的 `get-value-by-key` 与登录时按账号查用户仍照 Java，多行按系统异常。
- 操作日志在事务提交后同步写入（失败只记应用日志，不影响业务结果）；Java 由 mzt-biz-log 在方法返回后异步写入。差异文案按 mzt-biz-log 默认模板与 Java 属性名字母序。Java 的 `updateRole` 没有事务，这里校验与更新在一个事务里。
- 角色菜单授权在 READ COMMITTED 事务里对租户行、套餐行加共享锁后再过滤与写入（与 Go 一致），Java 在事务外过滤。
- 不实现角色、菜单、权限、用户角色的缓存，每次查库，所以授权和数据范围修改立即生效；Java 依赖 `@CacheEvict`。
- Excel 导出接口（`export-excel`）与用户导入（`import`、`get-import-template`）未实现。
- 用户：吊销令牌时删除的访问令牌、刷新令牌、授权码补更新人（Java `deleteById(id)` 不补）；`@InDict` 每次查库，没有 Java 的 1 分钟本地缓存；个人资料修改不发 `AdminUserProfileUpdateMessage`（没有订阅方）。`update` 请求不带 `id` 时照 Java 的失败点给结果、但不执行那些注定失败的写入：`postIds` 非空（Java 插入 `user_id` 为 NULL 的岗位）、`nickname` 或 `avatar` 不为 null（Java 读取修改前用户时 NPE）按系统异常，否则不改库照常成功。`delete-list` 含 `null` 成员时在删除前按系统异常返回，不写库（Java 删除后在 `@CacheEvict` 键为 null 时失败并回滚，结果相同）。
- 租户与套餐：套餐改菜单（套餐行写锁）、租户修改（租户行写锁，原、新套餐行按编号升序共享锁）、创建租户（套餐行共享锁）都在事务里加锁，前两者用 READ COMMITTED（与 Go 一致）；Java 默认隔离级别且不加锁。套餐 `menuIds` 含 `null` 成员按系统异常拒绝（Java 会把 `null` 存进 JSON 列）。创建租户时角色、用户的「创建」操作日志在整个事务提交后写在新租户下，回滚时都不写。
- API 日志（`tests/Yudao.UnitTests/ApiLog/ApiLogTests.cs`、`tests/Yudao.IntegrationTests/ApiLogHttpTests.cs`、`e2e/dotnet/test_infra_apilog.py` 覆盖）：两种日志都在请求之外由有界队列（10000 条、8 个写入任务）异步写入，队列满时丢弃并记警告，Java 为无界队列（与 Go 一致）。参数配置创建与修改不记 `value`，社交与 OAuth2 客户端不记密钥等家族约定多删的键与 Go 第 13 节相同。错误日志的异常列按 .NET 填写：`exception_name` 为类型全名，`exception_message` 与根因为安全摘要（见下面「API 日志的家族防御取舍」，根因取 InnerException 链最后一个），`exception_stack_trace` 为不含消息的异常链与调用栈，截到 3000 个码元，类、文件、方法、行取异常栈第一帧（async 状态机与 lambda 换成外层类型与方法名，没有 PDB 时文件为空、行号 0）。`trace_id` 为空串（Java 没有接 SkyWalking 时同样为空）。超出列宽的列入队前处理（请求方控制的列截断，其余按 MySQL 结果换成有界值，与 Go 一致）。请求体脱敏按 .NET UTF-8 解码（非法字节换成 U+FFFD，与 Java 的替换规则在个别非法序列上可能不同）；`Double#toString` 取最短十进制，JDK 17 个别值（如 1e23）不同，与 Go 相同。导出 Excel 未实现。
- `@Email` 的域名正则把 Java 的占有量词改写成等价的原子组（.NET 不支持占有量词），单测 `JavaValidationAttributesTests` 覆盖。
- 用户的两处安全收紧（Java 同样的写法会越权改关联）：`update` 的目标用户在数据范围外时（带范围的 UPDATE 命中 0 行），不再改岗位关联、不写操作日志，接口照 Java 返回成功；`delete-list` 只对实际删除到的用户清理角色与岗位关联（令牌本来就只吊销删到的用户），范围外的用户不受影响（Java 对请求里的全部编号清理角色与岗位）。`UserHttpTests.DataScopeTenantsAndAccountCount` 覆盖。
- 异常处理补 Java `GlobalExceptionHandler` 的两处兜底：`ServiceException` 的码为成功码 0 时按 500「系统异常」返回；外层异常的直接原因是 `ServiceException` 时按该业务错误返回，不记错误日志。单测 `ExceptionMiddlewareTests` 覆盖。
- API 日志分发器（单测 `ApiLogDispatcherTests` 覆盖）：队列满时的丢弃告警每 10 秒最多一条，带上这段时间丢弃的条数；停止后提交的日志直接丢弃，不算队列满、不告警。错误日志的 `exception_message` 与根因各按 64 KB 保留，队列满载时最坏占用较大内存，这是已知取舍。
- API 日志的家族防御取舍（只会比 Java 少记敏感内容、多保留审计记录；`ApiLogDefenseTests`、`ApiLogHttpTests`、`e2e/dotnet/test_infra_apilog.py` 用合成值覆盖）：
  - 异常安全摘要：错误日志的 `exception_message`、`exception_root_cause_message` 只记异常类型简称，MySQL 驱动异常另记错误号、错误名与 SQLSTATE（如 `MySqlException: MySQL 1406 DataTooLong SQLSTATE 22001`）；`exception_stack_trace` 记由外到内每层的类型全名与调用栈，不含消息原文；异常类、文件、方法、行照旧。Java 记消息原文（hutool `getMessage`、`getRootCauseMessage`），消息里可能带请求值、SQL 参数或驱动回显的数据（如 `Duplicate entry '…'`）。应用日志（异常中间件、API 日志与操作日志的写入失败、日志组装失败、访问令牌的 Redis 缓存与复核失败）记同一份安全文本，不记异常对象：StackExchange.Redis 默认在超时等消息里带命令的键，即 `oauth2_access_token:{令牌}`。`ErrorLogTextHasNoSqlParameterValues` 以超长 `remark` 的写库失败实跑核对，单测 `OperateLogDispatcherTests` 用合成值核对操作日志。已知边界：响应已经开始写出之后再抛出的异常不经异常中间件，由 ASP.NET Core Hosting 按 Error 级别记完整异常对象。会走到这里的主要是流式输出，也包括写错误响应本身失败（多为客户端已断开）；文件下载在写出途中出错时自己记安全文本并中止连接，不抛给 Hosting（第 9 节）。
  - 敏感键归一：参数表与 JSON 体（任意层）的键按 `[`、`]`、`.` 拆段，每段去掉 `_`、`-`、空白后不分大小写比较，任何一段命中默认键或处理器的 `sanitizeKeys` 就删除（覆盖 `Password`、`password[]`、`user.password`、`refresh-token`、`ACCESS_TOKEN` 等别名）；Java 按原名区分大小写比较。
  - 请求方控制的列（`request_method`、`request_url`、`user_ip`、`user_agent`）超出列宽时截断，保住这条审计记录；Java 与 Go 整行写库失败，请求方可借超长 `X-Forwarded-For` 规避留痕。异常类型、位置、消息列仍按 Go 的写库结果处理。
  - 下游抛出未处理异常（响应已开始或客户端断开）时照 Java `ApiAccessLogFilter` 的 `catch` 写访问日志（结果码 500，结果信息取根因的安全摘要）再抛出原异常；采集参数表失败时按空参数表记录、不影响请求。
- 请求参数（`@RequestParam`、查询对象、`ServletParameters`）与 API 日志的参数表用同一视图：查询串在前，再接表单体；表单体在 POST 与 PUT、PATCH、DELETE 的 `application/x-www-form-urlencoded`（Spring Boot 默认开启的 `FormContentFilter`）以及任意方法的 multipart 时读取，与 Java 一致。JSON 体不算请求参数。`ReviewRegressionHttpTests.FormBodyParamsOnPutAndDelete`、E2E `test_update_status_reads_put_form` 与单测 `FormBodyTests`（各方法与内容类型的真值表、PATCH）覆盖。表单体超出 ASP.NET Core 默认上限（1024 个键、键长 2048、单值 4 MiB）时读取失败：ASP.NET 表单值提供器报错，按 400「请求参数不正确:Failed to read the request form. …」返回（带框架原文，Java 不会出现这条），访问日志的参数表只记查询串（`ApiLogHttpTests.FormOverLimitAndIllegalPercentEncoding`）。Java 一侧按方法不同：PUT、PATCH、DELETE 由 Spring `FormContentFilter` 解析，没有键数上限；POST 由 Tomcat 解析，受 Connector `maxParameterCount` 限制（默认值随 Tomcat 小版本变化，未核实）。非法的百分号编码 .NET 原样保留（同一用例），Java `URLDecoder` 会抛异常，Java 侧的响应没有实跑对照。
- 套餐删除（单个与批量）在 READ COMMITTED 事务里先对套餐行加写锁（批量按编号升序），再查是否有租户在用、只删锁住的行；建租户、改租户对套餐行加共享锁，所以并发建租户或换套餐不会留下指向已删除套餐的租户。Java 不加锁（同源竞态）。等锁时请求占着一个连接，最长到 MySQL `innodb_lock_wait_timeout`（默认 50 秒）后按系统异常返回，只有管理员能触发。`ReviewRegressionHttpTests.PackageDeleteWaitsForInFlightTenantAndRechecksUsage`、`PackageDeleteListWaitsForInFlightTenantAndRejectsWholeBatch` 与单连接池用例覆盖。
- 错误日志处理状态把「未处理」放进 UPDATE 条件，并发处理同一条时只有一个成功、另一个报「API 错误日志已处理」；Java 先查后写（同源竞态）。`ReviewRegressionHttpTests.ErrorLogProcessStatusUpdateIsConditional` 用行锁构造先查后写的交错核对。这条的每次匹配都会改值，不受行数语义影响；用户 `update` 的范围外判断依赖 UPDATE 返回匹配行数而不是变化行数（同一秒内重复提交相同值时变化行数为 0），连接串显式写 `UseAffectedRows=false` 钉死 MySqlConnector 的默认值（同 Connector/J 默认，单测 `DbFactoryTests` 只核对连接串，行数语义由 E2E 的重复禁用用例间接覆盖）。
- 业务写入链（Service 与 Repository 的写操作，含文件上传、测试上传与删除）不接收请求取消信号；`RequestAborted` 只用在读取类的步骤（读请求体与表单、认证、权限与租户校验、验证码与租户公开查询、写响应、文件下载）。客户端断开后，已进入 Service 的写操作照常提交，提交后的清缓存与操作日志照常执行，按 Tomcat 默认行为（不因客户端断开中断处理）判断，没有对 Java 实跑。API 日志分发器停止时不补报限频窗口里压掉的丢弃条数。
- 库里 JSON 集合列（套餐 `menu_ids`、角色 `data_scope_dept_ids`、用户 `post_ids`）的历史 null 成员：响应照 Java HashSet 输出 `null`（排在 0 号桶）；授权、数据权限、岗位查询用去掉 null 的投影。套餐改菜单时旧值含 null 与新值不相等，照 Java 重新同步各租户角色。`ReviewRegressionHttpTests.HistoricalNullMembersAreKeptInResponses` 覆盖。

Infra 文件（DB、LOCAL）的差异（`tests/Yudao.IntegrationTests/FileHttpTests.cs`、`e2e/dotnet/test_infra_file.py` 实跑覆盖，另注明的除外），与 Go 第 13 节「P1-B 文件」一致的取舍：

- 主配置切换、配置单删与批删在 READ COMMITTED 事务里对全部有效配置行加写锁后再判断与写入，所以并发切换后只有一个主配置，删除不会删掉刚被设为主配置的行；Java 不加锁。批删先校验全部编号（含主配置保护）再删，任一不通过整批不删；不存在的编号忽略。
- DB 存储器的内容行与文件记录在同一事务里写入、删除，登记失败不留内容行（Java 分两次提交）。LOCAL 的磁盘内容与记录跨资源，没有原子性：上传先落盘再登记，删除在事务提交前删磁盘文件，提交失败时磁盘文件已删而记录保留。批删先校验全部文件的路径与配置再删。
- 不实现 Java 的文件客户端缓存，每次查库建客户端：改配置、换主配置、删除配置后立即生效（删除配置后该配置下文件的下载、删除即为系统异常）；Java 在缓存刷新前沿用旧客户端，本进程用过的配置删除后仍能下载。
- 主配置不是恰好一行（0 行或多行）时上传、预签名按系统异常（Java `selectOne` 多行时同样报错，0 行时 NPE）。
- 删除文件配置、文件记录写 `updater`、`update_time`（MyBatis-Plus `deleteById` 的填充）；DB 内容行按 `delete(Wrapper)` 只写 `deleted`。Go 的配置与文件删除不写 `updater`，这里照 Java。
- multipart 由 ASP.NET Core 解析，没有移植 Go 第 4 节对 Tomcat、Spring `ContentDisposition` 的逐项模拟：`filename=""` 的部分按普通字段处理（取不到上传文件，报「文件附件不能为空」，E2E `test_empty_filename_is_not_a_file`），所以 Java 对空文件名按内容 SHA-256 命名的分支经 HTTP 走不到（服务里保留了这段逻辑，没有用例覆盖）；`filename*`、编码字、参数名大小写按 .NET `ContentDispositionHeaderValue` 解析，没有对照 Spring 样本；部件数、部件头与文本字段的上限是 ASP.NET Core 默认值。
- 没有 Spring `StrictHttpFirewall`：下载路径里的 `%2F`、`;`、`%25` 等照常解码，解码后不合法的路径（如 `..` 段）由 `FilePaths.ValidatePath` 按 1_001_003_003「文件路径不正确」拒绝；Java 在防火墙阶段按 400 拒绝这类原始 URI。
- LOCAL 读取时不存在或是目录返回 404；命名管道等特殊文件没有单独处理，打开时会阻塞（Go 按打开后的句柄判断，只读普通文件）。
- 上传路径的日期按服务时区（`YUDAO_TIME_ZONE`），Java 按 JVM 默认时区。下载的 `Content-Type` 不带 `charset`（Java `writeAttachment` 同样只设类型）。
- `removeUrlQuery` 照 Go：控制字符按系统异常「文件 URL 无法解析」，其余写法按 `java.net.URL` 的宽松规则去掉查询串、片段与用户信息；没有 scheme 的值照 Java 退回 `file:` 加工作目录。只对照了 Java 探针里的样本。
- S3、FTP、SFTP 只验收了配置管理，文件读写没有实现（见第 9 节）。
- LOCAL 的符号链接检查是 Java 之上的加固（Java `LocalFileClient` 只做 `normalize` 加 `startsWith`），只沿目标文件自身的链接链解到最终目标再按词法比较：链接目标路径中间的目录链接不解析，检查与随后打开、改名之间换链接不防；`basePath` 的上级目录本身是符号链接时，指向 `basePath` 内的链接可能被误拒（独立验收按源码推断，未实跑）。前提是能在 `basePath` 内造链接的本机写权限。
- 请求体总上限是 Kestrel 的 32 MiB + 1024 字节，比 Java `max-request-size`（32 MiB）宽 1 KiB，独立验收实测 32 MiB + 958 字节的 multipart 被接受。
- 下载路径的非法百分号编码：`%zz` 由 `decodeUrlPath` 按系统异常（HTTP 200、code 500），`%00` 被 Kestrel 以 HTTP 400 空响应拒绝；Java 在容器层以 400 拒绝这类原始 URI（Java 侧未实跑）。
- App 端的 `/app-api/infra/file/upload`、`presigned-url`、`create` 没有实现：首版没有会员登录，未登记的 App 路由匿名 401、管理员令牌 403，与 Java 对管理员令牌的响应相同（与 Go 一致，`RouteMatching` 按原始路径取用户类型）。

通知公告与推送的差异（`e2e/dotnet/test_system_notice.py`、`test_infra_websocket.py`、`test_infra_sse.py` 两轮实跑覆盖，单测 `Push/PushCodecTests.cs`；与 Go 第 13 节「WebSocket 与公告推送」一致的取舍不再展开）：

- 公告不存在时推送按系统异常（Java hutool `Assert.notNull` 抛 `IllegalArgumentException`），错误日志的 `exception_name` 为 `System.InvalidOperationException`。推送内容按 NoticeDO 的 Jackson 属性顺序（`BaseDO` 的五个字段在前，没有 `tenantId`），发给请求租户的全部管理员，不开事务。
- WebSocket 握手：Spring 的方法、Upgrade、Connection、版本四项照原顺序先判，之后 ASP.NET Core 还要求 `Sec-WebSocket-Key` 是 16 字节的 Base64，不是时 400、无响应体（Tomcat 照常升级）；非 GET 的 `Allow` 固定 `GET,CONNECT`（Java 由 `Set.of` 迭代顺序决定）。permessage-deflate 由 ASP.NET Core 协商，参数没有与 Tomcat 逐项对照。
- WebSocket 消息：超过 64 KiB（字节）以 1009 关闭、不带原因；64 KiB 之内按解码后的 UTF-16 码元数判断，超过 8192 时与 Tomcat 一样带原因关闭；文本帧不是合法 UTF-8 时由 `ManagedWebSocket` 以 1007 关闭、原因为空（Tomcat 的原因文案没有实跑）。同一会话的发送串行、单次 5 秒超时或失败即断开，没有 Java `ConcurrentWebSocketSessionDecorator` 的 100 KB 缓冲。服务不主动发 ping（Tomcat 默认也不发）。停止服务时对全部会话发 1001、不带原因。会话编号是进程内递增的十六进制，只出现在日志里；发送成功只按 Debug 记类型与事件编号，不记内容（Java 按 INFO 记内容）。
- SSE：客户端断开由 `RequestAborted` 立即得知并移除连接，Java 要等下一次写出失败。connected 帧在登记之后、持有该连接的发送锁时写出，所以登记之后到达的业务事件仍排在它后面（Java 在响应返回前缓存早发的事件，结果相同）。关闭 SSE 时 `SseConnectController` 由 MVC 约定移除，`/infra/sse/*` 按未登记路由处理（已登录 404「请求地址不存在」、匿名 401），与 Java 不注册 Controller 相同。时长环境变量按 Go 的写法解析（第 9 节）。

站内信的差异（`e2e/dotnet/test_system_notify.py` 实跑覆盖，单测 `Notify/NotifyProbeTests.cs` 逐条对照 Go 同一份 Java 实跑用例；与 Go 第 13 节「P1-C 通知公告与站内信」一致）：

- 站内信发送按编码取模板时每次查库，不经 Java 的 Redis 缓存（`notify_template`）。Java 在模板修改、删除时清空整个缓存，经接口读写的结果相同；直接改库时 Java 在缓存失效前沿用旧模板，这里立即生效。按编码命中多个未删除的模板时与 Java 一样按系统异常；管理侧查重取第一行（见上文「System 管理面」第一条）。
- 模板参数里的 Double 按最短十进制输出（`1e23` 与 JDK 17 不同，同 API 日志一条）。JSON 请求体字符串里落单的代理项（`\ud800` 这类转义）System.Text.Json 拒绝读取，按系统异常（Java 留下落单的代理项、写库时成为 `?`；Go 读成 U+FFFD），单测 `LoneSurrogateIsRejected` 覆盖；其它字符串字段走同一个 `Utf8JsonReader`，按源码推断相同，没有逐个实测。
- `update-read` 的 `ids=` 空集合在 Java 生成 `IN ()`、数据库报语法错误，这里同样按系统异常，但不发出这条 SQL。

数据源配置的差异（`e2e/dotnet/test_infra_datasource.py` 实跑覆盖，与 Go 相同）：

- 连接校验最多 5 秒（Java 走驱动默认：Connector/J 不限时，pgjdbc 10 秒）；只带 MySQL、PostgreSQL 两种驱动，Java 按类路径上的驱动决定。MySQL 明文连接上总是允许向服务端取 RSA 公钥（Connector/J 要 `allowPublicKeyRetrieval=true`），其余 Connector/J、pgjdbc 参数除 SSL、`currentSchema`、`ApplicationName` 外不转换。`run.sh --db postgresql` 轮次以本轮专用 PostgreSQL 17 的真实账号实跑连接校验（含 `sslmode=disable`、`currentSchema`），主库展示为 `jdbc:postgresql://主机:端口/库名`。
- 列表按编号排序（Java `selectList` 不指定顺序）；主库展示的地址由 `YUDAO_DATABASE_URL` 换算，不是 Java 配置里的原始 JDBC 地址。

OAuth2 管理的差异（`e2e/dotnet/test_system_oauth2.py` 实跑覆盖，与 Go 相同）：

- 客户端不缓存（Java 按 `oauth_client` 缓存、增删改时清除），登录、刷新时每次查库，修改立即生效；库里同一 `client_id` 有多行时取编号最小的一行（Java `selectOne` 报系统异常）。
- 列表字段（`scopes` 等）含 `null` 成员时按第 13 节开头的通用约定以系统异常拒绝、不写库（Java、Go 照存 `null` 成员）；库里历史数据的 `null` 成员照常读出。E2E 在这一处改了 Go 的断言。
- 请求体的多个字段同时校验失败时，`redirectUris` 的元素校验与 `additionalInformation` 的 JSON 校验排在各字段的注解校验之后（`IValidatableObject`），只在其余字段都通过时报出。

代码生成的差异（单测 `Codegen/CodegenTests`、`scripts/codegen-check.sh` 与 `e2e/dotnet/test_infra_codegen.py` 实跑覆盖，与 Go 第 13 节「代码生成」一致）：

- 表结构读取 MySQL 与 PostgreSQL，类型名按 MyBatis-Plus Generator 3.5.18.1 与 pgjdbc 42.7.14 的结果；MySQL 与 PostgreSQL 17 在 E2E 里逐项对照 Java 实测（`e2e/dotnet/fixtures/codegen_mysql_meta.json`、`codegen_postgres_meta.json`，与 Go 同一份；PostgreSQL 探测表含枚举、域、数组、已删除的列、分区表与物化视图）。生成的菜单 SQL 的 PostgreSQL 分支按 `lastval()` 取上级菜单编号，要求 `system_menu.id` 默认取序列；根 SQL 的表没有这个默认值，E2E 在事务里临时加上后执行（同 Go）。其它数据库与 Java 一样连不上时为系统异常。
- 导入的表结构在事务开始前全部读取，读取失败的错误在该表的位置报出；事务只写本库。导入时 `tableNames` 含 null 成员、修改时 `columns` 含 null 成员按系统异常（第 13 节开头的通用约定）。
- 预览与下载只支持前端 Vue3 Element Plus（20）与模板 ONE（1）、SUB（15）；其它前端、树表、主表（ERP、内嵌）返回 501，在表、字段、子表、关联字段、数据源与主子表命名的校验之后。后端生成 C# 而不是 Java，Java 的 `yudao.codegen` 配置固定为批量删除开、导入与单元测试关、VO 类型 10，不生成导出 Excel。
- 生成的 C# 类型：Long 为 `long?`，Integer、Short、Byte 为 `int?`，Boolean 为 `bool?`，日期时间（LocalDateTime、Date）为 `DateTime?`、响应为毫秒时间戳；LocalDate（MySQL、PostgreSQL 原生 DATE）的 DO 仍为 `DateTime?`（读写库同 LocalDateTime），保存请求与响应为 `DateOnly?`，响应经 `JsonWire` 的 `JavaLocalDateConverter` 输出整数数组 `[年,月,日]`、与配置时区无关（同固定 Java `respVO.vm` 的 LocalDate 与 yudao 注册的 jsr310 `LocalDateSerializer`；修订前输出毫秒时间戳，上海与 UTC 配置相差 8 小时，见独立验收 `project_duibiao/server-family/test/dotnet/51f8972-PostgreSQL原生日期与Java响应.md`），请求接受同样的数组、`yyyy-MM-dd`、ISO 日期时间与纪元日（ISO 日期时间照 Jackson `LocalDateDeserializer`：去掉末尾一个 `Z` 后按 `ISO_LOCAL_DATE_TIME` 整串解析再取日期，秒与小数可省，小数 0～9 位，第 10 位起失败，8、9 位与 Java 一样通过，不因 .NET 时间只到 100 纳秒而拒绝；只认 ASCII 数字；单测 `JavaLocalDateConverterTests.IsoDateTimeStringsMatchJavaProbe` 按 nodejs 的 Java 实跑探针逐条核对）；分页查询条件见下一条。请求体 LocalDate 的年份差异：.NET 四种写法都只认 0001～9999 年，超出时读请求体失败；JDK 17.0.17 + Jackson 2.21.4 实跑（`artifacts/r53/ld-year-probe/`，不入库）Java 接受纯日期 `0000-01-02`、`-0001-01-02`、`+10000-01-02`，含 T 的 `0000-01-02T00:00`，数组 `[0,1,2]`、`[10000,1,2]`、`[-1,1,2]` 与该范围外的纪元日（-719163 为 `0000-12-31`、2932897 为 `+10000-01-01`）；`10000-01-02`（无符号五位年）、`+2000-01-02` 与 `+10000-01-02T00:00`、`-0001-01-02T00:00`（第 11 位不是 T，按纯日期解析）Java 同样拒绝。这些年份写库是否成功取决于库与列类型，没有实跑。单测 `CodegenTests.LocalDateColumn`、`LocalDateAndTimeScalarConditions`、`JavaLocalDateConverterTests`，`codegen-check.sh` 另编译两组 LocalDate 夹具（BETWEEN；相等加 createTime 不小于）；BigDecimal、Double、Float 的 DO 为 `decimal?`（保存请求里是字符串、按不变区域解析，因为 `JavaJsonBody` 不读小数；分页查询条件按各自的 Java 类型，见下一条），集合为 JSON 列的 `List<T>?`；主键固定 `long`。字符串与布尔字段的 BETWEEN 按相等（Java 为 `String[]`、`Boolean[]` 的范围，没有改，也没有实跑）。字段名不是 ASCII 字母数字、或与 DO、VO 的固定成员重名时，该字段不进 C# 文件（SQL 与 Vue 照常）。
- 生成的分页查询条件按 Java `pageReqVO.vm` 的字段类型绑定（`QueryObjectBinder`）：LocalDate 的 BETWEEN 为 `DateOnly?[]?`（Java `@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss") LocalDate[]`：先按该格式解析取日期，失败回退 `LocalDate.parse`，所以纯日期与带空格的时分秒可以、含 T 的日期时间报绑定错误，错误文案的类型为 `java.time.LocalDate[]` / `java.time.LocalDate`），两端换成当日零点比较；LocalDate 的其它条件（相等、不等、大小比较）为不带注解的 `DateOnly?`，只认 `yyyy-MM-dd`，换成当日零点后按表达式比较；LocalDateTime 的非 BETWEEN 条件为不带注解的 `DateTime?`，只认 `ISO_LOCAL_DATE_TIME`（T 不区分大小写，秒与 0～9 位小数可省）。两种标量多值时只转换第一个，全是 Character.isWhitespace 空白时为 null（Spring `hasText`），否则不 trim。LocalDateTime[] 的 ISO 回退同样改为 0～9 位小数、T 不区分大小写。逐条对照 Java 基线 9be291b8 的 Spring 6.2 实跑（与 nodejs 同一份 `date-query-java-probe.tsv`、`datetime-query-java-probe.tsv`，单测 `QueryDateProbeTests`）；差异：随 Accept-Language 变化的 FormatStyle.SHORT 写法（如 `1/2/00`）、0000 与带符号的年份（.NET 只到 1～9999）、Spring 的 `!字段` 默认值标记、标量属性的 `name[0]`（Java 系统异常，.NET 忽略）没有照做。修订前日期的非 BETWEEN 条件按字符串写成反引号列名的原生 SQL，PostgreSQL 报 42601（业务 500），BETWEEN 按 LocalDateTime 绑定（纯日期报 400、含 T 的写法通过）。
  - 已知未修（r55 核对任务日志 `@Schema` 时发现，待本轮之后单独复核再改）：错误文案里的注解文字还有两处少了 `@Schema`。一是时间范围数组 `name[i]` 下标写法的失败文案（`QueryObjectBinder` 数组路径只写 `@DateTimeFormat`），涉及参数配置、角色、操作日志、用户、API 访问日志、登录日志（Java VO 为 `@Schema` 在前）与字典类型、租户、租户套餐、API 错误日志（`@DateTimeFormat` 在前）十个分页接口；二是生成代码的日期标量条件，Java `pageReqVO.vm` 的字段都带 `@Schema`（Java MockMvc 实跑：`visitTime=2000-01-02` 为 `[@io.swagger.v3.oas.annotations.media.Schema java.time.LocalDateTime]`），.NET 文案只有类型名。
  - 数值字段照 `pageReqVO.vm` 的 javaType：相等、不等与大小比较为不带注解的 `int?`（Integer、Short、Byte）、`long?`、`decimal?`（BigDecimal）、`double?`（Double）、`float?`（Float）；BETWEEN 为 `@DateTimeFormat` 的 `int?[]?`、`long?[]?`、`decimal?[]?`、`double?[]?`、`float?[]?`，照 Mapper 的 `betweenIfPresent` 取前两项：两端都有为闭区间，只有一端为不小于或不大于。Integer、Long、BigDecimal 与 DO 同类型，写成表达式；Double、Float 的 DO 是 `decimal?`，写成原生 SQL 片段，参数带类型（`double`、`float`，同 MyBatis 的 setDouble、setFloat）。绑定照 Spring 6.2 `StringToNumberConverterFactory`（`QueryObjectBinder.NumberKind`，`SpringConversion.TryParseBigDecimal`、`TryParseJavaFloating`）：先去掉全部 Character.isWhitespace 空白，空串为 null；BigDecimal 照 JDK 17 `new BigDecimal(String)`（认全角与其它 Unicode 十进制数字，文案如 `Character a is neither a decimal digit number…`、`No digits found.`、读越界时的 `null`、`Scale out of range.`），Double、Float 照 `Double.valueOf`（`NaN`、`Infinity`、`1d`，只认 ASCII 数字，第二个小数点为 `multiple points`）；多个值时第一个为字面空串得到 null，否则转换第一个，失败时按逗号连接的整串报错、来源类型为 `java.lang.String[]`（Integer、Long 的标量同样改为这一规则，修订前报第一个值、来源类型为 `java.lang.String`，十六进制错误的文案也改用 `NumberError`）。BETWEEN 的数组：单个值按逗号拆开逐项 trim、任一项失败时整串报错；`Long[]` 因为 `@DateTimeFormat` 也管 Long，单个值不拆开（`serial=1,5` 报错，与 Java 相同）；`name[i]` 失败时报该下标的属性名与元素类型。单测 `QueryNumberProbeTests` 逐条对照 Java 9be291b8 的 Spring 6.2.19 MockMvc 实跑（`Web/testdata/numeric-query-java-probe.tsv`，308 行，探针源码在本地 `artifacts/r54/numeric-query-probe/`，不入库）。差异：十六进制浮点（`0x1p3`）Java 接受，.NET 按 For input string 报错；`Long[]` 收到符合日期格式的文本（`2000-01-02 00:00:00`）Java 按 JVM 时区转成毫秒，.NET 按数字报错；超出 .NET decimal（96 位整数、28 位小数）的 BigDecimal（`1e400`、`1E-31`、32 位有效数字）Java 照常绑定，.NET 报「Value was either too large or too small for a Decimal.」参数错误，不舍入；Short、Byte 按 Integer 绑定（范围与文案的类型名不同，没有对照）。
  - 修订前（c9279e7）BigDecimal、Double、Float 的全部比较都以字符串参数写成原生 SQL，数值 BETWEEN 按相等。同一张表、同一组条件的实跑（`CodegenNumHttpTests` 放在导出的 c9279e7 代码上跑，预览与当时的生成器逐字节一致）：MySQL 46 项有 14 项与 Java 不同（`amount=abc` 不报错、得到空结果，`score=abc` 隐式转成 0 后全部命中，`amount=%20` 没有忽略条件，数值 BETWEEN 按相等）；PostgreSQL 有 36 项不同，BigDecimal 与 Double 的相等、不等与大小比较全部是系统异常（服务端 `operator does not exist: numeric = text`、`double precision >= text`、`real < text` 等，SQLSTATE 42883）。
  - 仍写成原生 SQL 片段的条件（集合字段的 JSON 包含、非字符串字段的 LIKE、布尔与字符串的大小比较、Double 与 Float 的比较）列名按运行时的库加引号（`db.QuoteName`：MySQL 反引号、PostgreSQL 双引号），值走参数。非字符串字段（数值、DATE、DATETIME）的 LIKE 在 Java 生成的 Mapper 里编译不过（`LambdaQueryWrapperX.likeIfPresent` 的值是 `String`，pageReqVO 的字段是 Integer、BigDecimal、LocalDate 等），没有 Java 行为可对照，不算数据库对齐；.NET 照旧按字符串参数 `LIKE CONCAT('%', 值, '%')`：MySQL 隐式转成文本匹配（`stock=23` 命中 1234、`birthday=01-02` 命中 2000-01-02），PostgreSQL 没有这些类型与 text 的 LIKE 运算符，系统异常（`integer ~~ text`、`numeric ~~ text`、`date ~~ text`、`timestamp without time zone ~~ text`）。要不要改成按文本匹配等用户决定。
  - 真实链路（集成测试 `CodegenNumHttpTests`，两种库都跑）：经 HTTP 导入专用表 `it_codegen_num`（int、bigint、decimal、double、float、date、datetime；MySQL 的 float 与 PostgreSQL 的 float4 导入后同 Java 实测都是 Double），按管理端可选的条件设 16 个字段（Integer 大于，BigDecimal 相等、不等、不大于与 BETWEEN，Integer、Long 的 BETWEEN，Double 不小于、相等、小于，int、decimal、DATE、DATETIME 的 LIKE），预览出的 C# 与入库的 `tests/Yudao.IntegrationTests/CodegenNum/` 逐字节一致，挂进进程内服务后创建两行，经生成的分页接口发 46 个请求：命中、空结果与 400 文案按 Java 断言（绑定文案取 Java 实跑；命中按 Java Mapper 与 MyBatis 参数类型推断，Java 的数据库查询没有实跑），非字符串 LIKE 按上一条断言 .NET 现状。float 列的 0.1 按单精度存储，与双精度参数 0.1 不相等（`rate=0.1` 两种库都是空结果，Java 的 setDouble 同理推断）。`NaN`、`Infinity`、`1e400`（Double 为无穷）只记录：MySQL 为系统异常，PostgreSQL 为空结果，Java 的数据库行为没有实跑。
  - 真实链路（集成测试 `CodegenDateHttpTests`，两种库都跑）：经 HTTP 导入专用表 `it_codegen_date`（birthday 相等、visit_date BETWEEN、visit_time 不小于），预览出的 C# 与入库的 `tests/Yudao.IntegrationTests/CodegenDate/` 逐字节一致（两种库导入得到同一份代码），把这份生成的控制器挂进进程内服务后创建两行，按相等、BETWEEN 三种写法（纯日期、含 T、带空格）、下标写法、LocalDateTime 不小于发真实请求，命中与绑定错误文案按 Java 断言。
  - 生成页面与后端绑定没有闭合，与固定 Java 相同，不另改：`index.vue` 对非 BETWEEN 的 `htmlType=datetime` 字段（LocalDateTime 默认如此，LocalDate 按 `time`、`date` 后缀或手工选择）生成 `type="date"`、`value-format="YYYY-MM-DD"` 的日期选择器（Java `codegen/vue3/views/index.vue.vm` 同样写法，预览逐字节一致），管理端请求经 `qs.stringify(params, { allowDots: true })` 原样提交纯日期。LocalDate 字段收到纯日期正常命中；LocalDateTime 字段在 Java 里是不带注解的 `LocalDateTime`，Spring 实跑对 `2000-01-02` 报绑定错误（`datetime-query-java-probe.tsv`），.NET 同样报错（`CodegenDateHttpTests` 的 `visitTime=2000-01-03`），所以生成页面用这个控件筛选 LocalDateTime 字段在两边都得到「请求参数不正确」。只经 HTTP 与源码核对，没有在浏览器里点选生成的页面。263babb 之前 .NET 把这类条件按字符串参数传进查询（MySQL 隐式转换后比较），263babb 起按 Java 的类型绑定收紧。
  - 独立 Vue3 实跑生成页面（`project_duibiao/server-family/test/dotnet/c9279e7-Vue3实际生成日期表单验收.md`）：列表 DATE 条件可命中；DATETIME 条件的控件发纯日期，返回「请求参数不正确」（业务 400，即上一条）；编辑页 DATETIME 控件发毫秒时间戳，保存成功；编辑页 DATE 控件同样发毫秒时间戳，返回系统异常（500）。两个失败都不算前端可用，按固定 Java 同 VO 对照后保持现状，不改跨语言契约：Java 9be291b8 同一组 VO 的最小 MVC + Jackson 实跑（本地 `artifacts/r55/date-form-probe/`，不入库）中，LocalDate 字段收到 JSON 数字时 jsr310 `LocalDateDeserializer` 按纪元日读取，毫秒数超出 LocalDate 范围抛 `DateTimeException`，POST 与 PUT 都是 500「系统异常」；LocalDateTime 收毫秒、LocalDate 收 `"2000-01-02"`、`[2000,1,2]` 与纪元日 `10958` 成功，LocalDate 收字符串 `"947001600000"` 为 400「请求参数类型错误:947001600000」，LocalDateTime 收 `"2000-01-02"` 按当日零点成功。.NET 逐项相同（集成测试 `CodegenDateHttpTests`：创建与修改发 DATE 毫秒都是 500，修改失败时行不变，其余写法同上）。这两处是共用的 Vue3 生成模板与 Java 相同的界面缺陷（列表 DATETIME 控件只给日期、表单 DATE 控件按毫秒提交），要修应改共用模板或 Java 契约，由协调者决定，不在 .NET 单独放宽。
- 预览的 SQL、Vue、TS 与 Java 逐字节一致，ZIP 的压缩字节、时间戳与 Java 不同。

社交登录的差异（单测 `tests/Yudao.UnitTests/Social`、集成测试 `SocialHttpTests` 与 `e2e/dotnet/test_system_social.py`、`test_auth_login.py` 的 `test_social_binding_after_password` 实跑覆盖，与 Go 第 13 节「社交登录与 OAuth2 管理端的差异」相同）：

- 不保存可复用的授权材料：`system_social_user` 的 `token` 为 NULL、`code` 为空串、`state` 为 NULL，`raw_token_info` 去掉令牌字段；Java 原样保存，并在 `authSocialUser` 里先按 type + code + state 查库复用社交用户。这里用 Redis 接续记录代替这条查库（第 9 节），社交客户端的凭据在两步之间被改动时报「社交平台配置已变更，请重新授权」；个人中心绑定不取用接续记录。管理端详情与分页的 `token`、`code`、`state` 为 null，原始数据去掉凭据字段、不是合法 JSON 时为 null（库里 Java 写入的旧数据同样处理）。
- state 一次性且绑定上下文：Java JustAuth 只检查 state 是否存在、不删除；这里绑定租户、用户类型、平台与社交客户端编号，一致才原子删除，不一致时不通过也不消耗；空值或超过 128 字节的 state 不查缓存，直接 `Illegal state`。
- 授权码与 state 限 256 个字符（登录、社交登录、绑定，按请求参数不正确返回）；Java 不限制，超长值写库时失败。
- 平台返回错误时只给本地文案与平台错误码（如「社交平台返回错误（错误码 invalidAuthCode） [DINGTALK_V2]」），网络错误、超过 8 MiB 与非 JSON 响应给固定文案；Java 的 JustAuth 把平台的 message 原文放进 1_002_018_000。平台请求不跟随重定向、不走代理。
- 绑定时在事务里锁定被绑定的用户，用户不存在或已停用时报 1_002_003_003、1_002_003_006；Java 不校验用户。账号密码登录的绑定在密码与状态校验之后，绑定失败时不签发令牌、不记成功日志（同 Java）。
- 社交用户的昵称、头像超过列宽（32、255）时按字符截断，昵称为 null 时插入空串；Java 写库失败。社交客户端每次查库，不实现 Java 的缓存；库里同租户、平台、用户类型的社交客户端有多行时，授权按系统异常（Java `selectOne` 同样失败），唯一校验取编号最小的一行。
- 社交登录、绑定的 API 日志不记 `code`、`state`、`socialCode`、`socialState`，社交客户端的写入不记密钥（第 13 节「API 日志」）。

短信的差异（单测 `tests/Yudao.UnitTests/Sms` 与 `e2e/dotnet/test_system_sms.py` 实跑覆盖，与 Go 第 13 节「短信的差异」相同，.NET 另有的在最后三条）：

- 不实现 Java 的渠道客户端缓存与模板、渠道的本地缓存：每次查库、每次新建客户端，改配置立即生效。
- 渠道请求连接 10 秒、整体 30 秒超时，不跟随重定向（Hutool 默认不设超时）；传输失败只返回固定的阶段文案（「连接短信渠道失败」「请求短信渠道超时」「请求短信渠道失败」「读取短信渠道响应失败」「响应不是合法的 JSON」，不带请求地址与底层错误），模板校验时这段文案进 1_002_012_002 的原因，Java 是 Hutool 异常的根因消息。响应体与回调报文只按严格 JSON 解析（Hutool 还接受单引号、无引号键、尾逗号与 XML），响应体按 UTF-8 解码、上限 8 MiB；字符串转数字不接受千分位与指数写法；HashMap 的红黑树桶不模拟；空指针等 JDK 异常文案按 JDK 17 的写法重建，未逐条实测。
- 照 Java 保留、与真实渠道可能不符的写法：钉钉的 `sign` 不做 URL 编码；七牛云模板查询把模板编号原样拼进路径；腾讯云模板查询的响应带 `Error` 时同 Java 按空指针处理；七牛云未知审核状态的文案照 Java 的 `%str` 多出 `tr`。
- 验证码范围默认 100000～999999；Java `application.yaml` 配的是 9999～9999（为了测试方便），可用 `YUDAO_SMS_CODE_BEGIN`、`YUDAO_SMS_CODE_END` 改成相同的值（只认十进制非负整数）。启动时要求 0 ≤ 起始 ≤ 结束 ≤ 999999（`system_sms_code.code` 为 varchar(6)）；Java 不校验，起始大于结束时发送报 IllegalArgumentException，超过 6 位时写库失败。单测 `SmsCodeConfigTests` 覆盖。
- 验证码绑定签发租户：`system_sms_code.tenant_id` 写入请求的租户（Java `SmsCodeDO` 为 `@TenantIgnore`，此列恒为 0，同一手机号在 A 租户收到的验证码可在 B 租户登录或找回密码）。租户不一致时报 1_002_014_000，不占错误次数、不认领；`tenant_id` 为 0 的旧行在任何租户都不通过；与 Java 共用一个库时，Java 发出的验证码 .NET 不认，.NET 发出的 Java 仍认。发送间隔、每日条数仍按手机号跨租户计算，IP 额度不变。
- 同一手机号并发签发只有一个成功、其余报发送过快（Java 先查最新一条再插入，并发时都通过，当日序号重复）。互斥由数据库命名锁保证、不依赖 Redis 租期，读最新记录到插入与锁在同一会话的同一事务里（第 9 节「短信」）：先到的签发卡在库里超过 10 秒时，后到的也报发送过快，只写一条；持锁会话中途断开时本次签发失败、不写入，重试照常签发一条；本库另一会话持有同名锁时报发送过快；GET_LOCK 返回 NULL 按系统异常。MySQL 锁名为 `SHA1(库名:sms_code_send_lock:手机号)`（同 Go `db.WithNamedLock` 的取法），同一服务器上的其它应用库不受影响；修订前锁名不带库名，两个应用库共用一台 MySQL 时同一手机号会互相误报发送过快（独立验收实测 MySQL 8.4.13）。MySQL 上从 86e8f02（锁名为原文 `sms_code_send_lock:手机号`）升级或回退时两代的数据库锁互不可见，只剩 10 秒的 Redis 锁（两代同键）挡并发：旧请求在库里卡过 Redis 租期时两代可能各持一把锁、各写一条。所以滚动切换时先让旧版本停止接收短信签发、等它的在途请求结束（旧进程退出或确认没有在途的签发），再由新版本接管同一业务库；两个独立业务库与单一版本的同库互斥用例都不能说明混版并行。PostgreSQL 两代都用 `hashtextextended(名称, 0)` 作 advisory 锁的键（86e8f02 为会话级、现为事务级，同键互斥），按文档推断不受影响，没有实跑混版。Go 的锁名是 `sms_code_send:手机号`，与 .NET 的取法相同而文本不同：两种语言共用一个业务库时数据库锁彼此不互斥，没有验证。MySQL 每次签发多开一条不进池的连接（取锁到提交期间占用），不受 `YUDAO_DATABASE_MAX_OPEN_CONNS` 限制；PostgreSQL 用连接池里的连接。覆盖：`SmsCodeIssueTests`（慢库超过 Redis 租期只签发一条、断开持锁会话后重试、本库锁忙与他库同名锁、提交后解锁超时照常发送）与 `DbNamedLockTests`（写入后提交前断开会话、写入回滚且锁收回、锁忙不执行、失败回滚、驱动读出的 1 / 0 / NULL 三态），MySQL 与 PostgreSQL 各跑一遍（集成测试全部类都在两种库上跑，第 10 节）；三态解释与 NULL 报错另有单测 `DbFactoryTests.NamedLockResultDistinguishesAcquiredBusyAndError`。MySQL 8.4.13 等锁时 `KILL QUERY` 报 1317、不返回 NULL，真实的 GET_LOCK NULL 没有造出来，NULL 分支只经单测与同列类型的 NULL 驱动读值覆盖。他库同名锁只在 MySQL 上按锁名换算实跑（没有另建第二个库）；PostgreSQL 的 advisory 锁本来按库隔离，没有实跑第二个库。
- 短信日志不存认证验证码：新写的日志正文与参数是 `******`；管理端读出认证场景模板的日志时把参数里的 `code` 与正文里出现的该值换成 `******`（库里 Java 写入的旧日志），非认证模板原样。API 访问日志与错误日志不记 `sms-login`、`reset-password` 的 `code`（`ApiLogRoutes` 的家族敏感键），手机号照记。
- 回调只更新该渠道发出的日志（日志编号与流水号都限定渠道编码），Java 一个渠道的回调可以改写其它渠道的日志。日志的渠道编码取实际渠道，Java 取模板上冗余的渠道编码。回调不验签（同 Java、Go）。
- 匿名找回密码不写「重置用户密码」操作日志：Java 异步写入时 `user_id` 为 null，违反 NOT NULL 而丢失，这里直接跳过。
- 待复核、未改：`create_ip` 列宽 15 放不下 IPv6，Java 同样写库失败；`X-Forwarded-For` 取值与代理部署边界未与 Java 对照。
- .NET 另有：回调与响应里的时间按 `DateTime` 处理，小数秒截到 100 纳秒；年份超出 1～9999 的时间（如七牛云超大的 `delivrd_at`、华为云 `+12026-…` 的 `updateTime`）报 DateTimeException（Java 能解析，写 MySQL datetime 时同样失败）。单测按 Java 探针逐条核对时对这两类做了换算，其余逐条一致。
- .NET 另有：发送失败记进日志的 `api_send_msg` 按 Java `getRootCauseMessage` 的「类名: 消息」只覆盖 Java 有确定文案的异常（JDK 解析、Hutool、断言）与上面的固定传输文案；其它 .NET 异常只记类型名，不记消息原文（第 13 节「API 日志的家族防御取舍」同一原则）。
- .NET 另有：渠道请求超过 30 秒的整体时限记「请求短信渠道超时」；调用方的取消（单次后台发送的 2 分钟上限，含查库与回写）记「请求短信渠道失败」。

邮件的差异（单测 `tests/Yudao.UnitTests/Mail` 与 `e2e/dotnet/test_system_mail.py` 实跑覆盖，与 Go 第 13 节「邮件的差异」相同，.NET 另有的在最后三条）：

- 不实现 Java 的 `mail_account`、`mail_template` 缓存：每次查库，修改立即生效。
- 每步限时（第 9 节「邮件」）：一条应答从发出命令起整条限在账号 `timeout` 内，服务端分段慢慢发不会延长；Java `mail.smtp.timeout` 是每次读取的 SO_TIMEOUT，读到数据即重新计时，连接不限时，`timeout` 为 0 时不限制（这里 0 按 60 秒）。所以服务端每段都在时限内、整条超过时限的应答，Java 照常投递，这里按超时失败。整次发送另有上限（Java 没有）：10 分钟，库里直接写入的 `timeout` 大于 10 分钟时取该值。QUIT 最多等 5 秒；停止服务超过主机停止时限时取消仍在进行的发送。TLS 校验证书链与主机名，与固定 Java 相同（第 9 节「邮件」）；信任库用系统信任库，Java 为 JDK 默认信任库，两边信任的根证书可能不同。
- `send_exception` 只记「SMTP 阶段 + 归一化原因 + 数值应答码」，如 `SMTP 投递失败：服务器永久拒绝，应答码 550`、`SMTP 连接失败：服务器拒绝连接`、`SMTP 投递超时（3000 毫秒）`、`SMTP 认证失败：服务器对 PLAIN 认证要求继续应答`，不含服务端回复原文（Java 为根因异常类名与消息）。只实现 LOGIN、PLAIN 两种认证（JavaMail 还有 DIGEST-MD5、NTLM、XOAUTH2）。PLAIN 被要求继续应答时回 `*` 取消后不再投递（Java 直接断开连接），两者都不投递。EHLO 的扩展名按服务端原样的大写匹配（同 Go；JavaMail 折叠大小写，服务端写成小写 `auth` 时 Java 照常认证）。
- `Message-ID` 为 `<32 位十六进制@本机名>`（JavaMail 为 `<哈希.序号.毫秒@本机名>`）；本机名不是字母、数字、`-`、`.` 或总长超过 255 时用 localhost。MIME 结构（multipart/mixed 里一段 Base64 的 UTF-8 HTML）与编码字不逐字节对照 JavaMail：编码字一律 B 编码，折行位置按 Java 的规则（To、Cc、ASCII 主题与纯中文发件人名称与 Java 实跑逐字节相同）。没有名称时 From 只有邮箱（同 Java）。
- 正文的 Jsoup 处理与 Jsoup 1.24.1 实跑逐字节一致（8743 条样本）。C# 字符串是 UTF-16，孤立代理项原样保留、输出为 `&#x..;`，与 Java 一致；Go 版对非法 UTF-8 字节的差异在 .NET 不存在。
- .NET 另有：Hutool `CharUtil.isBlankChar` 的 U+200C 此前漏掉（核对 hutool-all 5.8.48 字节码与 Go 实跑后补上），`JavaText.IsBlank` 的所有调用方（各处 `StrUtil.isBlank` 的判断）随之与 Java 一致（单测 `HutoolBlankCharTests`）。
- .NET 另有：停止服务时先等后台发送到主机停止时限（Go 为固定 10 秒），取消后再最多等 1 秒收尾。停止开始即封闭入队：HTTP 排空超过主机停止时限、请求在停止之后才写完日志时，这封邮件不再发送，日志保持 INIT（Java 进程退出时 `@Async` 队列里未执行的同样留在 INIT），应用日志记一条警告；正常停机时请求在时限内结束，不受影响。
- .NET 另有：一条 SMTP 应答最多 100 行、累计 64 KiB（单行 4096 字节），超出按「服务器应答无法解析」失败并关闭连接（JavaMail 不限制多行应答的累计长度）；该阶段的 `send_exception` 不含应答原文。

PostgreSQL 主库的差异（`e2e/dotnet/run.sh --db postgresql` 实跑覆盖；真库集成测试项目的全部类在 PostgreSQL 17 上同样实跑，含事务清理的 `DbTransactionTests`（第 9 节）；单测 `Db/DbFactoryTests`；与 Go 第 13 节的 PostgreSQL 取舍相同）：

- 请求体带 `id` 的创建在 PostgreSQL 上照 Java `@KeySequence` 取序列值，忽略请求里的编号，同一编号再建照常成功；MySQL 上照用请求编号、冲突按系统异常。E2E 对参数配置、文件配置、通知公告、站内信模板按 `is_postgres()` 分别断言；集成测试在 PostgreSQL 上对部门、岗位、字典类型、字典数据、菜单（`ReviewRegressionHttpTests.CreateKeepsExplicitIdAndRejectsConflict`）、参数配置（`InfraConfigHttpTests.CreateWithExplicitId`）与文件配置（`FileHttpTests.ConfigCrudKeepsClassAndFieldOrder`）逐个核对：同一显式编号连建两次都成功，返回的编号等于该表 `表_seq` 的 last_value、相邻递增，显式编号不落库，各自按返回编号读回（Java 9be291b8 的这七个 DO 都标注了 `@KeySequence("表_seq")`）。每轮实跑取到的值写在该轮 `evidence.log`（编号随测试内随机显式值和序列进度变化）；2026-12-15 PostgreSQL 17 一轮为部门显式 1710 → 126、127，参数配置显式 1913 → 78、79，文件配置显式 900010735 → 41、42。文件记录的编号同样取 `infra_file_seq`（根 SQL 从 1 开始），在 JS 安全整数之内，按 Java `NumberSerializer` 输出 JSON 数字；MySQL 种子的 `infra_file` 自增从 2125185328793284743 起，输出字符串（`FileHttpTests.CreateRecordAndPermissions` 按值判定）。
- OAuth2 令牌序列：Java 9be291b 的 `OAuth2RefreshTokenDO` 与 `OAuth2AccessTokenDO` 都是 `@KeySequence("system_oauth2_access_token_seq")`，.NET 照此让刷新令牌取访问令牌序列（`TenantQueries.SequenceName`），`system_oauth2_refresh_token_seq` 不再使用。修订前按表名取 `system_oauth2_refresh_token_seq`：从 Java 切换过来时下一个刷新令牌编号与 Java 已写的主键冲突（23505 `pk_system_oauth2_refresh_token`，登录整笔回滚；独立验收 `project_duibiao/server-family/test/多语言/1bfc7be-PostgreSQL刷新令牌序列切换.md` 在 PostgreSQL 17.12 实测）。修订前 .NET 写过令牌的库，刷新令牌编号可能超过访问令牌序列，升级到本修订时在停服或无签发时执行一次 `dotnet/scripts/postgresql-after-import.sql`（第二段把访问令牌序列推到两张令牌表已用的最大编号，只前移、可重复执行；原样导入或只由 Java 写过的库执行后不变）；服务启动时不改库，根 SQL 不改。执行前停掉所有可能调用这两条序列或写令牌表的进程（本服务新旧版本、Java、其它语言实现）并关闭其连接：序列定制成 CACHE 大于 1 时，旧会话预取的编号在 setval 之后仍会发出（根 SQL 是默认的 CACHE 1）。上线后要回切到修订前的版本时，旧版本重新从 `system_oauth2_refresh_token_seq` 取刷新令牌编号，而本版本写的刷新令牌已越过它：先停掉本版本，再执行一次 `dotnet/scripts/postgresql-before-rollback.sql`（把这条序列推到刷新令牌表已用的最大编号，只前移、可重复执行，最后一行为 `last_value|is_called|刷新令牌最大编号`），然后启动旧版本。MySQL 两张表各自自增，不受影响。E2E `test_oauth2_token_sequence.py`（场景同 Go）：Java 写入的旧行保留、脚本不改序列、登录与后续刷新成功、Java 写入的刷新令牌照常刷新；修订前 .NET 写入的旧行在未执行脚本时登录报系统异常且两张表行数不变，执行脚本（两次）后登录、刷新与旧刷新令牌的刷新成功；访问令牌主键冲突时已插入的刷新令牌随事务回滚；本版本签发后执行回切前脚本，刷新令牌序列推到本版本写入的刷新令牌编号、复跑不变，随后按旧版本写法取号不冲突；MySQL 上已有行时签发与刷新的主键大于旧行。各用例按 `[evidence]` 行输出实际编号。
- 原样导入根 SQL 后首次建租户失败（独立验收 `project_duibiao/server-family/test/dotnet/9adf744-PostgreSQL主库独立验收.md` 的 raw-first：序列 `167|f`、`system_tenant` 到 166、角色所属租户到 172，首个建租户 HTTP 200、1_002_002_001「已经存在名为【租户管理员】的角色」，租户与管理员都没有新增）。分两层：
  - 共享的上游种子问题，不是 .NET 实现：根 `sql/postgresql/ruoyi-vue-pro.sql`（从 ruoyi-vue-pro 复制）的 `system_tenant_seq` 从 167 开始，而种子 `system_role` 有 `tenant_id` 为 167～172 的六个「租户管理员」角色，对应的租户不在 `system_tenant` 里。同一份 MySQL 脚本的 `system_tenant` 是 `AUTO_INCREMENT = 173`，不冲突；Java 契约基线 Boot Mini 的 PostgreSQL 脚本从 123 开始、角色只到 122，也不冲突。Go、Rust、Python 用同一份脚本，登记的现象相同。
  - .NET 的行为照 Java：建租户取 `nextval('system_tenant_seq')`（`@KeySequence`），在新租户下按名称查重角色，冲突时整个事务回滚、报 1_002_002_001；序列不随事务回滚，每次失败前移 1（raw 探索轮的 168 同样失败），按此推算连续六次失败（167～172）后第七次取到 173 才成功，没有实跑到第七次。Java 用同一脚本时按源码推断相同，没有实跑。
  - 根 SQL 保持原样，服务启动只读检查、不改库。部署方在导入后、首次建租户前显式执行一次 `psql -X -At -v ON_ERROR_STOP=1 -d <库名> -f dotnet/scripts/postgresql-after-import.sql`：把序列推到 `system_tenant` 与各表 `tenant_id` 已用的最大编号（只前移、可重复执行），先输出 DO 块的「DO」，最后一行是末尾查询的 `last_value|is_called|租户最大编号|角色所属租户最大编号`：原样导入为 `167|f|166|172`（独立验收 raw-first 的值），执行后为 `172|t|166|172`（下一次取号 173，2026-12-15 `run.sh --db postgresql` 的 testdb 日志实得）。`scripts/testdb.sh` 导入后执行同一文件并在日志里打出这一行，所以集成测试与 E2E 测的是执行过该脚本的部署；原样导入的失败只有上面的独立验收实跑过。各表序列的起点都大于种子数据的最大主键（按根 SQL 逐表核对），只有租户编号与其它表的 `tenant_id` 引用冲突。
  - 执行前提（写在脚本开头）：导入或升级已提交；本服务所有实例、其它部署实例、迁移任务和任何会建租户、签发令牌、写带 `tenant_id` 表的程序都已停止，执行期间没有并发写入与取号；以部署的业务 schema 为 `current_schema`。脚本先读各表最大编号、再单独 `setval`，两步之间不加锁、不是原子的比较并更新，`setval` 立即生效且不随事务回滚，有并发写入时「只前移」不成立。
  - 权限按角色区分（写在两份脚本开头）：执行脚本的是部署（运维）角色，在新开的 `psql -X` 会话里以导入的业务 schema 为 `search_path` 的第一个可用 schema（两份脚本都用不带 schema 的表名与序列名）。两份脚本都要业务 schema 的 USAGE：表与序列的权限不含 schema 权限，缺少时这个 schema 被 `search_path` 跳过，`current_schema()` 变为后面第一个有 USAGE 的 schema（`search_path` 里还有 `public` 时就是 `public`），后面没有可用 schema 时才为空；后面的 schema 没有同名对象时报 relation does not exist 退出，有同名对象时改落到它们上、脚本照常执行（2026-12-15 PostgreSQL 17.12 实跑：无业务 schema USAGE 的部署角色在 `search_path = biz` 下 `current_schema()` 为空，`biz, public` 下为 `public`，两者都报 relation does not exist；`biz, other` 且 `other` 有同名表时为 `other`，读到 `other` 的行；补上 USAGE 后回到 `biz`。探针在本地 `artifacts/r55/searchpath/`，不入库）。PostgreSQL 15 起 `public` 默认仍对 PUBLIC 授予 USAGE（只收回了 CREATE），自建业务 schema 默认没有。导入后脚本另要 `system_tenant`、两张令牌表与当前 schema 全部带整数 `tenant_id` 表的 SELECT，`system_tenant_seq`、`system_oauth2_access_token_seq` 的 SELECT（脚本直接查询序列关系读 `last_value`、`is_called`）与 UPDATE（`setval`）；回切前脚本另要刷新令牌表的 SELECT 与 `system_oauth2_refresh_token_seq` 的 SELECT、UPDATE。部署角色还要能读到这些表的全部行：表开了行级安全时，要是没有 FORCE ROW LEVEL SECURITY 的表所有者、BYPASSRLS 角色或超级用户，否则最大编号只按策略放行的行计算、脚本照常退出，序列可能停在看不见的行之下（表上的 SELECT 权限推不出这一点）；根 SQL 没有开行级安全。导入后脚本的两段各自执行，第二段失败时第一段已做的 `setval` 不撤销，补齐权限后复跑按各自的只前移条件收敛。服务运行用的业务账号只需要它本来就有的 schema USAGE、表的读写与序列的 USAGE（取号），不为这两份脚本给它加权限。
  - 扫描范围：候选表从 `pg_catalog`（`pg_class`、`pg_attribute`）枚举，只取 `current_schema()` 里的普通表与分区表（relkind `r`、`p`；视图、物化视图、外部表不是候选）中名为 `tenant_id`、类型直接是 bigint、integer、smallint 的未删除列；以这些类型为基础的域类型不算，这类表不参与。读取最大编号不加 `ONLY`：候选表的继承子表与分区（包括建在其它 schema 里的）经父表一并计入，只检查父表的权限；不是候选表子表的、其它 schema 里的表不扫描。修订前用 `information_schema` 枚举，它按当前角色的权限隐去没有任何权限的表：部署角色看不到的自定义表被静默跳过，序列可能停在它的 `tenant_id` 之下；改用 `pg_catalog` 后这类表仍会被列出，读取时报 permission denied、脚本随 `ON_ERROR_STOP` 退出且不改序列。末尾核对只列租户与角色两张表，自定义表是否被推过要另行查询。
  - 受限角色实跑（2026-12-14，PostgreSQL 17.12，`testdb.sh` 专用容器，一次性核对脚本不入库）：自定义表 `biz_custom`（`tenant_id` 900000000）对部署角色撤掉全部权限后，修订前的导入后脚本退出 0、该角色在 `information_schema.columns` 里查到 0 行、租户序列停在 `172|t`；修订后的脚本报 `permission denied for table biz_custom`、退出 3、序列仍为 `172|t`；授予 SELECT 后推到 `900000000|t`，复跑不变。回切前脚本在部署角色只有刷新令牌表 SELECT 与序列 UPDATE 时报 `permission denied for sequence system_oauth2_refresh_token_seq`（退出 3），补上序列 SELECT 后从 `1|f` 推到 `1|t`（刷新令牌最大编号 1），复跑不变。只有序列 USAGE 的业务角色 `nextval` 成功，查询 `last_value` 与 `setval` 都报 permission denied。2026-12-15 同一做法按脚本开头的清单逐项授权再核对（PostgreSQL 17.12，先收回 PUBLIC 对 `public` 的 USAGE，一次性核对脚本不入库）：部署角色只有清单里的表与序列权限、没有 schema USAGE 时 `current_schema()` 为空，导入后脚本报 `relation "system_tenant" does not exist`、退出 3、序列不变，补上 USAGE 后为 `172|t|166|172`、复跑不变；自定义表开行级安全、策略藏起 `tenant_id` 910000000 的行时，有 SELECT 的部署角色读到的最大值是 5，脚本退出 0、序列停在 `172|t`，给它 BYPASSRLS 后推到 `910000000|t`；`public` 的继承父表与分区表各有一张子表建在 `other` schema（`tenant_id` 950000000、955000000），部署角色只有父表 SELECT、没有 `other` 的 USAGE，序列推到 `955000000|t`；`tenant_id` 为基于 bigint 的域类型的表（990000000）不参与，序列不变。回切前脚本的部署角色没有 schema USAGE 时报 `relation "system_oauth2_refresh_token" does not exist`、退出 3，补上后 `1|t|1`、复跑不变；业务角色有 schema USAGE 与序列 USAGE 时 `nextval` 成功、读序列与 `setval` 被拒。
  - 证据分两类：全新导入（无业务写入）由 `scripts/testdb.sh` 每轮核对：文件缺失、不可读或为空，执行失败，输出为空或最后一行不是核对行，租户序列的下一次取号不大于租户与角色所属租户的最大编号，或访问令牌序列的下一次取号不大于两张令牌表的最大编号时明确失败；通过后再复跑一次，要求核对行不变（自测 `scripts/testdb-selftest.sh` 用替身查询覆盖这些失败与正常复跑）。已有业务数据（停服、无并发写入）由 E2E `test_oauth2_token_sequence.py` 覆盖：库里已有 Java 或修订前 .NET 写入的令牌行、已建过租户时执行脚本（一次或两次），访问令牌序列按场景推进或不变，租户序列只前移、下一次取号大于租户与角色所属租户的最大编号（库里其它表留下的大编号 `tenant_id` 同样把它推上去，2026-12-15 PostgreSQL E2E 实测从下一次 194 推到 987654322），复跑两条序列都不变，并输出 `[evidence]` 行。带并发写入的部署没有测试，按上面的前提排除。
- 时间列存到微秒（Java 在 PostgreSQL 上同样写入带小数的当前时间），MySQL `datetime` 只到秒；按时间区间查询时上界要覆盖小数部分。
- 错误日志与应用日志里的 PostgreSQL 驱动异常只记 SQLSTATE（`PostgresException: PostgreSQL SQLSTATE 23505`），不记消息与详情（`Detail` 会带冲突的键值），同「API 日志的家族防御取舍」。
- 字符串比较、`LIKE` 大小写与排序规则、NULL 排序位置按 PostgreSQL 语义（与 Java 连 PostgreSQL 相同），与 MySQL `utf8mb4` 默认排序规则的结果可能不同；E2E 用例没有依赖这些差异。加锁读等锁的时长按 PostgreSQL `lock_timeout`（默认不限），不是上文 MySQL 的 `innodb_lock_wait_timeout` 50 秒。

与 Java 行为相同、不改的已知问题（评审记录在案，修复需 Java 同步决定）：

- 创建用户时的账号额度按数据权限计数（Java `selectCount` 受数据权限），受限范围的管理员看到的用户数偏少，能超出租户 `account_count`。`UserHttpTests` 里的断言是 Java 行为，不是期望语义。
- 匿名请求的访问日志按请求头 `tenant-id` 写入对应租户（Java `TenantContextWebFilter` 同样先信任请求头）。.NET 的有界队列满后丢弃，Java 无界队列不丢但涨内存。
- 日志中间件在认证之前缓冲 JSON 请求体与表单（上限 32 MiB），与 Java `CacheRequestBodyFilter` 的位置相同。
- 文件配置：有 `infra:file-config:query` 的用户能读到完整配置（S3 `accessSecret`、FTP/SFTP `password` 明文）；下载免登录，而 LOCAL 的 `basePath` 由有 `infra:file-config:create/update` 的管理员任意设置，等于这些管理员能让匿名用户读到进程可读的文件（符号链接检查与 `ValidatePath` 不改变这一点）；匿名请求可用非法百分号编码触发系统异常，每次写一条错误日志。

System 阶段与 Java 一致、经实跑核对的绑定约定（列在这里便于其他语言对照）：

- 字典数据的 `cssClass` 照 `updateStrategy = ALWAYS`：修改时省略或为 `null` 都写成 NULL；`colorType` 省略时不改。
- 查询串的 `LocalDateTime[]`（各分页的 `createTime`、访问日志 `beginTime` 等）照 Spring 6.2 `DataBinder`：同名一个值按逗号切分并去空白，多个值不去空白；空白项为 `null`；任一项转换失败给出 Spring 的整组失败消息（带第一个失败项）；`name[i]` 下标形式逐项转换，数组自动增长，下标须为 0～255（引号会剥掉），越界、负数、非数字下标按系统异常；`name[]` 等同 `name`。只用前两项，第三项及以后也要能转换。注解格式失败后的回退只认 ISO 本地日期时间。`TimeRangeBindingTests` 与 `ReviewRegressionHttpTests.TimeRangeConvertsEveryItemOnEachPage` 覆盖。
- 建部门、岗位、字典类型、字典数据、菜单时请求体带 `id`：MySQL 上照 Java 按该编号插入，编号冲突按系统异常且不写库；PostgreSQL 上照 `@KeySequence` 取序列值（见「PostgreSQL 主库的差异」第一条）。同一用例 `ReviewRegressionHttpTests.CreateKeepsExplicitIdAndRejectsConflict` 在两种库上按各自契约断言。
- 写操作在 `YUDAO_DATABASE_MAX_OPEN_CONNS=1` 的单连接池下照常完成：事务内的读写、加锁读与提交后的操作日志不会另占连接而死锁（`ReviewRegressionHttpTests.WritesWorkOnSingleConnectionPool`，E2E 另以该变量全量跑一遍）。
- 登录日志的管理端分页、详情照 `LoginLogMapper#selectPage`：账号、IP 模糊（空白不过滤），`status` 为 true 查 `result = 0`、false 查 `result > 0`，按编号倒序；表按租户隔离（`LoginLogDO` 继承 `BaseDO`，但不在 `@TenantIgnore` 里，`TenantDatabaseInterceptor` 照样加租户条件）。`LoginLogHttpTests` 与 E2E `test_login_log_page_and_detail` 覆盖。导出 `export-excel`（权限 `system:login-log:export`）未实现，Vue3 登录日志页的导出按钮会落到未登记的路由。

下面是已选定、待实现后验证的做法，验证后在这里补上影响的接口：

- 调度停机期间错过的触发直接跳过（重启时从当前时间重建内存调度，见第 9 节），Java 默认补跑一次。集群模式的认领语义见 Go 第 9 节。
- 多个字段同时校验失败时按 DTO 属性声明顺序取第一个（第 4 节），Java 不保证顺序。
- 验证码的一级挑战与二级票据都用 `GETDEL` 原子取出（第 8 节），Java AJ-Captcha 先读后删，并发下可能多次通过。
- WebSocket 与 SSE 连接定期复核凭据，登出、禁用、令牌失效后由服务端断开（原计划照 Rust 第 9 节）。P1 首版没有做，行为与 Java、Go 相同（第 9 节「推送」）：WebSocket 只在握手时校验，SSE 在心跳时断开令牌已到期的连接，不感知登出、禁用和撤销。是否补做待用户决定。
- 外置存储登记失败时补偿删除对象（第 9 节，照 Rust 第 7 节），Java 不补偿。
