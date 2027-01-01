# .NET 实现约定

继承[根规范](../AGENTS.md)，这里只写 .NET（C#）的做法。令牌、提交后副作用等家族约定以 [Rust 规范](../rust/AGENTS.md)和 [Go 规范](../go/AGENTS.md)的对应章节为准，本文件写 .NET 的落点和要额外防的坑。验收进度和未验项见 [e2e/进度.md](../e2e/进度.md)。.NET HTTP E2E 运行器支持 MySQL、PostgreSQL、MariaDB、TiDB、OceanBase、金仓、瀚高、openGauss 和 MogDB，运行器传给公共夹具的是归一化后的 SQL 方言（MogDB 归为 `opengauss`）；数据库组合没有实跑证据时不得写成已支持。

## 1. 范围与技术栈

- 范围是芋道 Java 后端的 System 与 Infra，独立运行，默认单实例。多实例部署时分别配置集群调度和广播推送（第 9 节）。目录按宿主加模块类库分层。首批对照的管理端是 Vue3 Element Plus。
- 不在范围：mock 登录、小程序订阅消息（`send-subscribe-message`）、需要会员令牌的 `/app-api/infra/file/*`。
- 主库按 `YUDAO_DATABASE_URL` 的协议选驱动：MySQL 协议用 MySqlConnector，PostgreSQL 协议用 Npgsql，SQL Server 用 Microsoft.Data.SqlClient。方言处理见第 6 节，哪些数据库有运行记录见 [e2e/进度.md](../e2e/进度.md)。
- 改动解决方案、验收命令或 E2E 入口时，在同一次变更里更新本文件。

### 配置

配置全部来自环境变量，变量名与 Go、Rust 一致，由 `Server/ServerConfig.cs` 读取，不合法时启动失败。时长写成 `25s`、`500ms`、`1m30s` 或毫秒整数，不认 Spring 的 `PT25S`、`1d`。

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `YUDAO_DATABASE_URL` | 必填 | `mysql://`、`postgres://`（`postgresql://`）或 `sqlserver://`，后接 `用户:密码@主机:端口/库名`。PostgreSQL 只认 `sslmode`（默认 prefer）与 `application_name`；SQL Server 只认 `encrypt`（默认 true）、`trustServerCertificate`（默认 false，自签名证书的测试库才设为 true）与 `applicationName`；其它参数启动失败 |
| `YUDAO_REDIS_URL` | 必填 | |
| `YUDAO_SERVER_ADDR` | `127.0.0.1:48080` | 端口 0 取随机端口，实际地址见日志「开始监听」 |
| `YUDAO_TIME_ZONE` | `Asia/Shanghai` | |
| `YUDAO_LOG_LEVEL` | `info` | |
| `YUDAO_DATABASE_MAX_OPEN_CONNS` | 20 | 连接池上限 |
| `YUDAO_CAPTCHA_ENABLE`、`YUDAO_CAPTCHA_TYPE`、`YUDAO_CAPTCHA_WATER_MARK` | `true`、`blockPuzzle`、芋道源码 | 类型另有 `clickWord`、`pictureWord` |
| `YUDAO_ACCESS_LOG_ENABLE` | `true` | 只管 API 访问日志，错误日志总是记录 |
| `YUDAO_ENCRYPTOR_PASSWORD` | 同 Java | 加密字段的 AES 密钥，16、24 或 32 字节 |
| `YUDAO_SMS_CODE_BEGIN`、`YUDAO_SMS_CODE_END` | 100000、999999 | 0 ≤ 开始 ≤ 结束 ≤ 999999 |
| `YUDAO_OPENAPI_ENABLE` | `false` | 接口文档，第 4 节 |
| `YUDAO_JOB_CLUSTER_ENABLE` | `false` | 定时任务集群模式，第 9 节 |
| `YUDAO_WEBSOCKET_ENABLE` | `true` | |
| `YUDAO_SSE_ENABLE` 与 `YUDAO_SSE_*` | `false` | 第 9 节 |
| `YUDAO_WEBSOCKET_SENDER_*`、`YUDAO_SSE_SENDER_*` | `local` | 推送发送器与 MQ 地址，第 9 节 |
| `YUDAO_PUSH_RECHECK_INTERVAL` | `25s` | 推送连接的令牌复核间隔，WebSocket 与 SSE 共用 |
| `YUDAO_WEBSOCKET_CREDENTIAL_CHECK_INTERVAL` | 未设置 | 只作用于 WebSocket，设置时优先于上一项 |
| `YUDAO_SOCIAL_API_BASE_OVERRIDE` | 空 | 只供测试，只接受 `http://127.0.0.1:端口`，启动时打 WARN |

## 2. 已确认的选型

| 方面 | 选择 |
| --- | --- |
| 运行时 | .NET 10 LTS、C#，`global.json` 锁定 SDK，中央包版本管理 |
| HTTP | ASP.NET Core Controllers、DataAnnotations、自有模型校验响应、认证拒绝响应与异常中间件 |
| 数据访问 | SqlSugar，只作查询构造；用 SqlSugarCoreNoDrive 加独立驱动，不用 SqlSugarCore 自带的旧驱动 |
| Redis | StackExchange.Redis |
| 令牌与密码 | `Guid.NewGuid().ToString("N")`；自定义 `AuthenticationHandler`；BCrypt.Net-Next |
| 调度 | 按 Apache-2.0 移植 Quartz 2.5.2 的 `CronExpression`，自行实现调度 |
| 推送 | 默认进程内，可选跨实例广播，ASP.NET Core 原生 WebSocket 中间件 + SSE，不用 SignalR |
| 验证码 | 服务端自实现，SkiaSharp 出图，Linux 部署带对应的原生资源包 |
| 日志 | 内置 `ILogger` 输出 JSON |
| 接口文档 | Microsoft.AspNetCore.OpenApi（OpenAPI 3） |
| Excel | System.IO.Compression 与 XmlWriter/XmlReader 自写 OOXML 读写 |
| 外置存储 | AWSSDK.S3、FluentFTP、SSH.NET |
| 邮件与短信 | 自己实现 SMTP 客户端与渠道签名，不引入厂商 SDK |
| 代码生成 | Scriban |
| 测试 | xUnit v3 + Microsoft.Testing.Platform、`WebApplicationFactory`、NetArchTest.Rules |

选型依据与待定事项见第 12 节。

## 3. 解决方案与依赖方向

```text
dotnet/
├── Yudao.sln
├── global.json                     # 锁定 SDK
├── Directory.Packages.props        # 中央包版本
├── src/
│   ├── Server/                     # Yudao.Server.csproj：Program.cs、装配、中间件管道
│   ├── Framework/                  # Yudao.Framework.csproj：跨业务能力
│   ├── System/                     # Yudao.Module.System.csproj
│   │   ├── Permission/Role/        # Controller、Service、Repository、Dto
│   │   └── Enums/ErrorCodeConstants.cs # 数值和文案与 Java ErrorCodeConstants 一致
│   └── Infra/                      # Yudao.Module.Infra.csproj
│       └── Api/                    # 供 System 调用：参数配置、WebSocket 与 SSE 发送
└── tests/
    ├── UnitTests/                  # Yudao.UnitTests.csproj：单测与依赖检查，不连库
    └── IntegrationTests/           # Yudao.IntegrationTests.csproj：真库集成，单独运行
```

目录名不带 `Yudao.` 前缀；项目文件名、程序集名与根命名空间（`RootNamespace`）带前缀，由各 csproj 显式指定，与目录名无关。下文的 `Module.System/…`、`Module.Infra/…`、`Framework/…` 指项目内的相对路径，磁盘上分别是 `src/System/…`、`src/Infra/…`、`src/Framework/…`。

| 项目 | 允许引用的本仓库项目 |
| --- | --- |
| `Yudao.Server` | Module.System、Module.Infra、Framework |
| `Yudao.Module.System` | Framework，以及 Module.Infra 的 `Api` 契约 |
| `Yudao.Module.Infra` | Framework |
| `Yudao.Framework` | 无 |

- 项目引用在编译期挡住反向依赖：Infra、Framework 引用不到 System。
- 可见性：Controller 要被 ASP.NET Core 发现必须是 `public`，MVC 只用 public 构造函数激活它，所以构造函数注入的类型和 Action 签名里的请求、响应 DTO 都得是 `public`（否则 CS0051）。做法是 Controller 注入 `public` 的 Service 接口（如 `IRoleService`），Service 实现类、Repository、实体映射用 `internal`：internal 类的 public 构造函数可以接收 internal 类型。public Service 接口的方法签名只用 public DTO 和 public 的基础或技术类型（如 `long`、`CancellationToken`），不出现 internal 实体和映射类型；Java Service 返回 DO 的方法不照搬到这个接口上（第 5 节）。测试项目经 `InternalsVisibleTo` 访问 internal 类型。模块对外只公开 Controller、DTO、Service 接口、`Api` 契约和供 Server 注册服务的扩展方法。
- System 只能使用 Infra 的 `Api` 命名空间。项目引用拦不住这一条（Infra 的 Controller、DTO 和 Service 接口是 public），用依赖检查守住：单测项目的 `ArchitectureTests.cs` 使用 NetArchTest.Rules，已纳入验收命令。
- Framework 现有目录是 ApiLog、Captcha、Common（Enums、Exceptions、Pojo、Util、Validation）、DataPermission、Db、Dict、Excel、Ip、Job、Mq、OperateLog、Protection、Redis、Security、Sse、Tenant、Web、WebSocket，新能力用到时再建；目录名照根规则第 5 节对齐 Java starter 的领域词（websocket、sse 各自独立，不合并成 Push）。业务表、业务 DTO 和业务流程留在模块里。
- Framework 内部的方向：`Common` 是最底层（`Exceptions`、`Pojo`、`Validation`、`Util`、`Enums` 五个子目录：异常与错误码、统一结果与分页、校验特性、Java 字符串语义等工具、公共枚举），不引用其它功能目录；功能目录可以引用 `Common`。`ApiLog` 下有两个供各处共用的公开入口：`SafeExceptionText.Of`（应用日志里记录异常的唯一入口，不把异常对象交给 ILogger：`ArchitectureTests.LoggerMessagesTakeNoException` 守住 `[LoggerMessage]` 的参数不含异常，`NoLoggerExtensionCallTakesException` 扫描 Framework、两个模块与 Server 的 IL，守住不直接调用 `LoggerExtensions` 带异常的重载；把 `exception.Message` 之类原文当字符串参数传入不在两条守卫之内，由评审把关）与 `JsonText`（Jackson 默认配置的字符串转义与 `Double#toString`，文件配置的 JSON 也用它）。
- Framework 需要业务能力时（令牌校验、权限判定、租户校验、字典、操作日志和 API 日志的写入），在 Framework 定义接口，由两个模块实现，Server 注册到 DI。
- 不采用 Clean Architecture 四层和 MediatR 管道。不新增项目，有独立复用、独立发布的需要时再提出拆分。
- 不建迁移项目，不预先建空文件或空层。方法名取 Java 方法名的 PascalCase，例如 `createRole` 对应 `CreateRole`。
- 目录细则：
  - 错误码在两个模块的 `Enums/ErrorCodeConstants.cs`，这个文件只放错误码。`Permission/` 下分 `Role/`、`Menu/`、`Grant/`，共享入口留在父层。
  - 枚举一个文件一个，用 `static class` + `const`（DO 字段是 `int`/`string`，比较与赋值不需要转换）。公共枚举在 `Common/Enums/`，Starter 枚举进所属功能目录，模块的业务枚举在各自 `Enums/`。类里有同名属性时写 `Enums.DataScope.All`。根节点编号是 DO 常量（`DeptDO.ParentIdRoot`、`MenuDO.IdRoot`）。数据库方言枚举叫 `DbDialect`，避开 SqlSugar、`System.Data` 的 `DbType`。
  - 异常目录用复数 `Exceptions`（`Common` 与 `Web` 都是）：命名空间 `…Common.Exception` 会遮住 `System.Exception`。
  - `Web/Json/` 放请求体与 JSON 适配，`Web/Binding/` 放查询与参数绑定，`Web/Exceptions/` 放异常映射，其余中间件与扩展在 `Web/` 根。`File/Client/` 放存储客户端与配置，`Codegen/Engine/`、`Codegen/Meta/`、`Codegen/Templates/` 分别放模板引擎、表结构与命名工具、模板。
  - 同名类型用别名引用：`JsonValue`（`System.Text.Json.Nodes`）、`DbTableInfo`（SqlSugar）、`StringUtils`（`File/FileType` 与 `Common.Util`）。类型名不加 `Java` 前缀，`HutoolJson`、`Jsoup` 保留来源名（R13）。
  - `InfraModule.cs`、`SystemModule.cs` 只做依赖注入与 `RequiredColumns` 汇总。各领域目录的 `{领域}Tables.RequiredColumns` 列本领域的表与列，表名重复时启动即报错，新增表加在所属领域的 `*Tables`。`Server/Program.cs` 只做配置、启动检查与装配，启动日志在 `Server/StartupLog.cs`。
  - 子目录里的类型用「根命名空间 + 相对目录」，移动文件时同批更新 `using` 与 `ArchitectureTests` 的命名空间断言。
  - 测试资源放在测试项目各目录的 `testdata/`（R5）。
- 开启 `<Nullable>enable</Nullable>`，构建把警告视为错误。

## 4. Controller、绑定与线格式

- Controller 只做三件事：取参、调用 Service、包装响应。`HttpContext`、`IActionResult` 等 ASP.NET Core 类型只出现在 Controller 和 `Framework/Web`。
- 下列默认行为在 `Framework/Web` 统一处理：
  - 模型校验失败默认返回 400 的 ProblemDetails。替换 `ApiBehaviorOptions.InvalidModelStateResponseFactory`，返回 HTTP 200，`code` 为 400，`msg` 是「请求参数不正确:」加首个字段的文案。文案写在 DataAnnotations 特性的 `ErrorMessage` 里，取自 Java VO 的注解。多个字段同时违规时按 DTO 属性声明顺序取第一个（同 Go 第 4 节）；Java 不保证这个顺序，记在第 13 节，共用 E2E 只断言单字段失败（[e2e/AGENTS.md](../e2e/AGENTS.md) 第 2 节）。
  - Vue3 用 qs 的 `allowDots` 发查询参数，数组是 `ids[0]=1` 形式。模型绑定支持下标写法，仍要用真实请求验证点号和下标两种形式，并设定集合下标与参数个数的上限。
  - 标量转换按字段目标类型，以固定 Java DTO 的实际字段和 Jackson 2.21.4 的默认行为对照，不按类型大类统一推断。已核对的空串情形：`String` 字段保持空串；`Long` 字段视为 null（`UserSaveReqVO.deptId`）；`Set<Long>` 字段收到字符串报「请求参数类型错误:」（空串与纯空白，带冒号）或「请求参数类型错误:字段」，不转 null（`UserSaveReqVO.postIds`，单测 `JsonBodyRootTests`）；`byte[]`、`char[]` 得到空数组；`Object` 保留空串，所以 `NotifyTemplateSendReqVO.templateParams`、`FileConfigSaveReqVO.config`（`Map<String, Object>`）里的 `""` 值原样保留。`Map<String, Object>` 字段本身（同 Go 第 4 节）：`null` 为 null；空串和只含不大于 U+0020 字符的字符串报「请求参数类型错误:」，其它字符串、数字、布尔、数组报「请求参数类型错误:字段」。需要键顺序与值的 Java 类型时（站内信模板参数）字段声明为 `JsonValue`：按 LinkedHashMap 读取（重复的键位置不变、取最后的值；整数按大小为 Integer、Long、BigInteger，小数为 Double），`ToJavaString` 是 Java `toString`，`ToJson` 按 yudao ObjectMapper 写回；读取上限同 Jackson `StreamReadConstraints`（嵌套 1000 层、数字 1000 位、属性名 50000 个 UTF-8 字节、字符串 20,000,000 个码元），超出按系统异常。请求体整体的嵌套上限也是 1000 层。其它类型按实际字段和反序列化器逐个对照。可空值类型 `int?`、`long?`、`bool?` 对应 Java 的盒装 `Integer`、`Long`、`Boolean`，空串、纯空白和字面 `"null"` 都得到 null；非空的 `int`、`long`、`bool` 对应基本类型，得到 0 / false（`Framework/Web/Json/JsonBody.cs`，单测 `JsonBodyBoxedTests`）。数字和布尔与字符串互转按 Jackson 默认：字符串字段收到数字或布尔转成字符串，数值、布尔字段收到对应的字符串转成该类型。实现可以像 Rust `framework::web` 的 `parse_json_body` 那样先按目标类型解析、出错再修正，但不照搬它对可空集合的放宽（Rust「与 Java 的差异」）。System.Text.Json 的 `NumberHandling` 只覆盖从字符串读数字，其余写成按目标类型生效的转换器。
  - 认证和授权的拒绝不经过异常：`AuthenticationHandler` 默认的 challenge、forbid 直接写 HTTP 401、403。重写 `HandleChallengeAsync`、`HandleForbiddenAsync`，权限过滤器的拒绝结果也一样，显式写出根规范第 4 节的响应（HTTP 200，`code` 401 / 403 与 Java 文案）。这一层的拒绝对下载、导出和 SSE 接口同样适用，见下一条。
  - 路由匹配按 Spring MVC：区分大小写、不容忍多余的尾部斜杠。ASP.NET Core 路由不区分大小写，`Framework/Security/RouteMatching.cs` 用匹配到的端点模板再按原始路径精确比对，比不上的按未匹配处理（未登录 401，否则 404「请求地址不存在」）；用户类型（`/admin-api` 管理员、`/app-api` 会员）取自实际匹配的端点，不取自原始路径，类型不符返回 403「没有该操作权限」。
  - 跨域头在响应开始写出时补上（`Response.OnStarting`），所以 401、403、400、业务错误和 500 等异常响应都带合法来源的跨域头，对应 Java 的 `CorsFilter` 在过滤器链最前写头。
