# Rust 实现规范

继承[根规范](../AGENTS.md)，这里只写 Rust 的做法。有意与 Java 不同的行为记在 [DIFF.md](DIFF.md)，改到对外行为时同批读并更新（第 14 节）。验收进度和未验项见 [e2e/进度.md](../e2e/进度.md)。

## 1. 范围与技术栈

- Cargo workspace 的成员是 `yudao-server`、`yudao-framework`、`yudao-module-system`、`yudao-module-infra`。检查与测试命令见第 12 节。
- 范围是 Boot Mini 的 System 与 Infra，不含的接口见第 13 节。
- 选型：Axum + Tower、Serde、validator、SeaORM、redis-rs、utoipa、tracing。Cron 移植自 Quartz（`infra/src/job/quartz.rs`），文件存储用 `rusty-s3` + `reqwest`、`suppaftp`、`russh` + `russh-sftp`，Excel 用 `rust_xlsxwriter`、`calamine`，邮件用 `lettre`。推送的消息队列客户端是可选 feature（第 11 节）。没有列出的依赖，按根规范第 8 节处理。
- SeaORM 启用 `sqlx-mysql` 与 `sqlx-postgres`，连接串的协议决定后端。
- 代码生成（`infra::codegen`）不用模板库，用自写的 Velocity 2.4.1 兼容子集（`infra::codegen::engine::velocity`）渲染 Java 原版模板和 `infra/resources/codegen/rust/*.vm` 原生后端模板。后端默认输出 Axum + SeaORM 的单表增删改查与导出 Excel，`YUDAO_CODEGEN_BACKEND=java` 改为输出 Java。原生后端只覆盖确认过的表，超出范围或开启导入时输出 Java 后端，范围以 `infra/src/codegen/engine/rust.rs` 的模块文档为准，差异见 [DIFF.md](DIFF.md)。
- 工具链版本以 `rust/rust-toolchain.toml` 为准，需要 rustup 1.23 及以上。

## 2. Workspace 与依赖方向

```text
rust/
├── Cargo.toml       # members = ["framework", "system", "infra", "server"]
├── DIFF.md          # 与 Java 的差异（第 14 节）
├── deploy/          # 部署方执行的 SQL（第 8 节），服务不执行
├── server/          # yudao-server：main、配置、组装依赖、合并 Router
├── framework/       # yudao-framework：跨业务能力
├── system/          # yudao-module-system
└── infra/           # yudao-module-infra
```

目录名不带 `yudao-` 前缀，Cargo package 名、依赖导入名（`yudao_framework` 等）与二进制名 `yudao-server` 照旧。

数据库初始化脚本在仓库根的 `sql/`，见根规范第 5 节。

| crate | 允许依赖的本仓库 crate |
| --- | --- |
| `yudao-server` | system、infra、framework |
| `yudao-module-system` | framework，以及 infra 的 `api` 模块 |
| `yudao-module-infra` | framework |
| `yudao-framework` | 无（第 10 节的宏 crate 建立后只依赖它） |

- framework 放跨业务能力，模块清单以 `framework/src/lib.rs` 为准。公共异常、校验、工具和返回对象归 `common`，数据权限归 `datapermission`，进程内异步事件用 `mq::LocalEvent<T>`，WebSocket 和 SSE 的外部传输适配仍为 `mq` 内部实现。WebSocket 与 SSE 的连接身份、会话表、投递规则和凭据复核共用 `websocket/connection.rs`。业务表、业务 DTO 和业务流程留在 system 或 infra。
- `framework::protection` 提供限流和幂等路由包装。Java 基线的 System 与 Infra 没有启用这些注解，只有业务接口需要时才接入。
- framework 需要业务能力时（令牌校验、权限判定、租户校验、字典、操作日志和 API 日志的写入），在 framework 定义 trait，由 system 或 infra 实现，server 注入。
- infra 不依赖 system。system 只通过 infra 的 `api` 模块调用它（参数配置、WebSocket 发送、SSE 发送）。
- 不新增顶层 crate。先用模块和 feature 隔离，有独立复用、独立发布的需要或实测的编译成本时再提出拆分。

### 命名与 util 边界

- 模块名按根规范第 5 节用 Java 的领域词。system 的地区与 IP 查询模块叫 `ip`（Java `controller/admin/ip`），实体与接口仍用 Area 的词（`AreaController`、`/system/area/*`）。
- WebSocket 与 SSE：framework 下 `websocket`、`sse` 两个独立模块，各自持有本协议的会话表与发送入口（`WebSocketMessageSender`、`SseMessageSender`，对应 Java 同名类及 `*SessionManager`）；infra 的 `websocket`、`sse` 模块放演示监听器与 SSE 接口，infra `api` 分别提供 `WebSocketSenderApi`、`SseSenderApi`，system 的公告推送只经它们发送。不对外暴露合并两种协议的类型，不把 push 当业务名；协议无关的连接工具在私有 `connection`。`websocket/` 分 `sender`（会话表与发送入口）、`handler`（握手、连接循环与帧分发）、`message_bus/`；`sse/` 分 `sender`（会话表、发送入口与停机）、`handler`（连接与关闭端点、事件流）、`codec`（帧编码，Java `SseEventEncoder`）。
- 多实例总线归 WebSocket：`websocket::message_bus` 持有推送总线（发送器类型、名称、启动与发布、收到后经投递回调交回会话表）与两种协议的总线报文（`wire`，Java `*WebSocketMessage`、`*SseMessage`），SSE 只经 `websocket` 的 crate 内入口（`BusMessage`、`Kind`、`Outbound`、`Deliver`）复用同一实现。消息中间件的连接、订阅、重连与发布在 `mq` 的私有适配器中（`redis`、`kafka`、`rabbitmq`、`rocketmq` 各一个文件），只搬字节与 `tenant-id`、`__TypeId__` 头，不认识推送报文。依赖单向：`websocket::message_bus` → `mq`，`sse` → `websocket`，`mq` 不反向依赖。
- util 放跨组件、没有专有领域的基础工具：不做 I/O、不定义加密格式或权限规则；除用户明确批准的 JSON 与时间两项外，不持有状态、不定义线格式。封装了这些的按能力命名成模块。`common` 只按根规范第 9.2 节收明确共享的职责，不当笼统的收纳包（R14）。归类如下：
  - `db/encrypt.rs`：Java `EncryptTypeHandler` 的字段加密格式（AES/ECB/PKCS5Padding、Base64、默认密钥），是持久化契约。
  - `ip`：加载并缓存内嵌的 `area.csv`、`ip2region.xdb`。Java 叫 `AreaUtils`、`IPUtils`，但带数据加载，归为数据能力，不是 util。
  - `redis`：建立连接、实现 `CaptchaStore`，是 I/O 适配。
  - `common::validation`：`url`、`mobile`、`email`、`length` 等判定函数（Java `ValidationUtils`）与校验结果收集器 `Violations`。邮箱判定有两套语义：这里的 `email` 按 Hibernate `@Email`，system 邮件发送按 Hutool `Validator.isEmail`（`mail::format`），各自保留，不合并。
  - `common::util` 按数据类型分为 `json`、`time`、`str` 和 `long_set`，直接从子模块导入，生成模板同样如此。
    - `json`、`time` 是用户明确批准的例外。`json` 的 `JsonLong` 定义 Long 的 JSON 线格式（Java `YudaoJacksonAutoConfiguration`）；`time` 持有进程级时区（server 启动时以 `init_time_zone` 显式设定，`time_zone` 读取），`now` 和毫秒换算都依赖它，`JsonDateTime` 定义时间的线格式。两者是序列化契约，改动按线格式对待。
    - `str`：跨组件重复的纯字符串助手，如 `trim_space_and_c0_controls`（只去两端 ≤ U+0020）与 `split_without_trailing_empty`（单字符分隔，去掉末尾空片段）。函数按具体行为命名，不用 `java_` 等来源前缀，对应的 Java 契约写在注释里。
    - `long_set::LongSet` 保留 Java `Set<Long>` 的去重、空值与遍历顺序语义。
    - 只收已在多个组件重复的实现，不预建空模块。
