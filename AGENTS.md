# yudao-server-family 开发规则

本仓库用多种语言实现芋道 Java 后端的 System（系统管理）和 Infra（基础设施）模块。各语言目录的 `AGENTS.md` 继承本文件，只补充本语言的做法。两者不一致时，范围更具体的语言目录规则优先；影响契约的分歧在汇报里写明。

- Rust：[rust/AGENTS.md](rust/AGENTS.md)
- Go：[go/AGENTS.md](go/AGENTS.md)
- Node.js：[nodejs/AGENTS.md](nodejs/AGENTS.md)
- Python：[python/AGENTS.md](python/AGENTS.md)
- .NET：[dotnet/AGENTS.md](dotnet/AGENTS.md)
- PHP：[php/AGENTS.md](php/AGENTS.md)

## 1. 现状

- 六种语言目录都已有 System、Infra 的实现，范围以各语言 `AGENTS.md` 第 1 节为准。共用 HTTP 契约用例在 `e2e/tests/`、夹具在 `e2e/support/`，统一入口 `e2e/run.sh`（第 6 节）；`e2e/<lang>/run.sh` 是各语言的启动与部署适配。浏览器 E2E 工具未选定，CI 还没有。
- 目录与命名的家族目标见第 9 节，迁移做法见第 10 节。迁移按语言并行，尚未迁移的部分沿用现有路径和命令。
- 面向使用者的文档统一放在芋道文档（doc/cloud），本仓库不另写开发手册。
- 可用的命令和流水线以仓库里实际存在的清单文件、CI 配置和具体路径下的规则为准，动手前先看。新建之后同步更新对应的 `AGENTS.md`。

## 2. 契约基线

- HTTP 行为以固定版本的芋道 Java 实现为准。当前 Java 基线是 `yudaocode/yudao-boot-mini` 的 `master-jdk17` 分支，commit `9be291b8976509ce2e5efd57f71c51f6abb2a510`。
- 管理端首批对照的 commit 与 Java 基线一起记在根 `README.md`，之后以 README 为准。
- 升级基线是一次独立变更：先更新 README，再重新核对第 4 节和 `sql/` 里的表结构，最后重跑已有实现的 E2E。
- 不维护 `contracts/` 目录。断言和测试数据放在 E2E 用例里。

## 3. 对照方法

1. 找到 Java 入口。Controller 给出路径、方法、参数位置、权限码、是否免登录和是否忽略租户；请求与响应 VO 给出字段和校验；Service 给出错误码、事务、缓存和日志；Mapper 与 SQL 给出查询条件。
2. 记录可观察的行为：HTTP 状态、`code` / `msg` / `data`、字段名与类型、空值、时间、长整型、分页、文件响应，以及数据行、缓存、日志这些副作用。
3. 源码读不出结论，或者涉及序列化、默认值、多个错误的先后时，启动基线版本的 Java 服务，用同一个请求比对实际返回。
4. 有意与 Java 不同的行为，写进所属语言目录的差异记录，写明原因和影响的接口：Rust 是 [rust/DIFF.md](rust/DIFF.md)，其它语言是该目录 `AGENTS.md` 的「与 Java 的差异」一节。没有记录的差异按缺陷处理。

## 4. 已核对的线格式

以下在 Java `9be291b8` 的源码上核对过，没有逐条实跑。更换基线后重新核对。范围限于统一 JSON 响应的接口。

- 管理端接口前缀是 `/admin-api`。认证头为 `Authorization: Bearer <token>`，租户头为 `tenant-id`，切换租户用 `visit-tenant-id`。
- JSON 响应体是 `{code, data, msg}`，成功时 `code` 为 0。已核对的分支是参数校验失败（400）、未登录（401）、无权限（403）、业务异常和全局异常处理兜底的系统异常（500）：它们返回 HTTP 200，错误写在 `code` 和 `msg` 里。文件流、下载，以及发生在框架或路由边界、没有进入这些处理分支的错误，不套用这一条，按各接口的实际返回对照。
- 分页请求用 `pageNo` 和 `pageSize`，`pageSize` 上限 200；分页响应是 `{list, total}`。
- `LocalDateTime` 输出毫秒时间戳，按服务端时区换算。字段带 `@JsonFormat` 时按它的格式输出字符串。
- `Long` 严格落在 `-9007199254740991` 与 `9007199254740991` 之间时输出数字。等于这两个边界值或超出时输出字符串。E2E 建议覆盖 `9007199254740990`、`9007199254740991` 和它们的负值。
- 没有配置省略空值，值为空的字段照常输出 `null`。

