# Node.js 实现约定

继承[根规范](../AGENTS.md)，这里只写 Node.js 的做法。契约基线、线格式、租户、事务、测试与运行证据以根规范为准；令牌、提交后副作用这类已在 Rust、Go 确认过的家族约定，以 [Rust 规范](../rust/AGENTS.md)和 [Go 规范](../go/AGENTS.md)的对应章节为准，本文件只写 Node.js 的落点和要额外防的坑。

## 1. 现状

- 2026-12-06 按用户指令与其它语言并行开工（覆盖原先「Go 登录纵切通过、共用用例抽出后再开工」的条件）。起点是单包 NestJS 的 MySQL 登录纵切：租户按名查编号、精简列表、按域名查询，验证码三种模式的获取与校验，账号密码登录（含二次校验与登录日志）、刷新令牌、登出、权限信息与菜单树。命令见第 11 节，HTTP E2E 入口 `e2e/nodejs/run.sh --help`。
- 2026-12-07 System/Infra 第一批（管理端）：部门、岗位、字典类型与数据、菜单、角色、授权（角色菜单、数据范围、用户角色）、用户与个人资料、租户与租户套餐（创建租户在一个事务里建角色与管理员）、操作日志查询（角色、用户共 7 处写入）、登录日志查询，Infra 参数配置。验收记录在 `output/family-six-system-infra.PUzvG2/nodejs/checkpoint.md`。
- 2026-12-07 P1：API 访问与错误日志、通知公告、Redis 监控、站内信（模板、发送、我的站内信）；`/infra/ws`、`/infra/sse/*` 长连接与公告推送（`/system/notice/push`）。
- 2026-12-09 P1：定时任务与执行日志（本地模式，第 9 节）：`/infra/job/*`、`/infra/job-log/*` 除两个导出 Excel（`infra/job`、`system/job`），Cron 与调度器在 `framework/job`。
- 2026-12-09 P0 文件：文件配置与文件（`/infra/file-config/*`、`/infra/file/*`，DB 与 LOCAL 存储器），multipart 解析（`framework/web/binding/multipart.ts`，第 9 节），文件类型识别为 Tika 3.3.1 的移植（`infra/file/filetype`，同 Go）。
- 2026-12-09 P2 地区与 IP：`/system/area/tree`、`/system/area/get-by-ip`（`framework/ip`，第 9 节）。
- 2026-12-09 P2 OAuth2 管理：客户端的增删改查（`/system/oauth2-client/*`）、访问令牌的分页与强制退出（`/system/oauth2-token/*`，经登出流程，登录日志 `LOGOUT_DELETE`）。
- 2026-12-09 P2 数据源配置：`/infra/data-source-config/*`，密码按 EncryptTypeHandler 加密（`framework/db/encryptor.ts`），连接校验支持 `jdbc:mysql://`，2026-12-15 起另支持 `jdbc:postgresql://`（第 13 节）。
- 2026-12-09 P2 社交登录：社交客户端、社交用户的管理接口，社交授权跳转、社交快捷登录、账号密码登录时绑定、个人中心绑定与解绑（`system/social`，平台请求在 `system/social/provider`，同 Go）。经 HTTP 只用 E2E 的本机钉钉替身验证，其它平台只有请求层的单元测试，没有连过真实平台（第 13 节）。
- 2026-12-09 P2 代码生成：表定义管理（`/infra/codegen/db/table/list`、`create-list`、`update`、`sync-from-db`、`delete`、`delete-list`、`table/list`、`table/page`、`detail`）与预览、下载（`preview`、`download`），表结构读 MySQL（`information_schema`），2026-12-15 起另读 PostgreSQL（`pg_catalog`）；支持 Vue3 Element Plus、Vben2 及单表、树表、主子表模板，后端生成 NestJS TypeScript（第 9 节），其它组合返回 501（`infra/codegen`，同 Go）。
- 2026-12-09 P2 短信：渠道、模板、日志的管理接口（`/system/sms-channel/*`、`/system/sms-template/*` 含测试发送、`/system/sms-log/*`，两个导出 Excel 除外），阿里云、腾讯云、华为云、七牛云四个免登录回调，五个渠道客户端（另有钉钉调试渠道，`system/sms/client/` 每个渠道一个文件），管理端发送验证码、短信登录、找回密码（`/system/auth/send-sms-code`、`sms-login`、`reset-password`）。渠道请求只做了单元测试对照 Java 实测样本，没有连过真实渠道（第 13 节）。
- 2026-12-09 P2 邮件：账号、模板、日志的管理接口（`/system/mail-account/*`、`/system/mail-template/*` 含发送、`/system/mail-log/*`），后台经 SMTP 投递（`system/mail/smtp/smtp.ts`，`node:net`/`node:tls`，不引入依赖），正文按 Jsoup 1.24.1 的规则处理（`jsoup.ts` 经 Go 移植，8743 条实跑语料逐字节一致）。经 HTTP 的投递只用 E2E 进程内的明文 SMTP 验证，STARTTLS 与隐式 TLS 只有单元测试，没有连过真实邮箱（第 13 节）。
- 2026-12-14 注册与扫码登录：`/system/auth/register`（参数 `system.user.register-enabled` 恰为 `true` 才开放，经 `infra/api/config.api.ts` 读取）与 `create-qrcode`、`confirm-qrcode`、`qrcode-login`（`system/auth/auth-qrcode.service.ts`，Redis 键与三段 Lua 同 `AdminAuthQrcodeRedisDAO`，同 Go）。E2E `test_auth_register_qrcode.py` 复制自 Go，三段 Lua 另由 `test/integration/auth-qrcode.it.ts` 在真 Redis 上验证。
- 2026-12-15 PostgreSQL 主库：同一份代码按 `YUDAO_DATABASE_URL` 的协议连接 MySQL 或 PostgreSQL（pg 8.23.1，第 6 节的方言与逐模块差异），数据源配置与代码生成另支持 `jdbc:postgresql://`；同一批 HTTP E2E 与真库集成在 PostgreSQL 17 上通过（第 10 节的实跑记录与没跑的组合）。
- 其后接入 S3、FTP、SFTP、用户导入及模板、Excel 导出、Infra 示例 demo01–03、OAuth2 开放接口和小程序订阅消息。App 的三个匿名接口见第 13 节。mini 没有会员模块，未登记需要会员令牌的 `/app-api/infra/file/{upload,presigned-url,create}`。
- `framework/protection/` 提供基于 Redis 的限流、幂等与全局拦截器（`app.module.ts`）。参数从 path、query 与 body 取，表达式仅支持受限子集，限流用 Lua 滑动窗口。Java 基线的 System、Infra 没有实际使用这两个注解的接口。
- 设计来源是后端调研页（`ruoyi-backend-survey.html`，不在本仓库）的 Node.js 面板：用户已确认 49/49 项，即 3 个首版确认点、19 项技术选型、27 个模块，目录取路线 1（NestJS 按领域模块）。页上标为「尚未实测」的，本文件写在第 2 节表格的「落地前要验证」列或对应章节的待验项里。
- 范围是芋道 Java 后端的 System + Infra，固定基线见根 `README.md`。独立运行，首发单节点：一个 Node.js 进程，不开 `cluster`，不起多副本。先验 Vue3 Element Plus。MySQL 先交付，PostgreSQL 用同一批用例实跑通过后再声明支持（2026-12-15 已按此实跑，范围与没跑的组合见第 10 节）。
- 建立 `package.json`、验收命令或 E2E 入口时，在同一次变更里更新本文件。

## 2. 已确认的选型

| 方面 | 选择 | 落地前要验证 |
| --- | --- | --- |
| 运行时 | Node.js LTS（建仓时在 v26 Active LTS 与 v24 Maintenance LTS 中锁定，须满足所选 NestJS 版本的最低要求）、TypeScript `strict`、ESM、pnpm | NestJS 版本（候选 v12，其核心包只发布 ESM）、脚手架与 tsc / SWC 构建链 |
| HTTP | NestJS + Express 适配器、class-validator、全局拦截器与异常过滤器 | 第 4 节列出的默认行为 |
| 数据访问 | TypeORM，只作查询构造 | `bigint`、`bit(1)`、时间时区；PostgreSQL 序列主键 |
| Redis | node-redis（官方客户端），ioredis 备选 | — |
| 令牌 | `crypto.randomUUID()` 去连字符 | BCrypt 库与 Java 哈希互认 |
| 调度 | 原选 croner；对照未通过，现为 Quartz 2.5.2 `CronExpression` 的 TypeScript 移植（同 Go，**待用户确认**，第 12 节） | 已对照 Java 样本（第 9 节） |
| 推送 | 进程内 Hub，`ws` + SSE | — |
| 上传 | 原选 Multer；无法照 Spring 取文件名，现为按 Tomcat、Spring 规则自写的 multipart 解析（同 Go，**待用户确认**，第 12 节） | 已对照 Java 样本（第 9 节） |
| 验证码 | 服务端自实现，图像库先用 `@napi-rs/canvas` 做样板，sharp 备选 | 目标镜像安装与字形 |
| 日志 | pino，winston 备选 | — |
| 接口文档 | `@nestjs/swagger`（OpenAPI 3） | — |
| 测试 | Vitest（ESM 项目的默认搭配）、Supertest | — |
| 代码生成 | TypeScript 模板函数（P2） | 生成物通过类型检查 |

建仓时锁定的版本（`package.json` 精确版本加 `pnpm-lock.yaml`）：Node.js 24.17.0（`.node-version`，`engines` 为 `>=24.11.0 <25`）、pnpm 11.5.2、TypeScript 6.0.3（typescript-eslint 8.74 要求低于 6.1）、NestJS 12.6.3（只发布 ESM）加 `@nestjs/platform-express`、Express 5.3.0、TypeORM 1.1.4、mysql2 3.26.1、node-redis 6.4.0、`@node-rs/bcrypt` 2.0.0、`@napi-rs/canvas` 1.2.1、pino 10.4.0、class-validator 0.15.1、Vitest 5.1.2、ESLint 10.16.0。

- HTTP 适配器按上表用 Express。派发文字里出现过「NestJS/Fastify」，与本表冲突，未改选型；要换 Fastify 先问用户。
- 依赖注入一律写 `@Inject(类或令牌)`，不依赖 `emitDecoratorMetadata`，Vitest 的转译不保证输出装饰器元数据。
- BCrypt 选 `@node-rs/bcrypt`（异步 API）。哈希前先按 Spring `BCRYPT_PATTERN` 判断，不符合时按不匹配处理。密码按 Java `String#getBytes(UTF_8)` 转成字节再交给库（`user.service.ts` 的 `passwordBytes`）：孤立代理项写成 `?`，直接传字符串时 napi 写成 U+FFFD，含孤立代理项的密码两边互不认。 本端写入的成本参数为 10，Java 基线的 `SecurityProperties.passwordEncoderLength` 默认 4。
- 双向互认已用固定 Java 库实跑（spring-security-crypto 6.5.11，即 Java 基线 Spring Boot 3.5.16 锁定的版本，JDK 17，默认 `BCryptPasswordEncoder`）：14 个密码（ASCII、空格、中文、四字节字符、拉丁扩展、NUL、71～73 字节与 72 字节边界）Node.js 写入的 `$2a$10$` 哈希 Java 全部校验通过；Java 写入的 `$2a$`、`$2b$`、`$2y$` 哈希 Node.js 全部校验通过；错误密码两边都不通过。超过 72 字节时两边都只认前 72 字节（多一个字符的错误密码同样通过）；Java 6.5.11 的 `encode` 对超过 72 字节的密码抛 `IllegalArgumentException`，Node.js 照常写入，但各写入入口都限 4～16 个 UTF-16 码元（至多 48 字节），这一差异走不到。孤立代理项（`"\ud800abcd"`、`"abcd\udfff"`）修订前互不认、修订后两个方向都按 `?` 互认。夹具与结果在本次运行的输出目录 `nodejs/bcrypt-java/`，`user.service.spec.ts` 用其中 Java 写出的哈希回归。
- 验证码图像用 `@napi-rs/canvas`，字体与素材随包放在 `resources/captcha/`（与 Go 相同的子集字体和 OFL 许可），本机 macOS 实跑通过，目标部署镜像上还没有验证。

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

- framework 现有目录：apilog、captcha、common（enums、exception、pojo、util/{collection,date,http,id,json,properties,string}）、config、datapermission、db、dict、excel、ip、job、operatelog、protection、redis、security、sse、tenant、web（binding、exception、json）、websocket；新能力用到时再建（领域名照根规范第 5 节对齐 Java starter 的子包）。Starter 枚举放在各领域的 `enums/`（apilog、db、ip、sse）。业务表、业务 DTO 和业务流程留在 system 或 infra。字典查询和标签转换放在 `framework/dict`，Excel 读写放在 `framework/excel`。
- 目录已按根规范第 9 节的迁移清单完成（2026-12-20，阶段 0–7）：system 的 `enums/`、`role/`、`menu/`、`grant/`，`sms/client/`（每个渠道一个文件）、`sms/code/`，`mail/smtp/`，社交平台工厂在 `social/social-platform.provider.ts`；infra 的 `datasource/`、`enums/`，`file/client/`（每种存储一个文件），`codegen/` 下 engine、meta、templates，`file/filetype/regex-utils.ts`、`uri-utils.ts`，API 日志写入器的工厂在 `logger/api-log-dispatcher.provider.ts`。`hutool.ts`、`jsoup*.ts`、`mail-email.ts` 按源语义保留原名。
  - 测试资源就近 `testdata/` 是 Vitest 下的现有惯例，保留；兼容探针 `test/excel-compat/`、`test/storage-candidates/` 保持隔离依赖（R19）。
- framework 需要业务能力时（令牌校验、权限判定、租户校验、字典、操作日志和 API 日志的写入），在 framework 定义接口和注入令牌，由 system 或 infra 提供实现，`app.module.ts` 装配。
- 单包。Node.js 运行时不拦循环引用，上表的方向用 ESLint 的路径限制规则守住，建仓时配好并纳入 lint 命令。规则守不住时再提出拆 pnpm 工作区。
- 不建 `migrations/`，不预先建空文件或空层。

## 4. Controller、校验与线格式

- 接口文档默认关闭。`YUDAO_OPENAPI_ENABLE=true` 时允许匿名读取 `GET /v3/api-docs` 的 OpenAPI JSON。`@nestjs/swagger` 扫描 Nest 控制器。`@Route` 提供权限和租户规则，`@Field` 提供 JSON 字段类型，新增接口时按绑定位置补 `@ApiQuery`、`@ApiBody` 等声明，嵌套请求体用 `@ApiProperty` 指明类型。`data` 的结构由 `node scripts/gen-openapi-responses.mjs` 从处理函数的返回类型生成到 `framework/web/openapi-responses.generated.ts`，改动接口或响应 VO 后重跑，`openapi.spec.ts` 检查是否过期。文件等非 `CommonResult` 的响应用 `@ApiFile` 等注解声明。代码生成器为单表、树表、主子表写出同样的参数、请求与响应说明。

- Controller 只做三件事：取参、调用 service、包装响应。Express 和 Nest 的请求对象只出现在 controller 和 `framework/web`，service 与 repository 的签名里没有。
- 下列默认行为在 `framework/web` 统一处理，不在各路由各写一套，第一条纵切用真实请求逐项验证：
  - Nest 的 POST 默认返回 201，Java 是 200。统一 JSON 响应的接口按根规范第 4 节返回。
  - 查询串用 `framework/web/binding/params.ts` 按 Servlet 参数表保留原名、顺序与重复值，`request-params.ts` 按 Spring DataBinder 绑定数组与下标（如 `ids[0]=1`）。不用 qs 先转换成嵌套对象。
  - JSON 数字精度：Express 的 JSON 解析用 `JSON.parse`，超出 ±2^53 的整数在进入 DTO 之前就已丢精度。解析阶段保留整数字面量的原文（例如 `JSON.parse` reviver 的 `context.source`，或无损解析库，建仓时选定并实测），再按字段目标类型转成 `bigint` 或字符串。
  - 标量转换按字段目标类型，以固定 Java DTO 的实际字段和 Jackson 2.21.4 的默认行为对照，不按类型大类统一推断。已核对的空串情形：`String` 字段保持空串；`Long` 字段视为 null（`UserSaveReqVO.deptId`）；`Set<Long>` 字段报「请求参数类型错误」，不转 null（`UserSaveReqVO.postIds`）；`byte[]`、`char[]` 得到空数组；`Object` 保留空串，所以 `NotifyTemplateSendReqVO.templateParams`、`FileConfigSaveReqVO.config`（`Map<String, Object>`）里的 `""` 值原样保留。其它类型按实际字段和反序列化器逐个对照。数字和布尔与字符串互转按 Jackson 默认：字符串字段收到数字或布尔转成字符串，数值、布尔字段收到对应的字符串转成该类型。实现可以像 Rust `framework::web` 的 `parse_json_body` 那样先按目标类型解析、出错再修正，但不照搬它对可空集合的放宽（Rust「与 Java 的差异」）。Vue3 的表单会提交 `deptId: ''`。
  - 参数校验失败、未登录、无权限、业务异常和兜底异常，由全局异常过滤器转成 HTTP 200 加 `code` / `msg`（根规范第 4 节）。拒绝按发生的层次处理，不按成功响应的形式整类排除：认证、权限这一层先拒绝的，下载、导出和 SSE 也照样返回这套 JSON，例如 Java 里未登录的 `/infra/sse/connect` 初始请求被安全管线拦下，返回 HTTP 200 加 `code` 401。进入处理函数之后的分支按 Java 该处理函数的实际状态码和内容类型返回：Java `SseController#connect` 里用户上下文不完整是 HTTP 401、`clientId` 不合法是 HTTP 400、首帧发送或注册失败是 HTTP 503，都是空响应体（固定 Java `SseController#connect`）；下载读取失败、路由边界的错误同样照 Java 实际行为。`/infra/ws` 在 Java 的安全管线里放行，未登录由握手拦截器拒绝，各分支按 Java 握手的实际响应逐一对照，不从 SSE 的结果推导。
- 校验文案写在 class-validator 装饰器的 `message` 里，取自 Java VO 的注解。失败时 `msg` 是「请求参数不正确:」加首个字段的文案。多个字段同时违规时按 DTO 字段声明顺序取第一个（同 Go 第 4 节）；Java 不保证这个顺序，记在第 13 节，共用 E2E 只断言单字段失败（根规范第 6 节）。
- 线格式由统一的拦截器和转换函数处理：
  - 数据库的 `bigint` 以字符串或 `BigInt` 读出，按根规范第 4 节的边界输出数字或字符串，不先转成 `number`。`BigInt` 不能直接交给 `JSON.stringify`。
  - `JSON.stringify` 会丢掉值为 `undefined` 的字段，可空字段显式置 `null`。空列表输出 `[]`。
  - 时间输出毫秒时间戳。驱动把 `datetime` 转成 `Date` 时依赖时区设置，连接配置里显式写时区，与对照的 Java 服务一致。
  - `LocalDate`（MySQL `DATE`，目前只出现在代码生成物）不用 `Date`：用 `framework/common/util/date/local-date.ts` 的 `LocalDate`，读出 `yyyy-MM-dd` 原文、写库用同样的文本，不经服务端时区；响应输出 `[年, 月, 日]`（Java 注册的 `LocalDateSerializer`，`write-dates-as-timestamps: true`）。请求体按 jsr310 `LocalDateDeserializer`（`json-decode.ts` 的 `localDate`）：`yyyy-MM-dd`、`T` 写法（末尾 `Z` 去掉）只取日期，整数是纪元日（毫秒时间戳超出范围、系统异常），`[年, 月, 日]`；`yyyy-MM-dd HH:mm:ss` 报类型错误。范围查询的 `LocalDate[]`（`QueryBinder#dateRange`）同 `LocalDateTime[]` 的数组规则，元素按模式取日期、回退只认 `yyyy-MM-dd`；非范围条件的单个 `LocalDate`（`QueryBinder#localDate`，Java 不带注解）只认 `yyyy-MM-dd`，带空格或 `T` 的日期时间报类型错误，多个值取第一个，`name[下标]` 为系统异常（`date-query-probe.spec.ts` 对照 `testdata/date-query-java-probe.tsv`；不带注解的 `LocalDateTime` 同理为 `QueryBinder#localDateTime`，只认 ISO 的 `T` 写法）。逐条对照 Java 基线实跑（`src/framework/web/json/testdata/local-date-java-probe.tsv`，探针在 `output/family-six-system-infra.PUzvG2/nodejs/codegen-localdate/`）。
