# Node.js 实现约定

继承[根规范](../AGENTS.md)，这里只写 Node.js 的做法。契约基线、线格式、租户、事务、测试与运行证据以根规范为准；令牌、提交后副作用这类已在 Rust、Go 确认过的家族约定，以 [Rust 规范](../rust/AGENTS.md)和 [Go 规范](../go/AGENTS.md)的对应章节为准，本文件只写 Node.js 的落点和要额外防的坑。

## 1. 现状

- 2026-12-06 按用户指令与其它语言并行开工（覆盖原先「Go 登录纵切通过、共用用例抽出后再开工」的条件）。当前是单包 NestJS 的 MySQL 登录纵切：租户按名查编号、精简列表、按域名查询，验证码三种模式的获取与校验，账号密码登录（含二次校验与登录日志）、刷新令牌、登出、权限信息与菜单树。命令见第 11 节，HTTP E2E 入口 `e2e/nodejs/run.sh --help`。
- 尚未实现：System/Infra 其余模块、社交登录绑定（登录带 `socialType` 时账号密码通过后返回 501）、短信登录、查询串 qs 解析（第 4 节，纵切接口不用嵌套参数）、PostgreSQL。
- 设计来源是后端调研页（`ruoyi-backend-survey.html`，不在本仓库）的 Node.js 面板：用户已确认 49/49 项，即 3 个首版确认点、19 项技术选型、27 个模块，目录取路线 1（NestJS 按领域模块）。页上标为「尚未实测」的，本文件写在第 2 节表格的「落地前要验证」列或对应章节的待验项里。
- 范围是芋道 Java 后端的 System + Infra，固定基线见根 `README.md`。独立运行，首发单节点：一个 Node.js 进程，不开 `cluster`，不起多副本。先验 Vue3 Element Plus。MySQL 先交付，PostgreSQL 用同一批用例实跑通过后再声明支持。
- 建立 `package.json`、验收命令或 E2E 入口时，在同一次变更里更新本文件。

## 2. 已确认的选型

| 方面 | 选择 | 落地前要验证 |
| --- | --- | --- |
| 运行时 | Node.js LTS（建仓时在 v26 Active LTS 与 v24 Maintenance LTS 中锁定，须满足所选 NestJS 版本的最低要求）、TypeScript `strict`、ESM、pnpm | NestJS 版本（候选 v12，其核心包只发布 ESM）、脚手架与 tsc / SWC 构建链 |
| HTTP | NestJS + Express 适配器、class-validator、全局拦截器与异常过滤器 | 第 4 节列出的默认行为 |
| 数据访问 | TypeORM，只作查询构造 | `bigint`、`bit(1)`、时间时区；PostgreSQL 序列主键 |
| Redis | node-redis（官方客户端），ioredis 备选 | — |
| 令牌 | `crypto.randomUUID()` 去连字符 | BCrypt 库与 Java 哈希互认 |
| 调度 | croner 计算触发时间 | Java Cron 样本对照 |
| 推送 | 进程内 Hub，`ws` + SSE | — |
| 验证码 | 服务端自实现，图像库先用 `@napi-rs/canvas` 做样板，sharp 备选 | 目标镜像安装与字形 |
| 日志 | pino，winston 备选 | — |
| 接口文档 | `@nestjs/swagger`（OpenAPI 3） | — |
| 测试 | Vitest（ESM 项目的默认搭配）、Supertest | — |
| 代码生成 | TypeScript 模板函数（P2） | 生成物通过类型检查 |

建仓时锁定的版本（`package.json` 精确版本加 `pnpm-lock.yaml`）：Node.js 24.17.0（`.node-version`，`engines` 为 `>=24.11.0 <25`）、pnpm 11.5.2、TypeScript 6.0.3（typescript-eslint 8.74 要求低于 6.1）、NestJS 12.6.3（只发布 ESM）加 `@nestjs/platform-express`、Express 5.3.0、TypeORM 1.1.4、mysql2 3.26.1、node-redis 6.4.0、`@node-rs/bcrypt` 2.0.0、`@napi-rs/canvas` 1.2.1、pino 10.4.0、class-validator 0.15.1、Vitest 5.1.2、ESLint 10.16.0。

