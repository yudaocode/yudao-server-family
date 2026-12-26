# Node.js 实现约定

继承[根规范](../AGENTS.md)，这里只写 Node.js 的做法。契约基线、线格式、租户、事务、测试与运行证据以根规范为准；令牌、提交后副作用这类已在 Rust、Go 确认过的家族约定，以 [Rust 规范](../rust/AGENTS.md)和 [Go 规范](../go/AGENTS.md)的对应章节为准，本文件只写 Node.js 的落点和要额外防的坑。验收进度和未验项见 [e2e/进度.md](../e2e/进度.md)。

## 1. 范围与技术栈

- 单包 NestJS，一个 Node.js 进程，不开 `cluster`。范围是芋道 Java 后端的 System 与 Infra，基线见根规范第 2 节。首批对照的管理端是 Vue3 Element Plus。
- 除 System、Infra 管理端外，还实现了 Infra 示例 demo01–03、OAuth2 开放接口（`/system/oauth2/*`）和小程序订阅消息。App 端只有三个匿名接口（第 13 节）。没有会员模块，不登记需要会员令牌的 `/app-api/infra/file/{upload,presigned-url,create}`。
- `framework/protection/` 提供基于 Redis 的限流、幂等与全局拦截器（`app.module.ts`）。参数从 path、query 与 body 取，表达式只支持受限子集，限流用 Lua 滑动窗口。Java 基线的 System、Infra 没有接口使用这两个注解。
- 数据库按 `YUDAO_DATABASE_URL` 的协议选择方言（第 6 节）。哪些数据库有运行记录见 [e2e/进度.md](../e2e/进度.md)。
- 改动 `package.json`、验收命令或 E2E 入口时，在同一次变更里更新本文件。

## 2. 已确认的选型

| 方面 | 选择 |
| --- | --- |
| 运行时 | Node.js LTS（`.node-version`、`engines`）、TypeScript `strict`、ESM、pnpm |
| HTTP | NestJS + Express 适配器、class-validator、全局拦截器与异常过滤器。换 Fastify 先问用户 |
| 数据访问 | TypeORM，只作查询构造；驱动为 mysql2、pg、mssql |
| Redis | node-redis（官方客户端） |
| 令牌 | `crypto.randomUUID()` 去连字符；BCrypt 用 `@node-rs/bcrypt` |
| 调度 | Quartz 2.5.2 `CronExpression` 的 TypeScript 移植，自写本地调度（第 9、12 节） |
| 推送 | 进程内 Hub，`ws` + SSE；跨实例传输用 node-redis、amqplib、KafkaJS、ali-ons |
| 上传 | 按 Tomcat、Spring 规则自写的 multipart 解析（第 9、12 节） |
| 外置存储 | `@aws-sdk/client-s3`、自写 FTP 连接、ssh2 |
| Excel | exceljs，版本固定 4.4.0（第 11 节） |
| 验证码 | 服务端自实现，图像用 `@napi-rs/canvas` |
| 日志 | pino |
| 接口文档 | `@nestjs/swagger`（OpenAPI 3） |
| 测试 | Vitest、Supertest |
| 代码生成 | TypeScript 模板函数，不用 velocity.js |

版本以 `package.json`（精确版本）和 `pnpm-lock.yaml` 为准。升级时注意：TypeScript 受 typescript-eslint 的上限约束；NestJS 只发布 ESM；node-redis 的 `rejectInFlight` 标为实验性（第 8 节）；exceljs 的 Long 读取包装了 4.4.0 的内部方法，版本不符会报错。

- 依赖注入一律写 `@Inject(类或令牌)`，不依赖 `emitDecoratorMetadata`，Vitest 的转译不保证输出装饰器元数据。
- BCrypt 用 `@node-rs/bcrypt` 的异步 API。哈希前先按 Spring `BCRYPT_PATTERN` 判断，不符合时按不匹配处理。密码按 Java `String#getBytes(UTF_8)` 转成字节再交给库（`user.service.ts` 的 `passwordBytes`）：孤立代理项写成 `?`，直接传字符串时 napi 写成 U+FFFD，两边互不认。本端写入的成本参数为 10，Java 基线的 `SecurityProperties.passwordEncoderLength` 默认 4。
- 与 Java 的双向互认已用固定 Java 库（spring-security-crypto 6.5.11，JDK 17）实跑：双方写入的哈希都能被对方校验，`$2a$`、`$2b$`、`$2y$` 都认。超过 72 字节时两边都只认前 72 字节；Java 的 `encode` 对超过 72 字节的密码抛异常，各写入入口都限 4～16 个 UTF-16 码元，走不到这一差异。`user.service.spec.ts` 用 Java 写出的哈希回归，升级 BCrypt 库后重新核对。
- 验证码的字体与素材随包放在 `resources/captcha/`（与 Go 相同的子集字体和 OFL 许可）。更换部署镜像时先核对 `@napi-rs/canvas` 能安装、字形正确。

没有选定的依赖见第 12 节。

## 3. 目录与依赖方向

```text
nodejs/
├── package.json            # pnpm，锁定 Node 与 TypeScript 版本
├── tsconfig.json
└── src/
    ├── main.ts             # 单进程入口
    ├── app.module.ts       # 装配模块、全局守卫、过滤器、拦截器
    ├── framework/          # 跨业务能力
    │   └── common/             # enums、exception、pojo（分页参数与结果、统一响应）、util
    ├── system/
    │   ├── role/               # controller、service、repository、dto（menu/、grant/ 同）
    │   ├── entity/             # 本模块共用的表映射
    │   └── enums/              # 每个枚举一个文件；error-code.ts 的数值和文案与 Java ErrorCodeConstants 一致
    └── infra/
        ├── api/            # 供 system 调用：参数配置、WebSocket 与 SSE 发送
        └── enums/
```

| 目录 | 允许引用的本仓库目录 |
| --- | --- |
| `app.module.ts`、`main.ts` | system、infra、framework |
| `src/system` | framework，以及 `src/infra/api` |
| `src/infra` | framework |
| `src/framework` | 无 |

- framework 的目录以 `src/framework/` 现状为准，新能力用到时再建，领域名照根规范第 5 节对齐 Java starter 的子包。Starter 枚举放在各领域的 `enums/`（apilog、db、ip、sse）。业务表、业务 DTO 和业务流程留在 system 或 infra。字典查询和标签转换放在 `framework/dict`，Excel 读写放在 `framework/excel`。
- 目录按根规范第 9 节划分：system 的 `enums/`、`role/`、`menu/`、`grant/`，`sms/client/`（每个渠道一个文件）、`sms/code/`，`mail/smtp/`，社交平台工厂在 `social/social-platform.provider.ts`；infra 的 `datasource/`、`enums/`，`file/client/`（每种存储一个文件），`codegen/` 下 engine、meta、templates，`file/filetype/regex-utils.ts`、`uri-utils.ts`，API 日志写入器的工厂在 `logger/api-log-dispatcher.provider.ts`。`hutool.ts`、`jsoup*.ts`、`mail-email.ts` 按源语义保留原名。
  - 测试资源就近 `testdata/` 是 Vitest 下的现有惯例，保留；兼容探针 `test/excel-compat/`、`test/storage-candidates/` 保持隔离依赖（R19）。
- framework 需要业务能力时（令牌校验、权限判定、租户校验、字典、操作日志和 API 日志的写入），在 framework 定义接口和注入令牌，由 system 或 infra 提供实现，`app.module.ts` 装配。
- 单包。Node.js 运行时不拦循环引用，上表的方向用 `eslint.config.js` 的路径限制规则守住，随 lint 命令检查。规则守不住时再提出拆 pnpm 工作区。
- 不建 `migrations/`，不预先建空文件或空层。

## 4. Controller、校验与线格式

- 接口文档默认关闭。`YUDAO_OPENAPI_ENABLE=true` 时允许匿名读取 `GET /v3/api-docs` 的 OpenAPI JSON。`@nestjs/swagger` 扫描 Nest 控制器。`@Route` 提供权限和租户规则，`@Field` 提供 JSON 字段类型，新增接口时按绑定位置补 `@ApiQuery`、`@ApiBody` 等声明，嵌套请求体用 `@ApiProperty` 指明类型。`data` 的结构由 `node scripts/gen-openapi-responses.mjs` 从处理函数的返回类型生成到 `framework/web/openapi-responses.generated.ts`，改动接口或响应 VO 后重跑，`openapi.spec.ts` 检查是否过期。文件等非 `CommonResult` 的响应用 `@ApiFile` 等注解声明。代码生成器为单表、树表、主子表写出同样的参数、请求与响应说明。
- Controller 只做三件事：取参、调用 service、包装响应。Express 和 Nest 的请求对象只出现在 controller 和 `framework/web`，service 与 repository 的签名里没有。
- 下列默认行为在 `framework/web` 统一处理，不在各路由各写一套：
  - Nest 的 POST 默认返回 201，Java 是 200。统一 JSON 响应的接口按根规范第 4 节返回。
  - 查询串用 `framework/web/binding/params.ts` 按 Servlet 参数表保留原名、顺序与重复值，`request-params.ts` 按 Spring DataBinder 绑定数组与下标（如 `ids[0]=1`）。不用 qs 先转换成嵌套对象。
  - JSON 数字精度：Express 的 JSON 解析用 `JSON.parse`，超出 ±2^53 的整数在进入 DTO 之前就已丢精度。解析阶段保留整数字面量的原文（`JSON.parse` reviver 的 `context.source`），再按字段目标类型转成 `bigint` 或字符串。
  - 标量转换按字段目标类型，以固定 Java DTO 的实际字段和 Jackson 2.21.4 的默认行为对照，不按类型大类统一推断。已核对的空串情形：`String` 字段保持空串；`Long` 字段视为 null（`UserSaveReqVO.deptId`）；`Set<Long>` 字段报「请求参数类型错误」，不转 null（`UserSaveReqVO.postIds`）；`byte[]`、`char[]` 得到空数组；`Object` 保留空串，所以 `NotifyTemplateSendReqVO.templateParams`、`FileConfigSaveReqVO.config`（`Map<String, Object>`）里的 `""` 值原样保留。其它类型按实际字段和反序列化器逐个对照。数字和布尔与字符串互转按 Jackson 默认：字符串字段收到数字或布尔转成字符串，数值、布尔字段收到对应的字符串转成该类型。不照搬 Rust `parse_json_body` 对可空集合的放宽（[rust/DIFF.md](../rust/DIFF.md)）。Vue3 的表单会提交 `deptId: ''`。
  - 参数校验失败、未登录、无权限、业务异常和兜底异常，由全局异常过滤器转成 HTTP 200 加 `code` / `msg`（根规范第 4 节）。拒绝按发生的层次处理，不按成功响应的形式整类排除：认证、权限这一层先拒绝的，下载、导出和 SSE 也照样返回这套 JSON，例如 Java 里未登录的 `/infra/sse/connect` 初始请求被安全管线拦下，返回 HTTP 200 加 `code` 401。进入处理函数之后的分支按 Java 该处理函数的实际状态码和内容类型返回：Java `SseController#connect` 里用户上下文不完整是 HTTP 401、`clientId` 不合法是 HTTP 400、首帧发送或注册失败是 HTTP 503，都是空响应体（固定 Java `SseController#connect`）；下载读取失败、路由边界的错误同样照 Java 实际行为。`/infra/ws` 在 Java 的安全管线里放行，未登录由握手拦截器拒绝，各分支按 Java 握手的实际响应逐一对照，不从 SSE 的结果推导。
- 校验文案写在 class-validator 装饰器的 `message` 里，取自 Java VO 的注解。失败时 `msg` 是「请求参数不正确:」加首个字段的文案。多个字段同时违规时按 DTO 字段声明顺序取第一个（同 Go 第 4 节）；Java 不保证这个顺序，记在第 13 节，共用 E2E 只断言单字段失败（[e2e/AGENTS.md](../e2e/AGENTS.md) 第 2 节）。
- 线格式由统一的拦截器和转换函数处理：
  - 数据库的 `bigint` 以字符串或 `BigInt` 读出，按根规范第 4 节的边界输出数字或字符串，不先转成 `number`。`BigInt` 不能直接交给 `JSON.stringify`。
  - `JSON.stringify` 会丢掉值为 `undefined` 的字段，可空字段显式置 `null`。空列表输出 `[]`。
  - 时间输出毫秒时间戳。驱动把 `datetime` 转成 `Date` 时依赖时区设置，连接配置里显式写时区，与对照的 Java 服务一致。
  - `LocalDate`（MySQL `DATE`，目前只出现在代码生成物）不用 `Date`：用 `framework/common/util/date/local-date.ts` 的 `LocalDate`，读出 `yyyy-MM-dd` 原文、写库用同样的文本，不经服务端时区；响应输出 `[年, 月, 日]`（Java 注册的 `LocalDateSerializer`，`write-dates-as-timestamps: true`）。请求体按 jsr310 `LocalDateDeserializer`（`json-decode.ts` 的 `localDate`）：`yyyy-MM-dd`、`T` 写法（末尾 `Z` 去掉）只取日期，整数是纪元日（毫秒时间戳超出范围、系统异常），`[年, 月, 日]`；`yyyy-MM-dd HH:mm:ss` 报类型错误。范围查询的 `LocalDate[]`（`QueryBinder#dateRange`）同 `LocalDateTime[]` 的数组规则，元素按模式取日期、回退只认 `yyyy-MM-dd`；非范围条件的单个 `LocalDate`（`QueryBinder#localDate`，Java 不带注解）只认 `yyyy-MM-dd`，带空格或 `T` 的日期时间报类型错误，多个值取第一个，`name[下标]` 为系统异常（`date-query-probe.spec.ts` 对照 `testdata/date-query-java-probe.tsv`；不带注解的 `LocalDateTime` 同理为 `QueryBinder#localDateTime`，只认 ISO 的 `T` 写法）。逐条对照 Java 基线实跑（`src/framework/web/json/testdata/local-date-java-probe.tsv`）。
- 每条路由用装饰器登记 Java 的权限码，字符串与 `@PreAuthorize` 一致，由全局守卫判定：菜单查不到就拒绝，`super_admin` 放行，免登录的接口显式标出。不用 CASL。
  - 参数绑定与校验先于权限判定（Java 的 `@PreAuthorize` 在参数解析之后）：守卫只登记待判定的权限码，处理函数绑定参数后调用 `ctx.authorize()`，或由 `ctx.tenantScope()` 先行判定。
  - `PendingPermissionInterceptor` 兜底：处理函数返回时仍有未判定的权限码，记一条 ERROR（「处理函数没有判定权限码」）并在写出结果前补判，无权限返回 403、不写出结果。处理函数在判定前抛出业务异常（参数错误 400 以外的 `ServiceException`）时同样先补判，无权限改为 403，不向无权限的用户暴露业务结果（如数据是否存在），因为 Java 的业务异常只会出现在 `@PreAuthorize` 之后；参数错误和系统异常照原样抛出。兜底发生在处理函数执行之后，有写操作的路由必须显式判定；用 `@Res()` 直接写响应的处理函数兜不住，必须在写出前判定。
- 接口文档对照 Java 时只看路径、方法、参数位置和鉴权。

## 5. Service 与错误

