# Rust 实现规范

继承[根规范](../AGENTS.md)，这里只写 Rust 的做法。

## 1. 现状

- Cargo workspace 已建立，现有成员是 `yudao-server`、`yudao-framework`、`yudao-module-system`、`yudao-module-infra`。`yudao-framework-macros` 未建：操作日志用 `framework::operatelog` 的普通函数已能表达（见第 10 节）。检查与测试命令见第 12 节。
- 已实现：登录纵链（验证码、登录、令牌、权限信息、登出）与租户校验；system 的用户（含个人中心）、角色、菜单、权限分配、部门、岗位、字典类型与数据、租户与租户套餐、操作日志与登录日志查询；infra 的参数配置、文件与文件配置（DB、LOCAL 存储）、API 访问日志与错误日志（记录与查询）；批次 C：system 的通知公告（含 WebSocket/SSE 推送）、站内信模板/发送/消息，infra 的定时任务与执行日志（进程内单节点调度器）、Redis 监控、SSE 配置与演示发送、WebSocket 演示监听器，以及 `/infra/ws`、`/infra/sse/*` 长连接（`framework::websocket`、`framework::sse`），多实例推送的 Redis、Kafka、RabbitMQ、RocketMQ 发送器（可选 feature，见第 11 节，报文与 Java 互通）；批次 D：system 的地区树与 IP 查地区（`system::ip`、`framework::ip`，内嵌 Java 同版本 `area.csv`、`ip2region.xdb`），infra 的数据源配置（MySQL、PostgreSQL JDBC 地址真实连接校验，密码按 Java `EncryptTypeHandler` AES 加密）与代码生成（`infra::codegen`：内置 Velocity 解释器渲染 Java 原版 106 个模板，表结构读取 MySQL 与 PostgreSQL）。未实现的接口见第 13 节。
- SeaORM 启用 `sqlx-mysql` 与 `sqlx-postgres`，连接串的协议决定后端。两种库都跑过全量集成测试与 HTTP E2E（MySQL 8.4、PostgreSQL 17，见第 12 节）。
- 已确认的选型：Axum + Tower、Serde、validator、SeaORM（MySQL 与 PostgreSQL）、redis-rs、utoipa、tracing、testcontainers-rs。代码生成不用模板库，用自写的 Velocity 2.4.1 兼容子集（`infra::codegen::velocity`）；早先计划的 MiniJinja 已放弃。其它依赖没有选定，见第 13 节。
- 工具链用 `rust/rust-toolchain.toml` 锁定为 1.100.1，需要 rustup 1.23 及以上。

## 2. Workspace 与依赖方向

```text
rust/
├── Cargo.toml                  # members = ["crates/*"]
├── crates/
│   ├── yudao-server/           # main、配置、组装依赖、合并 Router
│   ├── yudao-framework/        # 跨业务能力
│   ├── yudao-module-system/
│   └── yudao-module-infra/
```

数据库初始化脚本在仓库根的 `sql/`，见根规范第 5 节。

| crate | 允许依赖的本仓库 crate |
| --- | --- |
| `yudao-server` | system、infra、framework |
| `yudao-module-system` | framework，以及 infra 的 `api` 模块 |
| `yudao-module-infra` | framework |
| `yudao-framework` | 无（第 10 节的宏 crate 建立后只依赖它） |

- framework 放跨业务能力，现有模块是 apilog、captcha、crypto、datascope、db、dict、error、excel、ip、job、json、operatelog、redis、security、sse、tenant、time、validation、web、websocket，另有私有模块 `connection`（WebSocket 与 SSE 共用的连接身份、会话表、投递规则、凭据复核）与 `message_bus`（多实例总线），新的用到时再建。业务表、业务 DTO 和业务流程留在 system 或 infra。
- framework 需要业务能力时（令牌校验、权限判定、租户校验、字典、操作日志和 API 日志的写入），在 framework 定义 trait，由 system 或 infra 实现，server 注入。
- infra 不依赖 system。system 只通过 infra 的 `api` 模块调用它，目前是参数配置、WebSocket 发送和 SSE 发送。
- 不新增顶层 crate。先用模块和 feature 隔离，有独立复用、独立发布的需要或实测的编译成本时再提出拆分。
- 命名与 util 边界（后续实现和相关模块重构时遵守）：
  - 模块名按根规范第 5 节用 Java 的领域词。system 的地区与 IP 查询模块叫 `ip`（Java `controller/admin/ip`），实体与接口仍用 Area 的词（`AreaController`、`/system/area/*`）。
  - WebSocket 与 SSE：framework 下 `websocket`、`sse` 两个独立模块，各自持有本协议的会话表与发送入口（`WebSocketMessageSender`、`SseMessageSender`，对应 Java 同名类及 `*SessionManager`）；infra 的 `websocket`、`sse` 模块放演示监听器与 SSE 接口，infra `api` 分别提供 `WebSocketSenderApi`、`SseSenderApi`，system 的公告推送只经它们发送。不对外暴露合并两种协议的类型，不把 push 当业务名；协议无关的连接工具在私有 `connection`，Redis、Kafka、RabbitMQ、RocketMQ 总线适配在私有 `message_bus`，经投递回调交回各自的会话表，两者共用。
  - util 只指纯转换助手：不持有状态、不做 I/O、不定义线格式、加密格式或权限规则。封装了这些的按能力命名成模块，不建笼统的 `util` / `common` 收纳。现有模块的归类：
    - `crypto`：Java `EncryptTypeHandler` 的字段加密格式（AES/ECB/PKCS5Padding、Base64、默认密钥），是持久化契约。
    - `json`：`JsonLong` 定义 Long 的 JSON 线格式（Java `YudaoJacksonAutoConfiguration`），是序列化契约。
    - `time`：持有进程级时区（`init_time_zone`、`time_zone`），`now` 和毫秒换算都依赖它，`JsonDateTime` 定义时间的线格式；是框架状态加序列化契约。
    - `ip`：加载并缓存内嵌的 `area.csv`、`ip2region.xdb`。Java 叫 `AreaUtils`、`IPUtils`，但带数据加载，归为数据能力，不是 util。
    - `redis`：建立连接、实现 `CaptchaStore`，是 I/O 适配。
    - `validation`：`url`、`mobile`、`email`、`length` 等判定函数是纯助手（对应 Java `ValidationUtils`），`Violations` 是校验结果收集器；归属清楚，留在 validation。
  - 只给一个模块用的助手跟着该模块走，例如 system 的 `support.rs`（`Actor`、编号集合 JSON 列读写）。跨模块复用的纯助手先放进最贴近的能力模块；确实攒出一批没有归属的纯助手时，再提出建 util。

## 3. 模块内结构

业务 crate 按功能分组。以角色为例：

```text
src/permission/role/
├── mod.rs        # 只导出本功能对外的入口
├── handler.rs    # Axum handler 与路由
├── dto.rs        # 请求与响应类型
├── service.rs    # 业务规则
└── repo.rs       # SeaORM 查询
```

- `src/entity/` 放本 crate 共用的 SeaORM entity。`error_code.rs` 放本模块错误码，数值和文案与 Java `ErrorCodeConstants` 一致。
- DTO 多了再把 `dto.rs` 拆成目录。不预先建空文件或空层。
- 默认私有。同一功能内共享用 `pub(super)`，crate 内共享用 `pub(crate)`。crate 对外只有 `router()`、`api` 模块和供 server 组装用的构造入口。
- 调用方向是 handler → service → repo。repo 不调用 service。跨功能调用走对方的 service，跨 crate 调用走对方的 `api`。
- 函数名取 Java 方法名的 snake_case 形式，例如 `createRole` 对应 `create_role`，方便对照。
- 功能目录名取 Java `controller/admin` 下的包名（如 `notify`、`job`、`ip`），Java 一个包里有多个功能时可以再分子目录（如 `permission/role`）。约束和现有不一致处见第 2 节「命名与 util 边界」；函数名按上一条。

## 4. Handler 与 DTO

- handler 只做三件事：取参、调用 service、包装响应。业务规则、数据库和 Redis 访问都不写在 handler 里。
- Axum 的类型只出现在 `handler.rs` 和 framework 的 web 模块。service 与 repo 的签名里没有 Axum 类型。
- 请求体和查询参数用 framework 的 `ValidatedJson`、`ValidatedQuery` 提取。校验失败的响应按根规范第 4 节：HTTP 200，`code` 为 400，`msg` 是「请求参数不正确:」加首个字段错误。
- Java 的跨字段校验用 validator 的 schema 函数。Java 的分组校验改在 service 里按开关显式判断。
- 每条路由带 Java 的权限码，字符串与 Java `@PreAuthorize` 里的一致。免登录的接口显式标出。
- 路由写 `#[utoipa::path]`，DTO 派生 `ToSchema`。字段说明可以后补，路径、方法和参数位置要与 Java 一致。
- JSON 请求体按 Jackson 默认的标量转换解析（`ValidatedJson` / `parse_json_body`）：先按目标 DTO 反序列化，出现类型错误时只修正出错的那个字段再重试，所以字符串字段收到的 `""` 原样保留；类型不匹配的字段收到 `""` 一律改成 null 再试，数字和布尔字符串转成数字和布尔，数字和布尔可转成字符串；其它转不了的值仍是「请求参数类型错误:字段」。Jackson 对 `Set<Long>`（`UserSaveReqVO.postIds`）收到的 `""` 会报错，所以可空集合字段上 Rust 比 Java 宽松，见第 14 节；其它类型的 Java 行为按实际字段逐个对照。前端表单常提交 `deptId: ''`，依赖这条规则。
- DTO 用 `#[serde(rename_all = "camelCase")]`，字段名与 Java VO 一致。请求和响应类型分开定义，entity 不直接作为响应返回。
- 可空字段用 `Option`，序列化为 `null`，不加 `skip_serializing_if`。
- `i64` 和日期时间用 framework 提供的统一序列化方式，各 DTO 不各写一套。状态、类型这类字段沿用 Java 的整数取值。

## 5. Service 与错误

- Service 和 Repo 默认是具体的 struct。引入 trait 只有两种情况：framework 反向调用业务（第 2 节），或者确实有多个实现，例如文件存储、WebSocket 发送器、验证码存储。
- 会失败的函数返回 `Result`。业务错误带上 Java 的错误码和文案，由 framework 的 web 模块统一转成响应。service 不构造 HTTP 响应。
- 请求处理路径上不 panic。错误用 `?` 传播，确属不变量的 `expect` 写明理由。
- 写操作先校验后落库，校验拆成 `validate_*` 函数。
- Java 没有的缓存不加。缓存名、键格式和失效时机照 Java。

## 6. Repo、租户与数据范围

- repo 函数通过参数接收实现了 `ConnectionTrait` 的连接，在连接池和事务上都能运行。repo 自己不开启也不提交事务。
- 访问带 `tenant_id` 的表时，repo 函数必须有 `TenantCtx` 参数，并通过 framework 的租户作用域入口构造查询。作用域主要靠这个查询入口的结构来保证；lint 或脚本检查是候选的补充手段，还没有选定。拿到 `TenantCtx` 却没有用在查询上，按缺陷处理。
- 每个业务 crate 有一份忽略租户的表清单，对应 Java 的 `@TenantIgnore` 实体，逐项写依据。清单之外的表默认按租户过滤。
- 临时忽略租户只能显式构造 `TenantCtx::Ignore(原因)`。切换到指定租户执行时显式构造新的 `TenantCtx`。
- 联表时每张带租户的表都加条件。更新、删除、计数和存在性检查同样适用。插入时写入 `tenant_id`。
- Redis 缓存键按 Java 的规则加租户后缀，Java `yudao.tenant.ignore-caches` 列出的缓存名不加。
- 数据范围只作用于 `system_users`（`dept_id`、`id`）和 `system_dept`（`id`）。部门条件与本人条件取并集，两者都没有时返回空。在这两个 repo 里显式拼条件，不写通用的 SQL 改写器。
- 受保护入口上缺少登录用户上下文时拒绝请求，不当作无范围限制。确有系统级或匿名例外的（如后台任务），走显式的授权路径并写明对应的 Java 位置。
- 关闭数据范围用显式参数并写明原因，对应 Java 的 `@DataPermission(enable = false)`。
- 业务 SQL 留在所属功能的 repo 里。framework 的 db 模块只放与业务表无关的通用方言辅助。

## 7. 事务