- 只给一个模块用的助手跟着该模块走，例如 system 的 `support.rs`（`Actor`、编号集合 JSON 列读写）。跨模块复用的纯助手先放进最贴近的能力模块，没有专有领域的放 `common::util`。

### 目录落点

目录按根规范第 9 节，Rust 的具体落点：

- 入口 `mod.rs` 只做 `mod` 声明、`pub use` 与路由或处理器的注册装配，实现放同级文件（R2、R22）。同级文件不与目录同名，避免 clippy `module_inception`。
- framework：`common/` 分 `exception`、`pojo`、`validation`、`util`、`enums`；axum 的响应转换与提取器留在 `web`，其下分 `json`、`binding`、`exception`；`security` 是单包，同级文件为 `context.rs`（`LoginUser`、`TenantContext`、`Caller`、请求头常量）、`backend.rs`（`SecurityBackend`、`Security`）、`authenticate.rs`（取令牌、认证层、`fallback`）、`access.rs`（`Access`、`permission`、`Authorize`）；共享运行配置在 `config/runtime.rs`，system、infra 的配置由 `server/src/config.rs` 组合。
- system：`permission` 的共享 service 留父层，授权专用部分在 `permission/grant/`（R7）；`job/mod.rs` 保留注册装配 `job_handlers()`；`social/provider/` 按平台分文件。
- infra：跨 crate 的公开入口在 `api/`；存储实现在 `file/client/`；`codegen` 分 `engine/`（含 `velocity/`、Rust 原生生成）与 `meta/`，模板文件在 `infra/resources/codegen/`，由 `build.rs` 扫描（R6）。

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

- `src/entity/` 放本 crate 共用的 SeaORM entity。`src/enums/` 放本模块的业务枚举（每个枚举一个文件，按 Java 枚举名的 snake_case 命名，内容是与 Java 取值相同的常量）与 `error_code.rs`（本模块错误码，数值和文案与 Java `ErrorCodeConstants` 一致），`enums/mod.rs` 只声明。公共枚举在 `framework::common::enums`，Starter 枚举在所属领域（如 `apilog::operate_type`、`ip::area_type`、`sse` 的关闭原因）。
- DTO 多了再把 `dto.rs` 拆成目录。不预先建空文件或空层。
- 默认私有。同一功能内共享用 `pub(super)`，crate 内共享用 `pub(crate)`。crate 对外只有 `router()`、`api` 模块和供 server 组装用的构造入口。
- 调用方向是 handler → service → repo。repo 不调用 service。跨功能调用走对方的 service，跨 crate 调用走对方的 `api`。
- 函数名取 Java 方法名的 snake_case 形式，例如 `createRole` 对应 `create_role`，方便对照。
- 功能目录名取 Java `controller/admin` 下的包名（如 `notify`、`job`、`ip`），Java 一个包里有多个功能时可以再分子目录（如 `permission/role`）。

## 4. Handler 与 DTO

- handler 只做三件事：取参、调用 service、包装响应。业务规则、数据库和 Redis 访问都不写在 handler 里。
- Axum 的类型只出现在 `handler.rs` 和 framework 的 web 模块。service 与 repo 的签名里没有 Axum 类型。
- 请求体和查询参数用 framework 的 `ValidatedJson`、`ValidatedQuery` 提取。校验失败的响应按根规范第 4 节：HTTP 200，`code` 为 400，`msg` 是「请求参数不正确:」加首个字段错误。
- Java 的跨字段校验用 validator 的 schema 函数。Java 的分组校验改在 service 里按开关显式判断。
- 每条路由带 Java 的权限码，字符串与 Java `@PreAuthorize` 里的一致。免登录的接口显式标出。Spring MVC 先绑定、校验参数（400），再由 `@PreAuthorize` 判权限码（403）：路由写成 `post(permission(handler, "code"))`，`security::permission` 包装 handler，先提取并校验全部参数再判权限码；handler 内按条件判不同权限码时用 `security::Authorize::has_permission`（OAuth2 管理端）。
- 路由写 `#[utoipa::path]`，DTO 派生 `ToSchema`。字段说明可以后补，路径、方法和参数位置要与 Java 一致。
- DTO 用 `#[serde(rename_all = "camelCase")]`，字段名与 Java VO 一致。请求和响应类型分开定义，entity 不直接作为响应返回。
- 可空字段用 `Option`，序列化为 `null`，不加 `skip_serializing_if`。
- `i64` 和日期时间用 framework 提供的统一序列化方式，各 DTO 不各写一套。状态、类型这类字段沿用 Java 的整数取值。
- 分页、导出的筛选参数按 Java 字段类型（`Integer`）原值比较，不截断成 `i16`：超出 `tinyint` 范围的值查不到数据，与 Java SQL 一致。

### JSON 请求体绑定

`ValidatedJson` / `parse_json_body` 由 `web::json::json_bind` 按 Jackson 2.21.4 默认配置绑定，先出现的错误先报。实现方式、工作量上限与内存见该模块文档。

- 整数收小数（向零截断）与数字字符串（`Long.parseLong`）；布尔收 `true`/`True`/`TRUE` 等文本与整数（非 0 为 true）；字符串收数字原文与布尔。
- 数值、布尔字段收到去首尾空白后为空或为 `null` 的文本得 null（前端表单常提交 `deptId: ''`），字符串字段的 `""` 原样保留。
- 转不了的字符串报 `请求参数类型错误:{原文}`；结构不符（对象、数组给标量，布尔给数值等）报 `请求参数类型错误:{字段路径}`；超出 Java 类型范围、数字长度超过 1000、嵌套超过 1000 层与语法错误为系统异常。
- 重复的键逐次绑定，任一次失败即失败、全部成功取最后一次。根值之后的内容不读。根值为 `null` 报「request body 缺失」。
- 集合、对象字段收到 `""` 同 Java 报类型错误，与 Java 的差异见 [DIFF.md](DIFF.md)。
- 需要按原文判定的字段选用 `web::jackson` 的 `integer`、`long`、`string_list`（`#[serde(default, deserialize_with = …)]`，如 OAuth2 客户端保存请求）。值里其后才出现语法错误时，字段据已读到的部分报的 400 先于语法错误，与 Jackson 实测一致。
- 对照用例与 Java 实测结果在 `framework/tests/fixtures/web/`。改动绑定规则时用其中的 `JacksonBindingProbe.java` 重跑，并更新两份夹具。

## 5. Service 与错误

- Service 和 Repo 默认是具体的 struct。引入 trait 只有两种情况：framework 反向调用业务（第 2 节），或者确实有多个实现，例如文件存储、WebSocket 发送器、验证码存储。
- 会失败的函数返回 `Result`。业务错误带上 Java 的错误码和文案，由 framework 的 web 模块统一转成响应。service 不构造 HTTP 响应。
- 请求处理路径上不 panic。错误用 `?` 传播，确属不变量的 `expect` 写明理由。
- 写操作先校验后落库，校验拆成 `validate_*` 函数。
- Java 没有的缓存不加。缓存名、键格式和失效时机照 Java。

## 6. Repo、租户与数据范围

