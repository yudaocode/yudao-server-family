# .NET 实现约定

继承[根规范](../AGENTS.md)，这里只写 .NET（C#）的做法。契约基线、线格式、租户、事务、测试与运行证据以根规范为准；令牌、提交后副作用这类已在 Rust、Go 确认过的家族约定，以 [Rust 规范](../rust/AGENTS.md)和 [Go 规范](../go/AGENTS.md)的对应章节为准，本文件只写 .NET 的落点和要额外防的坑。

## 1. 现状

- 2026-12-06 按用户指令开工，已有 MySQL 登录纵切：登录前租户接口（get-id-by-name、simple-list、get-by-website）、账号密码登录、权限信息与菜单、刷新、登出、三种验证码（获取、校验、登录二次校验）、跨域、认证与租户拒绝、参数校验响应。解决方案 `Yudao.sln` 有 Server、Framework、Module.System 与两个测试项目，Module.Infra 尚未建立。单测、真库集成与 HTTP E2E（`e2e/dotnet/`）都在 MySQL 8.4 + Redis 7 上实跑通过，命令见第 11 节；PostgreSQL、Vue3 浏览器联调、BCrypt 由 .NET 写入后 Java 校验这一方向都没有验证。下文其余条目是已确认的约定，纵切以外的部分还没有实现。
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
| 调度 | Quartz.NET 的 Cron 与内存调度器 | Java Cron 样本对照 |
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
- Framework 需要业务能力时（令牌校验、权限判定、租户校验、字典、操作日志和 API 日志的写入），在 Framework 定义接口，由两个模块实现，Server 注册到 DI。
- 不采用 Clean Architecture 四层和 MediatR 管道。不新增项目，有独立复用、独立发布的需要时再提出拆分。
- 不建迁移项目，不预先建空文件或空层。方法名取 Java 方法名的 PascalCase，例如 `createRole` 对应 `CreateRole`。
- 开启 `<Nullable>enable</Nullable>`，构建把警告视为错误。

## 4. Controller、绑定与线格式

- Controller 只做三件事：取参、调用 Service、包装响应。`HttpContext`、`IActionResult` 等 ASP.NET Core 类型只出现在 Controller 和 `Framework/Web`。
- 下列默认行为在 `Framework/Web` 统一处理，第一条纵切用真实请求逐项验证：
  - 模型校验失败默认返回 400 的 ProblemDetails。替换 `ApiBehaviorOptions.InvalidModelStateResponseFactory`，返回 HTTP 200，`code` 为 400，`msg` 是「请求参数不正确:」加首个字段的文案。文案写在 DataAnnotations 特性的 `ErrorMessage` 里，取自 Java VO 的注解。多个字段同时违规时按 DTO 属性声明顺序取第一个（同 Go 第 4 节）；Java 不保证这个顺序，记在第 13 节，共用 E2E 只断言单字段失败（根规范第 6 节）。
  - Vue3 用 qs 的 `allowDots` 发查询参数，数组是 `ids[0]=1` 形式。模型绑定支持下标写法，仍要用真实请求验证点号和下标两种形式，并设定集合下标与参数个数的上限。
  - 标量转换按字段目标类型，以固定 Java DTO 的实际字段和 Jackson 2.21.4 的默认行为对照，不按类型大类统一推断。已核对的空串情形：`String` 字段保持空串；`Long` 字段视为 null（`UserSaveReqVO.deptId`）；`Set<Long>` 字段报「请求参数类型错误」，不转 null（`UserSaveReqVO.postIds`）；`byte[]`、`char[]` 得到空数组；`Object` 保留空串，所以 `NotifyTemplateSendReqVO.templateParams`、`FileConfigSaveReqVO.config`（`Map<String, Object>`）里的 `""` 值原样保留。其它类型按实际字段和反序列化器逐个对照。可空值类型 `int?`、`long?`、`bool?` 对应 Java 的盒装 `Integer`、`Long`、`Boolean`，空串、纯空白和字面 `"null"` 都得到 null；非空的 `int`、`long`、`bool` 对应基本类型，得到 0 / false（`Framework/Web/Json/JavaJsonBody.cs`，单测 `JavaJsonBodyBoxedTests`）。数字和布尔与字符串互转按 Jackson 默认：字符串字段收到数字或布尔转成字符串，数值、布尔字段收到对应的字符串转成该类型。实现可以像 Rust `framework::web` 的 `parse_json_body` 那样先按目标类型解析、出错再修正，但不照搬它对可空集合的放宽（Rust「与 Java 的差异」）。System.Text.Json 的 `NumberHandling` 只覆盖从字符串读数字，其余写成按目标类型生效的转换器。
  - 认证和授权的拒绝不经过异常：`AuthenticationHandler` 默认的 challenge、forbid 直接写 HTTP 401、403。重写 `HandleChallengeAsync`、`HandleForbiddenAsync`，权限过滤器的拒绝结果也一样，显式写出根规范第 4 节的响应（HTTP 200，`code` 401 / 403 与 Java 文案）。这一层的拒绝对下载、导出和 SSE 接口同样适用，见下一条。
  - 路由匹配按 Spring MVC：区分大小写、不容忍多余的尾部斜杠。ASP.NET Core 路由不区分大小写，`Framework/Security/RouteMatching.cs` 用匹配到的端点模板再按原始路径精确比对，比不上的按未匹配处理（未登录 401，否则 404「请求地址不存在」）；用户类型（`/admin-api` 管理员、`/app-api` 会员）取自实际匹配的端点，不取自原始路径，类型不符返回 403「没有该操作权限」。
  - 跨域头在响应开始写出时补上（`Response.OnStarting`），所以 401、403、400、业务错误和 500 等异常响应都带合法来源的跨域头，对应 Java 的 `CorsFilter` 在过滤器链最前写头。