没有列出的行为，按第 3 节逐个接口对照。

## 5. 各语言共同规则

- 路径、方法、参数位置、权限码、错误码与文案、表结构沿用 Java。命名和目录按各语言的习惯。
- 领域名沿用 Java：能和 Java 一一对应的业务小模块和公开能力，模块、目录和公开入口优先用固定 Java 基线的同一个领域词，方便迁移用户按 Java 名直接搜到；大小写、单复数和文件组织仍按本语言习惯。例如（9be291b8）：地区树与 IP 查询在 Java 是 system 的 `controller/admin/ip`（`AreaController`），对应模块叫 ip；在线推送在 Java 是 `framework.websocket`、`framework.sse` 两个包，infra 对外是 `api/websocket` 的 `WebSocketSenderApi` 和 `api/sse` 的 `SseSenderApi`，对应 websocket、sse 两个领域和各自的发送入口，不另立 push；定时任务是 infra 的 `job`（`JobController`、`JobLogController`）。目录层级与各领域落点见第 9 节，已有目录按第 10 节分批迁移。
- 六种语言为框架能力命名时，先核对固定 Java 基线对应的 starter 和实际子包，沿用同一领域词，目录层次按本语言惯例。例：认证用 `security`，通用限流对应 `protection` starter 的 `ratelimiter`，字段脱敏和 API 报文加解密分别对应 `web` starter 的 `desensitize`、`encrypt`。日志字段遮蔽归日志模块，数据库字段加解密对照 MyBatis 的 `EncryptTypeHandler`，业务专用实现留在所属业务。尚未实现的能力等实际实现时建立对应目录，不预建空目录或空实现。
- 数据库使用仓库根 `sql/` 中从 `ruoyi-vue-pro` 的 `master-jdk25` 提交 `afab7ede4bebf8e2931a6557d0c15d6c55d0d51c` 复制的初始化脚本。MySQL、PostgreSQL、金仓、瀚高、openGauss、OceanBase、Oracle、达梦、SQL Server 保留上游结构，沿用双库基线中 25 条配置数据的脱敏规则。脚本入库和应用兼容分别验收。应用启动时只读检查，不建表、不改表。测试在专用数据库里自建测试数据。
- 应用启动时只读检查所需的表和列，不建表，也不改表。
- 访问带 `tenant_id` 的表时，查询、计数、更新、删除和联表都带租户条件。忽略租户要显式写出并说明原因。新增这类访问时，补一个两租户互不可见的用例。
- 数据权限的范围条件，列表、计数和导出共用同一份。
- 多步写入放在一个事务里。缓存失效、日志、消息推送这些副作用在事务提交后执行。
- 时间换算使用显式配置的时区，与对照的 Java 服务保持一致。
- 各语言目录自己管理依赖、构建、数据库初始化说明和发布，默认不跨语言共享代码。
- 密钥、令牌和真实账号不入库。测试账号和令牌在测试里现场创建。

### 开发与评审都要检查过度防御

- 新增判断前先看输入从哪里来、哪一层已保证它合法。HTTP 入口已拒绝的非法参数，内部调用也有同样保证时，Service 和 Repo 不再重复检查。任务、消息等独立入口要核实自己的输入来源。
- 不用空集合、默认值或成功响应掩盖数据库、网络或解析错误。兼容分支、重试与降级要有契约、实际调用方或已复现故障作依据，优先复用现有处理。
- 评审时指出具体分支、触发条件和已有保证，说明删除后对正常及异常行为的影响。鉴权、租户隔离、数据权限、敏感信息保护和事务一致性等边界必须保留。缺少依据时先核实，不按代码行数或判断数量裁定。

### 规范检查

在仓库根用 Python 3.9+ 运行 `python3 e2e/checker/check.py scan --diff`，检查 HEAD 以来的暂存、未暂存和未忽略的新文件。删除与改名会重新检查受影响模块的目录和公共枚举。全仓核对使用 `python3 e2e/checker/check.py scan --json`。提交后用全仓扫描，干净工作树的增量结果不能代替全仓检查。

- `auto` 检查三层源码目录、错误码归属和四个公共枚举文件，违反时退出码为 1。存在文件不代表功能已接入。
- `assist` 给出目录缺口、来源命名、框架反向导入和 E2E 重名线索。核对装配、语言例外和兼容语义后再处理，不为消除提示新建空包。
- `manual` 由实现与评审人员核实，例如按第 5 节追踪调用链，确认删除重复检查后仍保留必要边界。
- `python3 e2e/checker/check.py list` 列规则，`python3 e2e/checker/check.py explain FAM-DIR-002` 查规则出处。改规则后运行 `python3 e2e/checker/check.py validate` 核实引用章节，再运行 `python3 -B -m unittest discover -s e2e/checker`。