- repo 函数通过参数接收实现了 `ConnectionTrait` 的连接，在连接池和事务上都能运行。repo 自己不开启也不提交事务。
- 访问带 `tenant_id` 的表时，repo 函数必须有 `TenantCtx` 参数，并通过 framework 的租户作用域入口构造查询。拿到 `TenantCtx` 却没有用在查询上，按缺陷处理。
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
- 创建租户共享锁套餐，分配角色菜单先共享锁租户再共享锁套餐。换套餐在 `READ COMMITTED` 下先排他锁租户，再按编号升序共享锁相关套餐。更新与删除套餐先排他锁套餐，在事务内检查引用或同步菜单，避免并发授权用到已收回的权限。
- 确认事务提交成功后，最外层 service 直接清理相关缓存，再派发成功操作日志和本次写入产生的推送。回滚或提交结果不确定时不派发成功事件。独立的公告推送入口直接读取已保存的公告，支持 WebSocket 和 SSE。
- 创建租户、重置密码等流程里，内层用 `framework::operatelog` 的普通函数只生成日志数据，由外层收集并在提交成功后入队。
- 普通缓存失效失败要记录，由 TTL 兜底。权限撤销、令牌失效以数据库为准，查询失败时拒绝授权。提交后的缓存清理、日志和在线推送失败单独记录。日志和在线推送尽力交付，进程崩溃时可能丢失。
- 只使用上述事务边界。出现需要局部回滚的用例时再评估 `SAVEPOINT`，出现跨用例复用或可靠投递需求时再评估提交后队列或 outbox。
- 文件元数据与存储内容（以 `infra::file::service` 模块说明为准）：上传与 Java 相同，不开事务：先写存储内容再登记，登记失败时保留已写入的内容并返回错误，DB 存储器也一样，可能留下孤儿对象。删除与 Java `FileServiceImpl` 相同，不开事务：单个先删存储内容再删记录，批量按编号逐个删内容、最后一次删全部记录，存储失败即返回错误、记录都保留（批量时之前的内容已删除）。不检查是否还有其它记录指向同一 `(configId, path)`：同日同名重复上传共用一个对象，删除其中一条后其余记录读不到内容。SFTP 远端文件缺失时删除失败并保留记录。

## 8. 数据库

- 同一份代码支持 MySQL 和 PostgreSQL 两类协议，方言由连接的后端决定，兼容库按所属协议处理。
- 应用不改 schema，也不引入迁移框架。启动时只读检查所需的表和列，缺失时报错退出。数据库初始化使用仓库根 `sql/<db>/ruoyi-vue-pro.sql`，脚本保持原样。
- MySQL 协议连接默认缓存 32 条预处理语句，为 OceanBase 默认 `open_cursors=50` 留出余量，避免 SQLx 默认缓存 100 条导致 5930。可用 `YUDAO_DATABASE_URL` 查询参数 `statement-cache-capacity` 覆盖，含 0。PostgreSQL 保持驱动默认。

### 主键与序列

- 主键在 MySQL 用自增，在 PostgreSQL 先取 `<表名>_seq` 的下一个值再写入。两者都经 framework db 模块的统一入口 `db::insert`、`db::insert_many`、`db::insert_get_id`、`db::insert_returning`。业务代码不直接写 `nextval`，也不给表加默认值；工作区 `clippy.toml` 禁止直接调用 sea-orm 的 `EntityTrait::insert`/`insert_many` 与 `ActiveModelTrait::insert`。
- Java `@KeySequence` 与表名不一致的实体用 `db::insert_with_sequence`，9be291b8 只有刷新令牌，与访问令牌共用 `system_oauth2_access_token_seq`。
- server 启动时 `db::check_sequences` 只读确认共用令牌序列已越过两张表已用的主键，否则报错退出；`system_tenant_seq` 落后于 `system_tenant.id`、`system_role.tenant_id` 时只记警告，见 [DIFF.md](DIFF.md)。检查先读各表最大编号再读序列，滚动启动时其它实例照常签发不误报。无 `SELECT` 权限时读 `pg_sequences`，读不到下一个值（序列未取过号）记警告后跳过。
- 创建请求带 `id` 的（Java `BeanUtils.toBean` 把请求的 `id` 同名复制进实体后单条 `insert`），主键列经 `db::request_id(backend, req.id)` 赋值：MySQL（Java `IdType.AUTO`）非空非 0 时照写，主键冲突按系统异常，空或 0 由自增列生成；PostgreSQL（`IdType.INPUT` 加 `@KeySequence`，MyBatis `SelectKeyGenerator` 插入前无条件用 `nextval` 覆盖主键）忽略请求值、照常取序列。依据是 MyBatis-Plus 3.5.18.1 与 MyBatis 3.5.19 的源码。
- 创建请求可带主键时，只取编号用 `db::insert_get_id`，读回整行用 `db::insert_returning` 并传入逻辑删除和租户条件。OceanBase 显式写入时可能不返回生成键，直接取写入值。MySQL 系负数按 Connector/J 生成键越界处理，在插入成功后报系统异常，由原调用方的事务决定是否回滚。
- PostgreSQL 脚本里 `system_social_user`、`system_social_user_bind` 的主键是 `numeric(20,0)`（MySQL `bigint unsigned`）：插入用 `insert_get_id` 取预先分配的序列值，不经 `RETURNING` 解码；查询经 `db::dialect::signed_id_select` 把 `id` 转成有符号 `BIGINT` 读取。

### PostgreSQL 部署

- 根 SQL 保持 Java 原样。原样导入后 `system_tenant_seq` 从 167 开始，而种子 `system_role` 已有租户 167～172 的角色，不处理时首次经接口创建租户报 1_002_002_001。
- 导入根 SQL 之后、首次经接口创建租户之前，以及从共用令牌序列之前的 Rust 版本升级时，由部署方执行一次 `rust/deploy/postgresql-after-import.sql`。它把 `system_tenant_seq` 推到 `system_tenant` 与当前 schema 里整数 `tenant_id` 列已用的最大编号，把 `system_oauth2_access_token_seq` 推到两张令牌表已用的最大主键；只前移、不回退、不改数据，可重复执行。
- 执行前停掉所有从这两条序列取号、建租户或写带 `tenant_id` 表的程序（本服务新旧版本、Java 及其它实现、迁移任务）并断开连接。
- 执行账号需要表的读权限（能读到全部行）与序列的 `SELECT`、`UPDATE`。候选表从 `pg_catalog` 列出，读不到的表报 permission denied 退出。行级安全策略对执行账号生效时，脚本在读之前报错并列出表名，不绕过策略，改用表的所有者（未 `FORCE`）或 `BYPASSRLS` 账号执行。两条序列先读完并确认权限再 `setval`，缺权限时两条都不动。末尾核对按同一候选重扫，序列仍落后时报错。
- 服务运行账号只需业务表读写与序列 `USAGE`。
- 回退到 456d65b 之前（刷新令牌按表名取 `system_oauth2_refresh_token_seq`）的版本前，同样停掉现版写入方，再执行 `rust/deploy/postgresql-before-rollback.sql`，把该序列推过刷新令牌表的最大编号（只前移、可重复执行）。
- 集成测试的 `tests/common` 与 `e2e/rust/run.sh --db postgresql` 导入后执行同一份 `postgresql-after-import.sql`。

### 列类型与方言