- 需要原子性的多步写入由最外层 service 使用一个 SeaORM 事务。内层 service 和 repo 共用传入的事务。写入失败用 `?` 向外返回并整体回滚。Java 方法指定了隔离级别时沿用。
- 确认事务提交成功后，最外层 service 直接清理相关缓存，再派发成功操作日志和本次写入产生的推送。回滚或提交结果不确定时不派发成功事件。P1 的独立公告推送入口直接读取已保存的公告，支持 WebSocket 和 SSE。
- 创建租户、重置密码等流程里，内层用 `framework::operatelog` 的普通函数只生成日志数据，由外层收集并在提交成功后入队。
- 普通缓存失效失败要记录，由 TTL 兜底。权限撤销、令牌失效首版以数据库为准，查询失败时拒绝授权。提交后的缓存清理、日志和在线推送失败单独记录。日志和在线推送尽力交付，进程崩溃时可能丢失。
- 首版只使用上述事务边界。出现需要局部回滚的用例时再评估 `SAVEPOINT`，出现跨用例复用或可靠投递需求时再评估提交后队列或 outbox。
- 文件元数据与存储内容（`infra::file::service` 模块说明为准）：DB 存储器的 `infra_file_content` 与 `infra_file` 同一事务写入、删除；外置存储（LOCAL、FTP、SFTP、S3）先写存储再登记，登记失败时补偿删除对象（同 `(configId, path)` 仍有在用记录时保留）；删除按文件单独事务「锁记录 → 标记删除 → 无其它在用记录时删存储 → 提交」，存储失败即回滚。DB 存储器同路径的并发上传与删除用配置行串行：上传在事务里对 `infra_file_config` 行加共享锁，删除在事务外读出配置编号、事务内先对配置行加排他锁再锁文件记录，引用检查在锁之后用普通读（`infra_file` 只有主键索引，带锁扫描会跨配置死锁）。各存储器的删除幂等，存储已删而提交失败时重试即可收敛。补偿失败、并发共享对象删除只会留下孤儿对象，不会留下指向不存在对象的记录。

## 8. 双库

- 同一份代码支持 MySQL 和 PostgreSQL，方言由连接的后端决定。
- 应用不改 schema，也不引入迁移框架。启动时只读检查所需的表和列，缺失时报错退出。数据库初始化使用仓库根 `sql/<db>/ruoyi-vue-pro.sql`，两种库都用原样的脚本验收（第 12 节）。
- 主键在 MySQL 用自增，在 PostgreSQL 先取 `<表名>_seq` 的下一个值再写入。两者都经 framework db 模块的统一入口 `db::insert`、`db::insert_many`、`db::insert_get_id`，业务代码不直接写 `nextval`，也不给表加默认值；工作区 `clippy.toml` 禁止直接调用 sea-orm 的 `EntityTrait::insert`/`insert_many` 与 `ActiveModelTrait::insert`。
- PostgreSQL 脚本里 `system_social_user`、`system_social_user_bind` 的主键是 `numeric(20,0)`（MySQL `bigint unsigned`）：插入用 `insert_get_id` 取预先分配的序列值，不经 `RETURNING` 解码；查询经 `db::dialect::signed_id_select` 把 `id` 转成有符号 `BIGINT` 读取。其余实体字段与 PostgreSQL 列类型逐一核对过（594 个字段）。
- `deleted` 在 MySQL 是 `bit(1)`，在 PostgreSQL 是 `int2`。entity 不映射这一列，查询统一加 `deleted = 0`，逻辑删除写 `deleted = 1`，都经 framework db 模块（`not_deleted`、`mark_deleted`），不在各 repo 里各自处理；两种库的全量集成测试已覆盖。
- MySQL 其余的 `bit(1)` 列在 PostgreSQL 是 `bool`，Rust 用 `bool`。`tinyint` 和 `int2` 用 `i16`。`datetime` 和 `timestamp` 用不带时区的日期时间类型。
- `create_time`、`update_time`、`creator`、`updater` 由应用写入。PostgreSQL 的脚本没有 `ON UPDATE`。
- 方言差异由 framework db 模块的通用辅助函数处理，已知的有按时间分批删除和 `FIND_IN_SET`。repo 调用这些辅助函数，表名和条件由 repo 给出。
- 字符串比较是否区分大小写，MySQL 取决于各列的排序规则，PostgreSQL 默认区分。逐列按脚本确认，与同一种库上的 Java 行为一致即可。
- repo 的测试写成同一组用例能在两种数据库上运行。实际只跑了一种就在汇报里写明。集成测试的 `tests/common` 在 PostgreSQL 下改写用例里 MySQL 风格的 SQL（`?` 占位符、反引号、`b'0'`、`CAST(… AS SIGNED)`、未写主键的 `INSERT` 补序列值并 `RETURNING id`），整数列按实际宽度读取（`get_int`）；差异较大的语句（触发器、`DATE_SUB`、`IF()`、与排序规则相关的断言）按 `is_postgres` 分别给出。HTTP E2E 的 `e2e_support.run_sql` 做同样的改写。

## 9. 认证、验证码与消息

- 访问令牌和刷新令牌用 `Uuid::new_v4().simple()` 生成，写入 `system_oauth2_access_token` 和 `system_oauth2_refresh_token`。访问令牌的 Redis 键为 `oauth2_access_token:{token}`，令牌失效判定按第 7 节以数据库为准。
- 令牌的租户语义（`system::oauth2::token`）：
  - 按令牌值识别（鉴权、刷新时查找刷新令牌）用全局查询 `TenantCtx::Ignore`，依据是 Java `selectByAccessToken`/`selectByRefreshToken` 标注 `@TenantIgnore`。原因：上传文件、积木报表等请求可能不带 `tenant-id`，令牌值本身全局唯一。
  - 刷新、登出、过期清理都属于业务消费，只在令牌所属租户内进行。请求租户与令牌租户不一致时：刷新报 400「无效的刷新令牌」，登出视为无效令牌，不删除、不清缓存、不写日志。
  - 签发（登录、刷新）在一个事务里先 `FOR SHARE` 锁住用户行并确认启用，刷新再 `FOR UPDATE` 锁住刷新令牌行，然后才写入。撤销（禁用、删除用户）先更新用户行，再 `FOR UPDATE` 删除两类令牌。登出同样先 `FOR UPDATE` 锁刷新令牌行，再带锁读取并删除该组访问令牌；签发后写 Redis 时按令牌所属租户复查访问令牌行仍在，已被并发撤销或复查报错都删掉刚写的缓存（删除失败只记日志，鉴权仍以数据库为准）。锁顺序统一为「用户行 → 刷新令牌行 → 访问令牌行」，禁用或登出提交后同组不会再有可用令牌。
  - 登出只在数据库确认删除了行之后才删 Redis 缓存、写登出日志。签发提交后写 Redis 是可恢复的副作用：失败只记警告，接口仍返回成功，鉴权回落到查库。
- 日志不记录凭据：HTTP 追踪 span 只取路径（不含查询串），鉴权日志同样只记路径；API 访问日志与错误日志的请求参数按 Java `ApiAccessLogFilter#SANITIZE_KEYS` 递归删除（`framework::apilog`）；查询串的键先去掉末尾的方括号下标再比较（`password[]`、`token[0]` 等框架能按原名取到的别名同样删除）。WebSocket/SSE 的 `?token=` 同样不进日志。含密码、令牌、密钥的配置与 DTO 不派生 `Debug`（或手写脱敏的 `Debug`，如文件存储配置）。
- API 访问日志读请求体用旁路复制（tee）：请求体照常流给 handler，旁路最多复制 1 MB 的 JSON 用于日志，超出或读取失败时日志里的请求体记为空，不吞掉、不截断原请求。全局请求体上限 32 MB（`web::MAX_REQUEST_BODY_BYTES`），超出时 JSON 接口报 400「请求体过大，请调整后重试」、上传报 400「上传文件过大，请调整后重试」。关闭访问日志的接口（Java `@ApiAccessLog(enable = false)`，如站内信未读数轮询）用 `apilog::without_access_log` 包装路由，不读请求体。
- 密码用 BCrypt，强度与 Java 一致。mock 登录只在开发配置里开启。
- 验证码支持 `blockPuzzle`、`clickWord`、`pictureWord` 三种模式，默认 `blockPuzzle`，一次部署配置一种（`YUDAO_CAPTCHA_TYPE`）。引擎和存储接口在 `framework::captcha`，Redis 存储由 `framework::redis` 适配，素材在 framework 的 `resources/captcha/`。HTTP 接口、配置和登录时的二次校验在 system。
  - 一级挑战用 `GETDEL` 原子取出，并发校验同一挑战只有一个能拿到二级票据；二级票据同样只能消费一次。键格式与 Java 一致（一级 `RUNNING:CAPTCHA:{token}`，二级 `RUNNING:CAPTCHA:second-{密文}`）；一级 token 必须是本引擎生成的 32 位小写十六进制，因此不会命中 `second-` 开头的二级键，两类键不能互相顶替。
  - 坐标按 `i64` 解析，超出图片 310×155 范围、点数不符都判失败，不会溢出。
  - 字体默认使用内嵌的 Noto Sans SC Bold / Noto Sans Bold 子集（SIL OFL 1.1，许可证随文件放在 `resources/captcha/fonts/`），最小 Linux 镜像无需系统字体。`YUDAO_CAPTCHA_FONT`、`YUDAO_CAPTCHA_PICTURE_FONT` 可指定其它字体，路径读不了时启动失败；水印含字体缺失的字形时启动告警。