- HTTP 适配器按上表用 Express。派发文字里出现过「NestJS/Fastify」，与本表冲突，未改选型；要换 Fastify 先问用户。
- 依赖注入一律写 `@Inject(类或令牌)`，不依赖 `emitDecoratorMetadata`，Vitest 的转译不保证输出装饰器元数据。
- BCrypt 选 `@node-rs/bcrypt`（异步 API）。哈希前先按 Spring `BCRYPT_PATTERN` 判断，不符合时按不匹配处理。Java 校验 Node.js 写入的哈希这一方向还没有实测。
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
    ├── system/
    │   ├── permission/role/    # controller、service、repository、dto
    │   ├── entity/             # 本模块共用的表映射
    │   └── error-code.ts       # 数值和文案与 Java ErrorCodeConstants 一致
    └── infra/
        └── api/            # 供 system 调用：参数配置、WebSocket 与 SSE 发送
```

| 目录 | 允许引用的本仓库目录 |
| --- | --- |
| `app.module.ts`、`main.ts` | system、infra、framework |
| `src/system` | framework，以及 `src/infra/api` |
| `src/infra` | framework |
| `src/framework` | 无 |

- framework 计划中的目录有 web、security、tenant、datascope、db、redis、captcha、ip、operatelog、push、job，用到时再建。业务表、业务 DTO 和业务流程留在 system 或 infra。
- framework 需要业务能力时（令牌校验、权限判定、租户校验、字典、操作日志和 API 日志的写入），在 framework 定义接口和注入令牌，由 system 或 infra 提供实现，`app.module.ts` 装配。
- 单包。Node.js 运行时不拦循环引用，上表的方向用 ESLint 的路径限制规则守住，建仓时配好并纳入 lint 命令。规则守不住时再提出拆 pnpm 工作区。
- 不建 `migrations/`，不预先建空文件或空层。

## 4. Controller、校验与线格式

- Controller 只做三件事：取参、调用 service、包装响应。Express 和 Nest 的请求对象只出现在 controller 和 `framework/web`，service 与 repository 的签名里没有。
- 下列默认行为在 `framework/web` 统一处理，不在各路由各写一套，第一条纵切用真实请求逐项验证：
  - Nest 的 POST 默认返回 201，Java 是 200。统一 JSON 响应的接口按根规范第 4 节返回。
  - 查询串：Express 5 默认的 simple 解析器不认嵌套和下标；设成 `extended` 也只是用 qs 的默认选项，不开 `allowDots`，而且下标超过 qs `arrayLimit` 的数组会被解析成对象。用自定义的 query parser 调用 qs，显式开启 `allowDots`，并设定 `arrayLimit`、`depth`、`parameterLimit` 的上限，覆盖 Vue3 实际发出的点号写法和 `ids[0]=1` 形式。超出上限的请求按参数错误处理，不静默改变参数形状，具体做法建仓时实测。
  - JSON 数字精度：Express 的 JSON 解析用 `JSON.parse`，超出 ±2^53 的整数在进入 DTO 之前就已丢精度。解析阶段保留整数字面量的原文（例如 `JSON.parse` reviver 的 `context.source`，或无损解析库，建仓时选定并实测），再按字段目标类型转成 `bigint` 或字符串。
  - 标量转换按字段目标类型，以固定 Java DTO 的实际字段和 Jackson 2.21.4 的默认行为对照，不按类型大类统一推断。已核对的空串情形：`String` 字段保持空串；`Long` 字段视为 null（`UserSaveReqVO.deptId`）；`Set<Long>` 字段报「请求参数类型错误」，不转 null（`UserSaveReqVO.postIds`）；`byte[]`、`char[]` 得到空数组；`Object` 保留空串，所以 `NotifyTemplateSendReqVO.templateParams`、`FileConfigSaveReqVO.config`（`Map<String, Object>`）里的 `""` 值原样保留。其它类型按实际字段和反序列化器逐个对照。数字和布尔与字符串互转按 Jackson 默认：字符串字段收到数字或布尔转成字符串，数值、布尔字段收到对应的字符串转成该类型。实现可以像 Rust `framework::web` 的 `parse_json_body` 那样先按目标类型解析、出错再修正，但不照搬它对可空集合的放宽（Rust「与 Java 的差异」）。Vue3 的表单会提交 `deptId: ''`。
  - 参数校验失败、未登录、无权限、业务异常和兜底异常，由全局异常过滤器转成 HTTP 200 加 `code` / `msg`（根规范第 4 节）。拒绝按发生的层次处理，不按成功响应的形式整类排除：认证、权限这一层先拒绝的，下载、导出和 SSE 也照样返回这套 JSON，例如 Java 里未登录的 `/infra/sse/connect` 初始请求被安全管线拦下，返回 HTTP 200 加 `code` 401。进入处理函数之后的分支按 Java 该处理函数的实际状态码和内容类型返回：Java `SseController#connect` 里用户上下文不完整是 HTTP 401、`clientId` 不合法是 HTTP 400、首帧发送或注册失败是 HTTP 503，都是空响应体（固定 Java `SseController#connect`）；下载读取失败、路由边界的错误同样照 Java 实际行为。`/infra/ws` 在 Java 的安全管线里放行，未登录由握手拦截器拒绝，各分支按 Java 握手的实际响应逐一对照，不从 SSE 的结果推导。