- 业务异常和兜底异常由异常中间件转成 HTTP 200 加 `code` / `msg`，不返回 ProblemDetails；异常中间件只处理抛出的异常。拒绝按发生的层次处理，不按成功响应的形式整类排除：认证、权限这一层先拒绝的，下载、导出和 SSE 也照样返回这套 JSON，例如 Java 里未登录的 `/infra/sse/connect` 初始请求被安全管线拦下，返回 HTTP 200 加 `code` 401。进入 Action 之后的分支按 Java 该处理函数的实际状态码和内容类型返回：Java `SseController#connect` 里用户上下文不完整是 HTTP 401、`clientId` 不合法是 HTTP 400、首帧发送或注册失败是 HTTP 503，都是空响应体（固定 Java `SseController#connect`）；下载读取失败、路由边界的错误同样照 Java 实际行为。`/infra/ws` 在 Java 的安全管线里放行，未登录由握手拦截器拒绝，各分支按 Java 握手的实际响应逐一对照，不从 SSE 的结果推导。
- 线格式写成统一的 System.Text.Json 转换器，各 DTO 不各写一套：camelCase，空值输出 `null`（不设忽略空值）；`long` 按根规范第 4 节的边界输出数字或字符串；时间输出毫秒时间戳并使用显式配置的时区，不用默认的 ISO 字符串；空集合输出 `[]`。字段顺序按 Java 类的字段声明顺序（Jackson 默认）：分页响应的 `data` 是 `{"total": …, "list": […]}`（Java `PageResult` 先声明 `total`）。这条只管 `data` 以内：外层 `CommonResult` 的键序 .NET 为 `code`、`data`、`msg`，Java 为 `code`、`msg`、`data`，没有改（JSON 对象无序，E2E 只比较排序后的键集合、`code`、`msg` 与 `data` 的 JSON 文本，`test_infra_job_log.py` 的 `JobLogJavaErrorsTest` 把两边的外层键序打印成 `[evidence]` 记录）。
- 每个 Action 用特性登记 Java 的权限码，字符串与 `@PreAuthorize` 一致，由统一的授权过滤器判定：菜单查不到就拒绝，`super_admin` 放行，免登录的接口显式标出。
- 接口文档默认关闭。设 `YUDAO_OPENAPI_ENABLE=true` 后，匿名 `GET /v3/api-docs` 返回 JSON，无需租户。Microsoft.AspNetCore.OpenApi 从 MVC 读取已启用的 HTTP 接口，`Server/OpenApiExtensions.cs` 补充自定义绑定、文件、回调、Bearer 鉴权、权限码与租户头。新增直接读取请求流的接口要同步描述参数。控制器写 `[Tags]`、接口写 `[EndpointSummary]`，文字与 Java 的 `@Tag`、`@Operation` 相同，`OpenApiTests` 检查没有遗漏。对照路径、方法、参数位置和鉴权，不要求所有响应模型和 Java 一致。

## 5. Service 与错误

- Controller 注入的 Service 按第 3 节写成 public 接口加 internal 实现，按接口注册到 DI。Repository 是 internal 具体类，按具体类型注册。
- 模块内部协作（内层 Service 之间传实体、事务句柄）需要 internal 类型时，按实际调用在模块内用 internal 接口或直接注入 internal 实现类，在本模块的注册扩展方法里登记；这些成员不放进 public Service 接口，也不出现在 Controller 签名里。不为此新增项目或层。除上面两条外，接口只用在两种情况：Framework 反向调用业务（第 3 节），或者确实有多个实现，例如文件存储、推送发送器、验证码存储。
- 业务错误抛 Framework 定义的业务异常，带 Java 的错误码和文案，由异常中间件转成响应。Service 不构造 HTTP 响应。
- 写操作先校验后落库，校验拆成 `Validate` 开头的方法。
- Java 没有的缓存不加。缓存名、键格式和失效时机照 Java。
- 异步方法一路 `await`，不用 `.Result`、`.Wait()`。编译器警告 CS4014 只覆盖「在 async 方法里调用返回 Task 的方法却没有 await」；`_ =` 丢弃、非 async 方法里的调用和 `async void` 都不在内。另加异步分析器补上这些情况（Microsoft.VisualStudio.Threading.Analyzers 默认规则集，加 `AnalysisLevel` latest-recommended，例外写在 `.editorconfig`），和警告视为错误一起纳入构建。

## 6. Repository、SqlSugar、租户与数据范围

- SqlSugar 只当查询构造用：读用 `Queryable` 拼条件（`WhereIF` 对应 Java Mapper「有值才加条件」），写用显式的插入、更新并指定要写的列。不用 CodeFirst 建表，不用全局过滤器（`QueryFilter`）和 AOP 改写查询。
- Repository 方法通过参数接收数据库句柄（`ISqlSugarClient`），在连接池和事务上都能运行，自己不开启也不提交事务。
- 主键生成和逻辑删除（查询加 `deleted = 0`，删除写 `deleted = 1`）都经 `Framework/Db` 的统一入口，各 Repository 不自己处理。
- `create_time`、`update_time`、`creator`、`updater` 由应用写入。
  - API 访问日志、匿名注册用户、登录日志与两种 OAuth2 令牌使用 `TenantQueries.InsertWithNullAuditAsync`。Java 9be291b 实跑确认，没有登录用户时这些记录的 `creator`、`updater` 写 SQL NULL（共用 E2E `test_infra_apilog`、`test_auth_register_qrcode`、`test_login_audit_fields_and_ip_width`、`test_token_audit_fields`）。普通 `InsertAsync` 仍跳过值为 null 的列，任务执行日志见第 9 节。
- 租户按根规范第 5 节和 Go 第 6 节：Repository 方法必须有租户作用域参数，从 `Framework/Tenant` 的入口取已经加好条件的查询，原生 SQL 和后台任务同样不会漏。ORM 的全局过滤器（含 EF Core 查询过滤器）不用；要在 .NET 上例外采用时先问用户。
- 每个业务模块一份忽略租户的表清单，对应 Java 的 `@TenantIgnore` 实体，逐项写依据。临时忽略租户显式构造并写明原因。
- 数据范围只在 `system_users`、`system_dept` 两个 Repository 里显式拼条件，规则同 Go 第 6 节，不用过滤器或管道改写。缺少登录用户上下文时拒绝请求，关闭数据范围用显式参数并写明原因。
- 业务 SQL 留在所属功能的 Repository 里。`Framework/Db` 只放与业务表无关的方言辅助。
- PostgreSQL 主库（`Framework/Db/DbFactory.FromUrl` 按 URL 的 scheme 选 MySqlConnector 或 Npgsql 与 SqlSugar 的 DbType，根 `sql/postgresql/ruoyi-vue-pro.sql` 建表）：
  - `deleted` 在 PostgreSQL 是 `int2`，其余 `bit(1)` 是 `bool`。实体保持 `bool`，`DbFactory` 的 EntityService 给名为 `deleted` 的 `bool` 列挂 `PostgreSqlDeletedConverter`，条件、插入、更新都按 `smallint` 传参（SqlSugar 默认按 boolean 传参，`smallint = boolean` 报错）。
  - 主键照 Java `@KeySequence`：插入前取序列的 `nextval` 写入主键（`TenantQueries.InsertAsync`）。序列为 `<表名>_seq`，`@KeySequence` 不同名的登记在 `TenantQueries.SequenceName`（9be291b 只有刷新令牌：`system_oauth2_refresh_token` 取 `system_oauth2_access_token_seq`，与访问令牌共用，见第 13 节「PostgreSQL 主库的差异」）。请求里带的编号在 PostgreSQL 上不生效，同 Java（`SelectKeyGenerator` 覆盖）与 Go。
  - 方言辅助在 `Framework/Db/SqlDialects`：标识符引号（`LockingReads` 的列别名）、`FIND_IN_SET` 换成 Java `DbTypeEnum` 的 PostgreSQL 模板 `POSITION(',' || CAST(x AS VARCHAR) || ',' IN ',' || col || ',') > 0`（租户按域名查询）。启动时的表结构检查读 `current_schema()`。
  - 时间列是 `timestamp without time zone`，读写都按服务时区的本地时间，存到微秒（MySQL `datetime` 到秒）。
- SQL Server 主库（`sqlserver://`，Microsoft.Data.SqlClient，根 `sql/sqlserver/ruoyi-vue-pro.sql` 建表）：
  - 主键是自增列。请求里带非 0 编号的创建直接按系统异常失败、不写库（`TenantQueries.InsertAsync`）：Java 在 SQL Server 上是 `IdType.AUTO`，写自增列会被数据库拒绝（错误 544），这一条按 Java 源码推断，没有 Java 实跑。编号 0 按没有编号处理。
  - 文本参数按 `nvarchar` 下发，时间参数按 `datetime2` 下发（默认的 `datetime` 只精确到 1/300 秒）。标识符引号是 `[ ]`，`FIND_IN_SET` 换成 Java `DbTypeEnum` 的 `CHARINDEX` 模板。
  - 加锁读在表名后加提示：排他读 `WITH(XLOCK, ROWLOCK)`，共享读 `WITH(REPEATABLEREAD, ROWLOCK)`（`LockingReads`）。Java 的 `ForUpdateInnerInterceptor` 用 `UPDLOCK`，它与共享锁相容，不能代替 `FOR UPDATE`：用它时删除套餐不会等正在创建的租户提交，可能删掉在用的套餐（`ReviewRegressionHttpTests` 的两条套餐删除用例覆盖）。命名锁用事务内的 `sp_getapplock`，按库隔离、随事务结束释放（`DbNamedLock`）。清理任务用 `DELETE TOP`。
  - 没有开启 READ_COMMITTED_SNAPSHOT 时，普通读会等待其它事务未提交的写入，与 MySQL、PostgreSQL 不同；服务不改这个库级开关。

## 7. 事务与提交后的副作用

- 语义同 Go 第 7 节：最外层 Service 开启事务，把事务句柄作为参数传给内层 Service 和 Repository，任一步失败整体回滚。Java 方法指定了隔离级别时沿用。
- 不用环境事务 `TransactionScope`，也不用特性、过滤器或管道自动包事务。
- 业务写操作不接收请求中止的 `CancellationToken`（`HttpContext.RequestAborted`），客户端断开后照常提交，提交后的清缓存和派发照常执行。这个令牌只用在读取类的步骤（第 13 节「请求参数、异常处理与 API 日志」）。Java 只实跑过短信验证码签发：断开后照常提交并发送一次（`e2e/tests/test_system_sms.py` 的断开用例）。
- 确认提交成功后，最外层 Service 直接清理相关缓存，再派发成功的操作日志和本次写入产生的推送。回滚或提交结果不确定时不派发。本地事件在写入成功后发布，不建通用提交后队列或 outbox。
- 事务的清理（`DbFactory.InTransactionAsync`，PostgreSQL 的命名锁事务同样经它）：work 抛出后回滚，回滚本身失败（连接已断开）时仍抛出 work 的原始异常，未提交的写入由数据库随会话结束回滚；提交失败时抛出提交的异常。释放句柄前先摘掉 SqlSugar 挂着的事务对象，因为 SqlSugar 5.1.4.222 的 `Dispose` 会先对它再回滚一次：在断开的连接上抛出时盖住原异常，而且抛出后不再释放连接。摘掉之后，正常结束的连接回到池里，断开的连接由驱动丢弃。`DbTransactionTests` 在两种库上覆盖原异常不被盖住、连接正常归还与断开后换新会话。
- OceanBase 使用 MySQL 连接串，`DbFactory.IsOceanBaseAsync` 按主库的 `VERSION()` 识别，查到后不再重查。下面两处与 MySQL 不同，其它数据库不变：
  - 隔离级别：`InTransactionAsync` 不指定级别时用 READ COMMITTED。MySqlConnector 这时固定下发 REPEATABLE READ，Java 不下发、用数据库默认级别，OceanBase 文档写的默认是 READ COMMITTED。在 OceanBase 上用可重复读时，更新快照之后被别的事务改过的行会报 6235，接口按系统异常失败。
  - 命名锁：首次并发 `GET_LOCK` 同一名字时，几个会话可能都返回 1，所以 `DbNamedLock` 取到后再在事务里插入由锁名算出的负数主键并随即删除，行锁保留到事务结束，同名的另一个事务在插入处等待，等锁超时（1205）按锁忙。平时仍由 `GET_LOCK` 立即拒绝。新增使用命名锁的功能时，用 `DbLockRow` 登记占位的表和它没有默认值的非空列。
- 权限撤销和令牌失效以数据库为准，查询失败时拒绝授权。日志和在线推送尽力交付，进程崩溃时可能丢失。

## 8. 认证、缓存与验证码

- 令牌用 `Guid.NewGuid().ToString("N")`，正好是 32 位小写十六进制。表、Redis 键和租户语义按 Rust 第 9 节：按令牌值识别是全局的，刷新、登出只在令牌所属租户内进行，签发与撤销按同一顺序加行锁。认证用自定义的 `AuthenticationHandler` 查令牌，不用 JwtBearer。
- 密码用 BCrypt.Net-Next，强度与 Java 一致。要求双向互认：能校验 Java 写入的 `$2a$` 哈希，Java 也能校验 .NET 写入的哈希。
- Redis 键名、TTL 和租户后缀照 Java。一次性消费用 `GETDEL`。
- 验证码按家族做法：
  - 支持 `blockPuzzle`、`clickWord`、`pictureWord` 三种模式，默认 `blockPuzzle`，一次部署配置一种。键格式与 Java 一致。
  - 服务端逻辑在 `Framework/Captcha` 自实现：挑战生成、距离或坐标判定、过期、一二级票据的原子消费和登录时的二次校验。AJ-Captcha 官方仓没有 .NET 实现；Java 基线与 AJ-Captcha 示例（含官方 Go 示例）只用来对照接口、图片格式和前端行为，`pictureWord` 按 Java 的 `PictureWordCaptchaServiceImpl`。不用 Lazy.Captcha 一类的字符验证码。
  - 第三方依赖只用于通用的图像合成和字体渲染，用 SkiaSharp，Linux 部署带对应的原生资源包。字体随包内嵌并附许可。
  - 验收覆盖三种模式的获取、校验、登录二次校验，以及失败、过期和重复提交，连接真实 Redis，并与 Vue3 的三种组件联调。

## 9. 调度、推送、文件与日志

- **调度**：任务生命周期、本地模式、执行约束（含手动触发）与集群模式按 Go 第 9 节「调度」「两种模式共用的执行约束」「集群模式」三条，与 Java 的差异见第 13 节「定时任务」。.NET 按 Apache-2.0 移植 Quartz 2.5.2 的 `CronExpression`，自行实现本地调度。调度状态保存在内存，不读写 `qrtz_*`，处理器执行与时钟、续租隔离。
  - 停机期间错过的触发不补：启动时从 `infra_job` 重建内存调度，从当前时间计算下一次触发。
  - 运行中错过的触发照 Quartz 补上：到点时处理器仍在执行（含重试、手动执行与其它实例），结束后按计划时刻逐次执行；逾期 60 秒（`misfireThreshold`）以上只执行一次，之后从当前时间起算。开始执行前任务已暂停、删除或修改的不再触发，已开始的执行（含重试）继续。
  - 暂停期间错过的触发在恢复后同样补上。「同步」重建触发器，从同步那一秒（含）起算，此前错过的不再补；同步时暂停的任务恢复后从那一秒接着补。
  - 集群模式不用 Quartz.NET 自带的 ADO 集群，认领和执行日志走家族协议：
    - 计划时刻与 Redis 时钟最多相差 5 秒：尚早时不持锁等到 Redis 到点再认领，累计不超过 5 秒；过期的放弃，但等处理器空闲、恢复后补上而逾期的时间不计入。
    - 取得锁时才记下计划时刻，同一计划时刻只有一个实例执行。处理器忙时不持锁，每 200 毫秒再认领一次（`BusyPoll`），这个间隔要明显短于最密的 Cron（每秒），否则积压的触发追不平。认领超时或断开时按令牌释放可能已取得的锁。
    - 认领后重读任务：处理器未变且新表达式同样在这一时刻触发时按最新定义执行，不因本实例还没有同步到修改而丢掉这一次；任务已删除、暂停或已改处理器时不执行。手动触发按点击时的定义执行。
    - 每轮对账限时 3 秒。处理器名没有唯一约束，创建、修改在集群模式下按 `infra_job:{处理器名}` 取数据库命名锁，从查重持有到提交，锁忙时最多重试 5 秒，这个上限管不到 OceanBase 上等占位行的时间（第 7 节）。
  - 实现：`Framework/Job` 的 `CronExpression` 按 Apache-2.0 移植 Quartz 2.5.2（`LICENSE`、`NOTICE` 与修改说明在同目录），单测 `CronQuartzProbeTests` 用 Go 的 9740 条 Quartz 2.5.2 实跑样本逐条一致；`JobScheduler` 默认本地模式，设置 `YUDAO_JOB_CLUSTER_ENABLE=true` 启用 `Framework/Job/JobCluster.cs` 的 Redis 认领与续租，按秒对账，失锁取消处理器令牌并停止重试。
  - 默认模式：每个处理器名一把互斥，Cron 到点遇忙等待、结束后补上，手动触发排队、不重试；`retry_count`、`retry_interval`（毫秒），`execute_index` 从 1 起；先写 RUNNING 日志，建日志失败不执行处理器，日志写入限时 10 秒。
  - 创建、修改在事务里写库之后、提交之前算第一次触发（从当前整秒起、含本秒，同 Quartz `computeFirstFireTime`；同 Java 在 `@Transactional` 里插入、更新后加入 Quartz），不再触发时按系统异常回滚（含等锁期间一次性时间已过）；提交期间该时刻已过则立即触发。请求里的 `id` 在 MySQL 上照写。停机时先 Standby（不再触发），HTTP 排空后限时 10 秒加 3 秒宽限，到期取消处理器令牌。
  - `/admin-api/infra/job/*`（create、update、update-status、delete、delete-list、trigger、sync、get、page、get_next_times）照 Java JobController 与 JobServiceImpl 的校验顺序与错误码（1_001_001_000～006），`JobService` 用进程内互斥串行化写操作与调度对齐；写接口不传 `RequestAborted`，客户端断开不取消写库（同 Java）；MySQL 显式负数编号按系统异常、不写库，PostgreSQL 取序列值。启动只调度已登记处理器的开启任务（未登记的记警告跳过），sync 把未登记处理器的开启任务也调度，到点写失败日志。创建时库里已有多个同名处理器按系统异常（同 Java `selectOne`）。
  - 修改时 `handlerParam` 为 null，库里保留原参数、手动执行照用，Cron 执行改为读到 null（同 Java 写进触发器的参数），暂停恢复与重启后不变，直到再次修改或「同步」。这些任务的编号存在 Redis 集合 `job:cron_null_param`，两种模式共用。
  - 处理器：Infra 的三个清理任务（`CleanJobHandlers.cs`：保留 14 天、每批 100、最多 Short.MaxValue 批、物理删除，任务日志与两种 API 日志按 `create_time`，两种 OAuth2 令牌按 `expires_time`）与 System 的 `TokenCleanJob`、`DemoJob`（按租户编号串行，JSON 键按 ConcurrentHashMap 顺序，`ConcurrentHashMapOrderTests` 与 Go 的 600 例探针一致）。单测 `tests/UnitTests/Job`，E2E `test_infra_job.py`、`test_job_schedule.py`、`test_job_binding.py`、`test_infra_push_and_jobs.py`。`/export-excel`（`infra:job:export`）见第 13 节「Excel」。
  - 执行日志的只读查询（`Module.Infra/Job`）：`/admin-api/infra/job-log/get`、`/page` 照 Java JobLogController，权限都是 `infra:job:query`，page 带校验；条件照 JobLogMapper#selectPage（job_id、status 相等，handler_name 按 `hasText` 模糊，begin_time 不早于、end_time 不晚于，结束时间为 null 的日志不满足 endTime 条件，按 id 倒序）；beginTime、endTime 是 `@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss") LocalDateTime`，用 `[DateTimeFormat]` 标注后由 `QueryObjectBinder` 先按格式、失败回退 ISO 转换，文案的目标类型带注解（单测 `QueryDateProbeTests.AnnotatedLocalDateTimeScalarMatchesJava`，与 Go 同一份 Spring 实跑探针）。注解文字照 Spring `TypeDescriptor#toString` 按字段上的声明顺序列出：JobLogPageReqVO 的这两个字段先 `@DateTimeFormat` 后 `@Schema`，失败文案为 `[@org.springframework.format.annotation.DateTimeFormat @io.swagger.v3.oas.annotations.media.Schema java.time.LocalDateTime]`（`[DateTimeFormat(Schema = JavaSchemaPosition.AfterFormat)]`；不带 `Schema` 的只列 `@DateTimeFormat`，`BeforeFormat` 为 `@Schema` 在前；单测 `AnnotationTextFollowsJavaFieldOrder` 覆盖三种位置、正常值与错误值）；`infra_job_log` 是 `@TenantIgnore`，不按租户过滤。执行日志的 `/export-excel` 同样是 `infra:job:export`。E2E `test_infra_job_log.py` 的 `JobLogJavaContractTest`、`JobLogJavaErrorsTest` 与 Java 的真实响应（`e2e/support/fixtures/job_log_java_9be291b8.json`、`job_log_java_9be291b8_errors.json`）逐个比较。
  - 执行器失败日志的 `result` 是最内层异常的消息，不带 Java `getRootCauseMessage` 的「类名: 」前缀（只有未登记处理器照 Java 写 `NoSuchBeanDefinitionException: No bean named 'x' available`）；执行器写入的日志 `creator`、`updater` 取列默认值空串（调度线程没有登录用户，同 Go `CreateJobLog`）。