- `deleted` 在 MySQL 是 `bit(1)`，在 PostgreSQL 是 `int2`。entity 不映射这一列，查询统一加 `deleted = 0`，逻辑删除写 `deleted = 1`，都经 framework db 模块（`not_deleted`、`mark_deleted`），不在各 repo 里各自处理。代码生成的业务表若 `deleted` 是布尔列（元数据 `BIT`/`BOOLEAN`，PostgreSQL `bool` 不能与整数比较）用 `not_deleted_bool`、`mark_deleted_bool`。
- MySQL 其余的 `bit(1)` 列在 PostgreSQL 是 `bool`，Rust 用 `bool`。`tinyint` 和 `int2` 用 `i16`。`datetime` 和 `timestamp` 用不带时区的日期时间类型。
- `create_time`、`update_time`、`creator`、`updater` 由应用写入。PostgreSQL 的脚本没有 `ON UPDATE`。
- 方言差异由 framework db 模块的通用辅助函数处理，如按时间分批删除和 `FIND_IN_SET`。repo 调用这些辅助函数，表名和条件由 repo 给出。
- 字符串比较是否区分大小写，MySQL 取决于各列的排序规则，PostgreSQL 默认区分。逐列按脚本确认，与同一种库上的 Java 行为一致即可。
- repo 的测试写成同一组用例能在两种数据库上运行。实际只跑了一种就在汇报里写明。集成测试的 `tests/common` 在 PostgreSQL 下改写用例里 MySQL 风格的 SQL（`?` 占位符、反引号、`b'0'`、`CAST(… AS SIGNED)`、未写主键的 `INSERT` 补序列值并 `RETURNING id`），整数列按实际宽度读取（`get_int`）；差异较大的语句（触发器、`DATE_SUB`、`IF()`、与排序规则相关的断言）按 `is_postgres` 分别给出。HTTP E2E 的 `e2e_support.run_sql` 做同样的改写。

## 9. 认证、验证码与消息

### 令牌

- 访问令牌和刷新令牌用 `Uuid::new_v4().simple()` 生成，写入 `system_oauth2_access_token` 和 `system_oauth2_refresh_token`，PostgreSQL 下两者的主键都取 `system_oauth2_access_token_seq`（同 Java，第 8 节）。访问令牌的 Redis 键为 `oauth2_access_token:{token}`，令牌失效判定按第 7 节以数据库为准。
- 令牌的租户语义（`system::oauth2::token`）：
  - 按令牌值识别（鉴权、刷新时查找刷新令牌）用全局查询 `TenantCtx::Ignore`，依据是 Java `selectByAccessToken`/`selectByRefreshToken` 标注 `@TenantIgnore`。原因：上传文件、积木报表等请求可能不带 `tenant-id`，令牌值本身全局唯一。
  - 刷新、登出、过期清理都属于业务消费，只在令牌所属租户内进行。请求租户与令牌租户不一致时：刷新报 400「无效的刷新令牌」，登出视为无效令牌，不删除、不清缓存、不写日志。
  - 签发（登录、刷新）在一个事务里先 `FOR SHARE` 锁住用户行并确认启用，刷新再 `FOR UPDATE` 锁住刷新令牌行，然后才写入。撤销（禁用、删除用户）先更新用户行，再 `FOR UPDATE` 删除两类令牌。登出同样先 `FOR UPDATE` 锁刷新令牌行，再带锁读取并删除该组访问令牌；签发后写 Redis 时按令牌所属租户复查访问令牌行仍在，已被并发撤销或复查报错都删掉刚写的缓存（删除失败只记日志，鉴权仍以数据库为准）。锁顺序统一为「用户行 → 刷新令牌行 → 访问令牌行」，禁用或登出提交后同组不会再有可用令牌。
  - 登出只在数据库确认删除了行之后才删 Redis 缓存、写登出日志。签发提交后写 Redis 是可恢复的副作用：失败只记警告，接口仍返回成功，鉴权回落到查库。
- OAuth2 管理端（`system::oauth2`）：客户端表忽略租户，`client_id` 唯一，六个列表列按 JacksonTypeHandler 读写 JSON 数组并保留 null 成员，更新只写非 null 字段，单删校验存在、批删不校验，删除写 `updater`。访问令牌分页按请求租户，强制退出经 `AuthService::logout(token, LOGOUT_DELETE)` 记 202 登录日志、不更新最后登录信息，不存在与别的租户的令牌照常成功且不受影响；日志的用户类型取被撤销的令牌，创建人、更新人与访问令牌行的删除人是当前管理员。四个删除接口的参数也取表单请求体（`ServletParams`）。客户端状态按当前库的列范围（MySQL `tinyint`、PostgreSQL `int2`）在写库前校验。
- 注册开关取全局参数 `system.user.register-enabled`。扫码登录的确认要求登录，领取结果校验租户及凭据且只能成功一次。
- 密码用 BCrypt，强度与 Java 一致。没有实现 Java 的 mock 登录。

### 日志与请求体

- 日志不记录凭据：HTTP 追踪 span 只取路径（不含查询串），鉴权日志同样只记路径；API 访问日志与错误日志的请求参数按 Java `ApiAccessLogFilter#SANITIZE_KEYS` 递归删除（`framework::apilog`）；查询串的键先去掉末尾的方括号下标再比较（`password[]`、`token[0]` 等框架能按原名取到的别名同样删除）。在 Java 列表外另加 `accessTokens`（批量强制退出的令牌），在日志入口删除，认证层提前拒绝的请求同样适用。WebSocket/SSE 的 `?token=` 同样不进日志。含密码、令牌、密钥的配置与 DTO 不派生 `Debug`（或手写脱敏的 `Debug`，如文件存储配置）。
- API 访问日志对已知长度不超过 1 MiB 的 JSON 先读取再交给处理器，以便在认证或路由提前拒绝时记录脱敏参数。其余 JSON 和表单在读取时旁路复制，超过 1 MiB 不记录正文。查询串排在表单之前，同名值按顺序用逗号连接。写请求在客户端断开后继续处理，按处理结果记录日志。关闭访问日志的接口（Java `@ApiAccessLog(enable = false)`，如站内信未读数轮询）不写访问日志。
- 全局请求体上限 32 MB（`web::MAX_REQUEST_BODY_BYTES`），超出时 JSON 接口报 400「请求体过大，请调整后重试」、上传报 400「上传文件过大，请调整后重试」。
- 操作日志的 `type`、`sub_type`、`biz_id`、`action` 与 Java 的 `@LogRecord` 对应，差异文案用 mzt-biz-log 默认模板（`【字段】从【旧】修改为【新】` 等，字段间以 `；` 连接）。

### 验证码

- 支持 `blockPuzzle`、`clickWord`、`pictureWord` 三种模式，默认 `blockPuzzle`，一次部署配置一种（`YUDAO_CAPTCHA_TYPE`）。引擎和存储接口在 `framework::captcha`，Redis 存储由 `framework::redis` 适配，素材在 framework 的 `resources/captcha/`。HTTP 接口、配置和登录时的二次校验在 system。
- 一级挑战用 `GETDEL` 原子取出，并发校验同一挑战只有一个能拿到二级票据；二级票据同样只能消费一次。键格式与 Java 一致（一级 `RUNNING:CAPTCHA:{token}`，二级 `RUNNING:CAPTCHA:second-{密文}`）；一级 token 必须是本引擎生成的 32 位小写十六进制，因此不会命中 `second-` 开头的二级键，两类键不能互相顶替。
- 坐标按 `i64` 比较，不会溢出，也不另外限制图片范围（同 Java）。点选按挑战的点逐个比较：多交的点忽略；比到缺少的点时按系统异常，挑战同样作废。
- 字体默认使用内嵌的 Noto Sans SC Bold / Noto Sans Bold 子集（SIL OFL 1.1，许可证随文件放在 `resources/captcha/fonts/`），最小 Linux 镜像无需系统字体。`YUDAO_CAPTCHA_FONT`、`YUDAO_CAPTCHA_PICTURE_FONT` 可指定其它字体，路径读不了时启动失败；水印含字体缺失的字形时启动告警。

### WebSocket 与 SSE

- 分别由 `framework::websocket::WebSocketMessageSender`、`framework::sse::SseMessageSender` 承载，server 各建一份，注入 infra（演示监听器、SSE 演示发送）并经 infra `api` 包装后注入 system（公告推送），各自启动发送器。