- 每条路由用装饰器登记 Java 的权限码，字符串与 `@PreAuthorize` 一致，由全局守卫判定：菜单查不到就拒绝，`super_admin` 放行，免登录的接口显式标出。不用 CASL。
  - 参数绑定与校验先于权限判定（Java 的 `@PreAuthorize` 在参数解析之后）：守卫只登记待判定的权限码，处理函数绑定参数后调用 `ctx.authorize()`，或由 `ctx.tenantScope()` 先行判定。
  - `PendingPermissionInterceptor` 兜底：处理函数返回时仍有未判定的权限码，记一条 ERROR（「处理函数没有判定权限码」）并在写出结果前补判，无权限返回 403、不写出结果。处理函数在判定前抛出业务异常（参数错误 400 以外的 `ServiceException`）时同样先补判，无权限改为 403，不向无权限的用户暴露业务结果（如数据是否存在），因为 Java 的业务异常只会出现在 `@PreAuthorize` 之后；参数错误和系统异常照原样抛出。兜底发生在处理函数执行之后，有写操作的路由必须显式判定；用 `@Res()` 直接写响应的处理函数兜不住，必须在写出前判定。
- 接口文档在第一条纵切通过后接入，只对照路径、方法、参数位置和鉴权。

## 5. Service 与错误

- Service 和 Repository 默认是具体的 provider 类。接口只用在两种情况：framework 反向调用业务（第 3 节），或者确实有多个实现，例如文件存储、推送发送器、验证码存储。
- 业务错误抛 framework 定义的业务异常，带 Java 的错误码和文案，由全局过滤器转成响应。service 不构造 HTTP 响应。
- 写操作先校验后落库，校验拆成 `validate` 开头的方法。
- Java 没有的缓存不加。缓存名、键格式和失效时机照 Java。
- 每个 Promise 都要 `await` 或显式处理。ESLint 的 `@typescript-eslint/no-floating-promises` 和 `no-misused-promises` 设为错误。

## 6. Repository、TypeORM、租户与数据范围

- TypeORM 只当查询构造用：读用 QueryBuilder，写用显式的 insert、update 并列出要写的列。`synchronize` 关闭，不用 `@DeleteDateColumn`（它按时间列工作，芋道的 `deleted` 是 0 / 1 标志），不注册改写查询的订阅器。
- repository 方法通过参数接收 `EntityManager`，在连接池和事务上都能运行，自己不开启也不提交事务。
- 第一条纵切先实测三处：`bigint` 的映射（TypeORM 默认读成字符串）、MySQL `bit(1)` 列读成布尔和零值更新、时间列与时区。主键生成和逻辑删除（查询加 `deleted = 0`，删除写 `deleted = 1`）都经 `framework/db` 的统一入口，各 repository 不自己处理。
- 方言由连接决定（`createDataSource` 按 `YUDAO_DATABASE_URL` 的协议分派：`mysql://` 与 `mariadb://` 用 mysql2（MariaDB 使用独立方言生成共享锁），`postgres://`、`postgresql://` 用 pg 8.23.1），判断用 `columns.ts` 的 `isPostgres(manager)`，方言片段集中在 `framework/db`（照 Go 第 6 节与 yudao `DbTypeEnum`、`SqlDialectUtils`）：
  - 主键：MySQL 用自增列；PostgreSQL 的表没有默认值，`insertRow` 先取 `nextval('<表名>_seq')` 写入 `id` 再插入，返回实际主键，对应 Java 在 PostgreSQL 上的 `IdType.INPUT` + `@KeySequence`（插入前无条件覆盖，请求里带的 id 不生效）。`@KeySequence` 不同名的登记在 `SEQUENCE_OVERRIDES`（9be291b 只有 `system_oauth2_refresh_token` 取 `system_oauth2_access_token_seq`）。各 service 的 `insertedId(请求的 id, insertRow 的结果)` 只返回后者。
  - 列类型：`deleted` 在 PostgreSQL 是 `int2`，写 `1`/`0`，不能写 `true`（修订前 OAuth2 令牌删除写 `deleted: true`，PostgreSQL 报 22P02）；其余 `bit(1)` 列是 `bool`，读出 boolean（`bitToBoolean` 兼容），写入与比较用绑定参数 `true`/`false`，不能与整数字面量比较（文件主配置 `master = 1` 改为绑定 `true`）。`tinyint` 是 `int2`。
  - 时间：`timestamp`（不带时区）与 `date` 的类型解析器在本连接池换成原文（oid 1114、1082，不改 pg 的全局解析器），经 ZoneClock 换算，同 MySQL 的 `dateStrings`。PostgreSQL 存到微秒。请求体里带偏移的 ISO 日期时间按 JDBC 四舍五入到微秒，毫秒以下的部分在 `Date` 之外保留到写入，响应仍是毫秒时间戳。
  - 片段：`dialect.ts` 的 `findInSet`（MySQL `FIND_IN_SET(:p, 列) <> 0`，PostgreSQL `POSITION(',' || CAST(:p AS VARCHAR) || ',' IN ',' || 列 || ',') > 0`）；`clean.ts` 的分批物理删除（PostgreSQL 的 DELETE 不支持 LIMIT，按主键 `id` 子查询）；`schema-check.ts` 按 `DATABASE()` 或 `current_schema()`，别名一律小写；`where.ts` 的 `jsonContainsIfPresent`（代码生成物的多选条件，PostgreSQL 为 `CAST(列 AS jsonb) @>` 单元素数组）；`dialect.ts` 的 `quoteIdentifier`、`qualifiedColumn`、`selectColumnsAs`（代码生成物引用取自表结构的列名：MySQL 反引号、PostgreSQL 双引号，同种引号写两次）。原生 `manager.query` 的占位符两边不同（`?` 与 `$n`），能用 QueryBuilder 的不写原生 SQL（字典类型的 `updateToDelete` 改成 QueryBuilder）。`affectedRows` 兼容 PostgreSQL 原生 DELETE 返回的 `[rows, rowCount]`。
  - 字符串比较是否区分大小写：MySQL 取决于列的排序规则（`utf8mb4_unicode_ci` 不区分），PostgreSQL 默认区分；两边各自与同一种库上的 Java 一致。
  - 逐模块的差异（其余模块两种库走同一份代码、同一批用例）：
    - 租户：按域名查租户（`tenant.repository.ts`、`tenant-admin.repository.ts` 的 `websites`）用 `findInSet`。序列校准见下面「PostgreSQL 部署」。
    - 邮件：日志分页按收件人查 `to_mails` 用 `findInSet`。
    - 短信：签发锁为会话级 advisory 锁（第 13 节「短信」）。
    - OAuth2：令牌的逻辑删除写 `deleted = 1`；登出的 `deleteByRefreshToken`（Java `delete(Wrapper)`，不填充审计列）在 MySQL 上由列的 `ON UPDATE` 改 `update_time`，PostgreSQL 没有 `ON UPDATE`，`update_time` 保持原值（按 `delete(Wrapper)` 不填充推断与 Java 在 PostgreSQL 上相同，没有对照 Java 实跑）。
    - 字典：类型删除改用 QueryBuilder（同时写 `deleted`、`deleted_time`）。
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
  - 状态：**还不算已支持**。2026-12-23 在 SQL Server 15.0.4510.2 上跑集成测试，77 项通过、3 项失败（都是没有执行上面的部署脚本），`oauth2-open.it.ts` 准备阶段超时没有跑。端到端测试还没有跑通过。
- **PostgreSQL 部署**（`scripts/postgresql-after-import.sql`，根 SQL 不改，服务不执行、不改序列）：导入原样 `sql/postgresql/ruoyi-vue-pro.sql` 之后、接续已有数据（Java 或其它实现写过的库、迁移或只导数据的恢复）之后，由部署方用部署账号执行一次 `psql -X -v ON_ERROR_STOP=1 -d <库名> -f nodejs/scripts/postgresql-after-import.sql`（照 Rust `deploy/postgresql-after-import.sql`）。它把两条序列推过已用的编号，只前移、可重复执行，末尾按同样的候选重扫核对，以 NOTICE 输出 `next`、`used`：
  - 只扫描、读写 `current_schema()`，所有业务表与序列都限定 schema。固定表、序列缺失时停止，不借用 search_path 中其它 schema 的同名对象。 业务 schema 内带整数 `tenant_id` 的分区若归属其它 schema 的根表，部署脚本会在修改序列前停止，避免漏算编号。
  - `system_tenant_seq`：推到 `system_tenant.id` 与当前 schema 里所有整数 `tenant_id` 列（候选从 `pg_catalog` 列出，含分区表的父表；不用只列出有权限之表的 information_schema）的最大值。原样脚本的序列从 167 开始，而种子 `system_role` 已有租户编号 167～172 的「租户管理员」，不执行时首次创建租户取到 167，报 1_002_002_001「已经存在名为【租户管理员】的角色」，整体回滚但序列照样前移（Java 9be291b8 用同一序列，按源码相同）。执行后首次创建取 173。
  - `system_oauth2_access_token_seq`：Java 的 `OAuth2AccessTokenDO`、`OAuth2RefreshTokenDO` 都标 `@KeySequence("system_oauth2_access_token_seq")`（本服务 `SEQUENCE_OVERRIDES` 相同），推到两张令牌表主键的最大值；`system_oauth2_refresh_token_seq` 不用、不动。原样导入时两张表为空，不改。
  - 前提：导入已提交，所有会从这两条序列取号或写带 `tenant_id` 表的进程（本服务各实例、Java、迁移任务）已停止并断开，`setval` 不随事务回滚、读最大值与 `setval` 之间不是原子的；序列若改过 CACHE，旧会话预取的编号仍会发出。
  - 账号与权限：部署账号要 schema 的 USAGE、全部表的 SELECT（候选表与令牌表）、两条序列的 SELECT 与 UPDATE（`setval` 要 UPDATE），并且能看到候选表的全部行。服务运行账号只需：库的 CONNECT、schema 的 USAGE、业务表的 SELECT/INSERT/UPDATE/DELETE、序列的 USAGE（`nextval`）；它执行本脚本报「当前账号对序列 system_tenant_seq、system_oauth2_access_token_seq 缺少 SELECT 或 UPDATE 权限」，序列不变。运行账号的这组权限只在 `test/integration/pg-deploy-sequence.it.ts` 覆盖的租户创建、令牌签发上实跑过（服务的全部接口仍以超级用户跑 E2E）。
  - 行级安全（2026-12-15 修订，对照 `test/多语言/5cf1aca-Rust与DotNet部署RLS和分段权限实跑.md`：部署账号有 SELECT 但受 RLS 限制时，Rust、.NET 的脚本只看到策略放行的行，高位 9001 被隐藏仍退出 0）：脚本不关闭、不绕过 RLS。先用 `row_security_active` 列出对当前账号生效 RLS 的候选表（`system_tenant`、两张令牌表与全部带 `tenant_id` 的表），有就报错退出、两条序列都不改；再把本事务的 `row_security` 设为 off（同 pg_dump：会被策略过滤的读取改为报错，对超级用户、BYPASSRLS 与未设 FORCE 的表所有者不生效）。可见性不足时由 DBA 换用表所有者（表未设 FORCE）或有 BYPASSRLS 的部署账号。
  - 一次读完再推进（同一修订）：修订前按租户、令牌分两段，令牌序列缺 UPDATE 时第二段失败而租户序列已前移（同上 Rust、.NET 的回执）。现在一个 DO 块里先检查 RLS 与两条序列的权限、读完全部最大编号，之后才对两条序列 `setval`，任一检查或读取失败两条都不动；`setval` 不随事务回滚，两次 `setval` 之间第二次失败（执行中途被撤权）时第一条已前移，补齐条件后重复执行即可（只前移）。
  - 实测（`test/integration/pg-deploy-sequence.it.ts`，PostgreSQL 17.12，同一服务器上新建库原样导入根脚本，新建上面两种账号，服务的 `TenantAdminService`、`OAuth2TokenService` 用运行账号连库，Redis 用本轮 Redis 的 7 号库）：原样导入时租户序列下一个值 167；未执行时首次创建租户得 1_002_002_001，租户、管理员账号都不留、租户管理员角色数不变，序列到 168；运行账号执行被拒、两条序列不变；部署账号执行后 NOTICE 为 `system_tenant_seq next=173 used=172`、`system_oauth2_access_token_seq next=1 used=0`，再执行完全不改；首次创建租户得 173，首次签发令牌的刷新令牌、访问令牌依次为共用序列的 1、2，`system_oauth2_refresh_token_seq` 不变。接续 Java 按同一序列写入（模拟 Java 的 `nextval` 插入租户与一组令牌）：本服务接着得 175 与令牌 5、6，回退给 Java 后 Java 接着得 176 与 7、8，脚本不改。已用编号越过序列（显式写入租户 177、178 与令牌 9、10）：首次创建租户撞主键 `pk_system_tenant`（23505，系统异常）、整体回滚，首次签发撞 `pk_system_oauth2_refresh_token`、令牌行数不变；执行后 NOTICE 为 `next=179 used=178`、`next=11 used=10`，接着得 179 与 11、12。RLS 与分段权限（同上多语言回执的场景）：自定义业务表启用 RLS、策略只放行租户 101（所有者看得到 9001），部署账号执行报「当前账号读取 … 时受行级安全策略限制」，两条序列都不变、表仍启用 RLS；DBA 解除 RLS、另写入访问令牌 63001、撤回部署账号对令牌序列的 UPDATE 后执行，报缺少权限，租户序列也不前移；补回权限执行两次都成功，NOTICE 为 `next=9002 used=9001`、`next=63002 used=63001`，第二次不改。`e2e/nodejs/run.sh --db postgresql` 与 `scripts/integration.sh --db postgresql` 导入后都执行这个文件（本轮账号是镜像的初始超级用户）。Java 在 PostgreSQL 上没有实跑，Java 的写入只按源码用 `nextval` 模拟。
- `create_time`、`update_time`、`creator`、`updater` 由应用写入（PostgreSQL 的脚本没有 `ON UPDATE`）。 MyBatis-Plus 自动填充的 creator、updater 在匿名操作时写 NULL（`framework/db/columns.ts`），按条件的 `update(null, wrapper)`、`delete(wrapper)` 不填充。
- 租户按根规范第 5 节和 Go 第 6 节：repository 方法必须有租户作用域参数，从 `framework/tenant` 的入口取已经加好条件的 QueryBuilder。不用 AsyncLocalStorage（nestjs-cls 一类）或 ORM 扩展隐式加条件，它覆盖不到原生 SQL、联表里的其它表和没有请求上下文的定时任务。AsyncLocalStorage 只用来带请求编号和日志字段。
- 每个业务模块一份忽略租户的表清单，对应 Java 的 `@TenantIgnore` 实体，逐项写依据。临时忽略租户显式构造并写明原因。
- 数据范围只在 `system_users`、`system_dept` 两个 repository 里显式拼条件，规则同 Go 第 6 节。缺少登录用户上下文时拒绝请求，关闭数据范围用显式参数并写明原因。
- 业务 SQL 留在所属功能的 repository 里。`framework/db` 只放与业务表无关的方言辅助。

## 7. 事务与提交后的副作用

- 语义同 Go 第 7 节：最外层 service 开启事务，把 `EntityManager` 作为参数传给内层 service 和 repository，任一步失败整体回滚。Java 方法指定了隔离级别时沿用。
- 不用基于 AsyncLocalStorage 的 `@Transactional()` 一类装饰器。
- 漏写 `await` 的写入可能在提交之后才执行，出错也不会让事务回滚，靠第 5 节的 lint 规则拦住。
- 客户端断开不会取消处理函数，事务照常执行并提交，这一点与 Go、Python、.NET 不同。不要把断开当作回滚。Java 在客户端断开时的行为没有实测，不据此声称与 Java 一致。
- 确认提交成功后，最外层 service 直接清理相关缓存，再派发成功的操作日志和本次写入产生的推送。回滚或提交结果不确定时不派发。不建提交后队列和 outbox。
- 权限撤销和令牌失效以数据库为准，查询失败时拒绝授权。日志和在线推送尽力交付，进程崩溃时可能丢失。

## 8. 认证、缓存与验证码

- 令牌用 `crypto.randomUUID()` 去掉连字符，是 32 位小写十六进制。表、Redis 键和租户语义按 Rust 第 9 节：按令牌值识别是全局的，刷新、登出只在令牌所属租户内进行，签发与撤销按同一顺序加行锁。不用 Passport 加 JWT，守卫直接查令牌。
- BCrypt 强度与 Java 一致。库在 bcryptjs、bcrypt、`@node-rs/bcrypt` 中选。选定的验收项是双向互认：能校验 Java 写入的 `$2a$` 哈希，Java 也能校验 Node.js 写入的哈希，两个方向都已实跑（第 2 节）。用异步 API，不阻塞事件循环。mock 登录只在开发配置里开启。
- Redis 键名、TTL 和租户后缀照 Java。一次性消费用 `GETDEL`。
- Redis 等待有上限（`framework/redis/redis.ts`）：关闭离线队列，断线期间命令立即失败；命令超时 1 秒并开启 `rejectInFlight`，已发出但收不到回复的命令也按时失败（该选项在 node-redis 6.4 标为实验性，升级时复核）；连接超时 2 秒。访问令牌缓存在事务提交后写入、删除，失败只记日志，签发、刷新、登出以数据库为准，Redis 故障时每条缓存命令最多多等 1 秒。守卫直接查库，不读这份缓存。验证码依赖 Redis 存取挑战，Redis 故障时验证码接口和开启验证码的登录直接失败。
- 验证码按家族做法：
  - 支持 `blockPuzzle`、`clickWord`、`pictureWord` 三种模式，默认 `blockPuzzle`，一次部署配置一种。键格式与 Java 一致。
  - 服务端逻辑在 `framework/captcha` 自实现：挑战生成、距离或坐标判定、过期、一二级票据的原子消费和登录时的二次校验。Java 基线与 AJ-Captcha 示例（含官方 Go 示例）只用来对照接口、图片格式和前端行为，`pictureWord` 按 Java 的 `PictureWordCaptchaServiceImpl`。
  - 第三方依赖只用于通用的图像合成和字体渲染。先用 `@napi-rs/canvas` 做样板（能注册随包字体），sharp 备选，在目标部署镜像上装好并核对字形后再锁定。字体随包内嵌并附许可。出图耗时实测后决定是否放到 `worker_threads`。
  - 验收覆盖三种模式的获取、校验、登录二次校验，以及失败、过期和重复提交，连接真实 Redis，并与 Vue3 的三种组件联调。