- Service 和 Repository 默认是具体的 provider 类。接口只用在两种情况：framework 反向调用业务（第 3 节），或者确实有多个实现，例如文件存储、推送发送器、验证码存储。
- 业务错误抛 framework 定义的业务异常，带 Java 的错误码和文案，由全局过滤器转成响应。service 不构造 HTTP 响应。
- 写操作先校验后落库，校验拆成 `validate` 开头的方法。
- Java 没有的缓存不加。缓存名、键格式和失效时机照 Java。
- 每个 Promise 都要 `await` 或显式处理。ESLint 的 `@typescript-eslint/no-floating-promises` 和 `no-misused-promises` 设为错误。

## 6. Repository、TypeORM、租户与数据范围

- TypeORM 只当查询构造用：读用 QueryBuilder，写用显式的 insert、update 并列出要写的列。`synchronize` 关闭，不用 `@DeleteDateColumn`（它按时间列工作，芋道的 `deleted` 是 0 / 1 标志），不注册改写查询的订阅器。
- repository 方法通过参数接收 `EntityManager`，在连接池和事务上都能运行，自己不开启也不提交事务。
- 主键生成和逻辑删除（查询加 `deleted = 0`，删除写 `deleted = 1`）都经 `framework/db` 的统一入口，各 repository 不自己处理。
- 方言由连接决定（`createDataSource` 按 `YUDAO_DATABASE_URL` 的协议分派：`mysql://` 与 `mariadb://` 用 mysql2（MariaDB 使用独立方言生成共享锁），`postgres://`、`postgresql://` 用 pg 8.23.1），判断用 `columns.ts` 的 `isPostgres(manager)`，方言片段集中在 `framework/db`（照 Go 第 6 节与 yudao `DbTypeEnum`、`SqlDialectUtils`）：
  - 主键：MySQL 用自增列；PostgreSQL 的表没有默认值，`insertRow` 先取 `nextval('<表名>_seq')` 写入 `id` 再插入，返回实际主键，对应 Java 在 PostgreSQL 上的 `IdType.INPUT` + `@KeySequence`（插入前无条件覆盖，请求里带的 id 不生效）。`@KeySequence` 不同名的登记在 `SEQUENCE_OVERRIDES`（9be291b 只有 `system_oauth2_refresh_token` 取 `system_oauth2_access_token_seq`）。各 service 的 `insertedId(请求的 id, insertRow 的结果)` 只返回后者。
  - 列类型：`deleted` 在 PostgreSQL 是 `int2`，写 `1`/`0`，不能写 `true`；其余 `bit(1)` 列是 `bool`，读出 boolean（`bitToBoolean` 兼容），写入与比较用绑定参数 `true`/`false`，不能与整数字面量比较。`tinyint` 是 `int2`。
  - 时间：`timestamp`（不带时区）与 `date` 的类型解析器在本连接池换成原文（oid 1114、1082，不改 pg 的全局解析器），经 ZoneClock 换算，同 MySQL 的 `dateStrings`。PostgreSQL 存到微秒。请求体里带偏移的 ISO 日期时间按 JDBC 四舍五入到微秒，毫秒以下的部分在 `Date` 之外保留到写入，响应仍是毫秒时间戳。
  - 片段：`dialect.ts` 的 `findInSet`（MySQL `FIND_IN_SET(:p, 列) <> 0`，PostgreSQL `POSITION(',' || CAST(:p AS VARCHAR) || ',' IN ',' || 列 || ',') > 0`）；`clean.ts` 的分批物理删除（PostgreSQL 的 DELETE 不支持 LIMIT，按主键 `id` 子查询）；`schema-check.ts` 按 `DATABASE()` 或 `current_schema()`，别名一律小写；`where.ts` 的 `jsonContainsIfPresent`（代码生成物的多选条件，PostgreSQL 为 `CAST(列 AS jsonb) @>` 单元素数组）；`dialect.ts` 的 `quoteIdentifier`、`qualifiedColumn`、`selectColumnsAs`（代码生成物引用取自表结构的列名：MySQL 反引号、PostgreSQL 双引号，同种引号写两次）。原生 `manager.query` 的占位符两边不同（`?` 与 `$n`），能用 QueryBuilder 的不写原生 SQL。`affectedRows` 兼容 PostgreSQL 原生 DELETE 返回的 `[rows, rowCount]`。
  - 字符串比较是否区分大小写：MySQL 取决于列的排序规则（`utf8mb4_unicode_ci` 不区分），PostgreSQL 默认区分；两边各自与同一种库上的 Java 一致。
  - 逐模块的差异（其余模块两种库走同一份代码、同一批用例）：
    - 租户：按域名查租户（`tenant.repository.ts`、`tenant-admin.repository.ts` 的 `websites`）用 `findInSet`。序列校准见下面「PostgreSQL 部署」。
    - 邮件：日志分页按收件人查 `to_mails` 用 `findInSet`。
    - 短信：签发锁为会话级 advisory 锁（第 13 节「短信」）。
    - OAuth2：令牌的逻辑删除写 `deleted = 1`；登出的 `deleteByRefreshToken`（Java `delete(Wrapper)`，不填充审计列）在 MySQL 上由列的 `ON UPDATE` 改 `update_time`，PostgreSQL 没有 `ON UPDATE`，`update_time` 保持原值（按 `delete(Wrapper)` 不填充推断与 Java 在 PostgreSQL 上相同，没有对照 Java 实跑）。
    - 字典：类型删除用 QueryBuilder（同时写 `deleted`、`deleted_time`）。
    - 文件：主配置条件绑定布尔参数。
    - 定时任务：显式负数编号的检查只在 MySQL 上做（第 13 节）。
    - 数据源配置与代码生成：PostgreSQL 的连接与 `pg_catalog` 表结构（第 13 节）。
    - 显式编号的创建（第 13 节「请求里的 id 照写」）：PostgreSQL 由序列覆盖。
- **SQL Server 主库**（`sqlserver://用户:密码@主机:端口/库名`，驱动 mssql 12.8.9，判断用 `isSqlServer(manager)`）与上面的差异：
  - 地址参数只接受 `encrypt`（默认 true）与 `trustServerCertificate`（默认 false），取值 `true`、`false`，含义同 mssql-jdbc；自签名证书要写 `trustServerCertificate=true`。
  - 主键是 IDENTITY 列，`insertRow` 取 `OUTPUT INSERTED.id`。请求里带的 id 照写，数据库报错 544（`IDENTITY_INSERT` 为 OFF），按系统异常返回、不写入。
  - 时间：`datetime2`、`date`、`time` 由 `database.ts` 的 `sqlServerDriver` 换成墙上时间文本，精确到毫秒。`bigint` 读成字符串，`bit` 读成 boolean。
  - 会话：mssql 只在事务里固定连接，所以 `DbSession` 在 SQL Server 上就是一个事务，写入要 `commit()` 才生效。短信签发锁用 `sp_getapplock`（`@LockOwner = 'Transaction'`），按库隔离，随事务结束释放。验证码先提交再发送。
  - 行锁：`UPDLOCK` 与共享锁相容，建租户与删套餐会同时通过检查，所以共享锁也加 `UPDLOCK`。加共享锁统一走 `where.ts` 的 `lockRows`，不直接写 `setLock('pessimistic_read')`。
  - 代码生成：列的 Java 类型照 Generator 的 `SqlServerTypeConvert`，与其它数据库不同，如 `decimal` 是 Double。
  - 部署：导入根 SQL 之后、首次创建租户之前，由部署方执行一次 `sqlcmd -b -h -1 -W -d <库名> -i nodejs/scripts/sqlserver-after-import.sql`，把 `system_tenant` 的自增值推过种子数据已用的租户编号。原因同下面的「PostgreSQL 部署」：不执行时新租户取到 167～172，报 1_002_002_001。只前移、可重复执行。
  - 部署前先确认所用版本里带有这份脚本。有 E2E 运行记录之前不算已支持，见 [e2e/进度.md](../e2e/进度.md)。
- **PostgreSQL 部署**（`scripts/postgresql-after-import.sql`，根 SQL 不改，服务不执行、不改序列）：导入原样 `sql/postgresql/ruoyi-vue-pro.sql` 之后、接续已有数据（Java 或其它实现写过的库、迁移或只导数据的恢复）之后，由部署方用部署账号执行一次 `psql -X -v ON_ERROR_STOP=1 -d <库名> -f nodejs/scripts/postgresql-after-import.sql`（照 Rust `deploy/postgresql-after-import.sql`）。它把两条序列推过已用的编号，只前移、可重复执行，末尾按同样的候选重扫核对，以 NOTICE 输出 `next`、`used`：
  - 只扫描、读写 `current_schema()`，所有业务表与序列都限定 schema。固定表、序列缺失时停止，不借用 search_path 中其它 schema 的同名对象。 业务 schema 内带整数 `tenant_id` 的分区若归属其它 schema 的根表，部署脚本会在修改序列前停止，避免漏算编号。
  - `system_tenant_seq`：推到 `system_tenant.id` 与当前 schema 里所有整数 `tenant_id` 列（候选从 `pg_catalog` 列出，含分区表的父表；不用只列出有权限之表的 information_schema）的最大值。原样脚本的序列从 167 开始，而种子 `system_role` 已有租户编号 167～172 的「租户管理员」，不执行时首次创建租户取到 167，报 1_002_002_001「已经存在名为【租户管理员】的角色」，整体回滚但序列照样前移（Java 9be291b8 用同一序列，按源码相同）。执行后首次创建取 173。
  - `system_oauth2_access_token_seq`：Java 的 `OAuth2AccessTokenDO`、`OAuth2RefreshTokenDO` 都标 `@KeySequence("system_oauth2_access_token_seq")`（本服务 `SEQUENCE_OVERRIDES` 相同），推到两张令牌表主键的最大值；`system_oauth2_refresh_token_seq` 不用、不动。原样导入时两张表为空，不改。
  - 前提：导入已提交，所有会从这两条序列取号或写带 `tenant_id` 表的进程（本服务各实例、Java、迁移任务）已停止并断开，`setval` 不随事务回滚、读最大值与 `setval` 之间不是原子的；序列若改过 CACHE，旧会话预取的编号仍会发出。
  - 账号与权限：部署账号要 schema 的 USAGE、全部表的 SELECT（候选表与令牌表）、两条序列的 SELECT 与 UPDATE（`setval` 要 UPDATE），并且能看到候选表的全部行。服务运行账号只需：库的 CONNECT、schema 的 USAGE、业务表的 SELECT/INSERT/UPDATE/DELETE、序列的 USAGE（`nextval`）；它执行本脚本报「当前账号对序列 system_tenant_seq、system_oauth2_access_token_seq 缺少 SELECT 或 UPDATE 权限」，序列不变。运行账号的这组权限只在 `test/integration/pg-deploy-sequence.it.ts` 覆盖的租户创建、令牌签发上实跑过（服务的全部接口仍以超级用户跑 E2E）。
  - 行级安全：脚本不关闭、不绕过 RLS。先用 `row_security_active` 列出对当前账号生效 RLS 的候选表（`system_tenant`、两张令牌表与全部带 `tenant_id` 的表），有就报错退出、两条序列都不改；再把本事务的 `row_security` 设为 off（同 pg_dump：会被策略过滤的读取改为报错，对超级用户、BYPASSRLS 与未设 FORCE 的表所有者不生效）。可见性不足时由 DBA 换用表所有者（表未设 FORCE）或有 BYPASSRLS 的部署账号。
  - 一次读完再推进：一个 DO 块里先检查 RLS 与两条序列的权限、读完全部最大编号，之后才对两条序列 `setval`，任一检查或读取失败两条都不动；`setval` 不随事务回滚，两次 `setval` 之间第二次失败（执行中途被撤权）时第一条已前移，补齐条件后重复执行即可（只前移）。
  - 上述行为由 `test/integration/pg-deploy-sequence.it.ts` 覆盖：未执行时首次建租户失败回滚、执行后取 173、重复执行不变、接续 Java 按同一序列写入、已用编号越过序列、RLS 与分段权限。`e2e/nodejs/run.sh --db postgresql` 与 `scripts/integration.sh --db postgresql` 导入后都执行这个文件（本轮账号是镜像的初始超级用户）。Java 的写入只按源码用 `nextval` 模拟，没有在 PostgreSQL 上起 Java。
- `create_time`、`update_time`、`creator`、`updater` 由应用写入（PostgreSQL 的脚本没有 `ON UPDATE`）。 MyBatis-Plus 自动填充的 creator、updater 在匿名操作时写 NULL（`framework/db/columns.ts`），按条件的 `update(null, wrapper)`、`delete(wrapper)` 不填充。
- 租户按根规范第 5 节和 Go 第 6 节：repository 方法必须有租户作用域参数，从 `framework/tenant` 的入口取已经加好条件的 QueryBuilder。不用 AsyncLocalStorage（nestjs-cls 一类）或 ORM 扩展隐式加条件，它覆盖不到原生 SQL、联表里的其它表和没有请求上下文的定时任务。AsyncLocalStorage 只用来带请求编号和日志字段。
- 每个业务模块一份忽略租户的表清单，对应 Java 的 `@TenantIgnore` 实体，逐项写依据。临时忽略租户显式构造并写明原因。
- 数据范围只在 `system_users`、`system_dept` 两个 repository 里显式拼条件，规则同 Go 第 6 节。缺少登录用户上下文时拒绝请求，关闭数据范围用显式参数并写明原因。
- 业务 SQL 留在所属功能的 repository 里。`framework/db` 只放与业务表无关的方言辅助。

## 7. 事务与提交后的副作用

- 语义同 Go 第 7 节：最外层 service 开启事务，把 `EntityManager` 作为参数传给内层 service 和 repository，任一步失败整体回滚。Java 方法指定了隔离级别时沿用。
- 不用基于 AsyncLocalStorage 的 `@Transactional()` 一类装饰器。
- 漏写 `await` 的写入可能在提交之后才执行，出错也不会让事务回滚，靠第 5 节的 lint 规则拦住。
- 客户端断开不会取消处理函数，事务照常执行并提交。不要把断开当作回滚。Java 只实跑过短信验证码签发（`e2e/tests/test_system_sms.py` 的断开用例）：断开后照常提交并发送一次。其它接口没有逐个对照。
- 确认提交成功后，最外层 service 直接清理相关缓存，再派发成功的操作日志和本次写入产生的推送。回滚或提交结果不确定时不派发。不建提交后队列和 outbox。
- 权限撤销和令牌失效以数据库为准，查询失败时拒绝授权。日志和在线推送尽力交付，进程崩溃时可能丢失。

## 8. 认证、缓存与验证码

