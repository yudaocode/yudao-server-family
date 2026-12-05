# Rust 实现规范

继承[根规范](../AGENTS.md)，这里只写 Rust 的做法。

## 1. 现状

- Cargo workspace 已建立，现有成员是 `yudao-server`、`yudao-framework`、`yudao-module-system`；`yudao-framework-macros`、`yudao-module-infra` 用到时再建。检查与测试命令见第 12 节。
- 已确认的选型：Axum + Tower、Serde、validator、SeaORM（MySQL 与 PostgreSQL）、redis-rs、utoipa、tracing、MiniJinja、testcontainers-rs。其它依赖没有选定，见第 13 节。
- 工具链用 `rust/rust-toolchain.toml` 锁定为 1.100.1，需要 rustup 1.23 及以上。

## 2. Workspace 与依赖方向

```text
rust/
├── Cargo.toml                  # members = ["crates/*", "crates/yudao-framework/macros"]
├── crates/
│   ├── yudao-server/           # main、配置、组装依赖、合并 Router
│   ├── yudao-framework/        # 跨业务能力
│   │   └── macros/             # yudao-framework-macros，proc-macro
│   ├── yudao-module-system/
│   └── yudao-module-infra/
```

数据库初始化脚本在仓库根的 `sql/`，见根规范第 5 节。

| crate | 允许依赖的本仓库 crate |
| --- | --- |
| `yudao-server` | system、infra、framework |
| `yudao-module-system` | framework，以及 infra 的 `api` 模块 |
| `yudao-module-infra` | framework |
| `yudao-framework` | macros |
| `yudao-framework-macros` | 无 |

- framework 放跨业务能力，计划中的模块有 web、security、tenant、datascope、db、redis、captcha、ip、operatelog、ws，用到时再建。业务表、业务 DTO 和业务流程留在 system 或 infra。
- framework 需要业务能力时（令牌校验、权限判定、租户校验、字典、操作日志和 API 日志的写入），在 framework 定义 trait，由 system 或 infra 实现，server 注入。
- infra 不依赖 system。system 只通过 infra 的 `api` 模块调用它，目前是参数配置、WebSocket 发送和 SSE 发送。
- 不新增顶层 crate。先用模块和 feature 隔离，有独立复用、独立发布的需要或实测的编译成本时再提出拆分。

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

## 4. Handler 与 DTO

- handler 只做三件事：取参、调用 service、包装响应。业务规则、数据库和 Redis 访问都不写在 handler 里。
- Axum 的类型只出现在 `handler.rs` 和 framework 的 web 模块。service 与 repo 的签名里没有 Axum 类型。
- 请求体和查询参数用 framework 的 `ValidatedJson`、`ValidatedQuery` 提取。校验失败的响应按根规范第 4 节：HTTP 200，`code` 为 400，`msg` 是「请求参数不正确:」加首个字段错误。
- Java 的跨字段校验用 validator 的 schema 函数。Java 的分组校验改在 service 里按开关显式判断。
- 每条路由带 Java 的权限码，字符串与 Java `@PreAuthorize` 里的一致。免登录的接口显式标出。
- 路由写 `#[utoipa::path]`，DTO 派生 `ToSchema`。字段说明可以后补，路径、方法和参数位置要与 Java 一致。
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
- 创建租户、重置密码等流程里，内层 `#[log_record]` 只生成日志数据，由外层收集并在提交成功后入队。
- 普通缓存失效失败要记录，由 TTL 兜底。权限撤销、令牌失效首版以数据库为准，查询失败时拒绝授权。提交后的缓存清理、日志和在线推送失败单独记录。日志和在线推送尽力交付，进程崩溃时可能丢失。
- 首版只使用上述事务边界。出现需要局部回滚的用例时再评估 `SAVEPOINT`，出现跨用例复用或可靠投递需求时再评估提交后队列或 outbox。

## 8. 双库

- 同一份代码支持 MySQL 和 PostgreSQL，方言由连接的后端决定。
- 应用不改 schema，也不引入迁移框架。启动时只读检查所需的表和列，缺失时报错退出。数据库初始化使用仓库根 `sql/<db>/ruoyi-vue-pro.sql`；首发只交付 MySQL，PostgreSQL 运行验收见第 13 节。
- 主键在 MySQL 用自增，在 PostgreSQL 先取 `<表名>_seq` 的下一个值再写入。两者都经 framework db 模块的统一入口，业务代码不直接写 `nextval`，也不给表加默认值。
- `deleted` 在 MySQL 是 `bit(1)`，在 PostgreSQL 是 `int2`。候选做法是 entity 不映射这一列，查询统一加 `deleted = 0`，逻辑删除写 `deleted = 1`，由 framework db 模块提供。它还没有经过双库验证，验证通过后再写成要求；在此之前，软删除的读写都经 framework db 模块的统一入口，不在各 repo 里各自处理。
- MySQL 其余的 `bit(1)` 列在 PostgreSQL 是 `bool`，Rust 用 `bool`。`tinyint` 和 `int2` 用 `i16`。`datetime` 和 `timestamp` 用不带时区的日期时间类型。
- `create_time`、`update_time`、`creator`、`updater` 由应用写入。PostgreSQL 的脚本没有 `ON UPDATE`。
- 方言差异由 framework db 模块的通用辅助函数处理，已知的有按时间分批删除和 `FIND_IN_SET`。repo 调用这些辅助函数，表名和条件由 repo 给出。
- 字符串比较是否区分大小写，MySQL 取决于各列的排序规则，PostgreSQL 默认区分。逐列按脚本确认，与同一种库上的 Java 行为一致即可。
- repo 的测试写成同一组用例能在两种数据库上运行。实际只跑了一种就在汇报里写明。实测通过之前不对外声明支持 PostgreSQL。

