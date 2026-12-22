# Rust 实现规范

继承[根规范](../AGENTS.md)，这里只写 Rust 的做法。有意与 Java 不同的行为记在 [DIFF.md](DIFF.md)，改到对外行为时同批读并更新（第 14 节）。

## 1. 现状

- Cargo workspace 已建立，现有成员是 `yudao-server`、`yudao-framework`、`yudao-module-system`、`yudao-module-infra`。`yudao-framework-macros` 未建：操作日志用 `framework::operatelog` 的普通函数已能表达（见第 10 节）。检查与测试命令见第 12 节。
- 已实现：登录纵链（验证码、注册、账号登录、扫码登录、令牌、权限信息、登出）与租户校验；system 的用户（含个人中心）、角色、菜单、权限分配、部门、岗位、字典类型与数据、租户与租户套餐、操作日志与登录日志查询；infra 的参数配置、文件与文件配置（DB、LOCAL 存储）、API 访问日志与错误日志（记录与查询）；批次 C：system 的通知公告（含 WebSocket/SSE 推送）、站内信模板/发送/消息，infra 的定时任务与执行日志（进程内单节点调度器）、Redis 监控、SSE 配置与演示发送、WebSocket 演示监听器，以及 `/infra/ws`、`/infra/sse/*` 长连接（`framework::websocket`、`framework::sse`），多实例推送的 Redis、Kafka、RabbitMQ、RocketMQ 发送器（可选 feature，见第 11 节，报文与 Java 互通）；批次 D：system 的地区树与 IP 查地区（`system::ip`、`framework::ip`，内嵌 Java 同版本 `area.csv`、`ip2region.xdb`），infra 的数据源配置（MySQL、PostgreSQL JDBC 地址真实连接校验，密码按 Java `EncryptTypeHandler` AES 加密）与代码生成（`infra::codegen`：内置 Velocity 解释器渲染 Java 原版 106 个模板与 7 个 Rust 原生后端模板 `codegen/rust/*.vm`，表结构读取 MySQL 与 PostgreSQL；后端默认输出 Axum + SeaORM 的单表增删改查与导出 Excel（`YUDAO_CODEGEN_BACKEND=rust|java`），范围外的表（含 PostgreSQL 实际列类型为枚举、`timestamptz`、`bit(n)`、域等的表）与开启导入时照旧输出 Java 后端，范围与差异见 `codegen::rust` 模块文档与 [DIFF.md](DIFF.md)）。未实现的接口见第 13 节。
- SeaORM 启用 `sqlx-mysql` 与 `sqlx-postgres`，连接串的协议决定后端。两种库都跑过全量集成测试与 HTTP E2E（MySQL 8.4、PostgreSQL 17，见第 12 节）。
- 已确认的选型：Axum + Tower、Serde、validator、SeaORM（MySQL 与 PostgreSQL）、redis-rs、utoipa、tracing、testcontainers-rs。代码生成不用模板库，用自写的 Velocity 2.4.1 兼容子集（`infra::codegen::velocity`）；早先计划的 MiniJinja 已放弃。其它依赖没有选定，见第 13 节。
- 工具链用 `rust/rust-toolchain.toml` 锁定为 1.100.1，需要 rustup 1.23 及以上。

## 2. Workspace 与依赖方向