- WebSocket 与 SSE 分别由 `framework::websocket::WebSocketMessageSender`、`framework::sse::SseMessageSender` 承载，server 各建一份，注入 infra（演示监听器、SSE 演示发送）并经 infra `api` 包装后注入 system（公告推送），各自启动发送器。发送器按 WebSocket、SSE 分别用 `YUDAO_WEBSOCKET_SENDER_TYPE`、`YUDAO_SSE_SENDER_TYPE` 选择（对应 `yudao.websocket.sender-type`、`yudao.sse.sender-type`，默认 `local`），多实例发送器见下面「多实例推送」。开关：`YUDAO_WEBSOCKET_ENABLE`（默认 `true`，对应 `yudao.websocket.enable`）、`YUDAO_SSE_ENABLE`（默认 `false`，对应 `yudao.sse.enable`）；路径、心跳 25 秒、重连间隔 5 秒取 Java 默认值，暂不可配。
  - 连接生命周期（`framework::websocket`、`framework::sse` 模块说明为准）：握手鉴权与 Java `getAccessToken` 一致，可用访问令牌或刷新令牌（Vue3 用刷新令牌连）；每 25 秒复核凭据，令牌过期、登出、用户禁用或删除后 WebSocket 以 4401 `TOKEN_INVALID` 关闭、SSE 发 `TOKEN_INVALID` 事件后结束；复核时数据库或 Redis 故障只记警告、保留连接。SSE 连接最长 30 分钟（Java emitter 超时）后结束，由前端重连。收到 SIGINT/SIGTERM 时 server 先调用 `SseMessageSender::shutdown`（Java `SseHeartbeatScheduler#stop` → `SseEmitterSessionManager#shutdown`）：之后的新连接 503 空响应体；每条 SSE 流经停机信号（不经发送队列）优先发出 `close: SHUTDOWN`（`reconnect=true`）后结束，队列里尚未发出的消息不再发送，正在等待的凭据复核直接放弃。流只在能继续写出时被轮询：客户端正常读取时收到 `SHUTDOWN`，客户端不读、写出受阻的连接只尽力送达。server 收到停机信号后到进程退出最多 30 秒（`main.rs` 的 `SHUTDOWN_GRACE_PERIOD`）：先等进行中的请求与连接结束，再关闭 Tokio 运行时（等 `spawn_blocking` 任务），两段共用这一个期限，到期仍未结束的请求、连接与阻塞任务随进程退出结束并记警告；没有收到停机信号时不限时。30 秒取自 Java 基线 Spring Boot 3.5.16 默认优雅停机的 `spring.lifecycle.timeout-per-shutdown-phase`，Spring 按每个生命周期阶段计时，这里是整个停机一个上限，只是近似对应。`close` 事件的 data 按 Java `SseEventEncoder#encodeClose` 的字段顺序（`reason`、`reconnect`、`message`），文案取 `SseCloseReasonEnum` 的描述（Vue3 `infra/sse` 页面直接展示）。
  - 每个连接一个 256 条的有界发送队列，队列满（慢客户端）时移除该连接，不阻塞广播；断开、替换（同 `clientId` 新连接，WebSocket 关闭码 4001）都会清理注册表。
  - SSE 的 `clientId`：空串视为未传；非空但不合法返回 HTTP 400 空响应体（Java `ResponseEntity.badRequest().build()`）。没有 `clientId` 的连接互不替换。公告推送的 `transport` 空串按默认 `websocket`（`@RequestParam(defaultValue)`）。WebSocket 不合法的 `clientId` 忽略（Java 同）。
  - 广播必须显式给出租户：`WebSocketMessageSender::send`、`SseMessageSender::send`（system 经 infra `WebSocketSenderApi::send`、`SseSenderApi::send` 调用）要求 `tenant_id`，业务方用 `TenantCtx::required_id` 取当前租户，忽略租户的上下文直接报错，不会推给全部租户。SSE 关闭时公告推送的 SSE 通道静默成功（Java `SseSenderApiImpl` 在没有发送器时直接返回），只有演示接口 `send-demo` 报 501。
  - 多实例推送（`framework::message_bus`）：`redis`、`kafka`、`rabbitmq`、`rocketmq` 发送器只发布到总线，每个实例（含发送方）订阅后按 Java 规则投递本实例的连接——指定会话（WebSocket `sessionId`、SSE `connectionId`）时只投该会话，否则按用户类型与可选的用户编号；消息带租户时只投该租户，空租户（只会来自 Java 等其它实例）不过滤租户；WebSocket 消息体没有租户时取 `tenant-id` 头（SSE 与 Java 一样只看消息体）。报文按 Java 消息类的字段与顺序：Redis 频道 `RedisWebSocketMessage`（平铺 + `headers`）、`RedisSseMessage`（`{"headers","message"}`），MQ 为平铺 JSON；Kafka、RabbitMQ 带 Spring 的 `__TypeId__`，三种 MQ 都带 `tenant-id` 头/属性；`Long` 超出 JS 安全整数时写字符串（`NumberSerializer`），读取时数字与数字字符串都接受；不合法的报文记日志后丢弃。名称默认取 Java `application.yaml`（`yudao-server-websocket`、`-consumer`、`-exchange`、`-queue`，SSE 为 `yudao-server-sse` 前缀），可用 `YUDAO_WEBSOCKET_SENDER_TOPIC`/`_CONSUMER_GROUP`/`_EXCHANGE`/`_QUEUE`（SSE 为 `YUDAO_SSE_SENDER_*`）改；地址：Redis 复用 `YUDAO_REDIS_URL`，`YUDAO_KAFKA_BOOTSTRAP_SERVERS`（默认 `localhost:9092`）、`YUDAO_RABBITMQ_URL`（默认 `amqp://guest:guest@localhost:5672/%2f`）、`YUDAO_ROCKETMQ_NAME_SERVER`（默认 `127.0.0.1:9876`）。启动时连接并订阅，失败则启动失败；订阅在启动返回前生效，断开后每秒重连（RocketMQ 由客户端重连）。
    - Redis：Pub/Sub，`PUBLISH` 失败返回系统错误。RabbitMQ：持久 Topic 交换机，每个实例声明 `{queue}-{UUID}` 持久、自动删除的队列，路由键空串，手动确认；发布通道断开后下次发送重连。Kafka（`rskafka`，纯 Rust）：主题不存在时建 1 分区；每个实例从启动时的最新位置读各分区（不加入消费组，不重放历史，见第 14 节），发送失败只记日志、接口照常成功（同 Java 捕获 `ExecutionException` 后记日志）。RocketMQ（`rocketmq-client-rust`）：同步发送（3 秒超时），广播模式消费组，消费位置存在本机 `~/.rocketmq_offsets`（环境变量 `rocketmq.client.localOffsetStoreDir` 可改），首次从最新位置开始；主题要预先建好或开启 Broker 自动建主题，消费者只在启动与定时刷新路由时发现主题。
- 定时任务处理器实现 `framework::job::JobHandler`（名称即 Java Bean 名），system 经 `job_handlers()` 提供 `tokenCleanJob`、`demoJob`，infra 自带三个日志清理任务；server 调用 `JobScheduler::start` 启动调度。内存调度以 `infra_job` 为准：启动、单个任务重新调度、「同步」都在同一把协调锁里先读库再整体替换，并发的修改/暂停/删除收敛到最后读到的状态；读库失败时保留当前调度并返回错误；「同步」会停掉库里已删除（含直接删行）的任务。处理器未注册的开启任务启动时跳过、「同步」与单个改动时照常调度（见第 14 节）。「执行一次」（`PUT /admin-api/infra/job/trigger`）由 `JobScheduler::trigger` 后台执行一次，接口不等待结果，重试次数和间隔固定传 0，失败不重试；Java 侧的依据和证据边界见 [Go 规范](../go/AGENTS.md)第 9 节「两种模式共用的执行约束」。
- Excel（`framework::excel`，`rust_xlsxwriter` 写、`calamine` 读）：导出一律写 XLSX、文件名沿用 Java 的 `.xls`，`Content-Disposition: attachment;filename=<URL 编码>`、`Content-Type: application/vnd.ms-excel;charset=UTF-8`；表头样式与列宽按 Java `DefaultStyle`/列宽策略。单元格按 Java 字段类型：Long 文本、Integer 数值、LocalDateTime 日期、null 空、字典值找不到写空串。导出接口先按分页接口校验参数，再 `PageParam::without_paging()`（`PAGE_SIZE_NONE`）查全量；路由用 `apilog::with_operate_type(.., OPERATE_TYPE_EXPORT)` 把访问日志的操作类型记为导出（5）。字典列经 framework 的 `dict::DictDataApi` trait 取数（system 实现，server 注入 infra），包含停用项。读取按表头文字匹配列、读全部工作表、跳过空行、文本按 Java `String.trim()` 去首尾空白（Fesod `autoTrim`）。任何一个工作表解析失败都整体报错，解析完成后才进入业务写库；zip 格式在解析前逐条目流式解压检查：实际解压总量上限 256 MB、单条目超过 100 KB 后压缩比不超过 100 倍（POI `ZipSecureFile`），`.xml`/`.rels` 条目按严格 XML 检查结束标签（calamine 对不匹配的结束标签宽松，Java SAX 直接失败）。生成与解析放到 `spawn_blocking`，不占异步工作线程。
- 分页、导出的筛选参数按 Java 字段类型（`Integer`）原值比较，不截断成 `i16`：超出 `tinyint` 范围的值查不到数据，与 Java SQL 一致。
- 用户导入（`system::user::import` + `UserService::import_user_list`）：`updateSupport` 取查询串与 multipart 表单字段（Spring 布尔转换），整批一个 `READ_COMMITTED` 事务；逐行失败原因的格式、「第 N 行」兜底与键覆盖保持位置都按 Java；初始密码经 infra `api::get_config_value_by_key` 读取；禁用的用户在事务内吊销令牌、提交后清缓存。
- 邮件（`system::mail`）：账号、模板、日志三张表忽略租户。发送接口按 Java 把当前管理员的邮箱（合法时）排在收件人最前，非法邮箱按 Hutool `Validator.isEmail` 静默丢弃，校验与写日志在请求内完成，模板开启时写 INIT 日志后 `tokio::spawn` 后台发送并回写 SUCCESS/FAILURE（Java Spring 事件 + `@Async`），模板关闭时只写 IGNORE；后台读不到账号时日志停在 INIT（同 Java）。正文按 Jsoup 规则处理（`scraper`/html5ever 解析，`<pre>` 改 `<div>`，完整文档保留 doctype 的 PUBLIC/SYSTEM 标识），期望值按 Jsoup 1.24.1 实测输出核对；标题替换参数后按 Java 的替换链反转义。SMTP 用 `lettre`（rustls，系统信任库 `rustls-native-certs`，`SSL_CERT_FILE` 可指定）：`sslEnable` 为隐式 TLS，只开 `starttlsEnable` 为服务端支持时升级，服务端声明 PLAIN/LOGIN 时认证；直接驱动 SMTP 连接，连接、STARTTLS、认证、投递每步按账号 `timeout`（毫秒，0 时 60 秒）限时。
- 短信（`system::sms`）：渠道、模板、日志、验证码四张表忽略租户（验证码另按签发租户绑定，见第 14 节）。五个渠道（阿里云 ACS3、腾讯云 TC3、华为云 SDK-HMAC-SHA256、七牛 HMAC-SHA1、钉钉机器人调试）在 `sms::client` 里直接用 `reqwest`（rustls，不跟随重定向，连接 10 秒、整体 30 秒）签名请求，不引入云厂商 SDK；签名函数为纯函数，单元测试的期望值来自对 Java 客户端签名逻辑的实测输出（`output/probes/sms/`）。腾讯云、华为云的 `apiKey` 为「密钥 应用编号」，按最后一个空格拆分。模板参数按模板内容出现的顺序（不去重）取值，阿里云、七牛的参数对象按 Java `LinkedHashMap`/`HashMap` 去重。发送在请求内校验并写日志（模板与渠道都开启写 INIT 后 `tokio::spawn` 后台发送并回写结果，否则写 IGNORE），后台建不出客户端时日志停在 INIT（同 Java）；客户端报错记 `api_send_code=EXCEPTION`。回调 `/system/sms/callback/{aliyun,tencent,huawei,qiniu}` 免登录、免租户。验证码（`sms::code`）：发送间隔按手机号 + 场景、每日条数按手机号（`today_index`）、IP 每日与每小时条数用与 Java 相同的 Lua 脚本在 Redis 计数（小时额度占用失败时归还当日额度），校验错误次数同样在 Redis 计数，超限报 1_002_014_006。配置 `SystemConfig::sms_code`（默认间隔 1 分钟、有效 10 分钟、每日 10 条、IP 每日 20 条/每小时 10 条、错误 5 次，验证码范围 `YUDAO_SMS_CODE_BEGIN`/`YUDAO_SMS_CODE_END`，默认 100000–999999）。`SystemConfig::sms_api_base_override` 只给集成测试用：把渠道请求改发到本地地址，保留路径、查询串与 `Host` 头，服务端配置不读取它。
- 文件存储器：DB、LOCAL、FTP（`suppaftp`，被动模式带 NAT 兜底）、SFTP（`russh` + `russh-sftp`，只支持密码认证、不校验主机指纹，与 Java 相同）、S3（`rusty-s3` 签名 + `reqwest`，rustls）。每次操作新建连接，配置改动立即生效。`/infra/file/presigned-url` 只有 S3 主配置可用（PUT 与 GET 签名 24 小时），其它存储器与 Java 一样返回 500「系统异常」。

## 10. 宏

- 目前没有宏 crate。曾规划 `#[log_record(...)]` 和 `#[derive(DiffLog)]`；首版七处操作日志用 `framework::operatelog::{OperateLog, Diff}` 普通函数实现，没有建宏。新增宏之前，先确认普通函数或泛型做不到。
- 确需新增时按下面的约束建 `crates/yudao-framework-macros`，并同步更新第 2 节：设置 `proc-macro = true`，不依赖 framework；framework 依赖它并重新导出，业务 crate 只依赖 framework。宏只做语法解析和代码生成，上下文、差异计算、队列和写库这些运行时逻辑留在 `framework::operatelog`，展开后的代码用 `::yudao_framework::` 绝对路径调用。模板或参数不合法时，给出指向原位置的编译错误。
- 操作日志的 `type`、`sub_type`、`biz_id`、`action` 已与 Java 的七处 `@LogRecord` 逐一对照，差异文案用 mzt-biz-log 默认模板（`【字段】从【旧】修改为【新】` 等，字段间以 `；` 连接）。

## 11. Cargo features

- 默认构建不包含外部消息中间件的 SDK。
- 可选集成的依赖声明为 `optional = true`，feature 用 `dep:` 启用依赖，适配器代码放在 `#[cfg(feature = "...")]` 下。已定的名称是 `ws-redis`、`mq-rabbitmq`、`mq-kafka`、`mq-rocketmq`。
- server 用同名 feature 转发给 framework。
- feature 只增加能力，不改变已有行为。任意组合都应当能编译。
- 运行时用 `yudao.websocket.sender-type` 在已编入的实现里选择，默认是 `local`。配置了没有编入的实现时，启动报错并列出可用项。
- 适配器随实际需求实现，不预先写空壳。
- 现有 feature：`ws-redis`（Redis 发送器，redis-rs 本来就是默认依赖，不引入新 SDK）、`mq-kafka`（`rskafka`，纯 Rust，只启用明文连接）、`mq-rabbitmq`（`lapin`，rustls + 系统信任库）、`mq-rocketmq`（`rocketmq-client-rust` 1.1 及其 model/protocol/runtime）。framework 与 server 同名。WebSocket 与 SSE 共用同一组 feature。
- RocketMQ 客户端类型嵌套很深：framework 在启用 `mq-rocketmq` 时把 `recursion_limit` 提到 512，发布端以 trait 对象保存，依赖 framework 的 crate 不需要再改递归上限。