## 6. 测试

- 单元测试和语言内的集成测试跟随实现，放在语言目录里，按该语言的惯例组织。差分样本、Java 探针与生成物的落点见第 9.4 节。
- E2E 通过 HTTP 和真实管理端访问已启动的服务。不引用实现内部模块，不用 mock、桩响应或修改前端文案代替后端行为。
- 所有 HTTP、WebSocket、SSE 契约用例只写在根目录 `e2e/tests/test_*.py`，共用夹具在 `e2e/support/`。目录按业务命名。六种语言使用同一份测试 ID、输入和断言，禁止按语言覆盖预期、复制接口用例或维护排除清单。
- 每种语言每次运行都新建独立的数据库和用到的外部依赖，用仓库根 `sql/` 对应的初始化脚本建库，测试账号和数据在本轮创建。服务和依赖只监听 `127.0.0.1` 的随机端口。运行入口只使用本轮生成的连接配置，退出时只清理本轮资源。
- `e2e/run.sh --list` 自动发现公共清单。`e2e/run.sh <lang> --db mysql` 与 `--db postgresql` 分开执行。扩展库用 `--db mariadb`、`--db tidb`（复用 MySQL 初始化脚本）和 `--db kingbase`（PG 模式，使用金仓脚本）分开验收。同样的配置在六端使用同样的清单。外置存储加 `--file-storage`。FTP 主动模式需要回连客户端，宿主机上的服务由 `uv run --script e2e/support/active_ftp.py` 启动独立的环回 FTP 夹具，容器内服务沿用同一网络内的 FTP。SSE 开启与关闭分别跑。按需用 `e2e/run.sh <lang> --only 模块名,完整测试ID --db mysql` 补跑，按语言、数据库和 ID 去重，保留冲突结果。
- `e2e/<lang>/` 只放启动、部署、进程退出、原生生成物编译和运行环境适配。用 `e2e/run.sh <lang> --native 模块名` 单独验证，不混入公共接口通过率。多实例、外置存储等按环境能力提供相同夹具，条件不足单列。执行率为实际执行数除以适用数，通过率为通过数除以实际执行数。未实现要有路由或源码证据，实现不一致、环境阻塞与待核实分开统计。
- 断言来自 Java 基线的源码或实际返回，在用例里注明来源。
- 共用用例只断言与 Java 基线一致的行为。参数校验失败的文案只断言单一字段违规的情形；多个字段同时违规时 Java 不保证取哪一条，各语言的取法写在各自的差异记录（第 3 节第 4 条）里，不进共用断言。已有实现差异记录到对应文档，保留公共契约的失败证据。
- 初始化脚本不带业务数据，用例需要的数据在测试里现场创建，与初始化脚本分开。

## 7. 运行证据

- 汇报结果时分开写三类：静态检查、实际运行、没有验证。实际运行要给出命令、数据库种类与版本、基线 commit 和通过与失败的数量。
- 没有运行过的检查不写成通过。失败时贴出关键输出。
- 服务起不来、依赖连不上或登录受阻时如实报告，不换一种方式绕过后当作验收。
- 声明支持某种数据库或某个管理端之前，这个组合要有实际运行记录。

## 8. 范围

- 改动范围跟随任务：通常是一个语言目录和它的 `e2e/<lang>/`。共用规则的调整，或用户明确要求的多语言改动，可以跨目录。Java 基线和管理端是只读参照。
- 还没有立项的语言不建目录，也不放占位代码。用户明确要求先写规范时，对应语言目录可以先放 `AGENTS.md`。
- 语言目录里列为待定的事项，不按已定方案实现；需要用到时先问。
- 新依赖和新的顶层目录，要有当前任务的实际需要。

## 9. 目录与命名

本节是用户 2026-12 确认的家族目标（目录方向 31 项、复审 R1–R25，R16 取备选），编号写在括号里。六种语言已采用三层目录。具体落点以各语言源码为准，尚未对齐的目录及同包例外按本节逐项核查。

### 9.1 层级与入口