- 业务异常和兜底异常由异常中间件转成 HTTP 200 加 `code` / `msg`，不返回 ProblemDetails；异常中间件只处理抛出的异常。拒绝按发生的层次处理，不按成功响应的形式整类排除：认证、权限这一层先拒绝的，下载、导出和 SSE 也照样返回这套 JSON，例如 Java 里未登录的 `/infra/sse/connect` 初始请求被安全管线拦下，返回 HTTP 200 加 `code` 401。进入 Action 之后的分支按 Java 该处理函数的实际状态码和内容类型返回：Java `SseController#connect` 里用户上下文不完整是 HTTP 401、`clientId` 不合法是 HTTP 400、首帧发送或注册失败是 HTTP 503，都是空响应体（固定 Java `SseController#connect`）；下载读取失败、路由边界的错误同样照 Java 实际行为。`/infra/ws` 在 Java 的安全管线里放行，未登录由握手拦截器拒绝，各分支按 Java 握手的实际响应逐一对照，不从 SSE 的结果推导。
- 线格式写成统一的 System.Text.Json 转换器，各 DTO 不各写一套：camelCase，空值输出 `null`（不设忽略空值）；`long` 按根规范第 4 节的边界输出数字或字符串；时间输出毫秒时间戳并使用显式配置的时区，不用默认的 ISO 字符串；空集合输出 `[]`。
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

## 7. 事务与提交后的副作用

- 语义同 Go 第 7 节：最外层 Service 开启事务，把事务句柄作为参数传给内层 Service 和 Repository，任一步失败整体回滚。Java 方法指定了隔离级别时沿用。
- 不用环境事务 `TransactionScope`，也不用特性、过滤器或管道自动包事务。
- 请求中止的 `CancellationToken`（`HttpContext.RequestAborted`）传进数据库调用时，取消发生在提交之前会让事务回滚，按整体回滚处理；已经提交的不受影响。提交之后的清缓存和派发不传这个令牌。Java 在客户端断开时的行为没有实测，不据此声称与 Java 一致。
- 确认提交成功后，最外层 Service 直接清理相关缓存，再派发成功的操作日志和本次写入产生的推送。回滚或提交结果不确定时不派发。不建提交后队列、领域事件和 outbox。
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
- **推送**：进程内 Hub 同时承载 WebSocket 和 SSE。Java 的 `/infra/ws` 是原生 WebSocket 加 JSON 消息，用 ASP.NET Core 的 WebSocket 中间件，不用 SignalR（它有自己的协议，Vue3 接不上）；SSE 连接路径 `/infra/sse/connect`，直接写响应流。握手用 `?token=`、按租户过滤、登出或禁用后断开、慢连接用有界队列（`System.Threading.Channels` 的有界通道），照 Rust 第 9 节。公告推送按 Java 的 `transport` 参数选择，两套连接分别验收。依赖里不放 MQ 的 SDK。
- **文件**：`IFileClient` 接口，`storage` 取值和带 `@class` 的配置 JSON 照 Java。P0 先做 DB 和 LOCAL，上传设大小上限。外置存储的一致性照 Rust 第 7 节：先写对象再登记，登记失败补偿删除，删除幂等。
- **Excel 与外置存储客户端**：候选是 MiniExcel 或 ClosedXML、AWSSDK.S3 或 Minio、FluentFTP、SSH.NET，都没有选。是否进 P1、何时做，在 P1 开工前按 Rust 当时已验收的范围决定（用户已确认的做法），不是 P0、P1 的开工前提。导入时任何一张工作表损坏都整体失败，解压有大小上限。
- **操作日志与 API 日志**：操作日志由 Service 用普通方法生成，最外层在提交成功后入队，不用特性加过滤器（Action 级过滤器表达不了内层方法的日志）。API 访问日志用中间件，不改写原请求体，敏感字段按 Java `ApiAccessLogFilter#SANITIZE_KEYS` 递归脱敏，应用日志只记路径，不带查询串。
- **地区与 IP**：数据文件用 Java 同版本的 `area.csv` 和 IPv4 v2 `ip2region.xdb`。官方 C# binding 能否读 v2 文件没有核对，先用 Java 生成的样本回归，再决定用 binding 还是自己写读取。部门子树每次查库。
- **代码生成**（P2）：用 Scriban，备选是 Razor 或 C# 原始字符串。先迁一套前端模板和 C# 后端模板，生成物通过编译后再开放。