## 12. 测试与验收

- 单元测试写在被测模块旁的 `#[cfg(test)]` 里。跨模块的集成测试放在 crate 的 `tests/`。E2E 在仓库根的 `e2e/rust/`，不放进 workspace。
- 校验、数据范围计算、Cron、验证码判定、字段差异、序列化这些纯逻辑，不连数据库就能测。
- repo 和依赖数据库、Redis 的 service，用真实的 MySQL、PostgreSQL 和 Redis 测试，不用内存替身代替数据库。
- 带租户的表至少有一个两租户用例。数据范围覆盖五种取值。
- handler 的测试断言 HTTP 状态、`code` 和 `msg`，至少包含一个单一字段的校验失败和一个无权限。
- 事务集成测试覆盖成功提交后才触发副作用，以及内层写入失败或外层回滚时没有成功日志和事务内推送。
- 测试数据由测试自己创建。

验收命令（在 `rust/` 下执行）：

```bash
cargo fmt --all -- --check
cargo clippy --workspace --all-targets -- -D warnings
cargo test --workspace
```

- 依赖数据库的集成测试标为 `#[ignore]`，连接 `YUDAO_TEST_DATABASE_URL` 与 `YUDAO_TEST_REDIS_URL` 指向的专用库，用 `cargo test --workspace -- --include-ignored` 运行；只跑默认命令时不报告这些测试通过。专用库用仓库根 `sql/mysql/ruoyi-vue-pro.sql` 或 `sql/postgresql/ruoyi-vue-pro.sql` 初始化（连接串分别为 `mysql://…`、`postgres://…`，同一条命令），测试会写入并删除名称以 `rust-it` 开头的租户，不要指向开发或生产库。临时起库示例（在仓库根执行，按 `docker port` 输出的端口拼连接串 `mysql://root:<密码>@127.0.0.1:<端口>/yudao`，等日志出现第二次 `ready for connections` 后再连）：

  ```bash
  docker --context desktop-linux run -d --name yudao-rs-it-<后缀> -e MYSQL_ROOT_PASSWORD=<密码> -e MYSQL_DATABASE=yudao \
    -p 127.0.0.1::3306 -v "$PWD/sql/mysql/ruoyi-vue-pro.sql:/docker-entrypoint-initdb.d/init.sql:ro" \
    mysql:8.4 --character-set-server=utf8mb4 --collation-server=utf8mb4_unicode_ci
  docker --context desktop-linux run -d --name yudao-rs-it-redis-<后缀> -p 127.0.0.1::6379 redis:7-alpine \
    redis-server --requirepass <密码>
  ```

  Redis 连接串为 `redis://:<密码>@127.0.0.1:<端口>/0`。测试用完删除这两个容器。原样 PostgreSQL 脚本的 `system_tenant_seq` 从 167 开始，而种子 `system_role` 已有 `tenant_id` 为 167～172 的「租户管理员」角色（MySQL 脚本 `AUTO_INCREMENT` 为 173，不受影响）；`tests/common` 的 `connect` 在每个测试进程第一次连接 PostgreSQL 时，把该序列推到 `system_tenant` 与所有带 `tenant_id` 列的表里已用的最大编号（只前移），测试新建的租户不再落到种子记录上，结果不随用例先后变化。根 SQL 不改。PostgreSQL 用 `postgres:17-alpine`（`-e POSTGRES_USER/POSTGRES_PASSWORD/POSTGRES_DB`，`-p 127.0.0.1::5432`），就绪后用容器内 `psql -v ON_ERROR_STOP=1` 导入 `sql/postgresql/ruoyi-vue-pro.sql`，连接串 `postgres://<用户>:<密码>@127.0.0.1:<端口>/<库名>`。