## 9. 调度、推送、文件与日志

- **进程内事件**：邮件发送使用 Node.js 原生 `EventEmitter`。单例 `MailService` 初始化时订阅 `mailSend`，模板开启且 INIT 日志写入成功（单条自动提交）后才发布。监听器用 `runBackground` 登记独立任务并异步投递，对应 Java `MailProducer` 和 `MailSendConsumer`。异常日志只记编号和类型，不打印事件或异常正文。HTTP 排空后沿用邮件的停机等待和取消机制。事件不持久化、不跨进程。

- **调度**：任务生命周期、本地模式、执行约束（含手动触发）与集群模式按 Go 第 9 节「调度」「两种模式共用的执行约束」「集群模式」三条。处理器里的同步重计算会卡住事件循环上的时钟和续租，这类处理器放到 `worker_threads`。不用 `@nestjs/schedule` 的代码内定义任务，也不用 BullMQ。默认本地模式只在一个进程里调度。设置 `YUDAO_JOB_CLUSTER_ENABLE=true` 后以 Redis 认领，见 `framework/job/cluster.ts`。每秒同步任务，未变更的计时器保留。认领时按 Redis 时间判断：尚早的等到点再认领（最多 5 秒、不占锁），迟到超过 5 秒的跳过。认领后按库里的最新定义执行。创建、修改在写库事务里先锁 `infra_config` 编号最小的一行再查重（表里至少要有一行，已删除的也算），不同实例不会建出同名任务。续租失败或失锁都中止执行信号并停止重试。
  - Cron（`framework/job/cron.ts`、`cron-next.ts`）：croner 用 Go 同一份 Quartz 样本试过，9740 条只有 6783 条一致（2894 条合法性判断不同、63 条下一次触发不同，记录在 `output/family-six-system-infra.PUzvG2/nodejs/job/croner-summary.json`），没有采用；改为逐行移植 Quartz 2.5.2 `CronExpression` 的解析与 `getTimeAfter`（同 Go `framework/job`，许可见该目录 `LICENSE`、`NOTICE`）。`calendar.ts` 用纯算术模拟 lenient `GregorianCalendar`：时区偏移取 `Intl.DateTimeFormat`（按时区与年份缓存、逐日采样后二分到秒），1600 年以前用 1600 年的偏移、2500 年以后按 400 年周期平移；墙上毫秒绝对值超过 2^52 时改用 BigInt 并按 int64 回绕，与 Java long 溢出一致（极端步长的年份上界样本依赖这一点）。`java-chars.ts` 是 JDK 17 `Character#toUpperCase`、`Character#digit` 的生成表（生成脚本在 `output/family-six-system-infra.PUzvG2/nodejs/job/gen-java-chars.mjs`）。`cron.spec.ts` 对照 Go 的 Java 实跑样本：`testdata/quartz_probe.tsv.gz` 9740 条（解析结果、错误文案、下一次触发，含 Africa/Casablanca 等时区）与 `year_bound_probe.tsv` 210 条全部一致；Node ICU 的时区数据（2026b）与 JDK 对照数据相同时成立，升级 Node 后重跑。
  - 调度器（`framework/job/scheduler.ts`）照 Go `framework/job.Scheduler`：每个调度中的任务一个计时器（超过 2^31-1 毫秒分段重排，计时器 `unref`），同一处理器同一时刻只执行一次，到点时仍在执行则跳过、手动触发排队，删除取消排队、暂停不取消；执行日志的创建与记结果各自限时 10 秒（超时只放弃等待，不取消已发出的语句）。处理器签名 `execute(param, signal)`，停止时到期中止 `signal`。
  - 生命周期：`onModuleInit` 登记处理器（infra 三个清理任务、system 的 `tokenCleanJob` 与 `demoJob`），`onApplicationBootstrap` 读库调度（跳过处理器未登记的开启任务），`beforeApplicationShutdown` 先 standby（不再触发、不开始新的尝试），`onApplicationShutdown` 至多等 10 秒、到期中止处理器后再等 3 秒。
  - 任务改动（`infra/job/job.service.ts`）照 Go：一把进程内的 Promise 链锁串行查重、写库与替换调度。创建、修改在同一事务中先写库，再以写入后的时刻按 Quartz 计算首次触发。没有下次触发则回滚。MySQL 明确报告语句失败（数字 `errno`、字符串 `sqlState`、非 fatal）或 PostgreSQL 返回 ERROR（五位 SQLSTATE）时保持当前调度，连接中断等提交结果不明的错误重读涉及的任务再对齐。创建时写库结果不确定（如提交成功但回执丢失）按 `insertRow` 在发出 INSERT 之前确定的主键重读（`InsertKey`：PostgreSQL 为取到的序列值，MySQL 为请求里的显式 id，都没有时按写入的列重读），不按请求里的 id：修订前在 PostgreSQL 上按请求的 id 重读，实际写入的行（序列值）重读为 0 条、不调度，请求的 id 若已被别的任务占用还会读回并重排那一行（独立验收 `/Users/yunai/Java/yudao-all-in-vben/project_duibiao/server-family/test/nodejs/71bfcf6-PG任务创建提交回执专项.md`：显式 880001、实际 12928 已写入，重读 0、首次登记 0）。`test/integration/job-create-receipt.it.ts` 用真实 `JobService`、`insertRow` 与受控的写库替身覆盖：正常创建；显式 id 已提交但回执缺失（只按实际主键重读 1 行、调度一次、不重复写入）；插入后真正回滚（重读为空、不调度）；不带 id 回执缺失（按列重读）；请求的 id 已被别的任务占用（PostgreSQL 写到新主键并按它恢复、不读回不调度那一行，MySQL 主键冲突是确定未写入、不重读）。两种库的完整集成各实跑一轮（2026-12-15）。客户端断开不取消请求（第 7 节），写库照常提交、调度随之更新。
  - `demoJob` 的结果按 `ConcurrentHashMap` 放入后的遍历顺序输出，复用 `framework/common/util/properties/properties.ts` 的 `ChmTable`（`new ConcurrentHashMap<>()` 的默认容量与 `Long#hashCode`）。
- **推送**（`framework/websocket`、`framework/sse`，对应 Java 的 `framework.websocket`、`framework.sse`；装配在 `infra/websocket/websocket.module.ts`、`infra/sse/sse.module.ts`；发送入口 `infra/api/websocket-sender.api.ts`、`sse-sender.api.ts`；两者共用的连接用户与凭据复核在 `framework/security/connection-user.ts`）：会话留在进程内，`framework/mq` 负责跨实例传输。`YUDAO_WEBSOCKET_SENDER_TYPE`、`YUDAO_SSE_SENDER_TYPE` 分别配置为 `local`（默认）、`redis`、`rabbitmq`、`kafka` 或 `rocketmq`。发布实例只通过订阅投递一次。Redis 复用 `YUDAO_REDIS_URL`，频道为 `RedisWebSocketMessage` 和 `RedisSseMessage`。其它发送器分别使用 `YUDAO_RABBITMQ_URL`、`YUDAO_KAFKA_BOOTSTRAP_SERVERS`、`YUDAO_ROCKETMQ_NAME_SERVER`，按协议用 `YUDAO_WEBSOCKET_SENDER_` 或 `YUDAO_SSE_SENDER_` 加 `TOPIC`、`CONSUMER_GROUP`、`EXCHANGE`、`QUEUE` 覆盖名称，默认前缀为 `yudao-server-websocket`、`yudao-server-sse`。RocketMQ 预建主题。RabbitMQ 用 amqplib 每实例独立队列；Kafka 用 KafkaJS 每实例独立消费组；RocketMQ 用 ali-ons 广播，消费位置保存在内存中。RabbitMQ、Kafka 发布最多等 5 秒（`framework/mq/within.ts`）：RabbitMQ 超时向调用方报错，Kafka 只记日志（同 Java）。超时不代表服务器没有收到，不自动重发。RabbitMQ 断线由 amqplib 原生恢复；只有通道关闭、或队列被删除时主动断开连接，让它重新声明交换机与队列。Kafka 主题已存在时不发创建请求，账号可以没有创建权限。总线在 `onApplicationShutdown` 关闭，停机期间仍在处理的请求照常发布。
  - WebSocket 路径 `/infra/ws`，用 `ws` 实现原生协议和 `{type, content}` JSON 消息，不用 socket.io。`http.Server#shouldUpgradeCallback` 只把路径恰为 `/infra/ws` 的升级请求交给 `upgrade` 事件，事件里为它建普通响应对象、交给 Express 走完同一条中间件链（CORS、认证，令牌取 `Authorization` 头或 `token` 参数），由 `WebSocketHub.middleware()` 按 Java 握手拦截器与 Spring 6.2.19 `AbstractHandshakeHandler` 的顺序判定，失败时用该响应对象写出，成功时交给 `ws` 升级。
  - SSE 照 Java `yudao.sse.enable`（`YUDAO_SSE_ENABLE`，默认 false）：开启时登记 `/infra/sse/connect`、`/infra/sse/close`，直接写响应流（不用 `@Sse()`）；关闭时这两条路由不登记（404），`get-config` 与 `send-demo` 照常登记。心跳、僵尸连接、`retry`、close 事件照 Java `SseHeartbeatScheduler`、`SseEmitterSessionManager`。
  - 发送一律带租户（`WebSocketSenderApi`、`SseSenderApi`，忽略租户的上下文调用按系统异常），按租户过滤、登出或禁用后断开、慢连接有界，照 Rust 第 9 节；与 Java 的差异见第 13 节「WebSocket 与 SSE」。公告推送按 Java 的 `transport` 参数选择，两套连接分别验收。
- **文件**（`infra/file`）：`FileClient` 接口，`storage` 取值和带 `@class` 的配置 JSON 照 Java（`file/client/client-config.ts`，字段转换照 hutool `JSONUtil.toBean`）。支持 DB、LOCAL、S3（AWS SDK）、FTP（`ftp-connection.ts` 实现 PASV/EPSV、PORT/EPRT）与 SFTP（ssh2）。生产按 Java `FileServiceImpl#createFile` 先写对象再登记，登记失败不补偿。同日同名可能覆盖已有对象，多条 `infra_file` 可指向同一路径。下方备份、恢复实验只在独立候选样板内运行。
  - 上传：原定 Multer，没有采用。busboy（Multer 的底层）只给出它自己解析的文件名，`filename*`、RFC 2047 编码字、参数名大小写、`filename =` 这些写法无法照 Spring `ContentDisposition#parse` 处理。改为同 Go `framework/web/multipart.go` 的自写解析（`framework/web/binding/multipart.ts`、`content-disposition.ts`，不引入依赖）：请求体已由 `rawBodyMiddleware` 读入内存（上限 32 MiB），按 Tomcat 默认的上限解析（单个部件 16 MiB、最多 50 个部件、部件头 512 字节、普通字段合计 2 MiB），分界符规则照 Go `mime/multipart`；超限 400「上传文件过大，请调整后重试」，其它格式错误按系统异常，判定时机照 `DispatcherServlet#checkMultipart`（401、租户守卫之后，查找处理器之前）。文件名与部件分类对照 Go 的 Java 实跑样本（`framework/web/binding/testdata/*`：`form_data_part_cases.json` 41 条、`spring_disposition_valid_cases.json` 69 条、`spring_filename_probe.jsonl` 54 条）。**是否认可这一替代方案待用户确认**（第 12 节）。
  - 类型识别：`infra/file/filetype` 是 Go `filetype` 包（Tika 3.3.1 `tika-mimetypes.xml` 的魔数、根元素、文件名模式）的 TypeScript 移植，资源在 `resources/tika/`；对照 Go 的 Java 实跑样本（`detect_cases.tsv` 2210 条、`magic_samples.tsv.gz` 4235 条、`name_cases.tsv` 444 条、`ext_cases.tsv` 112 条、`xml_root_cases.tsv` 100 条）与内部模型转储的 SHA-256 全部一致。上传校验与下载响应头对照 `infra/file/testdata/upload_probe.tsv.gz`（377 份语料各配 59 个文件名，22243 条），路径、URL 与配置转换对照 `java_probe.jsonl` 452 条（`file.spec.ts`）。
  - 下载 `/admin-api/infra/file/{configId}/get/**` 登记为 Express 的 `:configId/get/*path` 与 `:configId/get{/}`；路径取原始 URI 第一个 `/get/` 之后的部分，照 `HttpUtils#decodeUrlPath` 解码。测试上传的图片 `resources/file/erweima.jpg` 取自 Java（MIT，许可见同目录）。