- 校验文案写在 class-validator 装饰器的 `message` 里，取自 Java VO 的注解。失败时 `msg` 是「请求参数不正确:」加首个字段的文案。多个字段同时违规时按 DTO 字段声明顺序取第一个（同 Go 第 4 节）；Java 不保证这个顺序，记在第 13 节，共用 E2E 只断言单字段失败（根规范第 6 节）。
- 线格式由统一的拦截器和转换函数处理：
  - 数据库的 `bigint` 以字符串或 `BigInt` 读出，按根规范第 4 节的边界输出数字或字符串，不先转成 `number`。`BigInt` 不能直接交给 `JSON.stringify`。
  - `JSON.stringify` 会丢掉值为 `undefined` 的字段，可空字段显式置 `null`。空列表输出 `[]`。
  - 时间输出毫秒时间戳。驱动把 `datetime` 转成 `Date` 时依赖时区设置，连接配置里显式写时区，与对照的 Java 服务一致。
- 每条路由用装饰器登记 Java 的权限码，字符串与 `@PreAuthorize` 一致，由全局守卫判定：菜单查不到就拒绝，`super_admin` 放行，免登录的接口显式标出。不用 CASL。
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
- 第一条纵切先实测三处：`bigint` 的映射（TypeORM 默认读成字符串）、MySQL `bit(1)` 列读成布尔和零值更新、时间列与时区。PostgreSQL 的 `<表名>_seq` 主键随 PostgreSQL 验收。主键生成和逻辑删除（查询加 `deleted = 0`，删除写 `deleted = 1`）都经 `framework/db` 的统一入口，各 repository 不自己处理。
- `create_time`、`update_time`、`creator`、`updater` 由应用写入。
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
- BCrypt 强度与 Java 一致。库在 bcryptjs、bcrypt、`@node-rs/bcrypt` 中选。选定的验收项是双向互认：能校验 Java 写入的 `$2a$` 哈希，Java 也能校验 Node.js 写入的哈希，目前没有实测。用异步 API，不阻塞事件循环。mock 登录只在开发配置里开启。
- Redis 键名、TTL 和租户后缀照 Java。一次性消费用 `GETDEL`。
- Redis 等待有上限（`framework/redis/redis.ts`）：关闭离线队列，断线期间命令立即失败；命令超时 1 秒并开启 `rejectInFlight`，已发出但收不到回复的命令也按时失败（该选项在 node-redis 6.4 标为实验性，升级时复核）；连接超时 2 秒。访问令牌缓存在事务提交后写入、删除，失败只记日志，签发、刷新、登出以数据库为准，Redis 故障时每条缓存命令最多多等 1 秒。守卫直接查库，不读这份缓存。验证码依赖 Redis 存取挑战，Redis 故障时验证码接口和开启验证码的登录直接失败。
- 验证码按家族做法：
  - 支持 `blockPuzzle`、`clickWord`、`pictureWord` 三种模式，默认 `blockPuzzle`，一次部署配置一种。键格式与 Java 一致。
  - 服务端逻辑在 `framework/captcha` 自实现：挑战生成、距离或坐标判定、过期、一二级票据的原子消费和登录时的二次校验。Java 基线与 AJ-Captcha 示例（含官方 Go 示例）只用来对照接口、图片格式和前端行为，`pictureWord` 按 Java 的 `PictureWordCaptchaServiceImpl`。
  - 第三方依赖只用于通用的图像合成和字体渲染。先用 `@napi-rs/canvas` 做样板（能注册随包字体），sharp 备选，在目标部署镜像上装好并核对字形后再锁定。字体随包内嵌并附许可。出图耗时实测后决定是否放到 `worker_threads`。
  - 验收覆盖三种模式的获取、校验、登录二次校验，以及失败、过期和重复提交，连接真实 Redis，并与 Vue3 的三种组件联调。