- 集成测试分布：`tests/auth.rs`（登录纵链）、`tests/captcha.rs`（含 `pictureWord` 单独配置）、`tests/token_tenant.rs`（刷新与登出只作用于令牌所属租户；禁用与并发登录/刷新竞争后旧令牌全部失效且不再签发；`visit-tenant-id` 的权限与目标校验）、`tests/token_cache_fault.rs`（Redis 写满时登录、刷新仍成功，鉴权回落到查库）、`tests/log_redaction.rs`（追踪日志与 `infra_api_access_log` 不含令牌和密码）、`tests/tenant_*.rs`、`tests/schema_check.rs`、`tests/system_admin.rs`（两租户隔离、403、单字段校验、五种数据权限、七处操作日志、禁用/删除后令牌失效、创建租户失败整体回滚、字典/参数配置/文件往返、API 访问日志）、`tests/system_menu_post.rs`（菜单：单字段校验、按钮清空组件/组件名/图标/路由、错误码 1_002_001_000～006、未传字段不更新、列表与两个精简列表的过滤和排序（名称过滤用整个返回列表断言负样本）、套餐租户普通角色只见套餐内菜单、删除先查子菜单且只删当前租户的角色菜单、批量删除逐个查子菜单失败时菜单与两个租户的授权都不动，成功后只清当前租户的授权；岗位：单字段与 `@InEnum` 校验、名称/编码重复、不存在、两租户隔离、分页（名称、编码过滤按服务端总数断言负样本）与精简列表、删除与批量删除；岗位、部门修改不带编号时按 Java 只查重（岗位名称、编码重复分别报错）后成功且不改数据）、`tests/batch_c.rs`（公告两租户隔离与 WebSocket/SSE 真实连接推送、演示监听器、站内信模板/发送/已读与隔离、定时任务校验顺序/触发/按秒调度与重试序号/暂停后停止/日志清理、`demoJob` 按租户、Redis 监控、SSE 关闭与开启两种配置）、`tests/batch_d.rs`（地区树与 IP 查询、未登录 401；数据源配置主库、403、校验、错误密码/未编入驱动（Oracle）/MySQL 与 PostgreSQL 不可达四种连接失败、真实连接测试库创建（PostgreSQL 带 `sslmode`、`currentSchema` 参数）、密文与 Java 默认密钥一致、更新/删除/批量删除）、`tests/codegen.rs`（测试库里建 50 种列类型、无主键、联合主键、大写表名、缺注释、视图与应排除表名的探测表，读取的表结构与导入结果逐字段对照 `tests/fixtures/codegen_mysql_meta.json`——Java 读取同一批 MySQL 8.4 表的实测结果；PostgreSQL 下改建 47 列的探测表（含 `jsonb`、`uuid`、`xml`、数组、枚举、带 `NOT NULL` 的域、`money`、`bit(n)`、不带精度的 `numeric`、已删除的列）及分区表、物化视图、另一 schema 的表，对照 `tests/fixtures/codegen_postgres_meta.json`（MyBatis Plus Generator 3.5.18.1 + pgjdbc 42.7.14 读取同一批 PostgreSQL 17 表的实测结果），并验证数据源 `currentSchema` 只列该 schema 的表；导入校验与整体回滚、已导入表从列表移除、分页 `createTime[0]/[1]`、详情不存在、更新的 NOT_NULL 策略与字符串布尔、主子表三种错误、预览路径与菜单 SQL 的 MySQL/PostgreSQL 分支、zip 条目与响应头、同步全量重建与排序改为 0 起后的「不存在改变」、新增字段同步、第二个数据源真实连接导入、删除与批量删除）。生成代码与 Java 逐字节一致由 `yudao-module-infra` 的 `codegen::golden_tests` 覆盖（`testdata/codegen/`：21 组表/字段夹具 × 各前端类型共 1532 个文件的 SHA-256 与 20 个错误结果，由当前 Java 源码编译的 `CodegenEngine` 生成）。需要长连接或调度器共享状态的用例用 `TestApp::serve` 在随机端口真实监听，之后的请求都走这份应用。
- 第二阶段新增：`tests/api_log_body.rs`（1.5 MB 请求体登录成功且日志请求体为空、33 MB 报 400、未读数轮询不写访问日志）、`tests/push_lifecycle.rs`（刷新令牌连 WebSocket、两租户 WS/SSE 隔离、`clientId` 空串与非法值、登出后 WS 4401 与 SSE `TOKEN_INVALID`、禁用用户、SSE 30 分钟上限以 6 秒配置验证、SSE 关闭时公告推送成功而 `send-demo` 501；`POST /infra/sse/close` 缺参 400、未知连接 `false`、同租户其他用户与其它租户 403 且连接保留、本人 `true` 后连接收到 `CLIENT_CLOSE` 结束并移出连接表；`SseMessageSender::shutdown` 后活动连接收到 `SHUTDOWN` 结束、新连接 503；WebSocket 关闭而 SSE 开启时 `/infra/ws` 不升级（404）、`get-config` 逐字段、公告的 WebSocket 推送静默成功而 SSE 照常收到）、`tests/sse_shutdown.rs`（起真实 `yudao-server` 进程并开启 SSE，两条活动连接时发 SIGTERM：连接收到 `close: SHUTDOWN`（`reconnect=true`）后结束，进程 10 秒内正常退出、不走停机期限；另一用例一条连接收到 `connected` 后不再读（接收缓冲 4 KB）并推送约 10 MB 公告让写出受阻，SIGTERM 后另一租户的连接照常收到 `SHUTDOWN` 并结束，进程等满 30 秒停机期限后 5 秒内正常退出；停机时凭据复核正在等待、发送队列已满、多线程运行时下每条流都收到 `SHUTDOWN` 且关闭数与在线连接数一致，由 `framework::sse` 的单元测试覆盖；运行时关闭共用停机期限（期限内结束的阻塞任务跑完、超期的不再等），以及信号到来时没有活动连接、排空立刻完成时同样带出截止时间，由 `yudao-server` 二进制 `main.rs` 的单元测试覆盖）、`tests/job_reconcile.rs`（8 轮并发暂停/开启/修改、删除与修改竞争、库里直接删行后「同步」停调度、未注册处理器启动跳过而「同步」后照常调度、改名撞处理器报 1_001_001_001）、`tests/file_db_concurrency.rs`（DB 存储器同路径并发上传/删除与跨配置并发删除各 20 轮，引用与内容一致且不死锁）、`tests/excel.rs`（用户与五个 infra 导出的响应头、sheet、表头、单元格类型、字典 label、不分页、超范围状态无匹配、403、访问日志操作类型 5；导入模板；导入的新增、更新、逐行失败原因与顺序、禁用后令牌失效、`updateSupport` 查询串与表单、空文件与缺少文件）、`tests/mail.rs`（账号/模板校验与唯一性、模板引用时禁止删除账号、参数解析、发送校验顺序与不写日志、明文 + AUTH 真实投递后核对 Mailpit 收件的主题/发件人/收件人/抄送/密送/HTML 与 Message-ID、密送不进邮件头、`toMail` 精确匹配、模板关闭写 IGNORE 不投递、连接失败写 FAILURE、STARTTLS 与隐式 TLS 的成功和被拒/超时，需 `YUDAO_TEST_MAILPIT_PLAIN`、`YUDAO_TEST_MAILPIT_STARTTLS`、`YUDAO_TEST_MAILPIT_TLS` 与指向临时 CA 的 `SSL_CERT_FILE`，格式见文件头）、`tests/file_storage.rs`（DB、LOCAL、FTP、SFTP、S3 公开与私有六种配置的测试上传、上传下载、预签名直传与登记、删除后对象消失；DB 登记失败整体回滚、LOCAL 登记失败补偿删除与同路径保留、共享对象删除、符号链接越界、FTP 不可达时删除回滚并可重试）。`file_storage.rs` 另需 `YUDAO_TEST_FTP_URL=ftp://用户:密码@主机:端口/可写绝对目录`、`YUDAO_TEST_SFTP_URL=sftp://用户:密码@主机:端口/可写目录`、`YUDAO_TEST_S3_URL=http://AK:SK@主机:端口`（含公开读桶 `it-public`、私有桶 `it-private`，路径风格）。临时起依赖示例：`minio/minio server /data`（再用容器内 `mc mb` 建桶、`mc anonymous set download` 设公开）、`atmoz/sftp 用户:密码:::upload`、`delfer/alpine-ftp-server`（`USERS='用户|密码'`，`MIN_PORT`/`MAX_PORT` 与宿主同号映射，`ADDRESS=127.0.0.1`），都只绑 `127.0.0.1`，用完删除。
- `tests/mail_failure_redaction.rs`：测试进程内起脚本化 SMTP，在问候、EHLO（不可解析应答）、AUTH、MAIL FROM、RCPT TO、DATA、QUIT 的回复里带随机标记，断言日志表的 `send_exception` 精确为归一化文案、TRACE 级运行日志不含标记，QUIT 失败时发送仍成功。单独成测试二进制以安装全局日志订阅者。
- `tests/sms.rs`：测试进程内起一个本地 HTTP 服务代替五个渠道，按各家规则用收到的请求独立重算签名（对不上时按该渠道的错误格式返回），覆盖渠道/模板校验、403、API 模板审核中/不通过/不存在/调用失败、编码重复、有模板时禁止删渠道；五个渠道发送成功并核对 `Host`、参数与请求体，签名错误（日志只存错误码文案）、传输中断（固定文案）与非 JSON 响应写失败日志，模板关闭写 IGNORE 且不发请求；四个回调在渠道与流水号都对上时才更新，回执早于发送结果回写（本地渠道服务挂起应答）时阿里云、腾讯云回执都先暂存、回写后自动应用，腾讯云两条在途时只应用到流水号对应的一条、此时流水号已回写的日志照常直接更新，无在途发送或渠道不符时不暂存，应用暂存回执写库失败（临时触发器）时暂存保留、渠道重推后写入并清掉；直接匹配的回调入口已有旧暂存时，测试另开连接锁住该日志行，确认回调的写库语句正在等这把锁（MySQL `performance_schema.data_lock_waits`、PostgreSQL `pg_blocking_pids`，此时暂存快照已读过）后换成较新的暂存再放行，较新值保留，Redis `MONITOR` 记录到比较删除脚本带的是旧快照、脚本内只有 `GET` 没有 `DEL`；回调写库失败（临时触发器）时暂存保留，写库成功且暂存未变时按快照删除；暂存键不是字符串（`GET` 报 WRONGTYPE）即快照读取失败时，接收结果照常写库、回调成功、该键不被删除；写库后清理失败另见单独的 `tests/sms_receipt_cleanup.rs`（Redis ACL 临时禁止 `EVAL`/`EVALSHA`，`CLIENT PAUSE WRITE` 停住暂存 `SETEX` 时回写流水号使重查命中）：三条一批的回执里暂存后重查与两条直接匹配的清理都失败，三条照常写入、回调成功，本批新写的暂存绝对过期时刻（`PEXPIRETIME`）落在回调期间 Redis `TIME` 加 10 分钟之内，已有的两条暂存保留且绝对过期时刻与回调前相同（未重写、未续期），恢复后重推按快照清理；脚本权限与暂停状态在用例结束时恢复，中途 panic 时由析构守卫恢复：解除暂停与恢复脚本权限各自新建同步连接分别尝试（连接、读写各限 3 秒），一项失败不妨碍另一项；空请求体的 400/500；日志分页、模板与日志导出（访问日志操作类型 5）；非 JSON 响应只记本地原因（模拟网关回显请求参数）；模板参数列表损坏报 500；验证码发送校验、过快、日志遮蔽验证码而渠道收到原值、认证访问日志不含验证码、登录成功与登录日志 103、重复使用、错 5 次后拒绝、找回密码后旧密码失效、改密码失败（临时触发器）时验证码不被消费且可重试、禁用用户、每日条数、IP 每小时上限及归还当日额度；另一个用例在只有一条连接的连接池上完成找回密码（验证码查询若从池里另借连接会等待超时）；`sms_code_is_bound_to_issuing_tenant` 用同一手机号在两个现场创建的租户各建管理员：A 签发的登录、找回密码验证码记 A 的租户编号，在 B 使用报 1_002_014_000 且不占错误次数、不认领、B 的密码不变，A 照常登录与找回密码；B 签发后 A 不能用 B 的验证码；`tenant_id` 为 0 的旧行在两个租户都不通过；发送间隔、每日条数与 IP 当日额度跨租户累计。依赖日期、小时的断言（每日条数、IP 当日与每小时额度）先等到所需的时间窗落在服务时区的同一天（同一小时）内，挪动验证码创建时间按服务时钟写绝对值，IP 当日计数按该 IP 各日期的键求和，跨零点、整点运行结果不变（临近零点时最多等约 4 分钟）。真实云厂商账号未参与。
- `tests/social.rs`：测试进程内起一个本地 HTTP 服务代替钉钉（新版）、企业微信、微信公众号、微信小程序（`SystemConfig::social_api_base_override`，`Host` 头保留原域名），校验凭据、授权码、令牌与 `user_ticket`；覆盖社交客户端校验、403、唯一、跨租户、修改与删除；九个平台的授权地址（与 JustAuth 逐字符一致）、state 写 Redis 24 小时、未配置/未开启/支付宝不支持/回调地址非法/小程序 500；state 不存在、state 用过一次后同一 code + state 再登录被拒且不请求平台、另一租户（钉钉）与本租户另一平台（企业微信）生成的 state 在本租户钉钉登录都被拒、Redis 中仍存在，其中另一租户的 state 回到生成它的租户钉钉登录成功并被消费（企业微信的 state 只核对仍存在，未用原平台登录），state 值里的用户类型改为会员（1）或客户端编号改为另一个时同样被拒、不消耗、不请求平台，改回后可用一次、同一 state 并发登录只有一个通过、Gitee 登录时回调地址为空、钉钉令牌错误与无用户标识、企业微信凭据错误（只给本地文案与错误码）、无 `UserId`、公众号 `snsapi_base` 不取用户信息（原始数据为 fastjson 风格的令牌）、小程序忽略 state；社交登录未绑定后接续记录（键不含明文、10 分钟）在密码错误时保留、密码正确时取用并绑定且不再请求平台、只能用一次、记录只有社交用户编号与 64 位十六进制指纹（不含凭据），同一客户端原地换密钥或只改应用编号后作废、没有指纹的旧记录作废（都报「社交平台配置已变更，请重新授权」，不请求平台、不绑定），只改名称时仍有效且不再请求平台；库里不存令牌、授权码与 state，原始数据不含令牌与 `session_key`；新授权码按 openid 更新、绑定替换与改绑、绑定插入失败（临时触发器）时整体回滚且原绑定保留、社交登录与登录日志 101、禁用与已删除用户、账号密码登录时直接换码绑定；两个租户同一平台用户各自保存与绑定、另一租户的接续记录在本租户取不到、访问另一租户时本人的绑定/列表/解绑仍在自己的租户；授权码与 state 超长在请求平台前拒绝；传入本人未绑定的社交身份解绑不影响实际绑定；解绑、绑定列表、社交用户分页与详情（库里写入 Java 风格的完整令牌后接口仍不返回）；超长昵称截断；绑定、社交登录与账号密码登录的访问日志不含授权码与 state，结果文案不含平台错误原文；平台不可达时只返回本地文案。真实平台账号未参与。
- 多实例推送：`framework::message_bus` 的单元测试把 8 种报文（WebSocket/SSE × Redis/MQ 外层 × 普通/超过 JS 安全整数的 `userId`）与 `message_bus/fixtures/` 逐字节比较，夹具由 9be291b8 的消息类源码（`RedisWebSocketMessage`、`RedisSseMessage`、`KafkaWebSocketMessage`、`SseMessage` 等）编译后用 Spring 风格 `ObjectMapper`（含 `NumberSerializer`）离线生成，同一探针反序列化 Rust 报文也通过；另测空租户回退租户头（`websocket_falls_back_to_tenant_header`）、非法报文（`rejects_malformed_payloads`）。投递规则（指定会话、用户、用户类型、空租户）在各协议模块的单元测试：`framework::websocket` 的 `send_filters_by_user_and_tenant`、`bus_messages_follow_java_targeting`，`framework::sse` 的 `bus_message_targets_connection`。`tests/push_cluster.rs`（`--features ws-redis`）起两个共用 Redis 的应用实例：公告 WebSocket/SSE 与演示消息跨实例到达、租户隔离、总线报文形状，用原始 Redis 连接注入 Java 形状的报文（空租户回退 `headers`、系统级广播、Tomcat 风格的 `sessionId`、非法报文、SSE `connectionId`），`CLIENT KILL TYPE pubsub` 后订阅自动恢复；另一个用例两种协议各选发送器（WebSocket `local`、SSE `redis`）：WebSocket 只到发起实例、不发布到总线，SSE 公告与演示消息跨实例到达，两个用例共用旁听连接因而串行执行。三种 MQ 的两实例测试在 framework 单元测试里（`#[ignore]`，带 feature 运行）：`rabbitmq_sender_spans_instances`（`YUDAO_TEST_RABBITMQ_URL`；另给 `YUDAO_TEST_RABBITMQ_CONTAINER` 时用 `rabbitmqctl close_all_connections` 断开后验证恢复）、`kafka_sender_spans_instances`（`YUDAO_TEST_KAFKA_BOOTSTRAP_SERVERS`）、`rocketmq_sender_spans_instances`（`YUDAO_TEST_ROCKETMQ_NAME_SERVER`；给 `YUDAO_TEST_ROCKETMQ_BROKER_CONTAINER`、`YUDAO_TEST_ROCKETMQ_INNER_NAME_SERVER` 时先在容器里用 `mqadmin updateTopic` 建主题，先预热到订阅生效），都覆盖跨实例 WebSocket/SSE、租户隔离，并按 Spring 的头/属性注入 Java 报文。本地依赖示例：`rabbitmq:4.2-alpine`、`apache/kafka:4.1.1`（KRaft 单节点）、RocketMQ 5.x 的 namesrv + broker（`brokerIP1=127.0.0.1`，监听端口与宿主同号映射；宿主磁盘使用率超过 Broker 的写入水位时用 tmpfs 作 store），都只绑 `127.0.0.1`，用完删除。真实 Java 实例与 Rust 实例共用总线的联调未做。