| 环境变量 | 默认 | 说明 |
| --- | --- | --- |
| `YUDAO_WEBSOCKET_ENABLE` | `true` | 对应 `yudao.websocket.enable` |
| `YUDAO_SSE_ENABLE` | `false` | 对应 `yudao.sse.enable` |
| `YUDAO_WEBSOCKET_SENDER_TYPE`、`YUDAO_SSE_SENDER_TYPE` | `local` | 可选 `redis`、`kafka`、`rabbitmq`、`rocketmq`，两种协议分别选择 |
| `YUDAO_SSE_HEARTBEAT_INTERVAL`、`YUDAO_SSE_RETRY_INTERVAL` | 25 秒、5 秒 | 正值，纯数字按毫秒，也可写 `25s`、`1m2s500ms` |
| `YUDAO_PUSH_RECHECK_INTERVAL` | 25 秒 | 凭据复核间隔 |
| `YUDAO_WEBSOCKET_CREDENTIAL_CHECK_INTERVAL` | 同上一项 | 单独覆盖 WebSocket 的复核间隔 |

- 连接生命周期（以两个模块的说明为准）：
  - 握手鉴权与 Java `getAccessToken` 一致，可用访问令牌或刷新令牌（Vue3 用刷新令牌连）。令牌过期、登出、用户禁用或删除后 WebSocket 以 4401 `TOKEN_INVALID` 关闭、SSE 发 `TOKEN_INVALID` 事件后结束；复核时数据库或 Redis 故障只记警告、保留连接。
  - SSE 连接最长 30 分钟（Java emitter 超时）后结束，由前端重连。
  - 收到 SIGINT/SIGTERM 时 server 先调用 `SseMessageSender::shutdown`（Java `SseHeartbeatScheduler#stop`）：之后的新连接 503 空响应体；每条 SSE 流经停机信号优先发出 `close: SHUTDOWN`（`reconnect=true`）后结束，不经发送队列，队列里尚未发出的消息不再发送，正在等待的凭据复核直接放弃。客户端不读、写出受阻的连接只尽力送达。
  - server 收到停机信号后到进程退出最多 30 秒（`server/src/shutdown.rs` 的 `SHUTDOWN_GRACE_PERIOD`）：先等进行中的请求与连接结束，再关闭 Tokio 运行时（等 `spawn_blocking` 任务），两段共用这一个期限，到期仍未结束的随进程退出并记警告。30 秒取自 Spring Boot 默认的 `spring.lifecycle.timeout-per-shutdown-phase`，Spring 按每个生命周期阶段计时，这里是整个停机一个上限，只是近似对应。
  - `close` 事件的 data 按 Java `SseEventEncoder#encodeClose` 的字段顺序（`reason`、`reconnect`、`message`），文案取 `SseCloseReasonEnum` 的描述（Vue3 `infra/sse` 页面直接展示）。
- 每个连接一个 256 条的有界发送队列，队列满（慢客户端）时移除该连接，不阻塞广播；断开、替换（同 `clientId` 新连接，WebSocket 关闭码 4001）都会清理注册表。
- SSE 的 `clientId`：空串视为未传；非空但不合法返回 HTTP 400 空响应体（Java `ResponseEntity.badRequest().build()`）。没有 `clientId` 的连接互不替换。WebSocket 不合法的 `clientId` 忽略（Java 同）。公告推送的 `transport` 空串按默认 `websocket`（`@RequestParam(defaultValue)`）。
- 广播必须显式给出租户：`WebSocketMessageSender::send`、`SseMessageSender::send`（system 经 infra `WebSocketSenderApi::send`、`SseSenderApi::send` 调用）要求 `tenant_id`，业务方用 `TenantCtx::required_id` 取当前租户，忽略租户的上下文直接报错，不会推给全部租户。SSE 关闭时公告推送的 SSE 通道静默成功（Java `SseSenderApiImpl` 在没有发送器时直接返回），只有演示接口 `send-demo` 报 501。

### 多实例推送

- `redis`、`kafka`、`rabbitmq`、`rocketmq` 发送器只发布到总线，每个实例（含发送方）订阅后按 Java 规则投递本实例的连接：指定会话（WebSocket `sessionId`、SSE `connectionId`）时只投该会话，否则按用户类型与可选的用户编号；消息带租户时只投该租户，空租户（只会来自 Java 等其它实例）不过滤租户；WebSocket 消息体没有租户时取 `tenant-id` 头（SSE 与 Java 一样只看消息体）。
- 报文按 Java 消息类的字段与顺序：Redis 频道 `RedisWebSocketMessage`（平铺 + `headers`）、`RedisSseMessage`（`{"headers","message"}`），MQ 为平铺 JSON；Kafka、RabbitMQ 带 Spring 的 `__TypeId__`，三种 MQ 都带 `tenant-id` 头或属性；`Long` 超出 JS 安全整数时写字符串（`NumberSerializer`），读取时数字与数字字符串都接受；不合法的报文记日志后丢弃。
- 名称默认取 Java `application.yaml`（`yudao-server-websocket`、`-consumer`、`-exchange`、`-queue`，SSE 为 `yudao-server-sse` 前缀），可用 `YUDAO_WEBSOCKET_SENDER_TOPIC`/`_CONSUMER_GROUP`/`_EXCHANGE`/`_QUEUE`（SSE 为 `YUDAO_SSE_SENDER_*`）改。地址：Redis 复用 `YUDAO_REDIS_URL`，`YUDAO_KAFKA_BOOTSTRAP_SERVERS`（默认 `localhost:9092`）、`YUDAO_RABBITMQ_URL`（默认本机 5672 的 `guest` 账号）、`YUDAO_ROCKETMQ_NAME_SERVER`（默认 `127.0.0.1:9876`）。
- 启动时连接并订阅，失败则启动失败；订阅在启动返回前生效，断开后每秒重连（RocketMQ 由客户端重连）。
- Redis：Pub/Sub，`PUBLISH` 失败返回系统错误。
- RabbitMQ：持久 Topic 交换机，每个实例声明 `{queue}-{UUID}` 持久、自动删除的队列，路由键空串，手动确认；发布等 Broker 确认，连同重连最长 5 秒，流控期间立即报错，发布通道断开后下次发送重连。每次连接（含声明与订阅）限 10 秒，启动时连不上则服务启动失败。
- Kafka（`rskafka`）：主题不存在时建 1 分区；启动 30 秒内连不上则启动失败，发布最长 5 秒，断线重试间隔不超过 1 秒；每个实例从启动时的最新位置读各分区（不加入消费组，不重放历史，见 [DIFF.md](DIFF.md)），发送失败只记日志、接口照常成功（同 Java 捕获 `ExecutionException` 后记日志）。
- RocketMQ（`rocketmq-client-rust`）：同步发送（3 秒超时），广播模式消费组，消费位置存在本机 `~/.rocketmq_offsets`（环境变量 `rocketmq.client.localOffsetStoreDir` 可改），首次从最新位置开始；主题要预先建好或开启 Broker 自动建主题，消费者只在启动与定时刷新路由时发现主题。

### 定时任务