- 令牌用 `crypto.randomUUID()` 去掉连字符，是 32 位小写十六进制。表、Redis 键和租户语义按 Rust 第 9 节：按令牌值识别是全局的，刷新、登出只在令牌所属租户内进行，签发与撤销按同一顺序加行锁。不用 Passport 加 JWT，守卫直接查令牌。
- BCrypt 与 Java 双向互认，写法见第 2 节。用异步 API，不阻塞事件循环。没有实现 Java 的 mock 登录。
- Redis 键名、TTL 和租户后缀照 Java。一次性消费用 `GETDEL`。
- Redis 等待有上限（`framework/redis/redis.ts`）：关闭离线队列，断线期间命令立即失败；命令超时 1 秒并开启 `rejectInFlight`，已发出但收不到回复的命令也按时失败（该选项在 node-redis 6.4 标为实验性，升级时复核）；连接超时 2 秒。访问令牌缓存在事务提交后写入、删除，失败只记日志，签发、刷新、登出以数据库为准，Redis 故障时每条缓存命令最多多等 1 秒。守卫直接查库，不读这份缓存。验证码依赖 Redis 存取挑战，Redis 故障时验证码接口和开启验证码的登录直接失败。
- 验证码按家族做法：
  - 支持 `blockPuzzle`、`clickWord`、`pictureWord` 三种模式，默认 `blockPuzzle`，一次部署配置一种。键格式与 Java 一致。
  - 服务端逻辑在 `framework/captcha` 自实现：挑战生成、距离或坐标判定、过期、一二级票据的原子消费和登录时的二次校验。Java 基线与 AJ-Captcha 示例（含官方 Go 示例）只用来对照接口、图片格式和前端行为，`pictureWord` 按 Java 的 `PictureWordCaptchaServiceImpl`。
  - 第三方依赖只用于通用的图像合成和字体渲染。字体随包内嵌并附许可。
  - 验证覆盖三种模式的获取、校验、登录二次校验，以及失败、过期和重复提交，连接真实 Redis，并与 Vue3 的三种组件联调。

## 9. 调度、推送、文件与日志

- **进程内事件**：邮件发送使用 Node.js 原生 `EventEmitter`。单例 `MailService` 初始化时订阅 `mailSend`，模板开启且 INIT 日志写入成功（单条自动提交）后才发布。监听器用 `runBackground` 登记独立任务并异步投递，对应 Java `MailProducer` 和 `MailSendConsumer`。异常日志只记编号和类型，不打印事件或异常正文。HTTP 排空后沿用邮件的停机等待和取消机制。事件不持久化、不跨进程。

- **调度**：任务生命周期、本地模式、执行约束（含手动触发）与集群模式按 Go 第 9 节「调度」「两种模式共用的执行约束」「集群模式」三条。处理器里的同步重计算会卡住事件循环上的时钟和续租，这类处理器放到 `worker_threads`。不用 `@nestjs/schedule` 的代码内定义任务，也不用 BullMQ。默认本地模式只在一个进程里调度。设置 `YUDAO_JOB_CLUSTER_ENABLE=true` 后以 Redis 认领，见 `framework/job/cluster.ts`。每秒同步任务，未变更的计时器保留。认领时按 Redis 时间判断：尚早的等到点再认领（合计最多 5 秒、不占锁），迟到超过 5 秒的跳过。处理器忙时每 200 毫秒再认领，等过锁的触发和等待期间到点的后续触发不算迟到，逐个补上，落后超过 60 秒的合并成一次。取得锁后按库里的最新定义复核，确定执行才登记计划时刻；没有登记就释放的，其它实例仍可认领。复核时任务已暂停的不登记，恢复后再执行。认领、登记和执行前的续租没有应答时，用同一令牌重发。创建、修改在写库事务里先锁 `infra_config` 编号最小的一行再查重（表里至少要有一行，已删除的也算），不同实例不会建出同名任务。续租失败或失锁都中止执行信号并停止重试。
  - Cron（`framework/job/cron.ts`、`cron-next.ts`）：逐行移植 Quartz 2.5.2 `CronExpression` 的解析与 `getTimeAfter`（同 Go `framework/job`，许可见该目录 `LICENSE`、`NOTICE`）。`calendar.ts` 用纯算术模拟 lenient `GregorianCalendar`：时区偏移取 `Intl.DateTimeFormat`（按时区与年份缓存、逐日采样后二分到秒），1600 年以前用 1600 年的偏移、2500 年以后按 400 年周期平移；墙上毫秒绝对值超过 2^52 时改用 BigInt 并按 int64 回绕，与 Java long 溢出一致（极端步长的年份上界样本依赖这一点）。`java-chars.ts` 是 JDK 17 `Character#toUpperCase`、`Character#digit` 的生成表（生成脚本不在仓库里，目前不能在仓内重建；需要改表时先补生成脚本，见根规范第 9.4 节）。`cron.spec.ts` 对照 Go 的 Java 实跑样本：`testdata/quartz_probe.tsv.gz` 9740 条（解析结果、错误文案、下一次触发，含 Africa/Casablanca 等时区）与 `year_bound_probe.tsv` 210 条全部一致；Node ICU 的时区数据（2026b）与 JDK 对照数据相同时成立，升级 Node 后重跑。
  - 调度器（`framework/job/scheduler.ts`）照 Go `framework/job.Scheduler`：每个调度中的任务一个计时器（超过 2^31-1 毫秒分段重排，计时器 `unref`），同一处理器同一时刻只执行一次。到点时仍在执行（含重试）则等它结束，其间错过的各次逐个补上，落后超过 60 秒合并为一次；等待期间任务被暂停、删除或重新调度则不再执行。手动触发同样排队，删除时取消尚未开始的，暂停不取消。暂停保留下一次计划时刻，恢复时已过的按同样规则补上，只存在内存，重启后不补。执行日志的创建与记结果各自限时 10 秒（超时只放弃等待，不取消已发出的语句）。处理器签名 `execute(param, signal)`，停止时到期中止 `signal`。
  - 生命周期：`onModuleInit` 登记处理器（infra 三个清理任务、system 的 `tokenCleanJob` 与 `demoJob`），`onApplicationBootstrap` 读库调度（跳过处理器未登记的开启任务），`beforeApplicationShutdown` 先 standby（不再触发、不开始新的尝试），`onApplicationShutdown` 至多等 10 秒、到期中止处理器后再等 3 秒。
  - 任务改动（`infra/job/job.service.ts`）照 Go：一把进程内的 Promise 链锁串行查重、写库与替换调度。创建、修改在同一事务中先写库，再以写入后的时刻按 Quartz 计算首次触发。没有下次触发则回滚。MySQL 明确报告语句失败（数字 `errno`、字符串 `sqlState`、非 fatal）或 PostgreSQL 返回 ERROR（五位 SQLSTATE）时保持当前调度，连接中断等提交结果不明的错误重读涉及的任务再对齐。创建时写库结果不确定（如提交成功但回执丢失）按 `insertRow` 在发出 INSERT 之前确定的主键重读（`InsertKey`：PostgreSQL 为取到的序列值，MySQL 为请求里的显式 id，都没有时按写入的列重读），不按请求里的 id。`test/integration/job-create-receipt.it.ts` 用真实 `JobService`、`insertRow` 与受控的写库替身覆盖：正常创建；显式 id 已提交但回执缺失（只按实际主键重读 1 行、调度一次、不重复写入）；插入后真正回滚（重读为空、不调度）；不带 id 回执缺失（按列重读）；请求的 id 已被别的任务占用（PostgreSQL 写到新主键并按它恢复、不读回不调度那一行，MySQL 主键冲突是确定未写入、不重读）。客户端断开不取消请求（第 7 节），写库照常提交、调度随之更新。
  - `demoJob` 的结果按 `ConcurrentHashMap` 放入后的遍历顺序输出，复用 `framework/common/util/properties/properties.ts` 的 `ChmTable`（`new ConcurrentHashMap<>()` 的默认容量与 `Long#hashCode`）。
- **推送**（`framework/websocket`、`framework/sse`，对应 Java 的 `framework.websocket`、`framework.sse`；装配在 `infra/websocket/websocket.module.ts`、`infra/sse/sse.module.ts`；发送入口 `infra/api/websocket-sender.api.ts`、`sse-sender.api.ts`；两者共用的连接用户与凭据复核在 `framework/security/connection-user.ts`）：会话留在进程内，`framework/mq` 负责跨实例传输。`YUDAO_WEBSOCKET_SENDER_TYPE`、`YUDAO_SSE_SENDER_TYPE` 分别配置为 `local`（默认）、`redis`、`rabbitmq`、`kafka` 或 `rocketmq`。发布实例只通过订阅投递一次。Redis 复用 `YUDAO_REDIS_URL`，频道为 `RedisWebSocketMessage` 和 `RedisSseMessage`。其它发送器分别使用 `YUDAO_RABBITMQ_URL`、`YUDAO_KAFKA_BOOTSTRAP_SERVERS`、`YUDAO_ROCKETMQ_NAME_SERVER`，按协议用 `YUDAO_WEBSOCKET_SENDER_` 或 `YUDAO_SSE_SENDER_` 加 `TOPIC`、`CONSUMER_GROUP`、`EXCHANGE`、`QUEUE` 覆盖名称，默认前缀为 `yudao-server-websocket`、`yudao-server-sse`。RocketMQ 预建主题。RabbitMQ 用 amqplib 每实例独立队列；Kafka 用 KafkaJS 每实例独立消费组；RocketMQ 用 ali-ons 广播，消费位置保存在内存中。RabbitMQ、Kafka 发布最多等 5 秒（`framework/mq/within.ts`）：RabbitMQ 超时向调用方报错，Kafka 只记日志（同 Java）。超时不代表服务器没有收到，不自动重发。RabbitMQ 断线由 amqplib 原生恢复；只有通道关闭、或队列被删除时主动断开连接，让它重新声明交换机与队列。Kafka 主题已存在时不发创建请求，账号可以没有创建权限。总线在 `onApplicationShutdown` 关闭，停机期间仍在处理的请求照常发布。
  - WebSocket 路径 `/infra/ws`，用 `ws` 实现原生协议和 `{type, content}` JSON 消息，不用 socket.io。`http.Server#shouldUpgradeCallback` 只把路径恰为 `/infra/ws` 的升级请求交给 `upgrade` 事件，事件里为它建普通响应对象、交给 Express 走完同一条中间件链（CORS、认证，令牌取 `Authorization` 头或 `token` 参数），由 `WebSocketHub.middleware()` 按 Java 握手拦截器与 Spring 6.2.19 `AbstractHandshakeHandler` 的顺序判定，失败时用该响应对象写出，成功时交给 `ws` 升级。
  - SSE 照 Java `yudao.sse.enable`（`YUDAO_SSE_ENABLE`，默认 false）：开启时登记 `/infra/sse/connect`、`/infra/sse/close`，直接写响应流（不用 `@Sse()`）；关闭时这两条路由不登记（404），`get-config` 与 `send-demo` 照常登记。心跳、僵尸连接、`retry`、close 事件照 Java `SseHeartbeatScheduler`、`SseEmitterSessionManager`。
  - 发送一律带租户（`WebSocketSenderApi`、`SseSenderApi`，忽略租户的上下文调用按系统异常），按租户过滤、登出或禁用后断开、慢连接有界，照 Rust 第 9 节；与 Java 的差异见第 13 节「WebSocket 与 SSE」。公告推送按 Java 的 `transport` 参数选择，两套连接分别验证。
- **文件**（`infra/file`）：`FileClient` 接口，`storage` 取值和带 `@class` 的配置 JSON 照 Java（`file/client/client-config.ts`，字段转换照 hutool `JSONUtil.toBean`）。支持 DB、LOCAL、S3（AWS SDK）、FTP（`ftp-connection.ts` 实现 PASV/EPSV、PORT/EPRT）与 SFTP（ssh2，每次操作新建连接，握手按每次等待 3 秒计时）。生产按 Java `FileServiceImpl#createFile` 先写对象再登记，登记失败不补偿。同日同名可能覆盖已有对象，多条 `infra_file` 可指向同一路径。失败补偿的样板与限制见第 11 节「外置存储样板」。
  - 上传：不用 Multer，它的底层 busboy 无法照 Spring `ContentDisposition#parse` 处理 `filename*`、RFC 2047 编码字、参数名大小写和 `filename =`。用同 Go `framework/web/multipart.go` 的自写解析（`framework/web/binding/multipart.ts`、`content-disposition.ts`，不引入依赖）：请求体已由 `rawBodyMiddleware` 读入内存（上限 32 MiB），按 Tomcat 默认的上限解析（单个部件 16 MiB、最多 50 个部件、部件头 512 字节、普通字段合计 2 MiB），分界符规则照 Go `mime/multipart`；超限 400「上传文件过大，请调整后重试」，其它格式错误按系统异常，判定时机照 `DispatcherServlet#checkMultipart`（401、租户守卫之后，查找处理器之前）。文件名与部件分类对照 Go 的 Java 实跑样本（`framework/web/binding/testdata/*`：`form_data_part_cases.json` 41 条、`spring_disposition_valid_cases.json` 69 条、`spring_filename_probe.jsonl` 54 条）。
  - 类型识别：`infra/file/filetype` 是 Go `filetype` 包（Tika 3.3.1 `tika-mimetypes.xml` 的魔数、根元素、文件名模式）的 TypeScript 移植，资源在 `resources/tika/`；对照 Go 的 Java 实跑样本（`detect_cases.tsv` 2210 条、`magic_samples.tsv.gz` 4235 条、`name_cases.tsv` 444 条、`ext_cases.tsv` 112 条、`xml_root_cases.tsv` 100 条）与内部模型转储的 SHA-256 全部一致。上传校验与下载响应头对照 `infra/file/testdata/upload_probe.tsv.gz`（377 份语料各配 59 个文件名，22243 条），路径、URL 与配置转换对照 `java_probe.jsonl` 452 条（`file.spec.ts`）。
  - 下载 `/admin-api/infra/file/{configId}/get/**` 登记为 Express 的 `:configId/get/*path` 与 `:configId/get{/}`；路径取原始 URI 第一个 `/get/` 之后的部分，照 `HttpUtils#decodeUrlPath` 解码。测试上传的图片 `resources/file/erweima.jpg` 取自 Java（MIT，许可见同目录）。
- **Excel**（`framework/excel`，exceljs）：导入只读 XLSX，解析前按流式计数检查解压总量，上限 256 MB。导出按请求缓存字典，默认空单元格不写，日期格式码为 `yyyy\-mm\-dd\ hh:mm:ss`；Java/POI 的带样式空单元格与日期格式码由 `poiExactCells` 开关控制。
  - 读取规则自己写：按表头文字匹配列、读全部工作表、首尾只去不大于 U+0020 的字符（同 `String#trim`）后判空行、字典只认文本标签。
  - `Long` 列读成 `bigint`，不经 `number`。文本单元格同 Fesod `new BigDecimal(文本).longValue()`，超出 Long 取低 64 位。数值单元格取 `<v>` 原文，按 15 位有效数字、HALF_UP 舍入后再取 long（同 Fesod）；exceljs 的公开 API 只给 double，第 16 位起会与 Java 不同，所以在 `parseFloat` 之前取下原文（`exceljs-number-source.ts`）。
  - 导出时 Long 写文本，日期序列值逐步照 POI `DateUtil.getExcelDate` 计算，不直接传 `Date`。
  - 与 Java 的差异：不读 Excel 97-2003（BIFF）和 CSV。文件名是 `.xls` 而内容为 XLSX 的照常读取，同 Java 的模板下载。