- **推送**：Java 的 `/infra/ws` 是原生 WebSocket 加 JSON 消息，用 ASP.NET Core 的 WebSocket 中间件，不用 SignalR（它有自己的协议，Vue3 接不上）；SSE 连接路径 `/infra/sse/connect`，直接写响应流。公告推送按 Java 的 `transport` 参数选择，两套连接分别验收。默认使用进程内发送器。
  - 跨实例广播按 [Rust 第 9 节](../rust/AGENTS.md) 的 Java 报文与租户规则。分别设置 `YUDAO_WEBSOCKET_SENDER_TYPE`、`YUDAO_SSE_SENDER_TYPE`，可选 `local`（默认）、`redis`、`rabbitmq`、`kafka`、`rocketmq`。WebSocket 默认开启，用 `YUDAO_WEBSOCKET_ENABLE=false` 关闭。SSE 仍需 `YUDAO_SSE_ENABLE=true`。邮件等进程内事件不受影响。由 `AddYudaoMessageBus` 注册订阅，依赖随项目还原，仅为已配置的传输启动客户端。
  - Redis 复用 `YUDAO_REDIS_URL`。RabbitMQ（`YUDAO_RABBITMQ_URL`）每实例一个自动删除队列，断线后每秒重连，单次发布含排队限时 5 秒，超时不重发。Kafka（`YUDAO_KAFKA_BOOTSTRAP_SERVERS`）每实例独立读取启动时各分区的最新位置，发送失败只记日志。RocketMQ（`YUDAO_ROCKETMQ_NAME_SERVER`）用经典协议广播消费，启动前建好主题；发送结果为刷盘超时、同步从机超时或没有可用从机时不报错（Java 不看 `syncSend` 返回的状态）。地址与主题名默认值同 Rust，分别用 `YUDAO_WEBSOCKET_SENDER_`、`YUDAO_SSE_SENDER_` 加 `TOPIC`、`CONSUMER_GROUP`、`EXCHANGE`、`QUEUE` 覆盖。
  - 实现：照 Java 与 Go 第 9 节分成 `Framework/WebSocket`（握手校验顺序、会话登记与 clientId 顶替、消息分发、`WebSocketMessageSender`，由 `WebSocketExtensions.AddYudaoWebSocket` 注册）与 `Framework/Sse`（`SseOptions`、帧编码、连接登记、发送、`SseEndpointHandler` 与心跳服务，由 `SseExtensions.AddYudaoSse` 注册），两处的事件编号共用 `Common/Util/IdUtil.FastSimpleUuid`；Infra 的 `WebSocket/WebSocketController`（`/infra/ws`，任意方法进入握手处理）、`DemoWebSocketMessageListener`、`Sse/SseConnectController`（`/infra/sse/connect`、`/close`，`[SseEnabledOnly]`，SSE 关闭时由 MVC 约定移除）、`Sse/SseController`（`/admin-api/infra/sse/get-config`、`send-demo`），对 System 的发送入口是 `Api/WebSocketSenderApi.cs` 的 `IWebSocketSenderApi` 与 `Api/SseSenderApi.cs` 的 `ISseSenderApi`；公告在 `Module.System/Notice`。这两条路径不在 `/admin-api` 下，`[NonApiEndpoint]` 让安全守卫跳过租户校验（Java `TenantSecurityWebFilter` 只管 API 前缀）、照常要求登录（`/infra/ws` 按路径放行，握手里没有登录用户时 200 空响应）。
  - 凭据复核（`Framework/Security/PushCredentialRecheckService.cs`，家族做法，同 PHP 网关）：每隔 `YUDAO_PUSH_RECHECK_INTERVAL`（默认 25s，WebSocket 另认 `YUDAO_WEBSOCKET_CREDENTIAL_CHECK_INTERVAL`、设置时优先）用建连时的令牌重新校验，令牌失效（登出、过期、被删除）时 WebSocket 以 4401 `TOKEN_INVALID` 关闭、SSE 发 close `TOKEN_INVALID` 后结束；复核时数据库或 Redis 故障只记警告、保留连接。Java 的 WebSocket 只在握手时认证。同一连接的写出串行、单次写出带超时（WebSocket 5 秒后断开，SSE 等锁或写出超过发送超时记一次失败），不排队。E2E `test_infra_websocket.WebSocketMessageTest.test_closed_after_logout`、`test_infra_sse.SseEnabledTest.test_closed_after_logout` 覆盖。
  - SSE 配置照 Go：`YUDAO_SSE_ENABLE`（默认 false）、`YUDAO_SSE_HEARTBEAT_INTERVAL`（25s）、`YUDAO_SSE_EMITTER_TIMEOUT`（30m）、`YUDAO_SSE_RETRY_INTERVAL`（5s）、`YUDAO_SSE_SEND_TIMEOUT`（3s）、`YUDAO_SSE_MAX_SEND_FAILURES`（3）；时长写毫秒整数或 `25s`、`500ms`、`1m30s`，不认 Spring 的 `PT25S`、`1d`，小于 1 毫秒或失败次数小于 1 时启动失败。WebSocket 的开关是 `YUDAO_WEBSOCKET_ENABLE`，默认开启，`get-config` 的 `websocketEnabled` 照它返回。
- **文件**：`IFileClient` 接口，`storage` 取值和带 `@class` 的配置 JSON 照 Java。上传设大小上限。上传先写内容再登记，登记失败不补偿删除、内容保留；删除先删内容再删记录，两步之间没有事务（同 Java，外置存储见 E2E `RegistrationFailureKeepsObjectTest`）。删除幂等。
  - 实现（`Module.Infra/File`）：文件配置与文件的管理端接口、上传、前端直传登记、下载、测试上传。DB（`infra_file_content`，读取取同配置同路径 `id` 最大的一行）与 LOCAL（`basePath` 下的普通文件，先写同目录临时文件 `.upload.{随机}.tmp` 再改名替换；路径规整后必须在 `basePath` 之内；目标文件本身是符号链接或链接链、最终指向 `basePath` 之外的按系统异常，这是 Java 之上的加固，只按词法比较，不解析链接目标路径中间的目录链接，也不防检查与打开之间换链接，`basePath` 内不应有不受信的符号链接，见第 13 节）。S3（AWSSDK.S3 4.1.4.4，`File/Client/S3FileClient.cs`、`S3Http.cs`，`/presigned-url` 的预签名读写照 Java，`X-Amz-Expires` 读回后按差额重签直到恰为请求的秒数）、FTP（FluentFTP 55.1.0，被动模式）、SFTP（SSH.NET 2026.0.1，密码认证）的读写、删除、测试上传接入 `FileClientFactory`；代理只认 `HTTP_PROXY`、`HTTPS_PROXY`、`NO_PROXY` 环境变量，不读 macOS 系统代理；svg、html、xml 上传到 S3 时设 `Content-Disposition: attachment`（Java 流式上传不设，与 Go 一致）。单测是 `ExternalStorageTests`。配置 JSON 照 hutool `toBean` 的转换（数字转字符串按 `BigDecimal#toString`、`Integer` 字段认十六进制与小数截断、`Boolean` 字段认 hutool 的真值表）与 Jackson 输出（`@class` 在前，null 字段照写），`FileClientConfigs` 的规则由 `tests/UnitTests/File/FileProbeTests.cs` 与 Go 同一份 Java 探针（452 条，`File/testdata/java_probe.jsonl`）逐条核对。
  - 类型识别在 `File/FileType`：移植 tika-core 3.3.1 的 `MimeTypes` 检测路径（与 Go `file/filetype` 同一路线），内嵌同一份 `tika-mimetypes.xml`（Apache-2.0，见同目录 `NOTICE`）；`tests/UnitTests/FileType` 用 Go 的同一批 Java 探针用例表逐条核对（内容识别 2210 条、magic 样本 4235 条、文件名 444 条、扩展名 112 条、XML 根元素 100 条，模型转储的 SHA-256 一致），畸形 XML 的已知近似与 Go 第 13 节相同。上传白名单、图片与 `.bin` 的扩展名一致性、补扩展名、路径与文件名校验、`removeUrlQuery`、下载的 `writeAttachment` 响应头照 Java `FileServiceImpl`、`FileTypeUtils`、`HttpUtils`；`FileProbeTests` 与 Go 的 452 条工具函数用例、22243 条「语料 × 文件名」上传与下载用例逐条一致。
  - 下载 `/admin-api/infra/file/{configId}/get/**` 免登录、忽略租户、按路径放行（`[PathPermitAll]`，任意方法都放行，非 GET、HEAD 随后 405）：路径取原始请求 URI 里第一个 `/get/` 之后的部分（去掉查询串），按 `HttpUtils#decodeUrlPath` 解码；文件不存在返回 HTTP 404、空响应体；流式输出，不设 `Content-Length`，不支持 Range；写出途中客户端断开或读取失败时记安全摘要并中止连接。测试上传的图片 `File/erweima.jpg` 取自 Java 资源（MIT，`LICENSE-erweima.txt`），作为嵌入资源进程序集。
  - multipart：`Framework/Web/Multipart` 按 Tomcat 与 Spring 的语义自己解析（解析一次并缓存在请求里）：整个请求 32 MiB、每个部件 16 MiB、表单部件 50 个（第 51 个即失败）、部件头 512 字节、文本字段合计 2 MiB，超限按 400「上传文件过大，请调整后重试」；表单部件按 Tomcat ParameterParser 判定（form-data、name 有值，带 `filename` 参数即文件，含 `filename=""`），文件名按 Spring `ContentDisposition`（`filename*` 优先、RFC 2047 编码字），Spring 解析不了的 Content-Disposition 与未正常结束的请求体按系统异常；检查在认证与租户校验之后、404/405 之前（`SecurityGuardMiddleware` 调 `ServletMultipart.CheckAsync`）。同名的多个 `file` 部分取第一个文件名不为 null 的，多个 `directory` 值逗号连接（Spring `@RequestParam String`）。单测 `MultipartParserTests`。
  - HEAD：GET 动作同时接受 HEAD（`Web/HeadForGetConvention.cs`），同一处理器、同样的权限码与租户规则。`[PermitAll]` 不覆盖 HEAD（Java `getPermitAllUrlsFromAnnotations` 按映射登记的方法放行，GET 映射不含 HEAD），免登录的 GET 接口收到匿名 HEAD 返回未登录；`[PathPermitAll]`（Java 模块 `AuthorizeRequestsCustomizer` 按路径放行）不限方法。与 Go 第 4 节「HEAD」相同。
- **Excel 与外置存储客户端**：Excel 用内置压缩与 XML 接口读写 OOXML，导入时任何一张工作表损坏都整体失败，解压有大小上限（第 12 节）。外置存储用 AWSSDK.S3、FluentFTP、SSH.NET（见「文件」）。
- **操作日志与 API 日志**：操作日志由 Service 用普通方法生成（`Framework/OperateLog` 的记录与差异），最外层在提交成功后同步写入，不用特性加过滤器（Action 级过滤器表达不了内层方法的日志）。API 访问日志用中间件，不改写原请求体，敏感字段按 Java `ApiAccessLogFilter#SANITIZE_KEYS` 递归脱敏，应用日志只记路径，不带查询串。实现：`Framework/ApiLog`（记录、有界队列分发器、按 Jackson 规则的请求体脱敏、Java HashMap 顺序的参数表、入队前截断）与 `Web/ApiLogMiddleware.cs`（CORS 之后、异常处理之前；缓存 JSON 请求体，`/admin-api`、`/app-api` 请求结束后写访问日志）。安全守卫过了租户校验即视为进入 DispatcherServlet（`ApiLogState.EnterDispatcher`），之后经统一响应写出的 CommonResult 才记结果码；之前登录、租户错误按过滤器直接写出，结果码记 0 与空串、没有处理器信息。路由的模块、操作名与 `@ApiAccessLog` 配置来自 `ApiLog/ApiRoutes.g.cs`，由 `python3 dotnet/scripts/gen-apilog-routes.py <Java 根目录>` 从 Java 控制器生成（同 Go `gen_routes.go`），Java 基线变化时重新生成，不手改。不在表里的控制器（代码生成的、使用者新增的）取 `[Tags]`、`[EndpointSummary]` 与 `[ApiAccessLog]`（对应 Java 同名注解），生成的导出接口带 `OperateType.Export`。系统异常由 `ExceptionMiddleware` 写错误日志（租户取当时的租户，切换租户后是访问的租户；访问日志记用户自己的租户）。写入方 `IApiLogWriter` 由 Infra 的 `Logger/ApiLogService.cs` 实现。
- **地区与 IP**：数据文件用 Java 同版本的 `area.csv` 和 IPv4 v2 `ip2region.xdb`，原样内嵌进 `Yudao.Framework`（`Framework/Ip`，来源见同目录 `NOTICE`）。没有用官方 C# binding，照 Go 自己移植 ip2region 2.7.0 `Searcher` 的 `checkIP` 与二分查找；`Integer#parseInt` 的十进制数字按 JDK 17 的 37 段 BMP 数字表，不用 .NET 自带的 Unicode 数据（版本比 JDK 17 新）。`tests/UnitTests/Ip` 与 Go 同一份 Java 实跑结果（196 条）逐条一致。管理端 `/admin-api/system/area/tree`、`get-by-ip` 在 `Module.System/Ip`（只要求登录），IP 不合法时按系统异常；用户 App 的地区树 `/app-api/system/area/tree`（`AppAreaController`，`@PermitAll`，同样要求租户标识，管理员令牌按用户类型不符 403，E2E `test_area_access.test_app_tree_permit_all`、`test_system_ip.test_login_only`）。部门子树每次查库。
- **数据源配置**：照 Go `internal/infra/datasource`。编号 0 是本服务的主库，由 `YUDAO_DATABASE_URL` 转成 `jdbc:mysql://主机:端口/库名`，只保留 `charset`、`timezone` 等白名单参数，不展示密码；保存的配置只用于展示与代码生成选择，本服务不切换数据源。密码按 Java `EncryptTypeHandler`（hutool AES/ECB/PKCS5Padding，写入标准 Base64，读取先认十六进制再按 hutool 宽松 Base64）加密，密钥 `YUDAO_ENCRYPTOR_PASSWORD`（默认同 Java，16、24、32 字节，启动时检查），`tests/UnitTests/DataSource` 与 Go 同一组 hutool 实跑用例一致。连接校验（`DataSource/JdbcConnections`）认 `jdbc:mysql://`（MySqlConnector）、`jdbc:postgresql://`（Npgsql）、`jdbc:opengauss://` 与 `jdbc:kingbase8://`（同样经 Npgsql；openGauss 系账号的口令须按 MD5 保存，默认的 SHA256 认证 Npgsql 不支持）、`jdbc:sqlserver://`（Microsoft.Data.SqlClient），MySQL 与 PostgreSQL 的地址写法、`sslMode`/`useSSL` 与 `sslmode`/`ssl` 的换算、多主机依次尝试与 5 秒总超时同 Go；其它驱动的地址、连不上、认证失败一律「数据源配置不正确」。
- **代码生成**：模板引擎用 Scriban，生成的 C# 要通过编译与格式检查。
  - 实现（`Module.Infra/Codegen`，规则照 Go `internal/infra/codegen`）：11 个 `/admin-api/infra/codegen/*` 接口与权限同 Java。表结构经数据源配置读取，编号 0 用本服务主库的连接，其它数据源每次新建连接（`DataSource/JdbcConnections.OpenAsync`，MySQL 读 `information_schema`，PostgreSQL 读 `pg_catalog`，SQL Server 读 `sys` 目录视图），排除表、类型推导、`CodegenBuilder` 默认值同 Go。`infra_codegen_table`、`infra_codegen_column` 为 `@TenantIgnore`，用 `QueryableNoTenant`、`UpdateableNoTenant`。
  - 模板（`Codegen/Templates/*.tpl`，嵌入资源）统一用 `<% %>` 分隔，加载时转成 Scriban：文字放进 `{%{ }%}` 原样块（紧挨块边界的 `-`、`~` 改成字符串表达式，否则被当作空白控制符），`<%x%>` 换成 `{{x}}`；只含控制语句的行（`if`、`else`、`end`、`for`、赋值、`#` 注释等）去掉行首尾空白与换行，模拟 Velocity 的指令行。渲染开 `StrictVariables`，成员名不改写（`MemberRenamer = m => m.Name`）。`sql.tpl`、`vue3-*.tpl` 由 Go 模板转换，与 Java 9be291b8 的 `codegen/sql/sql.vm`、`codegen/vue3/**` 连同 `prettyCode` 逐字节一致（单测 `Codegen/CodegenTests` 的 56 组夹具对照 Java 实跑 SHA-256，与 Go 同一份 testdata）。
  - 生成的 C# 文件：`dotnet/src/{模块}/{业务}/{类名}DO.cs`、`Dtos.cs`、`Service.cs`、`Controller.cs`、`ErrorCodes.cs`，对应 Java 的 DO、VO、Mapper 与 Service、Controller、错误码，用本仓库的 `TenantQueries`、`PageQueries`、`RequestParam`、`PreAuthorize`，按租户读写，删除写删除人；错误码编号留 TODO，服务注册与 RequiredColumns 由使用者按注释接入。文件顺序：C# 五个文件、`sql/sql.sql`、`index.vue`、表单、API。`scripts/codegen-check.sh` 把 56 组夹具生成的全部 C# 放进只引用 Yudao.Framework 的独立项目，按本仓库的分析器与格式规则构建、格式检查（命名空间加 `.Cnn` 后缀）。
  - 下载按预览的同一组文件打 ZIP（DEFLATE，不含目录项），文件名 `codegen.zip`，经 `FileAttachments.WriteAsync` 写出。