## 9. 调度、推送、文件与日志

- **调度**：任务生命周期、本地模式、执行约束（含手动触发）与集群模式按 Go 第 9 节「调度」「两种模式共用的执行约束」「集群模式」三条，Node.js 用 croner 计算下一次触发时间。Quartz 的星期编号用 croner 的对应选项处理，以 Java 生成的样本实测为准。处理器里的同步重计算会卡住事件循环上的时钟和续租，这类处理器放到 `worker_threads`。不用 `@nestjs/schedule` 的代码内定义任务，也不用 BullMQ。默认本地模式只在一个进程里调度。
- **推送**：进程内 Hub 同时承载 WebSocket 和 SSE。WebSocket 路径 `/infra/ws`，用 `ws` 实现原生协议和 JSON 消息，不用 socket.io；SSE 连接路径 `/infra/sse/connect`，用 `@Sse()` 或直接写响应流。握手用 `?token=`、按租户过滤、登出或禁用后断开、慢连接用有界队列，照 Rust 第 9 节。公告推送按 Java 的 `transport` 参数选择，两套连接分别验收。依赖里不放 MQ 的 SDK，多进程部署时 Hub 不成立。
- **文件**：`FileClient` 接口，`storage` 取值和带 `@class` 的配置 JSON 照 Java。P0 先做 DB 和 LOCAL，上传在 Express 下用 Multer 并设大小上限。外置存储的一致性照 Rust 第 7 节：先写对象再登记，登记失败补偿删除，删除幂等。
- **Excel 与外置存储客户端**：候选是 exceljs、`@aws-sdk/client-s3` 或 minio、basic-ftp、ssh2-sftp-client，都没有选。是否进 P1、何时做，在 P1 开工前按 Rust 当时已验收的范围决定（用户已确认的做法），不是 P0、P1 的开工前提。导入时任何一张工作表损坏都整体失败，解压有大小上限。
- **操作日志与 API 日志**：操作日志由 service 用普通函数生成，最外层在提交成功后入队，不用拦截器加装饰器（控制器层表达不了创建租户这类内层方法的日志）。API 访问日志用拦截器或中间件，不改写原请求体，敏感字段按 Java `ApiAccessLogFilter#SANITIZE_KEYS` 递归脱敏，应用日志只记路径，不带查询串。应用日志的 `err` 字段走 `framework/log/error-serializer.ts` 的白名单（类型、消息、错误码、调用帧、最多三层 cause），不用 pino 默认序列化器：TypeORM 的 QueryFailedError 会带出 SQL、绑定值和驱动错误，数据库错误只留 `code`、`errno`、`sqlState`；SyntaxError（请求体 `JSON.parse` 失败的原始 cause，V8 消息带出错位置前后的原文）只留出错位置；其它消息里引号内的字面量替换成 `?`；堆栈先去掉消息原文再取调用帧。`e2e/nodejs/run.sh` 用随机探针检查畸形请求体不进入三个实例的日志。
- **地区与 IP**：数据文件用 Java 同版本的 `area.csv` 和 IPv4 v2 `ip2region.xdb`。官方 javascript binding 能否读 v2 文件没有核对，先用 Java 生成的样本回归，再决定用 binding 还是自己写读取。部门子树每次查库。
- **代码生成**（P2）：模板写成 TypeScript 函数，velocity.js 只作备选试验。先迁一套前端模板和 Node.js 后端模板，生成物通过类型检查后再开放。