- **Excel 与外置存储客户端**：主工程固定 exceljs 4.4.0、`@aws-sdk/client-s3` 和 `@aws-sdk/s3-request-presigner` 3.1185.0、ssh2 1.17.0。用户导入只读 XLSX，解压总量上限 256 MB。导出按请求缓存字典，默认空单元格不写，日期格式码为 `yyyy\-mm\-dd\ hh:mm:ss`。Java/POI 的带样式空单元格与日期格式码由 `poiExactCells` 开关控制。
  - ExcelJS 选型证据（独立样板，不进默认测试）：`test/excel-compat/`（独立 `package.json` 固定 exceljs 4.4.0；`JAVA_HOME=<JDK17> bash test/excel-compat/run.sh`）每次新建 `out/run-<时间>-<进程号>/`，classpath 只含本轮从 Java 基线 9be291b8 `yudao-server.jar` 取出的 Fesod 2.1.0、POI 5.5.1 等，jar 与共享样例的 SHA-256、jar 内 yudao 模块名记在 `inputs.txt`。来源：jar 须从 9be291b8 的干净归档以 JDK 17 构建（`JAVA_SERVER_JAR` 传入），`run.sh` 核对 yudao 模块都是基线 pom 的 `2026.11-SNAPSHOT`，不符即中止——`yudao-boot-mini-jdk17/yudao-server/target/` 下现有的是 2026.10-SNAPSHOT 旧构建，ad7464b 及以前的样板结论用的是它；2026-12-15 从干净归档重建（jar SHA-256 `9c70e894a9420cce4b00bb32c98a0e5898cda68e45282af61fdfe3285916af08`）重跑同一套普通样例，result.json 解析后与旧 jar 相同，16、17 位数值的 Java 结果也在重建的 jar 上确认。版本号只排除别的快照，与提交的绑定靠这条构建记录；样例、生成物与结果都在本轮目录，不读旧产物。Java 端调用真实的 `ExcelUtils.read` 与 `ExcelUtils.write(HttpServletResponse, ...)`（参数同 `UserController` 的导入模板与导出，模板的响应头与共享样例的真实下载相同），对照固定的用户导入样例（`project_duibiao/server-family/test/excel`）和 28 个边界样例。`samples.mjs` 不一致（共享样例、ExcelJS 自身回读）或未完成即中止；`compare.mjs` 有意外差异退出码 1、产物不完整退出码 2，另写不含耗时的 `result.json`，两次运行可直接比较。对照时 Long 一律是十进制文本（Java 输出用 `ToStringSerializer`，Node 用 `JSON.parse` 的 `context.source` 读，其它整数超出 ±(2^53-1) 报错）。结果：两份共享样例与预期 JSON 相同；ExcelJS 写的模板、导出、日期样例经 POI 逐格检查（类型、值、格式、字体、填充、对齐、边框、行高、列宽）与 Java 相同，前提是 Long 写文本、null 带样式才写出空单元格、日期序列值逐步照 POI 5.5.1 `DateUtil.getExcelDate`（1900 年以前为 -1，1899-12-31 为 0 天，结果不小于 60 再加 1，运算顺序相同才逐位相同；传 `Date` 时末位不同），日期列宽按 `LocalDateTime#toString`（秒为 0 时不带秒）。日期契约样例 213 个（1000-01-01、1899-12-30、1899-12-31、1900 年 1–3 月、1904、1970、2000-02-29、2038、9999-12-31 及 200 个 1900–2100 年的秒级时刻）；Fesod 把 `LocalDateTime` 直接交给 POI，序列值与时区无关；毫秒（库里 datetime 为秒精度）与 1904 日期系统（Fesod 只写 1900 系统）没有覆盖。读取规则要自己写：按表头文字、全部工作表、首尾只去不大于 U+0020 的字符（同 `String#trim`，全角空格、不换行空格保留）后判空行、字典只认文本标签；列序、多余列、重复表头、公式缓存值、内联字符串、隐藏工作表与 Java 相同。
  - 导入的部门编号（`Long`）按本仓库标识规范读成 `bigint`，不经 `number`。文本单元格同 Fesod `new BigDecimal(文本).longValue()`：接受正负号、前导零、全角等 Unicode 十进制数字（`framework/job/java-chars.ts`）、小数（截断）与指数，超出 Long 取低 64 位不报错（2^63 读成 -2^63），首尾全角空格不去而报错；数值单元格 Fesod 在读取阶段（`CellTagHandler#endElement`）对 `<v>` 原文 `new BigDecimal(原文).round(EXCEL_MATH_CONTEXT)`（15 位有效数字、HALF_UP，含公式的数值缓存值）再取 long，所以数值 9007199254740991 在 Java 也读成 9007199254740990，只有文本单元格保留精确值；布尔读成 1、0。ExcelJS 4.4.0 读取时在 `CellXform#parseClose` 里 `parseFloat`，公开 API 只给 double：从第 16 位有效数字起，double 的舍入或它的最短十进制表示就可能改动舍入位（数值 9123456789012345：Java 9123456789012350，按 double 9123456789012340；31234567890123446：Java 31234567890123400，按 double 31234567890123500，与位数是否超过 17 无关）。样板因此在 `parseFloat` 之前取下 `<v>` 原文（包装 4.4.0 内部的 `CellXform#parseClose` 与 `Cell#model`，版本不是 4.4.0 或数值单元格取不到原文时报错，不退回 double），Long 列按原文舍入。普通工作簿 c21（文本 29 个：±(2^53-1)、±2^53 及相邻值、Long 上下限与各种写法）、c22（超出 Long 8 个）、c23（数值 11 个）、c24（超出 double 精度的 `<v>` 原文 2 个）、c27（18 位原文 1 个）、c28（16、17 位原文 10 个：上面两个值与负值、`E+`、小数与指数写法、公式缓存值、进位后超出 Long）与 Java 逐值相同，评审给的两份 16、17 位工作簿也与其 Java 结果相同；`compare.mjs` 逐值判定部门编号，登记的已知差异必须仍成立，否则同样算意外。转换失败时两边的行、列下标相同（c06、c25、c26），其它失败的类别（损坏、解压限额）相同。没有覆盖：`<v>` 不是 BigDecimal 语法（前后空白、INF 等，Java 整体读取失败，样板只在 Long 列解析原文）；数值单元格读进文本列（如 16 位数字写成数值的手机号）仍按 double 转文本，没有与 Java 对照；`t="d"` 等其它单元格类型。导出编号（`id` 写文本，9007199254740993）另有验收，与导入分开。
  - 登录日志导出（四路共用固定样例 `project_duibiao/server-family/test/excel/` 的 `login-log.xlsx`、`login-log.headers.json`、`login-log.cells.json`，Java 来源 9be291b8 `LoginLogController#exportLoginLog` 与 `LoginLogRespVO`）：同一套 `test/excel-compat/run.sh` 里 Java 端用真实 `ExcelUtils.write` 写 `LoginLogRespVO` 的同一行，ExcelJS 候选按 `exceljs-user.mjs` 的 `LOGIN_LOG_FIELDS` 写出，经 POI 5.5.1 逐格检查后与共享样例对照。2026-12-15 实跑（`out/run-20261215-102958-31687`，`result.json` 的 `ok` 为 true）五项都相同：共享样例 inspect 与 `login-log.cells.json`、本轮 Java 与共享样例、ExcelJS 与共享样例、Java 与 ExcelJS 的下载头与 `login-log.headers.json`。工作表「数据列表」，七列依次为日志主键、日志类型、用户账号、登录结果、登录 IP、浏览器 UA、登录时间（列宽 18、14、14、26、11、19、21）；日志主键 9007199254740993 写文本单元格（Java `ToStringSerializer` 的十进制文本，不经 `number`）；日志类型、登录结果写字典标签（`system_login_type` 100 →「账号登录」，`system_login_result` 10 →「账号或密码不正确」），文本单元格；登录时间是数值单元格 45351.52425925926、格式 `yyyy-MM-dd HH:mm:ss`（2024-02-29 12:34:56）；下载头 `Content-Disposition: attachment;filename=%E7%99%BB%E5%BD%95%E6%97%A5%E5%BF%97.xls`（「登录日志.xls」按 `URLEncoder` 编码）、`Content-Type: application/vnd.ms-excel;charset=UTF-8`。只算写出层通过：Node 没有登录日志导出接口（导出 Excel 不在首版），没有经 HTTP、分页查询与真实字典表跑过；ExcelJS 仍待选型认可。
  - `.xls` 文件名：Vue 管理端（09932226 `UserImportForm.vue`）上传接受 `.xlsx, .xls`，下载模板固定存成「用户导入模版.xls」，内容是 Java 写的 OOXML（Fesod 默认 XLSX，`Content-Type: application/vnd.ms-excel`）。Fesod 与 ExcelJS 都按内容识别格式：Java 模板、ExcelJS 模板改名为 `.xls` 后两边都读出原两行。真正的 BIFF（用户在 Excel 另存为 97-2003，样例 c20，OLE2 文件头）Java 读、ExcelJS 不读。可行做法（未选，按选型确认流程）：正式接入时按 OLE2 文件头明确拒绝并提示另存为 xlsx（与 Java 的差异，需记录）；另加只读 BIFF 的库（需另行选型并核许可、发布渠道与维护）；服务端转换（如 LibreOffice，部署依赖重）。
  - 损坏、解压上限与维护：第二张表 XML 结束标签不匹配时 ExcelJS（saxes）同样整体失败。ExcelJS 本身没有解压上限：不加检查时压缩比炸弹照常读出，300 MB 条目全部解压后才报错（峰值 537 MB）；解析前加 Rust 同款流式计数检查（总量 256 MB、超过 100 KB 后压缩比 100）并照 POI 加条目数 1000，峰值约 110–150 MB。差异：Java 还读 Excel 97-2003（Rust calamine 也读）和 CSV（Fesod 把非 OLE2、非 zip 的内容按 CSV 读，Rust 不读），ExcelJS 都不支持；256 MB 总量是 POI 没有的额外上限。维护：4.4.0 发布于 2023-10-19，之后只有 prerelease；npmjs 审计 6 条（unzipper Zip Slip 高危，bl、uuid、glob 中危，fast-csv 低危），都在流式读写、CSV 与 uuid v3/v5/v6 上，`xlsx.load`、`writeBuffer` 不经过。
  - 外置存储候选实测（2026-12-15，独立样板，不进默认测试）：`test/storage-candidates/`（独立 `package.json` 固定 `@aws-sdk/client-s3`、`@aws-sdk/s3-request-presigner` 3.1185.0，minio 8.0.7，basic-ftp 6.2.6，ssh2-sftp-client 13.0.1（ssh2 1.17.0，原生加速不编译，纯 JS）；在本目录 `pnpm install` 后 `bash test/storage-candidates/run.sh`）每次新建本轮专用的 MinIO `RELEASE.2024-05-28T17-19-04Z`、`atmoz/sftp`、`delfer/alpine-ftp-server` 容器（同 `e2e/go/run.sh --file-storage`，只绑 127.0.0.1 随机端口、凭据随机、结束时按名称与标签删除），输出 `out/run-<时间>-<进程号>/`（`inputs.txt` 记镜像 ID 与库版本，`probe.log`、`result.json`）。定稿脚本连跑两轮（`run-20261215-075135-59007`、`run-20261215-075338-76000`），每轮 69 项 CHECK 都通过，退出码 0。每个候选包成同样的存储器，都通过的检查：5 MiB 随机内容与「中文、空格、`#?&%+`」对象名上传后读回一致，并独立核对（FTP、SFTP 经 `docker exec sha256sum` 看容器文件，S3 用匿名预签名地址）；同名覆盖；删除后独立核对不在，再删不报错；先写对象再登记、登记失败的补偿（下面「新建与覆盖」）。不存在时的原始错误：S3 为 `NoSuchKey`（404，Java 不捕获，按系统异常），FTP 目录或文件不存在都是 550（Java `getStream` 返回 null → 404），SFTP 为 code 2（Java 抛 `JschRuntimeException`，系统异常；删除不存在同样报错，`delete(path, true)` 才不报，补偿与幂等删除要用它）。各自的边界：
    - S3 两个候选：MinIO 上的私有桶直链匿名 403、预签名 GET（可带 `response-content-disposition`）与预签名 PUT 匿名可用，SVG 写 `Content-Disposition: attachment`，公开桶直链匿名可读，虚拟主机风格（`MINIO_DOMAIN=localhost`）可用，错误密钥 `SignatureDoesNotMatch`、桶不存在 `NoSuchBucket`，同一客户端并发 8 个上传正确，上传请求带 `Content-Length`、无分块编码。`@aws-sdk` 默认（`requestChecksumCalculation` 为 WHEN_SUPPORTED）给上传加 `x-amz-checksum-crc32`，并给预签名 PUT 地址加 `x-amz-checksum-crc32` 参数；本 MinIO 接受，其它 S3 兼容服务未验证。Java 关闭了分块编码，正式实现设 `WHEN_REQUIRED`（实测不加这些头和参数）。超时：本机静默服务器上两者默认都没有超时（15 秒未返回）。`@aws-sdk` 只设 `requestTimeout` 时仅打印 WARN，加 `throwOnRequestTimeout: true` 才在 10 秒报 `TimeoutError`。minio 的 `setRequestOptions` 丢弃 `timeout`（只取 agent、TLS 属性），请求不接受 AbortSignal，只能传自定义 `transport` 在请求上 `setTimeout` 后销毁（实测 10 秒报错，只管套接字空闲）。minio 的 `endPoint`、`port`、`useSSL` 分开，Java 的 endpoint（带或不带协议，不带按 https）要自行拆分；`@aws-sdk` 直接收 URL，`S3Presigner` 与 Java 同为 AWS SDK。推荐 `@aws-sdk/client-s3` + `s3-request-presigner`（本目录装出 80 个包，其中 `@aws-sdk`、`@smithy`、`@aws-crypto` 共 24 个；minio 自带 lodash、xml2js、async、stream-json 等二十来个依赖，并不更轻）。
    - FTP（basic-ftp，唯一候选）：绝对与相对基础路径（相对按登录目录 `/ftp/ftpuser`）都通过；服务器 FEAT 含 UTF8，中文文件名在服务器上是 UTF-8 字节。只支持被动模式，Java `mode=Active` 照做不了，只能按系统异常（同 Go）。同一个 `Client` 不能并发：两个操作同时发起时两个都失败（客户端被关闭）。实现要每次操作一个连接或按连接排队。每操作一个连接时并发 4 个上传通过；并发 8 个时四轮里有三轮出现部分失败（记了数的两轮各 6/8 成功，`Server sent FIN packet unexpectedly`）。替身只开了 5 个被动端口，原因未确认，正式实现应限制并发连接数。`new Client(timeout)` 一个值同时管连接与读写（静默服务器 10 秒报 `Timeout (control socket)`），Java 是连接 3 秒、读写 10 秒分开。错误密码为 530（vsftpd 失败延迟约 3 秒）。
    - SFTP（ssh2-sftp-client）：一个连接上并发 8 个上传正确，断开后重连可读写，`readyTimeout: 3000` 在静默服务器上 3 秒报握手超时，错误密码 `All configured authentication methods failed`。不传 `hostVerifier` 时接受任意主机密钥，与 Java hutool `Sftp`（StrictHostKeyChecking=no）相同；Java 额外启用的 ssh-dss 未测。`atmoz/sftp` 镜像只有 amd64，在本机 arm64 上经模拟运行。
    - 新建与覆盖（2026-12-15 修订，独立验收 `/Users/yunai/Java/yudao-all-in-vben/project_duibiao/server-family/test/nodejs/c4fe807-外置存储正常文件与登记失败独立验收.md`、评审 `/Users/yunai/Java/yudao-all-in-vben/project_duibiao/server-family/review/nodejs/c4fe807-外置存储候选补偿与生产边界复核.md`）：修订前样板的 `uploadThenRegister` 登记失败时无条件删除，同名已有对象被新内容覆盖后再删掉，新旧内容都读不到。现在先 `stat` 探测：S3 先 HeadBucket 确认桶可访问再 HeadObject（只有 404 算不存在；minio 用 `bucketExists` 与 `statObject` 的 `NotFound`）；FTP 从基础目录起逐级 `cd`、`LIST`，只有在可进入的目录里列不到下一段才算不存在（550 不区分目录不存在、无权限与不是文件，不靠它）；SFTP 逐级 `stat` 确认是目录，只有在确认存在的目录下报 NO_SUCH_FILE（2）才算不存在。探测出错（错误凭据、连接已断开、桶或父目录不可访问）直接抛出，不写入、不登记。写入前不存在为新建：写入或登记失败时删除本次对象。已存在为覆盖：先在同一目录复制一份隐藏备份（S3 服务端 CopyObject，FTP、SFTP 经客户端读回再写），再写新内容并登记；写入或登记失败时用备份恢复旧内容再删备份，原登记不碰；恢复失败时保留备份并挂在错误上，不删除。独立核对改为先确认父目录存在且可进入再区分「是普通文件」「不存在」，docker 命令失败、父目录不可访问都报错而不当作不存在。每个候选（FTP 绝对、相对两种基础路径）都通过：新建登记失败后对象不在、抛出登记的错误、没有登记；新建登记成功保留并登记一次；已登记的同名对象覆盖后登记失败，恢复为旧内容（独立核对与客户端读回）、原登记不变、备份已删除；覆盖登记成功为新内容、追加一条登记、备份已删除；错误凭据（S3 403、minio AccessDenied、FTP 530）与已断开的 SFTP 连接探测失败，不写入。受控小文件（几十字节），两轮新容器（`run-20261215-104033-10732`、`run-20261215-104650-55170`），每轮 84 项 CHECK 通过，退出码 0；`run.sh` 等 MinIO 健康检查加了 120 秒总期限。
    - 并发覆盖的实际限制（受控交错，只记录）：探测与写入、备份与恢复之间都没有远端原子条件，样板只在没有他方同时写同一路径时成立。实测四个候选都是：探测为不存在之后他方写入同名对象，本次登记失败的清理把他方的对象删掉（结束时对象不存在）；覆盖的登记期间他方再次覆盖，本次登记失败的恢复把他方内容盖回旧内容。远端条件写只有 S3 有：本机 MinIO 2024-05-28 对已有对象的 `PutObject` 带 `If-None-Match: *` 实测返回 412 PreconditionFailed、旧内容保留（公开资料称社区版到 2024-09 才可靠，CopyObject 的条件头在社区版被忽略，均未实测），可用于新建，但覆盖的恢复要 `If-Match` 上次的 ETag，CopyObject 恢复没有可靠的条件；FTP、SFTP 协议没有比较后写入，只能靠写临时名再改名（SFTP `posix-rename`、FTP `RNFR/RNTO`，覆盖行为取决于服务器，未测）。前端预签名直传（`presign-put`）由浏览器直接写同一路径，服务端协调不到。
    - 若要接入样板补偿所需的数据库配合（未实现，不扩大现有接口契约）：按 `(config_id, path)` 跨实例串行探测、写入、登记与补偿，可用一张存储路径锁表的行锁或 MySQL `GET_LOCK`、PostgreSQL `pg_advisory_xact_lock`（Rust `PendingUploads` 只协调本进程，多实例不成立）；补偿与删除前在同一把锁下查 `infra_file` 是否还有别的未删除记录指向同一路径（原表只有主键索引，需要 `(config_id, path)` 索引才不全表扫描，根 `sql/` 不改，属于部署侧的变更）；登记失败的恢复与备份清理需要可重试的待处理记录（进程在恢复中途退出会留下隐藏备份或新内容），否则只能人工处理；同一天同名上传覆盖已登记对象是 Java 的现有行为（`PATH_SUFFIX_TIMESTAMP_ENABLE = false`），改成唯一路径会改变契约，需用户决定。
    - 该独立样板未覆盖：`FileClient` 接入、上传接口与 `infra_file` 真实登记（补偿用模拟的登记函数）、预签名域名还原（Java `presignDomain`）、真实云厂商与 HTTPS endpoint、FTP 主动模式与 FTPS、SFTP 密钥登录、补偿删除或恢复本身失败时的孤儿对象与备份、大文件经 FTP、SFTP 客户端备份的耗时、多进程或多实例共享对象的引用检查。
- **操作日志与 API 日志**：操作日志由 service 用普通函数生成，最外层在提交成功后入队，不用拦截器加装饰器（控制器层表达不了创建租户这类内层方法的日志）。API 访问日志用拦截器或中间件，不改写原请求体，敏感字段按 Java `ApiAccessLogFilter#SANITIZE_KEYS` 递归脱敏，应用日志只记路径，不带查询串。应用日志的 `err` 字段走 `framework/common/exception/error-serializer.ts` 的白名单（类型、消息、错误码、调用帧、最多三层 cause），不用 pino 默认序列化器：TypeORM 的 QueryFailedError 会带出 SQL、绑定值和驱动错误，数据库错误只留 `code`、`errno`、`sqlState`；SyntaxError（请求体 `JSON.parse` 失败的原始 cause，V8 消息带出错位置前后的原文）只留出错位置；其它消息里引号内的字面量替换成 `?`；堆栈先去掉消息原文再取调用帧。`e2e/nodejs/run.sh` 用随机探针检查畸形请求体不进入三个实例的日志。
- **地区与 IP**（`framework/ip`、`system/ip`）：数据文件用 Java 同版本的 `area.csv` 和 IPv4 v2 `ip2region.xdb`（`resources/ip/`，来源与许可见同目录 `NOTICE`），第一次使用时整份读入内存。没有用官方 javascript binding，按 Go 的做法移植 ip2region 2.7.0 Java 绑定 `Searcher` 的 `checkIP` 与二分查找（`Integer#parseInt` 复用 `framework/web/json/json-decode.ts` 的 `javaParseInteger`，Unicode 十进制数字同 JDK 17）；`ip.spec.ts` 对照 Go 的 Java 实跑样本（`testdata/cases.tsv` 196 条，`IPUtils#getAreaId` 的结果与异常类型）全部一致。部门子树每次查库。
- **代码生成**（P2，`infra/codegen`，照 Go `internal/infra/codegen`）：模板写成 TypeScript 函数（模板字符串拼接），没有用 velocity.js。
  - 表结构读取（`meta.ts`）照 MyBatis-Plus Generator 3.5.x 的 MySQL 查询与类型转换，PostgreSQL 经 `pg_catalog`（第 13 节）；主库（编号 0）用本服务的 TypeORM 连接，其它数据源按 JDBC 地址用 mysql2 或 pg 现开现关的连接（数据源配置的地址转换同第 13 节「数据源配置」）。导入默认值（`builder.ts`）照 `CodegenBuilder`，命名工具（`naming.ts`）照 hutool 与 MyBatis-Plus。
  - 菜单 SQL（`templates-sql.ts`，含各数据库分支）与 Vue3 Element Plus 的 `index.vue`、`{类名}Form.vue`、`api/.../index.ts`（`templates-vue3.ts`）照 Java Velocity 模板逐字移植，经 `prettyCode` 同 Java 收尾；`engine.spec.ts` 用 Go 的 56 组表定义（其中 40 组随机含特殊字符，`testdata/fixtures.json`）比对 Java 实跑输出的 SHA-256（`testdata/golden.json`，取自 Go），全部逐字节一致。Vue 输出与 Go 相同，Vue 类型检查沿用 Go 的实跑结论（Go `AGENTS.md`「测试」），Node 侧没有另跑。
  - 后端生成本仓库风格的 NestJS 代码（`templates-node.ts`）：`nodejs/src/{模块}/{业务}/{业务}.repository.ts`、`service.ts`、`dto.ts`、`controller.ts`、`module.ts`、`error-code.ts`，排在 SQL 与 Vue 之前，共 10 个文件。`generated-compile.spec.ts` 把每组生成物（另加一组怪异标识符）写进 `src/` 下的临时目录，跑 `tsc --noEmit` 与 `eslint --max-warnings 0` 后删除（约 15 秒）。
  - 时间列分开：`LocalDateTime`（`datetime`）是 `Date`，按服务端时区换算，响应毫秒时间戳；`LocalDate`（`DATE`）是 `LocalDate`，读写 `yyyy-MM-dd`、响应 `[年, 月, 日]`、请求体 `localDate`、范围查询 `query.dateRange`（第 4 节）。修订前 `DATE` 按服务端时区的 0 点转成 `Date`，上海与 UTC 的响应差 8 小时（独立验收 `/Users/yunai/Java/yudao-all-in-vben/project_duibiao/server-family/test/nodejs/f4f7f7a-原生DATE生成物双时区与Java对比.md`）。复验同该报告的做法：经真实 HTTP 导入表、取预览的六个文件构建，用生成的 Controller、Service、Repository 与实际的 `QueryBinder`、请求体绑定、`toWire` 访问真 MySQL，进程时区与服务时区各取上海、UTC（`output/family-six-system-infra.PUzvG2/nodejs/codegen-localdate/rerun.sh`）。查询条件照 Java `pageReqVO.vm` 的类型与注解：BETWEEN 是带 `@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")` 的 `LocalDate[]`（`query.dateRange`，接受 `yyyy-MM-dd` 与带空格的日期时间、取日期，拒绝 `T`），`=`、`!=`、`>`、`>=`、`<`、`<=` 是不带注解的 `LocalDate`（`query.localDate`，只认 `yyyy-MM-dd`，拒绝带空格与 `T` 的写法，修订前按文本原样比较，MySQL 会把 `2000-01-02 00:00:00` 当作当天命中），LIKE 的绑定同 `=`（见本条末尾「日期列的 LIKE」）；请求体（JSON DTO）是 `LocalDateDeserializer`，与查询相反地接受 `T`、拒绝带空格。Java 基线 MockMvc 实跑与探针在 `output/family-six-system-infra.PUzvG2/nodejs/codegen-date-query/`，生成控制器经真 MySQL 的实测（上海、UTC 两个进程时区与服务时区，EQ 与 BETWEEN 各种写法、创建与修改）见同目录 `real/rerun.sh`。非范围条件的 `LocalDateTime`（datetime 列，`=`、`!=`、`>`、`>=`、`<`、`<=`）同样照 pageReqVO.vm 生成不带注解的字段，`query.localDateTime` 只认 ISO（`T` 不区分大小写，秒与小数可省），带空格、只有日期、带偏移或时区、毫秒时间戳都报类型错误，值是本地时间文本，按服务时区的墙上时间比较（修订前按文本原样比较，带空格的写法能命中、`T…Z` 等不合法写法不报错）；Java 实跑见 `output/family-six-system-infra.PUzvG2/nodejs/codegen-datetime-query/`，同一套 `real/rerun.sh` 覆盖真 MySQL。`LocalTime`（`TIME`）的读写与查询仍按文本处理，没有对照 Java。
  - 日期列的 LIKE（2026-12-15 修订，Vue3 列配置的通用选项，不禁用）：固定 Java 9be291b8 的 `pageReqVO.vm` 只给 BETWEEN 生成数组，LIKE 与 `=` 一样是不带注解的标量 `LocalDate`、`LocalDateTime`（`columnTpl`）。所以生成的控制器同样用 `query.localDate`、`query.localDateTime` 绑定，格式与 400 文案同上。修订前 5513f39 在选类型之前就把 LIKE 定成 `query.string`：DATE 的 `T` 写法、`2000-01` 与 datetime 的带空格写法都能查（Java 为 400），datetime 的合法 `T` 写法却查不到行（独立验收 `/Users/yunai/Java/yudao-all-in-vben/project_duibiao/server-family/test/nodejs/5513f39-真实日期LIKE筛选与Java边界.md`）。
    - Java 侧的边界：生成的 Mapper `likeIfPresent` 只收 String，DATE、DATETIME 两种都编译不过（同一份验收的 javac 实测），没有 Java 的数据库结果可以对照。Java 只对照到真实生成的分页 VO 经 Spring MVC 的绑定与 400 文案。
    - 绑定成功之后的查询由 Node 自定（`framework/db/where.ts`）：列按方言显式格式化成文本再 `LIKE '%值%'`，值不经时区换算。
      - `localDateLikeIfPresent`：MySQL `DATE_FORMAT(列, '%Y-%m-%d')`，PostgreSQL `to_char(列, 'YYYY-MM-DD')`，效果等同按天相等。
      - `localDateTimeLikeIfPresent`：列格式化到微秒（MySQL `%Y-%m-%d %H:%i:%s.%f`，PostgreSQL `YYYY-MM-DD HH24:MI:SS.US`）；值的小数去掉末尾的 0、全为 0 时去掉（`localDateTimeLikeText`）。所以整秒命中该秒内的任意小数，`.2` 命中 `.25`，超出微秒的非零小数不命中。
      - 绑定后的值只含数字与 `-`、`:`、`.`、空格，没有通配符。
    - 实测：`test/integration/codegen-like.it.ts` 在 MySQL 8.4.13 与 PostgreSQL 17.12 上经真实 QueryBuilder 断言命中行。经真实 HTTP 导入表、取预览构建的生成控制器，在 MySQL 8.4.13 上跑了上海、UTC 两个进程时区与服务时区（`output/family-six-system-infra.PUzvG2/nodejs/codegen-like-query/rerun.sh`）。
    - 生成的 NestJS 代码在 PostgreSQL 主库上（2026-12-15 修订）：修订前 `templates-node.ts` 把列名写死成反引号，PostgreSQL 上合法与不带条件的分页都在投影或 COUNT 的 `to_char` 处 42601（独立验收 `/Users/yunai/Java/yudao-all-in-vben/project_duibiao/server-family/test/nodejs/a716915-日期LIKE真实生成控制器和方言专项.md`，6 次 500）。现在生成物的投影、WHERE、排序与更新、删除的主键条件都在运行时经 `framework/db/dialect.ts` 按连接的方言加引号（`selectColumnsAs`、`qualifiedColumn`、`quoteIdentifier`）；参数绑定、`LIMIT`/`OFFSET` 由 TypeORM 按驱动生成；主键写入经 `insertRow`（PostgreSQL 取 `<表名>_seq`，同 Java 生成 DO 的 `@KeySequence`，表要带这条序列）。范围：主键列名为 `id`（`insertRow` 在 PostgreSQL 上只写 `id`），字符串、DATE、DATETIME 列的 LIKE 与 `=`；其它列类型与条件在 PostgreSQL 上没有经生成物实跑。实跑（2026-12-15，`output/nodejs-r4/codegen-generated/rerun.sh <库>`，不入库）：两种库各起专用容器，经真实 HTTP 导入同一张表（`name` 字符串、`ship_date` DATE、`check_time` DATETIME）、取预览的 Node 文件写入 `src/` 并登记模块后构建、eslint，再起服务调用生成的接口，每库 36 次 HTTP：分页、DATE 与 DATETIME 的 LIKE 与 `=` 查询、六条 `@Schema` 400、创建（PostgreSQL 取序列）与必填、空串、非法日期的 400、修改、别的租户的行不可见、删除与批量删除，两库结果相同（`run-postgresql-20261215085526`、`run-mysql-20261215091038`，各 exit 0）。
    - 生成物的 400 文案：真实生成的 pageReqVO 每个字段带 `@Schema`，Spring 的类型转换错误把它写进目标类型。生成的控制器传 `PAGE_REQ_VO_ANNOTATIONS`（`query.localDate('x', PAGE_REQ_VO_ANNOTATIONS)`），文案为 `… to type [@io.swagger.v3.oas.annotations.media.Schema java.time.LocalDate] for value [...]`，与 Java 实际生成 VO 的六条 400 逐字相同（`date-query-probe.spec.ts`，取自独立验收的 `date固定Java生成VO.log`、`datetime固定Java生成VO.log`）；修订前 Node 省略注解。上面的 Java 探针 VO 不带注解，不传时文案不变。BETWEEN 范围传 `SCHEMA_THEN_DATE_TIME_FORMAT`，LocalDate 与 LocalDateTime 的下标错误按 Java 生成 VO 的字段声明顺序写出 `@Schema`、`@DateTimeFormat`。
  - 下载的 ZIP（`zip.ts`）照 hutool `ZipUtil`：按预览顺序、DEFLATED、无目录项、UTF-8 文件名，时间为服务时区的 DOS 时间；压缩字节与 Java 不同。