- 一级统一为 framework、system、infra（Rust crate、Go `internal/*`、Node.js / Python / PHP 目录、.NET 项目），二级用 Java starter 子包或 `controller/admin` 包的领域词，三级及以下按职责和语言惯例（#26）。
- 入口文件（Rust `lib.rs` / `mod.rs`、Python `__init__.py`、Node.js `*.module.ts`、.NET `*Module.cs`、Go 的装配文件、PHP `route/`、`provider.php`）只做声明、导出、装配或必要的初始化，不放业务实现。混合职责的大入口按职责拆到同级文件，不设统一行数阈值（#25、#28、R2）。入口核对范围含启动装配、HTTP 路由、命令与后台进程（#30、R4）。
- 已确认的领域入口保留包（目录）结构，内部单个类型不另建目录，未实现的能力不建占位文件（R22）。单文件领域改成目录时，原实现移到同级实现文件，入口只做声明与导出，不把整块实现搬进 `mod.rs`、`__init__.py`；security 保持单包，具体职责用同级文件（R2）。
- 子目录门槛：有独立职责和实际代码才拆，单文件职责平铺，多文件再建子目录。从同一源文件拆出多个文件时写明迁移的符号，不整份复制（R10、R17）。
- 第三方协议：社交登录的钉钉、企业微信、公众号、小程序各一个文件，HTTP、state、工厂共享；短信渠道和文件存储每个实现一个文件；协议相同、只差配置的共用实现（#29、R3）。

### 9.2 Framework

- `config`：共享运行配置与日志初始化。server 入口继续组合 system、infra 的配置，framework 不反向依赖业务（#1）。
- `common` 只收明确共享的职责：`exception`（业务异常、`ErrorCode`、全局错误码，R18）、`pojo`（分页与统一结果）、`validation`（通用校验）、`util`（按 string、json、time、collection、properties 等用途分）、`enums`（`CommonStatus`、`UserType`、`Terminal`、`DateInterval`）。`DocumentEnum` 只作对照，未使用的 RPC 常量不建，中间件顺序写在注册点，不建笼统的收纳包（#2、#24、R14）。
- `web`：JSON 适配、请求参数绑定、HTTP 异常映射分别在 `web/json`、`web/binding`、`web/exception`，通用异常定义仍在 `common`（#6）。Go 的 web 同包分文件（R24）。
- `security` 保持单包，用同级文件承载实现，不拆 authentication、permission 子包（#4、R2）。
- `db`：数据库访问、事务、字段加解密（对照 `EncryptTypeHandler`）。infra 的数据源配置管理叫 `datasource`（#3、#15）。`DataSourceEnum` 只记 master / slave 路由常量，没有多数据源路由时不建（R20）。
- `protection`：按职责提供 `ratelimiter`、`idempotent`；lock4j、signature、desensitize、encrypt、xss 同样按需实现，不预建空实现（#5、R15）。
- 其余领域：`datapermission`、`tenant`、`redis`、`captcha`、`ip`、`operatelog`、`apilog`、`dict`（字典查询、校验与标签翻译，Excel 经它取字典）、`excel`（只做表格读写与转换）、`job`（`JobHandler` 接口、Cron 与调度器）、`mq`（中间件传输，默认进程内）、`websocket`、`sse`（两个独立入口，共享内部连接能力，不另立 push）。
- Starter 枚举归所属领域的 `enums`：`AreaType` → ip、`OperateType` → apilog、`SseCloseReason` → sse，三者逐值对齐（SSE 四项 `REPLACED`、`CLIENT_CLOSE`、`SHUTDOWN`、`TOKEN_INVALID`）；`JobDataKey` → job、`DbType` → db 按本端实现适配，兼容库优先复用 MySQL、PostgreSQL 方言，按实际差异扩展 `DbType`。`Kind`、`SendResult`、`Dialect` 等实现类型保持内部。拆包会破坏依赖时，允许单个枚举在同包独立成文件（#27、R1）。

### 9.3 System 与 Infra