- **社交登录**（`Module.System/Social`，规则照 Go `internal/system/social` 与 Go 第 9 节「社交登录」）：
  - 社交客户端照 `SocialClientController`：按租户；同租户、平台、用户类型唯一（库里多行时按系统异常）；企业微信要 agentId、支付宝小程序要 publicKey；与 Java 一样返回密钥。小程序订阅消息（`send-subscribe-message`）不在范围。
  - 授权：`/admin-api/system/auth/social-auth-redirect`（免登录）只用本租户管理员类型、已启用的社交客户端，state 为 `Guid.ToString("N")`，存 Redis `social_auth_state:{state}` 24 小时，值为「租户:用户类型:平台:社交客户端编号」；`social-login`（免登录）比较一致才原子删除 state（Lua），向平台换码取用户并保存社交用户（按 type + openid 查找，有则更新，否则插入），已绑定时签发令牌并记 101 登录日志，未绑定报 1_002_000_005，同时写 10 分钟的接续记录（`social_auth_continuation:{租户}:{用户类型}:{平台}:{sha256(code\nstate)}`，值为社交用户编号与客户端凭据指纹）。
  - 绑定：账号密码登录带社交参数时，密码与状态通过后先 `GETDEL` 同一 code、state 的接续记录（凭据指纹不一致报授权失败），没有时再向平台换码；个人中心 `/system/social-user/bind` 只换码。平台请求在事务外，事务里锁定用户（本租户、未删除、未停用），删除该社交用户已有的绑定与该用户在同一平台的绑定后插入新绑定。`unbind` 照 Java 删本人在该平台的全部绑定；绑定、解绑、绑定列表按登录用户自己的租户（不随 visit-tenant-id 切换）。
  - 平台请求层 `Social/Provider`：移植 JustAuth 1.16.7 的授权地址（钉钉新版、企业微信扫码、微信开放平台、公众号、Gitee、QQ、微博）与钉钉新版、企业微信、公众号、小程序的换码取用户，不引入第三方 SDK，用 `HttpClient`（`SocketsHttpHandler`：不跟随重定向、不走代理，连接 10 秒、整体 30 秒，响应体上限 8 MiB）。错误、日志、凭据字段过滤与 Go 相同：平台错误只给本地文案与合法的平台错误码，网络错误日志只记固定分类，`raw_token_info`、`raw_user_info` 去掉凭据字段、键按字典序、超过 1024 个字符换成 `{"truncated":true}`。授权地址与 Go 同一份 JustAuth 实跑探针（`tests/UnitTests/Social/testdata/authorize-probe.txt`）逐条一致，换码用内存 `HttpMessageHandler` 与本机回环端口的单测验证，没有连过真实平台。
  - 测试开关 `YUDAO_SOCIAL_API_BASE_OVERRIDE`（默认空）：平台请求改发到 `http://127.0.0.1:端口`（只接受这个形式，Host 头保留平台域名，启动时打一条 WARN）。E2E 的 `run.sh` 先启动本机替身 `e2e/support/social_fake.py`（与 Go 同一份，只实现钉钉新版的换码与取用户，只绑 127.0.0.1 随机端口），再把地址传给服务并以 `E2E_SOCIAL_FAKE_URL` 传给用例。

- **短信**（`Module.System/Sms`，规则照 Go `internal/system/sms` 与 Go 第 9 节「短信」）：
  - 管理端：渠道（`SmsChannelController`，删除前校验没有模板）、模板（校验渠道存在且开启、编码唯一、渠道侧模板，参数名按 `\{(.*?)}` 解析）、测试发送（`send-sms`）与发送日志；四个回调 `/admin-api/system/sms/callback/{aliyun,tencent,huawei,qiniu}` 免登录、忽略租户，请求体上限 2 MiB，华为云、七牛云照 `@RequestBody String` 空体报 400，表单 POST 的请求体按 Spring 先读参数表再重拼（`ServletParameters.FormPostBodyAsync`）。
  - 发送照 `SmsSendServiceImpl`：模板 → 渠道 → 手机号 → 参数；模板或渠道关闭只记 IGNORE 日志；否则写 INIT 日志后由 `SmsSendQueue`（托管服务，停机时等待进行中的发送）在请求之外建客户端并发送，单次 2 分钟；建不出客户端时只记应用日志、日志停在 INIT（同 Java，异常在 try 之外）。渠道与模板每次查库、每次新建客户端。
  - 渠道客户端 `SmsClients.cs`：阿里云（ACS3-HMAC-SHA256）、腾讯云（TC3-HMAC-SHA256）、华为云（SDK-HMAC-SHA256）、七牛云（Qiniu 签名）、钉钉调试机器人，不引入厂商 SDK，共用 `SmsTransport`（`SocketsHttpHandler`：连接 10 秒、整体 30 秒、不跟随重定向、按环境变量走代理，响应体上限 8 MiB）。请求与签名逐字节对照 Java 实测向量（与 Go 同一份）；Hutool JSON 的解析、输出与 getter 语义在 `HutoolJson.cs`，JDK 的 HashMap 顺序、字符串切分、数字与时间解析在 `SmsText.cs`，`tests/UnitTests/Sms` 与 Go 同一份 Java 探针（`testdata/javamap_probe.tsv`）逐条核对；渠道请求只经本机回环的假渠道服务验证，没有连过真实渠道。
  - 验证码照 `SmsCodeServiceImpl`、`SmsCodeRedisDAO`：发送间隔按手机号 + 场景，当日条数、IP 每日与每小时额度用 Redis Lua 原子占用（小时额度不足时归还当日额度），同一手机号的签发串行：10 秒的 Redis 锁 `sms_code_send_lock:{手机号}` 先挡住并发请求，「读最新记录 → 判断间隔与条数 → 写入」整段在持有同名数据库命名锁的读已提交事务里执行（`Framework/Db/DbNamedLock.InLockedTransactionAsync`，做法同 Go `db.WithNamedLock`）：MySQL 在一条不进连接池的独占连接上 `GET_LOCK(SHA1(CONCAT(DATABASE(), ':', 名称)), 0)`（锁名带库名，同一服务器上其它应用库的同名签发互不影响），取锁、读、写与提交都在这条连接上，提交或回滚成功后 `RELEASE_LOCK` 并关闭连接（显式释放后返回时同名锁已可再取；连接断开、回滚失败时锁随会话结束由服务器异步收回，测试按 `NamedLockProbe.WaitReleasedAsync` 等待，不在返回后立即断言）；PostgreSQL 在连接池事务里 `pg_try_advisory_xact_lock(hashtextextended(名称, 0))`，事务结束释放。锁跟随会话、不按时间过期，库端排队或慢查询超过 Redis 租期时后来者取不到它同样报发送过快；连接中途断开时未提交的写入由数据库回滚、锁同时收回，本次签发以数据库错误失败。取锁结果分三态：1 / true 取到，0 / false 锁忙（发送过快），GET_LOCK 返回 NULL（数据库出错）按系统异常，不报发送过快。取 Redis 锁时命令超时或断开，锁可能已经写入，按令牌释放后报错，重试不会误报发送过快。Redis 解锁在写入之后，Redis 故障与命令超时（`RedisTimeoutException` 不是 `RedisException`，按 `Framework/Redis/RedisFailures` 判定）只记警告、照常发送，没删掉的锁由 TTL 收回（`tests/IntegrationTests/SmsCodeIssueTests.cs`）；验证码绑定签发租户，错误次数 5 次。认证接口 `send-sms-code`、`sms-login`（登录日志 103）、`reset-password` 在 `Auth`。范围由 `YUDAO_SMS_CODE_BEGIN`、`YUDAO_SMS_CODE_END` 配置（默认 100000～999999，见第 13 节），其余参数固定为 Java 默认值。

- **邮件**（`Module.System/Mail`，规则照 Go `internal/system/mail` 与 Go 第 9 节「邮件」）：
  - 管理端照 Java 的 `MailAccountController`、`MailTemplateController`、`MailLogController`，路由与权限码同 Go；三张表忽略租户（`QueryableNoTenant`），账号密码明文存取（同 Java）。删除账号前校验没有模板，批量删除不校验存在；模板保存只校验编码唯一（不校验账号），参数名取标题的（可重复）再接内容里标题没有的。日志的 `toMail` 按 Hutool `StrUtil.isNotBlank`（`StringUtils.IsBlank`）决定是否加条件，按 `db.FindInSet` 精确匹配。收件人列按 `StringListTypeHandler` 读取（与租户 `websites` 同一个 `TenantWebsites.Parse`）。
  - 发送照 `MailSendServiceImpl`：模板 → 账号 → 参数 → 收件人。当前管理员的邮箱（按请求租户经 `AdminUserService.GetUserAsync` 读取、不套数据权限）排在收件人最前，非法地址按 Hutool `Validator.isEmail`（`MailTemplateParams.IsEmail`，`[GeneratedRegex]` 非回溯）丢弃，收件、抄送、密送各自去重（`MailAddressSet`：按 `String#equals` 判重、保持首次出现的顺序，同 Java `LinkedHashSet`；列表加哈希集合，名单长度线性，单测 `AddValidIsLinearForLongLists`），没有收件人报 1_002_025_001，这些校验都在写日志之前。`toMails`、`ccMails`、`bccMails` 的 null 成员照通用约定保留（`[KeepNullMembers]` 已是无操作的标记），再被当作非法地址丢弃。模板开启时，单条 INIT 日志自动提交成功后才发布 `MailSendMessage`。由 `SystemModule` 注册的 `MailSendConsumer` 同步接收事件并交给 `MailSendQueue`（托管服务）在请求之外发送，关闭只写 IGNORE，不发布事件。事件不带账号密码，字符串表示只含日志编号。后台读不到账号时只记日志、日志停在 INIT。标题替换参数后按 Java 的替换链反转义实体；正文替换参数后经 `Jsoup.FormatHtml`。
  - SMTP（`MailSmtp.cs`、`MailMessages.cs`，按 Go `smtp.go`、`header.go` 记录的 Hutool 6.0.0-M22 + Angus Mail 2.0.5 实跑行为独立实现）：
    - `TcpClient` + `SslStream`，不引入 SMTP 库（`System.Net.Mail.SmtpClient` 不支持隐式 TLS，也给不出分步时限与失败分类；MailKit 未引入）。`sslEnable` 为隐式 TLS，只开 `starttlsEnable` 时服务端声明才升级，TLS 1.2 起、校验证书链与主机名（系统信任库；测试经 `MailSmtpOptions.TrustedRoots` 追加根证书：系统信任库始终有效，链按系统信任库校验失败时才改用这些根重建，主机名不符在任何配置下都拒绝。单测 `TrustedRootDoesNotBypassHostName` 在隐式 TLS 与 STARTTLS 两种配置下对照：本机受信根签发、主机名匹配的证书正常认证；同一根签发、只含 `mail.example.com` 的证书在隐式 TLS 下报「SMTP 连接失败：服务器证书校验失败」、在 STARTTLS 下报「SMTP STARTTLS 失败：服务器证书校验失败」，都不发认证与 MAIL）。校验主机名同固定 Java：Angus Mail 2.0.5 `SocketFetcher#configureSSLSocket` 读 `mail.smtp.ssl.checkserveridentity` 时默认 true，按 LDAPS 规则校验，隐式 TLS 与 STARTTLS 都经它；Java 9be291b8 的 `MailSendServiceImpl#buildMailAccount` 只设发件人、认证、用户名密码、主机端口、`sslEnable`、`starttlsEnable` 与 `timeout`，Hutool 6.0.0-M22 `MailAccount#getSmtpProps` 新建属性表、只并入未设置的自定义属性，项目配置里也没有 `mail.smtp.*`，所以没有覆盖。信任库不同：Java 为 JDK 默认信任库。
    - 认证、账号回退、RCPT 顺序、折行宽度 76、每步按账号 `timeout`（0 时 60 秒）限时、整次 10 分钟上限、QUIT 最多等 5 秒、Message-ID 与 `send_exception` 的写法都同 Go。按步截止（截止时间在该步开始时定下，步内的底层读写只用剩下的时间，读到数据不重新计时）是两边共同的做法，步骤的划分不同，以各自源码为准：.NET 在每次 `Session.BeginStep` 开一步，即 TCP 连接、每次 TLS 握手（隐式 TLS 与 STARTTLS 升级）、问候、每一条命令（写出与它的整条应答，含多行续行；EHLO 失败后的 HELO、STARTTLS 后重发的 EHLO、AUTH LOGIN 的用户名与密码、DATA 命令各算一条）、正文（写出与结束应答）；Go `smtp.go` 在每次调用 net/smtp 前设一次连接 deadline，隐式 TLS 握手与问候共用一个，`Hello`（含 HELO 回退）、`StartTLS`（命令、握手与重发 EHLO）、`Auth`（认证的全部往返）、`Mail`、每个 `Rcpt` 各一个，`Data` 从 DATA 命令到正文写完、收到结束应答共用一个，TCP 连接用 `net.Dialer` 的 Timeout。所以多次往返的认证与 DATA 在 .NET 上每段各有完整的单步时限，在 Go 上共用一个。整次上限取 10 分钟与单步时限中较大的一个：管理端只收 0～65535 毫秒（同 Java `@Max(65535)`），所以经接口保存的账号总是 10 分钟；直接写进库的值超过 600000 毫秒时总时限随之放大，单独一步就能用满。库里的负数按 0 处理（60 秒）。时钟可替换（`MailSmtpOptions.Time`），单测用手动推进的时钟对本机 SMTP 证明这三点（`StepDeadlineDoesNotRestartOnRead`、`AccountTimeoutBoundsGreeting`、`OverallLimitWithMaximumAccountTimeout`），连同正常投递后发 QUIT、超时后不发 QUIT 直接关闭；推进时机按服务端停住的位置与客户端此时等待中的计时器选（`ManualTime.WaitForPendingTimerAsync`），不按计时器的创建序号，因为每次底层读写各建一个计时器，一条应答读几次取决于 TCP 分段。
    - 应答逐行读：单行不超过 4096 字节，一条应答（含多行续行）最多 100 行、累计 64 KiB（`MailSmtpOptions.MaxReplyLines`、`MaxReplyBytes`，单测用小限额），超出时不再读后续的行，按「服务器应答无法解析」失败并关闭连接；只有 EHLO 保留各行文字（解析扩展），其它命令与 QUIT 只留应答码。
    - 停止服务时 `MailSendQueue` 先封闭入队（之后的 `Run` 不派发，记警告，日志保持 INIT；释放后同样），再等后台发送，到主机停止时限后取消仍在进行的发送（关闭连接，日志保持 INIT），再最多等 1 秒。
  - `Jsoup*.cs` 由 Go `jsoup.go` 翻译（Jsoup 1.24.1，MIT），实体表来自 Go 标准库 `html`（BSD），邮箱正则取自 Hutool 5.8.48（木兰宽松许可证第 2 版），来源与许可全文在 `Mail/NOTICE`。单测 `tests/UnitTests/Mail`：Jsoup 8743 条与 Hutool `isEmail` 5039 条 Java 实跑样本（与 Go 同一份 testdata）逐条一致，SMTP 对进程内假服务端覆盖认证机制、STARTTLS、隐式 TLS、证书校验、各阶段失败、超时、取消与 QUIT 收尾，以及多行应答在小限额下恰好到达上限通过、多 1 行或 1 字节失败，无休止续行（问候、EHLO、MAIL 短行与长行）按默认上限很快失败、QUIT 超限不影响结果，停止与释放后的派发不执行（`MultiLineReplyLimits`、`EndlessContinuationFailsFast`、`SendQueueClosedAfterStop`）。
- **Redis 监控**（`Module.Infra/Redis`）：StackExchange.Redis 把 INFO 算作管理命令，监控经 `Framework/Redis/RedisAdminConnection` 另建一条开启 `AllowAdmin` 的连接，共用连接不开管理模式。它默认走 RESP3，INFO 回的 verbatim string 带 `txt:` 前缀，解析前去掉。输出顺序按 `Framework/Common/Util/PropertiesUtils`（JDK `Properties#load` 与 `ConcurrentHashMap` 的遍历顺序）。

## 10. 测试

- 单测和第 3 节的依赖检查放在单测项目里，不连数据库。校验、数据范围计算、序列化、验证码判定这些纯逻辑在这里测。
- 真库集成测试放在独立的集成测试项目里，HTTP 层用 `WebApplicationFactory`，连接专用的 MySQL 或 PostgreSQL 和 Redis。只读取显式提供的专用库连接配置，缺少时报错退出，不回退到其它库。只跑单测项目时不报告集成测试通过。数据库不用内存替身，不指向开发库或生产库。
- 覆盖要求同 Go 第 10 节：带租户的表至少一个两租户用例；数据范围覆盖五种取值；Controller 测试断言 HTTP 状态、`code` 和 `msg`，至少包含一个单字段校验失败和一个无权限；事务测试覆盖提交后才派发、回滚时没有成功日志和推送。
- PostgreSQL 与 Go 一样由 HTTP E2E 验收：`e2e/dotnet/run.sh --db postgresql` 新建专用 PostgreSQL 容器跑同一批用例，用例里按 MySQL 写的 SQL 由 `e2e_support.run_sql` 改写（规则同 `e2e/go`），只在记录的方言差异处（第 13 节「PostgreSQL 主库的差异」）按 `is_postgres()` 分支断言。真库集成测试项目的全部类也在两种库上跑同一批用例（`TESTDB_DB_KIND=postgresql scripts/integration-test.sh`），不按方言跳过：用例里按 MySQL 写的造数与核对 SQL 经 `ServerFixture.Sql`（`TestSql`，规则同 `e2e_support.postgres_sql`：`b'0'`/`b'1'`、`NOW()`、`IFNULL`、`GROUP_CONCAT`、`列 + 0`，不带 `id` 的 INSERT 按 Java `@KeySequence` 补 `nextval('表_seq')`）改写，`AdminSeed.InsertAsync` 在 PostgreSQL 上 `RETURNING id`；参数类型由用例给对（可空的 bigint、时间列按类型传参，PostgreSQL 不把 text 参数隐式转成 bigint、timestamp）；MySQL 专有的系统视图（`information_schema.PROCESSLIST`）在用例里按方言换成 `pg_stat_activity`。只在记录的方言契约处分支断言：请求带 `id` 的创建、库生成编号的 JSON 形式（`AdminSeed.AssertJavaLong` 按值判定数字或字符串）、驱动异常摘要。实际取到的编号写进运行目录的 `evidence.log`。汇报写明是否实跑；没有实跑记录不声明支持。
- E2E 按根规范第 6 节：共用的 HTTP 黑盒用例、断言和夹具在仓库根 `e2e/`（用例在 `e2e/tests/`，夹具在 `e2e/support/`），`e2e/dotnet/` 只放发布、启动、就绪检查和 .NET 专属的用例或夹具，有需要时才建。每轮独立起库。服务要能监听 `127.0.0.1` 的随机端口，并在日志里输出实际地址。
- 汇报按四层分开写：单测、真库集成、HTTP E2E、Vue3 浏览器，每层写明实际连接的数据库和配置。