## 9. 认证、验证码与消息

- 访问令牌和刷新令牌用 `Uuid::new_v4().simple()` 生成，写入 `system_oauth2_access_token` 和 `system_oauth2_refresh_token`。访问令牌的 Redis 键为 `oauth2_access_token:{token}`，令牌失效判定按第 7 节以数据库为准。
- 密码用 BCrypt，强度与 Java 一致。mock 登录只在开发配置里开启。
- 验证码支持 `blockPuzzle`、`clickWord`、`pictureWord` 三种模式，默认 `blockPuzzle`，一次部署配置一种。引擎和存储接口在 `framework::captcha`，Redis 存储由 `framework::redis` 适配，素材在 framework 的 `resources/captcha/`。HTTP 接口、配置和登录时的二次校验在 system。二次校验的票据只能消费一次。
- WebSocket 默认用进程内的 Local 发送器。Redis 和外部 MQ 是可选集成，见第 11 节。

## 10. 宏

- `yudao-framework-macros` 设置 `proc-macro = true`，不依赖 framework。framework 依赖它并重新导出，业务 crate 只依赖 framework。
- 宏只做语法解析和代码生成。上下文、差异计算、队列和写库这些运行时逻辑放在 `framework::operatelog`，展开后的代码用 `::yudao_framework::` 绝对路径调用。
- 模板或参数不合法时，给出指向原位置的编译错误。
- 目前只规划 `#[log_record(...)]` 和 `#[derive(DiffLog)]`。新增宏之前，先确认普通函数或泛型做不到。
- 实现操作日志时，`type`、`sub_type`、`biz_id`、`action` 与 Java 的七处 `@LogRecord` 逐一对照。

## 11. Cargo features

- 默认构建不包含外部消息中间件的 SDK。
- 可选集成的依赖声明为 `optional = true`，feature 用 `dep:` 启用依赖，适配器代码放在 `#[cfg(feature = "...")]` 下。已定的名称是 `ws-redis`、`mq-rabbitmq`、`mq-kafka`、`mq-rocketmq`。
- server 用同名 feature 转发给 framework。
- feature 只增加能力，不改变已有行为。任意组合都应当能编译。
- 运行时用 `yudao.websocket.sender-type` 在已编入的实现里选择，默认是 `local`。配置了没有编入的实现时，启动报错并列出可用项。
- 适配器随实际需求实现，不预先写空壳。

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

- 依赖数据库的集成测试标为 `#[ignore]`，连接 `YUDAO_TEST_DATABASE_URL` 指向的专用库，用 `cargo test --workspace -- --include-ignored` 运行；只跑默认命令时不报告这些测试通过。专用库用仓库根 `sql/mysql/ruoyi-vue-pro.sql` 初始化，测试会写入并删除名称以 `rust-it` 开头的租户，不要指向开发或生产库。临时起库示例（在仓库根执行，按 `docker port` 输出的端口拼连接串 `mysql://root:<密码>@127.0.0.1:<端口>/yudao`，等日志出现第二次 `ready for connections` 后再连）：

  ```bash
  docker --context desktop-linux run -d --name yudao-rs-it-<后缀> -e MYSQL_ROOT_PASSWORD=<密码> -e MYSQL_DATABASE=yudao \
    -p 127.0.0.1::3306 -v "$PWD/sql/mysql/ruoyi-vue-pro.sql:/docker-entrypoint-initdb.d/init.sql:ro" \
    mysql:8.4 --character-set-server=utf8mb4 --collation-server=utf8mb4_unicode_ci
  ```

- HTTP E2E 在仓库根运行 `e2e/rust/run.sh`（先 `cargo build -p yudao-server`，选项见 `--help`）。它自建并清理专用 MySQL 容器，不读取 `YUDAO_TEST_DATABASE_URL`，与上面的集成测试库互不影响。
- 改到可选 feature 下的代码时，带上该 feature 再跑一遍 clippy 和 test。
- 改动依赖后，用 `cargo tree` 确认默认构建没有带进外部中间件的 SDK。
- 用 `#[allow(...)]` 关掉 clippy 警告时写明原因。
- 汇报按根规范第 7 节，并写明测试实际连接的数据库。

## 13. 首版范围与待定事项

- 先验 Vue3 Element Plus。Rust 独立运行，首发单节点。MySQL 先交付，PostgreSQL 通过同一批用例后再声明支持。
- P0 验收用户与角色的 7 处操作日志。P1 的公告推送 `notice-push` 支持 WebSocket 和 SSE，按 Java 的 `transport` 选择，分别验收两套连接与投递。
- P2 只评估地区与 IP 能否提前进首发，结合 Rust 样本回归和排期决定。
- 依赖：Cron 库、对象存储的 SDK（OpenDAL 是候选）、各 MQ 的 SDK、浏览器 E2E 工具、MSRV。

## 14. 与 Java 的差异

- 调度以 `infra_job` 为定义来源，只运行一个调度实例，不读写 `qrtz_*`。停机期间错过的触发直接跳过，Java 默认补跑一次。
- 操作日志在事务提交后才入队。Java 在方法返回后立即异步写入，外层事务随后回滚时日志可能已经写入。
- IP 查询只读取 IPv4 的 v2 XDB，IPv6 返回未知。Java 对 IPv6 的表现还没有对照。