```text
rust/
├── Cargo.toml       # members = ["framework", "system", "infra", "server"]
├── DIFF.md          # 与 Java 的差异（第 14 节）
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
- `framework::protection` 提供限流和幂等路由包装，测试覆盖自定义键、计数、失败清理和后端错误。Java 基线的 System 与 Infra 没有启用这些注解，只有业务接口需要时才接入。
- framework 需要业务能力时（令牌校验、权限判定、租户校验、字典、操作日志和 API 日志的写入），在 framework 定义 trait，由 system 或 infra 实现，server 注入。
- infra 不依赖 system。system 只通过 infra 的 `api` 模块调用它，目前是参数配置、WebSocket 发送和 SSE 发送。
- 不新增顶层 crate。先用模块和 feature 隔离，有独立复用、独立发布的需要或实测的编译成本时再提出拆分。
- 命名与 util 边界（后续实现和相关模块重构时遵守）：
  - 模块名按根规范第 5 节用 Java 的领域词。system 的地区与 IP 查询模块叫 `ip`（Java `controller/admin/ip`），实体与接口仍用 Area 的词（`AreaController`、`/system/area/*`）。
  - WebSocket 与 SSE：framework 下 `websocket`、`sse` 两个独立模块，各自持有本协议的会话表与发送入口（`WebSocketMessageSender`、`SseMessageSender`，对应 Java 同名类及 `*SessionManager`）；infra 的 `websocket`、`sse` 模块放演示监听器与 SSE 接口，infra `api` 分别提供 `WebSocketSenderApi`、`SseSenderApi`，system 的公告推送只经它们发送。不对外暴露合并两种协议的类型，不把 push 当业务名；协议无关的连接工具在私有 `connection`。两个模块各是目录：`websocket/` 分 `sender`（会话表与发送入口）、`handler`（握手、连接循环与帧分发）、`message_bus/`；`sse/` 分 `sender`（会话表、发送入口与停机）、`handler`（连接与关闭端点、事件流）、`codec`（帧编码，Java `SseEventEncoder`）。
  - 多实例总线归 WebSocket：`websocket::message_bus` 持有推送总线（发送器类型、名称、启动与发布、收到后经投递回调交回会话表）与两种协议的总线报文（`wire`，Java `*WebSocketMessage`、`*SseMessage`），SSE 只经 `websocket` 的 crate 内入口（`BusMessage`、`Kind`、`Outbound`、`Deliver`）复用同一实现。消息中间件的连接、订阅、重连与发布在 `mq` 的私有适配器中（对应 Java `yudao-spring-boot-starter-mq` 与 Kafka、RabbitMQ、RocketMQ 客户端，`redis`、`kafka`、`rabbitmq`、`rocketmq` 各一个文件），只搬字节与 `tenant-id`、`__TypeId__` 头，不认识推送报文。依赖单向：`websocket::message_bus` → `mq`，`sse` → `websocket`，`mq` 不反向依赖。
  - util 放跨组件、没有专有领域的基础工具：不做 I/O、不定义加密格式或权限规则；除用户明确批准的 JSON 与时间两项外，不持有状态、不定义线格式。封装了这些的按能力命名成模块。`common` 只按根规范第 9.2 节收 exception、pojo、validation、util、enums 这几类明确共享的职责，不当笼统的收纳包（R14）。现有模块的归类：
    - `crypto`：Java `EncryptTypeHandler` 的字段加密格式（AES/ECB/PKCS5Padding、Base64、默认密钥），是持久化契约。迁移目标 `db/encrypt.rs`（#3）。
    - `ip`：加载并缓存内嵌的 `area.csv`、`ip2region.xdb`。Java 叫 `AreaUtils`、`IPUtils`，但带数据加载，归为数据能力，不是 util。
    - `redis`：建立连接、实现 `CaptchaStore`，是 I/O 适配。
    - `validation`：`url`、`mobile`、`email`、`length` 等判定函数是纯助手（对应 Java `ValidationUtils`），`Violations` 是校验结果收集器；归属清楚，留在 validation。邮箱判定有两套语义：`validation::email` 按 Hibernate `@Email`，system 邮件发送按 Hutool `Validator.isEmail`（`mail::format`），各自保留，不合并。
    - `common::util` 按数据类型分为 `json`、`time`、`str` 和 `long_set`，直接从子模块导入。`long_set::LongSet` 保留 Java `Set<Long>` 的去重、空值与遍历顺序语义。生成模板同样使用 `common::util`，不保留旧路径重导出。
      - `util::json`、`util::time`：用户明确批准归入 util 的基础工具。`json` 的 `JsonLong` 定义 Long 的 JSON 线格式（Java `YudaoJacksonAutoConfiguration`）；`time` 持有进程级时区（单一状态，server 启动时以 `init_time_zone` 显式设定，`time_zone` 读取），`now` 和毫秒换算都依赖它，`JsonDateTime` 定义时间的线格式。两者是序列化契约，改动按线格式对待。
      - `util::str`：跨组件重复的纯字符串助手，`trim_space_and_c0_controls`（只去两端 ≤ U+0020）与 `split_without_trailing_empty`（单字符分隔，去掉末尾空片段）。函数按具体行为命名，不用 `java_` 等来源前缀；对应的 Java 契约（如 `String#trim`、`String#split`）写在注释里。只收已在多个组件重复的实现，其它类型（如 `obj`）等实际有跨组件复用时再建，不预建空模块。
  - 只给一个模块用的助手跟着该模块走，例如 system 的 `support.rs`（`Actor`、编号集合 JSON 列读写）。跨模块复用的纯助手先放进最贴近的能力模块，没有专有领域的放 `framework::util`（迁移后为 `common::util`）。
- 目录迁移目标（根规范第 9 节，清单已批准，按批迁移并同步实际路径）：
  - 入口写法（根规范第 9.1 节、R2、R22）：单文件模块改成目录时，`mod.rs` 只做 `mod` 声明、`pub use` 与路由或处理器的注册装配，原实现按职责移到同级文件，保持现有公开路径；同级文件不与目录同名（避免 clippy `module_inception`）。现有 `mod.rs` 里带实现的（framework 的 `captcha`、`mq`、`sse`、`websocket`、`db`、`web`，system 的 `dict`、`ip`，infra 的 `redis`、`sse`、`websocket`）同样移到同级文件，逐项见迁移清单阶段 7。
  - framework：`error.rs` → `common/exception/`（`error_code.rs` 放 `ErrorCode` 与全局错误码，`error.rs` 放 `Error`、`Result`）；`validation.rs` → `common/validation/`（`violations.rs`、`rules.rs`）；`util/` → `common/util/`（R16）；分页与统一结果的数据类型从 `web/page.rs`、`web/response.rs` 迁到 `common/pojo/`（`page.rs`、`result.rs`），axum 的响应转换与提取器留在 `web`；公共枚举 `CommonStatus`、`UserType`、`Terminal`、`DateInterval` 进 `common/enums/`；`datascope.rs` → `datapermission/dept.rs`；`crypto.rs` → `db/encrypt.rs`；`security.rs` → `security/` 单包，同级文件 `context.rs`（`LoginUser`、`TenantContext`、`Caller`、请求头常量）、`backend.rs`（`SecurityBackend`、`Security`）、`authenticate.rs`（取令牌、认证层、`fallback`）、`access.rs`（`Access`、`permission`、`Authorize`）（#4、R2）；`apilog.rs` → `apilog/`（`access.rs`、`error.rs`、`middleware.rs`）；`tenant.rs` → `tenant/context.rs`；`dict.rs` → `dict/`（`api.rs`、`table.rs`）；`excel.rs` → `excel/`（`reader.rs`、`writer.rs`）；`ip.rs` → `ip/`（`area.rs`、`search.rs`）；`redis.rs` → `redis/connection.rs`；`operatelog.rs` → `operatelog/`（`log.rs`、`diff.rs`）；`job.rs` → `job/handler.rs`；`web` 下 JSON 适配（`jackson.rs`、`json_bind.rs`）进 `web/json/`，参数绑定（`params.rs`、`validated.rs`）进 `web/binding/`，HTTP 异常映射进 `web/exception/`；`connection.rs` → `websocket/connection.rs`，SSE 照旧内部复用；`websocket/message_bus/mod.rs` 按配置、收发、启动拆到同级文件；共享运行配置从 `server/src/config.rs` 抽到 `config/runtime.rs`。Starter 枚举按根规范第 9.2 节进各领域。
  - system：`dept/dept/*` 展平到 `dept/`，`dept/post/` → `post/`；`tenant/tenant/*` 展平到 `tenant/`，保留 `tenant/package/`；`security_backend.rs` → `security/backend.rs`；`permission` 的共享 service 留父层，授权专用部分进 `permission/grant/`（R7）；`sms`、`mail` 按 R17 的门槛拆；`job.rs` → `job/`（`mod.rs` 只声明并保留注册装配 `job_handlers()`，`token.rs`、`demo.rs`）；`enums.rs`、`error_code.rs` → `enums/`，每个枚举一个文件；`social/provider/` 已按平台分文件，`mod.rs` 的类型、配置、授权参数移到同级 `types.rs`、`config.rs`、`authorize.rs`，只留声明、导出与平台工厂。
  - infra：`datasource/mod.rs` 拆成 `handler.rs`、`dto.rs`、`service.rs`、`repo.rs`、`jdbc.rs`，`mod.rs` 只留声明与路由装配；`api.rs` → `api/`（`config.rs`、`websocket.rs`、`sse.rs`、`logger.rs`，保留原导出）；`file` 的存储实现进 `file/client/`（原 `client.rs` 拆成 `config.rs`、`dispatch.rs`，`local.rs`、`ftp.rs`、`sftp.rs`、`s3.rs` 原名移动）；`codegen` 分 `engine/`（含 `velocity/`、Rust 原生生成）与 `meta/`，模板文件保留在 `infra/resources/codegen/`，`build.rs` 的扫描与资源键不变（R6）；`error_code.rs` → `enums/`。
  - 测试资源：`framework/src/websocket/message_bus/fixtures/` 的 8 个报文与 `framework/src/web/fixtures/` 的探针及样本移到 `framework/tests/fixtures/` 分组保存，同批改 `include_str!`（R5）；`infra/testdata/codegen/` 已随 codegen 迁到 `infra/tests/fixtures/codegen/`（R23）；`server/tests/fixtures/` 已符合。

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
- 功能目录名取 Java `controller/admin` 下的包名（如 `notify`、`job`、`ip`），Java 一个包里有多个功能时可以再分子目录（如 `permission/role`）。约束和现有不一致处见第 2 节「命名与 util 边界」；函数名按上一条。

## 4. Handler 与 DTO

- handler 只做三件事：取参、调用 service、包装响应。业务规则、数据库和 Redis 访问都不写在 handler 里。
- Axum 的类型只出现在 `handler.rs` 和 framework 的 web 模块。service 与 repo 的签名里没有 Axum 类型。
- 请求体和查询参数用 framework 的 `ValidatedJson`、`ValidatedQuery` 提取。校验失败的响应按根规范第 4 节：HTTP 200，`code` 为 400，`msg` 是「请求参数不正确:」加首个字段错误。
- Java 的跨字段校验用 validator 的 schema 函数。Java 的分组校验改在 service 里按开关显式判断。
- 每条路由带 Java 的权限码，字符串与 Java `@PreAuthorize` 里的一致。免登录的接口显式标出。Spring MVC 先绑定、校验参数（400），再由 `@PreAuthorize` 判权限码（403）：路由写成 `post(permission(handler, "code"))`，`security::permission` 包装 handler，先提取并校验全部参数再判权限码；handler 内按条件判不同权限码时用 `security::Authorize::has_permission`（OAuth2 管理端）。
- 路由写 `#[utoipa::path]`，DTO 派生 `ToSchema`。字段说明可以后补，路径、方法和参数位置要与 Java 一致。
- JSON 请求体（`ValidatedJson` / `parse_json_body`）由 `web::json::json_bind` 按 Jackson 2.21.4 默认配置绑定：请求体先按 Jackson 的词法读成保留成员顺序、重复的键与数字原文的文档树，再按目标类型逐值转换，结果与错误按 Jackson 边读边绑定的语义（先出现的错误先报）。做法与 Jackson 不同：先建保序树再绑定；结构体不收重复字段，被覆盖的复合成员从根值起沿路径重新绑定（`Map` 与通用 JSON 值的重复成员在主绑定里逐个交出），可空字段收到按 null 处理的文本时整遍重来（每个类型位置最多一次）。行为与 Java 一致之处由探针夹具逐条比较；额外的算法开销（树的内存、重绑与重来的遍数）按源码有界，值个数上限 200000，普通业务请求的访问次数比由单测 `work_is_linear_for_business_bodies` 实测，没有做吞吐或延迟的性能测试，见 `json_bind` 模块文档「工作量与内存」。转换同 Jackson 各类型的反序列化器：整数收小数（向零截断）与数字字符串（`Long.parseLong`），布尔收 `true`/`True`/`TRUE` 等文本与整数（非 0 为 true），字符串收数字原文与布尔；数值、布尔字段收到去首尾空白后为空或为 `null` 的文本得 null（前端表单常提交 `deptId: ''`），字符串字段的 `""` 原样保留；转不了的字符串报 `请求参数类型错误:{原文}`，结构不符（对象、数组给标量，布尔给数值等）报 `请求参数类型错误:{字段路径}`，超出 Java 类型范围、数字长度超过 1000、嵌套超过 1000 层与语法错误为系统异常。重复的键逐次绑定，任一次失败即失败、全部成功取最后一次；根值之后的内容不读；根值为 `null` 报「request body 缺失」。可空集合、对象字段收到 `""` 按 null 接受，比 Java 宽松，其余差异见 [DIFF.md](DIFF.md)。对照用例与 Java 实测结果在 `framework/tests/fixtures/web/`（R5），改动绑定规则时用其中的 `JacksonBindingProbe.java` 重跑并更新两份夹具。`web::jackson` 的 `integer`、`long`、`string_list` 供需要按原文判定的字段选用（`#[serde(default, deserialize_with = …)]`，目前用于 OAuth2 客户端保存请求），通用绑定把字段的请求体原文交给它们，重复的键逐次交一遍；值里其后才出现语法错误时只交出已读到的部分（对象为 `{}`，数组为已读完的成员），字段据此报的 400 先于语法错误（与 Jackson 实测一致）。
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
- 创建租户共享锁套餐，分配角色菜单先共享锁租户再共享锁套餐。换套餐在 `READ COMMITTED` 下先排他锁租户，再按编号升序共享锁相关套餐。更新与删除套餐先排他锁套餐，在事务内检查引用或同步菜单，避免并发授权用到已收回的权限。
- 确认事务提交成功后，最外层 service 直接清理相关缓存，再派发成功操作日志和本次写入产生的推送。回滚或提交结果不确定时不派发成功事件。P1 的独立公告推送入口直接读取已保存的公告，支持 WebSocket 和 SSE。
- 创建租户、重置密码等流程里，内层用 `framework::operatelog` 的普通函数只生成日志数据，由外层收集并在提交成功后入队。
- 普通缓存失效失败要记录，由 TTL 兜底。权限撤销、令牌失效首版以数据库为准，查询失败时拒绝授权。提交后的缓存清理、日志和在线推送失败单独记录。日志和在线推送尽力交付，进程崩溃时可能丢失。
- 首版只使用上述事务边界。出现需要局部回滚的用例时再评估 `SAVEPOINT`，出现跨用例复用或可靠投递需求时再评估提交后队列或 outbox。
- 文件元数据与存储内容（`infra::file::service` 模块说明为准）：DB 存储器上传时 `infra_file_content` 与 `infra_file` 同一事务写入；外置存储（LOCAL、FTP、SFTP、S3）先写存储再登记，登记失败时保留对象并返回错误，避免误删其他实例的同路径上传；删除与 Java `FileServiceImpl` 相同，不开事务：单个先删存储内容再删记录，批量按编号逐个删内容、最后一次删全部记录，存储失败即返回错误、记录都保留（批量时之前的内容已删除）。不检查是否还有其它记录指向同一 `(configId, path)`：同日同名重复上传共用一个对象，删除其中一条后其余记录读不到内容。SFTP 远端文件缺失时删除失败并保留记录。登记失败可能留下孤儿对象。

## 8. 双库

- 同一份代码支持 MySQL 和 PostgreSQL，方言由连接的后端决定。
- 应用不改 schema，也不引入迁移框架。启动时只读检查所需的表和列，缺失时报错退出。数据库初始化使用仓库根 `sql/<db>/ruoyi-vue-pro.sql`，两种库都用原样的脚本验收（第 12 节）。
- OceanBase MySQL 模式：按租户的 `open_cursors` 设置每连接预处理缓存。若上限是 50，给 `YUDAO_DATABASE_URL` 增加查询参数 `statement-cache-capacity=32`，为执行中的语句留出余量；SQLx 默认缓存 100 条，超限会报 5930。
- 主键在 MySQL 用自增，在 PostgreSQL 先取 `<表名>_seq` 的下一个值再写入。两者都经 framework db 模块的统一入口 `db::insert`、`db::insert_many`、`db::insert_get_id`、`db::insert_returning`（Java `@KeySequence` 与表名不一致的实体用 `db::insert_with_sequence`：9be291b8 只有刷新令牌，与访问令牌共用 `system_oauth2_access_token_seq`；server 启动时 `db::check_sequences` 只读确认该序列已越过两张表已用的主键，否则报错退出；租户序列 `system_tenant_seq` 落后于 `system_tenant.id`、`system_role.tenant_id` 时只记警告，见 [DIFF.md](DIFF.md)），业务代码不直接写 `nextval`，也不给表加默认值；工作区 `clippy.toml` 禁止直接调用 sea-orm 的 `EntityTrait::insert`/`insert_many` 与 `ActiveModelTrait::insert`。
- PostgreSQL 部署：根 SQL 保持 Java 原样，服务启动只读检查、不改序列。导入根 SQL 之后、首次经接口创建租户之前，以及从共用令牌序列之前的 Rust 版本升级时，由部署方执行一次 `rust/deploy/postgresql-after-import.sql`：把 `system_tenant_seq` 推到 `system_tenant` 与当前 schema 里整数 `tenant_id` 列已用的最大编号（原样导入为 167，而种子 `system_role` 已有租户 167～172 的角色），把 `system_oauth2_access_token_seq` 推到两张令牌表已用的最大主键；只前移、不回退当前值、不改数据，可重复执行。执行前停掉所有从这两条序列取号、建租户或写带 `tenant_id` 表的程序（本服务新旧版本、Java 及其它实现、迁移任务）并断开连接，执行期间没有并发取号；账号需要表的读权限（能读到全部行）与序列的 `SELECT`、`UPDATE`。候选表从 `pg_catalog` 列出（`information_schema` 只列账号有权限的表与列，没有 `SELECT` 的自定义表会被静默跳过），读不到的表报 permission denied 退出；行级安全策略对执行账号生效的候选表（`row_security_active` 为真，策略只放出部分行、最大编号会偏小）在读之前即报错并列出表名，脚本不关闭、不绕过策略，改用表的所有者（未 `FORCE`）或 `BYPASSRLS` 账号执行；两条序列在同一段里先读完、确认要前移的序列都有 `UPDATE` 再 `setval`（`setval` 不随事务回滚，缺权限时两条都不动，不会只推进租户序列）。末尾核对按同一候选重扫（同样先查行级安全），序列仍落后时报错。服务运行账号只需业务表读写与序列 `USAGE`：启动检查先读各表最大编号再读序列（滚动启动时其它实例照常签发不误报），无 `SELECT` 权限时读 `pg_sequences`，读不到下一个值（序列未取过号）记警告后跳过。`tests/common` 与 `e2e/rust/run.sh --db postgresql` 导入后执行同一文件。回退到 456d65b 之前（刷新令牌按表名取 `system_oauth2_refresh_token_seq`）的版本前，同样停掉现版写入方后执行 `rust/deploy/postgresql-before-rollback.sql`，把该序列推过刷新令牌表的最大编号（只前移、可重复执行）。
- 创建请求带 `id` 的（Java `BeanUtils.toBean` 把请求的 `id` 同名复制进实体后单条 `insert`），主键列经 `db::request_id(backend, req.id)` 赋值：MySQL（Java `IdType.AUTO`）非空非 0 时照写，主键冲突按系统异常，空或 0 由自增列生成；PostgreSQL（`IdType.INPUT` 加 `@KeySequence`，MyBatis `SelectKeyGenerator` 插入前无条件用 `nextval` 覆盖主键）忽略请求值、照常取序列。依据是 MyBatis-Plus 3.5.18.1 `Insert`、`TableInfo#getKeyInsertSqlColumn`、`TableInfoHelper#genKeyGenerator` 与 MyBatis 3.5.19 `SelectKeyGenerator` 源码。创建请求可带主键时，只取编号用 `db::insert_get_id`，读回整行用 `db::insert_returning` 并传入逻辑删除和租户条件。OceanBase 显式写入时可能不返回生成键，直接取写入值。MySQL 系负数按 Connector/J 生成键越界处理，在插入成功后报系统异常，由原调用方的事务决定是否回滚。
- PostgreSQL 脚本里 `system_social_user`、`system_social_user_bind` 的主键是 `numeric(20,0)`（MySQL `bigint unsigned`）：插入用 `insert_get_id` 取预先分配的序列值，不经 `RETURNING` 解码；查询经 `db::dialect::signed_id_select` 把 `id` 转成有符号 `BIGINT` 读取。其余实体字段与 PostgreSQL 列类型逐一核对过（594 个字段）。
- `deleted` 在 MySQL 是 `bit(1)`，在 PostgreSQL 是 `int2`。entity 不映射这一列，查询统一加 `deleted = 0`，逻辑删除写 `deleted = 1`，都经 framework db 模块（`not_deleted`、`mark_deleted`），不在各 repo 里各自处理；两种库的全量集成测试已覆盖。代码生成的业务表若 `deleted` 是布尔列（元数据 `BIT`/`BOOLEAN`，PostgreSQL `bool` 不能与整数比较）用 `not_deleted_bool`、`mark_deleted_bool`。
- MySQL 其余的 `bit(1)` 列在 PostgreSQL 是 `bool`，Rust 用 `bool`。`tinyint` 和 `int2` 用 `i16`。`datetime` 和 `timestamp` 用不带时区的日期时间类型。
- `create_time`、`update_time`、`creator`、`updater` 由应用写入。PostgreSQL 的脚本没有 `ON UPDATE`。
- 方言差异由 framework db 模块的通用辅助函数处理，已知的有按时间分批删除和 `FIND_IN_SET`。repo 调用这些辅助函数，表名和条件由 repo 给出。
- 字符串比较是否区分大小写，MySQL 取决于各列的排序规则，PostgreSQL 默认区分。逐列按脚本确认，与同一种库上的 Java 行为一致即可。
- repo 的测试写成同一组用例能在两种数据库上运行。实际只跑了一种就在汇报里写明。集成测试的 `tests/common` 在 PostgreSQL 下改写用例里 MySQL 风格的 SQL（`?` 占位符、反引号、`b'0'`、`CAST(… AS SIGNED)`、未写主键的 `INSERT` 补序列值并 `RETURNING id`），整数列按实际宽度读取（`get_int`）；差异较大的语句（触发器、`DATE_SUB`、`IF()`、与排序规则相关的断言）按 `is_postgres` 分别给出。HTTP E2E 的 `e2e_support.run_sql` 做同样的改写。

## 9. 认证、验证码与消息

- 访问令牌和刷新令牌用 `Uuid::new_v4().simple()` 生成，写入 `system_oauth2_access_token` 和 `system_oauth2_refresh_token`，PostgreSQL 下两者的主键都取 `system_oauth2_access_token_seq`（同 Java，第 8 节）。访问令牌的 Redis 键为 `oauth2_access_token:{token}`，令牌失效判定按第 7 节以数据库为准。
- 令牌的租户语义（`system::oauth2::token`）：
  - 按令牌值识别（鉴权、刷新时查找刷新令牌）用全局查询 `TenantCtx::Ignore`，依据是 Java `selectByAccessToken`/`selectByRefreshToken` 标注 `@TenantIgnore`。原因：上传文件、积木报表等请求可能不带 `tenant-id`，令牌值本身全局唯一。
  - 刷新、登出、过期清理都属于业务消费，只在令牌所属租户内进行。请求租户与令牌租户不一致时：刷新报 400「无效的刷新令牌」，登出视为无效令牌，不删除、不清缓存、不写日志。
  - 签发（登录、刷新）在一个事务里先 `FOR SHARE` 锁住用户行并确认启用，刷新再 `FOR UPDATE` 锁住刷新令牌行，然后才写入。撤销（禁用、删除用户）先更新用户行，再 `FOR UPDATE` 删除两类令牌。登出同样先 `FOR UPDATE` 锁刷新令牌行，再带锁读取并删除该组访问令牌；签发后写 Redis 时按令牌所属租户复查访问令牌行仍在，已被并发撤销或复查报错都删掉刚写的缓存（删除失败只记日志，鉴权仍以数据库为准）。锁顺序统一为「用户行 → 刷新令牌行 → 访问令牌行」，禁用或登出提交后同组不会再有可用令牌。
  - 登出只在数据库确认删除了行之后才删 Redis 缓存、写登出日志。签发提交后写 Redis 是可恢复的副作用：失败只记警告，接口仍返回成功，鉴权回落到查库。
- 日志不记录凭据：HTTP 追踪 span 只取路径（不含查询串），鉴权日志同样只记路径；API 访问日志与错误日志的请求参数按 Java `ApiAccessLogFilter#SANITIZE_KEYS` 递归删除（`framework::apilog`）；查询串的键先去掉末尾的方括号下标再比较（`password[]`、`token[0]` 等框架能按原名取到的别名同样删除）。在 Java 列表外另加 `accessTokens`（批量强制退出的令牌），在日志入口删除，认证层提前拒绝的请求同样适用。WebSocket/SSE 的 `?token=` 同样不进日志。含密码、令牌、密钥的配置与 DTO 不派生 `Debug`（或手写脱敏的 `Debug`，如文件存储配置）。
- API 访问日志对已知长度不超过 1 MiB 的 JSON 先读取再交给处理器，以便在认证或路由提前拒绝时记录脱敏参数。其余 JSON 和表单在读取时旁路复制，超过 1 MiB 不记录正文。查询串排在表单之前，同名值按顺序用逗号连接。写请求在客户端断开后继续处理，按处理结果记录日志。全局请求体上限 32 MB（`web::MAX_REQUEST_BODY_BYTES`），超出时 JSON 接口报 400「请求体过大，请调整后重试」、上传报 400「上传文件过大，请调整后重试」。关闭访问日志的接口（Java `@ApiAccessLog(enable = false)`，如站内信未读数轮询）不写访问日志。
- 密码用 BCrypt，强度与 Java 一致。mock 登录只在开发配置里开启。
- 验证码支持 `blockPuzzle`、`clickWord`、`pictureWord` 三种模式，默认 `blockPuzzle`，一次部署配置一种（`YUDAO_CAPTCHA_TYPE`）。引擎和存储接口在 `framework::captcha`，Redis 存储由 `framework::redis` 适配，素材在 framework 的 `resources/captcha/`。HTTP 接口、配置和登录时的二次校验在 system。
  - 一级挑战用 `GETDEL` 原子取出，并发校验同一挑战只有一个能拿到二级票据；二级票据同样只能消费一次。键格式与 Java 一致（一级 `RUNNING:CAPTCHA:{token}`，二级 `RUNNING:CAPTCHA:second-{密文}`）；一级 token 必须是本引擎生成的 32 位小写十六进制，因此不会命中 `second-` 开头的二级键，两类键不能互相顶替。
  - 坐标按 `i64` 解析，超出图片 310×155 范围、点数不符都判失败，不会溢出。
  - 字体默认使用内嵌的 Noto Sans SC Bold / Noto Sans Bold 子集（SIL OFL 1.1，许可证随文件放在 `resources/captcha/fonts/`），最小 Linux 镜像无需系统字体。`YUDAO_CAPTCHA_FONT`、`YUDAO_CAPTCHA_PICTURE_FONT` 可指定其它字体，路径读不了时启动失败；水印含字体缺失的字形时启动告警。
- WebSocket 与 SSE 分别由 `framework::websocket::WebSocketMessageSender`、`framework::sse::SseMessageSender` 承载，server 各建一份，注入 infra（演示监听器、SSE 演示发送）并经 infra `api` 包装后注入 system（公告推送），各自启动发送器。发送器按 WebSocket、SSE 分别用 `YUDAO_WEBSOCKET_SENDER_TYPE`、`YUDAO_SSE_SENDER_TYPE` 选择（对应 `yudao.websocket.sender-type`、`yudao.sse.sender-type`，默认 `local`），多实例发送器见下面「多实例推送」。开关：`YUDAO_WEBSOCKET_ENABLE`（默认 `true`，对应 `yudao.websocket.enable`）、`YUDAO_SSE_ENABLE`（默认 `false`，对应 `yudao.sse.enable`）；SSE 心跳与重连间隔分别由 `YUDAO_SSE_HEARTBEAT_INTERVAL`、`YUDAO_SSE_RETRY_INTERVAL` 配置，默认 25 秒与 5 秒。间隔取正值，纯数字按毫秒，也可写 `25s`、`1m2s500ms`。
  - 连接生命周期（`framework::websocket`、`framework::sse` 模块说明为准）：握手鉴权与 Java `getAccessToken` 一致，可用访问令牌或刷新令牌（Vue3 用刷新令牌连）；通过 `YUDAO_PUSH_RECHECK_INTERVAL` 配置凭据复核间隔，默认 25 秒。WebSocket 可通过 `YUDAO_WEBSOCKET_CREDENTIAL_CHECK_INTERVAL` 单独覆盖。令牌过期、登出、用户禁用或删除后 WebSocket 以 4401 `TOKEN_INVALID` 关闭、SSE 发 `TOKEN_INVALID` 事件后结束；复核时数据库或 Redis 故障只记警告、保留连接。SSE 连接最长 30 分钟（Java emitter 超时）后结束，由前端重连。收到 SIGINT/SIGTERM 时 server 先调用 `SseMessageSender::shutdown`（Java `SseHeartbeatScheduler#stop` → `SseEmitterSessionManager#shutdown`）：之后的新连接 503 空响应体；每条 SSE 流经停机信号（不经发送队列）优先发出 `close: SHUTDOWN`（`reconnect=true`）后结束，队列里尚未发出的消息不再发送，正在等待的凭据复核直接放弃。流只在能继续写出时被轮询：客户端正常读取时收到 `SHUTDOWN`，客户端不读、写出受阻的连接只尽力送达。server 收到停机信号后到进程退出最多 30 秒（`server/src/shutdown.rs` 的 `SHUTDOWN_GRACE_PERIOD`）：先等进行中的请求与连接结束，再关闭 Tokio 运行时（等 `spawn_blocking` 任务），两段共用这一个期限，到期仍未结束的请求、连接与阻塞任务随进程退出结束并记警告；没有收到停机信号时不限时。30 秒取自 Java 基线 Spring Boot 3.5.16 默认优雅停机的 `spring.lifecycle.timeout-per-shutdown-phase`，Spring 按每个生命周期阶段计时，这里是整个停机一个上限，只是近似对应。`close` 事件的 data 按 Java `SseEventEncoder#encodeClose` 的字段顺序（`reason`、`reconnect`、`message`），文案取 `SseCloseReasonEnum` 的描述（Vue3 `infra/sse` 页面直接展示）。
  - 每个连接一个 256 条的有界发送队列，队列满（慢客户端）时移除该连接，不阻塞广播；断开、替换（同 `clientId` 新连接，WebSocket 关闭码 4001）都会清理注册表。
  - SSE 的 `clientId`：空串视为未传；非空但不合法返回 HTTP 400 空响应体（Java `ResponseEntity.badRequest().build()`）。没有 `clientId` 的连接互不替换。公告推送的 `transport` 空串按默认 `websocket`（`@RequestParam(defaultValue)`）。WebSocket 不合法的 `clientId` 忽略（Java 同）。
  - 广播必须显式给出租户：`WebSocketMessageSender::send`、`SseMessageSender::send`（system 经 infra `WebSocketSenderApi::send`、`SseSenderApi::send` 调用）要求 `tenant_id`，业务方用 `TenantCtx::required_id` 取当前租户，忽略租户的上下文直接报错，不会推给全部租户。SSE 关闭时公告推送的 SSE 通道静默成功（Java `SseSenderApiImpl` 在没有发送器时直接返回），只有演示接口 `send-demo` 报 501。
  - 多实例推送（`framework::websocket::message_bus`，中间件传输在 `framework::mq` 的私有适配器中）：`redis`、`kafka`、`rabbitmq`、`rocketmq` 发送器只发布到总线，每个实例（含发送方）订阅后按 Java 规则投递本实例的连接——指定会话（WebSocket `sessionId`、SSE `connectionId`）时只投该会话，否则按用户类型与可选的用户编号；消息带租户时只投该租户，空租户（只会来自 Java 等其它实例）不过滤租户；WebSocket 消息体没有租户时取 `tenant-id` 头（SSE 与 Java 一样只看消息体）。报文按 Java 消息类的字段与顺序：Redis 频道 `RedisWebSocketMessage`（平铺 + `headers`）、`RedisSseMessage`（`{"headers","message"}`），MQ 为平铺 JSON；Kafka、RabbitMQ 带 Spring 的 `__TypeId__`，三种 MQ 都带 `tenant-id` 头/属性；`Long` 超出 JS 安全整数时写字符串（`NumberSerializer`），读取时数字与数字字符串都接受；不合法的报文记日志后丢弃。名称默认取 Java `application.yaml`（`yudao-server-websocket`、`-consumer`、`-exchange`、`-queue`，SSE 为 `yudao-server-sse` 前缀），可用 `YUDAO_WEBSOCKET_SENDER_TOPIC`/`_CONSUMER_GROUP`/`_EXCHANGE`/`_QUEUE`（SSE 为 `YUDAO_SSE_SENDER_*`）改；地址：Redis 复用 `YUDAO_REDIS_URL`，`YUDAO_KAFKA_BOOTSTRAP_SERVERS`（默认 `localhost:9092`）、`YUDAO_RABBITMQ_URL`（默认 `amqp://guest:guest@localhost:5672/%2f`）、`YUDAO_ROCKETMQ_NAME_SERVER`（默认 `127.0.0.1:9876`）。启动时连接并订阅，失败则启动失败；订阅在启动返回前生效，断开后每秒重连（RocketMQ 由客户端重连）。
    - Redis：Pub/Sub，`PUBLISH` 失败返回系统错误。RabbitMQ：持久 Topic 交换机，每个实例声明 `{queue}-{UUID}` 持久、自动删除的队列，路由键空串，手动确认；发布通道断开后下次发送重连。Kafka（`rskafka`，纯 Rust）：主题不存在时建 1 分区；每个实例从启动时的最新位置读各分区（不加入消费组，不重放历史，见 [DIFF.md](DIFF.md)），发送失败只记日志、接口照常成功（同 Java 捕获 `ExecutionException` 后记日志）。RocketMQ（`rocketmq-client-rust`）：同步发送（3 秒超时），广播模式消费组，消费位置存在本机 `~/.rocketmq_offsets`（环境变量 `rocketmq.client.localOffsetStoreDir` 可改），首次从最新位置开始；主题要预先建好或开启 Broker 自动建主题，消费者只在启动与定时刷新路由时发现主题。
- 定时任务处理器实现 `framework::job::JobHandler`（名称即 Java Bean 名），system 经 `job_handlers()` 提供 `tokenCleanJob`、`demoJob`，infra 自带三个日志清理任务；server 调用 `JobScheduler::start` 启动调度。内存调度以 `infra_job` 为准：启动、单个任务重新调度、「同步」都在同一把协调锁里先读库再整体替换，并发的修改/暂停/删除收敛到最后读到的状态；读库失败时保留当前调度并返回错误；「同步」会停掉库里已删除（含直接删行）的任务。处理器未注册的开启任务启动时跳过、「同步」与单个改动时照常调度（见 [DIFF.md](DIFF.md)）。「执行一次」（`PUT /admin-api/infra/job/trigger`）由 `JobScheduler::trigger` 后台执行一次，接口不等待结果，重试次数和间隔固定传 0，失败不重试；Java 侧的依据和证据边界见 [Go 规范](../go/AGENTS.md)第 9 节「两种模式共用的执行约束」。
- 默认单实例调度。`YUDAO_JOB_CLUSTER_ENABLE=true` 启用[Go 规范](../go/AGENTS.md)第 9 节的 Redis 集群协议。每秒重读任务，保留未变更的计时器。认领只用 Redis，取得锁后普通读库复核定义，自动触发还要处于开启状态。集群模式创建执行日志失败时不调用处理器，续租失败时取消当前执行和重试。调度脚本位于 `infra/src/job/{claim,owner}.lua`。
- 双实例验收用 `e2e/run.sh rust --only test_job_cluster --db mysql --instances 2 --server-env YUDAO_JOB_CLUSTER_ENABLE=true`，再切到 `--db postgresql`。用例检查同一计划只执行一次、手动触发不改变计划水位。
- Excel（`framework::excel`，`rust_xlsxwriter` 写、`calamine` 读）：导出一律写 XLSX、文件名沿用 Java 的 `.xls`，`Content-Disposition: attachment;filename=<URL 编码>`、`Content-Type: application/vnd.ms-excel;charset=UTF-8`；表头样式与列宽按 Java `DefaultStyle`/列宽策略。单元格按 Java 字段类型：Long 文本、Integer/Double 数值、Boolean 布尔、LocalDate 日期、LocalDateTime 日期时间、null 空、字典值找不到写空串。导出接口先按分页接口校验参数，再 `PageParam::without_paging()`（`PAGE_SIZE_NONE`）查全量；路由用 `apilog::with_operate_type(.., operate_type::EXPORT)` 把访问日志的操作类型记为导出（5）。字典列经 framework 的 `dict::DictDataApi` trait 取数（system 实现，server 注入 infra），包含停用项。读取按表头文字匹配列、读全部工作表、跳过空行、文本按 Java `String.trim()` 去首尾空白（Fesod `autoTrim`）。任何一个工作表解析失败都整体报错，解析完成后才进入业务写库；zip 格式在解析前逐条目流式解压检查：实际解压总量上限 256 MB、单条目超过 100 KB 后压缩比不超过 100 倍（POI `ZipSecureFile`），`.xml`/`.rels` 条目按严格 XML 检查结束标签（calamine 对不匹配的结束标签宽松，Java SAX 直接失败）。生成与解析放到 `spawn_blocking`，不占异步工作线程。
- 分页、导出的筛选参数按 Java 字段类型（`Integer`）原值比较，不截断成 `i16`：超出 `tinyint` 范围的值查不到数据，与 Java SQL 一致。
- 用户导入（`system::user::import` + `UserService::import_user_list`）：`updateSupport` 取查询串与 multipart 表单字段（Spring 布尔转换），整批一个 `READ_COMMITTED` 事务；逐行失败原因的格式、「第 N 行」兜底与键覆盖保持位置都按 Java；初始密码经 infra `api::get_config_value_by_key` 读取；禁用的用户在事务内吊销令牌、提交后清缓存。
- 邮件（`system::mail`）：账号、模板、日志三张表忽略租户。发送接口按 Java 把当前管理员的邮箱（合法时）排在收件人最前，非法邮箱按 Hutool `Validator.isEmail` 静默丢弃，校验与写日志在请求内完成，模板开启时写 INIT 日志成功后发布 `MailSendMessage` 本地事件，`Ctx::new` 注册的异步监听器负责发送并回写 SUCCESS/FAILURE，HTTP 排空后在同一停机期限内等待在途消费结束（Java Spring 事件 + `@Async`），模板关闭时只写 IGNORE；后台读不到账号时日志停在 INIT（同 Java）。正文按 Jsoup 规则处理（`scraper`/html5ever 解析，`<pre>` 改 `<div>`，完整文档保留 doctype 的 PUBLIC/SYSTEM 标识），期望值按 Jsoup 1.24.1 实测输出核对；标题替换参数后按 Java 的替换链反转义。SMTP 用 `lettre`（rustls，系统信任库 `rustls-native-certs`，`SSL_CERT_FILE` 可指定）：`sslEnable` 为隐式 TLS，只开 `starttlsEnable` 为服务端支持时升级，服务端声明 PLAIN/LOGIN 时认证；直接驱动 SMTP 连接，连接、STARTTLS、认证、投递每步按账号 `timeout`（毫秒，0 时 60 秒）限时。
- 短信（`system::sms`）：渠道、模板、日志、验证码四张表忽略租户（验证码另按签发租户绑定，见 [DIFF.md](DIFF.md)）。五个渠道（阿里云 ACS3、腾讯云 TC3、华为云 SDK-HMAC-SHA256、七牛 HMAC-SHA1、钉钉机器人调试）在 `sms::client` 里直接用 `reqwest`（rustls，不跟随重定向，连接 10 秒、整体 30 秒）签名请求，不引入云厂商 SDK；签名函数为纯函数，单元测试的期望值来自对 Java 客户端签名逻辑的实测输出（`output/probes/sms/`）。腾讯云、华为云的 `apiKey` 为「密钥 应用编号」，按最后一个空格拆分。模板参数按模板内容出现的顺序（不去重）取值，阿里云、七牛的参数对象按 Java `LinkedHashMap`/`HashMap` 去重。发送在请求内校验并写日志（模板与渠道都开启写 INIT 后 `tokio::spawn` 后台发送并回写结果，否则写 IGNORE），后台建不出客户端时日志停在 INIT（同 Java）；客户端报错记 `api_send_code=EXCEPTION`。回调 `/system/sms/callback/{aliyun,tencent,huawei,qiniu}` 免登录、免租户。验证码（`sms::code`）：发送间隔按手机号 + 场景、每日条数按手机号（`today_index`）、IP 每日与每小时条数用与 Java 相同的 Lua 脚本在 Redis 计数（小时额度占用失败时归还当日额度），校验错误次数同样在 Redis 计数，超限报 1_002_014_006。配置 `SystemConfig::sms_code`（默认间隔 1 分钟、有效 10 分钟、每日 10 条、IP 每日 20 条/每小时 10 条、错误 5 次，验证码范围 `YUDAO_SMS_CODE_BEGIN`/`YUDAO_SMS_CODE_END`，默认 100000–999999）。`SystemConfig::sms_api_base_override` 只给集成测试用：把渠道请求改发到本地地址，保留路径、查询串与 `Host` 头，服务端配置不读取它。
- 文件存储器：DB、LOCAL、FTP（`suppaftp`，被动模式带 NAT 兜底）、SFTP（`russh` + `russh-sftp`，只支持密码认证、不校验主机指纹，与 Java 相同）、S3（`rusty-s3` 签名 + `reqwest`，rustls）。每次操作新建连接，配置改动立即生效。`/infra/file/presigned-url` 只有 S3 主配置可用（PUT 与 GET 签名 24 小时），其它存储器与 Java 一样返回 500「系统异常」。

## 10. 宏

- 目前没有宏 crate。曾规划 `#[log_record(...)]` 和 `#[derive(DiffLog)]`；首版七处操作日志用 `framework::operatelog::{OperateLog, Diff}` 普通函数实现，没有建宏。新增宏之前，先确认普通函数或泛型做不到。
- 确需新增时按下面的约束建 `rust/framework-macros`（package `yudao-framework-macros`），并同步更新第 2 节：设置 `proc-macro = true`，不依赖 framework；framework 依赖它并重新导出，业务 crate 只依赖 framework。宏只做语法解析和代码生成，上下文、差异计算、队列和写库这些运行时逻辑留在 `framework::operatelog`，展开后的代码用 `::yudao_framework::` 绝对路径调用。模板或参数不合法时，给出指向原位置的编译错误。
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

- 单元测试写在被测模块旁的 `#[cfg(test)]` 里。跨模块的集成测试放在 crate 的 `tests/`。新增的差分样本与 Java 探针放所属 crate 的 `tests/fixtures/`（存量位置见第 2 节「目录迁移目标」，R5、R23）。E2E 不放进 workspace：共用契约用例在仓库根 `e2e/tests/`（根规范第 6 节），`e2e/rust/` 只放 Rust 的启动、原生生成物编译与滚动启动等专属验证；下文提到的 E2E 用例文件以 `e2e/tests/`、`e2e/rust/` 的现状为准。
- 生成文件登记（位置不变，不改名）：
  - `infra/build.rs`：构建时扫描 `infra/resources/codegen/**/*.vm`，在 `OUT_DIR` 生成「classpath 路径 → 内容」列表编进二进制；不入库，`cargo build -p yudao-module-infra` 自动重建。
  - `framework/tests/fixtures/web/jackson-binding.java.out`：由同目录 `JacksonBindingProbe.java` 读取 `jackson-binding.cases` 生成，重建命令写在探针文件头（`javac`、`java -cp …`，Jackson 2.21.4）。
  - `framework/tests/fixtures/web/local-date-java-probe.tsv`：首行注明来源，原样复制自 Node.js 车道 `nodejs/src/framework/web/testdata/local-date-java-probe.tsv`，随该文件更新。
  - `framework/tests/fixtures/message_bus/*.json`：用 9be291b8 的消息类与 Spring 风格 `ObjectMapper` 离线生成（见下文多实例推送一条），仓内没有生成器。
  - `infra/tests/fixtures/codegen/golden.json`：Java `CodegenEngine`（9be291b8）对同目录 `fixtures.json` 的输出摘要，仓内没有生成器；`CODEGEN_GOLDEN_DUMP=<文件>` 只导出 Rust 侧的完整输出用于比对（见 `codegen::golden_tests` 模块说明）。
  - `server/tests/fixtures/codegen_{mysql,postgres}_meta.json`：Java 读取探测表的实测结果（见 `tests/codegen.rs` 文件头），仓内没有生成器，与 `e2e/support/fixtures/` 的同名文件各自维护（R12）。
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

  Redis 连接串为 `redis://:<密码>@127.0.0.1:<端口>/0`。测试用完删除这两个容器。原样 PostgreSQL 脚本的 `system_tenant_seq` 从 167 开始，而种子 `system_role` 已有 `tenant_id` 为 167～172 的「租户管理员」角色（MySQL 脚本 `AUTO_INCREMENT` 为 173，不受影响）；`tests/common` 的 `connect` 在每个测试进程第一次连接 PostgreSQL 时按部署步骤执行 `rust/deploy/postgresql-after-import.sql`（第 8 节），测试新建的租户不再落到种子记录上，结果不随用例先后变化。根 SQL 不改。`tests/tenant_sequence.rs` 把租户序列摆回原样导入的 167：启动检查只记警告，首次创建报 1_002_002_001 且不留租户与用户；执行脚本后第一次创建成功、种子角色逐列不变，重复执行不改两条序列，序列已超前时不回退；PostgreSQL 再建一张带 `tenant_id` 的自定义表与能读其余全部表的临时部署账号，整表无 `SELECT`、只授非 `tenant_id` 列时脚本都报 permission denied 且序列不动，授权后推到该表的最大编号，序列被推回时单独执行末尾核对报错；该表启用行级安全、更大的编号对部署账号不可见时，整份脚本与单独的核对都报错、两条序列不动、策略仍启用，表的所有者执行照常前移；撤回令牌序列 `UPDATE` 且两条序列都要前移时报错、两条都不动，补权限后连续执行两次结果相同（MySQL 验证第一次创建与种子角色不变）。`tests/sequence_check.rs`（PostgreSQL）建只授予业务表读写与序列 `USAGE` 的临时账号：能取号并通过启动检查；另一任务签发 300 组令牌期间反复启动检查全部通过；刷新令牌主键越过共用序列时两种账号都报错并提示部署脚本，执行后通过；读不到序列状态时只记警告；回退脚本把旧刷新令牌序列推过刷新令牌表的最大编号，重复执行与已超前时不改。测试 SQL 改写器（`tests/common` 与 `e2e_support`）给未写主键的刷新令牌插入取共用序列，同应用。PostgreSQL 用 `postgres:17-alpine`（`-e POSTGRES_USER/POSTGRES_PASSWORD/POSTGRES_DB`，`-p 127.0.0.1::5432`），就绪后用容器内 `psql -v ON_ERROR_STOP=1` 导入 `sql/postgresql/ruoyi-vue-pro.sql`，连接串 `postgres://<用户>:<密码>@127.0.0.1:<端口>/<库名>`。
- 集成测试分布：`tests/auth.rs`（登录纵链）、`tests/auth_register_qrcode.rs`（注册、扫码登录及 App 地区树）、`tests/captcha.rs`（含 `pictureWord` 单独配置）、`tests/token_tenant.rs`（刷新与登出只作用于令牌所属租户；禁用与并发登录/刷新竞争后旧令牌全部失效且不再签发；`visit-tenant-id` 只校验权限、不校验目标租户）、`tests/token_cache_fault.rs`（Redis 写满时登录、刷新仍成功，鉴权回落到查库）、`tests/log_redaction.rs`（追踪日志与 `infra_api_access_log` 不含令牌和密码）、`tests/tenant_*.rs`、`tests/schema_check.rs`、`tests/system_admin.rs`（两租户隔离、403、单字段校验、五种数据权限、七处操作日志、禁用/删除后令牌失效、创建租户失败整体回滚、字典/参数配置/文件往返、API 访问日志）、`tests/system_menu_post.rs`（菜单：单字段校验、按钮清空组件/组件名/图标/路由、错误码 1_002_001_000～006、未传字段不更新、列表与两个精简列表的过滤和排序（名称过滤用整个返回列表断言负样本）、套餐租户普通角色只见套餐内菜单、删除先查子菜单且只删当前租户的角色菜单、批量删除逐个查子菜单失败时菜单与两个租户的授权都不动，成功后只清当前租户的授权；岗位：单字段与 `@InEnum` 校验、名称/编码重复、不存在、两租户隔离、分页（名称、编码过滤按服务端总数断言负样本）与精简列表、删除与批量删除；岗位、部门修改不带编号时按 Java 只查重（岗位名称、编码重复分别报错）后成功且不改数据）、`tests/batch_c.rs`（公告两租户隔离与 WebSocket/SSE 真实连接推送、演示监听器、站内信模板/发送/已读与隔离、定时任务校验顺序/触发/按秒调度与重试序号/暂停后停止/日志清理、`demoJob` 按租户、Redis 监控、SSE 关闭与开启两种配置）、`tests/batch_d.rs`（地区树与 IP 查询、未登录 401；数据源配置主库、403、校验、错误密码/未编入驱动（Oracle）/MySQL 与 PostgreSQL 不可达四种连接失败、真实连接测试库创建（PostgreSQL 带 `sslmode`、`currentSchema` 参数）、密文与 Java 默认密钥一致、更新/删除/批量删除）、`tests/codegen.rs`（测试库里建 50 种列类型、无主键、联合主键、大写表名、缺注释、视图与应排除表名的探测表，读取的表结构与导入结果逐字段对照 `tests/fixtures/codegen_mysql_meta.json`——Java 读取同一批 MySQL 8.4 表的实测结果；PostgreSQL 下改建 47 列的探测表（含 `jsonb`、`uuid`、`xml`、数组、枚举、带 `NOT NULL` 的域、`money`、`bit(n)`、不带精度的 `numeric`、已删除的列）及分区表、物化视图、另一 schema 的表，对照 `tests/fixtures/codegen_postgres_meta.json`（MyBatis Plus Generator 3.5.18.1 + pgjdbc 42.7.14 读取同一批 PostgreSQL 17 表的实测结果），并验证数据源 `currentSchema` 只列该 schema 的表；导入校验与整体回滚、已导入表从列表移除、分页 `createTime[0]/[1]`、详情不存在、更新的 NOT_NULL 策略与字符串布尔、主子表三种错误、预览路径与菜单 SQL 的 MySQL/PostgreSQL 分支、zip 条目与响应头、同步全量重建与排序改为 0 起后的「不存在改变」、新增字段同步、第二个数据源真实连接导入、删除与批量删除）。生成代码与 Java 逐字节一致由 `yudao-module-infra` 的 `codegen::golden_tests` 覆盖（`tests/fixtures/codegen/`：21 组表/字段夹具 × 各前端类型共 1532 个文件的 SHA-256 与 20 个错误结果，由当前 Java 源码编译的 `CodegenEngine` 生成）。需要长连接或调度器共享状态的用例用 `TestApp::serve` 在随机端口真实监听，之后的请求都走这份应用。
- 第二阶段新增：`tests/api_log_body.rs`（1.5 MB 请求体登录成功且日志请求体为空、33 MB 报 400、未读数轮询不写访问日志）、`tests/push_lifecycle.rs`（刷新令牌连 WebSocket、两租户 WS/SSE 隔离、`clientId` 空串与非法值、登出后 WS 4401 与 SSE `TOKEN_INVALID`、禁用用户、SSE 30 分钟上限以 6 秒配置验证、SSE 关闭时公告推送成功而 `send-demo` 501；`POST /infra/sse/close` 缺参 400、未知连接 `false`、同租户其他用户与其它租户 403 且连接保留、本人 `true` 后连接收到 `CLIENT_CLOSE` 结束并移出连接表；`SseMessageSender::shutdown` 后活动连接收到 `SHUTDOWN` 结束、新连接 503；WebSocket 关闭而 SSE 开启时 `/infra/ws` 不升级（404）、`get-config` 逐字段、公告的 WebSocket 推送静默成功而 SSE 照常收到）、`tests/sse_shutdown.rs`（起真实 `yudao-server` 进程并开启 SSE，两条活动连接时发 SIGTERM：连接收到 `close: SHUTDOWN`（`reconnect=true`）后结束，进程 10 秒内正常退出、不走停机期限；另一用例一条连接收到 `connected` 后不再读（接收缓冲 4 KB）并推送约 10 MB 公告让写出受阻，SIGTERM 后另一租户的连接照常收到 `SHUTDOWN` 并结束，进程等满 30 秒停机期限后 5 秒内正常退出；停机时凭据复核正在等待、发送队列已满、多线程运行时下每条流都收到 `SHUTDOWN` 且关闭数与在线连接数一致，由 `framework::sse` 的单元测试覆盖；运行时关闭共用停机期限（期限内结束的阻塞任务跑完、超期的不再等），以及信号到来时没有活动连接、排空立刻完成时同样带出截止时间，由 `yudao-server` 二进制 `shutdown.rs` 的单元测试覆盖）、`tests/job_reconcile.rs`（8 轮并发暂停/开启/修改、删除与修改竞争、库里直接删行后「同步」停调度、未注册处理器启动跳过而「同步」后照常调度、改名撞处理器报 1_001_001_001）、`tests/file_db_concurrency.rs`（DB 存储器：删除一条记录时同路径的内容一起删除、批量删除中途失败时之前的内容已删除而记录都保留，同路径并发上传/删除与跨配置并发删除各 20 轮都成功）、`tests/excel.rs`（用户与五个 infra 导出的响应头、sheet、表头、单元格类型、字典 label、不分页、超范围状态无匹配、403、访问日志操作类型 5；导入模板；导入的新增、更新、逐行失败原因与顺序、禁用后令牌失效、`updateSupport` 查询串与表单、空文件与缺少文件）、`tests/mail.rs`（账号/模板校验与唯一性、模板引用时禁止删除账号、参数解析、发送校验顺序与不写日志、明文 + AUTH 真实投递后核对 Mailpit 收件的主题/发件人/收件人/抄送/密送/HTML 与 Message-ID、密送不进邮件头、`toMail` 精确匹配、模板关闭写 IGNORE 不投递、连接失败写 FAILURE、STARTTLS 与隐式 TLS 的成功和被拒/超时，需 `YUDAO_TEST_MAILPIT_PLAIN`、`YUDAO_TEST_MAILPIT_STARTTLS`、`YUDAO_TEST_MAILPIT_TLS` 与指向临时 CA 的 `SSL_CERT_FILE`，格式见文件头）、`tests/file_storage.rs`（DB、LOCAL、FTP、SFTP、S3 公开与私有六种配置的测试上传、上传下载、预签名直传与登记、删除后对象消失；DB 登记失败整体回滚、LOCAL 登记失败保留对象、共享对象随第一条记录删除、符号链接越界、FTP 不可达时删除失败保留记录并可重试）。`file_storage.rs` 另需 `YUDAO_TEST_FTP_URL=ftp://用户:密码@主机:端口/可写绝对目录`、`YUDAO_TEST_SFTP_URL=sftp://用户:密码@主机:端口/可写目录`、`YUDAO_TEST_S3_URL=http://AK:SK@主机:端口`（含公开读桶 `it-public`、私有桶 `it-private`，路径风格）。临时起依赖示例：`minio/minio server /data`（再用容器内 `mc mb` 建桶、`mc anonymous set download` 设公开）、`atmoz/sftp 用户:密码:::upload`、`delfer/alpine-ftp-server`（`USERS='用户|密码'`，`MIN_PORT`/`MAX_PORT` 与宿主同号映射，`ADDRESS=127.0.0.1`），都只绑 `127.0.0.1`，用完删除。
- `tests/file_upload_compensation.rs`（只需数据库与 Redis，LOCAL 存储在临时目录）：单独一次登记失败保留对象；临时触发器让乙的 `infra_file` 插入去锁测试连接持有的闸门行，确认乙已写完存储、插入正在等锁后，甲写同一对象并登记失败，保留对象，放行后乙登记成功、经 `/get/` 读回；两方都登记失败时保留最后写入的内容，不产生记录。`tests/oauth2_token_sequence.rs`：按 Java 写法合成令牌行（PostgreSQL 取共用序列，并把刷新令牌自己的序列摆到撞上已有主键），启动检查通过，登录签发的刷新令牌与访问令牌依次取共用序列、刷新令牌序列不推进、合成行原样保留；本次登录与合成的刷新令牌都能刷新；访问令牌插入失败（临时触发器）时刷新令牌一起回滚、之后照常签发；PostgreSQL 再合成一条越过共用序列的刷新令牌（早先按表名序列写入），启动检查报错并提示部署脚本，执行脚本后检查通过、签发主键接着往后。MySQL 用自增列跑同一组签发、刷新与回滚断言。
- `tests/mail_failure_redaction.rs`：测试进程内起脚本化 SMTP，在问候、EHLO（不可解析应答）、AUTH、MAIL FROM、RCPT TO、DATA、QUIT 的回复里带随机标记，断言日志表的 `send_exception` 精确为归一化文案、TRACE 级运行日志不含标记，QUIT 失败时发送仍成功。单独成测试二进制以安装全局日志订阅者。
- `tests/sms.rs`：测试进程内起一个本地 HTTP 服务代替五个渠道，按各家规则用收到的请求独立重算签名（对不上时按该渠道的错误格式返回），覆盖渠道/模板校验、403、API 模板审核中/不通过/不存在/调用失败、编码重复、有模板时禁止删渠道；五个渠道发送成功并核对 `Host`、参数与请求体，签名错误（日志只存错误码文案）、传输中断（固定文案）与非 JSON 响应写失败日志，模板关闭写 IGNORE 且不发请求；四个回调在渠道与流水号都对上时才更新，回执早于发送结果回写（本地渠道服务挂起应答）时阿里云、腾讯云回执都先暂存、回写后自动应用，腾讯云两条在途时只应用到流水号对应的一条、此时流水号已回写的日志照常直接更新，无在途发送或渠道不符时不暂存，应用暂存回执写库失败（临时触发器）时暂存保留、渠道重推后写入并清掉；直接匹配的回调入口已有旧暂存时，测试另开连接锁住该日志行，确认回调的写库语句正在等这把锁（MySQL `performance_schema.data_lock_waits`、PostgreSQL `pg_blocking_pids`，此时暂存快照已读过）后换成较新的暂存再放行，较新值保留，Redis `MONITOR` 记录到比较删除脚本带的是旧快照、脚本内只有 `GET` 没有 `DEL`；回调写库失败（临时触发器）时暂存保留，写库成功且暂存未变时按快照删除；暂存键不是字符串（`GET` 报 WRONGTYPE）即快照读取失败时，接收结果照常写库、回调成功、该键不被删除；写库后清理失败另见单独的 `tests/sms_receipt_cleanup.rs`（Redis ACL 临时禁止 `EVAL`/`EVALSHA`，`CLIENT PAUSE WRITE` 停住暂存 `SETEX` 时回写流水号使重查命中）：三条一批的回执里暂存后重查与两条直接匹配的清理都失败，三条照常写入、回调成功，本批新写的暂存绝对过期时刻（`PEXPIRETIME`）落在回调期间 Redis `TIME` 加 10 分钟之内，已有的两条暂存保留且绝对过期时刻与回调前相同（未重写、未续期），恢复后重推按快照清理；脚本权限与暂停状态在用例结束时恢复，中途 panic 时由析构守卫恢复：解除暂停与恢复脚本权限各自新建同步连接分别尝试（连接、读写各限 3 秒），一项失败不妨碍另一项；空请求体的 400/500；日志分页、模板与日志导出（访问日志操作类型 5）；非 JSON 响应只记本地原因（模拟网关回显请求参数）；模板参数列表损坏报 500；验证码发送校验、过快、日志遮蔽验证码而渠道收到原值、认证访问日志不含验证码、登录成功与登录日志 103、重复使用、错 5 次后拒绝、找回密码后旧密码失效、改密码失败（临时触发器）时验证码不被消费且可重试、禁用用户、每日条数、IP 每小时上限及归还当日额度；另一个用例在只有一条连接的连接池上完成找回密码（验证码查询若从池里另借连接会等待超时）；`sms_code_is_bound_to_issuing_tenant` 用同一手机号在两个现场创建的租户各建管理员：A 签发的登录、找回密码验证码记 A 的租户编号，在 B 使用报 1_002_014_000 且不占错误次数、不认领、B 的密码不变，A 照常登录与找回密码；B 签发后 A 不能用 B 的验证码；`tenant_id` 为 0 的旧行在两个租户都不通过；发送间隔、每日条数与 IP 当日额度跨租户累计。依赖日期、小时的断言（每日条数、IP 当日与每小时额度）先等到所需的时间窗落在服务时区的同一天（同一小时）内，挪动验证码创建时间按服务时钟写绝对值，IP 当日计数按该 IP 各日期的键求和，跨零点、整点运行结果不变（临近零点时最多等约 4 分钟）。真实云厂商账号未参与。
- `tests/explicit_id.rs`：部门、岗位、字典类型、字典数据的创建请求带 `id`：MySQL 照写、同一编号再建（含另一租户）为系统异常且原行不变，PostgreSQL 取序列值并核对实际落盘的行与租户（另一租户落在自己的行上）；省略、null、0 由数据库生成。fixture 标识带本轮唯一后缀，开始时不按旧前缀扫描删除；显式编号取运行时表内最大编号之后、确认未占用的值；结束时部门、岗位随本轮建的两个租户按编号删除（`Fixture::cleanup_tenants`，只删名称属于本 fixture 的租户），字典按本轮请求的精确业务键（类型的 `type`，数据的 `dict_type` 加 `label`）删除并确认删净，不按接口返回的编号删除。`tests/oauth2_admin.rs`：OAuth2 客户端的单字段校验、`isTypeJSON` 只看首尾、`client_id` 唯一（含种子 `default`）、列表列的 null 成员与历史数据读取、修改只写非 null 与写 `updater`、分页过滤与倒序、403、单删与批删；访问令牌分页按租户与未过期、过滤与倒序，强制退出后令牌失效、202 日志（用户类型取令牌，含合成的会员令牌；创建人、更新人是当前管理员）、访问令牌行写删除人与更新时间而刷新令牌行不填充、同租户只删目标的 Redis 缓存、不改最后登录时间，不存在与另一租户的令牌、批量、缺参、403，自己登出的 200 日志创建人是本人；无权限用户缺参、类型错误、`@Valid` 失败先报 400，参数齐全才 403；状态按当前库的列范围（MySQL `tinyint`、PostgreSQL `int2`）在写库前校验，越界为系统异常且不写库（200 在 MySQL 报错、在 PostgreSQL 照写）；数值、列表字段按 Jackson 2.21.4 绑定（小数截断、越界为系统异常、空白串与单值、成员路径）；四个删除接口收表单请求体（同名取查询串的值）；访问日志不含令牌，认证层提前拒绝的请求里的合成占位凭据同样不记。
- `tests/social.rs`：测试进程内起一个本地 HTTP 服务代替钉钉（新版）、企业微信、微信公众号、微信小程序（`SystemConfig::social_api_base_override`，`Host` 头保留原域名），校验凭据、授权码、令牌与 `user_ticket`；覆盖社交客户端校验、403、唯一、跨租户、修改与删除；九个平台的授权地址（与 JustAuth 逐字符一致）、state 写 Redis 24 小时、未配置/未开启/支付宝不支持/回调地址非法/小程序 500；state 不存在、state 用过一次后同一 code + state 再登录被拒且不请求平台、另一租户（钉钉）与本租户另一平台（企业微信）生成的 state 在本租户钉钉登录都被拒、Redis 中仍存在，其中另一租户的 state 回到生成它的租户钉钉登录成功并被消费（企业微信的 state 只核对仍存在，未用原平台登录），state 值里的用户类型改为会员（1）或客户端编号改为另一个时同样被拒、不消耗、不请求平台，改回后可用一次、同一 state 并发登录只有一个通过、Gitee 登录时回调地址为空、钉钉令牌错误与无用户标识、企业微信凭据错误（只给本地文案与错误码）、无 `UserId`、公众号 `snsapi_base` 不取用户信息（原始数据为 fastjson 风格的令牌）、小程序忽略 state；社交登录未绑定后接续记录（键不含明文、10 分钟）在密码错误时保留、密码正确时取用并绑定且不再请求平台、只能用一次、记录只有社交用户编号与 64 位十六进制指纹（不含凭据），同一客户端原地换密钥或只改应用编号后作废、没有指纹的旧记录作废（都报「社交平台配置已变更，请重新授权」，不请求平台、不绑定），只改名称时仍有效且不再请求平台；库里不存令牌、授权码与 state，原始数据不含令牌与 `session_key`；新授权码按 openid 更新、绑定替换与改绑、绑定插入失败（临时触发器）时整体回滚且原绑定保留、社交登录与登录日志 101、禁用与已删除用户、账号密码登录时直接换码绑定；两个租户同一平台用户各自保存与绑定、另一租户的接续记录在本租户取不到、访问另一租户时本人的绑定/列表/解绑仍在自己的租户；授权码与 state 超长在请求平台前拒绝；传入本人未绑定的社交身份解绑不影响实际绑定；解绑、绑定列表、社交用户分页与详情（库里写入 Java 风格的完整令牌后接口仍不返回）；超长昵称截断；绑定、社交登录与账号密码登录的访问日志不含授权码与 state，结果文案不含平台错误原文；平台不可达时只返回本地文案。真实平台账号未参与。
- 多实例推送：`framework::websocket::message_bus` 的 `wire` 单元测试把 8 种报文（WebSocket/SSE × Redis/MQ 外层 × 普通/超过 JS 安全整数的 `userId`）与 `framework/tests/fixtures/message_bus/` 逐字节比较，夹具由 9be291b8 的消息类源码（`RedisWebSocketMessage`、`RedisSseMessage`、`KafkaWebSocketMessage`、`SseMessage` 等）编译后用 Spring 风格 `ObjectMapper`（含 `NumberSerializer`）离线生成，同一探针反序列化 Rust 报文也通过；另测空租户回退租户头（`websocket_falls_back_to_tenant_header`）、非法报文（`rejects_malformed_payloads`）。投递规则（指定会话、用户、用户类型、空租户）在各协议模块的单元测试：`framework::websocket` 的 `send_filters_by_user_and_tenant`、`bus_messages_follow_java_targeting`，`framework::sse` 的 `bus_message_targets_connection`。`tests/push_cluster.rs`（`--features ws-redis`）起两个共用 Redis 的应用实例：公告 WebSocket/SSE 与演示消息跨实例到达、租户隔离、总线报文形状，用原始 Redis 连接注入 Java 形状的报文（空租户回退 `headers`、系统级广播、Tomcat 风格的 `sessionId`、非法报文、SSE `connectionId`），`CLIENT KILL TYPE pubsub` 后订阅自动恢复；另一个用例两种协议各选发送器（WebSocket `local`、SSE `redis`）：WebSocket 只到发起实例、不发布到总线，SSE 公告与演示消息跨实例到达，两个用例共用旁听连接因而串行执行。三种 MQ 的两实例测试在 framework 单元测试 `websocket::message_bus::cluster_tests` 里（`#[ignore]`，带 feature 运行）：`rabbitmq_sender_spans_instances`（`YUDAO_TEST_RABBITMQ_URL`；另给 `YUDAO_TEST_RABBITMQ_CONTAINER` 时用 `rabbitmqctl close_all_connections` 断开后验证恢复）、`kafka_sender_spans_instances`（`YUDAO_TEST_KAFKA_BOOTSTRAP_SERVERS`）、`rocketmq_sender_spans_instances`（`YUDAO_TEST_ROCKETMQ_NAME_SERVER`；给 `YUDAO_TEST_ROCKETMQ_BROKER_CONTAINER`、`YUDAO_TEST_ROCKETMQ_INNER_NAME_SERVER` 时先在容器里用 `mqadmin updateTopic` 建主题，先预热到订阅生效），都覆盖跨实例 WebSocket/SSE、租户隔离，并按 Spring 的头/属性注入 Java 报文。本地依赖示例：`rabbitmq:4.2-alpine`、`apache/kafka:4.1.1`（KRaft 单节点）、RocketMQ 5.x 的 namesrv + broker（`brokerIP1=127.0.0.1`，监听端口与宿主同号映射；宿主磁盘使用率超过 Broker 的写入水位时用 tmpfs 作 store），都只绑 `127.0.0.1`，用完删除。真实 Java 实例与 Rust 实例共用总线的联调未做。

- 原生代码生成验证用 `e2e/rust/codegen_native.sh`。在独立副本接入 Infra、System 的生成物，分别执行双库编译、Clippy、CRUD、权限和导出。字典列在两模块都应导出实际标签，只有逻辑删除列配置字典时不应引入字典依赖。
- HTTP E2E 在仓库根运行 `e2e/rust/run.sh`（先 `cargo build -p yudao-server`，选项见 `--help`）。它自建并清理专用数据库（`--db mysql|postgresql`，默认 MySQL，分别用仓库根两份脚本初始化）与 Redis 容器，不读取 `YUDAO_TEST_*`，与上面的集成测试库互不影响。服务和用例进程都用 `env -i` 白名单环境启动，服务监听 `127.0.0.1:0`，脚本从服务日志的「开始监听」行取实际端口；Redis 密码写在本轮目录（权限 700）的配置文件里挂载，不出现在命令行。用例不依赖种子账号：`e2e_support.root_admin()` 每次运行现场创建系统租户与超级管理员，日志断言按本轮的用户、租户精确查询。`test_auth_login.py` 覆盖登录、刷新、登出（重复与无效登出不写日志）、刷新与登出只作用于所属租户、跨租户令牌被拒、`visit-tenant-id`，以及验证码错点、重放、一二级键不能互换和 8 线程并发校验只发一张票据。`test_system_admin.py` 覆盖租户套餐 → 建租户 → 新租户管理员建部门/用户/角色并分配菜单与数据权限 → 跨租户隔离 → 操作日志 → 禁用后令牌失效，以及文件配置、上传、下载、删除和 API 访问日志。`test_batch_c.py` 用标准库套接字实现最小 WebSocket 客户端与 SSE 读取，覆盖公告推送、演示消息、站内信、定时任务触发与日志、Redis 监控、SSE；默认运行验证 SSE 关闭（501），再以 `--server-env YUDAO_SSE_ENABLE=true` 运行一次验证真实 SSE 连接；另加 `YUDAO_WEBSOCKET_ENABLE=false` 时 WebSocket 用例改为验证不升级与推送静默成功，`get-config` 的 `websocketEnabled` 随开关断言，SSE 用例照常运行。`test_batch_d.py` 覆盖地区树、IP 查询，以及用本轮库的账号真实连接创建、更新、删除数据源配置（密文与 openssl 按 Java 默认密钥加密的结果比对）。`test_file_storage.py` 经 HTTP 覆盖 FTP、SFTP 的测试上传、上传下载与删除，S3 私有桶的后端上传、预签名直传、登记与删除；外置服务由调用方用 `E2E_FTP_URL`、`E2E_SFTP_URL`、`E2E_S3_URL` 提供（格式同上，只传给用例进程），未提供时跳过并注明原因。`test_excel.py` 用标准库解析下载的 xlsx（sheet 名、表头、单元格类型），覆盖用户与五个 infra 导出、导入模板，以及构造 xlsx 上传导入（新增、第 N 行失败、不支持更新时账号已存在、第二个工作表损坏时整体失败且不写库）。`test_mail.py` 覆盖邮件账号/模板校验、编码唯一、模板引用时禁止删除账号、精简列表只要求登录；调用方用 `E2E_MAILPIT_URL` 提供明文 + AUTH 的 Mailpit 时，再经真实 SMTP 投递并用 Mailpit API 核对收件、`toMail` 精确匹配与模板关闭写 IGNORE。`test_sms.py` 不访问云厂商：只用不联网校验模板的「调试(钉钉)」与华为云渠道，发送前关闭渠道（日志 IGNORE），覆盖渠道/模板校验与唯一、API 模板格式错误、日志分页与两个导出、免登录回调流水号不符不改日志、403 与精简列表；验证码用例先关闭种子渠道 4（结束时恢复），从本轮库读验证码，覆盖发送过快、短信日志遮蔽验证码、短信登录与登录日志 103、重复使用、开启验证码时找回密码须先过滑块、重置后旧密码失效、认证访问日志不含验证码。`test_codegen.py` 在本轮库建探测表，覆盖数据库表列表的排除与排序、导入（字段推导对照同一份 Java 实测夹具）、校验回滚、修改生成配置、预览、下载 zip（条目与预览逐个一致）、主子表预览、同步与删除。代码生成的 Rust 原生后端由 `e2e/rust/codegen_native.sh` 验收（不在 `test_*.py` 里，单独运行，默认 MySQL、PostgreSQL 各一遍）：第一段 `run.sh --init-sql-dir e2e/rust/codegen_native`（启动前建探测表：业务主键 `order_no`、租户、逻辑删除、审计、原生 `DATE` 列的订单表，没有这些列的到访表，布尔逻辑删除列（MySQL `tinyint(1)`、PostgreSQL `bool`）且物理列 `updater` 在 `creator` 之前的标记表，列名带连续下划线（`remark__text`）的别名表；PostgreSQL 另有自定义枚举与 `timestamptz` 列的类型表）用 `codegen_native_generate.py` 导入、改生成配置（标记表把 `tenant_id`、`updater`、`update_time` 的 `javaField` 改名；别名表先把一列改成 `_1`、`$price` 核对预览输出 Java 后端，再改成 `foo_bar`、`foo__bar`、`fooBar2` 等撞名的一组并重新读取配置）、预览并下载四张表（类型表只核对预览输出 Java 后端）；`codegen_native_apply.py` 按生成的 `mod.rs` 接入步骤把代码接入 `rust/` 的临时副本（含第 5 步 `cargo fmt`，之后整个工作区 `fmt --check`），`cargo build -p yudao-server` 并对 infra 跑 `clippy -D warnings`；第二段用副本编译的服务、新库（原样导入根 SQL、执行 `postgresql-after-import.sql` 后，在同一个 psql 会话里执行探测表与生成的菜单 SQL；菜单 SQL 是 Java 原版模板的输出，其 PostgreSQL 分支不写 `id`、按 `lastval()` 取父菜单，依赖 `system_menu.id` 的序列默认值而根脚本没有，原样执行报 NOT NULL，生成的 `mod.rs` 第 4 步写明先设默认值 `nextval('system_menu_seq')`、执行后移除，接入脚本从文档取出这两条语句照做）跑 `codegen_native_crud.py`：权限码（无菜单 403、只授查询按钮时新增与导出 403、只授导出按钮时可导出、参数校验先于权限码）、租户隔离、逻辑删除与物理删除（含布尔删除列）、改名后的租户与审计列写入、业务主键（MySQL 照写请求值、PostgreSQL 取序列）、`DATE` 按 Java `LocalDate` 的 `[2000,1,2]` 返回与三种请求形式、分页 `BETWEEN` 与等值日期查询、导出 Excel（表头、按字段类型的单元格与日期格式、条件与不分页、别的租户与已删除的行不在、访问日志操作类型 5）、别名表按配置的 JSON 名读写各自的列（新增、详情、分页条件、修改后直接查库）。`codegen_native.sh --work-dir` 是父目录，每轮在其中用 `mktemp` 新建本轮目录，复制、同步与清理只作用于本轮目录；`python3 -I e2e/rust/codegen_native_workdir_check.py` 不连库不编译，用替身跑成功、保留、失败三种结局，核对父目录里已有的文件不被删除。`run.sh` 为此增加 `--pattern`、`--init-sql-dir`、`--output-dir`。`test_social.py` 不访问社交平台：覆盖社交客户端校验与增删改查、钉钉与 Gitee 授权地址及 Redis state、未配置/未开启/回调地址非法/小程序 500、state 不存在与 Gitee 登录被拒、账号密码登录带未配置平台时失败、解绑不存在、空的绑定列表与社交用户分页。`test_push_cluster.py` 只在 `--instances 2`（同库同 Redis 再起一个实例，地址经 `E2E_BASE_URL_2` 传入）时运行，两种协议按各自的发送器判断：WebSocket 发送器不是 `local` 时实例 1 发起的公告与演示消息到达实例 2 的 WebSocket，是 `local` 时只到实例 1、实例 2 收不到；SSE 开启且发送器不是 `local` 时 `send-demo` 到达实例 2 的 SSE（如只给 `YUDAO_SSE_SENDER_TYPE=redis` 即 WebSocket 本地 + SSE 走 Redis）；服务按发送器带上对应 feature 构建（如 `--features ws-redis`），MQ 地址用 `--server-env YUDAO_RABBITMQ_URL=…` 等传入。 `test_explicit_id.py` 用现场租户经部门、岗位、字典类型、字典数据的创建接口带 `id`：MySQL 照写、同一编号再建为 500「系统异常」，PostgreSQL 取序列值，省略时由数据库生成。 `test_rolling_start.py`（只在 PostgreSQL 运行）用本轮被测的可执行文件（`run.sh` 以 `E2E_SERVER_BIN` 传入）同库同 Redis 另起白名单环境的真实进程，就绪即停：只授业务表读写与序列 `USAGE` 的临时账号启动成功；本轮服务连续 30 次刷新令牌期间顺序启动 6 个新实例全部就绪、刷新全部成功；把共用令牌序列推回 1 后新实例报序列落后并提示部署脚本、退出，恢复后启动成功。 `test_oauth2.py` 覆盖 OAuth2 客户端的校验、唯一、读写（列表列的 null 成员与库内 JSON）、修改、分页、单删与批删，以及访问令牌分页与强制退出（令牌失效、202 日志的用户类型与创建人、不改最后登录时间、不存在与批量照常成功、同租户只删目标的 Redis 缓存）、参数校验先于权限码、状态按库的列范围与 Jackson 数值和列表绑定、按原文发送的请求体（重复的键逐次绑定、错误按出现先后、数字原文与长度上限、根值后的内容不读）、表单请求体的强制退出与访问日志脱敏（含认证层提前拒绝的请求，只用合成占位值）。
- Vue3 浏览器验收：Rust 服务连接集成测试的专用库（`YUDAO_CAPTCHA_ENABLE=false`），前端用 Node 22.22+/24 以 `VITE_BASE_URL=http://127.0.0.1:<服务端口> VITE_APP_CAPTCHA_ENABLE=false` 启动 `vite --mode env.local`，用 Playwright 包装器登录并逐页检查，截图放 `output/playwright/`。批次 C 的页面：`/system/messages/notice`（推送弹窗）、`/infra/websocket`、`/infra/sse`（服务需 `YUDAO_SSE_ENABLE=true`）、`/infra/job` 与调度日志、`/infra/monitors/redis`、`/system/messages/notify/notify-template`（测试发送）与顶栏站内信。批次 D 的页面：`/system/area`（地区树、IP 查询弹窗）、`/infra/data-source-config`（主库行、错误密码提示、新增/编辑/删除）。OAuth2：`/system/oauth2/oauth2/application`（新增时不传图标的后端校验提示、经主配置上传图标后新增、编辑回显与保存、状态筛选、删除）与 `/system/oauth2/token`（强退另一会话的令牌后该令牌 401、记 202 日志）；种子的主文件配置是外部 S3 示例，上传前先在「文件配置」把 DB 存储设为主配置，DB 存储的 `domain` 是种子的 `127.0.0.1:48080`，图标地址按实际服务端口才能取回。短信：`/system/messages/sms/sms-channel`（新增，回调 URL 校验提示）、`sms-template`（新增、测试发送、导出）、`sms-log`（详情、导出），登录页「手机登录」与「忘记密码」——先在专用库关闭种子渠道 4 与测试渠道，使发送只记 IGNORE、不出网，验证码从库里读，结束后恢复库内数据。验证码另跑一轮：服务开启验证码（默认 `blockPuzzle`），前端 `VITE_APP_CAPTCHA_ENABLE=true`，用 Playwright 的 `mousedown`/`mousemove`/`mouseup` 真实拖动滑块完成登录；顶栏租户下拉验证 `visit-tenant-id`。
- 改到可选 feature 下的代码时，带上该 feature 再跑一遍 clippy 和 test。
- 改动依赖后，用 `cargo tree` 确认默认构建没有带进外部中间件的 SDK。
- 用 `#[allow(...)]` 关掉 clippy 警告时写明原因。
- 汇报按根规范第 7 节，并写明测试实际连接的数据库。

## 13. 首版范围与待定事项

- 先验 Vue3 Element Plus。Rust 独立运行，首发单节点。MySQL 与 PostgreSQL 都通过了同一批集成测试与 HTTP E2E（MySQL 8.4、PostgreSQL 17）；其它版本与 PostgreSQL 兼容的国产库未验证，Vue3 浏览器验收只在 MySQL 上做过。
- P0 验收用户与角色的 7 处操作日志。P1 的公告推送 `notice-push` 支持 WebSocket 和 SSE，按 Java 的 `transport` 选择，分别验收两套连接与投递。
- 地区与 IP 已随批次 D 实现（第 1 节），只读 IPv4 的 v2 XDB，IPv6 的处理见 [DIFF.md](DIFF.md)。
- 已编入并在用的依赖：Cron（`croner`）、文件存储（`rusty-s3` + `reqwest`、`suppaftp`、`russh` + `russh-sftp`，均为默认编入的纯 Rust 实现）、Excel（`rust_xlsxwriter`、`calamine`）、邮件（`lettre`）；可选 feature 下的推送 MQ SDK（`rskafka`、`lapin`、`rocketmq-client-rust`，见第 11 节）。仍待定：浏览器 E2E 工具、MSRV。
- WebSocket/SSE 的多实例发送器（Redis、Kafka、RabbitMQ、RocketMQ）已按第 11 节实现为可选 feature，默认构建与首发单节点仍只用进程内发送。验收为本地独立依赖上的两个 Rust 实例（见第 12 节）与 Java 消息类的离线报文对照；Java 与 Rust 实例共用同一总线的实机联调、TLS/SASL 的 Kafka、云上托管的 MQ 未验证。
- 已处理（2026-12-14）：用根 SQL 原样初始化 PostgreSQL 后，第一次经接口新建的租户取到 `system_tenant_seq` 的 167，种子里该编号已有「租户管理员」角色，创建租户报 1_002_002_001（外部回执 fc0c7f8 实测；Java 同一脚本用同一序列，按源码推断同样如此，未经 Java 服务实测）。根 SQL 不改，部署步骤见第 8 节（`rust/deploy/postgresql-after-import.sql`），启动时只记警告；验证见第 12 节 `tests/tenant_sequence.rs`。是否修正根 SQL 仍由协调者决定。
- OAuth2 管理端已实现（`system::oauth2`）：客户端的增删改查与分页（`OAuth2ClientController`，表忽略租户，`client_id` 唯一，六个列表列按 JacksonTypeHandler 读写 JSON 数组并保留 null 成员，更新只写非 null 字段，单删校验存在、批删不校验，删除写 `updater`），访问令牌按请求租户的分页与强制退出（`OAuth2TokenController`，经 `AuthService::logout(token, LOGOUT_DELETE)` 记 202 登录日志、不更新最后登录信息，不存在与别的租户的令牌照常成功且不受影响；日志的用户类型取被撤销的令牌，创建人、更新人与访问令牌行的删除人是当前管理员）。参数先于权限码校验，四个删除接口的参数也取表单请求体（`ServletParams`）。客户端状态按当前库的列范围（MySQL `tinyint`、PostgreSQL `int2`）在写库前校验；强制退出会员令牌时 Java Mini 反射加载会员模块失败（500、令牌已删、不记日志），Rust 照常记 202 日志，见 [DIFF.md](DIFF.md)。OAuth2 开放接口（`/system/oauth2/*`，授权码、令牌、校验与用户信息）、infra 代码生成示例 Controller 不在首版范围。用户 App 已支持地区树、按类型查询字典数据（均免登录、需要租户）与按域名查租户（免登录、忽略租户），管理员令牌访问 App 接口返回 403。
- 社交登录已实现（差异见 [DIFF.md](DIFF.md)），微信公众号 JS-SDK 签名、小程序手机号/小程序码/订阅消息/发货信息等微信 API 与 `send-subscribe-message` 测试接口不在首版范围。`register`、`create-qrcode`、`confirm-qrcode`、`qrcode-login` 已接入。注册开关取全局参数 `system.user.register-enabled`，扫码确认要求登录，领取结果校验租户及凭据且只能成功一次。

## 14. 与 Java 的差异

- 有意与 Java 不同的行为记在 [DIFF.md](DIFF.md)，写明原因、影响的接口和验证来源；没有记录的差异按缺陷处理。
- 编码、写测试和评审改到对外行为（HTTP 返回、线格式、数据行、缓存、日志、推送报文）时，同批读 DIFF.md 里对应模块的条目；行为与 Java 不同的改动在同一次改动里新增或更新条目，改回 Java 行为时删除条目。未经验证的功能不因迁移条目而改变状态。