- **操作日志与 API 日志**：操作日志由 service 用普通函数生成，最外层在提交成功后入队，不用拦截器加装饰器（控制器层表达不了创建租户这类内层方法的日志）。API 访问日志不改写原请求体，敏感字段按 Java `ApiAccessLogFilter#SANITIZE_KEYS` 递归脱敏，应用日志只记路径，不带查询串。应用日志的 `err` 字段走 `framework/common/exception/error-serializer.ts` 的白名单（类型、消息、错误码、调用帧、最多三层 cause），不用 pino 默认序列化器：TypeORM 的 QueryFailedError 会带出 SQL、绑定值和驱动错误，数据库错误只留 `code`、`errno`、`sqlState`；SyntaxError（请求体 `JSON.parse` 失败的原始 cause，V8 消息带出错位置前后的原文）只留出错位置；其它消息里引号内的字面量替换成 `?`；堆栈先去掉消息原文再取调用帧。`e2e/nodejs/run.sh` 用随机探针检查畸形请求体不进入三个实例的日志。
- **地区与 IP**（`framework/ip`、`system/ip`）：数据文件用 Java 同版本的 `area.csv` 和 IPv4 v2 `ip2region.xdb`（`resources/ip/`，来源与许可见同目录 `NOTICE`），第一次使用时整份读入内存。没有用官方 javascript binding，按 Go 的做法移植 ip2region 2.7.0 Java 绑定 `Searcher` 的 `checkIP` 与二分查找（`Integer#parseInt` 复用 `framework/web/json/json-decode.ts` 的 `javaParseInteger`，Unicode 十进制数字同 JDK 17）；`ip.spec.ts` 对照 Go 的 Java 实跑样本（`testdata/cases.tsv` 196 条，`IPUtils#getAreaId` 的结果与异常类型）全部一致。部门子树每次查库。
- **代码生成**（`infra/codegen`，照 Go `internal/infra/codegen`）：模板写成 TypeScript 函数（模板字符串拼接），没有用 velocity.js。
  - 表结构读取（`meta.ts`）照 MyBatis-Plus Generator 3.5.x 的 MySQL 查询与类型转换，PostgreSQL 经 `pg_catalog`（第 13 节）；主库（编号 0）用本服务的 TypeORM 连接，其它数据源按 JDBC 地址用 mysql2 或 pg 现开现关的连接（数据源配置的地址转换同第 13 节「数据源配置」）。导入默认值（`builder.ts`）照 `CodegenBuilder`，命名工具（`naming.ts`）照 hutool 与 MyBatis-Plus。
  - 菜单 SQL（`templates-sql.ts`，含各数据库分支）与 Vue3 Element Plus 的 `index.vue`、`{类名}Form.vue`、`api/.../index.ts`（`templates-vue3.ts`）照 Java Velocity 模板逐字移植，经 `prettyCode` 同 Java 收尾；`engine.spec.ts` 用 Go 的 56 组表定义（其中 40 组随机含特殊字符，`testdata/fixtures.json`）比对 Java 实跑输出的 SHA-256（`testdata/golden.json`，取自 Go），全部逐字节一致。Vue 输出与 Go 相同。
  - 后端生成本仓库风格的 NestJS 代码（`templates-node.ts`）：`nodejs/src/{模块}/{业务}/{业务}.repository.ts`、`service.ts`、`dto.ts`、`controller.ts`、`module.ts`、`error-code.ts`，排在 SQL 与 Vue 之前，共 10 个文件。`generated-compile.spec.ts` 把每组生成物（另加一组怪异标识符）写进 `src/` 下的临时目录，跑 `tsc --noEmit` 与 `eslint --max-warnings 0` 后删除（约 15 秒）。
  - 时间列分开：`LocalDateTime`（`datetime`）是 `Date`，按服务端时区换算，响应毫秒时间戳；`LocalDate`（`DATE`）是 `LocalDate`，读写 `yyyy-MM-dd`、响应 `[年, 月, 日]`、请求体 `localDate`（第 4 节）。`LocalTime`（`TIME`）的读写与查询按文本处理，没有对照 Java。
  - 查询条件照 Java `pageReqVO.vm` 的类型与注解：
    - BETWEEN 是带 `@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")` 的 `LocalDate[]`（`query.dateRange`）：接受 `yyyy-MM-dd` 与带空格的日期时间、取日期，拒绝 `T`。
    - `=`、`!=`、`>`、`>=`、`<`、`<=` 与 LIKE 是不带注解的标量：`LocalDate` 用 `query.localDate`，只认 `yyyy-MM-dd`；`LocalDateTime` 用 `query.localDateTime`，只认 ISO（`T` 不区分大小写，秒与小数可省），带空格、只有日期、带偏移或时区、毫秒时间戳都报类型错误，值按服务时区的墙上时间比较。
    - 请求体（JSON DTO）是 `LocalDateDeserializer`，与查询相反地接受 `T`、拒绝带空格。
  - 日期列的 LIKE：Java 生成的 Mapper 对日期列编译不过，只对照到绑定与 400 文案，绑定成功之后的查询由 Node 自定（`framework/db/where.ts`）。列按方言显式格式化成文本再 `LIKE '%值%'`，值不经时区换算，只含数字与 `-`、`:`、`.`、空格，没有通配符。
    - `localDateLikeIfPresent`：MySQL `DATE_FORMAT(列, '%Y-%m-%d')`，PostgreSQL `to_char(列, 'YYYY-MM-DD')`，效果等同按天相等。
    - `localDateTimeLikeIfPresent`：列格式化到微秒；值的小数去掉末尾的 0、全为 0 时去掉（`localDateTimeLikeText`）。所以整秒命中该秒内的任意小数，`.2` 命中 `.25`，超出微秒的非零小数不命中。由 `test/integration/codegen-like.it.ts` 覆盖。
  - 生成物的投影、WHERE、排序与更新、删除的主键条件在运行时经 `framework/db/dialect.ts` 按连接的方言加引号（`selectColumnsAs`、`qualifiedColumn`、`quoteIdentifier`），模板里不写死反引号。主键写入经 `insertRow`，表要带 `<表名>_seq` 序列，主键列名须为 `id`。
  - 生成物的 400 文案：Java 生成的 pageReqVO 每个字段带 `@Schema`，Spring 把它写进目标类型。生成的控制器传 `PAGE_REQ_VO_ANNOTATIONS`，BETWEEN 传 `SCHEMA_THEN_DATE_TIME_FORMAT`，文案与 Java 逐字相同（`date-query-probe.spec.ts`）。
  - 下载的 ZIP（`zip.ts`）照 hutool `ZipUtil`：按预览顺序、DEFLATED、无目录项、UTF-8 文件名，时间为服务时区的 DOS 时间；压缩字节与 Java 不同。

## 10. 测试

- 单测写成 `*.spec.ts`，跟源码放在一起。校验、数据范围计算、序列化、验证码判定这些纯逻辑不连数据库。
- 真库集成测试放在 `nodejs/` 里，连接专用的 MySQL 和 Redis，用单独的脚本运行。默认测试命令不跑它们，这时不报告它们通过。数据库不用内存替身，不指向开发库或生产库。Testcontainers 是备选。
- 覆盖要求同 Go 第 10 节：带租户的表至少一个两租户用例；数据范围覆盖五种取值；handler 测试断言 HTTP 状态、`code` 和 `msg`，至少包含一个单字段校验失败和一个无权限；事务测试覆盖提交后才派发、回滚时没有成功日志和推送。
- PostgreSQL 用例用单独的开关运行（E2E `--db postgresql`，集成 `--db postgresql`），汇报写明是否实跑。没有实跑记录不声明支持。改动 SQL、方言或 `framework/db` 时两种库的 E2E 与集成都要跑。
- E2E 按根规范第 6 节：共用的 HTTP 黑盒用例、断言和夹具在仓库根 `e2e/`（用例在 `e2e/tests/`，夹具在 `e2e/support/`），`e2e/nodejs/` 只放构建、白名单环境启动、就绪检查和 Node.js 专属的用例或夹具，有需要时才建。每轮独立起库。服务要能监听 `127.0.0.1` 的随机端口，并在日志里输出实际地址。
- 汇报按四层分开写：单测、真库集成、HTTP E2E、Vue3 浏览器，每层写明实际连接的数据库和配置。

## 11. 验收命令

### 静态检查与单元测试

在 `nodejs/` 下运行，Node.js 与 pnpm 用 `.node-version`、`package.json` 指定的版本：

```bash
pnpm install --frozen-lockfile
pnpm lint              # ESLint，含 no-floating-promises、no-misused-promises 与第 3 节的依赖方向规则
pnpm typecheck         # tsc --noEmit（含 src、test）
pnpm test              # 单测 src/**/*.spec.ts，不连数据库
pnpm build             # tsc 输出到 dist/
```

生成文件改生成器后重跑，不手改：`node scripts/gen-openapi-responses.mjs`（第 4 节）、`node scripts/gen-apilog-routes.mjs`（第 13 节）。

### 集成测试

```bash
pnpm test:integration                     # 专用 MySQL 8.4 与 Redis 容器，跑 test/integration/*.it.ts
pnpm test:integration -- --db postgresql  # 同一批用例，专用 PostgreSQL 17
pnpm test:integration -- --db sqlserver   # 专用 SQL Server 2019（只有 amd64 镜像）
bash scripts/mq.sh                        # 推送总线故障恢复：专用 RabbitMQ 与 Kafka 容器，跑 test/mq/*.mq.ts
```

数据库都导入仓库根 `sql/` 的原样脚本。集成与 E2E 都会起 Docker 容器，不要同时跑，先集成再 E2E。

### HTTP E2E

规则见 [e2e/AGENTS.md](../e2e/AGENTS.md)，在仓库根运行。入口先 `pnpm build`，再起三个实例（三种验证码），选项见 `e2e/nodejs/run.sh --help`。

```bash
e2e/run.sh nodejs --db mysql
e2e/run.sh nodejs --db postgresql
e2e/run.sh nodejs --only test_infra_sse,test_infra_websocket --db mysql --server-env YUDAO_SSE_ENABLE=true --server-env YUDAO_SSE_HEARTBEAT_INTERVAL=1s --server-env YUDAO_WEBSOCKET_CREDENTIAL_CHECK_INTERVAL=1s
```

改动 SQL、方言或 `framework/db` 时，两种库的集成与 E2E 都要跑。改动推送时，SSE 关闭与开启两组都要跑。

### 配置

服务入口是 `node dist/main.js`，只读环境变量，变量名与 Go、Rust 一致。布尔值按 Spring 的布尔转换；时长写毫秒整数或 Go 写法（`500ms`、`25s`、`1m30s`），范围 1 毫秒到 2147483647 毫秒。

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `YUDAO_DATABASE_URL` | 必填 | `mysql://`、`mariadb://`、`postgres://`、`postgresql://` 或 `sqlserver://`。PostgreSQL 只接受 `sslmode`（见下），SQL Server 的参数见第 6 节 |
| `YUDAO_REDIS_URL` | `redis://127.0.0.1:6379/0` | |
| `YUDAO_SERVER_ADDR` | `127.0.0.1:48080` | 端口 0 取随机端口，实际地址见 INFO 日志「开始监听」的 `addr`，不受日志级别影响 |
| `YUDAO_DATABASE_MAX_OPEN_CONNS` | 20 | |
| `YUDAO_TIME_ZONE` | `Asia/Shanghai` | |
| `YUDAO_LOG_LEVEL` | `info` | debug/info/warn/error，不区分大小写 |
| `YUDAO_CAPTCHA_ENABLE` | `true` | |
| `YUDAO_CAPTCHA_TYPE` | `blockPuzzle` | 另有 `clickWord`、`pictureWord` |
| `YUDAO_CAPTCHA_WATER_MARK` | 芋道源码 | |
| `YUDAO_ACCESS_LOG_ENABLE` | `true` | 只控制 API 访问日志，错误日志没有开关 |
| `YUDAO_OPENAPI_ENABLE` | `false` | 接口文档，第 4 节 |
| `YUDAO_ENCRYPTOR_PASSWORD` | 同 Java | UTF-8 后须为 16、24、32 字节，启动时检查 |
| `YUDAO_SMS_CODE_BEGIN`、`YUDAO_SMS_CODE_END` | 100000、999999 | 0 ≤ 起始 ≤ 结束 ≤ 999999 |
| `YUDAO_JOB_CLUSTER_ENABLE` | `false` | 定时任务集群模式，第 9 节 |
| `YUDAO_WEBSOCKET_ENABLE` | `true` | |
| `YUDAO_WEBSOCKET_CREDENTIAL_CHECK_INTERVAL` | 25s | 凭据复核间隔，Java 没有 |
| `YUDAO_SSE_ENABLE` | `false` | |
| `YUDAO_SSE_HEARTBEAT_INTERVAL`、`YUDAO_SSE_EMITTER_TIMEOUT` | 25s、30m | |
| `YUDAO_SSE_RETRY_INTERVAL`、`YUDAO_SSE_SEND_TIMEOUT` | 5s、3s | |
| `YUDAO_SSE_MAX_SEND_FAILURES` | 3 | |
| `YUDAO_WEBSOCKET_SENDER_*`、`YUDAO_SSE_SENDER_*` | `local` | 推送发送器与 MQ 地址，第 9 节 |
| `YUDAO_WXA_APPID`、`YUDAO_WXA_SECRET` | 空 | 小程序订阅消息的全局默认配置 |
| `YUDAO_WXA_SUBSCRIBE_MINIPROGRAM_STATE` | `formal` | |
| `YUDAO_SOCIAL_API_BASE_OVERRIDE` | 空 | 只供测试：社交平台的服务端请求改发到 `http://127.0.0.1:端口`，启动时打 WARN |

### sslmode 实测

主库的 `sslmode` 缺省与 `disable` 为明文，`require` 加密但不校验证书，`verify-ca`、`verify-full` 都校验证书链与主机名；其它参数或取值启动失败。没有 `sslrootcert`，自建 CA 经 `NODE_EXTRA_CA_CERTS` 信任。主库的 `verify-ca` 比 libpq 严格是选定的语义；外置 JDBC 数据源的 `verify-ca` 照 pgjdbc 只校验证书链（第 13 节「数据源配置」），两者不要混用。以上用自建 CA 在 PostgreSQL 17 上实测，证书吊销、过期证书和客户端证书没有覆盖。

### Excel 选型样板

`test/excel-compat/` 是独立样板，不进默认测试。改动 Excel 读写或升级 exceljs 时运行：

```bash
JAVA_HOME=<JDK17> JAVA_SERVER_JAR=<jar> bash test/excel-compat/run.sh
```

- jar 须从 9be291b8 的干净归档以 JDK 17 构建，`run.sh` 核对其中的 yudao 模块版本，不符即中止。
- Java 端调用真实的 `ExcelUtils`，exceljs 写出的模板、导出与日期样例经 POI 逐格检查；`compare.mjs` 有意外差异退出码 1，产物不完整退出码 2。登记的已知差异必须仍成立，否则同样算意外。
- 没有覆盖：毫秒、1904 日期系统、数值单元格读进文本列、`<v>` 不是 BigDecimal 语法的文件。

### 外置存储样板

`test/storage-candidates/` 是独立样板，不进默认测试：先在该目录 `pnpm install`，再回到 `nodejs/` 运行 `bash test/storage-candidates/run.sh`，新建本轮专用的 MinIO、SFTP、FTP 容器。得到的约束：