- HTTP E2E 在仓库根运行 `e2e/rust/run.sh`（先 `cargo build -p yudao-server`，选项见 `--help`）。它自建并清理专用数据库（`--db mysql|postgresql`，默认 MySQL，分别用仓库根两份脚本初始化）与 Redis 容器，不读取 `YUDAO_TEST_*`，与上面的集成测试库互不影响。服务和用例进程都用 `env -i` 白名单环境启动，服务监听 `127.0.0.1:0`，脚本从服务日志的「开始监听」行取实际端口；Redis 密码写在本轮目录（权限 700）的配置文件里挂载，不出现在命令行。用例不依赖种子账号：`e2e_support.root_admin()` 每次运行现场创建系统租户与超级管理员，日志断言按本轮的用户、租户精确查询。`test_auth_login.py` 覆盖登录、刷新、登出（重复与无效登出不写日志）、刷新与登出只作用于所属租户、跨租户令牌被拒、`visit-tenant-id`，以及验证码错点、重放、一二级键不能互换和 8 线程并发校验只发一张票据。`test_system_admin.py` 覆盖租户套餐 → 建租户 → 新租户管理员建部门/用户/角色并分配菜单与数据权限 → 跨租户隔离 → 操作日志 → 禁用后令牌失效，以及文件配置、上传、下载、删除和 API 访问日志。`test_batch_c.py` 用标准库套接字实现最小 WebSocket 客户端与 SSE 读取，覆盖公告推送、演示消息、站内信、定时任务触发与日志、Redis 监控、SSE；默认运行验证 SSE 关闭（501），再以 `--server-env YUDAO_SSE_ENABLE=true` 运行一次验证真实 SSE 连接；另加 `YUDAO_WEBSOCKET_ENABLE=false` 时 WebSocket 用例改为验证不升级与推送静默成功，`get-config` 的 `websocketEnabled` 随开关断言，SSE 用例照常运行。`test_batch_d.py` 覆盖地区树、IP 查询，以及用本轮库的账号真实连接创建、更新、删除数据源配置（密文与 openssl 按 Java 默认密钥加密的结果比对）。`test_file_storage.py` 经 HTTP 覆盖 FTP、SFTP 的测试上传、上传下载与删除，S3 私有桶的后端上传、预签名直传、登记与删除；外置服务由调用方用 `E2E_FTP_URL`、`E2E_SFTP_URL`、`E2E_S3_URL` 提供（格式同上，只传给用例进程），未提供时跳过并注明原因。`test_excel.py` 用标准库解析下载的 xlsx（sheet 名、表头、单元格类型），覆盖用户与五个 infra 导出、导入模板，以及构造 xlsx 上传导入（新增、第 N 行失败、不支持更新时账号已存在、第二个工作表损坏时整体失败且不写库）。`test_mail.py` 覆盖邮件账号/模板校验、编码唯一、模板引用时禁止删除账号、精简列表只要求登录；调用方用 `E2E_MAILPIT_URL` 提供明文 + AUTH 的 Mailpit 时，再经真实 SMTP 投递并用 Mailpit API 核对收件、`toMail` 精确匹配与模板关闭写 IGNORE。`test_sms.py` 不访问云厂商：只用不联网校验模板的「调试(钉钉)」与华为云渠道，发送前关闭渠道（日志 IGNORE），覆盖渠道/模板校验与唯一、API 模板格式错误、日志分页与两个导出、免登录回调流水号不符不改日志、403 与精简列表；验证码用例先关闭种子渠道 4（结束时恢复），从本轮库读验证码，覆盖发送过快、短信日志遮蔽验证码、短信登录与登录日志 103、重复使用、开启验证码时找回密码须先过滑块、重置后旧密码失效、认证访问日志不含验证码。`test_codegen.py` 在本轮库建探测表，覆盖数据库表列表的排除与排序、导入（字段推导对照同一份 Java 实测夹具）、校验回滚、修改生成配置、预览、下载 zip（条目与预览逐个一致）、主子表预览、同步与删除。`test_social.py` 不访问社交平台：覆盖社交客户端校验与增删改查、钉钉与 Gitee 授权地址及 Redis state、未配置/未开启/回调地址非法/小程序 500、state 不存在与 Gitee 登录被拒、账号密码登录带未配置平台时失败、解绑不存在、空的绑定列表与社交用户分页。`test_push_cluster.py` 只在 `--instances 2`（同库同 Redis 再起一个实例，地址经 `E2E_BASE_URL_2` 传入）时运行，两种协议按各自的发送器判断：WebSocket 发送器不是 `local` 时实例 1 发起的公告与演示消息到达实例 2 的 WebSocket，是 `local` 时只到实例 1、实例 2 收不到；SSE 开启且发送器不是 `local` 时 `send-demo` 到达实例 2 的 SSE（如只给 `YUDAO_SSE_SENDER_TYPE=redis` 即 WebSocket 本地 + SSE 走 Redis）；服务按发送器带上对应 feature 构建（如 `--features ws-redis`），MQ 地址用 `--server-env YUDAO_RABBITMQ_URL=…` 等传入。
- Vue3 浏览器验收：Rust 服务连接集成测试的专用库（`YUDAO_CAPTCHA_ENABLE=false`），前端用 Node 22.22+/24 以 `VITE_BASE_URL=http://127.0.0.1:<服务端口> VITE_APP_CAPTCHA_ENABLE=false` 启动 `vite --mode env.local`，用 Playwright 包装器登录并逐页检查，截图放 `output/playwright/`。批次 C 的页面：`/system/messages/notice`（推送弹窗）、`/infra/websocket`、`/infra/sse`（服务需 `YUDAO_SSE_ENABLE=true`）、`/infra/job` 与调度日志、`/infra/monitors/redis`、`/system/messages/notify/notify-template`（测试发送）与顶栏站内信。批次 D 的页面：`/system/area`（地区树、IP 查询弹窗）、`/infra/data-source-config`（主库行、错误密码提示、新增/编辑/删除）。短信：`/system/messages/sms/sms-channel`（新增，回调 URL 校验提示）、`sms-template`（新增、测试发送、导出）、`sms-log`（详情、导出），登录页「手机登录」与「忘记密码」——先在专用库关闭种子渠道 4 与测试渠道，使发送只记 IGNORE、不出网，验证码从库里读，结束后恢复库内数据。验证码另跑一轮：服务开启验证码（默认 `blockPuzzle`），前端 `VITE_APP_CAPTCHA_ENABLE=true`，用 Playwright 的 `mousedown`/`mousemove`/`mouseup` 真实拖动滑块完成登录；顶栏租户下拉验证 `visit-tenant-id`。
- 改到可选 feature 下的代码时，带上该 feature 再跑一遍 clippy 和 test。
- 改动依赖后，用 `cargo tree` 确认默认构建没有带进外部中间件的 SDK。
- 用 `#[allow(...)]` 关掉 clippy 警告时写明原因。
- 汇报按根规范第 7 节，并写明测试实际连接的数据库。

## 13. 首版范围与待定事项

- 先验 Vue3 Element Plus。Rust 独立运行，首发单节点。MySQL 与 PostgreSQL 都通过了同一批集成测试与 HTTP E2E（MySQL 8.4、PostgreSQL 17）；其它版本与 PostgreSQL 兼容的国产库未验证，Vue3 浏览器验收只在 MySQL 上做过。
- 多实例调度不在首版。确有多实例部署需求时，按家族数据库认领协议（[Go 规范](../go/AGENTS.md)第 9 节「集群模式」）新增集群模式，现有的单实例调度保留为默认；`family_job_lease` 的建表脚本随实现放进 `sql/family/<db>/`。
- P0 验收用户与角色的 7 处操作日志。P1 的公告推送 `notice-push` 支持 WebSocket 和 SSE，按 Java 的 `transport` 选择，分别验收两套连接与投递。
- 地区与 IP 已随批次 D 实现（第 1 节），只读 IPv4 的 v2 XDB，IPv6 的处理见第 14 节。
- 已编入并在用的依赖：Cron（`croner`）、文件存储（`rusty-s3` + `reqwest`、`suppaftp`、`russh` + `russh-sftp`，均为默认编入的纯 Rust 实现）、Excel（`rust_xlsxwriter`、`calamine`）、邮件（`lettre`）；可选 feature 下的推送 MQ SDK（`rskafka`、`lapin`、`rocketmq-client-rust`，见第 11 节）。仍待定：浏览器 E2E 工具、MSRV。
- WebSocket/SSE 的多实例发送器（Redis、Kafka、RabbitMQ、RocketMQ）已按第 11 节实现为可选 feature，默认构建与首发单节点仍只用进程内发送。验收为本地独立依赖上的两个 Rust 实例（见第 12 节）与 Java 消息类的离线报文对照；Java 与 Rust 实例共用同一总线的实机联调、TLS/SASL 的 Kafka、云上托管的 MQ 未验证。
- 待登记（产品环境语义，未改）：用根 SQL 原样初始化 PostgreSQL 后，第一次经接口新建的租户取到 `system_tenant_seq` 的 167，种子里该编号已有「租户管理员」角色，创建租户报 1_002_002_001「已经存在名为【租户管理员】的角色」，直到序列越过 172（集成测试里已复现）；Java 同一脚本用同一序列（`@KeySequence`），按源码推断同样如此，未经 Java 服务实测。MySQL 不受影响。部署时可先把该序列推到已用的最大租户编号之后；是否修正根 SQL 由协调者决定。HTTP E2E 的 `e2e/rust/run.sh --db postgresql` 在导入脚本后同样把该序列推过已用的最大租户编号（集成测试见第 12 节），用例先后不再影响结果。
- 社交登录已实现（见第 14 节差异），微信公众号 JS-SDK 签名、小程序手机号/小程序码/订阅消息/发货信息等微信 API 与 `send-subscribe-message` 测试接口不在首版范围。认证的 `register`（注册）与扫码登录接口不在首版范围。

## 14. 与 Java 的差异

- 调度以 `infra_job` 为定义来源，只运行一个调度实例，不读写 `qrtz_*`。停机期间错过的触发直接跳过，Java 默认补跑一次。
- 操作日志在事务提交后才入队。Java 在方法返回后立即异步写入，外层事务随后回滚时日志可能已经写入。
- IP 查询只读取 IPv4 的 v2 XDB。IPv6 地址按 ip2region 2.7.0 `checkIP` 的规则报不合法（系统异常）。输入按 Java `String.trim`（只去首尾 ≤ U+0020 的字符，U+00A0、U+2003 等保留后报不合法）和 `Integer.parseInt`（接受 BMP 十进制数字，如阿拉伯、全角数字；符号、`int` 溢出、负数段按 `long` 移位均同 Java）处理，与 JDK 17、21 + ip2region 2.7.0 读同一 XDB 的库级差分逐条一致（含异常文案），未经 Java 服务的 HTTP 层对照。十进制数字表固定为 JDK 17 的 37 段（JDK 21 相同），Java 换用 Unicode 版本更新的 JDK 新增的数字不跟随。
- 数据源配置：连接校验只编入 MySQL 与 PostgreSQL 驱动，只有 `jdbc:mysql://`、`jdbc:postgresql://` 地址能通过，其它数据库的地址一律报 1_001_007_001；超时 5 秒。JDBC 参数驱动大多不识别：MySQL 的（如 `useSSL`）全部丢弃、按默认连接；PostgreSQL 只保留 `sslmode`，`currentSchema` 转成 `options=-c search_path=…`（值里的空白与反斜杠转义，只作为这一项设置），其余丢弃。主库（编号 0）取 `YUDAO_DATABASE_URL` 按 URL 结构解析后转写成 JDBC 形式展示，只含主机、端口、库名和白名单参数（`ssl-mode`、`sslmode`、`charset`、`collation`、`timezone`、`application_name`），密码与其它参数不展示，非 MySQL/PostgreSQL 或解析失败时不列主库；Java 取 `spring.datasource.dynamic` 的 primary，原样展示其 JDBC 地址。保存的配置只用于展示和代码生成选择，本服务不会切换到这些数据源（Java 同样只在代码生成里使用）。加密密钥 `YUDAO_ENCRYPTOR_PASSWORD`，默认与 Java `mybatis-plus.encryptor.password` 相同。
- 代码生成：
  - 模板引擎是内置的 Velocity 2.4.1 子集解释器（`codegen::velocity`），覆盖模板实际用到的指令、引用、方法与默认的 `space.gobbling=lines`，语义按 Velocity 实测结果对齐；模板随二进制编入。golden 夹具外的模板组合（例如手工改出的非法 `templateType`/`scene`）报错文案与 Java 不同，同为系统异常。
  - 表结构只支持 MySQL 与 PostgreSQL。MySQL 经 `information_schema` 读取，JDBC 类型名按 Connector/J（`tinyInt1isBit`、`yearIsDateType` 默认开启）换算，`tinyint(1)`/`bool` 为 `BIT`、`float` 为 `REAL`、`json` 为 `LONGVARCHAR`、`year` 为 `DATE`、`enum`/`set` 为 `CHAR`，与 Java 在 MySQL 8.4 上的实测一致。PostgreSQL 经 `pg_catalog` 读取连接当前 schema（`current_schema()`）的普通表与分区表（含分区，不含视图、物化视图），类型名按 pgjdbc 42.7 `getColumns` 换算：`bool`/`bit(n)` 为 `BIT`（长度 1/n）、`text`/`name`/枚举为 `VARCHAR`、`timestamptz`/`timetz` 为 `TIMESTAMP`/`TIME`、`bytea` 为 `BINARY`、`oid` 为 `BIGINT`、`money` 为 `DOUBLE`、`xml` 为 `SQLXML`、数组为 `ARRAY`、域为 `DISTINCT`（非空含域上的 `NOT NULL`）、复合类型为 `STRUCT`、其余为 `OTHER`，不带精度的 `numeric` 长度为 0（Java 类型 `Short`），与 Java 在 PostgreSQL 17 上的实测一致。其它数据库读取表结构报系统异常（Java 经 JDBC 支持各数据库）；生成代码只用数据源地址判断数据库类型，按 MyBatis Plus `JdbcUtils.getDbType` 的识别顺序，各数据库的菜单 SQL 分支都可以生成。
  - 其它数据源每次请求解密密码后临时连接（超时 5 秒），JDBC 参数按上面数据源配置的规则转换；数据源不存在为系统异常（同 Java `Assert.notNull`）。
  - 主子表的子表按编号排序（Java 查询没有 `ORDER BY`）。`delete-list` 的 `tableIds` 为空串时不做任何事（Java 生成 `IN ()` 报 SQL 错误）。导入时登录用户没有昵称报系统异常（Java 插入非空列失败）。
  - `yudao.codegen.*` 取 Java `application.yaml` 的默认值（基础包 `cn.iocoder.yudao`、前端类型 20、VO 类型 10、批量删除开、单测与导入关），暂不能经环境变量修改（`InfraCtx::with_codegen` 可在组装时替换）。
  - 契约 `output/contracts/codegen.md` 里 hutool `toSymbolCase("ABCDef")` 的示例 `abc_def` 有误，hutool 5.8.48 实际为 `ABC_def`，Rust 按实际结果。