## 11. 验收命令

在 `dotnet/` 下执行。SDK 装在本目录 `.dotnet/`（`scripts/install-sdk.sh` 按 `global.json` 安装），`scripts/dotnet.sh` 把 CLI 家目录与 NuGet 缓存放在本目录，不写用户全局配置。

### 静态检查与单元测试

```bash
scripts/install-sdk.sh                                    # 首次
scripts/dotnet.sh format Yudao.sln --verify-no-changes
scripts/dotnet.sh build Yudao.sln                         # 警告视为错误，含异步分析器
scripts/dotnet.sh test --project tests/UnitTests          # 单测与依赖检查，不连库
scripts/codegen-check.sh                                  # 代码生成的 C# 编译与格式检查，先 build
scripts/testdb-selftest.sh                                # testdb.sh 导入后脚本的读取与核对，不启动容器
```

测试运行器是 Microsoft.Testing.Platform（`global.json` 的 `test.runner`），所以 `dotnet test` 用 `--project` 指定项目。不在解决方案根直接跑 `dotnet test`，它会连带运行集成测试项目。

### 集成测试

```bash
scripts/integration-test.sh                               # 新建专用 MySQL、Redis 后运行 tests/IntegrationTests
TESTDB_DB_KIND=postgresql scripts/integration-test.sh     # 同一批用例换 PostgreSQL
TESTDB_DB_KIND=sqlserver scripts/integration-test.sh      # 同一批用例换 SQL Server 2019（官方镜像只有 amd64）
scripts/mq-test.sh                                        # RabbitMQ、RocketMQ 的发布时限与断线恢复
```

- 集成测试只读 `YUDAO_IT_DATABASE_URL`、`YUDAO_IT_REDIS_URL`，缺少时失败，不回落到其它库。`scripts/testdb.sh` 新建随机端口、随机凭据的容器，结束时删除。
- 日志在 `artifacts/integration/` 下按轮次分目录，可用 `YUDAO_IT_RUN_DIR` 指定，相对路径按当前目录解析。`AdminSeed.Evidence` 写的 `evidence.log`、预览不一致时写的 `codegen-date/`、`codegen-num/` 都在运行目录里。重复使用同一个显式目录时，旧内容整体移进 `prior-*`，不混进本轮。直接运行 `dotnet test` 时不设这个变量就不记证据。
- 集成测试类共用同一个库和种子账号，按程序集串行运行（`ServerFixture.cs` 的 `CollectionBehavior`）。

### HTTP E2E

统一入口是仓库根的 `e2e/run.sh dotnet`，规则见 [e2e/AGENTS.md](../e2e/AGENTS.md)。.NET 的启动脚本是 `e2e/dotnet/run.sh`，发布服务、新建专用库，再起三个验证码实例。在仓库根运行：

```bash
e2e/run.sh dotnet --db mysql
e2e/run.sh dotnet --db postgresql
e2e/run.sh dotnet --native test_token_deploy --db postgresql   # 专属用例：令牌序列的部署校准
e2e/run.sh dotnet --server-env YUDAO_SSE_ENABLE=true --server-env YUDAO_SSE_HEARTBEAT_INTERVAL=1s
```

- `--db` 可选值以 `--help` 为准，现在不能选 SQL Server。
- 每轮另起本机社交平台替身，服务经 `YUDAO_SOCIAL_API_BASE_OVERRIDE` 访问它（第 9 节「社交登录」），`--server-env` 不能覆盖这个变量。`--server-env YUDAO_CAPTCHA_ENABLE=false` 时用例按关闭验证码断言。
- `test_infra_sse.py` 按服务是否开启 SSE 只跑对应的一组，默认跑关闭组。改动推送时两轮都跑。

## 12. 选型依据与待定事项

选型依据：

- 调度不用 Quartz.NET：对 9740 条 Quartz 2.5.2 实跑样本，4.10.0 有 614 条不一致，3.22.14 有 228 条不一致，`W`/`LW`、夏令时附近与范围写法都有差异。
- 数据访问不用 EF Core（所选 MySQL provider 跟不上 EF Core 10），也不用 Dapper（动态条件和多种方言都要手写）。
- Excel 不用 MiniExcel、ClosedXML：两库都没有解压上限；ClosedXML 读大表占用内存约为流式读取的十几倍，数值只写 15 位有效数字；MiniExcel 没有表头字体与加粗的接口。自写方案用共享字符串、空值不写单元格、日期格式码 `yyyy\-mm\-dd\ hh:mm:ss`。
- Excel 读取上限：先按 zip 中央目录预检（条目不超过 1000、中央目录不超过 4 MiB，拒绝 zip64、多卷、加密、非 stored/deflate 与重名条目），边解压边计数（实际解压总量不超过 256 MiB，超过 100 KiB 的条目压缩比不超过 100），每张表不超过 1,048,576 行，单元格总数不超过 5,000,000。XML 禁 DTD 严格解析。
- 外置存储：AWSSDK 的错误码能区分凭据错误与对象不存在，Minio 客户端不能。FluentFTP 在被动模式返回内网地址时改连控制连接地址，重复删除报 550。SSH.NET 不能递归建目录，重复删除报路径不存在。
- 邮件不用 `System.Net.Mail.SmtpClient`（不支持隐式 TLS，给不出分步时限与失败分类），也不引入 MailKit。

待定：

- 浏览器 E2E 工具未选定。
- 非字符串字段的 LIKE 条件要不要在 PostgreSQL 上改成按文本匹配，等用户决定（第 13 节「代码生成的差异」）。
- 生成页面有两处与 Java 相同的界面缺陷（第 13 节「代码生成的差异」），要修应改共用模板或 Java 契约，不在 .NET 单独放宽。
- `create_ip` 列宽 15 放不下 IPv6，Java 同样写库失败；`X-Forwarded-For` 取值与代理部署边界未与 Java 对照。

## 13. 与 Java 的差异

### 登录与请求体

- JSON 请求体上限 32 MiB，超出返回 400「请求体过大，请调整后重试」（家族统一）；Java 没有同值的限制。
- 请求体集合字段的 `null` 成员照 Java 保留：元素类型能表示 null 的（`List<string>`、`long?` 等）保留 `null` 成员、由接口照 Java 处理；只有元素是不可空值类型（`List<long>` 一类）时按系统异常，`""` 成员同理。各字段的 Java 结果：套餐 `menuIds`、角色 `dataScopeDeptIds`（先校验角色 1002002000、1002002003）把 `null` 写进 JSON 列（`[1,null]`，null 按 HashSet 0 号桶排在前面）；`assign-role-menu` 的 `menuIds` 按租户菜单过滤时去掉 `null`（套餐本身含 `null` 时插入 `menu_id` 为 NULL 失败、事务回滚）；`assign-user-role` 的 `roleIds` 含 `null` 时整体按系统异常且不写库；租户 `websites` 的 `null` 成员按 StringListTypeHandler 写成文本 `null`；OAuth2 客户端的六个列表列保留 `null`（`redirectUris` 逐个校验，`null` 与空串报「重定向的 URI 不能为空」）；邮件的 `toMails`、`ccMails`、`bccMails` 按 `Validator.isEmail` 丢弃 `null`。单测 `JavaSemanticsTests`、`JsonBodyBoxedTests`，集成 `ReviewRegressionHttpTests.RoleDataScopeValidatesRoleBeforeNullMembers`、`TenantHttpTests`，E2E `test_system_admin.WireTest` 覆盖。
- 请求体的 `LocalDateTime` 字段（如租户 `expireTime`）照 yudao `TimestampLocalDateTimeDeserializer`：空白为 `null`，`-?\d+` 按配置时区的毫秒时间戳，含 `T` 按 ISO_DATE_TIME（带偏移时换算到配置时区）。其余文本只认 Hutool `DateUtil.parse` 的常用格式子集（与 Go 相同）：`yyyy-MM-dd HH:mm:ss`、`yyyy-MM-dd HH:mm`、`yyyy-MM-dd`、`yyyy/MM/dd HH:mm:ss`、`yyyy/MM/dd`；Hutool 能解析的其它写法（如带毫秒、中文日期）这里按系统异常。ISO 年份只认 4 位；照 ISO_DATE_TIME 认偏移后的 `[区域ID]`（只有区域没有偏移失败，偏移优先、区域不参与换算，区域名区分大小写，未知区域按系统异常；区域取系统 tzdata），日期与时间之间的 `t` 不区分大小写（进 ISO 分支仍看文本里有没有大写 `T`）；小数秒截到 100 纳秒；超出 .NET 年份 1～9999 的时间戳按系统异常（Java 能解析，写库时同样失败）。单测 `JsonBodyDateTimeTests` 覆盖。
- 登录日志的用户名、IP、User-Agent 与 `system_users.login_ip` 不截断，超出列宽时与 Java 一样写库失败。
- 注册与扫码登录照 Java（`Auth/AuthService`、`AuthQrcodeService`，E2E `test_auth_register_qrcode.py`）：注册开关经 Infra 的 `Api/ConfigApi.cs`（`IConfigApi`，同 Java `ConfigApi`，不看是否可见）读取，值必须正好是 `true`；账号额度按租户计数（匿名请求没有数据权限）；没有事务、没有操作日志；验证码不通过报 1_002_000_008、不写登录日志。二维码的 Redis Hash、三段 Lua 与 Java `AdminAuthQrcodeRedisDAO` 相同，编号与凭证用 `Guid.NewGuid().ToString("N")`（同为 32 位小写十六进制随机串，Java 为 hutool simpleUUID）。
- 多个字段同时校验失败时按 DTO 属性声明顺序取第一个（第 4 节），同一字段违反多个约束时按特性声明顺序取第一个；Java 两种情况都不保证顺序。
- 修改、删除站内信、短信、邮件模板时不解析库里原来的 `params`，内容已损坏的模板仍能改、能删。Java 先整行读出再改，读到损坏的 `params` 按系统异常（读源码得出）。
- 验证码的一级挑战与二级票据都用 `GETDEL` 原子取出（第 8 节），Java AJ-Captcha 先读后删，并发下可能多次通过。
- 验证码的 token 只接受本服务生成的 32 位小写十六进制，Java 不查 token 格式。文字点选照 Java 按挑战的点逐个比较：多交的点忽略；先遇到错的点返回 6111；前面都对、比到缺少的点时按系统异常，挑战作废（Java 实跑）。
- `tenant-id`、`visit-tenant-id` 不是十进制 Long 时按未传处理。Java 对 `0x10`、`1.0`、`1e2`、`1L` 和超出 Long 的 `tenant-id` 返回 HTTP 500，响应体是 401「账号未登录」（实跑）；`visit-tenant-id` 没有实跑。
- 刷新令牌不属于请求租户、用户已删除或已停用时返回「无效的刷新令牌」；Java 前两种在构建用户信息时空指针返回系统异常，用户停用但刷新令牌还在时照常签发。
- 登出不属于请求租户的令牌时不删除、不记日志，照常返回成功。并发登出同一令牌时，只有真正删掉这一行的请求记登出日志；Java 都记（按源码判断，没有实跑）。

### System 管理端

- 管理侧按名称、编码查重（部门、岗位、字典、菜单、角色、参数配置、租户名称、套餐名称、用户的账号、手机、邮箱、OAuth2 客户端、通知模板编码、社交客户端）照 Java `BaseMapperX#selectOne`：库里已有多行时按系统异常（`System/Dal/SelectOneQueries.cs`）。
- 操作日志在事务提交后同步写入（失败只记应用日志，不影响业务结果）；Java 由 mzt-biz-log 在方法返回后异步写入。差异文案按 mzt-biz-log 默认模板与 Java 属性名字母序。Java 的 `updateRole` 没有事务，这里校验与更新在一个事务里。
- 操作日志的 `creator`、`updater` 写操作人，各列原样写入、不截断。超过列宽时写库失败，只丢这条日志，业务结果不受影响。都同 Java，`RolePermissionHttpTests.OversizedUserAgentLosesOnlyTheOperateLog` 覆盖超长的 `user_agent`。
- 角色菜单授权在 READ COMMITTED 事务里对租户行、套餐行加共享锁后再过滤与写入（与 Go 一致），Java 在事务外过滤。
- 不实现角色、菜单、权限、用户角色的缓存，每次查库，所以授权和数据范围修改立即生效；Java 依赖 `@CacheEvict`。
- 用户：吊销令牌时删除的访问令牌、刷新令牌、授权码补更新人（Java `deleteById(id)` 不补）；`@InDict` 每次查库，没有 Java 的 1 分钟本地缓存；个人资料修改不发 `AdminUserProfileUpdateMessage`（没有订阅方）。`update` 请求不带 `id` 时同 Java：`nickname` 或 `avatar` 不为 null 按系统异常、不写库；否则返回成功、不改用户行，带 `postIds` 时每次请求都插入 `user_id` 为 0 的岗位关联（Java 实跑）。`delete-list` 含 `null` 成员时在删除前按系统异常返回，不写库（Java 删除后在 `@CacheEvict` 键为 null 时失败并回滚，结果相同）。
- 租户与套餐：套餐改菜单（套餐行写锁）、租户修改（租户行写锁，原、新套餐行按编号升序共享锁）、创建租户（套餐行共享锁）都在事务里加锁，前两者用 READ COMMITTED（与 Go 一致）；Java 默认隔离级别且不加锁。套餐 `menuIds` 的 `null` 成员照 Java 存进 JSON 列（见上文 null 成员一条）。创建租户时角色、用户的「创建」操作日志在整个事务提交后写在新租户下，回滚时都不写。
- `@Email` 的域名正则把 Java 的占有量词改写成等价的原子组（.NET 不支持占有量词），单测 `ValidationAttributesTests` 覆盖。国际化域名用 `IdnMapping` 转成 ASCII 再判断长度，Java 用 `IDN.toASCII`；未分配字符、从右到左文字混排等边界写法的取舍可能不同，没有逐条对照。
- 用户 `update` 的目标在数据范围外时照 Java：带范围的 UPDATE 不改用户行，岗位关联照常改、记操作日志，接口返回成功。保留一处安全收紧：`delete-list` 只对实际删除到的用户清理角色与岗位关联（令牌本来就只吊销删到的用户），范围外的用户不受影响（Java 对请求里的全部编号清理角色与岗位；E2E 没有范围外批删的用例）。`UserHttpTests.DataScopeTenantsAndAccountCount` 覆盖。
- 套餐删除（单个与批量）在 READ COMMITTED 事务里先对套餐行加写锁（批量按编号升序），再查是否有租户在用、只删锁住的行；建租户、改租户对套餐行加共享锁，所以并发建租户或换套餐不会留下指向已删除套餐的租户。Java 不加锁（同源竞态）。等锁时请求占着一个连接，最长到 MySQL `innodb_lock_wait_timeout`（默认 50 秒）后按系统异常返回，只有管理员能触发。`ReviewRegressionHttpTests.PackageDeleteWaitsForInFlightTenantAndRechecksUsage`、`PackageDeleteListWaitsForInFlightTenantAndRejectsWholeBatch` 与单连接池用例覆盖。
- 库里 JSON 集合列（套餐 `menu_ids`、角色 `data_scope_dept_ids`、用户 `post_ids`）的 null 成员（历史数据或照 Java 新写入的）：响应照 Java HashSet 输出 `null`（排在 0 号桶）；授权、岗位查询用去掉 null 的投影；自定义数据范围的部门含 null 且不是「全部」时照 Java 的拆箱失败按系统异常。套餐改菜单时旧值含 null 与新值不相等，照 Java 重新同步各租户角色。`ReviewRegressionHttpTests.HistoricalNullMembersAreKeptInResponses` 覆盖。

### Excel

- `Framework/Excel` 手写 OOXML（各模块 `*Excel.cs` 定义列）：15 个 `export-excel`（System 的 user、tenant、login-log、operate-log、sms-template、sms-log、post、role、dict-data、dict-type，Infra 的 config、job、job-log、api-access-log、api-error-log）与用户 `get-import-template`（不要权限）、`import`（`system:user:import`）照 Java Controller 的权限与校验；查询条件照分页校验后把 `pageSize` 改成 -1 全量导出（Role 导出要校验，Config 导出 `Validate = false` 同 Java 不带 `@Valid`），`dict-type/export-excel` 的权限照 Java 用 `system:dict:query`。与 Java 的差异：
  - 只读写 xlsx，非 xlsx 内容按系统异常；导入前按 zip 中央目录预检与解压上限（第 12 节）。
  - 导出的字典标签只在请求内缓存，没有 Java 的 1 分钟全局缓存；响应不设置 `Content-Type` 与 `Content-Disposition`（Java 写出后设置头时响应已提交）。
  - 导入多条校验违规按属性声明顺序、再按特性顺序用 `, ` 连接（`BeanValidator`，「属性: 文案」），Hibernate 多条时顺序不定，单条一致；属性已有违规时仍执行 `IValidatableObject`，新增场景密码为空同时报 `password` 与 `passwordValid`。
  - 导入新用户 `status` 为空取开启（Java 取列默认值），`post_ids` 写 `[]`，不检查账号额度、不查岗位；`nickname` 为空时 NOT NULL 写库失败，整批回滚按系统异常（同 Java）。按账号查已有用户与更新受部门数据权限约束，范围外的已有用户走插入分支、可能撞唯一索引。
  - 用户导入缺少 `file` 部件（含请求体不是 multipart）时按系统异常，同 Java。先后不同：Java 解析参数早于权限判断，没有权限时也按系统异常（实跑）；这里先判断权限，按源码返回 403，没有用例。
  - 单测 `tests/UnitTests/Excel`（表头、列数、单元格类型、字典标签、模板与导入解析），导入的逐行结果由 E2E `test_excel.py` 覆盖。

### 请求参数、异常处理与 API 日志