- S3：`@aws-sdk` 默认给上传和预签名 PUT 加校验和，要设 `requestChecksumCalculation: 'WHEN_REQUIRED'`。只设 `requestTimeout` 不会中断请求，要同时设 `throwOnRequestTimeout: true`。
- FTP：同一个连接不能并发操作，每次操作一个连接，并限制并发连接数。550 不区分目录不存在、无权限与不是文件。
- SFTP：读取和删除不存在的文件都报错；不传 `hostVerifier` 时接受任意主机密钥，与 Java 相同。
- 登记失败的补偿只在样板里验证，生产代码不做（同 Java）。探测与写入之间没有远端原子条件，他方同时写同一路径时补偿会误删或盖回旧内容。要接入须先有按 `(config_id, path)` 的跨实例串行、引用检查和可重试的待处理记录，涉及部署侧的索引与表，由用户决定。

## 12. 待定事项

- 定时任务的 Cron：原选 croner，用 Go 同一份 Quartz 样本对照，9740 条只有 6783 条一致，没有采用。现行方案是按 Go 的做法移植 Quartz `CronExpression`，换方案时用同一份样本重新对照。
- 上传解析：原选 Multer，取不到与 Spring 一致的原始文件名（第 9 节「文件」）。现行方案是按 Go 的做法自写 multipart 解析。改回 Multer 时，`filename*`、编码字等写法的文件名会与 Java 不同。
- 用户在 Excel 里另存为 97-2003 的文件（BIFF）目前读不了。可选做法：按 OLE2 文件头明确拒绝并提示另存为 xlsx，或另选只读 BIFF 的库。
- 浏览器 E2E 工具。

## 13. 与 Java 的差异

### 登录与令牌

- `tenant-id`、`visit-tenant-id` 不是十进制 Long 时按未传处理。Java 对 `0x10`、`1.0`、`1e2`、`1L` 和超出 Long 的 `tenant-id` 返回 HTTP 500，响应体是 401「账号未登录」（实跑）；`visit-tenant-id` 没有实跑。
- 不缓存租户校验结果、OAuth2 客户端、用户角色、角色与权限菜单，每次查库，变更提交后立即生效（Java 分别缓存 1 分钟到 1 小时）。影响所有需要登录或租户的接口。
- 刷新令牌、登出只作用于令牌所属租户（同 Rust 第 9 节、Go）：跨租户刷新返回 400「无效的刷新令牌」（Java 在构建用户信息处 NPE 成 500），跨租户登出什么都不做。签发与刷新时锁住用户行复核状态，用户已停用时刷新也返回「无效的刷新令牌」。
- 登录带 `socialType` 时，账号密码通过后绑定社交用户，可取用同一 code、state 的社交登录留下的接续记录（下面「社交登录」，同 Go）。
- 请求体里同名的 JSON 成员取最后一个，前一个的类型错误不报（`JSON.parse` 的行为）；Jackson 依次赋值，前一个类型不对时会报错。
- 同一字段有多条校验规则同时违规时，按装饰器里的书写顺序取第一条；Java 不保证顺序。
- 写入密码的 BCrypt 成本参数为 10，Java 默认为 4（第 2 节）。两边互认，只影响计算耗时。
- 验证码二级票据用一次 `DEL` 的结果判断是否通过（Java AJ 先 `EXISTS` 再 `DEL`），并发重放只有一个请求通过。

### System 与 Infra 管理端

- 不缓存部门子树、字典、角色、菜单（Java Spring Cache），每次查库。
- 管理侧唯一性校验（含定时任务的处理器名）都同 Java `selectOne`：已有多条未删除的同值记录时按系统异常、不写库。这些列没有唯一索引，重复行只会来自直接写库。
- 操作日志在事务提交后逐条同步写入，失败只丢这一条并记应用日志；Java 在方法返回后异步写入，外层回滚时日志可能已写入（创建租户配额不足时这里不留角色、用户的成功日志）。
- 操作日志写库前不截断：内容超出列宽时由数据库拒绝，只丢这条日志，业务结果不受影响。与 Java 一致（`user_agent` 超长已在 Java 上实跑）。
- 集合字段的 null 成员（新写入）：分配用户角色、删除菜单与用户的 `ids` 含 null 按系统异常整体回滚、不部分写入（与 Java 一致）；分配用户角色的 `roleIds` 整体为 null 按空集合撤回全部角色（Java `CollUtil.subtract` 的结果）；数据范围 `dataScopeDeptIds` 与套餐 `menuIds` 的 null 成员照 Java 写进 JSON 列，构造实际部门权限条件时遇到 null 按 Java 拆箱失败返回系统异常；租户 `websites` 含 null 按 Java 写成文本 `null`；创建用户 `postIds` 含 null 报岗位不存在（同 Java）。
- 历史数据的 null 成员（Java 已写入的 `[null]`、`[139,null]`）：角色 `data_scope_dept_ids`、套餐 `menu_ids` 照常读取，详情、分页、个人中心原样返回 null 成员（HashSet 顺序，null 在 0 号桶）；租户菜单范围只用有效编号（Java `contains` 匹配不到 null）。用含 null 的套餐创建租户或把租户换到该套餐时，授予租户管理员菜单按系统异常整体回滚（Java 插入 `menu_id` 为 NULL 的行违反 NOT NULL）；在这类租户里给角色分配菜单、请求的 `menuIds` 也含 null 时，null 成员通过租户菜单过滤后插入失败，同样按系统异常整体回滚，请求不含 null 时照常分配（同 Java）。
- 创建部门、岗位、字典类型、字典数据、角色、菜单、用户、参数配置、租户、套餐时请求里的 id 照写（Java `BeanUtils.toBean` 后 insert；为 null 或 0 时自增），主键冲突按系统异常。PostgreSQL 上同 Java 的 `IdType.INPUT` + `@KeySequence`，请求里的 id 一律被序列值覆盖（第 6 节），E2E 的显式编号用例在 PostgreSQL 上断言这一点。
- 主键逻辑删除（部门、岗位、字典数据、参数配置、角色、菜单、用户、租户、套餐的单删与批删）同 MyBatis-Plus 3.5.18.1 `deleteById`/`deleteByIds` 填充 `updater`（当前用户）与 `update_time`；`update_time` 取应用时钟的服务端时区时间，不依赖列的 `ON UPDATE CURRENT_TIMESTAMP`（数据库时区可能不同）。关系表的按条件删除（角色菜单、用户角色、用户岗位）只改 `deleted`，同 Java `delete(Wrapper)`；字典类型删除保持 Java 的原生 UPDATE（`deleted`、`deleted_time`），不填充。OAuth2 令牌同 Java 的调用方式：访问令牌的删除（登出、刷新令牌已过期时删除它签发的访问令牌、禁用与删除用户）、已过期的刷新令牌按主键删除、禁用与删除用户按编号批删刷新令牌与授权码都填充；登出按令牌值删除刷新令牌是 `delete(Wrapper)`，不填充，`update_time` 由列的 `ON UPDATE` 按数据库时区更新。`updater` 只在请求带有效访问令牌（有登录用户）时写入，否则只更新 `update_time`（刷新令牌请求通常不带访问令牌）。
- 禁用、删除用户在 READ COMMITTED 事务里锁用户行后同事务吊销令牌，提交后清缓存；状态已是禁用的幂等请求也吊销（同 Go）。
- 角色菜单分配、改套餐菜单、创建租户与换套餐之间按 Go 的锁序串行（租户行、套餐行共享锁 / 排他锁，READ COMMITTED），Java 不加锁。删除套餐（单删、批删）在 READ COMMITTED 事务里先按编号升序对套餐行加排他锁，再计数引用的租户并删除，与创建租户、换套餐串行，不会留下引用已删除套餐的租户（Java 先计数后删除，存在并发窗口）；错误码与顺序不变：单删先「不存在」后「使用中」，批删不校验存在、按请求顺序报「使用中」。这些锁等待超时（`innodb_lock_wait_timeout`）或被 InnoDB 判为死锁时按系统异常返回、事务整体回滚，不自动重试，客户端可重试。
- `LocalDateTime` 请求字段（租户过期时间）同 Java `TimestampLocalDateTimeDeserializer`：hutool `StrUtil.isBlank`（含全角空格等）为缺值，之后按 `@NotNull` 报参数错误；支持毫秒时间戳、ISO_DATE_TIME（偏移以 ±18:00 为界，`±18:01` 按系统异常）与常见格式的子集（同 Go：`yyyy-MM-dd[ HH:mm[:ss]]`、`yyyy/MM/dd[ HH:mm:ss]`），hutool `DateUtil.parse` 支持的其余格式按系统异常；超出 JS Date 范围的时间戳也按系统异常。
- 代码生成物的 `LocalDate` 请求字段（第 4 节）与 Java 基线 `LocalDateDeserializer` 实跑 81 条逐条一致（`local-date-probe.spec.ts`），只有带符号的扩展年份不同：`+12000-01-02`、`-0001-01-01` Java 读成 LocalDate 后写库被 MySQL 拒绝（系统异常），Node 在绑定时按系统异常拒绝，结果同为系统异常、没有写入。范围查询的 `LocalDate[]` 实跑 12 条一致，年份同样只认四位。代码生成查询条件的对照（`date-query-probe.spec.ts`，不带 Accept-Language 的 EQ 36 行、BETWEEN 15 行、请求体 9 行）另有两处有意不同：不带注解的 `LocalDate`（非范围条件）Spring 先按随 Accept-Language 变化的 SHORT 风格解析（不带语言头时 `1/2/00`、zh-CN 时 `2000/1/2` 也能命中），Node 只实现与语言无关的 ISO 写法，这些按类型错误拒绝；`+12000-01-02`、`-0001-01-01` Spring 绑定成功（写库与查询时 MySQL 的结果未实跑），Node 按类型错误拒绝。非范围条件的 `LocalDateTime`（`testdata/datetime-query-java-probe.tsv`，不带语言头 45 行）同理：`1/2/00, 12:00 AM`（不带语言头与 en-US 的 SHORT 风格）和带符号年份 Spring 绑定成功，Node 报类型错误。
- 分页查询的 `LocalDateTime[]`（`createTime` 等）按 Spring 6.2.19 ServletRequestDataBinder 绑定整个数组，只用前两项过滤。已实跑的写法与 Spring 逐条一致：`src/framework/web/binding/testdata/time-range-spring-probe.tsv` 60 条，加 `time-range-spring-probe-extra.tsv` 33 条与 `time-range-spring-probe-r9.tsv` 25 条（`!`、`_`、`[]` 组合，同时比对 pageNo、readStatus），由 `time-range-probe.spec.ts` 逐条比对；没有实跑过的写法按下列规则推断：
  - 参数按名字排序依次赋值：先 `name`（单个值按 `,` 拆开、各段 `String#trim`；多个值逐个转换、不去空白），再逐个 `name[下标]`（同一下标多个值取第一个，不去空白，按需加长数组）；没有 `name` 时，下面前缀规则选出的值作为 `name` 追加在最后、在下标写法之后整体赋值（`_name=1&name[0]=…` 得到空数组）。
  - 任一项不合法为参数错误。回显同 Spring：逗号写法为整个原值、重复参数为第一个值（目标元素类型不带注解），下标写法为该项（属性名带下标且去掉下标两侧的引号，目标类型带注解）。多个属性出错取参数名最小的，追加在最后的排在最后：先 `!name` 批次，后 `name[]` 批次，批次内按名字。
  - 下标取到配对的 `]` 为止，之后的字符忽略（`name[0]x`、`name[0]]`、`name[0]].x` 等同 `name[0]`）；整个参数名里有下标外的 `.`（同 `getFirstNestedPropertySeparatorIndex`，遇 `[` 或 `]` 都翻转是否在下标内）或第一个下标之后又一个下标（`name[0].x`、`name[0][1]`）是嵌套路径，抛 NullValueInNestedPathException。
  - 下标按 `Integer#parseInt`（可带符号、前导零、Unicode 十进制数字，`'1'` 去引号；空白、`0x`、`1e0`、`1.0` 不合法）；不是 int 时 NumberFormatException，值转换成功后下标为负或 ≥ 256（autoGrowCollectionLimit）时 `Array.set` 越界抛 InvalidPropertyException。这三种异常都不是绑定错误，按系统异常处理。
  - 时间文本：`yyyy-MM-dd HH:mm:ss`，不合法时回退 ISO（`T` 不区分大小写，`HH:mm[:ss[.f]]`，小数点后可以没有数字），年份 0000～9999。**有意不同**：Spring 绑定成功的带符号扩展年份（`+12024-01-01T00:00:00`）与负数年份（`-0001-01-01T00:00:00`、`-0001-01-01 00:00:00`），Node 按参数错误处理。Java 随后把该值交给 MySQL 比较 datetime 列，超出列的取值范围；Java 服务加 MySQL 的端到端响应没有实跑，取舍依据只是「超出 datetime 范围的条件不应进入 SQL」。
- 查询对象的全部字段（`QueryBinder`：字符串、整数、布尔、时间数组、分页）同 Spring 6.2.19 `WebDataBinder#doBind` 的前缀约定：依次 checkFieldDefaults、checkFieldMarkers、adaptEmptyArrayIndices，每一步只在还没有精确名字 `name` 时追加，前一步追加后后面的写法被丢弃。下列组合经 Java 实跑：
  - 优先级 `name` > `!name` > `_name` > `name[]`：`!name=a&name[]=b` 取 a；`_readStatus=&readStatus[]=true` 为 false；`_pageNo=1&pageNo[]=5` 为 null。
  - `_name` 时字段设为空值：布尔为 false，数组为空数组，其余为 null。例如 `my-page?_readStatus=` 只查未读。
  - 布尔字段先经 ConversionService（多个值取第一个，去首尾空白，true/on/yes/1 与 false/off/no/0），失败时回退 CustomBooleanEditor：参数错误文案为「…required type 'java.lang.Boolean' for property 'x'; Invalid boolean value [原值]」，原值不去空白、多个值逗号连接（源类型 `java.lang.String[]`）。
  - 带下标的 `!name[0]`、`_name[0]`：Node 忽略。Spring 在绑定前判断 `name[0]` 是否可写时，按 autoGrowNestedPaths 把 null 的数组建成空数组，随后因下标越界不可写而丢弃该参数，结果同样是空数组（与不传等价，Node 不区分 null 与空数组）；与 `name[1]` 同时出现时结果也一致。
  - `@RequestParam` 参数不经数据绑定，没有这套前缀。