- 缓存：没有实现 Java 的 `dept_children_ids`、`role`、`permission_menu_ids`、`menu_role_ids` 等缓存，权限、角色、部门子树每次查库；文件存储器客户端不缓存（Java Guava 10 秒刷新），配置改动立即生效；`validTenant` 不缓存。
- 跨租户访问（`visit-tenant-id`）：与 Java `TenantVisitContextInterceptor` 相同，要求本人有 `system:tenant:visit` 权限（否则 403「您无权切换租户」），访问期间跳过功能权限与数据权限判定。Rust 额外校验目标租户：不存在、禁用、过期分别按 `validTenant` 报 1_002_015_000/001/002，Java 不校验目标。Vue3 选中无效租户后，除 `/system/auth/**`、`/system/user/profile/**` 外的请求（含租户下拉列表）都会报错；点下拉框的清除按钮或退出登录即可恢复（2026-12-05 用 Vue3 实测：过期租户 121 被拒，清除后选有效租户 166 正常列出其用户）。
- 跨租户刷新令牌：Java 在 `buildUserInfo` 取不到用户而 NPE（500），Rust 报 400「无效的刷新令牌」且不改动令牌。
- 操作日志的差异字段按 Java 属性名排序输出，Java 的实际顺序未逐一对照。
- API 日志：`operate_module`、`operate_name` 为空（Java 取 `@Operation` 注解）；错误日志没有 Java 的异常类、文件、方法、行号，只记录异常名、消息、根因和 Rust 错误链；`trace_id` 为空。
- `@URL` 校验按协议前缀近似。`AdminUserProfileUpdateMessage` 事件没有发布。删除用户时不删除其 OAuth2 授权码。
- 文件类型识别用 `infer`（魔数）、少量 HTML/SVG/XML 文本嗅探和 `mime_guess`（文件名）近似 Apache Tika，类型名归一到 Tika 的规范名；少见格式可能与 Java 不同。上传整体读入内存（上限 32 MB），Java 边读边写。
- 多个校验同时失败时，按字段名排序取第一个（Java 顺序不确定）。`framework::validation::Violations` 保留同一字段的全部违规；HTTP 校验失败只返回一条（按字段名排序的第一个字段的第一条）。用户导入的逐行原因列出全部违规，按 `UserSaveReqVO` 字段声明顺序、同字段按注解顺序拼接（Java 为 `HashSet` 顺序，不确定）。
- JSON 请求体的空串回退比 Java 宽松：`parse_json_body` 把类型不匹配字段上的 `""` 一律改成 null 再试，可空的集合、数组字段（如 `Option<Vec<i64>>`）收到 `""` 会被当成 null 接受；Java（Jackson 2.21.4 默认）对 `Set<Long>`（`UserSaveReqVO.postIds`）收到的 `""` 报类型错误；其它集合、数组类型的 Java 行为没有逐一核对（`byte[]`、`char[]` 在 Java 里得到空数组）。当前实现保持不变，其它语言不照搬。
- Excel 导入：解压总量 256 MB 上限是 Rust 额外加的（Java 只有 POI 压缩比检查）；`docProps` 等非工作表的 XML 条目损坏也整体失败。
- 用户导入：缺少 `file` 部件报 400「请求参数缺失:file」（Java `MissingServletRequestPartException` 落到默认处理，返回 500）。Java 按数据权限查同名账号，查不到就插入，可能在数据权限外造出重名账号；Rust 在数据权限内查不到时再忽略数据权限查一次，存在则记该行「用户账号已经存在」、不插入也不越权更新。
- 验证码：一级挑战与二级票据都用 `GETDEL` 原子取出（Java AJ-Captcha 先读后删，并发下可能多次通过）；坐标越界、点数不符、非生成格式的 token 直接判失败；字体内嵌 Noto 子集（Java 用 JDK 自带字体与 AJ-Captcha 资源）。
- 定时任务：进程内调度，每个开启的任务一个 tokio 任务，同一处理器串行（对应 `@DisallowConcurrentExecution`）。处理器未在本服务注册的开启任务：「同步」和单个任务的修改、开启与 Java 一样照常调度，到点写失败日志并重试；启动时跳过并记警告——Java 启动只恢复 Quartz 存储（`qrtz_*`）里已有的任务，全新种子库什么都不跑，而根 SQL 的 `infra_job` 有四个开启的其它模块任务（如每 5 秒的 `ai2IndexJob`）。修改任务时处理器名改成其它在用任务的处理器名报 1_001_001_001（Java `updateJob` 不校验，Vue3 编辑时处理器名只读）。「同步」按库对齐并停掉已删除的任务，Java 删除后重建全部 Quartz 任务。处理器名只在注册表里查找，Java 的「Bean 类型不正确」（1_001_001_007）不会出现，一律报 1_001_001_006。`monitor_timeout` 只存取不生效（Java 同样未使用）。失败日志的 `result` 是 Rust 错误文案（Java 为 `异常类名: 消息`），超过 4000 字符截断。表达式永不触发（如过去的年份）时创建成功但不调度，Java 由 Quartz 抛异常回滚。CRON 解析用 `croner` 的 Quartz 兼容模式，个别边角语法以它为准。
- `demoJob`：各租户顺序执行（Java 并行）；没有租户时结果为空串（Java 为 null）。
- 邮件：不实现 Java 的 `mail_account:{id}`、`mail_template:{code}` 缓存，每次查库，修改立即生效。超时按「连接、STARTTLS、认证、投递」每步限时（Java `mail.smtp.timeout` 是单次读超时、连接不限时），`timeout` 为 0 时每步 60 秒兜底（Java 不限制，服务端不响应时后台线程永久挂起）。TLS 校验证书链与主机名（JavaMail 默认不校验主机名）。`send_exception` 与运行日志只记「本地阶段 + 归一化原因 + 数值应答码」，如 `SMTP 投递失败：服务器永久拒绝，应答码 550`、`SMTP 连接失败：服务器应答无法解析`、`SMTP 认证超时（5000 毫秒）`，不含服务端回复原文与底层错误链（Java 为 `根因异常类名: 消息`，消息里带服务端回复原文）；QUIT 失败只记同样格式的调试日志。`Message-ID` 为 `<随机串@发件邮箱域名>`（JavaMail 为 `<哈希.序号.毫秒@本机名>`）。正文 HTML 中布尔属性写作 `disabled=""`（Jsoup 为 `disabled`）。参数为对象、数组时用 JSON 文本（同站内信）。查询管理员本人邮箱时按租户读取、不套数据权限（Java `getUser` 走数据权限拦截，本人通常在范围内）。
- 短信：
  - 不实现 Java 的 `sms_template:{code}` 缓存与渠道客户端缓存，每次查库并新建客户端，修改立即生效。渠道请求不跟随重定向，连接 10 秒、整体 30 秒超时（Hutool `HttpUtil` 默认不限时）。
  - 回调只更新渠道编码与 `api_serial_no` 都匹配的日志（报文带日志编号时再比对编号）；Java 按报文里的日志编号直接更新，不核对渠道与流水号。缺少流水号或对不上的结果记警告后跳过，接口仍返回成功；报文本身不合法时报系统异常。每条回执一次查询取日志当前状态（带日志编号时按编号取；腾讯云没有日志编号，同一条查询取该渠道流水号相同的日志或任一在途日志，流水号相同的优先，多条在途不报错），更新时再以渠道编码与流水号为条件。回执早于发送结果回写时不丢弃、也不依赖渠道重推（华为云、七牛云的重推规则未核实）：能确认属于在途发送的（带日志编号时该日志同渠道、INIT 且没有流水号；腾讯云回执没有日志编号，要求该渠道存在这样的在途日志）按「渠道 + 流水号」暂存到 Redis `sms_receive_pending:{渠道编码}:{流水号}`（10 分钟），接口照常返回成功；发送任务回写流水号后读取并应用（只在日志还没有接收结果时写入，不覆盖期间直接写入的回执），写库成功后按值比较删除暂存（Lua），不删掉期间写入的较新回执；直接匹配的回调同样在写库前读取暂存快照，写库确实更新后才按快照比较删除，期间写入的较新暂存保留到过期；快照只用于清理，读取失败时只记本地文案的警告，照常写库、不清理暂存；回调侧（直接匹配与暂存后重查命中）写库成功后的比较删除失败同样只记固定阶段与错误种类（不带原始错误），暂存留到过期，同一批其余回执照常处理，写库或暂存写入本身失败仍报系统异常并中止该批（Java 逐条更新、失败即抛出，没有暂存）；回执侧暂存后再查一次日志，两侧先写后查、重复应用写入同样的值。发送任务应用暂存回执时写库失败，暂存保留到过期，渠道重推同一回执时直接写入并清掉暂存，本地不另外重试。Java 直接按报文里的日志编号更新、不等发送结果；腾讯云回执没有日志编号，Java 按 `api_serial_no` 查日志，回执早于发送结果回写时查不到而丢弃。应答与 Java 相同，都是 `CommonResult`：阿里云国内文档以 HTTP 200 为成功；腾讯云文档要求的 `{"result":0,"errmsg":"OK"}` Java 与 Rust 都未实现。发送用写日志时读到的渠道配置建客户端，日志的渠道编码也取自这一份（Java 取模板冗余的 `channel_code`，后台任务里再按渠道编号重读配置，渠道改编码后模板未重存时两者不一致）。华为云、七牛回调空请求体报 400「请求参数类型错误: request body 缺失」（同 Java `@RequestBody String`），阿里云、腾讯云空请求体报文解析失败（同 Java）；请求体超过 32 MB 报 400「请求体过大，请调整后重试」。
  - 后台发送任务不随停机等待：停机时尚未回写的发送日志停在 INIT（Java `@Async` 线程池同样不保证）。
  - 认证验证码（`send-sms-code` 发出的短信）在日志的 `template_content`、`template_params` 里遮蔽为 `******`，渠道收到原值；认证接口（`/system/auth/*` 免登录组）的访问、错误日志另外删除 `code`、`socialCode` 字段。Java 两处都原样记录，持有短信日志或 API 日志查询权限即可读到有效验证码。管理端「测试发送」不遮蔽（同 Java）。
  - 七牛查询模板时模板编号作为路径段做百分号编码；腾讯云、七牛查询模板失败时返回厂商的错误码与消息（Java 取不到字段时报 NPE）。发送成功时钉钉的 `api_send_msg` 读 `errmsg`（Java 读 `errorMsg`，恒为 null）。
  - 渠道返回业务失败时，日志的 `api_send_msg` 只存按错误码生成的固定文案「渠道返回失败，错误码 {api_send_code}」（没有错误码时为「渠道返回失败」），不存厂商响应里的 `Message`、`description`、`errmsg` 等原文（Java 原样存），错误码照常保存；运行日志同样不记这些原文。客户端异常、回调解析失败的文案是 Rust 错误文案（Java 为 `异常类名: 消息`）：传输错误只记固定阶段文案（「连接短信渠道失败」「请求短信渠道超时」「读取短信渠道响应失败」「请求短信渠道失败」），不带请求地址（钉钉的 `access_token` 等查询参数）与底层错误链，响应不是 JSON 时只记「响应不是合法的 JSON」，不带响应原文；日志的 `api_*_code` 截到 63 字符、`api_*_msg` 截到 255 字符，不因超长写库失败。
  - 钉钉调试短信的模板参数按 `LinkedHashMap` 去重（首次位置、最后的值），与阿里云、七牛一致（同 Java）。库里模板的 `params` 不是合法 JSON 数组时发送报系统异常（Java 反序列化为 null 后 NPE）。模板校验渠道只在渠道 `status = 1` 时报关闭（同 Java `isDisable`）。
  - 验证码绑定签发租户：`system_sms_code.tenant_id` 写入请求的租户（Java `SmsCodeDO` 为 `@TenantIgnore`，此列恒为 0，同一手机号在 A 租户收到的验证码可在 B 租户登录或找回密码）。校验仍取该手机号、场景跨租户的最新一条（新签发的使旧的失效，同 Java；查询显式用 `TenantCtx::Ignore` 并写明原因），租户不一致时报 1_002_014_000「验证码不存在」，判断先于过期、已使用与错误次数预占，其它租户看不到它的状态、也不会耗尽它的错误次数；认领的更新条件带租户，找回密码时与改密码同一事务。`tenant_id` 为 0 的旧行（Java 或此前的 Rust 写入）在任何租户都不能使用，升级时未用的验证码需重新获取；与 Java 共用一个库同时运行时，Java 发出的验证码 Rust 不认，Rust 发出的 Java 仍认（Java 不看租户）。发送间隔、每日条数仍按手机号跨租户计算，IP 额度不变，绑定不放宽任何额度。忽略租户的上下文没有可绑定的租户，签发与使用都报系统异常（认证接口不会出现）。短信日志的验证码遮蔽只作用于 Rust 写入的日志；日志分页、详情与导出原样读出库里已有的行，Java 写入的旧日志仍含验证码明文，但这些验证码的 `tenant_id` 为 0，在 Rust 不能使用（且有效期 10 分钟）。
  - `yudao.sms-code.*` 只有验证码范围可经环境变量配置（`YUDAO_SMS_CODE_BEGIN`/`YUDAO_SMS_CODE_END`），发送间隔、有效期与各项上限首版固定为 Java 默认值。
  - 验证码默认 6 位随机数（`sms-code.begin-code`/`end-code` 默认 100000/999999）；Java `application.yaml` 固定为 9999（开发便利），部署时需按实际配置。IP 计数信任 `X-Forwarded-For`/`X-Real-IP`（同 Java `ServletUtils.getClientIP`），应由前置代理覆盖这两个头；IPv6 地址超出 `create_ip` 的 `varchar(15)` 时与 Java 一样写库失败。找回密码不吊销已有令牌（同 Java）；验证码的查询、认领与改密码在同一事务、同一连接上（同 Java `@Transactional`），事务打开期间不另借连接；用户在此期间被删除时报 1_002_003_003 并回滚。同一手机号并发发送的间隔与每日条数检查是「先读后插」，与 Java 一样可能小幅超限。