- 处理器实现 `framework::job::JobHandler`（名称即 Java Bean 名），system 经 `job_handlers()` 提供 `tokenCleanJob`、`demoJob`，infra 自带三个日志清理任务；server 调用 `JobScheduler::start` 启动调度。
- 内存调度以 `infra_job` 为准：启动、单个任务重新调度、「同步」都在同一把协调锁里先读库再整体替换，并发的修改/暂停/删除收敛到最后读到的状态；读库失败时保留当前调度并返回错误；「同步」会停掉库里已删除（含直接删行）的任务。处理器未注册的开启任务启动时跳过、「同步」与单个改动时照常调度（见 [DIFF.md](DIFF.md)）。
- 「执行一次」（`PUT /admin-api/infra/job/trigger`）由 `JobScheduler::trigger` 后台执行一次，接口不等待结果，重试次数和间隔固定传 0，失败不重试；Java 侧的依据和证据边界见 [Go 规范](../go/AGENTS.md)第 9 节「两种模式共用的执行约束」。
- 忙时、暂停与恢复按 Quartz：到点时上次执行还没有结束的，等它结束再执行；错过不到 60 秒的逐个补，60 秒以上的合并为立即执行一次。暂停（`JobScheduler::change_status`）保留下次触发时间和排队中的手动触发，恢复后按同样规则补，暂停后新提交的手动触发照常执行。创建、修改、「同步」从当前时间重新计算，当前这一秒符合的立即触发；删除取消计时器与排队。执行中的不受暂停、删除影响。
- 默认单实例调度。`YUDAO_JOB_CLUSTER_ENABLE=true` 启用 [Go 规范](../go/AGENTS.md)第 9 节的 Redis 集群协议，调度脚本位于 `infra/src/job/{claim,owner}.lua`。每秒重读任务，保留未变更的计时器。认领只用 Redis，取得锁后普通读库复核：自动触发要求任务仍开启、处理器与 CRON 未变，按库里的最新参数执行；手动触发只要任务未删除就按触发时的定义执行。Redis 时间早于计划时刻 5 秒以内（本机时钟偏快）时，等到点后只再认领一次，等待期间不持锁；早得更多的跳过并记警告。执行锁被占用时每 200 毫秒再认领，不持锁；复核通过、开始执行前才记计划水位，其它实例据此推进到下一次。认领、复核出错或任务定义已变时每秒再认领。
- 创建执行日志失败时不调用处理器，本次按失败处理、照常重试；`execute_index`、`result` 超出列宽时由数据库拒绝，不截断。续租发现锁已易主时立即取消处理器；续租请求出错时每秒重试，到租约到期前 5 秒仍未确认也取消，执行日志记失败。重试前续租没有得到确认就不再重试。创建、修改任务时先锁 `infra_config` 中编号最小的系统配置行再查重，各实例不会存入同名处理器。
- 停机：`JobScheduler::stop` 与 HTTP 排空同时进行，先停止触发，不再开始排队的触发和失败重试，等执行中的处理器结束；停机期限前 3 秒仍未结束的取消，执行日志记失败并释放租约。随后在同一期限内等待客户端已断开的写请求与 API 日志写入（`ApiLog::wait`）、进程内事件。

### Excel

- `framework::excel` 用 `rust_xlsxwriter` 写、`calamine` 读。导出一律写 XLSX、文件名沿用 Java 的 `.xls`，`Content-Disposition: attachment;filename=<URL 编码>`、`Content-Type: application/vnd.ms-excel;charset=UTF-8`；表头样式与列宽按 Java `DefaultStyle`/列宽策略。
- 单元格按 Java 字段类型：Long 文本、Integer/Double 数值、Boolean 布尔、LocalDate 日期、LocalDateTime 日期时间、null 空、字典值找不到写空串。
- 导出接口先按分页接口校验参数，再 `PageParam::without_paging()`（`PAGE_SIZE_NONE`）查全量；路由用 `apilog::with_operate_type(.., operate_type::EXPORT)` 把访问日志的操作类型记为导出（5）。字典列经 framework 的 `dict::DictDataApi` trait 取数（system 实现，server 注入 infra），包含停用项。
- 读取按表头文字匹配列、读全部工作表、跳过空行、文本按 Java `String.trim()` 去首尾空白（Fesod `autoTrim`）。任何一个工作表解析失败都整体报错，解析完成后才进入业务写库。
- zip 格式在解析前逐条目流式解压检查：实际解压总量上限 256 MB、单条目超过 100 KB 后压缩比不超过 100 倍（POI `ZipSecureFile`），`.xml`/`.rels` 条目按严格 XML 检查结束标签（calamine 对不匹配的结束标签宽松，Java SAX 直接失败）。生成与解析放到 `spawn_blocking`，不占异步工作线程。
- 用户导入（`system::user::import` + `UserService::import_user_list`）：`updateSupport` 取查询串与 multipart 表单字段（Spring 布尔转换），整批一个 `READ_COMMITTED` 事务；逐行失败原因的格式、「第 N 行」兜底与键覆盖保持位置都按 Java；初始密码经 infra `api::get_config_value_by_key` 读取；禁用的用户在事务内吊销令牌、提交后清缓存。

### 邮件

- 账号、模板、日志三张表忽略租户。发送接口按 Java 把当前管理员的邮箱（合法时）排在收件人最前，非法邮箱按 Hutool `Validator.isEmail` 静默丢弃，校验与写日志在请求内完成。
- 模板开启时写 INIT 日志成功后发布 `MailSendMessage` 本地事件，`Ctx::new` 注册的异步监听器负责发送并回写 SUCCESS/FAILURE，HTTP 排空后在同一停机期限内等待在途消费结束（Java Spring 事件 + `@Async`），模板关闭时只写 IGNORE；后台读不到账号时日志停在 INIT（同 Java）。
- 正文按 Jsoup 规则处理（`scraper`/html5ever 解析，`<pre>` 改 `<div>`，完整文档保留 doctype 的 PUBLIC/SYSTEM 标识），期望值按 Jsoup 1.24.1 实测输出核对；标题替换参数后按 Java 的替换链反转义。
- SMTP 用 `lettre`（rustls，系统信任库 `rustls-native-certs`，`SSL_CERT_FILE` 可指定）：`sslEnable` 为隐式 TLS，只开 `starttlsEnable` 为服务端支持时升级，服务端声明 PLAIN/LOGIN 时认证；直接驱动 SMTP 连接，连接、STARTTLS、认证、投递每步按账号 `timeout`（毫秒，0 时 60 秒）限时。

### 短信

- 渠道、模板、日志、验证码四张表忽略租户（验证码另按签发租户绑定，见 [DIFF.md](DIFF.md)）。五个渠道（阿里云 ACS3、腾讯云 TC3、华为云 SDK-HMAC-SHA256、七牛 HMAC-SHA1、钉钉机器人调试）在 `sms::client` 里直接用 `reqwest`（rustls，不跟随重定向，连接 10 秒、整体 30 秒）签名请求，不引入云厂商 SDK；签名函数为纯函数，单元测试的期望值来自对 Java 客户端签名逻辑的实测输出。腾讯云、华为云的 `apiKey` 为「密钥 应用编号」，按最后一个空格拆分。模板参数按模板内容出现的顺序（不去重）取值，阿里云、七牛的参数对象按 Java `LinkedHashMap`/`HashMap` 去重。
- 发送在请求内校验并写日志（模板与渠道都开启写 INIT 后 `tokio::spawn` 后台发送并回写结果，否则写 IGNORE），后台建不出客户端时日志停在 INIT（同 Java）；客户端报错记 `api_send_code=EXCEPTION`。回调 `/system/sms/callback/{aliyun,tencent,huawei,qiniu}` 免登录、免租户。
- 验证码（`sms::code`）：发送间隔按手机号 + 场景、每日条数按手机号（`today_index`）、IP 每日与每小时条数用与 Java 相同的 Lua 脚本在 Redis 计数（小时额度占用失败时归还当日额度），校验错误次数同样在 Redis 计数，超限报 1_002_014_006。配置 `SystemConfig::sms_code`（默认间隔 1 分钟、有效 10 分钟、每日 10 条、IP 每日 20 条/每小时 10 条、错误 5 次，验证码范围 `YUDAO_SMS_CODE_BEGIN`/`YUDAO_SMS_CODE_END`，默认 100000–999999）。
- `SystemConfig::sms_api_base_override`、`social_api_base_override` 只给测试用：把第三方请求改发到本地地址，保留路径、查询串与 `Host` 头。