## 10. 测试

- 单测写成 `*.spec.ts`，跟源码放在一起。校验、数据范围计算、序列化、验证码判定这些纯逻辑不连数据库。
- 真库集成测试放在 `nodejs/` 里，连接专用的 MySQL 和 Redis，用单独的脚本运行。默认测试命令不跑它们，这时不报告它们通过。数据库不用内存替身，不指向开发库或生产库。Testcontainers 是备选。
- 覆盖要求同 Go 第 10 节：带租户的表至少一个两租户用例；数据范围覆盖五种取值；handler 测试断言 HTTP 状态、`code` 和 `msg`，至少包含一个单字段校验失败和一个无权限；事务测试覆盖提交后才派发、回滚时没有成功日志和推送。
- PostgreSQL 用例用单独的开关运行（E2E `--db postgresql`，集成 `--db postgresql`），汇报写明是否实跑。没有实跑记录不声明支持。改动 SQL、方言或 `framework/db` 时两种库的 E2E 与集成都要跑。
- PostgreSQL 主库的实跑记录（2026-12-15，起点 6762eee 之上的工作区构建；每轮新建专用 PostgreSQL 17.12（`postgres:17-alpine`）与 Redis 7.4 容器，只读挂载原样 `sql/postgresql/ruoyi-vue-pro.sql`，导入后只推进 `system_tenant_seq`）：HTTP E2E 每次运行收集 260 条：默认组合 `e2e/nodejs/run.sh --db postgresql` 250 条通过、10 条按开关跳过（SSE 开启组 9 条、WebSocket 凭据复核 1 条）；`--server-env YUDAO_SSE_ENABLE=true YUDAO_SSE_HEARTBEAT_INTERVAL=1s YUDAO_WEBSOCKET_CREDENTIAL_CHECK_INTERVAL=1s --pattern 'test_infra_[sw]*.py'` 补跑这 10 条，通过（只剩 SSE 关闭组的 2 条按开关跳过，默认组合已跑），两种组合合起来 260 条都至少通过一次；真库集成 `pnpm test:integration -- --db postgresql` 38 条通过、1 条只在 MySQL 上跑（mysql2 `destroy` 的驱动行为，PG 换成两条 `Client#end` 用例）。同一工作区的 MySQL 回归：E2E 默认组合同样收集 260 条、250 条通过、10 条按开关跳过（开启对应配置的补跑同上，合起来覆盖 260 条），集成 37 条通过、2 条只在 PostgreSQL 上跑。单测 797 条与数据库无关。没跑的：单连接池（`YUDAO_DATABASE_MAX_OPEN_CONNS=1`）组合两种库都没有跑；Vue3 浏览器验收只在 MySQL 上做过；只实跑过 PostgreSQL 17，其它版本与兼容 PostgreSQL 的库未验证；Java 在 PostgreSQL 上的行为只按源码对照，没有在 PostgreSQL 上起 Java 实跑。日志在 `output/family-six-system-infra.PUzvG2/nodejs/postgresql/`（不入库）。修订前（@0d0194a 至 6762eee）主库写 `postgres://` 时启动报「暂不支持的数据库协议」，数据源只认 `jdbc:mysql://`。
- 第二轮实跑（2026-12-15，加入部署脚本 `scripts/postgresql-after-import.sql`、`InsertKey`、`currentSchema` 转义与生成物方言之后的工作区构建；上一条写的「只推进 `system_tenant_seq`」是这之前的记录，此后导入后执行部署脚本，`system_tenant_seq` 与 `system_oauth2_access_token_seq` 都推进）：PostgreSQL 真库集成 15 个文件 57 条通过、1 条只在 MySQL 上跑；MySQL 真库集成 45 条通过、13 条只在 PostgreSQL 上跑（含新增的部署脚本、序列与 `currentSchema` 用例）。HTTP E2E 每次收集 260 条：PostgreSQL 默认组合 250 条通过、10 条按开关跳过，日志有 `序列校准 system_tenant_seq next=173 used=172`；MySQL 默认组合 3 条报错，都是负载 80～120 时客户端 15 秒读超时（`DeleteAuditTest.test_role_menu_user`、`test_tenant_and_package`、`DuplicateNameTest.test_package_name`），同一构建单独重跑 `--pattern test_system_compat.py` 25 条都通过，这一轮 MySQL 的 E2E 不算整轮通过。单测 802 条中 801 条通过，`captcha-engine.spec.ts` 在负载下超过 5 秒默认时限，单独重跑 10 条都通过。本轮没有补跑开启 SSE、WebSocket 凭据复核的组合。日志在 `output/nodejs-r4/`（不入库）。
- 第三轮实跑（2026-12-15，加入生成物属性名冲突报错、部署脚本行级安全检查与一次读完再推进之后的工作区构建）：PostgreSQL 真库集成 15 个文件 58 条通过、1 条只在 MySQL 上跑（部署脚本 8 条含行级安全与分段权限）；MySQL 真库集成 45 条通过、14 条只在 PostgreSQL 上跑。HTTP E2E 每次收集 261 条：PostgreSQL 默认组合 250 条通过、11 条跳过（SSE 开启组 9 条、WebSocket 凭据复核 1 条、临近整点时 `SmsCodeTest.test_daily_and_ip_hour_limits` 按时间保护跳过 1 条），日志有 `序列校准 system_tenant_seq next=173 used=172`；MySQL 默认组合 251 条通过、10 条按开关跳过，两库都是整轮通过。单测 803 条中 802 条通过，`file.spec.ts` 的 377×59 逐条比对在负载 75～190 时超过用例自带的 120 秒时限（单独重跑同样超时，命令行 `--testTimeout` 盖不过用例自带时限），把同一文件复制成临时用例、只把时限放到 900 秒后 11 条都通过（187 秒），临时文件已删，`file.spec.ts` 本轮未改。前两次 PostgreSQL E2E 一次被手动中止、一次服务 120 秒内没有就绪（负载），不计入结果。本轮没有补跑开启 SSE、WebSocket 凭据复核的组合。日志在 `output/nodejs-r5/`（不入库）。
- E2E 按根规范第 6 节：共用的 HTTP 黑盒用例、断言和夹具在仓库根 `e2e/`（用例在 `e2e/tests/`，夹具在 `e2e/support/`），`e2e/nodejs/` 只放构建、白名单环境启动、就绪检查和 Node.js 专属的用例或夹具，有需要时才建。每轮独立起库。服务要能监听 `127.0.0.1` 的随机端口，并在日志里输出实际地址。
- 汇报按四层分开写：单测、真库集成、HTTP E2E、Vue3 浏览器，每层写明实际连接的数据库和配置。

## 11. 验收命令

在 `nodejs/` 下运行，Node.js 与 pnpm 用 `.node-version` 指定的版本（本机为 nvm 的 v24.17.0）：

```bash
pnpm install --frozen-lockfile
pnpm lint              # ESLint，含 no-floating-promises、no-misused-promises 与第 3 节的依赖方向规则
pnpm typecheck         # tsc --noEmit（含 src、test）
pnpm test              # 单测 src/**/*.spec.ts，不连数据库
pnpm build             # tsc 输出到 dist/
pnpm test:integration  # 真库集成：scripts/integration.sh 新建专用 MySQL 8.4 与 Redis 容器，跑 test/integration/*.it.ts
bash scripts/mq.sh     # 推送总线故障恢复：新建专用 RabbitMQ 与 Kafka 容器，跑 test/mq/*.mq.ts
pnpm test:integration -- --db postgresql  # 同一批集成用例，专用 PostgreSQL 17（导入原样 sql/postgresql/ruoyi-vue-pro.sql）
pnpm test:integration -- --db sqlserver   # 专用 SQL Server 2019（只有 amd64 镜像，导入原样 sql/sqlserver/ruoyi-vue-pro.sql）
```

- 服务入口 `node dist/main.js`，只读环境变量，变量名与 Go、Rust 一致：`YUDAO_DATABASE_URL`（必填，`mysql://`、`mariadb://`、`postgres://`、`postgresql://` 或 `sqlserver://`；SQL Server 的参数见第 6 节；PostgreSQL 只接受 `sslmode` 参数：缺省与 disable 明文，require 加密不校验证书，verify-ca、verify-full 校验证书链与主机名（主库选定的语义，不是 Node 的能力限制；外置 JDBC 数据源的 verify-ca 照 pgjdbc 只校验证书链，第 13 节「数据源配置」，主库不因此放宽），其它参数或取值启动失败；没有 `sslrootcert`，自建 CA 经 `NODE_EXTRA_CA_CERTS` 信任）、`YUDAO_REDIS_URL`、`YUDAO_SERVER_ADDR`（默认 `127.0.0.1:48080`，端口 0 取随机端口，实际地址见 INFO 日志「开始监听」的 `addr`，这一行不受日志级别影响）、`YUDAO_DATABASE_MAX_OPEN_CONNS`（默认 20）、`YUDAO_TIME_ZONE`（默认 `Asia/Shanghai`）、`YUDAO_CAPTCHA_ENABLE`（默认 true，按 Spring 的布尔转换）、`YUDAO_CAPTCHA_TYPE`（`blockPuzzle` 默认、`clickWord`、`pictureWord`）、`YUDAO_CAPTCHA_WATER_MARK`（默认「芋道源码」）、`YUDAO_LOG_LEVEL`（debug/info/warn/error，不区分大小写）、`YUDAO_ACCESS_LOG_ENABLE`（`yudao.access-log.enable`，默认 true，按 Spring 的布尔转换；只控制 API 访问日志，错误日志没有开关）、`YUDAO_WEBSOCKET_ENABLE`（默认 true）、`YUDAO_WEBSOCKET_CREDENTIAL_CHECK_INTERVAL`（凭据复核间隔，默认 25s，Java 没有）、`YUDAO_SSE_ENABLE`（默认 false）、`YUDAO_SSE_HEARTBEAT_INTERVAL`（25s）、`YUDAO_SSE_EMITTER_TIMEOUT`（30m）、`YUDAO_SSE_RETRY_INTERVAL`（5s）、`YUDAO_SSE_SEND_TIMEOUT`（3s）、`YUDAO_SSE_MAX_SEND_FAILURES`（3）、`YUDAO_ENCRYPTOR_PASSWORD`（`mybatis-plus.encryptor.password`，默认同 Java，UTF-8 后须为 16、24、32 字节，启动时检查）、`YUDAO_SOCIAL_API_BASE_OVERRIDE`（只供测试，默认空：社交平台的服务端请求改发到 `http://127.0.0.1:端口`，不接受其它主机，启动时打一条 WARN，同 Go）。时长写毫秒整数或 Go 写法（`500ms`、`25s`、`1m30s`），范围 1 毫秒到 2147483647 毫秒。
- 小程序订阅消息读取 `YUDAO_WXA_APPID`、`YUDAO_WXA_SECRET`（默认空）与 `YUDAO_WXA_SUBSCRIBE_MINIPROGRAM_STATE`（默认 formal）。
- sslmode 实测（2026-12-15，`output/nodejs-r4/tls-probe/run.sh`，不入库）：本机 openssl 建测试 CA，签发 SAN 为 `IP:127.0.0.1, DNS:localhost` 的 good 与只有 `DNS:pg-other.test` 的 other，另有自签的 self，各起一个开 TLS 的 PostgreSQL 17 容器，用 `dist` 的 `createDataSource`（主库）与 `openJdbc`（外置 JDBC）以 127.0.0.1 与 localhost 连接，`pg_stat_ssl` 确认加密。信任 CA（`NODE_EXTRA_CA_CERTS`）时：good 三种模式两个入口都通过；other 主库 verify-ca、verify-full 都报 `ERR_TLS_CERT_ALTNAME_INVALID`，外置 JDBC verify-ca 通过、verify-full 同样报错；self 两个入口的 verify-ca、verify-full 都报 `DEPTH_ZERO_SELF_SIGNED_CERT`。不信任 CA 时 good 的 verify-ca、verify-full 两个入口都报 `UNABLE_TO_VERIFY_LEAF_SIGNATURE`。require 在各种证书下都通过且加密。没有覆盖：证书吊销、过期证书、客户端证书、IP 地址写成主机名以外的其它形式。
- HTTP E2E：仓库根运行 `e2e/nodejs/run.sh`（选项见 `--help`，`--db postgresql` 改用 PostgreSQL 17 并导入原样 `sql/postgresql/ruoyi-vue-pro.sql`）。它先 `pnpm build`，自建并清理专用数据库与 Redis 容器，用白名单环境起三个实例（三种验证码），再经 `e2e/run_tests.py` 跑 `e2e/tests` 的共用用例与 `e2e/nodejs` 的专属用例（根规范第 6 节）。
- 真库集成与 E2E 都会起 Docker 容器，按根规范错开重型套件，先跑集成再跑 E2E。

## 12. 首版范围与待定事项

- P0：登录、刷新、登出、权限信息与菜单（第一条纵切，直接对着共用 E2E 的租户查询和登录两组），验证码（先关闭验证码打通登录，再接引擎），用户与个人资料、角色、菜单、授权、部门、岗位、字典、租户与套餐（创建租户在一个事务里），五种数据范围，参数配置，文件（DB、LOCAL），登录日志，用户与角色共 7 处操作日志。
- P1：API 访问与错误日志、通知公告与推送、站内信、Redis 监控、定时任务与执行日志、`/infra/ws` 与 `/infra/sse/connect` 长连接、`/infra/sse/close`。
- P2：地区与 IP、数据源配置、代码生成、邮件与短信、社交登录与 OAuth2 管理。
- P0 之后接入的外置存储与 Excel 见第 9 节。WebSocket、SSE 发送器配置见第 9 节。
- Node.js、NestJS、BCrypt、验证码选型见第 2 节，真库集成入口见第 11 节。保留原先待确认的替代方案与工具：
  - croner 与 Java 样本对照未通过（第 9 节）。按 Go 已验收的做法改为移植 Quartz `CronExpression` 并已实现，**是否认可这一替代方案待用户确认**；不认可时 `framework/job` 的 Cron 部分需要重做。
  - Multer 取不到与 Spring 一致的原始文件名（第 9 节「文件」）。按 Go 的做法改为自写 multipart 解析并已实现，**是否认可这一替代方案待用户确认**；不认可时改回 Multer，`filename*`、编码字等写法的文件名会与 Java 不同。
  - 浏览器 E2E 工具。