- 社交登录（`system::social`，JustAuth 1.16 的 Rust 移植）：
  - 支持钉钉（新版）、企业微信扫码、微信公众号、微信小程序的授权码登录与绑定，以及 Gitee、微信开放平台、QQ、微博的授权地址。凭据只取启用的社交客户端（`system_social_client`），不内置 Java `application-*.yaml` 的 `justauth.type.*` 示例密钥；没有启用的客户端时报「社交平台未配置」（Java 回落到 yaml 全局配置）。yaml 的 `ignore-check-redirect-uri`、`ignore-check-state` 按 Java 配置写死（钉钉、企业微信、公众号、小程序、支付宝忽略回调地址，小程序与支付宝忽略 state）。管理端登录、绑定不传回调地址（同 Java），所以 Gitee、开放平台、QQ、微博只能生成授权地址，授权码登录与 Java 一样报 `Illegal redirect uri`。支付宝小程序不支持，配置完整时报「暂不支持支付宝小程序授权」。`social-auth-redirect` 的 `type` 超出 32 位整数时按未知平台报「社交平台未开启」（Java 参数转换失败报 400）。
  - 授权 state 写 Redis `social_auth_state:{state}`，24 小时过期，值为「租户:用户类型:平台:社交客户端编号」；登录、绑定时用 Lua 比较并删除：值与本次请求一致才删除并通过，一个 state 只能用一次；另一租户、用户类型、平台或客户端的请求不通过，也不消耗该 state（JustAuth `RedisStateCache` 的值为 state 本身，只检查存在、不删除，24 小时内可重复使用）。运行日志不记 state（Java `getAuthUser` 记录），认证与绑定接口的访问、错误日志删除 `code`、`socialCode`、`state`、`socialState`（Java 原样记录）。
  - 不按 `type + code + state` 复用历史社交用户（Java `authSocialUser` 命中即复用、跳过 state 校验，持有历史 code 与 state 可随时重新登录）：每次社交登录、绑定都校验并消费 state、向平台换码。为兼容前端「社交登录未绑定 → 输入账号密码登录并绑定」（Vue3 `SocialLogin.vue` 用同一组 `socialCode`、`socialState` 再提交），未绑定的社交登录在 Redis 留一条接续记录 `social_auth_continuation:{租户}:{用户类型}:{平台}:{sha256(code + 换行 + state)}`（10 分钟，值为社交用户编号与当时社交客户端的凭据指纹：数据行编号、应用编号、密钥、agentId、公钥的 SHA-256，不存凭据本身）；账号密码登录在密码、状态校验通过后用 GETDEL 一次性取用并绑定，社交客户端换了数据行或同一数据行原地换了凭据时报「社交平台配置已变更，请重新授权」（只改名称等其它列不影响）；取不到时与 Java 一样向平台换码（此时 state 通常已消费，报 `Illegal state`）。已绑定的社交登录与个人中心绑定不读接续记录。
  - 社交用户不保存、不返回可复用的授权材料：`token` 存 null，`code` 存空串，`state` 存 null（Java 保存平台访问令牌、授权码与 state）；`raw_token_info` 的访问令牌、刷新令牌、`idToken`、`accessCode`、`code`、`oauthToken(Secret)`、`macKey` 置为 null，`raw_user_info` 递归删除名称为访问令牌、刷新令牌、`session_key`、`user_ticket`、`code`、`token`、`secret` 等的字段（公众号 `snsapi_base` 的原始数据是令牌本身，小程序的 `session_key` 不再写入 `token`）。管理端社交用户详情与分页的 `token`、`code`、`state` 输出 null，`rawTokenInfo`、`rawUserInfo` 按同样规则过滤，不是合法 JSON 时输出 null（库里可能有 Java 写入的完整令牌）；Vue3 `SocialUserDetail.vue` 对这些字段只做文本展示，null 时为空。
  - 平台请求不跟随重定向，连接 10 秒、整体 30 秒超时；服务端请求的查询参数做 URL 编码（JustAuth 原样拼接）；授权地址里的 `client_id`、`agentid` 编码，回调地址按 JustAuth 原样（公众号编码）。平台返回错误时只给本地文案与平台错误码「社交平台返回错误（错误码 {code}）」（错误码限字母、数字与 `.`、`_`、`-`，最长 64，不符时省略），平台的 `message`/`errmsg` 原文（微信、企业微信附带 hint、调用方 IP、rid）不进入返回、访问日志与运行日志（JustAuth 回显平台文案，钉钉换取令牌失败时 Java 回显整个响应）；网络错误与非 JSON 响应只给本地文案（「请求社交平台失败」「社交平台响应不是合法的 JSON」），详情去掉请求地址后写运行日志。
  - 绑定（Java `@Transactional` 覆盖换取用户的网络请求）先在事务外向平台换取用户，再在一个事务里先 `SELECT … FOR UPDATE` 锁定被绑定的用户（同一用户的并发绑定依次执行；Java 无锁），再保存社交用户、删除旧绑定、插入新绑定，任一步失败整体回滚。同一平台用户首次并发登录时两边都可能插入社交用户（表没有唯一索引，同 Java），之后按 openid 取编号最小的一条。社交用户的昵称、头像超过列宽时按字符截断，原始数据超过 1024 字符时存 `{"truncated":true}`（不存截断后不合法的 JSON），昵称为空时插入空串（Java 写库失败）。原始数据 JSON：令牌按 Jackson 字段顺序且输出 null；用户数据按键名排序（Java fastjson `JSONObject` 为 `HashMap` 顺序）。
  - 本人的绑定、解绑与绑定列表按登录用户自己的租户读写，不随 `visit-tenant-id` 切换（Java 这三个接口不在 `ignore-visit-urls` 里，访问其它租户时会在目标租户写入或清理本人编号的绑定）；绑定事务里锁定的用户须属于该租户、未删除且未禁用（禁用报 1_002_003_006）。解绑只删除本人与传入社交身份（同类型、同 openid 的社交用户）之间的绑定，本人没有绑定该身份时不删除、仍返回成功（Java 删除本人在该平台的全部绑定）。社交登录、绑定、账号密码登录的授权码与 state 超过 256 个字符时报 400（Java 不校验，表里这两列为 `varchar(256)`）。
  - `system_social_user`、`system_social_user_bind` 继承 `BaseDO` 而未标 `@TenantIgnore`，按租户隔离（同 Java 租户拦截器）；MySQL 主键是 `BIGINT UNSIGNED`，查询经 `db::signed_id_select` 在 MySQL 下 `CAST(id AS SIGNED)`。社交用户、绑定、接续记录都按租户区分：另一租户留下的接续记录在本租户取不到。
- 站内信：不实现 Java 的 `notify_template:{code}` 1 小时缓存，每次查库，模板修改立即生效。模板内容格式化时对象、数组参数用 JSON 文本（Java 为 `Map#toString`）。`templateParams` 为 null 时返回系统异常（Java 为 NPE 或插入非空列失败，同为系统异常）。
- WebSocket/SSE：默认构建只有进程内发送，多实例部署需带 feature 构建并配置 `redis` 或 MQ 发送器（第 11 节），否则只推送到本实例的连接。多实例发送器与 Java 的差异：
  - Rust 发起的推送总带租户，不发起空租户的系统级广播；空租户与指定会话的消息只会来自总线上的其它实例（如 Java），按 Java 规则投递。WebSocket 的会话编号是 Rust 生成的 `ws:` 前缀字符串，Java 发来的会话编号不会命中 Rust 的连接（反之亦然），与 Java 各实例会话编号互不相同的情况一致。
  - Redis、RabbitMQ、RocketMQ 发布失败时接口返回系统错误（Java 同样抛出）；Kafka 发送失败只记日志（Java 同样捕获后记日志）。WebSocket 演示监听器收到消息后的回发放到后台任务，失败记警告（Java 在监听器里同步发送，异常由 WebSocket 处理器记录）。
  - Kafka 不加入消费组：每个实例直接读各分区，从启动时的最新位置开始，不重放启动前的消息。Java 每次启动用随机后缀的新消费组，且 `application.yaml` 设 `auto-offset-reset: earliest`，启动时会从头重读主题里保留的全部历史推送（此时多数用户还没连上，重读期间连上的用户可能收到旧消息）。只支持明文连接。
  - RocketMQ 消费位置存本机文件，客户端编号为「IP@DEFAULT」（同 Java 广播模式默认），同一台机器上的多个实例共用位置文件（同 Java）；主题需预先创建，否则消费者要等定时刷新路由才能收到。
  - 订阅断开期间的消息丢失（Redis Pub/Sub 与 Java 相同；RabbitMQ 自动删除的队列在断开时删除，重连后新建）。
  SSE 默认关闭，与 Java 一致。Rust 每 25 秒复核连接凭据，登出、禁用、令牌过期后主动断开。Java 的 WebSocket 只在握手时校验；Java 的 SSE 握手时记下令牌到期时间，心跳时到期即发 `TOKEN_INVALID` 断开（`SseHeartbeatScheduler`），但不感知登出、禁用和撤销；慢连接按 256 条有界队列判定后移除（Java WebSocket 用 `ConcurrentWebSocketSessionDecorator` 5 秒发送超时、100 KB 缓冲）。
- 文件存储：
  - LOCAL 在 Java 词法检查之上解析符号链接，读写删都不能经链接逃出基础目录（越界报 1_001_003_003），写入先写临时文件再改名，目标是符号链接时替换链接本身；Java 只做 `normalize` + `startsWith`，会跟随链接。基础路径本身由持有 `infra:file-config:*` 权限的管理员配置，与 Java 相同。
  - 元数据一致性见第 7 节：DB 存储器的内容与记录同事务（Java 不在事务里）；外置存储登记失败会补偿删除对象；删除时同 `(configId, path)` 还有在用记录（同日同名重复上传会覆盖同一对象）则只删记录、保留对象，Java 直接删对象；批量删除逐个提交，Java 先删全部对象再一次删记录。
  - 删除幂等：SFTP 文件不存在视为成功（Java `rm` 报 500），S3 404 视为成功。下载不存在的文件：LOCAL、FTP、DB 为 404，SFTP、S3 与 Java 一样为 500。
  - FTP、SFTP 每次操作新建连接（Java 上传复用长连接）；超时为连接 3 秒、单步 10 秒、传输整体 300 秒（Java 为 SO 超时 10 秒）。SFTP 不支持 Java 额外开启的 `ssh-dss` 主机密钥算法。FTP 主动模式按 suppaftp 实现，未在容器网络下验证。
  - S3 服务端上传、删除、下载用查询串签名（15 分钟，`UNSIGNED-PAYLOAD`），Java SDK 用请求头签名；预签名 URL（24 小时）、domain、region、预签名节点的推导与 Java 一致。只验证了 MinIO 路径风格（公开与私有桶）和公网 HTTPS 握手；阿里云、腾讯云、七牛、AWS 等真实账号的虚拟主机风格未验证。