## 10. 测试

- 单测写成 `*.spec.ts`，跟源码放在一起。校验、数据范围计算、序列化、验证码判定这些纯逻辑不连数据库。
- 真库集成测试放在 `nodejs/` 里，连接专用的 MySQL 和 Redis，用单独的脚本运行。默认测试命令不跑它们，这时不报告它们通过。数据库不用内存替身，不指向开发库或生产库。Testcontainers 是备选。
- 覆盖要求同 Go 第 10 节：带租户的表至少一个两租户用例；数据范围覆盖五种取值；handler 测试断言 HTTP 状态、`code` 和 `msg`，至少包含一个单字段校验失败和一个无权限；事务测试覆盖提交后才派发、回滚时没有成功日志和推送。
- PostgreSQL 用例用单独的开关运行，汇报写明是否实跑。没有实跑记录不声明支持。
- E2E 按根规范第 6 节：共用的 HTTP 黑盒用例、断言和夹具在仓库根 `e2e/`（目前只有 `e2e/rust/`，共用部分尚未抽出），`e2e/nodejs/` 只放构建、白名单环境启动、就绪检查和 Node.js 专属的用例或夹具，有需要时才建。每轮独立起库。服务要能监听 `127.0.0.1` 的随机端口，并在日志里输出实际地址。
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
```

- 服务入口 `node dist/main.js`，只读环境变量，变量名与 Go、Rust 一致：`YUDAO_DATABASE_URL`（必填，`mysql://`）、`YUDAO_REDIS_URL`、`YUDAO_SERVER_ADDR`（默认 `127.0.0.1:48080`，端口 0 取随机端口，实际地址见 INFO 日志「开始监听」的 `addr`，这一行不受日志级别影响）、`YUDAO_DATABASE_MAX_OPEN_CONNS`（默认 20）、`YUDAO_TIME_ZONE`（默认 `Asia/Shanghai`）、`YUDAO_CAPTCHA_ENABLE`（默认 true，按 Spring 的布尔转换）、`YUDAO_CAPTCHA_TYPE`（`blockPuzzle` 默认、`clickWord`、`pictureWord`）、`YUDAO_CAPTCHA_WATER_MARK`（默认「芋道源码」）、`YUDAO_LOG_LEVEL`（debug/info/warn/error，不区分大小写）。
- HTTP E2E：仓库根运行 `e2e/nodejs/run.sh`（选项见 `--help`）。它先 `pnpm build`，自建并清理专用 MySQL 与 Redis 容器，用白名单环境起三个实例（三种验证码），再跑 `e2e/nodejs/test_*.py`。这几条用例从 `e2e/go` 的同名用例复制，只改了运行入口和布尔配置的解析，共用部分抽到根 `e2e/` 后改为引用。
- 真库集成与 E2E 都会起 Docker 容器，按根规范错开重型套件，先跑集成再跑 E2E。

## 12. 首版范围与待定事项