- API 日志（`tests/UnitTests/ApiLog/ApiLogTests.cs`、`tests/IntegrationTests/ApiLogHttpTests.cs`、`e2e/tests/test_infra_apilog.py` 覆盖）：两种日志都在请求之外由有界队列（10000 条、8 个写入任务）异步写入，队列满时丢弃并记警告，Java 为无界队列（与 Go 一致）。参数配置创建与修改不记 `value`，社交与 OAuth2 客户端不记密钥等家族约定多删的键与 Go 第 13 节相同。错误日志的异常列按 .NET 填写：`exception_name` 为类型全名，`exception_message` 与根因为安全摘要（见下面「API 日志的家族防御取舍」，根因取 InnerException 链最后一个），`exception_stack_trace` 为不含消息的异常链与调用栈，截到 3000 个码元，类、文件、方法、行取异常栈第一帧（async 状态机与 lambda 换成外层类型与方法名，没有 PDB 时文件为空、行号 0）。`trace_id` 为空串（Java 没有接 SkyWalking 时同样为空）。`request_params`、`result_msg` 照 Java 截到 8000、512 个码元。其余列超出列宽时不截断，入队前只换成写库结果相同的有界值，请求方控制的列超宽时整行写库失败（见下面「API 日志的家族防御取舍」，与 Go 一致）。请求体脱敏按 .NET UTF-8 解码（非法字节换成 U+FFFD，与 Java 的替换规则在个别非法序列上可能不同）；`Double#toString` 取最短十进制，JDK 17 个别值（如 1e23）不同，与 Go 相同。导出见上文「Excel」一节。
- 异常处理补 Java `GlobalExceptionHandler` 的两处兜底：`ServiceException` 的码为成功码 0 时按 500「系统异常」返回；外层异常的直接原因是 `ServiceException` 时按该业务错误返回，不记错误日志。单测 `ExceptionMiddlewareTests` 覆盖。
- API 日志分发器（单测 `ApiLogDispatcherTests` 覆盖）：队列满时的丢弃告警每 10 秒最多一条，带上这段时间丢弃的条数；停止后提交的日志直接丢弃，不算队列满、不告警。错误日志的 `exception_message` 与根因各按 64 KB 保留，队列满载时最坏占用较大内存，这是已知取舍。
- API 日志的家族防御取舍（只会比 Java 少记敏感内容、多保留审计记录；`ApiLogDefenseTests`、`ApiLogHttpTests`、`e2e/tests/test_infra_apilog.py` 用合成值覆盖）：
  - 异常安全摘要：错误日志的 `exception_message`、`exception_root_cause_message` 只记异常类型简称，MySQL 驱动异常另记错误号、错误名与 SQLSTATE（如 `MySqlException: MySQL 1406 DataTooLong SQLSTATE 22001`），自己构造、文案写死并经 `Common/Exceptions/SafeMessage.Mark` 标记的异常记「类型简称: 文案」（如文件登记地址无法解析的 `FormatException: 文件 URL 无法解析`，E2E `test_unparsable_file_url_error_hides_url`）；`exception_stack_trace` 记由外到内每层的类型全名与调用栈，不含消息原文；异常类、文件、方法、行照旧。Java 记消息原文（hutool `getMessage`、`getRootCauseMessage`），消息里可能带请求值、SQL 参数或驱动回显的数据（如 `Duplicate entry '…'`）。应用日志（异常中间件、API 日志与操作日志的写入失败、日志组装失败、访问令牌的 Redis 缓存与复核失败）记同一份安全文本，不记异常对象：StackExchange.Redis 默认在超时等消息里带命令的键，即 `oauth2_access_token:{令牌}`。`ErrorLogTextHasNoSqlParameterValues` 以超长 `remark` 的写库失败实跑核对，单测 `OperateLogDispatcherTests` 用合成值核对操作日志。已知边界：响应已经开始写出之后再抛出的异常不经异常中间件，由 ASP.NET Core Hosting 按 Error 级别记完整异常对象。会走到这里的主要是流式输出，也包括写错误响应本身失败（多为客户端已断开）；文件下载在写出途中出错时自己记安全文本并中止连接，不抛给 Hosting（第 9 节）。
  - 敏感键归一：参数表与 JSON 体（任意层）的键按 `[`、`]`、`.` 拆段，每段去掉 `_`、`-`、空白后不分大小写比较，任何一段命中默认键或处理器的 `sanitizeKeys` 就删除（覆盖 `Password`、`password[]`、`user.password`、`refresh-token`、`ACCESS_TOKEN` 等别名）；Java 按原名区分大小写比较。
  - 请求方控制的列（`request_method`、`request_url`、`user_ip`、`user_agent`）超出列宽时与 Java、Go 一样整行写库失败（入队前只把超长值换成有界的「前缀加首个非空白字符」，写库结果不变；超出部分全是 MySQL 会忽略的结尾空格时照写）。异常类型、位置、消息列仍按 Go 的写库结果处理。单测 `ApiLogDefenseTests.RequestControlledColumnsFollowMySqlWriteResult` 覆盖。
  - 下游抛出未处理异常（响应已开始或客户端断开）时照 Java `ApiAccessLogFilter` 的 `catch` 写访问日志（结果码 500，结果信息取根因的安全摘要）再抛出原异常；采集参数表失败时按空参数表记录、不影响请求。
- 请求参数（`@RequestParam`、查询对象、`ServletParameters`）与 API 日志的参数表用同一视图：查询串在前，再接表单体；表单体在 POST 与 PUT、PATCH、DELETE 的 `application/x-www-form-urlencoded`（Spring Boot 默认开启的 `FormContentFilter`）以及任意方法的 multipart 时读取，与 Java 一致。JSON 体不算请求参数。`ReviewRegressionHttpTests.FormBodyParamsOnPutAndDelete`、E2E `test_update_status_reads_put_form` 与单测 `FormBodyTests`（各方法与内容类型的真值表、PATCH）覆盖。表单体超出 ASP.NET Core 默认上限（1024 个键、键长 2048、单值 4 MiB）时读取失败：ASP.NET 表单值提供器报错，按 400「请求参数不正确:Failed to read the request form. …」返回（带框架原文，Java 不会出现这条），访问日志的参数表只记查询串（`ApiLogHttpTests.FormOverLimitAndIllegalPercentEncoding`）。Java 一侧按方法不同：PUT、PATCH、DELETE 由 Spring `FormContentFilter` 解析，没有键数上限；POST 由 Tomcat 解析，受 Connector `maxParameterCount` 限制（默认值随 Tomcat 小版本变化，未核实）。非法的百分号编码 .NET 原样保留（同一用例），Java `URLDecoder` 会抛异常，Java 侧的响应没有实跑对照。
- 错误日志处理状态把「未处理」放进 UPDATE 条件，并发处理同一条时只有一个成功、另一个报「API 错误日志已处理」；Java 先查后写（同源竞态）。`ReviewRegressionHttpTests.ErrorLogProcessStatusUpdateIsConditional` 用行锁构造先查后写的交错核对。这条的每次匹配都会改值，不受行数语义影响；连接串显式写 `UseAffectedRows=false` 钉死 MySqlConnector 的默认值（UPDATE 返回匹配行数，同 Connector/J 默认），依赖行数的条件更新因此与 Java 一致（单测 `DbFactoryTests` 只核对连接串，行数语义由 E2E 的重复禁用用例间接覆盖）。
- 业务写入链（Service 与 Repository 的写操作，含文件上传、测试上传与删除）不接收请求取消信号；`RequestAborted` 只用在读取类的步骤（读请求体与表单、认证、权限与租户校验、验证码与租户公开查询、写响应、文件下载）。客户端断开后，已进入 Service 的写操作照常提交，提交后的清缓存与操作日志照常执行，按 Tomcat 默认行为（不因客户端断开中断处理）判断，没有对 Java 实跑。API 日志分发器停止时不补报限频窗口里压掉的丢弃条数。
- 事务没有指定隔离级别时，Java 不下发，跟随数据库的默认级别；.NET 的级别是固定的：MySqlConnector 用 REPEATABLE READ，Npgsql 用 READ COMMITTED，OceanBase 由 `DbFactory` 改用 READ COMMITTED（第 7 节）。部署方改过数据库默认级别时两者才不同，例如 MySQL、MariaDB 的默认改成 READ COMMITTED 后，.NET 仍用可重复读，事务里的普通查询看不到首次查询之后别的事务提交的行。影响所有不指定级别的事务，指定了级别的不受影响。依据是 MySqlConnector 2.6.2、Npgsql 10.0.4 的源码，单测 `OceanBaseTests.DefaultIsolationLevel` 核对了 MySQL 协议下发的语句；没有在改过默认级别的库上实跑。

### 文件

- 主配置切换、配置单删与批删照 Java 不加锁：切换在默认隔离级别的事务里先校验、再全部置为非主配置、最后设目标，不看更新行数；单删、批删没有事务。所以切换与删除并发时，可能没有主配置，或删掉刚被设为主配置的行。批删先校验读到的全部行（含主配置保护）再删，任一不通过整批不删；不存在的编号忽略。
- 存储器的内容与文件记录分两步提交，没有事务（同 Java）。文件批删按编号升序逐个校验路径、取存储器、删内容，最后一次删全部记录；中途出错时前面的内容已删、不恢复，记录全部保留。Java 的 `selectByIds` 没有指定顺序。
- 文件客户端照 Java `FileClientFactoryImpl` 按配置编号留在进程内、不移除：配置删除后，本进程用过的仍能下载（含匿名下载）、删除文件，没用过的（含重启后）按系统异常。只改 `storage` 时仍用原存储器；再按新类型保存配置后，原存储器是 DB 的仍能读取、删除，上传写入内容后报错，其它存储器按系统异常。与 Java 的差异：
  - 每次查库取配置，没有 10 秒缓存，直接改库或其它实例的修改立即生效。
  - 按新配置重建失败时，Java 留下半新半旧的客户端，这里每次按新配置重建。
  - FTP、SFTP 创建时不连接，连不上的配置也算用过。
- 主配置不是恰好一行（0 行或多行）时上传、预签名按系统异常（Java `selectOne` 多行时同样报错，0 行时 NPE）。
- 库里的 `config` 为空白（按 `Character.isWhitespace`）时照 MyBatis-Plus `AbstractJsonTypeHandler` 读成 null：详情与分页照常返回 `"config": null`，修改、删除照常；用它取客户端（上传、测试上传、下载）按系统异常（Java 构造客户端时 NPE）。E2E `test_file_config_binding.test_blank_stored_config_reads_as_null` 覆盖。
- 删除文件配置、文件记录写 `updater`、`update_time`（MyBatis-Plus `deleteById` 的填充）；DB 内容行按 `delete(Wrapper)` 只写 `deleted`。
- multipart 解析与 Go 第 4 节的已知差异：只对空请求体按没有部件处理，有内容却没有分隔符的请求体按系统异常（Go 与 Tomcat 视为没有部件）；部件头由 `MultipartReader` 解析，非 UTF-8 字节换成 U+FFFD，超过 8192 字节由读取器的硬上限判超限；只认 UTF-8、ISO-8859-1、US-ASCII 字符集，其它字符集的编码字保留原值（与 Go 相同）。
- 请求防火墙（`Framework/Web/RequestFirewallMiddleware.cs`，同 Go `web.Firewall`）把 Tomcat 连接器与 Spring Security `StrictHttpFirewall` 的检查合在一处，命中时返回 400、空响应体，不进路由。只查方法与请求目标，不查请求头与参数名，查询串只查未编码的字符。拒绝的情况：
  - 方法不是 DELETE、GET、HEAD、OPTIONS、PATCH、POST、PUT，区分大小写。
  - 路径或查询串里有未编码的双引号、井号、尖括号、方括号、反斜杠、`^`、反引号、花括号、竖线，或控制字符、非 ASCII 字符。
  - 路径的百分号编码不完整，或解出的字节不是合法的 UTF-8（如 `%zz`、`%80`），文件下载路径也先在这里拒绝。
  - 路径含 `%2f`、分号与编码分号、编码的 `.`、编码反斜杠、`%25`、`%00`、`%0a`、`%0d`、编码的 U+2028/U+2029，或不是规范路径（`//`、`.` 与 `..` 段）。
  - 单测 `RequestFirewallTests`、集成 `SecurityHttpTests.FirewallRejectsBeforeAuthentication`、E2E `test_infra_file.test_download_errors`、`test_file_content.test_download_paths` 覆盖。
- 请求防火墙与 Java 的差异：
  - 这里排在 CORS 之后、API 访问日志之前，被拒绝的跨域请求带 CORS 头，都不写访问日志；`%00` 由 Kestrel 先以 400 空响应拒绝，到不了这个中间件。Java 分两段（实跑）：Tomcat 拒绝的（未编码的字符、不能解码、`%2f`、`%5c`、`%00`、`..` 越过根目录如 `/../x`、不以 `/` 开头也不是绝对形式、`TRACE`）不带 CORS 头、不写访问日志，除 `TRACE` 外响应体是 Tomcat 的错误页；Spring Security 拒绝的带 CORS 头、写访问日志，方法不允许时响应体为空，路径被拒时是 401「账号未登录」的 JSON。没有越过根目录的 `.`、`..` 段属于后一种。
  - 请求目标不以 `/` 开头、也不是绝对形式时，Java 返回 400（`GET *`、`GET p`、`GET p/ab` 实跑）。这里由 Kestrel 先拒绝，到不了这个中间件，响应体为空、不带 CORS 头。状态码分两种（按 ASP.NET Core 10.0.15 源码判断，没有实跑）：
    - 405：`OPTIONS` 以外的方法请求 `*`，`CONNECT` 以外的方法请求只含字母、数字和 `:.-[]@` 的目标（如 `GET p`、`GET localhost:80`）。
    - 400：其余写法，如 `GET p/ab`，状态码同 Java。
  - `CONNECT`：Java 返回 501（实跑）；请求到达 `RequestFirewallMiddleware` 时现在返回 501，Kestrel 若在解析层先拒绝则仍以宿主响应为准，完整服务尚未实跑。
  - `OPTIONS *`：Java 返回 200、空响应体和 `Allow: GET,CONNECT`，不进应用（实跑）；中间件现在在应用层直接返回同样响应，完整 Kestrel 链路尚未实跑。
- LOCAL 读取时不存在或是目录返回 404；命名管道等特殊文件没有单独处理，打开时会阻塞（Go 按打开后的句柄判断，只读普通文件）。
- 上传路径的日期按服务时区（`YUDAO_TIME_ZONE`），Java 按 JVM 默认时区。下载的 `Content-Type` 在识别类型后补 `;charset=UTF-8`，已有 MIME `charset` 参数时保留原值；代码生成 ZIP 同样返回 `application/zip;charset=UTF-8`，与 Java 实际响应一致（`server.servlet.encoding.force: true`，实跑）。
- `removeUrlQuery` 照 Go：控制字符、主机不合法（`[` 开头没有 `]`、括号内不是 IPv6、括号后不是 `:端口`）与端口不是数字按系统异常「文件 URL 无法解析」（文案不带原地址；hutool `URLUtil#url` 会改按文件路径解析，E2E `test_unparsable_file_url_error_hides_url` 按家族规则要求系统异常），其余写法按 `java.net.URL` 的宽松规则去掉查询串、片段与用户信息；没有 scheme 的值照 Java 退回 `file:` 加工作目录。只对照了 Java 探针里的样本。
- LOCAL 的符号链接检查是 Java 之上的加固（Java `LocalFileClient` 只做 `normalize` 加 `startsWith`），只沿目标文件自身的链接链解到最终目标再按词法比较：链接目标路径中间的目录链接不解析，检查与随后打开、改名之间换链接不防；`basePath` 的上级目录本身是符号链接时，指向 `basePath` 内的链接可能被误拒（按源码推断，未实跑）。前提是能在 `basePath` 内造链接的本机写权限。
- 请求体总上限是 Kestrel 的 32 MiB + 1024 字节，比 Java `max-request-size`（32 MiB）宽 1 KiB。
- App 端的 `/app-api/infra/file/upload`、`presigned-url`、`create` 没有实现：没有会员登录，未登记的 App 路由匿名 401、管理员令牌 403，与 Java 对管理员令牌的响应相同（与 Go 一致）。
- 外置存储登记失败时不补偿删除对象，与 Java 相同（第 9 节）。

### 通知公告与推送

- 公告不存在时推送按系统异常（Java hutool `Assert.notNull` 抛 `IllegalArgumentException`），错误日志的 `exception_name` 为 `System.InvalidOperationException`。推送内容按 NoticeDO 的 Jackson 属性顺序（`BaseDO` 的五个字段在前，没有 `tenantId`），发给请求租户的全部管理员，不开事务。
- 跨实例消息的 `tenant-id` 头（`Framework/WebSocket/MessageBus.cs`，单测 `MessageBusTests.TenantHeaderAsync`）：
  - Redis、Kafka、RabbitMQ 的头不是整数时，WebSocket 与 SSE 都不投递，消息体自带租户也一样；空串在 Redis 当作没有头，在 Kafka、RabbitMQ 同样不投递。都同 Java。
  - RocketMQ 的头不合法时，SSE 和消息体自带租户的 WebSocket 消息照常投递。WebSocket 消息体没有租户时，Java 按系统级广播投递，这里有意不投递，免得消息发到其它租户。Java 的 RocketMQ 行为按源码判断，没有实跑。
- WebSocket 握手：Spring 的方法、Upgrade、Connection、版本四项照原顺序先判，之后 ASP.NET Core 还要求 `Sec-WebSocket-Key` 是 16 字节的 Base64，不是时 400、无响应体（Tomcat 照常升级）；非 GET 的 `Allow` 固定 `GET,CONNECT`（Java 由 `Set.of` 迭代顺序决定）。permessage-deflate 由 ASP.NET Core 协商，参数没有与 Tomcat 逐项对照。
- WebSocket 消息：超过 64 KiB（字节）以 1009 关闭、不带原因；64 KiB 之内按解码后的 UTF-16 码元数判断，超过 8192 时与 Tomcat 一样带原因关闭；文本帧不是合法 UTF-8 时由 `ManagedWebSocket` 以 1007 关闭，它不带原因且不能配置，`WebSocket/InvalidUtf8CloseReason.cs` 在升级流上把这个关闭帧改写为带 Tomcat 原因（wsFrame.invalidUtf8）的关闭帧（单测 `InvalidUtf8CloseReasonTests`、E2E `test_invalid_utf8_closes`）。同一会话的发送串行、单次 5 秒超时或失败即断开，没有 Java `ConcurrentWebSocketSessionDecorator` 的 100 KB 缓冲。服务不主动发 ping（Tomcat 默认也不发）。停止服务时对全部会话发 1001、不带原因。会话编号使用 UUID 防止跨实例重号；发送成功只按 Debug 记类型与事件编号，不记内容（Java 按 INFO 记内容）。
- SSE：客户端断开由 `RequestAborted` 立即得知并移除连接，Java 要等下一次写出失败。connected 帧在登记之后、持有该连接的发送锁时写出，所以登记之后到达的业务事件仍排在它后面（Java 在响应返回前缓存早发的事件，结果相同）。关闭 SSE 时 `SseConnectController` 由 MVC 约定移除，`/infra/sse/*` 按未登记路由处理（已登录 404「请求地址不存在」、匿名 401），与 Java 不注册 Controller 相同。时长环境变量按 Go 的写法解析（第 9 节）。

### 站内信