## 10. 测试

- 单测和第 3 节的依赖检查放在单测项目里，不连数据库。校验、数据范围计算、序列化、验证码判定这些纯逻辑在这里测。
- 真库集成测试放在独立的集成测试项目里，HTTP 层用 `WebApplicationFactory`，连接专用的 MySQL 和 Redis。只读取显式提供的专用库连接配置，缺少时报错退出，不回退到其它库。只跑单测项目时不报告集成测试通过。数据库不用内存替身，不指向开发库或生产库。
- 覆盖要求同 Go 第 10 节：带租户的表至少一个两租户用例；数据范围覆盖五种取值；Controller 测试断言 HTTP 状态、`code` 和 `msg`，至少包含一个单字段校验失败和一个无权限；事务测试覆盖提交后才派发、回滚时没有成功日志和推送。
- PostgreSQL 用例在集成测试项目里用单独的分类（trait 或 category）运行，汇报写明是否实跑。没有实跑记录不声明支持。
- E2E 按根规范第 6 节：共用的 HTTP 黑盒用例、断言和夹具在仓库根 `e2e/`（目前只有 `e2e/rust/`，共用部分尚未抽出），`e2e/dotnet/` 只放发布、启动、就绪检查和 .NET 专属的用例或夹具，有需要时才建。每轮独立起库。服务要能监听 `127.0.0.1` 的随机端口，并在日志里输出实际地址。
- 汇报按四层分开写：单测、真库集成、HTTP E2E、Vue3 浏览器，每层写明实际连接的数据库和配置。

## 11. 验收命令

在 `dotnet/` 下执行。SDK 装在本目录 `.dotnet/`（`scripts/install-sdk.sh` 按 `global.json` 安装），`scripts/dotnet.sh` 把 CLI 家目录与 NuGet 缓存放在本目录，不写用户全局配置：

```bash
scripts/install-sdk.sh                                    # 首次
scripts/dotnet.sh format Yudao.sln --verify-no-changes
scripts/dotnet.sh build Yudao.sln                          # 警告视为错误，含异步分析器
scripts/dotnet.sh test --project tests/Yudao.UnitTests     # 单测与依赖检查，不连库
scripts/integration-test.sh                                # 真库集成：新建专用 MySQL、Redis 后运行 tests/Yudao.IntegrationTests
../e2e/dotnet/run.sh                                       # HTTP E2E：发布服务、新建专用库、三个验证码实例
```

- 测试运行器是 Microsoft.Testing.Platform（`global.json` 的 `test.runner`），所以 `dotnet test` 用 `--project` 指定项目。不在解决方案根直接跑 `dotnet test`，它会连带运行集成测试项目。
- 集成测试只读 `YUDAO_IT_DATABASE_URL`、`YUDAO_IT_REDIS_URL`，缺少时失败，不回落到其它库；`scripts/integration-test.sh` 用 `scripts/testdb.sh` 新建随机端口、随机凭据的容器并在结束时删除，日志在 `artifacts/integration/<时间>-<随机后缀>/`（每轮唯一，可用 `YUDAO_IT_RUN_DIR` 指定）。集成测试类共用同一个库和种子账号，按程序集串行运行（`ServerFixture.cs` 的 `CollectionBehavior`）。
- `e2e/dotnet/run.sh --help` 列出选项；`--server-env YUDAO_CAPTCHA_ENABLE=false` 时用例按关闭验证码断言。

## 12. 首版范围与待定事项