### 文件存储

- 存储器：DB、LOCAL、FTP（`suppaftp`，被动模式带 NAT 兜底）、SFTP（`russh` + `russh-sftp`，只支持密码认证、不校验主机指纹，与 Java 相同）、S3（`rusty-s3` 签名 + `reqwest`，rustls）。每次操作新建连接，配置改动立即生效；建过的客户端留在进程内（`FileClients`，同 Java `FileClientFactoryImpl`），用过的配置删除或只改 `storage` 后仍按原存储器下载、删除，没有用过（含重启后）时为系统异常。
- `/infra/file/presigned-url` 只有 S3 主配置可用（PUT 与 GET 签名 24 小时），其它存储器与 Java 一样返回 500「系统异常」。

## 10. 宏

- 没有宏 crate。操作日志用 `framework::operatelog::{OperateLog, Diff}` 普通函数实现。新增宏之前，先确认普通函数或泛型做不到。
- 确需新增时按下面的约束建 `rust/framework-macros`（package `yudao-framework-macros`），并同步更新第 2 节：设置 `proc-macro = true`，不依赖 framework；framework 依赖它并重新导出，业务 crate 只依赖 framework。宏只做语法解析和代码生成，上下文、差异计算、队列和写库这些运行时逻辑留在 `framework::operatelog`，展开后的代码用 `::yudao_framework::` 绝对路径调用。模板或参数不合法时，给出指向原位置的编译错误。

## 11. Cargo features

- 默认构建不包含外部消息中间件的 SDK，只有进程内发送。多实例部署按需启用：

| feature | 作用 | 依赖 |
| --- | --- | --- |
| `ws-redis` | Redis 发送器 | redis-rs 本来就是默认依赖 |
| `mq-kafka` | Kafka 发送器 | `rskafka`，纯 Rust，只启用明文连接 |
| `mq-rabbitmq` | RabbitMQ 发送器 | `lapin`，rustls + 系统信任库 |
| `mq-rocketmq` | RocketMQ 发送器 | `rocketmq-client-rust` 及其 model/protocol/runtime |

- framework 与 server 使用同名 feature，由 server 转发。WebSocket 与 SSE 共用同一组。
- 可选集成的依赖声明为 `optional = true`，feature 用 `dep:` 启用依赖，适配器代码放在 `#[cfg(feature = "...")]` 下。
- feature 只增加能力，不改变已有行为。任意组合都应当能编译。
- 运行时用第 9 节的发送器类型在已编入的实现里选择。配置了没有编入的实现时，启动报错并列出可用项。
- 适配器随实际需求实现，不预先写空壳。
- RocketMQ 客户端类型嵌套很深：framework 在启用 `mq-rocketmq` 时把 `recursion_limit` 提到 512，发布端以 trait 对象保存，依赖 framework 的 crate 不需要再改递归上限。

## 12. 验收命令

### 静态检查与单元测试

在 `rust/` 下执行：

```bash
cargo fmt --all -- --check
cargo clippy --workspace --all-targets -- -D warnings
cargo test --workspace
```

- 单元测试写在被测模块旁的 `#[cfg(test)]` 里。跨模块的集成测试放在 crate 的 `tests/`，差分样本与 Java 探针放所属 crate 的 `tests/fixtures/`（R5、R23）。`infra/src/job/testdata/` 与 `infra/src/file/filetype/testdata/` 放在模块旁是现有的例外，新样本不照搬。
- 校验、数据范围计算、Cron（对照 `infra/src/job/testdata/` 的 Quartz 实跑样本）、验证码判定、字段差异、序列化这些纯逻辑，不连数据库就能测。
- 改到可选 feature 下的代码时，带上该 feature 再跑一遍 clippy 和 test。改动依赖后，用 `cargo tree` 确认默认构建没有带进外部中间件的 SDK。
- 用 `#[allow(...)]` 关掉 clippy 警告时写明原因。

### 集成测试

依赖数据库的测试标为 `#[ignore]`，用 `cargo test --workspace -- --include-ignored` 运行。只跑默认命令时不报告这些测试通过。

- 用真实的 MySQL、PostgreSQL 和 Redis，不用内存替身代替数据库。`YUDAO_TEST_DATABASE_URL`（`mysql://…` 或 `postgres://…`）与 `YUDAO_TEST_REDIS_URL` 指向专用库，用对应的根 SQL 初始化。测试会写入并删除名称以 `rust-it` 开头的租户，不要指向开发或生产库。
- 临时起库示例（在仓库根执行，用 `docker port` 查端口，MySQL 等日志第二次出现 `ready for connections` 后再连，用完删除容器）：

  ```bash
  docker run -d --name yudao-rs-it-<后缀> -e MYSQL_ROOT_PASSWORD=<密码> -e MYSQL_DATABASE=yudao \
    -p 127.0.0.1::3306 -v "$PWD/sql/mysql/ruoyi-vue-pro.sql:/docker-entrypoint-initdb.d/init.sql:ro" \
    mysql:8.4 --character-set-server=utf8mb4 --collation-server=utf8mb4_unicode_ci
  docker run -d --name yudao-rs-it-redis-<后缀> -p 127.0.0.1::6379 redis:7-alpine \
    redis-server --requirepass <密码>
  ```

  PostgreSQL 用 `postgres:17-alpine`，就绪后在容器内用 `psql -v ON_ERROR_STOP=1` 导入 `sql/postgresql/ruoyi-vue-pro.sql`。`tests/common` 首次连接时执行 `postgresql-after-import.sql`（第 8 节）。
- 需要外部依赖的用例另读下面的变量，格式见各测试文件头。依赖只绑 `127.0.0.1`，由本轮新建、用完删除。

| 用例 | 环境变量 |
| --- | --- |
| `server/tests/mail.rs` | `YUDAO_TEST_MAILPIT_PLAIN`、`YUDAO_TEST_MAILPIT_STARTTLS`、`YUDAO_TEST_MAILPIT_TLS`，`SSL_CERT_FILE` 指向临时 CA |
| `server/tests/file_storage.rs` | `YUDAO_TEST_FTP_URL`、`YUDAO_TEST_SFTP_URL`、`YUDAO_TEST_S3_URL`（含公开读桶 `it-public`、私有桶 `it-private`，路径风格） |
| `server/tests/push_cluster.rs` | 只需 Redis，加 `--features ws-redis` |
| `websocket::message_bus::cluster_tests`（framework） | `YUDAO_TEST_RABBITMQ_URL`、`YUDAO_TEST_KAFKA_BOOTSTRAP_SERVERS`、`YUDAO_TEST_ROCKETMQ_NAME_SERVER`，加对应 feature |

- 消息队列用例另给 `YUDAO_TEST_RABBITMQ_CONTAINER`、`YUDAO_TEST_KAFKA_CONTAINER`、`YUDAO_TEST_ROCKETMQ_BROKER_CONTAINER`（同时给 `YUDAO_TEST_ROCKETMQ_INNER_NAME_SERVER`）时，会暂停、停止再启动该 Broker，验证断线恢复。容器须是本轮专用且映射固定端口。
- 写集成测试时：
  - 带租户的表至少有一个两租户用例，数据范围覆盖五种取值。
  - handler 的测试断言 HTTP 状态、`code` 和 `msg`，至少包含一个单一字段的校验失败和一个无权限。
  - 事务用例覆盖成功提交后才触发副作用，以及内层写入失败或外层回滚时没有成功日志和事务内推送。
  - 数据由测试自己创建，标识带本轮唯一后缀，结束时按本轮的编号或精确业务键删除，不按旧前缀扫描删除。
  - 依赖日期、小时的断言先等到所需时间窗落在服务时区的同一天（同一小时）内。
  - 临时触发器、Redis ACL 与 `CLIENT PAUSE` 这类故障注入，用析构守卫保证中途 panic 时也恢复。
  - 第三方平台用测试进程内的本地 HTTP 或 SMTP 服务代替，并按各家规则核对签名、`Host` 与请求体。