- 邮箱校验（`@Email`，`binding/dto.ts` 的 `isEmail`）按 Hibernate Validator 8.0.3 的规则移植，包括 `[IPv4]`、`[IPv6:…]` 域名。只有国际化域名不同：这里不转成 ASCII，长度按原文算；Java 用 `IDN.toASCII` 拒绝含未分配或禁用字符、从右到左文字与其它字符混排、`xn--` 标签不合法、转换后过长的域名，本端通过（实跑）。
- 请求防火墙（`framework/web/http-firewall.ts`）照固定 Java 分两段，被拒绝的请求都返回 HTTP 400：
  - `installConnector` 对应 Tomcat 连接器，装在 HTTP 服务与 Express 之间，WebSocket 升级请求也先经过它。不能写成 Express 中间件：Express 在第一个中间件之前就解析请求目标，`http://a%zz@主机/` 这类地址会直接得到 404。拒绝时不带 CORS 响应头，不写访问日志，响应体为空（Java 是 Tomcat 的 HTML 错误页）。拒绝的情况：
    - 路径或查询串里有未编码的双引号、`#`、尖括号、方括号、反斜杠、`^`、反引号、花括号、竖线，或 ASCII 可打印字符以外的字节。编码后的写法放行，如 `ids%5B%5D=`。
    - 路径含 `%2f`、`%5c`、`%00`，不能按 UTF-8 解码（如 `%zz`、`%80`），不以 `/` 开头（如 `GET *`），或解码后 `..` 越过根目录（如 `/../x`、`/%2e%2e/x`）。
      检查前先去掉路径参数（`;` 到下一个 `/`），所以 `/a;%zz` 由下一段拒绝。
    - 方法是 `TRACE`。
    - `Host` 头有下面任一情况，空值放行：
      - 多于一个，值相同也算重复。
      - 写法不合法。域名或 IPv4 的每一段以字母、数字开头和结尾，中间可以有 `-`，末尾可以有一个句点；IPv6 写在方括号里；端口只能是数字，可以为空（`localhost:`）。主机含 `%` 一律拒绝。
        缺右方括号的 IPv6 照 Tomcat 处理：它读 IPv4 尾段时遇到冒号或超过 255 的数就停下，不再要求右方括号，没有停下的拒绝。停下时已读到完整的 IPv4，冒号后面就不能再有内容；否则整个尾段改按域名加端口检查。所以 `[::1.2.3.4:`、`[::1.2.3:80`、`[::1.2.3.256` 放行，`[::1`、`[::1.2.3.4`、`[::1.2.3.4:80` 拒绝。
      - 端口大于 2147483647。Tomcat 按 int 读端口，不限 65535。
  - 连接器一段另处理两种请求目标：
    - `OPTIONS *` 返回 200、空响应体和 `Allow` 头，不带 CORS 响应头，不写访问日志。因 `Host` 头被上面的规则拒绝时返回 400，仍带 `Allow`。其它方法的 `*` 拒绝。
    - 绝对形式（`http://主机/路径`，也接受 `https`）先去掉协议、用户信息与主机，再按上面的规则检查，后面的中间件与路由看到的都是以 `/` 开头的地址，WebSocket 升级同样接受。HTTP/1.0 以请求目标里的主机为准，`Host` 头只查重复。下面三种情况拒绝：
      - 请求目标里的主机写法不合法或端口过大，规则同 `Host` 头。
      - 用户信息里有未编码的特殊字符。百分号编码不检查，`us%zzer` 放行。
      - HTTP/1.1 的主机和端口与 `Host` 头不一致（不区分大小写）。
  - `rejectRequest` 对应 `StrictHttpFirewall`，在 CORS、访问日志之后，解析令牌之前执行。先查方法，再查路径：
    - 方法不是 DELETE、GET、HEAD、OPTIONS、PATCH、POST、PUT 时，响应体为空。
    - 路径不规范（`//`、`.` 或 `..` 段），或含分号、`%3b`、`%2e`、`%25`、`%0a`、`%0d`、编码的 U+2028、U+2029 时，响应体是 401「账号未登录」的 JSON。
  - 与 Java 的差异：
    - HTTP/1.1 的 `OPTIONS *` 缺少 `Host` 头时，两端都返回 400，但这里不带 `Allow`：Node.js 的 HTTP 解析器先拒绝，请求到不了 `installConnector`（实跑）。
    - `CONNECT` 请求 Java 返回 501；这里没有监听 `connect` 事件，Node.js 直接断开连接，不返回响应。
    - Node.js 的 HTTP 解析器不认识的方法（如 `FOO`、小写的 `get`）在进入中间件之前就被拒绝。状态码和空响应体与 Java 相同，但不带 CORS、`Vary` 响应头，也不写访问日志（实跑）。
- Java `HashSet` 遍历顺序按桶与链表顺序模拟，未模拟链表树化（单桶 8 个以上冲突）。

### API 访问日志与错误日志

- 异步写入同 Go：最多 8 个并发写入、排队上限 10000 条，队列满时丢弃并记一条警告（Java 默认线程池队列无界）；停机时 Nest 先关 HTTP 服务、等在途连接结束（这些请求的日志照常入队），再在 `onApplicationShutdown` 里最多等 10 秒写完；客户端已断开、处理器还在运行的请求不在等待之列，停机时它的日志可能丢失。写库失败只记应用日志、不影响请求，这条日志丢失（同 Java）。
- 访问日志的 `user_id` 保留请求用户，`creator` 与 `updater` 写 NULL；错误日志按异常发生时的操作人填充两列。访问日志在响应结束（`close` 事件）时入队。客户端提前断开时等处理器调用 `response.end` 再记，结果码与耗时按实际处理结果，不按断开时刻；处理器始终不调用 `end` 的请求不记。挂起的请求 Java 同样不记；流式响应（`pipeline`、`destroy`）中途被客户端断开时 Java 的过滤器 try/catch 会记、Node 不记，当前没有流式路由。
- 超出列宽的列不截断，按 MySQL strict 的结果处理：超出部分只有空白时截掉写入，有其它字符时这条丢失（同 Java 写库失败）；入队前即换成与落库结果相同的有界值，不依赖驱动的 sql_mode。
- 参数配置的创建与修改不记 `value`、文件登记不记 `url`，另有社交、OAuth2 客户端、令牌、短信验证码等键（`routes.ts` 的 `FAMILY_SANITIZE_KEYS`，同 Go）：能看 API 日志的权限与这些接口的权限相互独立，Java 原样记下。过滤器阶段提前结束、没有匹配到路由（404、405）时按请求路径同样删除。
- 模块、操作名与 `@ApiAccessLog` 配置来自从 Java 控制器生成的静态表（`framework/apilog/routes.generated.ts`，由 `scripts/gen-apilog-routes.mjs` 重建，查找逻辑在 `routes.ts`），不在 Node 控制器上重复声明；`src/app-routes.spec.ts` 检查每条已登记路由都在表里。
- 错误日志的异常列按 V8 调用栈填写（`exception.ts`）：`exception_name` 为构造函数名，消息为「类型: 文本」，类名、方法名、文件名、行号取第一帧（`类.方法` 拆分，文件名为编译后的 `.js`），调用栈按 hutool 截到 3000 个 UTF-16 码元。Java 填 Java 类与栈元素，取值不可能一致。调用帧只留文件名、行与列，不写部署目录；SyntaxError（请求体 JSON 解析失败）的消息换成「[已省略语法错误原文]」，V8 消息里出错位置附近的请求体原文不入库（Jackson 的消息同样不带原文）；`request_params` 的 body 同 Java `sanitizeJson` 解析失败为 null。数据库错误（如 `Duplicate entry '…'`）的消息原样入库，同 Java。
- `trace_id` 写空串（未接 SkyWalking，同 Java 未启用时）。

### 通知公告与 Redis 监控

- 通知公告的增删改查同 Java。两处依赖前提：创建时 `content` 为 null 直接按系统异常（Java 在 MySQL strict 模式下插入 NOT NULL 列失败，非 strict 模式会写入空串）；`delete-list` 的 `ids=` 空集合返回成功、不删行（同前面阶段对 MyBatis-Plus `deleteByIds` 空集合的结论）。
- 公告推送 `/system/notice/push`（权限 `system:notice:update`）同 Go 第 9 节：先按 `id` 查当前租户的公告，不存在按系统异常（hutool `Assert.notNull`），`transport` 缺参或空串为 `WEBSOCKET`、多个值逗号连接、区分大小写，其它值 400「推送方式必须是 WEBSOCKET 或 SSE」；内容按 NoticeDO 的 Jackson 属性顺序（`BaseDO` 的 createTime、updateTime、creator、updater、deleted 在前），发给请求租户的全部管理员。SSE 关闭时 `transport=SSE` 返回成功、什么也不发（Java `SseSenderApiImpl` 在没有 `SseMessageSender` 时直接返回）。
- Redis 监控的 `info` 按 JDK 17 `Properties`（底层 `ConcurrentHashMap(8)`）的遍历顺序输出，由 `framework/common/util/properties/properties.ts` 模拟建表、扩容、树化，对照与 Go 相同的 JDK 探针数据；Redis INFO 的键都是标识符，响应对象不会因数组下标形式的键被 JSON 重排。

### 站内信

- 模板按编码每次查库，不经 Redis 缓存（Java `@Cacheable notify_template`，修改与删除清空整个缓存），经接口的读写结果相同。`system_notify_template` 是 `@TenantIgnore`，没有 tenant_id 列，模板的读写不带租户条件；`system_notify_message` 按租户隔离，发送时写入当前请求的租户。
- 模板编码查重与发送时按编码取模板都同 Java `selectOne`，已有多条未删除的同编码模板时按系统异常。创建模板时请求里的 id 照写，主键冲突按系统异常；更新时 id 为 null 报「站内信模版不存在」。
- `templateParams`（`Map<String, Object>`）不用通用 `@JsonBody` 的 `JSON.parse` 结果，而是在 DTO 绑定之外按 Jackson 的 LinkedHashMap 重新读取请求体成员（`framework/common/util/json/json-value.ts`、`framework/web/binding/map-body.ts`）：键顺序（含数组下标形式的键）、数字类型（Integer、Long、BigInteger、Double）与原文同 Java，写库的 `template_params` 按 yudao ObjectMapper 写出（Long 超出 ±2^53-1 写字符串、Double 按 `Double#toString`）。读取上限同 Jackson 2.21.4（超出按系统异常）。Map 成员不是对象时：空串与只含不大于 U+0020 字符的字符串报「请求参数类型错误:」，其它标量与数组报「请求参数类型错误:templateParams」；该错误先于字段校验失败，但其它字段的类型错误先于它（Jackson 按文档里的出现顺序报第一个，这里不跟踪位置）。
- 响应里带 `templateParams` 的接口（`/system/notify-message/get`、`page`、`my-page`、`get-unread-list`）用 `@Res()` 直接写 Jackson 文本（`framework/web/json/json-response.ts`），不经 `WireInterceptor`：`JSON.stringify` 会重排整数形式的键、丢掉 `1.0` 的小数点。这几个接口都在写出前判定权限，结果码照常记进访问日志；字符串转义按 Jackson（控制字符 `\u001F` 大写十六进制），其余接口仍经 `toWire`，控制字符的十六进制大小写与 Java 不同（全局差异，不影响普通字符）。
- JDK 17 的 `Double#toString` 个别值不是最短表示（如 `1e23` 为 `9.999999999999999E22`），这里输出能还原该 double 的最短十进制 `1.0E23`（同 Go）。
- 发送时 `templateParams` 为 null：模板有参数时 Java 空指针，没有参数时写库违反 `template_params` 的 NOT NULL，都按系统异常；这里在写库前直接抛系统异常，严格 SQL 模式下结果一致。参数名里有 null（历史数据）报「模板参数(null)缺失」；`params` 列不是字符串数组、为 NULL 时系统异常。
- `userType` 只有 1 按会员发送，其它值都按管理员（Java 的 if/else）。模板关闭时返回 null，不校验参数。
- 标记已读只改当前登录用户（管理员类型）的未读消息，同时填充 `updater` 与 `update_time`（`update(entity, wrapper)` 的 updateFill）；`ids=` 空集合报系统异常（Java 生成 `IN ()` 语法错误），null 成员匹配不到行。未读列表 `size` 缺省、空串、只有空白取 10，重复参数的规则同 Go `DefaultInt`（`framework/web/binding/default-param.ts`）；负数按 `BaseMapperX#selectListLimitN` 报系统异常，0 返回空列表。
- 模板的单删、批删同「主键逻辑删除」条目填充 `updater` 与 `update_time`；批删不校验存在，空集合与 null 成员什么都不删。
- 请求体里的未配对代理项（`\ud800`）写进 `template_params` 时为 `?`（同 API 日志的既有约定），与 Java 经 JDBC 写入 MySQL 的结果未单独对照。

### WebSocket 与 SSE

握手、消息、帧格式、连接索引、心跳与 `send-demo` 照 Go 第 9 节「推送」（已对照 Spring 6.2.19、Tomcat 10.1.55），下面只写 Node 的不同之处。

- 凭据复核（Java 没有，照 Rust）：按 `YUDAO_WEBSOCKET_CREDENTIAL_CHECK_INTERVAL`（默认 25 秒）复核每个 WebSocket 会话握手时的令牌，按 SSE 心跳间隔复核每个 SSE 连接。令牌已删除、过期（登出、禁用、删除用户都会删令牌）或属于别的用户时，WebSocket 先移出索引再以 4401 `TOKEN_INVALID` 关闭，SSE 发 `close` TOKEN_INVALID 后结束；数据库或 Redis 故障只记警告、保留连接。Java 的 WebSocket 只在握手时校验；Java 的 SSE 只在心跳时比较握手时记下的过期时间（Node 同样保留这一步）。
- 跨实例消息的 `tenant-id` 头（`framework/mq/push.ts`）：Redis、Kafka、RabbitMQ 的头不合法时两种协议都不投递，消息体自带租户也一样（同 Java）。WebSocket 消息体没有租户，而 Redis 的头是空串，或 RocketMQ 的头是空串、不合法时，Java 按系统级广播投递，Node 有意不投递，免得消息发到其它租户。Java 的 RocketMQ 行为按客户端源码判断，没有实跑。
- WebSocket 握手：Spring 顺序的校验之后，`ws` 还要求 `Sec-WebSocket-Key` 是 16 字节的 Base64（`^[+/0-9A-Za-z]{22}==$`），`Sec-WebSocket-Protocol`、`Sec-WebSocket-Extensions` 能解析，不满足时直接在套接字上写 400（`Content-Type: text/html`，正文为原因）；Tomcat 不校验 Key 的格式，照常升级。CORS 等中间件写在响应对象上的头随 101 响应带出。
- WebSocket 发送缓冲：Java `ConcurrentWebSocketSessionDecorator(5000ms, 100KB)` 只在另一次发送进行中时缓冲，超过 100 KB 时抛 `SessionLimitExceededException`：中断本次群发的其余会话并把异常抛给调用方，会话保持打开、之后的发送静默丢弃。Node 以 `ws` 尚未写出的字节数近似「另一次发送进行中」：已有待写出数据且加上本条超过 100 KB 时，以 4500 与 Spring `CloseStatus.SESSION_NOT_RELIABLE` 的原因（spring-websocket 6.2.19 源码）关闭该会话，继续发送其余会话，调用方照常返回。空闲连接上单条超过 100 KB 的消息照常发送（同 Java）。5 秒发送时限没有实现，写出卡住的连接由缓冲上限兜底。
- WebSocket 停机：对全部会话发 1001、不带原因，至多等 3 秒关闭握手完成后断开；Tomcat 的关闭码与原因没有实跑（同 Go）。超过 64 KiB（字节）的文本由 `ws` 以 1009 关闭、不带原因，之内按 UTF-16 码元数与 Tomcat 一样判断（同 Go）。
- SSE 写出：Java 的 `SseEmitter#send` 阻塞写套接字，同一连接用发送锁串行，等锁超过发送超时跳过本条并记一次失败。Node 的写出不阻塞，数据先进响应的写缓冲：上一次写出被背压挡住已超过发送超时（默认 3 秒），或写缓冲超过 1 MiB，按「等锁超时」跳过本条并记一次失败，连续达到上限（默认 3）时结束连接、不发 `close`；能写出时清零。
- SSE 断开：客户端断开时由响应的 `close` 事件立即移除连接（同 Go）；Java 要等下一次写出失败才移除。
- SSE 路由：Express 对 GET 路由同样接受 HEAD，与 Spring `@GetMapping` 一致（建立一条收不到响应体的连接），与 Go 不同。`yudao.sse.path`、`sender-type` 不可配置；时长环境变量的写法见第 11 节，不接受 Spring 的 `PT25S`、`1d`（同 Go）。
- Java 每次发送成功按 INFO 记下整条消息，Node 只按 DEBUG 记类型与事件编号，不记内容（同 Go）。