- P0：登录、刷新、登出、权限信息与菜单（第一条纵切，直接对着共用 E2E 的租户查询和登录两组），验证码（先关闭验证码打通登录，再接引擎），用户与个人资料、角色、菜单、授权、部门、岗位、字典、租户与套餐（创建租户在一个事务里），五种数据范围，参数配置，文件（DB、LOCAL），登录日志，用户与角色共 7 处操作日志。
- P1：API 访问与错误日志、通知公告与推送、站内信、Redis 监控、定时任务与执行日志、`/infra/ws` 与 `/infra/sse/connect` 长连接、`/infra/sse/close`。
- P2：地区与 IP、数据源配置、代码生成、邮件与短信、社交登录与 OAuth2 管理。
- P0 不含 S3、FTP、SFTP、Excel、邮件、短信、社交登录和 MQ 广播。外置存储与 Excel 在 P1 开工前按 Rust 当时已验收的范围决定是否纳入。
- 待定，实现到对应模块时再定，定了补进本文件：
  - Node.js 取 v26 还是 v24，NestJS 的具体版本。ESM 已确认；所选 NestJS 版本或关键依赖在 ESM 下无法工作时，改 CommonJS（测试框架随之换 Jest）要先问用户。
  - BCrypt 库；验证码图像库（样板通过后锁定）；IP 库的读取方式。
  - croner 是否最终采用，取决于与 Java 样本的对照。对照不通过时，换用哪种方案要问用户。
  - Excel、S3、FTP、SFTP 的库；ESLint 依赖方向规则的具体写法；真库集成测试的运行入口；浏览器 E2E 工具。

## 13. 与 Java 的差异

登录纵切已实现的差异（与 Go、Rust 一致的已标出）：

- 不缓存租户校验结果、OAuth2 客户端、用户角色、角色与权限菜单，每次查库，变更提交后立即生效（Java 分别缓存 1 分钟到 1 小时）。影响所有需要登录或租户的接口。
- 刷新令牌、登出只作用于令牌所属租户（同 Rust 第 9 节、Go）：跨租户刷新返回 400「无效的刷新令牌」（Java 在构建用户信息处 NPE 成 500），跨租户登出什么都不做。签发与刷新时锁住用户行复核状态，用户已停用时刷新也返回「无效的刷新令牌」。
- 登录带 `socialType` 时，账号密码通过后返回 501「功能未实现/未开启」，不绑定社交账号（同 Go 当前阶段）。
- 请求体里同名的 JSON 成员取最后一个，前一个的类型错误不报（`JSON.parse` 的行为）；Jackson 依次赋值，前一个类型不对时会报错。
- 同一字段有多条校验规则同时违规时，按装饰器里的书写顺序取第一条；Java 不保证顺序。
- 验证码二级票据用一次 `DEL` 的结果判断是否通过（Java AJ 先 `EXISTS` 再 `DEL`），并发重放只有一个请求通过。

下面是已选定、待相应模块实现后验证的做法：

- 首版不实现 Java 的部门子树缓存，每次查库。
- 调度停机期间错过的触发直接跳过，Java 默认补跑一次。集群模式的认领语义见 Go 第 9 节。
- 操作日志在事务提交后才入队。Java 在方法返回后立即异步写入，外层事务随后回滚时日志可能已经写入。
- 多个字段同时校验失败时按 DTO 字段声明顺序取第一个（第 4 节），Java 不保证顺序。
- 验证码的一级挑战与二级票据都用 `GETDEL` 原子取出（第 8 节），Java AJ-Captcha 先读后删，并发下可能多次通过。
- WebSocket 与 SSE 连接定期复核凭据，登出、禁用、令牌失效后由服务端断开（第 9 节，照 Rust 第 9 节）。Java 的 WebSocket 只在握手时校验；Java 的 SSE 在心跳时断开令牌已到期的连接，但不感知登出、禁用和撤销。这几种情形逐一对照 Java 验收。
- 外置存储登记失败时补偿删除对象（第 9 节，照 Rust 第 7 节），Java 不补偿。