- P0：登录、刷新、登出、权限信息与菜单（第一条纵切，直接对着共用 E2E 的租户查询和登录两组），验证码（先关闭验证码打通登录，再接引擎），用户与个人资料、角色、菜单、授权、部门、岗位、字典、租户与套餐（创建租户在一个事务里），五种数据范围，参数配置，文件（DB、LOCAL），登录日志，用户与角色共 7 处操作日志。
- P1：API 访问与错误日志、通知公告与推送、站内信、Redis 监控、定时任务与执行日志、`/infra/ws` 与 `/infra/sse/connect` 长连接、`/infra/sse/close`。
- P2：地区与 IP、数据源配置、代码生成、邮件与短信、社交登录与 OAuth2 管理。
- P0 不含 S3、FTP、SFTP、Excel、邮件、短信、社交登录和 MQ 广播。外置存储与 Excel 在 P1 开工前按 Rust 当时已验收的范围决定是否纳入。
- 待定，实现到对应模块时再定，定了补进本文件：
  - 已定（2026-12-06）：测试用 xUnit v3 + Microsoft.Testing.Platform；依赖检查用 NetArchTest.Rules（`tests/Yudao.UnitTests/ArchitectureTests.cs`）；异步分析器 Microsoft.VisualStudio.Threading.Analyzers 默认规则集，加 `AnalysisLevel` latest-recommended，例外写在 `.editorconfig`；专用库连接变量 `YUDAO_IT_DATABASE_URL`、`YUDAO_IT_REDIS_URL`；服务配置与 Go、Rust 同名（`YUDAO_DATABASE_URL`、`YUDAO_REDIS_URL`、`YUDAO_SERVER_ADDR`、`YUDAO_TIME_ZONE`、`YUDAO_CAPTCHA_*`、`YUDAO_LOG_LEVEL`、`YUDAO_DATABASE_MAX_OPEN_CONNS`）。数据访问用 SqlSugarCoreNoDrive + MySqlConnector，不用 SqlSugarCore 自带的旧驱动。
  - 租户是否例外采用 ORM 全局过滤器（默认不用，见第 6 节），需要单独问用户。
  - Quartz.NET 是否最终采用，取决于与 Java 样本的对照。对照不通过时，换用哪种方案要问用户。
  - IP 库的读取方式；Excel、S3、FTP、SFTP 的库；静态分析器的规则集；浏览器 E2E 工具。

## 13. 与 Java 的差异

登录纵切已有的差异（第一条由 `e2e/dotnet/test_auth_login.py` 实跑覆盖，其余三条只按源码核对，没有实跑用例）：

- `POST /admin-api/system/auth/login` 带社交参数时，账号密码通过后返回 `code` 501「功能未实现/未开启」，不签发令牌。社交登录在 P2，Java 会绑定社交用户。
- JSON 请求体上限 32 MiB，超出返回 400「请求体过大，请调整后重试」（家族统一）；Java 没有同值的限制。
- 请求体的集合字段含 `null` 成员时按系统异常（500）拒绝，Java 会保存 `null` 成员。`List<Long>` 一类的成员是 `""` 时 Jackson 同样得到 `null` 成员，.NET 也按这条拒绝。
- 登录日志的用户名、IP 截到 50 个字符，User-Agent 截到 512 个字符，`system_users.login_ip` 同样按列宽截断；Java 超长时写库失败。

下面是已选定、待实现后验证的做法，验证后在这里补上影响的接口：

- 首版不实现 Java 的权限、角色和部门子树缓存，每次查库。
- 调度停机期间错过的触发直接跳过（重启时从当前时间重建内存调度，见第 9 节），Java 默认补跑一次。集群模式的认领语义见 Go 第 9 节。
- 操作日志在事务提交后才入队。Java 在方法返回后立即异步写入，外层事务随后回滚时日志可能已经写入。
- 多个字段同时校验失败时按 DTO 属性声明顺序取第一个（第 4 节），Java 不保证顺序。
- 验证码的一级挑战与二级票据都用 `GETDEL` 原子取出（第 8 节），Java AJ-Captcha 先读后删，并发下可能多次通过。
- WebSocket 与 SSE 连接定期复核凭据，登出、禁用、令牌失效后由服务端断开（第 9 节，照 Rust 第 9 节）。Java 的 WebSocket 只在握手时校验；Java 的 SSE 在心跳时断开令牌已到期的连接，但不感知登出、禁用和撤销。这几种情形逐一对照 Java 验收。
- 外置存储登记失败时补偿删除对象（第 9 节，照 Rust 第 7 节），Java 不补偿。