## 13. 与 Java 的差异

登录纵切已实现的差异（与 Go、Rust 一致的已标出）：

- 不缓存租户校验结果、OAuth2 客户端、用户角色、角色与权限菜单，每次查库，变更提交后立即生效（Java 分别缓存 1 分钟到 1 小时）。影响所有需要登录或租户的接口。
- 刷新令牌、登出只作用于令牌所属租户（同 Rust 第 9 节、Go）：跨租户刷新返回 400「无效的刷新令牌」（Java 在构建用户信息处 NPE 成 500），跨租户登出什么都不做。签发与刷新时锁住用户行复核状态，用户已停用时刷新也返回「无效的刷新令牌」。
- 登录带 `socialType` 时，账号密码通过后绑定社交用户，可取用同一 code、state 的社交登录留下的接续记录（下面「社交登录」，同 Go）。
- 请求体里同名的 JSON 成员取最后一个，前一个的类型错误不报（`JSON.parse` 的行为）；Jackson 依次赋值，前一个类型不对时会报错。
- 同一字段有多条校验规则同时违规时，按装饰器里的书写顺序取第一条；Java 不保证顺序。
- 验证码二级票据用一次 `DEL` 的结果判断是否通过（Java AJ 先 `EXISTS` 再 `DEL`），并发重放只有一个请求通过。

System/Infra 管理端已实现的差异：

- 不缓存部门子树、字典、角色、菜单（Java Spring Cache），每次查库。
- 管理侧唯一性校验：租户名、套餐名同 Java `selectOne`，已有多条未删除的同名记录时按系统异常（原表没有名称唯一索引）；其余（部门、岗位、字典、菜单、角色、用户、参数键）暂同 Go 取主键最小的一行，Java `selectOne` 遇到多行时报错。
- 操作日志在事务提交后同步写入，失败只记日志；Java 在方法返回后异步写入，外层回滚时日志可能已写入（创建租户配额不足时这里不留角色、用户的成功日志）。
- 集合字段的 null 成员（新写入）：分配用户角色、删除菜单与用户的 `ids` 含 null 按系统异常整体回滚、不部分写入（与 Java 一致）；分配用户角色的 `roleIds` 整体为 null 按空集合撤回全部角色（Java `CollUtil.subtract` 的结果）；数据范围 `dataScopeDeptIds` 与套餐 `menuIds` 的 null 成员照 Java 写进 JSON 列，构造实际部门权限条件时遇到 null 按 Java 拆箱失败返回系统异常；租户 `websites` 含 null 按 Java 写成文本 `null`；创建用户 `postIds` 含 null 报岗位不存在（同 Java）。
- 历史数据的 null 成员（Java 已写入的 `[null]`、`[139,null]`）：角色 `data_scope_dept_ids`、套餐 `menu_ids` 照常读取，详情、分页、个人中心原样返回 null 成员（HashSet 顺序，null 在 0 号桶）；租户菜单范围只用有效编号（Java `contains` 匹配不到 null）。用含 null 的套餐创建租户或把租户换到该套餐时，授予租户管理员菜单按系统异常整体回滚（Java 插入 `menu_id` 为 NULL 的行违反 NOT NULL）；在这类租户里给角色分配菜单、请求的 `menuIds` 也含 null 时，null 成员通过租户菜单过滤后插入失败，同样按系统异常整体回滚，请求不含 null 时照常分配（同 Java）。
- 数据范围部门含历史 null 时是有意放宽：Node 只用有效编号拼条件，查询照常返回、范围只会更窄；Java `DeptDataPermissionRule` 用 `LongValue::new` 转换 null 时 NPE：用户没有 ALL 范围的角色、且查询带部门条件的表（用户、部门）时返回 500。放宽不扩大可见数据，又能让管理员用页面改掉这类角色，故不照搬 500。
- 创建部门、岗位、字典类型、字典数据、角色、菜单、用户、参数配置、租户、套餐时请求里的 id 照写（Java `BeanUtils.toBean` 后 insert；为 null 或 0 时自增），主键冲突按系统异常。PostgreSQL 上同 Java 的 `IdType.INPUT` + `@KeySequence`，请求里的 id 一律被序列值覆盖（第 6 节），E2E 的显式编号用例在 PostgreSQL 上断言这一点。
- 主键逻辑删除（部门、岗位、字典数据、参数配置、角色、菜单、用户、租户、套餐的单删与批删）同 MyBatis-Plus 3.5.18.1 `deleteById`/`deleteByIds` 填充 `updater`（当前用户）与 `update_time`；`update_time` 取应用时钟的服务端时区时间，不依赖列的 `ON UPDATE CURRENT_TIMESTAMP`（数据库时区可能不同）。关系表的按条件删除（角色菜单、用户角色、用户岗位）只改 `deleted`，同 Java `delete(Wrapper)`；字典类型删除保持 Java 的原生 UPDATE（`deleted`、`deleted_time`），不填充。OAuth2 令牌同 Java 的调用方式：访问令牌的删除（登出、刷新令牌已过期时删除它签发的访问令牌、禁用与删除用户）、已过期的刷新令牌按主键删除、禁用与删除用户按编号批删刷新令牌与授权码都填充；登出按令牌值删除刷新令牌是 `delete(Wrapper)`，不填充，`update_time` 由列的 `ON UPDATE` 按数据库时区更新。`updater` 只在请求带有效访问令牌（有登录用户）时写入，否则只更新 `update_time`（刷新令牌请求通常不带访问令牌）。
- 禁用、删除用户在 READ COMMITTED 事务里锁用户行后同事务吊销令牌，提交后清缓存；状态已是禁用的幂等请求也吊销（同 Go）。
- 角色菜单分配、改套餐菜单、创建租户与换套餐之间按 Go 的锁序串行（租户行、套餐行共享锁 / 排他锁，READ COMMITTED），Java 不加锁。删除套餐（单删、批删）在 READ COMMITTED 事务里先按编号升序对套餐行加排他锁，再计数引用的租户并删除，与创建租户、换套餐串行，不会留下引用已删除套餐的租户（Java 先计数后删除，存在并发窗口）；错误码与顺序不变：单删先「不存在」后「使用中」，批删不校验存在、按请求顺序报「使用中」。这些锁等待超时（`innodb_lock_wait_timeout`）或被 InnoDB 判为死锁时按系统异常返回、事务整体回滚，不自动重试，客户端可重试。
- `LocalDateTime` 请求字段（租户过期时间）同 Java `TimestampLocalDateTimeDeserializer`：hutool `StrUtil.isBlank`（含全角空格等）为缺值，之后按 `@NotNull` 报参数错误；支持毫秒时间戳、ISO_DATE_TIME（偏移以 ±18:00 为界，`±18:01` 按系统异常）与常见格式的子集（同 Go：`yyyy-MM-dd[ HH:mm[:ss]]`、`yyyy/MM/dd[ HH:mm:ss]`），hutool `DateUtil.parse` 支持的其余格式按系统异常；超出 JS Date 范围的时间戳也按系统异常。
- 代码生成物的 `LocalDate` 请求字段（第 4 节）与 Java 基线 `LocalDateDeserializer` 实跑 81 条逐条一致（`local-date-probe.spec.ts`），只有带符号的扩展年份不同：`+12000-01-02`、`-0001-01-01` Java 读成 LocalDate 后写库被 MySQL 拒绝（系统异常），Node 在绑定时按系统异常拒绝，结果同为系统异常、没有写入。范围查询的 `LocalDate[]` 实跑 12 条一致，年份同样只认四位。代码生成查询条件的对照（`date-query-probe.spec.ts`，不带 Accept-Language 的 EQ 36 行、BETWEEN 15 行、请求体 9 行）另有两处有意不同：不带注解的 `LocalDate`（非范围条件）Spring 先按随 Accept-Language 变化的 SHORT 风格解析（不带语言头时 `1/2/00`、zh-CN 时 `2000/1/2` 也能命中），Node 只实现与语言无关的 ISO 写法，这些按类型错误拒绝；`+12000-01-02`、`-0001-01-01` Spring 绑定成功（写库与查询时 MySQL 的结果未实跑），Node 按类型错误拒绝。非范围条件的 `LocalDateTime`（`testdata/datetime-query-java-probe.tsv`，不带语言头 45 行）同理：`1/2/00, 12:00 AM`（不带语言头与 en-US 的 SHORT 风格）和带符号年份 Spring 绑定成功，Node 报类型错误。
- 分页查询的 `LocalDateTime[]`（`createTime` 等）按 Spring 6.2.19 ServletRequestDataBinder 绑定整个数组，只用前两项过滤。已实跑的写法与 Spring 逐条一致：`src/framework/web/binding/testdata/time-range-spring-probe.tsv` 60 条，加 `time-range-spring-probe-extra.tsv` 33 条（阶段 8 独立验收补充，探针在 `output/family-six-system-infra.PUzvG2/nodejs/binder-probe-a1/`）与 `time-range-spring-probe-r9.tsv` 25 条（阶段 9 Review 补充，`!`、`_`、`[]` 组合，探针在 `…/nodejs/binder-probe-r9/`，同时比对 pageNo、readStatus），由 `time-range-probe.spec.ts` 逐条比对；没有实跑过的写法按下列规则推断：
  - 参数按名字排序依次赋值：先 `name`（单个值按 `,` 拆开、各段 `String#trim`；多个值逐个转换、不去空白），再逐个 `name[下标]`（同一下标多个值取第一个，不去空白，按需加长数组）；没有 `name` 时，下面前缀规则选出的值作为 `name` 追加在最后、在下标写法之后整体赋值（`_name=1&name[0]=…` 得到空数组）。
  - 任一项不合法为参数错误。回显同 Spring：逗号写法为整个原值、重复参数为第一个值（目标元素类型不带注解），下标写法为该项（属性名带下标且去掉下标两侧的引号，目标类型带注解）。多个属性出错取参数名最小的，追加在最后的排在最后：先 `!name` 批次，后 `name[]` 批次，批次内按名字。
  - 下标取到配对的 `]` 为止，之后的字符忽略（`name[0]x`、`name[0]]`、`name[0]].x` 等同 `name[0]`）；整个参数名里有下标外的 `.`（同 `getFirstNestedPropertySeparatorIndex`，遇 `[` 或 `]` 都翻转是否在下标内）或第一个下标之后又一个下标（`name[0].x`、`name[0][1]`）是嵌套路径，抛 NullValueInNestedPathException。
  - 下标按 `Integer#parseInt`（可带符号、前导零、Unicode 十进制数字，`'1'` 去引号；空白、`0x`、`1e0`、`1.0` 不合法）；不是 int 时 NumberFormatException，值转换成功后下标为负或 ≥ 256（autoGrowCollectionLimit）时 `Array.set` 越界抛 InvalidPropertyException。这三种异常都不是绑定错误，按系统异常处理。
  - 时间文本：`yyyy-MM-dd HH:mm:ss`，不合法时回退 ISO（`T` 不区分大小写，`HH:mm[:ss[.f]]`，小数点后可以没有数字），年份 0000～9999。**有意不同**：Spring 绑定成功的带符号扩展年份（`+12024-01-01T00:00:00`，A1 探针）与负数年份（`-0001-01-01T00:00:00`、`-0001-01-01 00:00:00`，R9 探针），Node 按参数错误处理。Java 随后把该值交给 MySQL 比较 datetime 列，超出列的取值范围；Java 服务加 MySQL 的端到端响应没有实跑，取舍依据只是「超出 datetime 范围的条件不应进入 SQL」。
- 查询对象的全部字段（`QueryBinder`：字符串、整数、布尔、时间数组、分页）同 Spring 6.2.19 `WebDataBinder#doBind` 的前缀约定：依次 checkFieldDefaults、checkFieldMarkers、adaptEmptyArrayIndices，每一步只在还没有精确名字 `name` 时追加，前一步追加后后面的写法被丢弃。下列组合在 R9 探针实跑：
  - 优先级 `name` > `!name` > `_name` > `name[]`：`!name=a&name[]=b` 取 a；`_readStatus=&readStatus[]=true` 为 false；`_pageNo=1&pageNo[]=5` 为 null。
  - `_name` 时字段设为空值：布尔为 false，数组为空数组，其余为 null。例如 `my-page?_readStatus=` 只查未读。
  - 布尔字段先经 ConversionService（多个值取第一个，去首尾空白，true/on/yes/1 与 false/off/no/0），失败时回退 CustomBooleanEditor：参数错误文案为「…required type 'java.lang.Boolean' for property 'x'; Invalid boolean value [原值]」，原值不去空白、多个值逗号连接（源类型 `java.lang.String[]`）。
  - 带下标的 `!name[0]`、`_name[0]`：Node 忽略。Spring 在绑定前判断 `name[0]` 是否可写时，按 autoGrowNestedPaths 把 null 的数组建成空数组，随后因下标越界不可写而丢弃该参数，结果同样是空数组（与不传等价，Node 不区分 null 与空数组）；与 `name[1]` 同时出现时结果也一致（R9 探针第 22～25 行）。
  - `@RequestParam` 参数不经数据绑定，没有这套前缀。
- Hibernate `@Email` 按简化规则判断；Java `HashSet` 遍历顺序按桶与链表顺序模拟，未模拟链表树化（单桶 8 个以上冲突）。

API 访问日志与错误日志已实现的差异（`framework/apilog`、`framework/web/api-log.ts`、`infra/logger`）：

- 异步写入同 Go：最多 8 个并发写入、排队上限 10000 条，队列满时丢弃并记一条警告（Java 默认线程池队列无界）；停机时 Nest 先关 HTTP 服务、等在途连接结束（这些请求的日志照常入队），再在 `onApplicationShutdown` 里最多等 10 秒写完；客户端已断开、处理器还在运行的请求不在等待之列，停机时它的日志可能丢失。写库失败只记应用日志、不影响请求，这条日志丢失（同 Java）。
- 访问日志的 `user_id` 保留请求用户，`creator` 与 `updater` 写 NULL；错误日志按异常发生时的操作人填充两列。访问日志在响应结束（`close` 事件）时入队。客户端提前断开时等处理器调用 `response.end` 再记，结果码与耗时按实际处理结果，不按断开时刻；处理器始终不调用 `end` 的请求不记。挂起的请求 Java 同样不记；流式响应（`pipeline`、`destroy`）中途被客户端断开时 Java 的过滤器 try/catch 会记、Node 不记，当前没有流式路由，文件下载阶段再用 `finished` 兜底。
- 超出列宽的列不截断，按 MySQL strict 的结果处理：超出部分只有空白时截掉写入，有其它字符时这条丢失（同 Java 写库失败）；入队前即换成与落库结果相同的有界值，不依赖驱动的 sql_mode。
- 参数配置的创建与修改不记 `value`、文件登记不记 `url`，另有社交、OAuth2 客户端、令牌、短信验证码等键（`routes.ts` 的 `FAMILY_SANITIZE_KEYS`，同 Go）：能看 API 日志的权限与这些接口的权限相互独立，Java 原样记下。过滤器阶段提前结束、没有匹配到路由（404、405）时按请求路径同样删除。
- 模块、操作名与 `@ApiAccessLog` 配置来自从 Java 控制器生成的静态表（`framework/apilog/routes.generated.ts`，由 `scripts/gen-apilog-routes.mjs` 重建，查找逻辑在 `routes.ts`），不在 Node 控制器上重复声明；`src/app-routes.spec.ts` 检查每条已登记路由都在表里。
- 错误日志的异常列按 V8 调用栈填写（`exception.ts`）：`exception_name` 为构造函数名，消息为「类型: 文本」，类名、方法名、文件名、行号取第一帧（`类.方法` 拆分，文件名为编译后的 `.js`），调用栈按 hutool 截到 3000 个 UTF-16 码元。Java 填 Java 类与栈元素，取值不可能一致。调用帧只留文件名、行与列，不写部署目录；SyntaxError（请求体 JSON 解析失败）的消息换成「[已省略语法错误原文]」，V8 消息里出错位置附近的请求体原文不入库（Jackson 的消息同样不带原文）；`request_params` 的 body 同 Java `sanitizeJson` 解析失败为 null。数据库错误（如 `Duplicate entry '…'`）的消息原样入库，同 Java。
- `trace_id` 写空串（未接 SkyWalking，同 Java 未启用时）。

通知公告与 Redis 监控（P1 第一批）：

- 通知公告的增删改查同 Java。两处依赖前提：创建时 `content` 为 null 直接按系统异常（Java 在 MySQL strict 模式下插入 NOT NULL 列失败，非 strict 模式会写入空串）；`delete-list` 的 `ids=` 空集合返回成功、不删行（同前面阶段对 MyBatis-Plus `deleteByIds` 空集合的结论）。
- 公告推送 `/system/notice/push`（权限 `system:notice:update`）同 Go 第 9 节：先按 `id` 查当前租户的公告，不存在按系统异常（hutool `Assert.notNull`），`transport` 缺参或空串为 `WEBSOCKET`、多个值逗号连接、区分大小写，其它值 400「推送方式必须是 WEBSOCKET 或 SSE」；内容按 NoticeDO 的 Jackson 属性顺序（`BaseDO` 的 createTime、updateTime、creator、updater、deleted 在前），发给请求租户的全部管理员。SSE 关闭时 `transport=SSE` 返回成功、什么也不发（Java `SseSenderApiImpl` 在没有 `SseMessageSender` 时直接返回）。
- Redis 监控的 `info` 按 JDK 17 `Properties`（底层 `ConcurrentHashMap(8)`）的遍历顺序输出，由 `framework/common/util/properties/properties.ts` 模拟建表、扩容、树化，对照与 Go 相同的 JDK 探针数据；Redis INFO 的键都是标识符，响应对象不会因数组下标形式的键被 JSON 重排。

站内信（P1，`system/notify`）：