### 定时任务与执行日志

- 停机期间错过的触发直接跳过，重启后从下一次有效触发开始；Java 启动时补上，落后不超过 60 秒的逐个补，超过的合并成一次。启动时只调度处理器已登记的开启任务（根 SQL 里 ai2、cms 等四个开启任务的处理器没有登记，Java 全新库同样不跑），「同步」后处理器未登记的开启任务也调度、到点写失败日志。
- 修改时处理器名改成其它未删除任务在用的名字报 1_001_001_001（Java 不校验）；同一处理器名的并发创建或改名只有一个成功（Java 由 Quartz 的 JobKey 冲突回滚）。
- 表达式合法但不再触发（如过去的年份）时创建、修改按系统异常且不写库（Java 在事务里加入 Quartz 时失败回滚，结果相同）。显式负数编号的创建在写库前按系统异常（Java 插入后回填生成键越界、回滚）；PostgreSQL 上编号取序列值，请求里的负数不生效、照常创建（同 Java，`job.service.ts` 只在 MySQL 上做这项检查）。
- `get_next_times` 的 `count` 上限 10000，超过按系统异常；负数按 `ArrayList` 的「Illegal Capacity」系统异常（同 Java）。
- 执行结果只写根因的类名与消息（同 Java `ExceptionUtil.getRootCauseMessage` 的形式），处理器未登记时为「NoSuchBeanDefinitionException: No bean named '…' available」；应用日志不记根因原文。
- 执行日志写库超过 10 秒只放弃等待、不取消已发出的语句，日志可能停在 RUNNING（同 Go 的边界）。
- 清理任务的截止值是 `LocalDateTime.now().minusDays(14)` 的墙上值，精度到毫秒（Java 微秒），由 `framework/db/clean.spec.ts` 对照 JDK 实跑样本；夏令时跳过的墙上时刻照样保留。
- `demoJob` 按租户编号顺序逐个统计（Java `@TenantJob` 并行），结果的键顺序按 `ConcurrentHashMap` 模拟，与 Java 相同。

### 文件配置与文件

- 文件配置每次查库，改配置、换主配置后立即生效；Java 用 Guava 本地缓存，10 秒刷新。建过的客户端同 Java 不移除：本进程用过的配置删除后，其中的文件仍能下载、删除，直到重启；没用过的按系统异常。存储器类型以第一次使用时为准。之后配置换成别的类型时，DB 存储器仍能下载、删除，上传写入内容后报错，同 Java；其它存储器按系统异常。FTP、SFTP 的配置能解析就算用过，不看是否连得上；Java 第一次连不上时不算用过。
- 文件下载响应的 `Content-Type` 在识别类型后补 `;charset=UTF-8`，已有 MIME `charset` 参数时保留原值；代码生成 ZIP 同样返回 `application/zip;charset=UTF-8`，与 Java 实际响应一致（`server.servlet.encoding.force: true`，实跑）。
- 主配置切换、单删、批删照 Java 不加锁，切换与删除并发时，可能没有主配置，或删掉刚被设为主配置的行。
- 上传先写内容再登记，删除先删内容再删记录，都不开事务，同 Java：登记失败时内容留在存储器里。批量删除逐个校验路径并删除内容，中途失败时已删的内容不恢复、记录全部保留，全部成功后才删记录。
- LOCAL 上传先写同目录的临时文件 `.upload.{随机}.tmp` 再改名替换（同 Go），写入失败不留半截文件；Java 直接截断原文件再写。Go 用 `os.Root` 拒绝经符号链接走出 basePath，Node 没有等价的 API：对已存在的各级目录与目标取 realpath，要求仍在 basePath 的 realpath 之内，越出时按系统异常；检查与使用之间仍有竞争窗口（basePath 下的目录被并发换成符号链接），basePath 不应交给不可信的写入方。
- multipart 在内存里解析（请求体上限 32 MiB），不写临时文件；Tomcat 超过阈值时落盘。名为 `file` 的文件部件有多个时取第一个（同 Spring `getFile`）。普通字段不看部件的 charset，一律按 UTF-8 解码；Tomcat 按部件 charset 解码，非 UTF-8 的表单字段没有对照。解析失败时没有请求体参数（不保留半解析的字段）、其它 `multipart/*` 不解析、顶层 Content-Type 参数严格解析、嵌套的 `multipart/mixed` 部件跳过，均同 Go 第 13 节的 multipart 条目。
- 下载整个读入内存后一次写出（带 `Content-Length`），Java、Go 流式输出（分块）；不支持 Range（同 Java）。`/{configId}/get` 与 `/{configId}/get/`（路径为空）由 `getFileContentWithoutPath` 处理，配置编号绑定成功后按系统异常，同 Java。
- S3 支持预签名，DB、LOCAL、FTP、SFTP 的预签名按系统异常。外置存储的实现见第 9 节，样板的边界见第 11 节。

### 地区与 IP

- App 的 `/app-api/system/area/tree`、`/app-api/system/dict-data/type` 与 `/app-api/system/tenant/get-by-website` 允许匿名访问。租户查询忽略租户过滤，字典按请求租户校验。管理员令牌不能作为会员令牌使用。
- IP 不合法（含 IPv6、首尾 U+00A0 等 `String#trim` 不去掉的字符）、查不到或区域不是整数时按系统异常，同 Java；错误日志的异常消息是 Java 对应异常的文案，类名为 Node 的 `IpLookupError`。

### OAuth2

- 客户端编号查重遇到多行时按系统异常（同 Java `selectOne`）。创建时请求里的 id 照写；更新时 id 为 null 报「OAuth2 客户端不存在」，列表与 description、additionalInformation 为 null 时不改。
- 列表列的读写同 JacksonTypeHandler（同 Go）：写库时 null 成员写 `null`；读库时成员按 String 读取（数字取原文、布尔为 true/false），对象或数组成员按系统异常。`additionalInformation` 的校验同 hutool `JSONUtil.isTypeJSON`（去首尾空白后只看首尾字符）。
- 强制退出逐个走登出流程，前面的删除不因后面的失败回滚（同 Java）；只删除请求租户内的令牌，其它租户的令牌照常返回成功、不删除（同登出，第 13 节开头）。

### 数据源配置

- 连接校验与打开连接（代码生成读表结构）支持 `jdbc:mysql://`（mysql2）与 `jdbc:postgresql://`（pg，同 Go 用 pgx 实连）；其它写法同 Go：Connector/J 的 `address=(…)`、带 `用户@` 的主机不支持，多个主机依次尝试。Java 交给 DriverManager，凡是装了驱动的地址都会尝试。`jdbc:postgresql://` 的参数同 Go：`sslmode` 默认 prefer（只写 `ssl=true` 时为 verify-full）；prefer 先 TLS（不校验证书）、服务端不支持 TLS 时改用明文，allow 先明文，require 不校验证书，verify-ca 只校验证书链，verify-full 还校验主机名，其它取值连不上；`currentSchema` 作为 `search_path`、`ApplicationName` 作为 `application_name` 随启动参数发送，其余参数不转换（`currentSchema` 经 `options` 的 `-c search_path=…` 发送，服务端 `pg_split_opts` 按 C `isspace` 切分、反斜杠转义下一字节，`searchPathOption` 给反斜杠与空格、`\t`、`\n`、`\v`、`\f`、`\r` 都加反斜杠；由 `test/integration/jdbc-current-schema.it.ts` 覆盖）；库名为空时用用户名。连上后执行 `SELECT 1`。
- 连接超时 5 秒（同 Go），Connector/J 默认不限时。TLS 按 `sslMode`（或旧的 `useSSL`）：PREFERRED 先试 TLS（不校验证书），服务端不支持 TLS 时改用明文；REQUIRED 不校验证书；VERIFY_CA 与 VERIFY_IDENTITY 都校验证书链与主机名（比 VERIFY_CA 严格，同 Go）。其余 Connector/J 参数不转换；明文连接上的 caching_sha2_password 由 mysql2 自动取服务端公钥，不看 `allowPublicKeyRetrieval`（同 Go）。
- `jdbc:sqlserver://主机[:端口][;属性=值]…`（mssql）：转换 `databaseName`（或 `database`）、`encrypt`（默认 true）与 `trustServerCertificate`（默认 false），其余属性不转换；不支持 `主机\实例名`。表结构读取照 Generator 的 SqlServerQuery 与 SqlServerTypeConvert，主库同样适用。
- 编号 0 的主库展示为本服务 `YUDAO_DATABASE_URL` 转成的 `jdbc:mysql://主机:端口/库名`（`postgres://`、`postgresql://` 转成 `jdbc:postgresql://…`），只保留 ssl-mode、sslmode、charset、timezone 等白名单参数，不含密码（同 Go）；Java 展示 Spring 配置里的原始 JDBC 地址。
- 加密密钥长度在启动时检查（同 Go），Java 在第一次读写加密字段时报错。

### 代码生成

- 表结构读取（`meta.ts`）：MySQL 经 `information_schema`（对应 MyBatis-Plus Generator 3.5.x 的查询与类型转换）；PostgreSQL（主库或 `jdbc:postgresql://` 数据源）经 `pg_catalog` 读当前 schema 的普通表与分区表，JDBC 类型名照 pgjdbc 42.7.14 getColumns（照 Go 的 `postgresJDBCType`、`postgresLength`）。其它数据源连不上，与 Java 连不上时一样为系统异常。导入的字段逐项对照 Java 实跑（E2E 的 `fixtures/codegen_mysql_meta.json`、`codegen_postgres_meta.json`，取自 Go）。生成的 PostgreSQL 菜单 SQL 按 `lastval()` 取菜单编号，原样根 SQL 的 `system_menu.id` 没有默认值，手工执行前要临时设默认值 `nextval('system_menu_seq')`（E2E 同 Go 在事务里加上再去掉）；与 Java `sql.vm` 逐字相同，与生成方无关。
- 导入的表结构在事务开始前全部读取，读取失败的错误在该表的位置报出（与 Java 逐张读取时的第一个错误相同）；事务只写本库。`tableNames` 的匹配同 Java：null 与空串排除系统表后取排序的第一张表；名字按逗号拆开，只有逗号时不过滤；忽略大小写相等或按正则全匹配，非法正则按系统异常。
- 表名正则的差异：
  - 一次导入的全部表名共用 1 秒，超过按系统异常。Java 不限时，但只占住该请求的线程，这里会占住整个进程。
  - 开头的 `(?i)`、`(?s)`、`(?m)` 会转换。占有量词、原子组按系统异常。
  - `\Q…\E`、`\p{…}`、`\A`、`\z` 和字符类交集在 JavaScript 里含义不同，匹配不到表。
  - 落单的 `{`（如 `a{1,2}` 按逗号拆开后）Java 按系统异常，这里当普通字符，返回表不存在。
- 修改请求里 `table` 与 `columns` 的绑定先 `table` 后 `columns`，同时有类型错误时报 `table` 的（Jackson 按文档顺序报第一个）；校验先 `table` 后各个非 null 的字段，`columns` 的 null 成员在校验之后按系统异常（同 Go，Java 未实跑）。
- 预览与下载支持 Vue3 Element Plus（20）、Vben2（30）与模板 ONE（1）、TREE（2）、主表（10、11、12）、SUB（15）。其它前端返回 501。Vben2 按 Java 的四个模板输出，树表与主子表没有专用的 Vben2 分支。后端生成 NestJS TypeScript，树表后端模板没有 Java 对照，子表关联列按 Long 处理（Java 取列的 javaType）。Java 的 `yudao.codegen` 配置按其 `application.yaml` 的取值固定（批量删除开、导入与单元测试关、VO 类型 10）。
- 生成的控制器提供 `GET /export-excel`，登记导出操作的访问日志元数据。管理端校验 `:export` 权限，用户 App 要求登录。查询复用分页或树表列表的参数绑定和租户范围，分页参数校验通过后才改用 `PAGE_SIZE_NONE`。导出字段按响应列的顺序生成，字典取 `DictFrameworkUtils`，日期时间取 `ZoneClock`，多选字段有字典时写标签、无字典时写 JSON 数组。`codegen-alias.it.ts` 在两种库上挂载生成的模块，通过 HTTP 核对别名读写、创建人与更新人、筛选、导出权限、取消分页和租户隔离，并用 ExcelJS 回读表格。
- 配置重复的 Java 属性名时照 Java 预览、下载，生成模块说明中列明冲突字段。一个 JSON 键无法区分两个不同的值，重复属性的生成物编译不通过，修改配置后再生成。`generated-compile.spec.ts` 检查两列都写出；固定字段按物理列识别，业务字段叫 `creator`、审计字段改名为 `auditCreator` 时，生成服务的两种值分别读写（`test/integration/codegen-alias.it.ts`）。
- 生成的类型：Long 为 `bigint`，Integer、Short、Byte 为 `number`，Boolean 为 `boolean`（库里 bit），日期时间为 `Date`（响应为毫秒时间戳），BigDecimal、Double、Float 在库里按数字原文（`string`）读出、响应转成 `number`，集合为数组（库里存 JSON 数组文本，`framework/db/columns.ts` 的 `jsonArrayText` 与 `to*ListOrNull`）；主键固定 `bigint`；非日期字段的 BETWEEN 条件按等于（同 Go）。`DATE` 列是 `LocalDate`，查询条件的类型与绑定见第 9 节「时间列分开」；Java 基线 `pageReqVO.vm` 只在有 `LocalDateTime` 条件时导入时间类，从不导入 `java.time.LocalDate`，有 `DATE` 查询条件的表生成的 Java 分页 VO 编译不过，Java 侧的对照按模板声明的类型与注解补齐导入后实跑。
- 模板里的 Velocity 写法按本次用到的情况移植：大小写转换用 JS 的 Unicode 映射（Java 按默认区域）；字典类型为 null 按空串；`#set` 赋 null 时保留旧值的行为没有模拟（56 组对照未出现差异）。预览的 SQL、Vue、TS 与 Java 逐字节一致，ZIP 的压缩字节、时间戳与 Java 不同。

### 社交登录

做法同 Go 的「社交登录」与第 9 节，平台请求在 `system/social/provider`。