`server/tests/` 按主题分文件，改到相应行为时先跑对应文件：

| 主题 | 文件 |
| --- | --- |
| 登录、令牌、验证码 | `auth`、`auth_tenant_edges`、`auth_register_qrcode`、`captcha`、`token_tenant`、`token_cache_fault`、`token_cache_retry`、`oauth2_admin`、`oauth2_token_sequence` |
| 租户、序列、表结构检查 | `tenant_pre_login`、`tenant_get_id_by_name`、`tenant_sequence`、`sequence_check`、`schema_check`、`explicit_id` |
| System 管理端 | `system_admin`、`system_menu_post`、`mail`、`mail_failure_redaction`、`sms`、`sms_receipt_cleanup`、`social`、`config_id_and_blank_like` |
| 公告、推送、任务 | `batch_c`、`push_lifecycle`、`push_cluster`、`sse_shutdown`、`job_reconcile` |
| 地区、数据源、代码生成、Excel | `batch_d`、`codegen`、`excel` |
| 文件与日志 | `file_storage`、`file_db_concurrency`、`file_upload_compensation`、`api_log_body`、`log_redaction` |

### 生成文件登记

- `infra/build.rs`：构建时扫描 `infra/resources/codegen/**/*.vm`，在 `OUT_DIR` 生成「classpath 路径 → 内容」列表编进二进制；不入库，`cargo build -p yudao-module-infra` 自动重建。
- `framework/tests/fixtures/web/jackson-binding.java.out`：由同目录 `JacksonBindingProbe.java` 读取 `jackson-binding.cases` 生成，重建命令写在探针文件头（Jackson 2.21.4）。
- `framework/tests/fixtures/web/local-date-java-probe.tsv`：首行注明来源，原样复制自 `nodejs/src/framework/web/json/testdata/local-date-java-probe.tsv`，随该文件更新。
- `framework/tests/fixtures/message_bus/*.json`：由 9be291b8 的消息类与 Spring 风格 `ObjectMapper`（含 `NumberSerializer`）离线生成，仓内没有生成器。
- `infra/tests/fixtures/codegen/golden.json`：Java `CodegenEngine`（9be291b8）对同目录 `fixtures.json` 的输出摘要，仓内没有生成器；`CODEGEN_GOLDEN_DUMP=<文件>` 只导出 Rust 侧的完整输出用于比对（见 `codegen::golden_tests` 模块说明）。
- `server/tests/fixtures/codegen_{mysql,postgres}_meta.json`：Java 读取探测表的实测结果（见 `tests/codegen.rs` 文件头），仓内没有生成器，与 `e2e/support/fixtures/` 的同名文件各自维护（R12）。
- `infra/resources/tika/tika-mimetypes.xml`：原样取自 tika-core 3.3.1 的 jar，来源与移植范围见同目录 `NOTICE`。`infra/src/file/filetype/testdata/tika_cases.zip` 是 Java 实跑结果，生成程序同 Go 的 `internal/infra/file/filetype/testdata`。
- `infra/src/job/testdata/`：Quartz 2.5.2 在 JDK 17 上的实跑结果，与 `go/internal/framework/job/testdata` 的同名文件相同。分发源码或二进制时附带 `infra/src/job/` 的 `LICENSE`、`NOTICE`。

### HTTP E2E

规则见 [e2e/AGENTS.md](../e2e/AGENTS.md)。在仓库根运行，先构建服务：

```bash
(cd rust && cargo build -p yudao-server)
e2e/run.sh rust --db mysql
e2e/run.sh rust --db postgresql
e2e/run.sh rust --only test_job_cluster --db mysql --server-env YUDAO_JOB_CLUSTER_ENABLE=true
e2e/run.sh rust --native test_rolling_start --db postgresql   # 滚动启动与序列检查，只在 PostgreSQL 有效
bash e2e/rust/codegen_native.sh                               # 原生后端生成物，默认两种库各一遍
```

- 默认另起点选、图片文字两种验证码的实例，`test_job_cluster`、`test_push_cluster` 用点选实例作第二个实例。用 `--pattern` 只跑其它模块时不起，要加 `--instances 2`。
- `test_push_cluster` 要带对应 feature 构建服务（如 `--features ws-redis`）。发送器类型和 MQ 地址用 `--server-env` 传入，MQ 自己另起，见 e2e/AGENTS.md 第 5 节。
- `codegen_native.sh` 建探测表并生成代码，按生成的 `mod.rs` 接入步骤接入 `rust/` 的临时副本，执行 `fmt`、编译与 Clippy，再用新库跑 CRUD、权限、租户隔离和导出。字典列在两模块都应导出实际标签，只有逻辑删除列配置字典时不应引入字典依赖。生成的菜单 SQL 沿用 Java 模板，PostgreSQL 上要先按 `mod.rs` 的说明临时设置 `system_menu.id` 的序列默认值。改动其工作目录处理时，另跑 `python3 -I e2e/rust/codegen_native_workdir_check.py`。

### Vue3 浏览器

- 服务连接专用库。前端用 `VITE_BASE_URL=http://127.0.0.1:<服务端口>` 启动，登录后逐页检查，截图不入库。
- 验证码关闭时两端同时设 `YUDAO_CAPTCHA_ENABLE=false`、`VITE_APP_CAPTCHA_ENABLE=false`；另开一轮打开验证码，真实拖动滑块完成登录。
- `/infra/sse` 页面需要 `YUDAO_SSE_ENABLE=true`。
- 种子的主文件配置是外部 S3 示例，上传前先把本轮的 DB 存储设为主配置，并把 `domain` 改成实际服务端口。
- 短信页面和短信登录先关闭种子渠道，使发送只记 IGNORE、不出网，结束后恢复。

汇报按根规范第 7 节，并写明测试实际连接的数据库。

## 13. 范围边界与待定事项

- 首批对照的管理端是 Vue3 Element Plus。
- 不在范围：OAuth2 开放接口（`/system/oauth2/*`，授权码、令牌、校验与用户信息）、infra 代码生成示例 Controller、微信公众号 JS-SDK 签名、小程序手机号/小程序码/订阅消息/发货信息等微信 API 与 `send-subscribe-message` 测试接口。
- App 端只提供地区树、按类型查询字典数据（均免登录、需要租户）与按域名查租户（免登录、忽略租户），管理员令牌访问 App 接口返回 403。
- IP 查询只读 IPv4 的 v2 XDB，IPv6 的处理见 [DIFF.md](DIFF.md)。
- 根 PostgreSQL 脚本的租户序列落后于种子角色（第 8 节），是否修正根 SQL 待定，当前由部署脚本处理。
- 待定：浏览器 E2E 工具、MSRV。

## 14. 与 Java 的差异

- 有意与 Java 不同的行为记在 [DIFF.md](DIFF.md)，写明原因、影响的接口和验证来源；没有记录的差异按缺陷处理。
- 编码、写测试和评审改到对外行为（HTTP 返回、线格式、数据行、缓存、日志、推送报文）时，同批读 DIFF.md 里对应模块的条目；行为与 Java 不同的改动在同一次改动里新增或更新条目，改回 Java 行为时删除条目。未经验证的功能不因迁移条目而改变状态。