- system：`dept`、`post` 平级（#7）；`tenant` 合并模块入口，保留 `tenant/package`（#8）；`security` 提供业务安全适配，经接口对接 framework（#9）；`permission` 下分 `role`、`menu`、`grant`（#11）；`social/provider` 是第三方连接的统一入口，账号绑定与事务留在 `social`（#12）；`sms` 按 channel、template、log、code、send、client 分职责，回执在 callback（#13）；`mail` 按 account、template、log、send、smtp 分（#14）；`job` 放 `TokenCleanJob`、`DemoJob`（#10）。
- 例外：Go 的 permission 保持单包，按 `role.go`、`menu.go`、`assign.go` 分文件；Rust 的共享 service 留在 `permission` 父层，授权专用逻辑放 `grant`（R7）。Go 的 sms、mail、file 中共用同一接收者的业务留在同包分文件，没有反向依赖的独立客户端才建子包（R21）。sms、mail 的子目录按 R17 的门槛。
- infra：`datasource` 统一数据源配置、连接测试、业务与查询（#15）；`job` 放任务定义与执行日志，调度归 framework，处理器由各模块提供（#16）；`file` 管文件与配置，存储适配放 `file/client`（#17）；`codegen` 分 `engine`、`meta`、`templates`，Rust 的模板文件保留在 `rust/infra/resources/codegen`（#18、R6）；`logger`、`redis` 保留（#19、#20）；`api` 是跨模块调用的公开入口，内部实现私有（#21）。
- system 调用 infra 只经 infra 的 `api`。例外：Python 的公告推送直接用 framework 的 WebSocket、SSE 公开 sender，不加转发层（R9）。
- 枚举：每个业务枚举一个文件，放模块的 `enums`（.NET 为 `Enums`）；模块错误码单独一个文件，同在 `enums`；包入口随方案一起切换（#22）。

### 9.4 测试资源与生成物

- 语言单测按各自惯例，HTTP、WebSocket、SSE 契约按第 6 节共用（#31）。
- 差分样本、Java 探针与它们的输入输出放测试资源目录：Go 就近 `testdata/`；Rust 新增统一用所属 crate 的 `tests/fixtures/`，存量 `infra/testdata/` 随所属模块修改时迁（R5、R23）；HTTP 共用样本在 `e2e/support/fixtures/`，Rust 专有的集成测试样本独立维护（R12）。
- Excel 等兼容探针随各语言测试目录组织，保留隔离环境；默认测试和静态检查不引入探针专属依赖，临时输出不入库（R19）。
- 生成器可以在包内、`scripts/` 或 `tools/`，统一登记命令、输入与输出；生成文件写明来源和重建命令（#31、R11）。生成文件改名时，脚本、输出文件、类名、消费者与说明同批更新，并先确认能在仓内重建（R8）。

### 9.5 命名例外

- 公开类型、文件和通用工具按职责命名，不带 `Java`、`Hutool` 等来源前缀，兼容语义写进注释和测试（#23）。
- 只有真正模拟源语义的内部实现、测试探针、原始样本与外部模板可以保留来源名（如 Quartz、Jsoup 移植，Java 探针类），由语言规则逐个列明可见范围（R13）。

## 10. 目录迁移

- 先列移动、拆分、合并、新增、保留清单，经用户批准后分批执行（R10）。本轮清单已批准，六语言并行执行阶段 0–7，阶段 8 功能另行验收。清单见 `/Users/yunai/Java/yudao-all-in-vben/project_duibiao/server-family/目录迁移清单.md`。
- D1 已确认，.NET 项目目录简化为 `src/{Server,Framework,System,Infra}` 和 `tests/{UnitTests,IntegrationTests}`，项目文件名、程序集及根命名空间保持不变。D2 已确认，PHP 的 WebSocket 和 SSE 共用网关移入 `app/framework/websocket/workerman/`，保留命令入口及 Nginx 分流。
- 纯移动优先 `git mv`；每批核对导入、资源路径（嵌入、`include_str!`、构建脚本、项目文件）、生成器输出，跑本语言验收命令与 `e2e/run.sh <lang>`。
- 目录调整与功能实现分开交付。ratelimiter、idempotent，五端 MQ，四端 Excel，Python、.NET 的调度与任务处理器等都不随目录移动声明完成（R15、R25）。Python、.NET 已确认 D3，按 Apache-2.0 移植 Quartz 2.5.2 的 `CronExpression`，自行实现本地调度，保留上游许可、归属及修改说明，通过 Java 样本兼容验证后再验收注册、触发、清理与执行日志（R25）。
- 项目未上线，迁移不长期保留新旧两套路径，同一批次改完调用方、模板与文档（R16）。
- 迁移前在现有目录内改动，不为改名单独翻修；全新模块直接按第 9 节建。每批迁移完成后同批更新对应语言 `AGENTS.md` 的路径与命令。

## 11. 多语言并行开发

TODO @AI：这个不用写在 agents md 里；

- 各语言实现统一在当前工作区的 `main` 分支上开发。每个开发 Agent 只修改本语言目录和 `e2e/<lang>/`。仓库根文件、`sql/` 和共用 E2E 由协调者顺序处理。
- 提交前核对本语言的文件范围，只提交自己负责的改动。同步远端和处理合并冲突由协调者统一执行，保留其他语言的未提交改动。