- 模板按编码每次查库，不经 Redis 缓存（Java `@Cacheable notify_template`，修改与删除清空整个缓存），经接口的读写结果相同。`system_notify_template` 是 `@TenantIgnore`，没有 tenant_id 列，模板的读写不带租户条件；`system_notify_message` 按租户隔离，发送时写入当前请求的租户。
- 管理侧模板编码查重取主键最小的一行（同 Go，见「管理侧唯一性校验」）；发送时按编码取模板同 Java `selectOne`，已有多条未删除的同编码模板时按系统异常。创建模板时请求里的 id 照写，主键冲突按系统异常；更新时 id 为 null 报「站内信模版不存在」。
- `templateParams`（`Map<String, Object>`）不用通用 `@JsonBody` 的 `JSON.parse` 结果，而是在 DTO 绑定之外按 Jackson 的 LinkedHashMap 重新读取请求体成员（`framework/common/util/json/json-value.ts`、`framework/web/binding/map-body.ts`）：键顺序（含数组下标形式的键）、数字类型（Integer、Long、BigInteger、Double）与原文同 Java，写库的 `template_params` 按 yudao ObjectMapper 写出（Long 超出 ±2^53-1 写字符串、Double 按 `Double#toString`）。读取上限同 Jackson 2.21.4（超出按系统异常）。Map 成员不是对象时：空串与只含不大于 U+0020 字符的字符串报「请求参数类型错误:」，其它标量与数组报「请求参数类型错误:templateParams」；该错误先于字段校验失败，但其它字段的类型错误先于它（Jackson 按文档里的出现顺序报第一个，这里不跟踪位置）。
- 响应里带 `templateParams` 的接口（`/system/notify-message/get`、`page`、`my-page`、`get-unread-list`）用 `@Res()` 直接写 Jackson 文本（`framework/web/json/json-response.ts`），不经 `WireInterceptor`：`JSON.stringify` 会重排整数形式的键、丢掉 `1.0` 的小数点。这几个接口都在写出前判定权限，结果码照常记进访问日志；字符串转义按 Jackson（控制字符 `\u001F` 大写十六进制），其余接口仍经 `toWire`，控制字符的十六进制大小写与 Java 不同（全局差异，不影响普通字符）。
- JDK 17 的 `Double#toString` 个别值不是最短表示（如 `1e23` 为 `9.999999999999999E22`），这里输出能还原该 double 的最短十进制 `1.0E23`（同 Go）。
- 发送时 `templateParams` 为 null：模板有参数时 Java 空指针，没有参数时写库违反 `template_params` 的 NOT NULL，都按系统异常；这里在写库前直接抛系统异常，严格 SQL 模式下结果一致。参数名里有 null（历史数据）报「模板参数(null)缺失」；`params` 列不是字符串数组、为 NULL 时系统异常。
- `userType` 只有 1 按会员发送，其它值都按管理员（Java 的 if/else）。模板关闭时返回 null，不校验参数。
- 标记已读只改当前登录用户（管理员类型）的未读消息，同时填充 `updater` 与 `update_time`（`update(entity, wrapper)` 的 updateFill）；`ids=` 空集合报系统异常（Java 生成 `IN ()` 语法错误），null 成员匹配不到行。未读列表 `size` 缺省、空串、只有空白取 10，重复参数的规则同 Go `DefaultInt`（`framework/web/binding/default-param.ts`）；负数按 `BaseMapperX#selectListLimitN` 报系统异常，0 返回空列表。
- 模板的单删、批删同「主键逻辑删除」条目填充 `updater` 与 `update_time`；批删不校验存在，空集合与 null 成员什么都不删。
- 请求体里的未配对代理项（`\ud800`）写进 `template_params` 时为 `?`（同 API 日志的既有约定），与 Java 经 JDBC 写入 MySQL 的结果未单独对照。

WebSocket 与 SSE（`framework/websocket`、`framework/sse`）：握手、消息、帧格式、连接索引、心跳与 `send-demo` 照 Go 第 9 节「推送」（已对照 Spring 6.2.19、Tomcat 10.1.55），下面只写 Node 的不同之处。

- 凭据复核（Java 没有，照 Rust）：按 `YUDAO_WEBSOCKET_CREDENTIAL_CHECK_INTERVAL`（默认 25 秒）复核每个 WebSocket 会话握手时的令牌，按 SSE 心跳间隔复核每个 SSE 连接。令牌已删除、过期（登出、禁用、删除用户都会删令牌）或属于别的用户时，WebSocket 先移出索引再以 4401 `TOKEN_INVALID` 关闭，SSE 发 `close` TOKEN_INVALID 后结束；数据库或 Redis 故障只记警告、保留连接。Java 的 WebSocket 只在握手时校验；Java 的 SSE 只在心跳时比较握手时记下的过期时间（Node 同样保留这一步）。
- WebSocket 握手：Spring 顺序的校验之后，`ws` 还要求 `Sec-WebSocket-Key` 是 16 字节的 Base64（`^[+/0-9A-Za-z]{22}==$`），`Sec-WebSocket-Protocol`、`Sec-WebSocket-Extensions` 能解析，不满足时直接在套接字上写 400（`Content-Type: text/html`，正文为原因）；Tomcat 不校验 Key 的格式，照常升级。CORS 等中间件写在响应对象上的头随 101 响应带出。
- WebSocket 发送缓冲：Java `ConcurrentWebSocketSessionDecorator(5000ms, 100KB)` 只在另一次发送进行中时缓冲，超过 100 KB 时抛 `SessionLimitExceededException`：中断本次群发的其余会话并把异常抛给调用方，会话保持打开、之后的发送静默丢弃。Node 以 `ws` 尚未写出的字节数近似「另一次发送进行中」：已有待写出数据且加上本条超过 100 KB 时，以 4500 与 Spring `CloseStatus.SESSION_NOT_RELIABLE` 的原因（spring-websocket 6.2.19 源码）关闭该会话，继续发送其余会话，调用方照常返回。空闲连接上单条超过 100 KB 的消息照常发送（同 Java）。5 秒发送时限没有实现，写出卡住的连接由缓冲上限兜底。
- WebSocket 停机：对全部会话发 1001、不带原因，至多等 3 秒关闭握手完成后断开；Tomcat 的关闭码与原因没有实跑（同 Go）。超过 64 KiB（字节）的文本由 `ws` 以 1009 关闭、不带原因，之内按 UTF-16 码元数与 Tomcat 一样判断（同 Go）。
- SSE 写出：Java 的 `SseEmitter#send` 阻塞写套接字，同一连接用发送锁串行，等锁超过发送超时跳过本条并记一次失败。Node 的写出不阻塞，数据先进响应的写缓冲：上一次写出被背压挡住已超过发送超时（默认 3 秒），或写缓冲超过 1 MiB，按「等锁超时」跳过本条并记一次失败，连续达到上限（默认 3）时结束连接、不发 `close`；能写出时清零。
- SSE 断开：客户端断开时由响应的 `close` 事件立即移除连接（同 Go）；Java 要等下一次写出失败才移除。
- SSE 路由：Express 对 GET 路由同样接受 HEAD，与 Spring `@GetMapping` 一致（建立一条收不到响应体的连接），与 Go 不同。`yudao.sse.path`、`sender-type` 不可配置；时长环境变量的写法见第 11 节，不接受 Spring 的 `PT25S`、`1d`（同 Go）。
- Java 每次发送成功按 INFO 记下整条消息，Node 只按 DEBUG 记类型与事件编号，不记内容（同 Go）。

定时任务与执行日志（P1，本地模式，同 Go 第 13 节的对应条目）：

- 停机期间错过的触发直接跳过，重启后从下一次有效触发开始；Java 默认补跑一次。启动时只调度处理器已登记的开启任务（根 SQL 里 ai2、cms 等四个开启任务的处理器没有登记，Java 全新库同样不跑），「同步」后处理器未登记的开启任务也调度、到点写失败日志。
- 修改时处理器名改成其它未删除任务在用的名字报 1_001_001_001（Java 不校验）；同一处理器名的并发创建或改名只有一个成功（Java 由 Quartz 的 JobKey 冲突回滚）。
- 表达式合法但不再触发（如过去的年份）时创建、修改按系统异常且不写库（Java 在事务里加入 Quartz 时失败回滚，结果相同）。显式负数编号的创建在写库前按系统异常（Java 插入后回填生成键越界、回滚）；PostgreSQL 上编号取序列值，请求里的负数不生效、照常创建（同 Java，`job.service.ts` 只在 MySQL 上做这项检查）。
- `get_next_times` 的 `count` 上限 10000，超过按系统异常；负数按 `ArrayList` 的「Illegal Capacity」系统异常（同 Java）。
- 执行结果只写根因的类名与消息（同 Java `ExceptionUtil.getRootCauseMessage` 的形式），处理器未登记时为「NoSuchBeanDefinitionException: No bean named '…' available」；应用日志不记根因原文。
- 执行日志写库超过 10 秒只放弃等待、不取消已发出的语句，日志可能停在 RUNNING（同 Go 的边界）。
- 清理任务的截止值是 `LocalDateTime.now().minusDays(14)` 的墙上值，精度到毫秒（Java 微秒），由 `framework/db/clean.spec.ts` 对照 JDK 实跑样本；夏令时跳过的墙上时刻照样保留。
- `demoJob` 按租户编号顺序逐个统计（Java `@TenantJob` 并行），结果的键顺序按 `ConcurrentHashMap` 模拟，与 Java 相同。

文件配置与文件（P0，`infra/file`，与 Go 第 13 节一致的已标出）：

- 不缓存文件客户端，每次按库里的配置构造（同 Go）；Java 用 Guava 本地缓存（10 秒刷新），删除用过的配置后本进程仍能下载、删除，直到重启。Node 删除配置后该配置下文件的下载与删除立即按系统异常。
- 主配置的切换与删除（单删、批删）在 READ COMMITTED 事务里按编号顺序锁住全部未删除的配置行，在锁内判断目标是否存在、是否主配置（同 Go），始终恰好一条主配置；Java 在事务外判断，并发时可能清掉所有主标记或删掉主配置。错误码与校验顺序不变。
- DB 存储器的内容行与文件记录在同一事务里写入、删除（同 Go）；Java 分两次提交，登记失败时内容行留在库里。LOCAL 的磁盘内容与记录跨资源，没有原子性（同 Java）。批量删除先校验全部文件的路径与配置再删除，任一不通过时什么都不删（同 Go）；Java 逐个删到出错为止。
- LOCAL 上传先写同目录的临时文件 `.upload.{随机}.tmp` 再改名替换（同 Go），写入失败不留半截文件；Java 直接截断原文件再写。Go 用 `os.Root` 拒绝经符号链接走出 basePath，Node 没有等价的 API：对已存在的各级目录与目标取 realpath，要求仍在 basePath 的 realpath 之内，越出时按系统异常；检查与使用之间仍有竞争窗口（basePath 下的目录被并发换成符号链接），basePath 不应交给不可信的写入方。
- multipart 在内存里解析（请求体上限 32 MiB），不写临时文件；Tomcat 超过阈值时落盘。名为 `file` 的文件部件有多个时取第一个（同 Spring `getFile`）。普通字段不看部件的 charset，一律按 UTF-8 解码；Tomcat 按部件 charset 解码，非 UTF-8 的表单字段没有对照。解析失败时没有请求体参数（不保留半解析的字段）、其它 `multipart/*` 不解析、顶层 Content-Type 参数严格解析、嵌套的 `multipart/mixed` 部件跳过，均同 Go 第 13 节的 multipart 条目。
- 下载整个读入内存后一次写出（带 `Content-Length`），Java、Go 流式输出（分块）；不支持 Range（同 Java）。`/{configId}/get` 与 `/{configId}/get/`（路径为空）由 `getFileContentWithoutPath` 处理，配置编号绑定成功后按系统异常，同 Java。
- S3 支持预签名，DB、LOCAL、FTP、SFTP 的预签名按系统异常。外置存储的实现与独立样板边界见第 9 节。

地区与 IP（P2）：

- App 的 `/app-api/system/area/tree`、`/app-api/system/dict-data/type` 与 `/app-api/system/tenant/get-by-website` 允许匿名访问。租户查询忽略租户过滤，字典按请求租户校验。管理员令牌不能作为会员令牌使用。
- IP 不合法（含 IPv6、首尾 U+00A0 等 `String#trim` 不去掉的字符）、查不到或区域不是整数时按系统异常，同 Java；错误日志的异常消息是 Java 对应异常的文案，类名为 Node 的 `IpLookupError`。

OAuth2 管理（P2，`system/oauth2`）：

- 客户端编号查重取主键最小的一行（同 Go，见「管理侧唯一性校验」），Java `selectOne` 遇到多行时报错。创建时请求里的 id 照写；更新时 id 为 null 报「OAuth2 客户端不存在」，列表与 description、additionalInformation 为 null 时不改。
- 列表列的读写同 JacksonTypeHandler（同 Go）：写库时 null 成员写 `null`；读库时成员按 String 读取（数字取原文、布尔为 true/false），对象或数组成员按系统异常。`additionalInformation` 的校验同 hutool `JSONUtil.isTypeJSON`（去首尾空白后只看首尾字符）。
- 强制退出逐个走登出流程，前面的删除不因后面的失败回滚（同 Java）；只删除请求租户内的令牌，其它租户的令牌照常返回成功、不删除（同登出，第 13 节开头）。

数据源配置（P2，`infra/datasource`）：

- 连接校验与打开连接（代码生成读表结构）支持 `jdbc:mysql://`（mysql2）与 `jdbc:postgresql://`（pg，同 Go 用 pgx 实连）；其它写法同 Go：Connector/J 的 `address=(…)`、带 `用户@` 的主机不支持，多个主机依次尝试。Java 交给 DriverManager，凡是装了驱动的地址都会尝试。`jdbc:postgresql://` 的参数同 Go：`sslmode` 默认 prefer（只写 `ssl=true` 时为 verify-full）；prefer 先 TLS（不校验证书）、服务端不支持 TLS 时改用明文，allow 先明文，require 不校验证书，verify-ca 只校验证书链，verify-full 还校验主机名，其它取值连不上；`currentSchema` 作为 `search_path`、`ApplicationName` 作为 `application_name` 随启动参数发送，其余参数不转换（`currentSchema` 经 `options` 的 `-c search_path=…` 发送，服务端 `pg_split_opts` 按 C `isspace` 切分、反斜杠转义下一字节，`searchPathOption` 给反斜杠与空格、`\t`、`\n`、`\v`、`\f`、`\r` 都加反斜杠；修订前只转义反斜杠与空格，名字带制表符的合法 schema 在服务端报 `invalid value for parameter "search_path": ""it"`。`test/integration/jdbc-current-schema.it.ts` 在 PostgreSQL 17.12 上用 `"it 销售 …"`、`"it<TAB>tab …"` 两个 schema 实测 `current_schema()`、`search_path` 与读表结构）；库名为空时用用户名。连上后执行 `SELECT 1`。
- 连接超时 5 秒（同 Go），Connector/J 默认不限时。TLS 按 `sslMode`（或旧的 `useSSL`）：PREFERRED 先试 TLS（不校验证书），服务端不支持 TLS 时改用明文；REQUIRED 不校验证书；VERIFY_CA 与 VERIFY_IDENTITY 都校验证书链与主机名（比 VERIFY_CA 严格，同 Go）。其余 Connector/J 参数不转换；明文连接上的 caching_sha2_password 由 mysql2 自动取服务端公钥，不看 `allowPublicKeyRetrieval`（同 Go）。
- `jdbc:sqlserver://主机[:端口][;属性=值]…`（mssql）：转换 `databaseName`（或 `database`）、`encrypt`（默认 true）与 `trustServerCertificate`（默认 false），其余属性不转换；不支持 `主机\实例名`。表结构读取照 Generator 的 SqlServerQuery 与 SqlServerTypeConvert，主库同样适用。
- 编号 0 的主库展示为本服务 `YUDAO_DATABASE_URL` 转成的 `jdbc:mysql://主机:端口/库名`（`postgres://`、`postgresql://` 转成 `jdbc:postgresql://…`），只保留 ssl-mode、sslmode、charset、timezone 等白名单参数，不含密码（同 Go）；Java 展示 Spring 配置里的原始 JDBC 地址。
- 加密密钥长度在启动时检查（同 Go），Java 在第一次读写加密字段时报错。

代码生成（P2，`infra/codegen`，同 Go「代码生成（表定义管理）的差异」）：

- 表结构读取（`meta.ts`）：MySQL 经 `information_schema`（对应 MyBatis-Plus Generator 3.5.x 的查询与类型转换）；PostgreSQL（主库或 `jdbc:postgresql://` 数据源）经 `pg_catalog` 读当前 schema 的普通表与分区表，JDBC 类型名照 pgjdbc 42.7.14 getColumns（照 Go 的 `postgresJDBCType`、`postgresLength`）。其它数据源连不上，与 Java 连不上时一样为系统异常。导入的字段逐项对照 Java 实跑（E2E 的 `fixtures/codegen_mysql_meta.json`、`codegen_postgres_meta.json`，取自 Go）。生成的 PostgreSQL 菜单 SQL 按 `lastval()` 取菜单编号，原样根 SQL 的 `system_menu.id` 没有默认值，手工执行前要临时设默认值 `nextval('system_menu_seq')`（E2E 同 Go 在事务里加上再去掉）；与 Java `sql.vm` 逐字相同，与生成方无关。
- 导入的表结构在事务开始前全部读取，读取失败的错误在该表的位置报出（与 Java 逐张读取时的第一个错误相同）；事务只写本库。`tableNames` 含 null 成员按系统异常拒绝（Java 的 `null` 名称让表名过滤不生效，导入按名称排序后的第一张表）。
- 修改请求里 `table` 与 `columns` 的绑定先 `table` 后 `columns`，同时有类型错误时报 `table` 的（Jackson 按文档顺序报第一个）；校验先 `table` 后各个非 null 的字段，`columns` 的 null 成员在校验之后按系统异常（同 Go，Java 未实跑）。
- 预览与下载支持 Vue3 Element Plus（20）、Vben2（30）与模板 ONE（1）、TREE（2）、主表（10、11、12）、SUB（15）。其它前端返回 501。Vben2 按 Java 的四个模板输出，树表与主子表没有专用的 Vben2 分支。后端生成 NestJS TypeScript，树表后端模板没有 Java 对照，子表关联列按 Long 处理（Java 取列的 javaType）。Java 的 `yudao.codegen` 配置按其 `application.yaml` 的取值固定（批量删除开、导入与单元测试关、VO 类型 10）。
- 生成的控制器提供 `GET /export-excel`，登记导出操作的访问日志元数据。管理端校验 `:export` 权限，用户 App 要求登录。查询复用分页或树表列表的参数绑定和租户范围，分页参数校验通过后才改用 `PAGE_SIZE_NONE`。导出字段按响应列的顺序生成，字典取 `DictFrameworkUtils`，日期时间取 `ZoneClock`，多选字段有字典时写标签、无字典时写 JSON 数组。`codegen-alias.it.ts` 在两种库上挂载生成的模块，通过 HTTP 核对别名读写、创建人与更新人、筛选、导出权限、取消分页和租户隔离，并用 ExcelJS 回读表格。
- 配置重复的 Java 属性名时照 Java 预览、下载，生成模块说明中列明冲突字段。一个 JSON 键无法区分两个不同的值，重复属性的生成物编译不通过，修改配置后再生成。`generated-compile.spec.ts` 检查两列都写出；固定字段按物理列识别，业务字段叫 `creator`、审计字段改名为 `auditCreator` 时，生成服务的两种值分别读写（`test/integration/codegen-alias.it.ts`）。早期静默丢弃第二列的复现记录见 `/Users/yunai/Java/yudao-all-in-vben/project_duibiao/server-family/test/nodejs/a716915-生成属性别名双库下载与实际读写.md`。
- 生成的类型：Long 为 `bigint`，Integer、Short、Byte 为 `number`，Boolean 为 `boolean`（库里 bit），日期时间为 `Date`（响应为毫秒时间戳），BigDecimal、Double、Float 在库里按数字原文（`string`）读出、响应转成 `number`，集合为数组（库里存 JSON 数组文本，`framework/db/columns.ts` 的 `jsonArrayText` 与 `to*ListOrNull`）；主键固定 `bigint`；非日期字段的 BETWEEN 条件按等于（同 Go）。`DATE` 列是 `LocalDate`，查询条件的类型与绑定见第 9 节「时间列分开」；Java 基线 `pageReqVO.vm` 只在有 `LocalDateTime` 条件时导入时间类，从不导入 `java.time.LocalDate`，有 `DATE` 查询条件的表生成的 Java 分页 VO 编译不过（用基线 Velocity 渲染三种组合后 javac 实测，`codegen-date-query/render.log`），Java 侧的对照按模板声明的类型与注解补齐导入后实跑。
- 模板里的 Velocity 写法按本次用到的情况移植：大小写转换用 JS 的 Unicode 映射（Java 按默认区域）；字典类型为 null 按空串；`#set` 赋 null 时保留旧值的行为没有模拟（56 组对照未出现差异）。预览的 SQL、Vue、TS 与 Java 逐字节一致，ZIP 的压缩字节、时间戳与 Java 不同。