- 凭据只取本租户、该用户类型、已启用的社交客户端（`selectOne`，多行按系统异常），不合并 yaml 的全局配置，不内置示例密钥。社交客户端查重同样按 `selectOne`。与 Java 一样返回密钥（编辑回显）。小程序订阅消息由 `social-client-subscribe.controller.ts` 与 `social-wxa.service.ts` 处理，全局默认配置见第 11 节。
- state 为去掉连字符的 UUID，存 Redis `social_auth_state:{state}` 24 小时，值绑定「租户:用户类型:平台:社交客户端编号」；登录、绑定时值一致才用 Lua 原子比较删除，上下文不符的请求不通过也不消耗；空值或超过 128 字节不查缓存，直接 `Illegal state`。每次登录、绑定都校验并消费 state、向平台换码，不按 type + code + state 复用历史社交用户（Java 复用）。
- 社交用户按 type + openid（取编号最小的一条）更新或插入，不保存可复用的授权材料：`token` 为 NULL、`code` 为空串、`state` 为 NULL，原始令牌数据置空令牌类字段，原始用户数据递归删除凭据键（忽略大小写与下划线，键表同 Go、Rust），超过 1024 个字符存 `{"truncated":true}`；昵称、头像超过列宽按字符截断。管理端 `get`、`page` 的 token、code、state 为 null，原始数据再去一次凭据键，不是合法 JSON 时为 null（库里可能有 Java 写入的完整令牌）。原始用户数据的键按 UTF-8 字节序输出、数字保留原文（Go map 编码；Java fastjson 为 HashMap 顺序）。
- 未绑定的社交登录报 1_002_000_005，同时写一条 10 分钟的接续记录（`social_auth_continuation:{租户}:{用户类型}:{平台}:{sha256(code\nstate)}`，值为社交用户编号与客户端凭据指纹）；账号密码登录带同一 code、state 时，密码通过后 GETDEL 取用，凭据指纹不一致报授权失败「社交平台配置已变更，请重新授权」，没有记录时再向平台换码。个人中心绑定只换码。
- 绑定先在事务外向平台换码，再在一个事务里锁定被绑定的用户（本租户、未删除、未停用，`FOR UPDATE`；停用报 1_002_003_006）、保存社交用户、按条件删除（只改 `deleted`）该社交用户已有的绑定与该用户在同一平台的绑定后插入新绑定。解绑照 Java 删本人在该平台的全部绑定；绑定、解绑、绑定列表按登录用户自己的租户，不随 `visit-tenant-id` 切换。
- 授权码与 state 限 256 个字符（Java 不限制，表里两列为 varchar(256)），超过报参数错误。
- 平台请求用 `node:http`/`node:https` 与模块自己的 Agent：不读代理环境变量、不跟随重定向，连接 10 秒、整体 30 秒超时，响应体上限 8 MiB（超过报「社交平台响应过大」），非 2xx 只告警、仍按 JSON 解析（同 JustAuth）。平台错误只给本地文案与平台错误码（字母、数字与 `._-`，不超过 64），不带平台 message 原文；网络错误与非 JSON 响应只记固定分类、状态码与长度。授权地址里 `client_id`、`agentid` 按表单编码（Java 不编码，凭据里没有特殊字符时相同），公众号 `redirect_uri` 按 JustAuth `urlEncode`，由 `provider.spec.ts` 对照 JustAuth 1.16.7 实跑的 `testdata/authorize-probe.txt`。
- E2E 用本机社交平台替身（`e2e/support/social_fake.py`，取自 Go，只实现钉钉新版的换码与取用户，只绑 127.0.0.1 随机端口），经 `YUDAO_SOCIAL_API_BASE_OVERRIDE` 改发，Host 头保留平台域名。

### 短信

做法同 Go 的「短信」。

- 管理端照 Java 的 `SmsChannelController`、`SmsTemplateController`、`SmsLogController`，精简列表另有 `simple-list` 别名。模板保存前依次校验渠道存在且开启、编码唯一（`selectOne`，多行按系统异常，同 Go）、渠道侧模板（异常按 1_002_012_002 带「类名: 消息」根因，审核中、未通过各自报错），参数名按站内信的 `\{(.*?)}` 解析。删除渠道前校验没有模板，批量删除不校验存在。四张表都 `@TenantIgnore`。
- 发送照 `SmsSendServiceImpl`：模板 → 渠道 → 手机号 → 参数；模板与渠道都开启时写 INIT 日志、在后台发送（Java 经 MQ 事件 `@Async`），否则写 IGNORE 日志。后台发送每条最多 2 分钟，建不出客户端时只记日志、日志停在 INIT（Java 的异常在 try 之外），发送出错写 FAILURE 与 `EXCEPTION`、根因文案；停机时 HTTP 排空后最多等 10 秒让进行中的发送写完结果。
- 回调免登录、忽略租户；华为云、七牛云照 `@RequestBody String` 空请求体 400，阿里云、腾讯云读原始请求体，空串解析失败为系统异常；请求体超过 2 MiB 报 400「请求体过大」。表单 POST 时 `@RequestBody` 读到按参数表（查询串在前、名字按首次出现）重拼的 `名=值&…`（`framework/web/binding/params.ts` 的 `formPostBody`，`URLEncoder` 编码，Content-Type 区分大小写地含表单类型才算），阿里云、腾讯云读到空串。不验签（同 Java）。
- 客户端与 Hutool 语义（HashMap 遍历顺序、Hutool JSON 读写与取值、`decodeParamMap`、JDK 时间与数字解析）在 `sms/client/*`、`hutool.ts`，期望值来自 Go 附带的 Java 探针实测样本（`testdata/hutool-probe.txt`）与 Java 签名向量；渠道请求用社交登录的 `node:http` 传输：不读代理环境变量（Go 读 `ProxyFromEnvironment`）、不跟随重定向，连接 10 秒、整体 30 秒，响应体上限 8 MiB，传输失败只给固定阶段文案。华为云的 TLS SNI 取主机名（不带端口）。
- 验证码照 `SmsCodeServiceImpl`、`SmsCodeRedisDAO`（两段 Lua 原样）：发送间隔按手机号加场景，当日条数按手机号，再占 IP 当日与当前小时额度（小时不足时归还当日）。范围默认 100000～999999（第 11 节），其余参数固定为 Java 默认值。
- 同一手机号的签发串行，用两把锁：
  - 先取 Redis 锁 `sms_code_send_lock:{mobile}`（10 秒，比较删除），再取数据库命名锁（`SmsRepository#tryLockMobile`）。Redis 租期可能短于读库、判断、写库的排队时间，命名锁不按时间过期。会话由 `framework/db/session.ts` 的 `DbSession` 独占一条池连接，签发的读与写都在这个会话上执行，写入提交后才释放；会话中断时锁与写入一起失效。
  - MySQL 用 `GET_LOCK(名称, 0)`，锁名由服务端算，是前缀加「库名:手机号」的 SHA-1（同 PHP、Python）：命名锁在整个 MySQL 服务器上共享，带库名使不同应用库互不影响。返回 1 取到，0 报发送过快，NULL 与其它值按系统异常。
  - OceanBase 首次并发 `GET_LOCK` 同一名字时，几个会话可能都返回 1。平时并发请求已被 Redis 锁挡住，等连接超过租期或 Redis 键丢失时才会同时取锁。所以取到命名锁后再查一次 Redis 锁是否还是自己的，已失去且 `VERSION()` 是 OceanBase 时，释放命名锁并报发送过快；其它数据库照常签发。这种情况下两个请求可能都报发送过快，由用户重试。
  - PostgreSQL 用会话级 `pg_try_advisory_lock(hashtextextended('yudao:sms_code_send:' || 手机号, 0))`，本来按库隔离，键不带库名。SQL Server 见第 6 节。
  - Redis 的锁键与 IP 额度键都不带库名：独立部署的应用要各用独立的 Redis 逻辑库，否则别的应用正在签发同一手机号会让这里报发送过快。
  - 连接只在确认会话里没有锁时归还连接池：取锁返回未取到，或释放时恰好放开 1 个（MySQL `RELEASE_ALL_LOCKS()`，PostgreSQL 先数 `pg_locks` 再 `pg_advisory_unlock_all()`）。取锁报错、返回异常值，释放报错或个数不对时废弃连接。TypeORM 的 `release` 只把连接放回池里，不会清掉会话锁。
  - 取锁与释放各限时 5 秒（`SmsCodeConfig#lockStatementTimeoutMs`，须小于 Redis 租期），经 `DbSession#within`：到期立即废弃连接。取锁超时按系统异常；释放超时继续删除 Redis 键并发送已写入的验证码。只调用驱动的 `destroy`、`end` 不会立即关闭 socket，`discard` 另外执行 `stream.destroy()`。
  - 释放与清理失败只记警告，不带手机号与 SQL，已写入的验证码照常发送。网络不通时服务端何时收回锁取决于 `wait_timeout` 或 TCP keepalive，期间本库同一手机号报发送过快。
  - 由 `sms-code.service.spec.ts`、`session.spec.ts` 与 `test/integration/{db-session,sms-code}.it.ts` 覆盖，后两个在 MySQL、PostgreSQL 上都要跑。
- 与 Java 的差异同 Go：不缓存渠道客户端与模板；验证码绑定签发租户（别的租户报不存在、不占错误次数、不认领，租户 0 的旧行都不通过，发送间隔与当日条数仍跨租户）；同一手机号并发签发只有一个成功（读库超过 Redis 租期时同样成立，靠上面按库区分的 MySQL 命名锁）；各语言的锁名没有完全对齐：Node 与 PHP、Python 相同，Go 是 `SHA1(库名:sms_code_send:{mobile})`（没有前缀，Go 也不再用 Redis 租期），同一个库上混跑 Go 与 Node 时同一手机号的签发互不串行；短信日志与管理端读出遮蔽认证验证码，访问日志不记 `sms-login`、`reset-password` 的 `code`；回调只更新同一渠道的日志，日志的渠道编码取实际渠道。找回密码的查用户、用验证码、改密码在一个事务里，带有效令牌时提交后写「重置用户密码」操作日志，匿名不写（Java 写入时 user_id 为 null 而失败）。

### 邮件

做法同 Go 的「邮件」。

- 管理端照 Java 的 `MailAccountController`、`MailTemplateController`、`MailLogController`，精简列表另有 `simple-list` 别名；三张表忽略租户，账号密码明文存取（同 Java）。删除账号前校验没有模板，批量删除不校验存在；模板保存只校验编码唯一（`selectOne`，多行按系统异常），不校验账号，参数名取标题的（可重复）再接内容里标题没有的。日志的 `toMail` 按 Hutool `StrUtil.isNotBlank` 判断后用 `FIND_IN_SET(值, to_mails) <> 0` 精确匹配。
- 发送照 `MailSendServiceImpl`：模板 → 账号 → 参数 → 收件人。当前管理员的邮箱（按请求租户读取、不套数据权限）排在收件人最前，非法地址按 Hutool `Validator.isEmail`（`mail-email.ts`，5039 条样本对照 Hutool 5.8.48 实跑）丢弃，收件、抄送、密送各自去重，没有收件人报 1_002_025_001，这些校验都在写日志之前。模板开启写 INIT 日志后在后台发送，关闭只写 IGNORE；后台读不到账号时只记日志、日志停在 INIT。日志的 `template_title` 是模板原标题；邮件标题替换参数后按 Java 的替换链依次反转义实体；正文替换参数后经 `formatHtml`（`<pre>` 改 `<div>`，完整文档输出整页）。
- SMTP（`mail/smtp/smtp.ts`，按 Go `smtp.go` 移植，对照 Hutool 6.0.0-M22 + Angus Mail 2.0.5 的可观察行为）：`sslEnable` 为隐式 TLS；只开 `starttlsEnable` 时服务端声明才升级；EHLO 失败时改用 HELO（没有扩展、不认证）；服务端声明 `AUTH` 时认证（明文连接同样认证）：LOGIN 优先、其次 PLAIN，`AUTH=LOGIN` 只在同时声明 `AUTH` 时让 LOGIN 可用，只声明 `AUTH=LOGIN` 时认证失败、不投递；PLAIN 收到额外的 334 时发 `*` 终止认证、不投递。用户名、主机按 Hutool `StrUtil.isBlank` 为空白时回退为发件邮箱、`smtp.` 加邮箱域名。RCPT 依次为收件、抄送、密送，密送不进邮件头；From、To、Cc、Subject 按 Java 实跑的宽度 76 折行（`mail-header.ts`，按 UTF-8 字节计宽，同 Go）。连接、STARTTLS、认证、投递每步按账号 `timeout`（毫秒，0 时 60 秒）限时，整次发送固定不超过 10 分钟，到时关闭连接；管理接口把 `timeout` 限在 65535 毫秒内，库里原有或导入的账号可能超过 10 分钟，这时每步的截止时间取单步时限与剩余总时限的较小值，整体时限不随账号放大（Go `smtp.go` 取 10 分钟与单步时限的较大值，这里不同；`smtp.spec.ts`、`mail.service.spec.ts` 用假时钟覆盖到期停止、FAILURE 回写与连接关闭）；邮件被接收后 QUIT 最多等 5 秒，同样不超过总时限。结果写回 SUCCESS 与 Message-ID，或 FAILURE 与「SMTP 阶段 + 归一化原因（+ 应答码）」，更新人为发起请求的管理员（同 Go）。停机时 HTTP 排空后等 10 秒，仍在进行的发送随即取消（关闭连接，日志保持 INIT，同 Java 进程退出），再最多等 1 秒。
- 与 Java 的差异同 Go：不缓存账号与模板；每步限时与整次上限（Java 只有单次读超时，`timeout` 为 0 时不限制）；TLS 校验证书链与主机名（同固定 Java，Angus Mail 2.0.5 默认校验主机名），用 Node 内置的信任库；`send_exception` 不含服务端回复原文与 Java 异常类名；只实现 LOGIN、PLAIN；Message-ID 为 `<32 位十六进制@本机名>`（本机名不是字母、数字、`-`、`.` 或总长超过 255 时用 localhost）；编码字一律 UTF-8 B 编码，正文为 multipart/mixed 里一段 Base64 的 HTML（Java 对 ASCII 正文用 7bit）；发件人名称直接与账号邮箱组成地址。与 Go 不同、与 Java 相同的两处：EHLO 扩展名不区分大小写（服务端写成小写 `auth` 时照常认证）；MAIL 命令不带 `BODY=8BITMIME`、`SMTPUTF8`（JavaMail 默认关闭这两个参数）。
- 校验与测试：`smtp.spec.ts` 用进程内假服务端覆盖认证机制选择、PLAIN 额外挑战、STARTTLS 与隐式 TLS（自签名证书由 openssl 命令行临时生成，没有 openssl 时跳过）、证书不受信任、取消与 QUIT 收尾、各阶段失败、邮件头折行（To、Cc、From 与 ASCII 主题同 Java 实跑逐字节）；`jsoup.spec.ts` 逐字节比对 8743 条 Jsoup 1.24.1 实跑语料（`testdata/jsoup_cases.tsv.gz`，取自 Go）。正文按 JS 字符串（UTF-16）处理，孤立代理项与 Java 一致。

### 其它

- 多个字段同时校验失败时按 DTO 字段声明顺序取第一个（第 4 节），Java 不保证顺序。
- 验证码的一级挑战用 `GETDEL` 原子取出，Java AJ-Captcha 先读后删，并发下可能多次通过。
- 验证码的 token 只接受本服务生成的 32 位小写十六进制，Java AJ-Captcha 不做这项检查。坐标只比较容差，不限制在图片范围内；文字点选按挑战的点逐个比较，多交的点忽略，比到缺少的点时按系统异常、挑战同样作废，都与 Java 一致。
- OAuth2 开放接口每次查库读取客户端（Java 缓存），授权码在事务中加排他锁消费（Java 先查后删）。授权码与批准记录按租户读写（同 Java），其它租户的授权码按不存在处理。