- 站内信发送按编码取模板时每次查库，不经 Java 的 Redis 缓存（`notify_template`）。Java 在模板修改、删除时清空整个缓存，经接口读写的结果相同；直接改库时 Java 在缓存失效前沿用旧模板，这里立即生效。按编码命中多个未删除的模板时与 Java 一样按系统异常；管理侧查重同样按 `selectOne`（见上文「System 管理端」第一条）。
- 模板参数里的 Double 按最短十进制输出（`1e23` 与 JDK 17 不同，同 API 日志一条）。JSON 请求体字符串里落单的代理项（`\ud800` 这类转义）System.Text.Json 拒绝读取，按系统异常（Java 留下落单的代理项、写库时成为 `?`；Go 读成 U+FFFD），单测 `LoneSurrogateIsRejected` 覆盖；其它字符串字段走同一个 `Utf8JsonReader`，按源码推断相同，没有逐个实测。
- `update-read` 的 `ids=` 空集合在 Java 生成 `IN ()`、数据库报语法错误，这里同样按系统异常，但不发出这条 SQL。

### 数据源配置

- 连接校验最多 5 秒（Java 走驱动默认：Connector/J 不限时，pgjdbc 10 秒）；只认第 9 节「数据源配置」列出的地址，Java 按类路径上的驱动决定。MySQL 明文连接上总是允许向服务端取 RSA 公钥（Connector/J 要 `allowPublicKeyRetrieval=true`），其余 Connector/J、pgjdbc 参数除 SSL、`currentSchema`、`ApplicationName` 外不转换。主库展示为 `jdbc:postgresql://主机:端口/库名`。
- 列表按编号排序（Java `selectList` 不指定顺序）；主库展示的地址由 `YUDAO_DATABASE_URL` 换算，不是 Java 配置里的原始 JDBC 地址。

### OAuth2 管理

- 删除访问令牌照 Java 走登出，登录日志记 LOGOUT_DELETE（202），不更新最后登录信息。
- 客户端不缓存（Java 按 `oauth_client` 缓存、增删改时清除），登录、刷新时每次查库，修改立即生效；库里同一 `client_id` 有多行时照 Java `selectOne` 按系统异常。
- 列表字段（`scopes` 等）的 `null` 成员照 Java `JacksonTypeHandler` 存进 JSON 列、照常读出（第 13 节 null 成员一条）；`redirectUris` 逐个校验，`null` 与空串报「重定向的 URI 不能为空」。单测 `JavaSemanticsTests.OAuth2ListColumnsKeepNullMembers` 覆盖。
- 请求体的多个字段同时校验失败时，`redirectUris` 的元素校验与 `additionalInformation` 的 JSON 校验排在各字段的注解校验之后（`IValidatableObject`），只在其余字段都通过时报出。

### OAuth2 开放接口

实现在 `System/OAuth2/OAuth2OpenController`、`OAuth2UserController`，单测 `OAuth2UtilsTests`，集成测试 `OAuth2OpenHttpTests`。
- `/system/oauth2/token` 支持授权码、密码、客户端、刷新四种授权类型，简化模式只走 `/system/oauth2/authorize`。先校验授权类型，再取客户端凭据（同 Java）。授权码与批准记录按租户读写，其它租户的授权码按不存在处理。
- 授权码先消费再核对客户端、回调地址与 `state`，核对不通过的授权码也不能再用（同 Java）。同一授权码并发兑换时不看删除行数，可能都成功（同 Java）。
- 撤销令牌时，令牌不属于请求租户，或已被并发的请求删掉，返回 false、不记登出日志。Java 都返回 true、记日志；跨租户时只清掉 Redis，库里的令牌仍然有效。Java 的结果按源码判断，没有实跑。
- `/system/oauth2/user/*` 用 `[PreAuthorizeScope]`（Java `@ss.hasScope`）要求令牌的授权范围，普通登录的令牌没有授权范围，返回 403。客户端模式的令牌用户编号为 0，没有对应用户，取用户信息时按系统异常（同 Java）。
- 重定向地址的拼接照 Spring `UriComponentsBuilder` 移植层级地址；`mailto:x` 这类不透明地址按系统异常。

### 代码生成的差异

- 表结构读取 MySQL、PostgreSQL 与 SQL Server，前两种的类型名按 MyBatis-Plus Generator 3.5.18.1 与 pgjdbc 42.7.14 的结果；MySQL 与 PostgreSQL 17 在 E2E 里逐项对照 Java 实测（`e2e/support/fixtures/codegen_mysql_meta.json`、`codegen_postgres_meta.json`，与 Go 同一份；PostgreSQL 探测表含枚举、域、数组、已删除的列、分区表与物化视图）。生成的菜单 SQL 的 PostgreSQL 分支按 `lastval()` 取上级菜单编号，要求 `system_menu.id` 默认取序列；根 SQL 的表没有这个默认值，E2E 在事务里临时加上后执行（同 Go）。其它数据库与 Java 一样连不上时为系统异常。
- 导入的表结构在事务开始前全部读取，读取失败的错误在该表的位置报出；事务只写本库。导入时 `tableNames` 的 null、空串成员照 Java `getTable` 取排除系统表后按名排序的第一张（`CodegenDateHttpTests.BlankTableNameImportsFirstListedTable`）；一个成员里的逗号照 Generator 拆成多个名字，取匹配到的第一张，只有逗号时不过滤。名字同 Java 可以是正则，写法不合法时按系统异常；Java 支持而 .NET 不支持的写法（如占有量词），这里也按系统异常。.NET 每张表限时 1 秒，超时按不匹配处理，Java 没有时限。修改时 `columns` 的 null 成员照 `BeanUtils.toBean` 过滤，配置了子表关联时 `CollUtil.findOne` 遇到 null 成员按系统异常（E2E `test_infra_codegen.test_update`）。
- 预览与下载支持前端 Vue3 Element Plus（20）、Vben2（30）与模板 ONE（1）、TREE（2）、MASTER_NORMAL（10）、MASTER_ERP（11）、MASTER_INNER（12）、SUB（15）。主子表用 CodegenTests.ExecuteMasterMatchesJava 对照 51 组 Java 夹具，SQL 和 Vue 文件按路径与 SHA-256 比较。另有 Vben2 的 56 组和树表的 1 组 Java 对照。普通和内嵌主表在同一事务中保存主子记录，ERP 主表单独生成子表增删改查，树表生成 list 与父子关系校验。树表同级重名、一对一子表的读取与 ERP 新增查重照 Java `selectOne`：库里已有多行按系统异常，条件值为 null 时按 `= NULL` 没有匹配行（SqlSugar 会改写成 `IS NULL`，模板先判断）。子表关联字段须能存放主键编号，集合、日期等类型无法用作主键关联。其它前端返回 501，在表、字段、子表、关联字段、数据源与主子表命名的校验之后。后端生成 C# 而不是 Java，Java 的 `yudao.codegen` 配置固定为批量删除开、导入与单元测试关、VO 类型 10，主表、单表与树表均生成 export-excel，管理端校验 export 权限，按列表展示字段导出。
- 生成的 C# 类型：
  - Long 为 `long?`，Integer、Short、Byte 为 `int?`，Boolean 为 `bool?`，LocalDateTime、Date 为 `DateTime?`、响应为毫秒时间戳。主键固定 `long`，集合为 JSON 列的 `List<T>?`。字符串与布尔字段的 BETWEEN 按相等（Java 为 `String[]`、`Boolean[]` 的范围）。
  - LocalDate（原生 DATE）的 DO 为 `DateTime?`，保存请求与响应为 `DateOnly?`。响应输出整数数组 `[年,月,日]`，与配置时区无关（同 jsr310 `LocalDateSerializer`）。请求接受同样的数组、`yyyy-MM-dd`、ISO 日期时间（去掉末尾一个 `Z` 后整串解析再取日期，小数 0～9 位）与纪元日。年份只认 0001～9999，Java 能接受范围外的年份。
  - BigDecimal、Double、Float 的 DO 为 `decimal?`，保存请求里是字符串、按不变区域解析。分页条件按各自的 Java 类型，见下面「生成的分页查询条件」。
- 生成的 C# 属性名（`CodegenCsContext.PropertyName`）：
  - javaField 里 ASCII 字母数字以外的字符都作分隔，各段首字母大写拼接；以数字开头加 `X`，没有 ASCII 字母数字时为 `Field`。
  - 与 DO、VO 的固定成员或前面的字段重名时，后出现的加序号 2、3…，避开所有字段的原名（`_1` 为 `X1`，其后的 `x_1` 为 `X12`）。`[JsonPropertyName]` 仍是原 javaField，`SugarColumn` 仍是原列名。
  - javaField 与前面的字段完全相同时 JSON 名冲突（Java 生成的类同样编译不过），该字段不进 C# 文件。
- 生成的分页查询条件按 Java `pageReqVO.vm` 的字段类型绑定（`QueryObjectBinder`），期望值取自 Spring 6.2 的实跑探针（`date-query-java-probe.tsv`、`datetime-query-java-probe.tsv`、`numeric-query-java-probe.tsv`、`hex-float-java-probe.tsv`，单测 `QueryDateProbeTests`、`QueryNumberProbeTests`、`HexFloatProbeTests`、`TimeRangeBindingTests`）：
  - LocalDate 的 BETWEEN 先按 `yyyy-MM-dd HH:mm:ss` 解析取日期，失败回退 `LocalDate.parse`，所以纯日期与带空格的时分秒可以，含 T 的报绑定错误。LocalDate 的其它条件只认 `yyyy-MM-dd`，换成当日零点后比较。LocalDateTime 的非 BETWEEN 条件只认 `ISO_LOCAL_DATE_TIME`（T 不区分大小写，秒与 0～9 位小数可省）。
  - 日期标量多值时只转换第一个，空白按 Java `Character.isWhitespace` 判断。`name[i]` 出现多次时只转换第一个值。下标不小于 256 时先转换该项再报越界，负数与非整数下标按系统异常。
  - 失败文案里的注解按字段上的声明顺序列出。没有 `[DateTimeFormat]` 的范围属性默认先 `@Schema` 后 `@DateTimeFormat`，Java 先写 `@DateTimeFormat` 的字段标 `[DateTimeFormat(Schema = JavaSchemaPosition.AfterFormat)]`，生成代码的日期标量条件带 `[JavaSchema]`。
  - 参数名优先取属性的 `[JsonPropertyName]`，否则为属性名的 camelCase。Spring 首字母大小写互换的宽松匹配没有照做。
  - 数值条件照 javaType 绑定为 `int?`、`long?`、`BigDecimal?`、`double?`、`float?` 或其数组。先去掉全部空白，空串为 null。BigDecimal 照 JDK 17 `new BigDecimal(String)`，Double、Float 照 `Double.valueOf`（认 `NaN`、`Infinity`、`1d` 与十六进制浮点）。多个值时转换第一个，失败时按逗号连接的整串报错。
  - BETWEEN 取前两项，只有一端时为不小于或不大于。数组的单个值按逗号拆开逐项 trim，`Long[]` 因为 `@DateTimeFormat` 也管 Long，单个值不拆开（同 Java）。
  - BigDecimal 条件用 `Db/BigDecimalConditions.WhereBigDecimal`：放得进 decimal 时是 decimal 参数，放不下时 PostgreSQL 用 `CAST(@p AS numeric)`，MySQL 把 `toPlainString` 写进 SQL，两库都按精确数值比较。`toPlainString` 超过 100 万个字符时按系统异常（Java 没有上限）。
  - 仍有的差异：随 Accept-Language 变化的 `FormatStyle.SHORT` 写法、0000 与带符号的年份、Spring 的 `!字段` 默认值标记、标量属性的 `name[0]` 没有照做；PostgreSQL 上绝对值不小于 10^131072 时 Java 得到错误结果，这里报系统异常；`Long[]` 收到日期文本时 Java 转成毫秒，这里按数字报错；Short、Byte 按 Integer 绑定。
  - 绑定器不支持的属性类型一律报系统异常并提示重新生成。升级框架后，旧模板生成的代码按当前模板重新生成，不保留旧类型的绑定（R16）。
- 写成原生 SQL 片段的条件（集合的 JSON 包含、非字符串字段的 LIKE、布尔与字符串的大小比较、Double 与 Float 的比较），列名经 `db.QuoteName` 按运行时的库加引号，值走参数。非字符串字段的 LIKE 在 Java 生成的 Mapper 里编译不过，没有 Java 行为可对照：MySQL 隐式转成文本匹配，PostgreSQL 没有对应的运算符、按系统异常。
- 单精度列的 0.1 与双精度参数 0.1 不相等。Double、Float 的 `NaN`、`Infinity` 与溢出成无穷的条件在 MySQL 按系统异常，在 PostgreSQL 为空结果，与 Java 相同。
- 生成页面与后端绑定没有闭合，与固定 Java 相同，不另改：
  - `index.vue` 对非 BETWEEN 的 `htmlType=datetime` 字段生成日期选择器，提交纯日期。LocalDate 字段正常命中，LocalDateTime 字段在两边都报「请求参数不正确」。
  - 编辑页的 DATE 控件提交毫秒时间戳，LocalDate 字段按纪元日读取而超出范围，两边都是 500「系统异常」。DATETIME 控件提交毫秒时间戳，保存成功。
- 真实链路由集成测试 `CodegenNumHttpTests`、`CodegenDateHttpTests` 覆盖：导入专用表、预览出的 C# 与入库的 `tests/IntegrationTests/CodegenNum/`、`CodegenDate/` 逐字节一致，再挂进进程内服务，经 HTTP 核对写库、详情、分页与绑定错误。改动模板后要同步更新这两个目录。
- 预览的 SQL、Vue、TS 与 Java 逐字节一致，ZIP 的压缩字节、时间戳与 Java 不同。

### 社交登录的差异

- 不保存可复用的授权材料：`system_social_user` 的 `token` 为 NULL、`code` 为空串、`state` 为 NULL，`raw_token_info` 去掉令牌字段；Java 原样保存，并在 `authSocialUser` 里先按 type + code + state 查库复用社交用户。这里用 Redis 接续记录代替这条查库（第 9 节），社交客户端的凭据在两步之间被改动时报「社交平台配置已变更，请重新授权」；个人中心绑定不取用接续记录。管理端详情与分页的 `token`、`code`、`state` 为 null，原始数据去掉凭据字段、不是合法 JSON 时为 null（库里 Java 写入的旧数据同样处理）。
- state 一次性且绑定上下文：Java JustAuth 只检查 state 是否存在、不删除；这里绑定租户、用户类型、平台与社交客户端编号，一致才原子删除，不一致时不通过也不消耗；空值或超过 128 字节的 state 不查缓存，直接 `Illegal state`。
- 授权码与 state 限 256 个字符（登录、社交登录、绑定，按请求参数不正确返回）；Java 不限制，超长值写库时失败。
- 平台返回错误时只给本地文案与平台错误码（如「社交平台返回错误（错误码 invalidAuthCode） [DINGTALK_V2]」），网络错误、超过 8 MiB 与非 JSON 响应给固定文案；Java 的 JustAuth 把平台的 message 原文放进 1_002_018_000。平台请求不跟随重定向、不走代理。
- 绑定时在事务里锁定被绑定的用户，用户不存在或已停用时报 1_002_003_003、1_002_003_006；Java 不校验用户。账号密码登录的绑定在密码与状态校验之后，绑定失败时不签发令牌、不记成功日志（同 Java）。
- 社交用户的昵称、头像超过列宽（32、255）时按字符截断，昵称为 null 时插入空串；Java 写库失败。社交客户端每次查库，不实现 Java 的缓存；库里同租户、平台、用户类型的社交客户端有多行时，授权与唯一校验都照 Java `selectOne` 按系统异常。社交用户按类型与 openid 有多行时不报错，登录、绑定、解绑都取编号最小的一行；Java 用 `selectFirstOne` 取第一行，没有指定顺序。
- 社交登录、绑定的 API 日志不记 `code`、`state`、`socialCode`、`socialState`，社交客户端的写入不记密钥（第 13 节「API 日志」）。

### 短信

- 不实现 Java 的渠道客户端缓存与模板、渠道的本地缓存：每次查库、每次新建客户端，改配置立即生效。
- 渠道请求连接 10 秒、整体 30 秒超时，不跟随重定向（Hutool 默认不设超时）；传输失败只返回固定的阶段文案（「连接短信渠道失败」「请求短信渠道超时」「请求短信渠道失败」「读取短信渠道响应失败」「响应不是合法的 JSON」，不带请求地址与底层错误），模板校验时这段文案进 1_002_012_002 的原因，Java 是 Hutool 异常的根因消息。响应体与回调报文只按严格 JSON 解析（Hutool 还接受单引号、无引号键、尾逗号与 XML），响应体按 UTF-8 解码、上限 8 MiB；字符串转数字不接受千分位与指数写法；HashMap 的红黑树桶不模拟；空指针等 JDK 异常文案按 JDK 17 的写法重建，未逐条实测。
- 照 Java 保留、与真实渠道可能不符的写法：钉钉的 `sign` 不做 URL 编码；七牛云模板查询把模板编号原样拼进路径；腾讯云模板查询的响应带 `Error` 时同 Java 按空指针处理；七牛云未知审核状态的文案照 Java 的 `%str` 多出 `tr`。
- 验证码范围默认 100000～999999；Java `application.yaml` 配的是 9999～9999（为了测试方便），可用 `YUDAO_SMS_CODE_BEGIN`、`YUDAO_SMS_CODE_END` 改成相同的值（只认十进制非负整数）。启动时要求 0 ≤ 起始 ≤ 结束 ≤ 999999（`system_sms_code.code` 为 varchar(6)）；Java 不校验，起始大于结束时发送报 IllegalArgumentException，超过 6 位时写库失败。单测 `SmsCodeConfigTests` 覆盖。
- 验证码绑定签发租户：`system_sms_code.tenant_id` 写入请求的租户（Java `SmsCodeDO` 为 `@TenantIgnore`，此列恒为 0，同一手机号在 A 租户收到的验证码可在 B 租户登录或找回密码）。租户不一致时报 1_002_014_000，不占错误次数、不认领；`tenant_id` 为 0 的旧行在任何租户都不通过；与 Java 共用一个库时，Java 发出的验证码 .NET 不认，.NET 发出的 Java 仍认。发送间隔、每日条数仍按手机号跨租户计算，IP 额度不变。
- 同一手机号并发签发只有一个成功、其余报发送过快（Java 先查最新一条再插入，并发时都通过，当日序号重复）。互斥由数据库命名锁保证（OceanBase 上再加占位行，第 7 节）、不依赖 Redis 租期，读最新记录到插入与锁在同一会话的同一事务里（第 9 节「短信」）。持锁会话中途断开时本次签发失败、不写入，重试照常签发；GET_LOCK 返回 NULL 按系统异常。
  - MySQL 锁名为 `SHA1(库名:sms_code_send_lock:手机号)`，同一服务器上的其它应用库不受影响。每次签发多开一条不进池的连接，取锁到提交期间占用，不受 `YUDAO_DATABASE_MAX_OPEN_CONNS` 限制；PostgreSQL 用连接池里的连接。
  - 早期版本的 MySQL 锁名不带库名，与现在的锁互不可见。滚动升级或回退时先让旧版本停止接收短信签发、等它的在途请求结束，再由新版本接管同一业务库。
  - Go 的锁名文本是 `sms_code_send:手机号`，与 .NET 不同。两种语言共用一个业务库时，数据库锁彼此不互斥。
  - 覆盖：`SmsCodeIssueTests`（慢库超过 Redis 租期只签发一条、断开持锁会话后重试、本库与他库同名锁、提交后解锁超时）与 `DbNamedLockTests`。