社交登录（P2，`system/social`，平台请求在 `system/social/provider`，同 Go「社交登录」与第 9 节）：

- 凭据只取本租户、该用户类型、已启用的社交客户端（`selectOne`，多行按系统异常），不合并 yaml 的全局配置，不内置示例密钥。社交客户端查重取主键最小的一行（见「管理侧唯一性校验」）。与 Java 一样返回密钥（编辑回显）。小程序订阅消息由 `social-client-subscribe.controller.ts` 与 `social-wxa.service.ts` 处理，全局默认配置见第 11 节。
- state 为去掉连字符的 UUID，存 Redis `social_auth_state:{state}` 24 小时，值绑定「租户:用户类型:平台:社交客户端编号」；登录、绑定时值一致才用 Lua 原子比较删除，上下文不符的请求不通过也不消耗；空值或超过 128 字节不查缓存，直接 `Illegal state`。每次登录、绑定都校验并消费 state、向平台换码，不按 type + code + state 复用历史社交用户（Java 复用）。
- 社交用户按 type + openid（取编号最小的一条）更新或插入，不保存可复用的授权材料：`token` 为 NULL、`code` 为空串、`state` 为 NULL，原始令牌数据置空令牌类字段，原始用户数据递归删除凭据键（忽略大小写与下划线，键表同 Go、Rust），超过 1024 个字符存 `{"truncated":true}`；昵称、头像超过列宽按字符截断。管理端 `get`、`page` 的 token、code、state 为 null，原始数据再去一次凭据键，不是合法 JSON 时为 null（库里可能有 Java 写入的完整令牌）。原始用户数据的键按 UTF-8 字节序输出、数字保留原文（Go map 编码；Java fastjson 为 HashMap 顺序）。
- 未绑定的社交登录报 1_002_000_005，同时写一条 10 分钟的接续记录（`social_auth_continuation:{租户}:{用户类型}:{平台}:{sha256(code\nstate)}`，值为社交用户编号与客户端凭据指纹）；账号密码登录带同一 code、state 时，密码通过后 GETDEL 取用，凭据指纹不一致报授权失败「社交平台配置已变更，请重新授权」，没有记录时再向平台换码。个人中心绑定只换码。
- 绑定先在事务外向平台换码，再在一个事务里锁定被绑定的用户（本租户、未删除、未停用，`FOR UPDATE`；停用报 1_002_003_006）、保存社交用户、按条件删除（只改 `deleted`）该社交用户已有的绑定与该用户在同一平台的绑定后插入新绑定。解绑照 Java 删本人在该平台的全部绑定；绑定、解绑、绑定列表按登录用户自己的租户，不随 `visit-tenant-id` 切换。
- 授权码与 state 限 256 个字符（Java 不限制，表里两列为 varchar(256)），超过报参数错误。
- 平台请求用 `node:http`/`node:https` 与模块自己的 Agent：不读代理环境变量、不跟随重定向，连接 10 秒、整体 30 秒超时，响应体上限 8 MiB（超过报「社交平台响应过大」），非 2xx 只告警、仍按 JSON 解析（同 JustAuth）。平台错误只给本地文案与平台错误码（字母、数字与 `._-`，不超过 64），不带平台 message 原文；网络错误与非 JSON 响应只记固定分类、状态码与长度。授权地址里 `client_id`、`agentid` 按表单编码（Java 不编码，凭据里没有特殊字符时相同），公众号 `redirect_uri` 按 JustAuth `urlEncode`，由 `provider.spec.ts` 对照 JustAuth 1.16.7 实跑的 `testdata/authorize-probe.txt`。
- E2E 用本机社交平台替身（`e2e/support/social_fake.py`，取自 Go，只实现钉钉新版的换码与取用户，只绑 127.0.0.1 随机端口），经 `YUDAO_SOCIAL_API_BASE_OVERRIDE` 改发，Host 头保留平台域名。

短信（P2，`system/sms`，同 Go「短信」与「短信的差异」）：

- 管理端照 Java 的 `SmsChannelController`、`SmsTemplateController`、`SmsLogController`，精简列表另有 `simple-list` 别名。模板保存前依次校验渠道存在且开启、编码唯一（`selectOne`，多行按系统异常，同 Go）、渠道侧模板（异常按 1_002_012_002 带「类名: 消息」根因，审核中、未通过各自报错），参数名按站内信的 `\{(.*?)}` 解析。删除渠道前校验没有模板，批量删除不校验存在。四张表都 `@TenantIgnore`。
- 发送照 `SmsSendServiceImpl`：模板 → 渠道 → 手机号 → 参数；模板与渠道都开启时写 INIT 日志、在后台发送（Java 经 MQ 事件 `@Async`），否则写 IGNORE 日志。后台发送每条最多 2 分钟，建不出客户端时只记日志、日志停在 INIT（Java 的异常在 try 之外），发送出错写 FAILURE 与 `EXCEPTION`、根因文案；停机时 HTTP 排空后最多等 10 秒让进行中的发送写完结果。
- 回调免登录、忽略租户；华为云、七牛云照 `@RequestBody String` 空请求体 400，阿里云、腾讯云读原始请求体，空串解析失败为系统异常；请求体超过 2 MiB 报 400「请求体过大」。表单 POST 时 `@RequestBody` 读到按参数表（查询串在前、名字按首次出现）重拼的 `名=值&…`（`framework/web/binding/params.ts` 的 `formPostBody`，`URLEncoder` 编码，Content-Type 区分大小写地含表单类型才算），阿里云、腾讯云读到空串。不验签（同 Java）。
- 客户端与 Hutool 语义（HashMap 遍历顺序、Hutool JSON 读写与取值、`decodeParamMap`、JDK 时间与数字解析）在 `sms/client/*`、`hutool.ts`，期望值来自 Go 附带的 Java 探针实测样本（`testdata/hutool-probe.txt`）与 Java 签名向量；渠道请求用社交登录的 `node:http` 传输：不读代理环境变量（Go 读 `ProxyFromEnvironment`）、不跟随重定向，连接 10 秒、整体 30 秒，响应体上限 8 MiB，传输失败只给固定阶段文案。华为云的 TLS SNI 取主机名（不带端口）。
- 验证码照 `SmsCodeServiceImpl`、`SmsCodeRedisDAO`（两段 Lua 原样）：发送间隔按手机号加场景，当日条数按手机号，再占 IP 当日与当前小时额度（小时不足时归还当日）；同一手机号的签发用 Redis 锁 `sms_code_send_lock:{mobile}`（10 秒，比较删除）串行，取到后再取 MySQL 命名锁 `GET_LOCK(名称, 0)`（`SmsRepository#tryLockMobile`）：Redis 租期可能短于读库、判断、写库的排队时间，命名锁不按时间过期。锁名由服务端算，是前缀加「库名:手机号」的 SHA-1（同 PHP、Python）：命名锁在整个 MySQL 服务器上共享，共用一台服务器的不同应用库互不影响，同一个库的同一手机号仍互斥。按库隔离的只有 MySQL 命名锁：Redis 锁键 `sms_code_send_lock:{mobile}` 与 IP 额度等键都不带库名（沿用已有的键，不改），独立部署的应用仍按原部署约定各用独立的 Redis 逻辑库（`YUDAO_REDIS_URL` 的库号）；共用同一个 Redis 逻辑库时，别的应用正在签发同一手机号会让这里报发送过快（最多到 10 秒租期）。GET_LOCK 返回 1 取到，0 被占用报发送过快，NULL（服务端出错）与其它意外值按系统异常。会话由 `framework/db/session.ts` 的 `DbSession` 独占一条池连接，签发的读与写都在这个会话上执行，写入自动提交后才释放，会话中断时锁与这个会话上的写入一起失效，失去锁的持有者不会再写入。连接只在确认会话里没有命名锁时归还连接池：GET_LOCK 返回 0，或 `RELEASE_ALL_LOCKS()` 恰好释放 1 个（同一会话重复取锁会累加，`RELEASE_LOCK` 返回 1 不代表已放开）。GET_LOCK 报错（可能已在服务端取到而响应丢失）、返回 NULL，释放报错或个数不对时，经 mysql2 `PoolConnection#destroy` 废弃连接，服务端随会话结束收回锁。原因是 TypeORM 1.1.4 的 `release` 只把连接放回池里（数据源没开 `resetOnRelease`），mysql2 3.26 只在连接级错误时把连接移出池，语句报错不移出。GET_LOCK 与 `RELEASE_ALL_LOCKS()` 各限时 5 秒（`SmsCodeConfig#lockStatementTimeoutMs`，Node 增加，没有环境变量；须小于 Redis 租期），经 `DbSession#within`：到期立即废弃连接，GET_LOCK 按系统异常失败（删除 Redis 键、不读写），释放则继续删除 Redis 键并发送已写入的验证码，请求不再挂起。只让上层 Promise 超时不够：mysql2 3.26.1 的 `destroy` 只是 `close`，`stream.end()` 半关闭，对端不应答时 socket 不关，而且置 `_closing` 后进行中的语句永远收不到结果，所以 `discard` 另外 `stream.destroy()` 立即关闭 socket，限时语句到期后不再等原语句（迟到的结果丢弃）。服务端收回锁要等它读到断开：网络正常时立即，网络不通时取决于服务端 `wait_timeout` 或 TCP keepalive，期间本库同一手机号报发送过快。签发的读库、写库与其它业务语句一样没有语句超时。释放与清理失败只记警告（`err` 经白名单序列化，不带手机号与 SQL），已写入的验证码照常发送。`sms-code.service.spec.ts` 用受控替身（锁按会话登记，记录带锁归池）覆盖租期到期时后来者被拒、不占 IP 额度，GET_LOCK 的 0/NULL/数字文本，响应丢失、释放报错与异常个数时废弃连接并继续发送、日志不带手机号及之后的正常重试；另一组用 20 毫秒时限和永不返回的语句覆盖释放无响应（废弃、照常发送）与 GET_LOCK 无响应（系统异常、不读写），`session.spec.ts` 覆盖 `within` 到期废弃、迟到的拒绝不成为未处理的拒绝。驱动行为在 `test/integration/db-session.it.ts` 实跑：数据源经可停住的本机 TCP 转发连真 MySQL，只调用 mysql2 `destroy` 时已发出的语句不结束、socket 不关，`within`（300 毫秒）到期后 socket 立即关闭、连接不回池，网络恢复后服务端结束会话、收回命名锁。`test/integration/sms-code.it.ts` 是正常时限下的真 MySQL、Redis 回归，覆盖五项：用 LOCK TABLES 挡住读库并删掉 Redis 锁，只写入、只发送一条；同一服务器另一个库（`scripts/integration.sh` 建的 `<库名>_peer`）取得到同一手机号的锁、本库互斥，持锁连接废弃后本库取得到；重复取锁时 `RELEASE_ALL_LOCKS` 返回 2；仓储注入释放报错、GET_LOCK 响应丢失时持锁连接从服务端消失、锁收回，随后正常重试成功。PostgreSQL 上命名锁换成会话级 advisory 锁 `pg_try_advisory_lock(hashtextextended('yudao:sms_code_send:' || 手机号, 0))`（`SMS_SEND_LOCK_KEY_PG`；Go 用事务级的 `pg_try_advisory_xact_lock`，Node 沿用会话锁的结构）：advisory 锁本来按库隔离，键不带库名；返回 true 取到，false 报发送过快，其它值按系统异常。释放先数 `pg_locks` 里本会话持有的 advisory 锁再 `pg_advisory_unlock_all()`，恰好 1 个才归还连接池；同一会话重复取同一把锁在 `pg_locks` 里仍是一行，按 1 计（MySQL `RELEASE_ALL_LOCKS` 按次数累加）。废弃时带错误交还 pg-pool（移出池并 `client.end()`），再 `stream.destroy()`：pg 8.23 的 `Client#end` 有进行中的语句时自己关闭 socket，空闲时只是 Terminate 加半关闭，对端不应答时 socket 不关。`pnpm test:integration -- --db postgresql` 下 `db-session.it.ts` 跑 PG 的两条 `Client#end` 行为与 `within` 到期，`sms-code.it.ts` 的五项照跑（挡表用事务里的 `LOCK TABLE … IN ACCESS EXCLUSIVE MODE`，锁的持有者查 `pg_locks`，会话查 `pg_stat_activity`）。验证码范围默认 100000～999999，`YUDAO_SMS_CODE_BEGIN`、`YUDAO_SMS_CODE_END` 可改，启动时要求 0 ≤ 起始 ≤ 结束 ≤ 999999。其余参数固定为 Java 默认值。
- 与 Java 的差异同 Go：不缓存渠道客户端与模板；验证码绑定签发租户（别的租户报不存在、不占错误次数、不认领，租户 0 的旧行都不通过，发送间隔与当日条数仍跨租户）；同一手机号并发签发只有一个成功（读库超过 Redis 租期时同样成立，靠上面按库区分的 MySQL 命名锁）；各语言的锁名没有完全对齐：Node 与 PHP、Python 相同，Go 是 `SHA1(库名:sms_code_send:{mobile})`（没有前缀，Go 也不再用 Redis 租期），同一个库上混跑 Go 与 Node 时同一手机号的签发互不串行；短信日志与管理端读出遮蔽认证验证码，访问日志不记 `sms-login`、`reset-password` 的 `code`；回调只更新同一渠道的日志，日志的渠道编码取实际渠道。找回密码的查用户、用验证码、改密码在一个事务里，带有效令牌时提交后写「重置用户密码」操作日志，匿名不写（Java 写入时 user_id 为 null 而失败）。

邮件（P2，`system/mail`，同 Go「邮件」与「邮件的差异」）：

- 管理端照 Java 的 `MailAccountController`、`MailTemplateController`、`MailLogController`，精简列表另有 `simple-list` 别名；三张表忽略租户，账号密码明文存取（同 Java）。删除账号前校验没有模板，批量删除不校验存在；模板保存只校验编码唯一（`selectOne`，多行按系统异常），不校验账号，参数名取标题的（可重复）再接内容里标题没有的。日志的 `toMail` 按 Hutool `StrUtil.isNotBlank` 判断后用 `FIND_IN_SET(值, to_mails) <> 0` 精确匹配。
- 发送照 `MailSendServiceImpl`：模板 → 账号 → 参数 → 收件人。当前管理员的邮箱（按请求租户读取、不套数据权限）排在收件人最前，非法地址按 Hutool `Validator.isEmail`（`mail-email.ts`，5039 条样本对照 Hutool 5.8.48 实跑）丢弃，收件、抄送、密送各自去重，没有收件人报 1_002_025_001，这些校验都在写日志之前。模板开启写 INIT 日志后在后台发送，关闭只写 IGNORE；后台读不到账号时只记日志、日志停在 INIT。日志的 `template_title` 是模板原标题；邮件标题替换参数后按 Java 的替换链依次反转义实体；正文替换参数后经 `formatHtml`（`<pre>` 改 `<div>`，完整文档输出整页）。
- SMTP（`mail/smtp/smtp.ts`，按 Go `smtp.go` 移植，对照 Hutool 6.0.0-M22 + Angus Mail 2.0.5 的可观察行为）：`sslEnable` 为隐式 TLS；只开 `starttlsEnable` 时服务端声明才升级；EHLO 失败时改用 HELO（没有扩展、不认证）；服务端声明 `AUTH` 时认证（明文连接同样认证）：LOGIN 优先、其次 PLAIN，`AUTH=LOGIN` 只在同时声明 `AUTH` 时让 LOGIN 可用，只声明 `AUTH=LOGIN` 时认证失败、不投递；PLAIN 收到额外的 334 时发 `*` 终止认证、不投递。用户名、主机按 Hutool `StrUtil.isBlank` 为空白时回退为发件邮箱、`smtp.` 加邮箱域名。RCPT 依次为收件、抄送、密送，密送不进邮件头；From、To、Cc、Subject 按 Java 实跑的宽度 76 折行（`mail-header.ts`，按 UTF-8 字节计宽，同 Go）。连接、STARTTLS、认证、投递每步按账号 `timeout`（毫秒，0 时 60 秒）限时，整次发送固定不超过 10 分钟，到时关闭连接；管理接口把 `timeout` 限在 65535 毫秒内，库里原有或导入的账号可能超过 10 分钟，这时每步的截止时间取单步时限与剩余总时限的较小值，整体时限不随账号放大（Go `smtp.go` 取 10 分钟与单步时限的较大值，这里不同；`smtp.spec.ts`、`mail.service.spec.ts` 用假时钟覆盖到期停止、FAILURE 回写与连接关闭）；邮件被接收后 QUIT 最多等 5 秒，同样不超过总时限。结果写回 SUCCESS 与 Message-ID，或 FAILURE 与「SMTP 阶段 + 归一化原因（+ 应答码）」，更新人为发起请求的管理员（同 Go）。停机时 HTTP 排空后等 10 秒，仍在进行的发送随即取消（关闭连接，日志保持 INIT，同 Java 进程退出），再最多等 1 秒。
- 与 Java 的差异同 Go：不缓存账号与模板；每步限时与整次上限（Java 只有单次读超时，`timeout` 为 0 时不限制）；TLS 校验证书链与主机名（JavaMail 默认不校验主机名），用 Node 内置的信任库；`send_exception` 不含服务端回复原文与 Java 异常类名；只实现 LOGIN、PLAIN；Message-ID 为 `<32 位十六进制@本机名>`（本机名不是字母、数字、`-`、`.` 或总长超过 255 时用 localhost）；编码字一律 UTF-8 B 编码，正文为 multipart/mixed 里一段 Base64 的 HTML（Java 对 ASCII 正文用 7bit）；发件人名称直接与账号邮箱组成地址。与 Go 不同、与 Java 相同的两处：EHLO 扩展名不区分大小写（服务端写成小写 `auth` 时照常认证）；MAIL 命令不带 `BODY=8BITMIME`、`SMTPUTF8`（JavaMail 默认关闭这两个参数）。
- 校验与测试：`smtp.spec.ts` 用进程内假服务端覆盖认证机制选择、PLAIN 额外挑战、STARTTLS 与隐式 TLS（自签名证书由 openssl 命令行临时生成，没有 openssl 时跳过）、证书不受信任、取消与 QUIT 收尾、各阶段失败、邮件头折行（To、Cc、From 与 ASCII 主题同 Java 实跑逐字节）；`jsoup.spec.ts` 逐字节比对 8743 条 Jsoup 1.24.1 实跑语料（`testdata/jsoup_cases.tsv.gz`，取自 Go）。正文按 JS 字符串（UTF-16）处理，孤立代理项与 Java 一致。

下面是已选定、待相应模块实现后验证的做法：

- 多个字段同时校验失败时按 DTO 字段声明顺序取第一个（第 4 节），Java 不保证顺序。
- 验证码的一级挑战与二级票据都用 `GETDEL` 原子取出（第 8 节），Java AJ-Captcha 先读后删，并发下可能多次通过。
- OAuth2 开放接口每次查库读取客户端（Java 缓存），授权码在事务中加排他锁消费（Java 先查后删）。授权码表、批准表不按租户过滤。