- 短信日志不存认证验证码：新写的日志正文与参数是 `******`；管理端读出认证场景模板的日志时把参数里的 `code` 与正文里出现的该值换成 `******`（库里 Java 写入的旧日志），非认证模板原样。API 访问日志与错误日志不记 `sms-login`、`reset-password` 的 `code`（`ApiLogRoutes` 的家族敏感键），手机号照记。
- 回调只更新该渠道发出的日志（日志编号与流水号都限定渠道编码），Java 一个渠道的回调可以改写其它渠道的日志。日志的渠道编码取实际渠道，Java 取模板上冗余的渠道编码。回调不验签（同 Java、Go）。
- 匿名找回密码不写「重置用户密码」操作日志：Java 异步写入时 `user_id` 为 null，违反 NOT NULL 而丢失，这里直接跳过。
- .NET 另有：回调与响应里的时间按 `DateTime` 处理，小数秒截到 100 纳秒；年份超出 1～9999 的时间（如七牛云超大的 `delivrd_at`、华为云 `+12026-…` 的 `updateTime`）报 DateTimeException（Java 能解析，写 MySQL datetime 时同样失败）。单测按 Java 探针逐条核对时对这两类做了换算，其余逐条一致。
- .NET 另有：发送失败记进日志的 `api_send_msg` 按 Java `getRootCauseMessage` 的「类名: 消息」只覆盖 Java 有确定文案的异常（JDK 解析、Hutool、断言）与上面的固定传输文案；其它 .NET 异常只记类型名，不记消息原文（第 13 节「API 日志的家族防御取舍」同一原则）。
- .NET 另有：渠道请求超过 30 秒的整体时限记「请求短信渠道超时」；调用方的取消（单次后台发送的 2 分钟上限，含查库与回写）记「请求短信渠道失败」。

### 邮件的差异

- 不实现 Java 的 `mail_account`、`mail_template` 缓存：每次查库，修改立即生效。
- 每步限时（第 9 节「邮件」）：一条应答从发出命令起整条限在账号 `timeout` 内，服务端分段慢慢发不会延长；Java `mail.smtp.timeout` 是每次读取的 SO_TIMEOUT，读到数据即重新计时，连接不限时，`timeout` 为 0 时不限制（这里 0 按 60 秒）。所以服务端每段都在时限内、整条超过时限的应答，Java 照常投递，这里按超时失败。整次发送另有上限（Java 没有）：10 分钟，库里直接写入的 `timeout` 大于 10 分钟时取该值。QUIT 最多等 5 秒；停止服务超过主机停止时限时取消仍在进行的发送。TLS 校验证书链与主机名，与固定 Java 相同（第 9 节「邮件」）；信任库用系统信任库，Java 为 JDK 默认信任库，两边信任的根证书可能不同。
- `send_exception` 只记「SMTP 阶段 + 归一化原因 + 数值应答码」，如 `SMTP 投递失败：服务器永久拒绝，应答码 550`、`SMTP 连接失败：服务器拒绝连接`、`SMTP 投递超时（3000 毫秒）`、`SMTP 认证失败：服务器对 PLAIN 认证要求继续应答`，不含服务端回复原文（Java 为根因异常类名与消息）。只实现 LOGIN、PLAIN 两种认证（JavaMail 还有 DIGEST-MD5、NTLM、XOAUTH2）。PLAIN 被要求继续应答时回 `*` 取消后不再投递（Java 直接断开连接），两者都不投递。EHLO 的扩展名按服务端原样的大写匹配（同 Go；JavaMail 折叠大小写，服务端写成小写 `auth` 时 Java 照常认证）。
- `Message-ID` 为 `<32 位十六进制@本机名>`（JavaMail 为 `<哈希.序号.毫秒@本机名>`）；本机名不是字母、数字、`-`、`.` 或总长超过 255 时用 localhost。MIME 结构（multipart/mixed 里一段 Base64 的 UTF-8 HTML）与编码字不逐字节对照 JavaMail：编码字一律 B 编码，折行位置按 Java 的规则（To、Cc、ASCII 主题与纯中文发件人名称与 Java 实跑逐字节相同）。没有名称时 From 只有邮箱（同 Java）。
- 正文的 Jsoup 处理与 Jsoup 1.24.1 实跑逐字节一致（8743 条样本）。C# 字符串是 UTF-16，孤立代理项原样保留、输出为 `&#x..;`，与 Java 一致；Go 版对非法 UTF-8 字节的差异在 .NET 不存在。
- .NET 另有：停止服务时先等后台发送到主机停止时限（Go 为固定 10 秒），取消后再最多等 1 秒收尾。停止开始即封闭入队：HTTP 排空超过主机停止时限、请求在停止之后才写完日志时，这封邮件不再发送，日志保持 INIT（Java 进程退出时 `@Async` 队列里未执行的同样留在 INIT），应用日志记一条警告；正常停机时请求在时限内结束，不受影响。
- .NET 另有：一条 SMTP 应答最多 100 行、累计 64 KiB（单行 4096 字节），超出按「服务器应答无法解析」失败并关闭连接（JavaMail 不限制多行应答的累计长度）；该阶段的 `send_exception` 不含应答原文。

### PostgreSQL 主库的差异

- 请求体带 `id` 的创建在 PostgreSQL 上照 Java `@KeySequence` 取序列值，忽略请求里的编号，同一编号再建照常成功；MySQL 上照用请求编号、冲突按系统异常。E2E 对参数配置、文件配置、通知公告、站内信模板按 `is_postgres()` 分别断言；集成测试在 PostgreSQL 上对部门、岗位、字典类型、字典数据、菜单（`ReviewRegressionHttpTests.CreateKeepsExplicitIdAndRejectsConflict`）、参数配置（`InfraConfigHttpTests.CreateWithExplicitId`）与文件配置（`FileHttpTests.ConfigCrudKeepsClassAndFieldOrder`）逐个核对：同一显式编号连建两次都成功，返回的编号等于该表 `表_seq` 的 last_value、相邻递增，显式编号不落库，各自按返回编号读回（Java 9be291b8 的这七个 DO 都标注了 `@KeySequence("表_seq")`）。文件记录的编号同样取 `infra_file_seq`（根 SQL 从 1 开始），在 JS 安全整数之内，按 Java `NumberSerializer` 输出 JSON 数字；MySQL 种子的 `infra_file` 自增从 2125185328793284743 起，输出字符串（`FileHttpTests.CreateRecordAndPermissions` 按值判定）。
- OAuth2 令牌序列：Java 的 `OAuth2RefreshTokenDO` 与 `OAuth2AccessTokenDO` 都是 `@KeySequence("system_oauth2_access_token_seq")`，.NET 照此让刷新令牌取访问令牌序列（`TenantQueries.SequenceName`），`system_oauth2_refresh_token_seq` 不再使用。
  - 早期版本按表名取过 `system_oauth2_refresh_token_seq`，由它们写过令牌的库升级时，在停服或无签发时执行一次 `dotnet/scripts/postgresql-after-import.sql`。执行前停掉所有可能取这两条序列或写令牌表的进程（新旧版本、Java、其它语言实现）并关闭其连接：序列定制成 `CACHE` 大于 1 时，旧会话预取的编号在 `setval` 之后仍会发出。
  - 回切到早期版本时，先停掉本版本，执行一次 `dotnet/scripts/postgresql-before-rollback.sql`，再启动旧版本。
  - MySQL 两张表各自自增，不受影响。E2E `test_oauth2_token_sequence.py` 覆盖升级、回切与主键冲突时整体回滚。
- 原样导入根 SQL 后首次建租户会失败：`system_tenant_seq` 从 167 开始，而种子 `system_role` 已有 `tenant_id` 为 167～172 的「租户管理员」角色，在新租户下查重角色报 1_002_002_001，整个事务回滚，序列不回滚。这是共享种子数据的问题，Java 用同一脚本时按源码推断相同。
  - 根 SQL 保持原样，服务启动只读检查、不改库。部署方在导入后、首次建租户前执行一次 `psql -X -At -v ON_ERROR_STOP=1 -d <库名> -f dotnet/scripts/postgresql-after-import.sql`，把租户序列推到 `system_tenant` 与各表 `tenant_id` 已用的最大编号，把访问令牌序列推到两张令牌表的最大编号，只前移、可重复执行。最后一行是 `last_value|is_called|租户最大编号|角色所属租户最大编号`。
  - 执行前提（写在脚本开头）：导入或升级已提交；本服务所有实例、其它部署实例、迁移任务和任何会建租户、签发令牌、写带 `tenant_id` 表的程序都已停止。脚本先读最大编号再单独 `setval`，两步之间不加锁，`setval` 不随事务回滚，有并发写入时「只前移」不成立。
  - 执行角色与 schema：由部署角色在新开的 `psql -X` 会话里执行，业务 schema 是 `search_path` 的第一个可用 schema。缺少业务 schema 的 USAGE 时它会被跳过，后面的 schema 有同名对象时脚本会落到那些对象上照常执行。
  - 执行权限：导入后脚本要 `system_tenant`、两张令牌表与当前 schema 全部带整数 `tenant_id` 表的 SELECT，两条序列的 SELECT，需要前移的序列还要 UPDATE；回切前脚本要刷新令牌表与 `system_oauth2_refresh_token_seq` 的 SELECT，需要前移时的 UPDATE。业务账号不为这两份脚本加权限。
  - 行级安全对执行账号生效时脚本报错并列出表名，序列都不改，换表所有者、BYPASSRLS 角色或超级用户执行。脚本先核对行级安全、全部最大编号、序列状态与 UPDATE 权限，都通过后才 `setval`，任一检查失败两条序列都不变。检查通过后第二条 `setval` 被取消等极端情况只改一条，重跑即可。
  - 扫描范围：从 `pg_catalog` 枚举 `current_schema()` 里的普通表与分区表中名为 `tenant_id`、类型直接是 bigint、integer、smallint 的列，继承子表与分区经父表计入。域类型、视图、其它 schema 里的独立表不扫描。读不到的表报 permission denied 并退出，不静默跳过。
  - `scripts/testdb.sh` 每轮导入后执行同一文件并复跑一次，核对失败时明确报错。带并发写入的部署没有测试，按上面的前提排除。
- 时间列存到微秒（Java 在 PostgreSQL 上同样写入带小数的当前时间），MySQL `datetime` 只到秒；按时间区间查询时上界要覆盖小数部分。
- 错误日志与应用日志里的 PostgreSQL 驱动异常只记 SQLSTATE（`PostgresException: PostgreSQL SQLSTATE 23505`），不记消息与详情（`Detail` 会带冲突的键值），同「API 日志的家族防御取舍」。
- 字符串比较、`LIKE` 大小写与排序规则、NULL 排序位置按 PostgreSQL 语义（与 Java 连 PostgreSQL 相同），与 MySQL `utf8mb4` 默认排序规则的结果可能不同；E2E 用例没有依赖这些差异。加锁读等锁的时长按 PostgreSQL `lock_timeout`（默认不限），不是上文 MySQL 的 `innodb_lock_wait_timeout` 50 秒。

### SQL Server 主库的差异

- 原样导入根 SQL 后首次建租户失败，原因与 PostgreSQL 相同：`system_tenant` 的自增值停在 166，种子角色已用到 172。部署方在导入后、首次建租户前显式执行一次 `sqlcmd -b -h -1 -W -d <库名> -i dotnet/scripts/sqlserver-after-import.sql`，只前移、可重复执行；`scripts/testdb.sh` 导入后执行同一文件两次，核对结果不变。
- 请求体带非 0 `id` 的创建按系统异常失败、不写库（第 6 节）。
- 代码生成的列类型：decimal、numeric 导入为 Double，float、real 导入为 Float，行版本 `timestamp` 导入为 LocalDateTime，需要时在管理端改字段类型。生成的 C# 属性对 BigDecimal、Double、Float 一律用 decimal，只有分页条件的参数类型不同。
- 代码生成的数值条件：SQL Server 的 decimal 字面量最多 38 位，指数过大或小数位过多的条件由数据库报错，按系统异常（MySQL 照常比较）；单精度列与单精度条件按单精度比较。逐项结果见 `CodegenNumHttpTests` 的 `sqlServerWants`。
- 普通读会等待其它事务未提交的写入（第 6 节），没有单独的等锁时限，由语句超时（SqlSugar 默认 300 秒）结束。
- 错误日志与应用日志里的 SQL Server 驱动异常只记错误号与状态（`SqlException: SQL Server 2628 State 1`），不记消息，同「API 日志的家族防御取舍」。

### 与 Java 行为相同、不改的已知问题

修复需要 Java 同步决定：
- 创建用户时的账号额度按数据权限计数（Java `selectCount` 受数据权限），受限范围的管理员看到的用户数偏少，能超出租户 `account_count`。`UserHttpTests` 里的断言是 Java 行为，不是期望语义。
- 匿名请求的访问日志按请求头 `tenant-id` 写入对应租户（Java `TenantContextWebFilter` 同样先信任请求头）。.NET 的有界队列满后丢弃，Java 无界队列不丢但涨内存。
- 日志中间件在认证之前缓冲 JSON 请求体与表单（上限 32 MiB），与 Java `CacheRequestBodyFilter` 的位置相同。
- 文件配置：有 `infra:file-config:query` 的用户能读到完整配置（S3 `accessSecret`、FTP/SFTP `password` 明文）；下载免登录，而 LOCAL 的 `basePath` 由有 `infra:file-config:create/update` 的管理员任意设置，等于这些管理员能让匿名用户读到进程可读的文件（符号链接检查与 `ValidatePath` 不改变这一点）；匿名请求可用非法百分号编码触发系统异常，每次写一条错误日志。

### 限流与幂等

实现在 `Framework/Protection`，Java System、Infra 没有接口使用，只作为框架能力提供。用法是在 Action 上标 `[RateLimiter]`、`[Idempotent]`（特性本身是 Action 过滤器），由 Server 调用 `AddYudaoProtection` 注册。单测在 `tests/UnitTests/Protection`，真 Redis 集成是 `ProtectionRedisTests`。
- Key 解析器共用一个 `IKeyResolver`（Java 限流、幂等各一套），所以幂等也能用客户端 IP、服务节点两种；特性的 `KeyResolver` 写实现类型，先从 DI 取、取不到用 `ActivatorUtilities` 创建。表达式级别不支持 SpEL（与 Go 一致）：使用方注册 `IKeyExpressionEvaluator`，收到形参名与实参和 `keyArg`，返回值直接作 Key、不取 MD5，没注册时按系统异常。
- 参与 Key 的方法签名写成 `控制器类型.方法(形参类型, ...)`（Java 为 `joinPoint.getSignature().toString()`），实参取 Action 绑定后的值，按 .NET 规则字符串化（集合 `[a, b]`、映射按键排序 `{k=v}`、其它对象按属性名排序展开，最多 16 层；`HttpContext`、上传文件、`Stream`、`CancellationToken` 等为空串），所以 Key 与 Java 节点不同。
- 限流沿用 Redisson RRateLimiter 的三个键与令牌桶脚本，但合并成一个原子 Lua 脚本，当前时刻取 Redis 服务器 `TIME`（Redisson 取客户端时间，与 Go 相同）；窗口按整秒向零取整，换算后小于 1 秒或次数小于 1 按系统异常。幂等超时小于 1 毫秒按系统异常；业务异常后删 Key 失败只记警告、不覆盖原异常，删除不跟随请求取消；Action 抛出的异常（含已被异常过滤器处理的、取消）都删 Key（`DeleteKeyWhenException` 为 false 时不删）。拒绝时抛 `ServiceException`（429「请求过于频繁，请稍后重试」、900「重复请求，请稍后重试」，`GlobalErrorCodes`），由异常中间件转成 HTTP 200 加 `code`。

### 与 Java 一致的绑定约定

- 字典数据的 `cssClass` 照 `updateStrategy = ALWAYS`：修改时省略或为 `null` 都写成 NULL；`colorType` 省略时不改。
- 查询串的 `LocalDateTime[]`（各分页的 `createTime`、访问日志 `beginTime` 等）照 Spring 6.2 `DataBinder`：同名一个值按逗号切分并去空白，多个值不去空白；空白项为 `null`；任一项转换失败给出 Spring 的整组失败消息（带第一个失败项）；`name[i]` 下标形式逐项转换，数组自动增长，下标须为 0～255（引号会剥掉），越界、负数、非数字下标按系统异常；`name[]` 等同 `name`。只用前两项，第三项及以后也要能转换。注解格式失败后的回退只认 ISO 本地日期时间。`TimeRangeBindingTests` 与 `ReviewRegressionHttpTests.TimeRangeConvertsEveryItemOnEachPage` 覆盖。
- 建部门、岗位、字典类型、字典数据、菜单时请求体带 `id`：MySQL 上照 Java 按该编号插入，编号冲突按系统异常且不写库；PostgreSQL 上照 `@KeySequence` 取序列值（见「PostgreSQL 主库的差异」第一条）。同一用例 `ReviewRegressionHttpTests.CreateKeepsExplicitIdAndRejectsConflict` 在两种库上按各自契约断言。
- 写操作在 `YUDAO_DATABASE_MAX_OPEN_CONNS=1` 的单连接池下照常完成：事务内的读写、加锁读与提交后的操作日志不会另占连接而死锁（`ReviewRegressionHttpTests.WritesWorkOnSingleConnectionPool`，E2E 另以该变量全量跑一遍）。
- 登录日志的管理端分页、详情照 `LoginLogMapper#selectPage`：账号、IP 模糊（空白不过滤），`status` 为 true 查 `result = 0`、false 查 `result > 0`，按编号倒序；表按租户隔离（`LoginLogDO` 继承 `BaseDO`，但不在 `@TenantIgnore` 里，`TenantDatabaseInterceptor` 照样加租户条件）。`LoginLogHttpTests` 与 E2E `test_login_log_page_and_detail` 覆盖。导出 `export-excel`（权限 `system:login-log:export`）见「Excel」。

### 定时任务

- 停机期间错过的触发直接跳过，重启时从当前时间起算（第 9 节）；暂停的任务经过重启后再恢复，也不补暂停期间错过的。Java 会补上，落后不超过 60 秒的逐个补，超过的合并成一次。
- 集群模式下 Redis 或数据库故障时放弃到点的这一次。暂停后其它实例在同步前认领到的那一次不执行，恢复后也不补。点「同步」只重建接到请求的那个实例，其它实例恢复暂停的任务时仍从各自停止调度的时刻补。
- 处理器忙了 60 秒以上时，结束后立即合并执行一次；Java 由后台扫描合并，会再晚一些（Quartz 2.5.2 实测忙 62 秒后又过约 58 秒才执行）。
- 修改成其它任务在用的处理器名时报 1_001_001_001，Java 不校验。
