# PHP 实现约定

继承[根规范](../AGENTS.md)，这里只写 PHP 的做法。契约基线、线格式、租户、事务、测试与运行证据以根规范为准；令牌、提交后副作用这类已在 Rust、Go 确认过的家族约定，以 [Rust 规范](../rust/AGENTS.md)和 [Go 规范](../go/AGENTS.md)的对应章节为准，本文件只写 PHP 的落点和要额外防的坑。

## 1. 现状

- 2026-12-06 按用户「六种语言同时开工」的要求开工（取代下面「开工条件」里的按需立项）。已完成第一条纵切：PHP-FPM + MySQL + Redis 上的租户查名、登录前租户接口、登录、权限信息、刷新、登出，以及自实现的三种验证码。第二步完成单机 WS/SSE 投递样板（同日）：`php think yudao:gateway` 一个 Workerman 主进程下起 Channel 服务与网关 Worker（单进程，WS、SSE 共用），承载 `/infra/ws`、`/infra/sse/connect`、`/infra/sse/close`；FPM 上的 `/admin-api/infra/sse/get-config`、`send-demo` 经 Channel 短连接把消息交给网关。调度进程控制链路样板还没有做。
  - 实跑：单测 `unit` 套件；真库集成 `integration` 套件（本轮专用 MySQL 8.4、Redis 7.4）；HTTP E2E 经 nginx → 三个 FPM 容器（三种验证码各一）与网关容器，跑 `e2e/go` 的租户、登录、验证码、WebSocket、SSE 共用用例与 `e2e/php` 的路由加固、推送网关用例，SSE 关闭、开启各一轮。数量与命令见第 11 节，逐轮证据在 `output/family-six-languages.2tS6Q9/php-*`。
  - 推送已覆盖：真实 FPM → Channel → 网关 → nginx → 客户端；握手各分支、令牌参数与请求头、刷新令牌、两租户隔离、单发与群发、clientId 顶替（WS 4001、SSE REPLACED）、SSE 关闭接口、心跳、登出后 WS 4401 与 SSE TOKEN_INVALID。
  - 推送没有覆盖：Channel 不可用时 FPM 的发布失败路径、网关停机时的 SHUTDOWN、SSE 30 分钟上限、发送缓冲满时断开、禁用用户（复核只查令牌）、数据库或 Redis 故障时保留连接、多 Worker 与多实例、业务写入后的提交后推送（通知公告的推送是单独的接口，不随写入发生，目前没有这类用例）。
  - PostgreSQL 主业务库（2026-12-15）：同一批集成与 HTTP 用例在专用 PostgreSQL 17.12 上实跑（`e2e/php/run.sh --db postgresql --integration`，根 `sql/postgresql` 初始化），计数与跳过原因见第 11 节，差异见第 13 节「PostgreSQL 主业务库」；MySQL 仍是默认。
  - 没有跑：Vue3 浏览器、`e2e/go` 定时任务里依赖 `tokenCleanJob`、`demoJob` 或对未登记处理器直接写库的用例（排除项见 `e2e/php/run_tests.py`；调度进程本身由 `test_php_job_schedule` 覆盖）、`YUDAO_CAPTCHA_ENABLE=false` 一轮。
- 设计来源是后端调研页（`ruoyi-backend-survey.html`，不在本仓库）的 PHP 面板：用户已确认 49/49 项，即 3 个首版确认点、19 项技术选型、27 个模块，目录取路线 2（ThinkPHP 按模块，HTTP、定时和推送网关分进程）。架构参考 CRMEB v8.0（同一版本线和进程布局），Niushop V6 交叉参考，两者都只核对过依赖锁和目录，没有运行。
- Workerman Channel 推送样板：2026-12-05 用独立样板连续两轮通过，各 26/26。样板不在 `php/` 下，没有芋道业务，也没有对照 Java 契约。
  - 环境：PHP 8.4 FPM、ThinkPHP 8.1、ThinkORM 4、Workerman 4.2 与 Channel 1.2、MySQL 8.4、Nginx 同源代理。`/admin-api/` 进 FPM，`/infra/ws`、`/infra/sse/` 分别进 WS、SSE 两个 Worker，Channel 只在内部网络监听。
  - 已证明：真实 FPM 请求经 ThinkORM 写库，事务进行中两端收不到事件；提交后两端收到同一事件，并能读到已提交的行；回滚，以及内层保存点成功、外层回滚时，两端都收不到。
  - 没有证明：发布只说明消息交给了内核发送缓冲，Channel 没有确认和重投；Channel 不可用时的路径没有实测。
  - 没有覆盖：鉴权、租户隔离、clientId 替换、令牌失效断开、多 Worker、多实例、Channel 重启重连、PostgreSQL、Vue3 浏览器。
- 开工条件：排在最后，按需立项。有明确的使用方之后再开工；开工后先用登录、一次 WebSocket 推送和一个定时任务试做进程模型，再展开模块。定时任务的试做要包含第 3 节的控制链路，推送样板已通过，不能代替调度样板。
- 范围是芋道 Java 后端的 System + Infra，固定基线见根 `README.md`。独立运行，首发单节点（进程布局见第 3 节）。先验 Vue3 Element Plus。MySQL 先交付，PostgreSQL 用同一批用例实跑通过后再声明支持。
- 建立 `composer.json`、验收命令或 E2E 入口时，在同一次变更里更新本文件。

## 2. 已确认的选型

| 方面 | 选择 | 落地前要验证 |
| --- | --- | --- |
| 运行时 | PHP 8.4、Composer，依赖版本以建仓样板锁定 | — |
| HTTP | ThinkPHP 8.1 显式路由与中间件、ThinkValidate，PHP-FPM 承载 | 第 4 节的线格式各项 |
| 数据访问 | ThinkORM 4 查询构造器，显式传连接 | PDO 位字段、零值、时间；PostgreSQL 序列主键与回滚 |
| 常驻进程 | Workerman：独立的调度进程和 WebSocket / SSE 网关 | 第 3 节的进程布局 |
| 进程间通道 | Workerman Channel：提交事务的进程（FPM，或运行定时任务处理器的执行进程）把业务事件直接发给网关；同时承载 FPM 到调度进程的控制命令（手动触发、同步），带应用层回执（2026-12-15，第 3 节） | FPM 到网关的业务事件，提交、回滚的派发时机已由独立样板验证（第 1 节）；控制命令与回执由 E2E `test_php_job_schedule` 经真实进程验证；执行进程方向、鉴权、多 Worker、重连等未覆盖 |
| Redis | phpredis 扩展 | 常驻进程断线重连 |
| 令牌 | `random_bytes` 按 v4 生成或 ramsey/uuid；密码用 `password_hash` / `password_verify` | `$2y$` 与 Java `$2a$` 互认 |
| 调度 | Workerman 进程内调度；Cron 解析照 Go 移植 Quartz 2.5.2（`app/framework/job/quartz/`，2026-12-15） | 解析器已对照 Java 9740 条样本（第 9 节）；单节点调度进程与执行进程已实现（2026-12-15，第 9 节），集群模式未实现 |
| 验证码 | 服务端自实现，GD 出图 | — |
| 文件 | Flysystem（本地、S3、FTP、SFTP 适配器），预签名用 S3 SDK | 落地（阶段 19）：FTP、SFTP 用 Flysystem 适配器；S3 的读写也直接用 AWS SDK（第 13 节说明原因）；LOCAL 自写（阶段 11） |
| 日志 | Monolog | — |
| 接口文档 | swagger-php 属性生成 OpenAPI 3 | 在 ThinkPHP 下的用法 |
| 测试 | PHPUnit、PHPStan、代码风格检查；FPM 上的 HTTP 接口测试与 Workerman 网关、调度进程的常驻进程测试分开写 | FPM 接口测试经真实 FPM 还是框架内模拟请求；网关和调度进程起真实进程测的方式 |
| 代码生成 | 原生 PHP 模板加输出缓冲（P2） | 生成物通过检查 |

Laravel 保留为框架备选，Webman 保留为常驻 HTTP 备选，换用要问用户。没有选定的依赖见第 12 节。

## 3. 进程布局、目录与依赖方向

进程布局（单节点）：

- PHP-FPM 经 `public/index.php` 处理 `/admin-api` 的 HTTP 请求。
- 一个独立的调度进程，用 `think` 命令启动，只做时钟、认领和续租，认领到的执行（Cron 触发和手动触发）交给执行进程。每个实例最多一个，本地模式下整个部署只起一个。处理器可能长时间阻塞，放到单独的执行进程里运行（2026-12-15 定：每次执行由调度进程用 `proc_open` 按数组命令另起 `php think yudao:job-run`，不经 shell，载荷 JSON 走 stdin，stdout、stderr 接调度进程的 stderr），时钟和续租不被处理器阻塞（Go 第 9 节「两种模式共用的执行约束」）。处理器的业务事务在执行进程里开启和提交，提交后产生的推送由执行进程自己经 Channel 发给网关（规则同第 7 节），不经调度进程转发；调度进程本身不跑业务事务，不发业务事件。
- 后台增删改任务、暂停恢复和手动触发都由 FPM 接收，再交给调度进程：
  - 任务定义的增删改、启停由 FPM 写 `infra_job`，调度进程经变更通知或短周期对账 `infra_job` 得知。
  - 手动触发不改 `infra_job`，也不推进 Cron 水位，对账看不见它。FPM 要把它作为一条独立、可观察（能查到已送达或失败）的命令交给调度进程，调度进程排队后回执、HTTP 收到回执才返回（不等执行结果，见下一条），再由调度进程交给执行进程。
  - 已定（2026-12-15，本地模式）：任务定义由调度进程短周期对账 `infra_job` 得知（`YUDAO_JOB_RECONCILE_INTERVAL`，默认 1 秒）；手动触发与同步走 Workerman Channel 控制消息，请求频道 `yudao:job:control`，每个请求一个回执频道 `yudao:job:ack:<requestId>`，数据是 JSON，FPM 先订阅回执频道再发布，最多等 3 秒，没有成功回执按系统异常（500，受控文案），不伪造成功；调度进程先把手动触发排进队列（同步先按库重建调度）再回执，不等执行结果。500 按结果分三种文案（`JobControlClient`，2026-12-15 按 b8d7b86 复核修订，原先把没有回执一律说成失败、请用户重试）：请求帧没有完整写出（Channel 连不上、写入失败）为「命令没有发出」，调度进程收不到，可以重试；已经发出而期限内没有回执、或等回执时连接断开为「结果未知」——调度进程没在运行时命令没有订阅者、不会执行，调度进程卡住或回执丢失时命令之后仍会执行，FPM 分不清这两种，命令又不持久化、不去重，所以「执行一次」的文案请用户先看调度日志、确认没有执行再重试，「同步」的文案只说明它会按数据库重建各任务的调度（2026-12-15 按 0ec4ca4 复核修订，原先写「重复同步没有副作用」未经证实：`JobReconciler::sync` 以当时的时刻重算每个任务的下一次触发、替换原有的调度槽，到期的槽还没被时钟处理时重算可能跨过这一次触发，再同步同样如此）；调度进程回执拒绝（正在停止）为没有生效。没有建新表。以下是当初的候选与约束，集群模式时再看：候选是持久化的触发记录（调度进程读取并回写状态），或 Channel 控制消息。持久触发记录的存储形式、表结构和依赖都没有定；若最终需要新表，建表方案先单独请用户确认，确认后脚本放进仓库根 `sql/family/mysql/`、`sql/family/postgresql/`，由部署方显式安装，与 Go 第 9 节的 `family_job_lease` 同样处理：从 Java 复制的 SQL 保持原样，应用不自建表。Channel 本身只把消息交给发送缓冲、没有送达确认（第 1、7 节），用它就要加应用层回执（调度进程收到后回一条确认，FPM 或运维能查到已送达、超时或失败）。业务事件推送仍按第 7 节尽力交付，不加回执。推送样板只验证了 FPM 到网关的业务事件，不覆盖这条链路。
- Workerman 网关持有本机的长连接会话，承载 `/infra/ws`，以及 Java starter 的裸路径 `/infra/sse/connect` 和 `/infra/sse/close`（关闭要找到本地会话，所以同样交给网关），经 Channel 接收 FPM 和执行进程发来的业务事件。网关是一个 Worker 进程，WS、SSE 共用（2026-12-06 试做时定，`app/command/GatewayCommand.php`；本机会话都在这个进程里，所以不能开多个 Worker 进程）。管理端的 `/admin-api/infra/sse/get-config`、`/admin-api/infra/sse/send-demo` 仍在 FPM，发送经 Channel 交给网关。
- Nginx 或等价代理提供同源入口，按 Java 契约的路径分流：`/infra/ws`、`/infra/sse/connect`、`/infra/sse/close` 转给网关，其余（含 `/admin-api/infra/sse/*`）转给 PHP-FPM。推送样板只走过 connect，close 由后续样板覆盖。

```text
php/
├── composer.json
├── public/index.php        # ThinkPHP HTTP 入口
├── think                   # 调度与网关命令入口
├── config/
├── route/                  # 显式路由，登记权限码与免登录标记
├── app/
│   ├── framework/          # 跨业务能力
│   ├── system/
│   │   ├── permission/role/    # Controller、Service、Repository、Dto
│   │   └── ErrorCode.php       # 数值和文案与 Java ErrorCodeConstants 一致
│   ├── infra/
│   │   └── api/            # 供 system 调用：参数配置、WebSocket 与 SSE 发送
│   └── command/            # 调度命令与 Workerman 网关命令
└── tests/
    ├── Unit/               # PHPUnit 套件 unit，不连库
    └── Integration/        # PHPUnit 套件 integration，真库，单独运行
```

| 目录 | 允许引用的本仓库目录 |
| --- | --- |
| `app/command`、`route` | system、infra、framework |
| `app/system` | framework，以及 `app/infra/api` |
| `app/infra` | framework |
| `app/framework` | 无 |

- framework 计划中的目录有 web、security、tenant、datascope、db、redis、captcha、ip、operatelog、push、job，用到时再建。业务表、业务 DTO 和业务流程留在 system 或 infra。
- framework 需要业务能力时（令牌校验、权限判定、租户校验、字典、操作日志和 API 日志的写入），在 framework 定义接口，由 system 或 infra 实现，在容器绑定里注入。
- PHP 不拦反向引用，方向靠依赖方向检查守（候选 Deptrac 或 PHPStan 规则），建仓时选定并纳入验收命令（第 11 节）。
- 不建 `database/migrations`，不预先建空文件或空层。方法名沿用 Java 方法名（camelCase），方便对照。

## 4. 路由、校验与线格式

- Controller 只做三件事：取参、调用 Service、包装响应。`think\Request`、`think\Response` 只出现在 Controller 和 `framework/web`。
- 统一 JSON 接口按根规范第 4 节返回 HTTP 200 加 `code` / `msg`，参数校验失败、未登录、无权限、业务异常和兜底异常由统一的异常处理转换。拒绝按发生的层次处理，不按成功响应的形式整类排除：认证、权限这一层先拒绝的，下载、导出和 SSE 也照样返回这套 JSON，例如 Java 里未登录的 `/infra/sse/connect` 初始请求被安全管线拦下，返回 HTTP 200 加 `code` 401；PHP 的 SSE 连接在网关里，网关的鉴权拒绝也要写出同样的响应。进入处理函数之后的分支按 Java 该处理函数的实际状态码和内容类型返回：Java `SseController#connect` 里用户上下文不完整是 HTTP 401、`clientId` 不合法是 HTTP 400、首帧发送或注册失败是 HTTP 503，都是空响应体（固定 Java `SseController#connect`）；下载读取失败、路由边界的错误同样照 Java 实际行为。`/infra/ws` 在 Java 的安全管线里放行，未登录由握手拦截器拒绝，各分支按 Java 握手的实际响应逐一对照，不从 SSE 的结果推导。
- 校验用 ThinkValidate，文案取自 Java VO 的注解。失败时 `msg` 是「请求参数不正确:」加首个字段的文案，多个字段同时违规时按规则声明顺序取第一个（同 Go 第 4 节）；Java 不保证这个顺序，记在第 13 节，共用 E2E 只断言单字段失败（根规范第 6 节）。
- 查询参数从原始 `QUERY_STRING` 自己解析，不用 `$_GET` 及以它为来源的框架取参：PHP 会把参数名里的点号和空格改成下划线（`a.b` 变成 `a_b`），Vue3 qs `allowDots` 发出的点号写法就丢了。解析器支持点号写法和 `ids[0]=1` 形式的数组，并设定参数个数、数组下标与嵌套深度的上限。
- `multipart/form-data` 由框架自己解析（`framework/web/MultipartForm`、`MultipartReader`、`MultipartDisposition`，规则同 Go 第 4 节）：`php/docker/php.ini` 设 `enable_post_data_reading = Off`，PHP 不再自行解析、`php://input` 保留原文（必须放在 php.ini 或 FPM 池配置：`.user.ini` 在 SAPI 读取请求体之后才生效，实测设了也来不及；E2E 把仓库里的 php.ini 只读挂载覆盖镜像里的同一份）；没有关闭或 PHP 已经解析过（`$_POST`、`$_FILES` 有内容）时 multipart 请求按系统异常拒绝，不把空正文当合法请求。Content-Type 以 `multipart/form-data` 开头（不区分大小写）就对任何方法解析，boundary 按 Go `mime.ParseMediaType` 严格取（带 `*` 的 RFC 2231 参数名不认，Go 会解码取用）；上限整包 32 MiB（声明的 Content-Length 超过时不读正文）、每部件 16 MiB、表单部件 50、部件头 512 字节、文本字段合计 2 MiB，超限 400「上传文件过大，请调整后重试」，其它格式错误按系统异常，错误只用固定分类、不带请求原文。部件判定（Tomcat `getFieldName`、`getFileName`）、Spring `ContentDisposition#parse` 的整体校验与取文件名都照 Go 的实跑用例（`tests/Unit/framework/web/Multipart*Test.php`，含 54 条 Spring 文件名探针）；字符集只支持 UTF-8、ISO-8859-1、US-ASCII（GBK 等保留原值）。解析失败在 401 与租户守卫之后、404、405 与切换租户校验之前报错（`WebSecurity::checkMultipart`，DispatcherServlet#checkMultipart），失败时没有请求体参数。部件内容留在内存里，不落临时文件。
- 标量转换按字段目标类型，以固定 Java DTO 的实际字段和 Jackson 2.21.4 的默认行为对照，不按类型大类统一推断。已核对的空串情形：`String` 字段保持空串；`Long` 字段视为 null（`UserSaveReqVO.deptId`）；`Set<Long>` 字段报「请求参数类型错误」，不转 null（`UserSaveReqVO.postIds`）；`byte[]`、`char[]` 得到空数组；`Object` 保留空串，所以 `NotifyTemplateSendReqVO.templateParams`、`FileConfigSaveReqVO.config`（`Map<String, Object>`）里的 `""` 值原样保留。其它类型按实际字段和反序列化器逐个对照。数字和布尔与字符串互转按 Jackson 默认：字符串字段收到数字或布尔转成字符串，数值、布尔字段收到对应的字符串转成该类型。实现可以像 Rust `framework::web` 的 `parse_json_body` 那样先按目标类型解析、出错再修正，但不照搬它对可空集合的放宽（Rust「与 Java 的差异」）。
- 以上各项在第一条纵切用真实请求验证。
- 线格式放在统一的响应函数里，各 Controller 不各写一套：
  - 整数是 64 位，按根规范第 4 节的边界输出数字或字符串。
  - PDO 可能把数字列读成字符串（取决于预处理模拟和驱动设置），在数据层或响应函数里统一转成数字，不在各处零散 `intval`。
  - 空数组 `json_encode` 出来是 `[]`，Java 的空对象是 `{}`：列表和映射分清，映射为空时显式输出对象。
  - 空值照常输出 `null`。时间输出毫秒时间戳并使用显式配置的时区。`json_encode` 带 `JSON_THROW_ON_ERROR`，中文不转义。
- 每条路由登记 Java 的权限码，字符串与 `@PreAuthorize` 一致，由中间件判定：菜单查不到就拒绝，`super_admin` 放行，免登录的接口显式标出。
- 接口文档用 swagger-php，第一条纵切通过后接入，只比路径、方法、参数位置和鉴权。

## 5. Service、错误与常驻进程

- Service 和 Repository 默认是具体类。接口只用在两种情况：framework 反向调用业务（第 3 节），或者确实有多个实现，例如文件存储、推送发送器、验证码存储。
- 业务错误抛 framework 定义的业务异常，带 Java 的错误码和文案，由统一的异常处理转成响应。Service 不构造 HTTP 响应。
- 写操作先校验后落库，校验拆成 `validate` 开头的方法。
- Java 没有的缓存不加。缓存名、键格式和失效时机照 Java。
- 常驻进程（调度、网关）里：
  - 租户、登录用户、请求编号不放进静态属性、全局变量或单例，上一个任务或消息的值会留给下一个。每次处理显式传入。
  - 数据库和 Redis 连接要处理断线重连，长时间空闲后先检测再用。
- FPM 请求里同样不用静态变量传租户和用户，保证同一份 Service 代码在两种进程里行为一致。

## 6. Repository、ThinkORM、租户与数据范围

- ThinkORM 只当查询构造器用：读用查询构造器拼条件，写用显式的插入、更新并列出要写的列。不用模型的全局查询范围，不用 `SoftDelete`（它按时间列工作，芋道的 `deleted` 是 0 / 1 标志），不用模型事件改写查询。
- Repository 方法通过参数接收连接对象，在普通请求和事务里都能运行，自己不开启也不提交事务。
- 第一条纵切先实测：MySQL 的 PDO 位字段（`bit(1)`）读写、零值更新、时间列与时区。PostgreSQL 验收时实测显式读取 `<表名>_seq`、写入主键和事务回滚（2026-12-15 已实测，第 13 节「PostgreSQL 主业务库」）。主键生成和逻辑删除（查询显式加 `deleted = 0`，删除显式写 `deleted = 1`）都经 `framework/db` 的统一入口，各 Repository 不自己处理。
- `create_time`、`update_time`、`creator`、`updater` 由应用写入。
- 租户按根规范第 5 节和 Go 第 6 节：Repository 方法必须有租户作用域参数，从 `framework/tenant` 的入口取已经加好条件的查询。不用全局 Scope，它覆盖不到联表里的其它表和原生 SQL。
- 每个业务模块一份忽略租户的表清单，对应 Java 的 `@TenantIgnore` 实体，逐项写依据。临时忽略租户显式构造并写明原因。
- 数据范围只在 `system_users`、`system_dept` 两个 Repository 里显式拼条件，规则同 Go 第 6 节，不用全局 Scope 改写。缺少登录用户上下文时拒绝请求，关闭数据范围用显式参数并写明原因。
- 业务 SQL 留在所属功能的 Repository 里。`framework/db` 只放与业务表无关的方言辅助。

## 7. 事务与提交后的副作用

- 语义同 Go 第 7 节：最外层 Service 在一个连接上开启事务，把同一个连接作为参数传给内层 Service 和 Repository，任一步失败整体回滚。Java 方法指定了隔离级别时沿用。
- 不用 ORM 的提交后回调（afterCommit 一类）派发副作用。
- 确认提交成功后，最外层 Service 直接清理相关缓存，再派发成功的操作日志和本次写入产生的推送。回滚或提交结果不确定时不派发。不建提交后队列和 outbox。
- 推送经 Channel 发给网关，只由最外层 Service 在提交成功后发出，内层 Service 不发布。
- 内层 Service 不自己开启事务：ThinkORM 在已有事务里再开启会变成保存点（SAVEPOINT），家族首版不用保存点。推送样板的保存点用例只证明外层回滚时不派发，不代表采用嵌套事务。
- Channel 不可用时提交已经生效，发布失败只记录日志，接口照常返回，不建 outbox，属于尽力交付；这条故障路径还没有实测。发布成功只说明消息交给了内核发送缓冲，没有送达确认。
- 客户端断开分两条分支验收：
  - 断开后处理照常跑完，或断开前事务已经提交：按正常提交验收，写入保留，提交后照常派发推送和成功的操作日志。
  - FPM 在提交之前真的中止了脚本并回滚：验收没有残留写入，没有派发推送和成功的操作日志。本规范不承诺 FPM 会自动回滚，以实测为准。
  - 已实测（2026-12-15，短信签发，验收提交 4dff38d、e039b24）：样板用的验证码模板所在渠道是关闭的（IGNORE）。经 nginx 转发时，签发的 INSERT 等锁期间客户端断开，FPM 脚本没有中止，放行后正式代码照常提交验证码、照常走发送流程并写一条 IGNORE 发送日志（`send_status` 30），属于第一条分支；签发已提交、查模板等锁期间断开，放行后同样只写一条 IGNORE 发送日志。两种情形都不写 API 错误日志，都没有对外投递短信，启用渠道后的投递不在这项实测里（E2E `e2e/php/test_php_sms_disconnect.py`；共用用例 `test_disconnect_before_commit_sends_nothing` 按 Go 的请求取消断言回滚、`test_disconnect_after_commit_still_sends_once` 断言 Go 请求取消时的错误日志，都排除）。其它接口没有逐个实测，按同一运行模型看待。
  - 固定 Java 9be291b8 只实测了这同一个短信端点（真实 Tomcat、关闭渠道、提交前与提交后两种断开）：最终都是验证码 1 条、IGNORE 发送日志 1 条、API 错误日志 0 条，与 PHP 的最终计数相同。其它接口在客户端断开时的 Java 行为没有实测，不据此声称一致。
- 权限撤销和令牌失效以数据库为准，查询失败时拒绝授权。日志和在线推送尽力交付，进程崩溃时可能丢失。

## 8. 认证、缓存与验证码

- 令牌是 32 位小写十六进制：用 `random_bytes` 按 v4 规则生成后去掉连字符，或引入 ramsey/uuid，建仓时二选一。表、Redis 键和租户语义按 Rust 第 9 节：按令牌值识别是全局的，刷新、登出只在令牌所属租户内进行，签发与撤销按同一顺序加行锁。不用 JWT 或 Sanctum，中间件直接查令牌。
- 密码用 `password_hash` / `password_verify`，强度与 Java 一致。它默认生成 `$2y$` 前缀，Java 写入的是 `$2a$`：两个方向的互认先实测，再定写入时用哪个前缀。mock 登录只在开发配置里开启。
- Redis 用 phpredis。键名、TTL 和租户后缀照 Java。一次性消费用 `GETDEL`。
- 验证码按家族做法：
  - 支持 `blockPuzzle`、`clickWord`、`pictureWord` 三种模式，默认 `blockPuzzle`，一次部署配置一种。键格式与 Java 一致。
  - 服务端逻辑在 `framework/captcha` 自实现：挑战生成、距离或坐标判定、过期、一二级票据的原子消费和登录时的二次校验。Java 基线与 AJ-Captcha 示例（官方 PHP 示例与 Go 示例，PHP 示例的内容还没有读）只用来对照接口、图片格式和前端行为，`pictureWord` 按 Java 的 `PictureWordCaptchaServiceImpl`。不用 ThinkCaptcha、gregwar/captcha 一类的字符验证码，也不直接依赖 fastknife/ajcaptcha。
  - 第三方依赖只用于通用的图像合成和字体渲染，用 GD 扩展。字体随包内嵌并附许可。
  - 验收覆盖三种模式的获取、校验、登录二次校验，以及失败、过期和重复提交，连接真实 Redis，并与 Vue3 的三种组件联调。

## 9. 调度、推送、文件与日志

- **调度**：任务生命周期、本地模式、执行约束（含手动触发）与集群模式按 Go 第 9 节「调度」「两种模式共用的执行约束」「集群模式」三条。PHP 在独立的 Workerman 调度进程里实现时钟循环、认领和续租，处理器在单独的执行进程里，控制链路见第 3 节，这几项都要用调度样板验证，推送样板不能代替。可借鉴 CRMEB、Niushop 的 workerman/crontab 进程管理。
  - Cron 解析（2026-12-15，按用户指示：保留 Workerman 时钟、独立执行进程与数据库认领方案，解析器照 Go 移植）：两个 PHP 候选（workerman/crontab 1.0.7、dragonmantank/cron-expression 3.6.1）对固定 Java 语料原样拒绝 Java 接受的全部 4265 条（独立差分 `test/php/42299bf-Quartz语料与调度候选独立差分.md`），不采用。照 Go 版移植 Quartz 2.5.2 `CronExpression`，放在 `app/framework/job/quartz/`（Apache-2.0：同目录 `LICENSE` 为许可全文，`NOTICE` 写明 Terracotta、IBM 两项原版权、原作者、改写声明与分发要求；`CronExpression.php` 文件头带原版权、许可与改写声明）。行为与 Go 第 9 节一致：名称后多余字符被忽略、99/98 标记、`Integer.parseInt` 认 Unicode 数字、`toUpperCase(Locale.US)` 的特殊大小写（`JavaChars.php` 由 `tests/tools/gen-quartz-javachars.py` 从 Go 的 `javachars_gen.go` 生成）、int 运算按 32 位回绕、`MAX_YEAR` 为当年加 100（进程内首次解析时取）、64 KiB 长度上限、整个表达式展开合计 2^20 次上限、年份大于 2999 记为哨兵；`JavaCalendar` 模拟宽松 `GregorianCalendar` 与 ZoneInfo 的墙上时间换算，时区切换取自 PHP 自带时区库，毫秒换算超出 long 时按补码回绕。非法表达式抛 `InvalidCronException`（「CRON 表达式不正确」，Quartz 原因在 `getReason()`），计算时 Java 的运行时异常抛 `CronComputeException`，没有下一次触发返回 null（END）；`nextTimes` 对应 `CronUtils#getNextTimes`。
  - 解析器验收：`tests/Unit/framework/job/CronExpressionTest.php` 读 `tests/fixtures/framework/job/quartz_probe.tsv.gz`（复制自 Go testdata，SHA-256 `f805da25…efbf` 在测试里校验，Quartz 2.5.2、JDK 17.0.17 实跑 9740 条，11 个时区、259 个起点，含 DST），有效性与连续 5 次触发（或 END、异常）9605 条逐条一致；跳过 Africa/Casablanca 135 条（同 Go 的条件：PHP 时区库 2026.6 在 2026-11 为 +00、JDK 为 +01，照跑时 47 条一致、88 条整 1 小时偏差，均为时区库差异）；`year_bound_probe.tsv` 210 条逐条一致，另有展开预算、长度上限与怪癖用例。未覆盖：调度进程、数据库认领、启停与重试、错过触发、Workerman 时钟（解析器之外的部分，另行实现与验收；任务管理接口见下一条）。
  - 定时任务管理（2026-12-15）：`app/infra/job/` 实现 `/infra/job/*`（create、update、update-status、delete、delete-list、get、page、get_next_times；导出 Excel 未做，路由不登记）与 `/infra/job-log/*`（get、page），校验顺序、错误码 1_001_001_000～006 与权限照 Java `JobServiceImpl`、`JobController`。FPM 只写 `infra_job`、不调用调度：create 直接以开启状态写入（Java 先 INIT、加入 Quartz 后改 NORMAL，结果相同），update-status、delete 只改库，由调度进程按库对齐。`trigger`（先校验任务存在）与 `sync` 经第 3 节的控制通道交给调度进程，收到回执才返回 true（2026-12-15 起；此前返回 501），没有成功回执时的三种文案见第 3 节。
  - 调度进程与执行进程（2026-12-15，本地模式；集群模式与 `family_job_lease` 未实现，范围不变）：
    - 调度进程 `php think yudao:job`（`JobCommand`、`JobSchedulerRuntime`）：单个 Workerman 进程，每 0.1 秒 tick，只做时钟、对账与派发，不跑业务事务。决策都在 `framework/job/JobScheduler`（不读时钟、不起进程，单测覆盖）：同一处理器（Java 的 JobKey，`@DisallowConcurrentExecution`）同一时刻只有一个执行，Cron 到点时该处理器仍在执行（含重试）则跳过本次触发并记日志（「定时任务的处理器仍在执行，跳过本次触发」），手动触发排队、处理器空闲后按先后开始；下一次从 max(当前, 本次计划时刻) 起算，错过的触发不补跑；Cron 耗尽或计算出错时移出调度；删除取消排队中的手动触发，暂停不取消。
    - 对账（`JobReconciler`）：启动时按「从现在起」调度已登记处理器的开启任务；之后按行签名只处理变化的行；新增或变化行的首次触发照 Quartz 的 ScheduleFirst（`FirstFire`）：`update_time` 距今 0～10 秒时取 `nextValidTimeAfter(update_time − 1 秒)`，已过则立即触发一次，否则取现在之后的下一个时刻。处理器未登记的开启任务（只能经直接写库出现，创建时会报 1_001_001_006）对账不调度，只有 `sync` 会按 Java 全量重建（含未登记的，触发时写失败日志）。
    - 执行进程 `php think yudao:job-run`（`JobRunCommand`、`JobExecutor`，照 Java `JobHandlerInvoker`）：每次尝试先写一条运行中的执行日志（`execute_index` 等于尝试序号）再运行处理器、最后写结果；写日志失败时不运行处理器；失败结果是根因的「短类名: 消息」（`RootCauseMessage`，照 Hutool `ExceptionUtil.getMessage` 的 `{}: {}`，消息为空时是「短类名: 」，带冒号与空格），未登记处理器为 `NoSuchBeanDefinitionException: No bean named 'x' available`；Cron 触发按 `retry_count`、`retry_interval`（毫秒）重试，手动触发不重试、不推进 Cron 水位。
    - 停止：调度进程收到 SIGTERM、SIGINT、SIGQUIT 后不再触发、不再开始执行，排队的手动触发丢弃；对执行进程先发 SIGUSR1（不再开始新的尝试、重试等待结束），等 10 秒再 SIGTERM（处理器运行中抛 `JobTerminatedException`，结果记为失败），再等 3 秒 SIGKILL（`JobProcessSupervisor`），被 SIGKILL 的执行进程不再写结果，它那次的执行日志停在运行中。SIGQUIT 是 Workerman 的优雅停止，也是 PHP 镜像默认的 StopSignal（`docker stop` 发它）：Workerman 要等工作进程的连接数归零才退出，Channel 客户端断开后自动重连、不会归零，87950dd 时容器写完「已停止」后仍挂到超时被 SIGKILL（退出码 137，复核实测）；2026-12-15 起停止流程结束后工作进程直接退出（`JobCommand`），与 SIGTERM 相同。部署时容器的停止宽限要覆盖这套逐级停止的最长等待（执行进程 10 秒加 3 秒，再加主进程转发信号的 1 秒），E2E 用 `--stop-timeout 30`；宽限更短时容器管理器会在停止流程结束前 SIGKILL。前台运行时 Workerman 主进程收到信号后延后 1 秒才转给工作进程，这 1 秒里到点的执行照常开始、随后按上面的流程结束。执行描述写入子进程标准输入时短写同样按拉起失败。
    - 测试：单测 `JobSchedulerTest`、`FirstFireTest`、`JobReconcilerTest`、`JobExecutorTest`、`JobMessagesTest`、`JobControlClientTest`（本机假 Channel 进程 `tests/fixtures/framework/job/fake_channel.php`）；集成 `JobExecutionTest`；E2E `e2e/php/test_php_job_schedule.py` 经真实调度进程容器、Channel 与 FPM：创建后自动执行、暂停、恢复、删除，`0/3 * * * * ?` 的间隔，一次性表达式只执行一次，手动触发（含暂停的任务）一条日志、`execute_index` 为 1，同处理器被行锁挡住时 Cron 触发跳过（调度进程日志）、别的处理器照常、同处理器的手动触发排队并在放行后执行一次，调度进程停止时 `trigger`、`sync` 返回 500「结果未知」且不写日志（没有订阅者）、调度进程冻结（`docker pause`，进程与连接都在）时同样 500「结果未知」而解冻后这条手动触发照常执行一次，重启后重新调度且不补跑；镜像默认的停止信号（SIGQUIT）与显式 SIGTERM 下容器都以 0 退出、停止后不再执行（停止辅助函数对每次停止断言退出码 0、25 秒内）；直接写库开启的未登记处理器任务对账不调度，`sync` 后按 Java 调度、写 `NoSuchBeanDefinitionException` 失败日志。`JobControlClientTest` 覆盖没有发出、发出后没有回执、发出后连接断开与拒绝四种结果。未覆盖：Cron 重试的端到端（没有可确定失败的已登记处理器，由集成与单测覆盖）、执行进程 10 秒不退出时升级到 SIGTERM、SIGKILL（E2E 的执行都很快结束）、回执真正丢失（Channel 服务端丢消息）的情形（冻结只是迟到）、集群模式。PostgreSQL 一轮（2026-12-15）上述 E2E 同样通过。
    - 复核对应（`review/php/` 87950dd、b8d7b86 与 0ec4ca4 的三家意见）：常规停止 SIGQUIT 退出 137、停止辅助函数不断言退出码、控制命令没有回执时说成失败、阻塞写按整数秒取整超出剩余预算、执行描述短写、根因消息为空时的冒号，由 0ec4ca4 处理；「同步」文案改为「会按数据库重建各任务的调度」、`kill` 后的等待改为 30 秒限时轮询（不再无限 `docker wait`）、第 3 节返回时机与停止宽限的文档，在 0ec4ca4 复核的跟进提交处理。仍未覆盖、只在本节记录的：回执真正丢失时的重复提交、被 SIGKILL 的执行日志停在运行中。
  - 处理器登记：`framework/job/JobHandlerRegistry` 按 Java Bean 名登记，在 `app/provider.php` 构造（集成测试在 `IntegrationTestCase` 同样绑定），目前只有 `jobLogCleanJob`、`accessLogCleanJob`、`errorLogCleanJob`，未登记的名字报 1_001_001_006；system 的 `tokenCleanJob`、`demoJob` 没有实现。清理处理器用 `Db::cleanBefore`：保留 14 天、每批 100 条、最多 Short.MAX_VALUE 批，截止值是墙上时间的日历减法，物理删除、不带租户条件（同 Java 的 `@TenantIgnore`）。
  - 处理器名并发：Java 靠 Quartz 的 JobKey 挡住后到的同名创建，PHP 没有 Quartz，用命名锁（`JobRepository::lockHandlerName`，经 `framework/db/NamedLock`：MySQL `GET_LOCK`，锁名取「库名:处理器名」的 SHA-1；PostgreSQL 会话级 advisory 锁，2026-12-15 起；最多等 10 秒）串行「查重、写库、提交」，修改也走同一把锁。释放照社交身份锁的约定（2026-12-15，复核 bde294d）：`RELEASE_LOCK` 不是 1（0 为别的连接持有、NULL 为本连接已不持有）或释放查询出错都算释放失败；创建、修改已提交之后只是释放失败时照常返回、记一条 warning（锁随连接关闭释放，FPM 每个请求新建连接、不断线重连），不把已保存的任务报成失败；写入本身失败时只抛原异常。集成测试 `JobServiceTest::testUnlockFailureAfterCommitKeepsResult`（经正常的 createJob、updateJob，触发器在写入里先放掉锁，之后的释放返回 NULL：返回值照常、行已提交、锁不在、连接不在事务里，同一连接随后的创建释放成功、不记警告）与 `testUnlockFailureAfterConnectionKilled`（提交后连接被 KILL；callback 失败且连接断开时抛原异常）。执行日志分页的 `beginTime`、`endTime` 经 `Params::propTime` 绑定（同 Go）。
  - 测试：单测 `JobHandlerRegistryTest`、`ParamsDateTimeTest::testPropTime`；集成 `JobServiceTest`（含 8 路并发创建只有 1 个成功）、`JobLogServiceTest`（三个清理处理器的截止值与删除）；E2E 共用 `e2e/go/test_infra_job.py`（依赖 `tokenCleanJob`、`demoJob`，或对未登记处理器直接写库再期望按 Cron 触发的用例排除，原因见 `run_tests.py`；后者由 `test_php_job_schedule` 换用已登记的处理器断言）与 `e2e/php/test_php_job.py`。未覆盖：`tokenCleanJob`、`demoJob`、Excel 导出（PostgreSQL 上集成与 E2E 同样通过，请求体的显式编号被序列覆盖，两个显式编号用例跳过），没有与运行中的 Java 服务做 HTTP 对照。
- **推送**：真实 PHP-FPM 请求经 ThinkORM 写库，最外层确认提交成功后，由 Channel 把应用事件发给网关，网关向已连接的 WebSocket 和 SSE 客户端推送。派发时机已由独立样板证明（第 1 节）：事务进行中收不到，提交后两端收到同一事件，回滚和外层回滚都收不到。以下仍是设计，没有样板验证：握手用 `?token=`、按租户过滤、登出或禁用后断开、慢连接用有界缓冲，照 Rust 第 9 节；公告推送按 Java 的 `transport` 参数选择，两套连接分别验收。依赖里不放 MQ 的 SDK。Channel 只覆盖单机，多实例推送不在首版。
- **文件**：`FileClient` 接口，`storage` 取值和带 `@class` 的配置 JSON 照 Java。P0 先做 DB 和 LOCAL，上传设大小上限。外置存储的一致性照 Rust 第 7 节：先写对象再登记，删除幂等；登记失败时保留对象（同 Java，2026-12-15 撤销原定的补偿删除，原因见下）。S3、FTP、SFTP 用 Flysystem 的适配器，预签名地址另用 S3 的 SDK。是否进 P1、何时做，在 P1 开工前按 Rust 当时已验收的范围决定（用户已确认的做法），不是 P0、P1 的开工前提。
  - 已实现（阶段 19，2026-12-14；Rust 已验收 FTP、SFTP、S3，`rust/AGENTS.md` 第 9 节）：`app/infra/file/` 的 `FtpFileClient`（league/flysystem-ftp，ext-ftp）、`SftpFileClient`（league/flysystem-sftp-v3，phpseclib 3）、`S3FileClient`（aws/aws-sdk-php）。每次操作新建连接，构造只解析配置、不访问网络。只有 S3 支持预签名（`/infra/file/presigned-url`，PUT 与 GET 各 24 小时），其它存储器同 Java 抛「不支持的操作」，按系统异常。DB 以外的存储器（LOCAL、FTP、SFTP、S3）登记失败时保留刚写入的对象，照 Java `FileServiceImpl#createFile`（先上传后登记、没有补偿）。2026-12-15 撤销原先的补偿删除：路径 `[目录/]yyyyMMdd/文件名` 同日同名复用，另一个请求可能已覆盖这个对象并即将登记成功，它可能在别的 FPM 进程、别的实例，或是 S3 预签名直传，登记失败时「暂未查到同路径的记录」推不出对象属于失败的请求，无法安全确认归属，就保留可恢复的孤儿对象而不删除。集成测试 `FileServiceTest::testUploadKeepsObjectWhenRecordInsertFails`；`testFailedUploadKeepsObjectOfSameNameUploadAwaitingRecord` 用触发器加命名锁固定顺序：子进程 B 写对象后卡在登记，A 覆盖同一路径后登记失败，B 再登记成功，按 B 的记录仍能下载（内容为最后写入的 A，同 Java 同日同名覆盖）；E2E `test_php_file_storage.RegistrationFailureKeepsObjectTest` 在 MinIO、FTP、SFTP 上以超长域名让登记失败，核对对象保留、可经正常配置下载。S3 下载照 Java 读出整个对象：`S3FileClient::bodyResource` 对 SDK 的普通 Guzzle 流直接取出底层资源（`detach`，可回卷时先回到开头），装饰流才逐块复制到 `php://temp`，读中断、写入失败或部分写为 0、回卷失败都关闭临时流并抛「读取 S3 对象失败：…」，SDK 的流在复制后关闭（单测 `S3BodyResourceTest`，本地受控流）。删除幂等：S3、FTP、SFTP 删除不存在的对象都成功。与 Java 的差异见第 13 节。
- **Excel**：候选是 PhpSpreadsheet 或 OpenSpout，没有选，何时做的决定方式同上。导入时任何一张工作表损坏都整体失败，解压有大小上限。
  - 选型取证（2026-12-15，不进主工程依赖与默认检查）：`php/excel-compat/`。两个库的 composer.json 都要求 ext-zip，当前镜像 `yudao-family-php:8.4-ftp` 没有（PhpSpreadsheet 5.13.0 的 `composer require` 因缺 ext-zip 失败），选定后要改 `php/docker/php.Dockerfile`；取证用临时镜像 `yudao-family-php:8.4-ftp-zip-probe`（`probe.Dockerfile`，主镜像加 zip）。`bash php/excel-compat/run.sh` 先核对固定 Java 用户导入样例的 SHA-256，再用 `composer.lock` 固定的 PhpSpreadsheet 5.13.0、OpenSpout v5.16.0 读取 `user-template.xlsx`、`user-optional-empty.xlsx`，与样例目录预期 JSON 的 `javaImportRows` 按字段、行序、类型比较：两库四组都一致。读取规则（按表头文字取列、trim、跳过空行、部门编号转整数、字典标签取值、空为 null）在 `read.php` 里自写，库只负责取单元格。部门编号按单元格类型分开（2026-12-15，复核 c5f5716：原先先转文本再转整数，两库读出的精确值在数值单元格上与 Java 不同）：数值单元格照 Java 按十进制 15 位有效数字、HALF_UP 舍入后取整，文本单元格精确转换；`fixtures/` 是复核的 16、17 位数值与同值文本工作簿（SHA-256 写在 run.sh）和固定 Java 9be291b8 的读取结果，两库各四组一致（9123456789012345 数值 → 9123456789012350、文本原样；31234567890123446 数值 → 31234567890123400、文本原样）。原始单元格（2026-12-15，复核 f2e00d9：两库交出的数值已是 PHP int/float、公式单元格交出公式文本，独立验收里科学计数法与末尾 `.0` 的 16 位数两库都得 9123456789012340、17 位科学计数法 PhpSpreadsheet 得 31234567890123500，有数值缓存与没有缓存的公式都报「部门编号不是整数」）：`read.php` 另从工作表 XML 读原始单元格（类型 `t`、`<v>` 原文、有无 `<f>`），按坐标与库的行列对应（OpenSpout 开 `SHOULD_PRESERVE_EMPTY_ROWS`），部门编号只看原始单元格、不经 PHP 浮点：文本（共享、内联字符串与公式的文本缓存）trim 后照 `new BigDecimal(text).longValue()`（`+`、前导零、全角等 Unicode 数字、小数向零截断、指数写法都接受）；数值（含公式的数值缓存）照 `round(new MathContext(15, HALF_UP))` 后 `longValue()`；布尔为 1、0；公式单元格一律用缓存，没有缓存为空（null），不用公式文本。超出 long 时照 Java `longValue()` 取低 64 位（回绕，十进制串按两段 32 位做模 2^64，不经浮点），修订前 PHP 整份报错。依据是固定 Java 9be291b8 `ExcelUtils.read` 对同一批工作簿的读回（`fixtures/f2e00d9/`：独立验收的 17 份工作簿与 `java.json`，SHA-256 写在 run.sh），两库各 23 份（原有 6 份加这 17 份）全部字段与行序一致，含 c22（`9223372036854775808` → -9223372036854775808、`1e19` → -8446744073709551616）、c23/c24（数值 `9223372036854775807` 舍入成 9223372036854780000 后回绕为 -9223372036854771616）、row-06～09（科学计数法、`.0`）与 row-11、nocache（公式缓存 9123456789012350、无缓存 null）。对导入的影响（读回两侧实测，导入只按源码）：Java 读出回绕后的部门编号，`importUserList` 逐行 `validateUserForCreateOrUpdate` → `DeptServiceImpl#validateDeptList`，库里没有这个部门时该行记入 `failureUsernames`「当前部门不存在」、其它行照常导入，回绕后恰好等于存在的部门编号时该行会挂到那个部门；修订前的 PHP 样板在读取阶段整份失败、一行都不导入。PHP 没有用户导入接口，这一层没有实跑。未对照：错误值单元格、文本里非数字（两侧都按读取失败，未比较异常类型）、非部门编号字段的数值单元格与公式缓存的文本写法。生产选库仍待定，库只负责结构与普通文本，这套原始单元格读取是选型取证的一部分，不是生产依赖。未覆盖：模板与导出写入的逐格对照、响应头、`.xls`/CSV 输入、损坏与解压上限、内存。
- **操作日志与 API 日志**：操作日志由 Service 用普通函数生成，最外层在提交成功后入队，不用属性加中间件（控制器层表达不了内层方法的日志）。API 访问日志用中间件，不改写原请求体，敏感字段按 Java `ApiAccessLogFilter#SANITIZE_KEYS` 递归脱敏，应用日志只记路径，不带查询串。应用日志用 Monolog。
  - 已实现（2026-12-07）：`app/framework/apilog/`（请求参数的 HashMap 顺序、Jackson 脱敏与 `Double.toString`、UTF-16 截断、异常列、Java 路由元数据 `JavaApiRoutes.php`），全局中间件 `framework/web/middleware/ApiAccessLog.php`（Cors 之后、Authenticate 之前），系统异常的错误日志由 `ExceptionHandle` 记下、同一中间件写入；写入在 `end` 阶段，FPM 已发出响应。`app/infra/logger/` 实现 `ApiLogWriter` 与五个管理接口。
  - `JavaApiRoutes.php` 由 `php think yudao:apilog-routes <Java 根目录>` 从 Java 控制器生成（同 Go `gen_routes.go`），Java 基线变化时重新生成，不手改。开关 `YUDAO_ACCESS_LOG_ENABLE`（默认 true，错误日志没有开关）。
- **地区与 IP**：数据文件用 Java 同版本的 `area.csv` 和 IPv4 v2 `ip2region.xdb`。官方 PHP binding 能否读 v2 文件没有核对，先用 Java 生成的样本回归，再决定用 binding 还是自己写读取。部门子树每次查库。
  - 已实现地区树（2026-12-15）：`app/framework/ip/`（`AreaUtils` 读同目录的 `area.csv`，与 Java 逐字节相同，来源见 `NOTICE`；进程内缓存只读数据），`app/system/ip/AreaController` 的 `/system/area/tree` 只要求登录。单测 `AreaUtilsTest`。
  - IP 读取（2026-12-15 定，按用户指示优先复用数值 uint32 查询、只补输入解析与异常兼容）：比较了三种做法——现成 composer 绑定（官方未发包；第三方包用 `ip2long`，拒绝 Java 接受的全角数字、`+`、负数、`127.0.0.1...` 等 10 类输入，且自带另一份数据）、薄兼容层、自写读取器（同 Go，等于重写二进制索引）——采用薄兼容层：`XdbSearcher.php` 移植自 ip2region 官方 PHP 绑定（公开提交 `fd0a6e09f4b0d38de77c19226392c33b2a69077a`，原文件 SHA-256 与许可文件均按公开地址独立核对，见 `NOTICE`；原记的 d0c41b6 在公开仓库无法解析，2026-12-15 更正；Apache-2.0，许可全文 `LICENSE.ip2region`，改动写在文件头：去掉 PHP 8.4 弃用的 `${}` 插值、打开失败时的异常码），只保留按整数查询（向量索引加段索引二分）；`IPUtils` 按 Java `String#trim`、ip2region 2.7.0 `Searcher#checkIP`（丢弃末尾空段、要求 4 段、大于 255 报错、负数取低 32 位）与 JDK 17 `Integer#parseInt`（含 Unicode 数字）把字符串转成整数，不合法（含 IPv6、空串）按系统异常（同 Java）。`ip2region.xdb` 原样取自 Java 9be291b8（来源与 SHA-256 见 `NOTICE`，更新数据文件时同步 NOTICE 与单测里的 SHA）；FPM 每次请求按文件模式随机读（Java 启动时整读入内存），结果相同。`/system/area/get-by-ip` 照 Java：查不到地区为「未知」，否则 `AreaUtils::format`（往上最多 4 级、遇到全球或中国停止）。单测 `IPUtilsTest`：Go testdata 的 196 条 Java 结果在文件模式与内存模式逐条一致、20 个边界输入、37 段 Unicode 数字共 370 个与 JDK 17 一致；按现有数据扫描全部 260724 个区段，区域都是 area.csv 里的整数编号，「未知」分支走不到，只保留在代码里。
  - 用户 App 地区树 `/app-api/system/area/tree`（`AppAreaController`，Java `@PermitAll`、不忽略租户）：登记在 `route/app.php` 的 `$app` 表，经 `RouteTable::addAll` 并入 `$admin` 后一起登记（未匹配路由的 404、405 按全部路由判断）。匿名带租户返回与管理端相同的树，不带租户 400「请求的租户标识未传递，请进行排查」，管理员令牌访问 403（同 Java TokenAuthenticationFilter 的用户类型校验）。E2E：共用 `e2e/go/test_system_ip.py` 的 `test_tree`、`test_get_by_ip`，`test_login_only` 排除（按 Go 首版不登记 App 树断言匿名 401），其余由 `e2e/php/test_php_area.py` 断言（20 个边界输入经 HTTP 逐条对照）。未覆盖：没有与运行中的 Java 服务逐条做 HTTP 对照（196 条只在库层对照）；会员令牌访问 App 路由的分支（PHP 尚无会员登录）。
- **代码生成**（P2）：用原生 PHP 模板加输出缓冲，备选 Twig 或 Blade。先迁一套前端模板和 PHP 后端模板，生成物通过检查后再开放。
  - 已实现（阶段 16）：`app/infra/codegen/`。模板是 `templates/{sql,vue3,php}/*.tpl`（扩展名不是 `.php`，代码检查工具不扫），`CodegenEngine` 在静态闭包里 `include` 加输出缓冲渲染，变量只有 `$ctx`（`engine/GenContext`，对应 Java Velocity 上下文的派生值；PHP 后端用的派生值在 `engine/PhpContext`、`engine/PhpColumn`），模板里的警告转成异常。换行约定：只有指令的行顶格写（PHP 吞掉 `?>` 后的换行），以输出标签结尾的行补 `<?= "\n" ?>`，PHP 模板第一行写 `<?= "<?php\n" ?>`。生成的 PHP 先经 `token_get_all(TOKEN_PARSE)` 检查语法，不通过按系统异常。
  - 检查：单测 `CodegenEngineTest` 对 56 组 Java 实跑夹具（`tests/fixtures/infra/codegen/`，同 Go testdata）断言 SQL、Vue、TS 与 Java 逐字节一致（摘要对照）；生成的 PHP 由 `php/bin/dev composer codegen-check`（`tests/tools/codegen-check.php`）把 55 组的 440 个文件写到 `var/codegen-check/gen/`，再跑 PHPStan level 8 与 php-cs-fixer。这一步不在 `composer check` 里，改模板或 `engine/` 后要另跑。E2E `e2e/php/test_php_codegen.py` 断言 PHP 后端文件的路径与开头，其余同共用用例。
- **短信**（阶段 17，`app/system/sms/`）：
  - 管理端照 Java 的 `SmsChannelController`、`SmsTemplateController`、`SmsLogController`（精简列表另有 `simple-list` 别名）；保存与发送的校验顺序、IGNORE/INIT 日志、回调按日志编号或流水号更新、验证码的发送间隔与 IP 额度（Lua 原子占用）、错误次数与认领、同一手机号的签发锁，均照 Go 第 9 节「短信」移植（`SmsSendService`、`SmsCodeService`）。签发锁不同于 Go：2026-12-15 起用命名锁（`NamedLock`：MySQL `GET_LOCK`，锁名取「库名:手机号」的 SHA-1；PostgreSQL 会话级 advisory 锁；不等待，`SmsCodeRepository#tryLockMobile`），不再用 10 秒租期的 Redis 锁——读最新记录到写库若因数据库排队超过租期，后到的签发会读到同一条旧记录再插入（四路复核的共同问题 1，修复前由 `e2e/php/test_php_sms_lease.py` 实跑复现）；命名锁持有到写库结束或连接关闭（FPM 连接不断线重连），拿不到时同样报「短信发送过于频繁」。集成测试 `SmsCodeLockTest`。认证的 `send-sms-code`、`sms-login`、`reset-password` 在 `system/auth`（找回密码的取用户、使用验证码、改密码在一个事务里，提交后写「重置用户密码」操作日志）。
  - 后台发送：模板与渠道都开启时写 INIT 日志后交给 `framework/web/AfterResponse`，在 ThinkPHP 的 `HttpEnd` 事件里执行（`public/index.php` 先 `send()`，FPM 已用 `fastcgi_finish_request` 把响应交给客户端，再 `end()`），先于 API 访问日志的中间件 end；占用的仍是这个 FPM 进程，同一进程在发送结束前不接新请求。任务的异常只记类名；FPM 进程被终止时日志停在 INIT（同 Java 进程退出）。不在 HTTP 请求里（命令行、单测）时由调用方 `runPending`。
  - 渠道客户端（`sms/client/`，阶段 17a）：阿里云、腾讯云、华为云、七牛云、钉钉调试渠道自写签名请求，签名与请求体对照 Java 实测样本逐字节一致（`SmsClientTest`），Hutool JSON 与 JDK 行为按探针（`HutoolProbeTest`、`tests/fixtures/system/sms/hutool_probe.tsv`）；传输是 curl（`CurlSmsHttp`：连接 10 秒、整体 30 秒、不跟随重定向、只允许 http/https、响应上限 8 MiB，错误按阶段的固定文案，不带地址），由本机 `php -S` 实测（`CurlSmsHttpTest`）。没有连过真实渠道。
  - 回调的表单 POST 照 Go `web.FormPostBody` 按参数表重新拼成 `名=值&…`（`JavaLang::urlEncode`）；免登录、忽略租户。
  - 配置：`YUDAO_SMS_CODE_BEGIN`、`YUDAO_SMS_CODE_END`（默认 100000、999999，同 Go 第 13 节）。
- **社交登录**（2026-12-15，`app/system/social/`，平台请求在 `social/provider/`，照 Go `internal/system/social` 移植）：
  - 社交客户端照 `SocialClientController`：按租户；同租户、平台、用户类型唯一；企业微信要 agentId、支付宝小程序要 publicKey；与 Java 一样返回密钥（编辑回显）。小程序订阅消息（`send-subscribe-message`）不在首版。
  - 授权：`/system/auth/social-auth-redirect`（免登录）只用本租户管理员类型、已启用的社交客户端，state 为去掉连字符的 UUID，存 Redis 24 小时并绑定租户、用户类型、平台与客户端编号（`RedisSocialStateStore`，Lua 比较一致才删除）；`social-login`（免登录）消费 state、向平台换码取用户并保存社交用户（按 type + openid 更新或插入，不保存令牌、授权码与 state），已绑定时签发令牌并记 101 登录日志，未绑定报 1_002_000_005，同时写一条 10 分钟的接续记录（`social_auth_continuation:{租户}:{用户类型}:{平台}:{sha256(code\nstate)}`，值为社交用户编号与客户端凭据指纹）。
  - 绑定：账号密码登录带 `socialType`、`socialCode`、`socialState` 时，密码通过后先取同一 code、state 的接续记录（`GETDEL`，凭据指纹不一致时报授权失败），没有时再向平台换码；个人中心 `/system/social-user/bind` 只换码。绑定在一个事务里锁定用户（本租户、未删除、未停用），删除该社交用户已有的绑定与该用户在同一平台的绑定后插入新绑定。`unbind` 照 Java 删本人在该平台的全部绑定；绑定、解绑、绑定列表按登录用户自己的租户。
  - 管理端 `social-user/get`、`page` 不返回令牌、授权码与 state，原始数据去掉凭据字段。
  - 平台请求：授权地址的拼法照 JustAuth（Go testdata 的 `authorize-probe.txt`，单测 `SocialPlatformClientTest`）；换码与取用户实现钉钉新版、企业微信、微信公众号、微信小程序（同 Go），其它平台在换码时报授权失败。传输是 curl（`CurlSocialHttp`：连接 10 秒、整体 30 秒、不跟随重定向、不走代理、响应上限 8 MiB，错误按阶段的固定文案），由本机 `php -S` 实测（`CurlSocialHttpTest`）。JSON 按 fastjson 的取值规则（`SocialJson`，数字保留原文）。没有连过真实平台。
  - 测试开关 `YUDAO_SOCIAL_API_BASE_OVERRIDE`：把平台请求改发到替身（Host 头保留平台域名），只接受 `http://127.0.0.1:端口` 与 `http://host.docker.internal:端口`，设置时启动日志记警告；生产不设。E2E 用本机社交平台替身（`e2e/go/social_fake.py`，只实现钉钉新版的换码与取用户，只绑宿主 127.0.0.1 随机端口）：`run.sh` 先启动它，FPM 容器经 `host.docker.internal:端口` 访问（Docker Desktop 把它转到宿主回环），用例以 `E2E_SOCIAL_FAKE_URL` 读替身的调用记录。其它平台的请求构造与响应解析只有单元测试。
  - 同一身份并发首次保存（2026-12-15，复核 d3cedf1）：Java `SocialUserServiceImpl#authSocialUser` 先按 type + openid 查、再插入，表上 `idx_type_openid` 是普通索引，两个请求首次遇到同一身份时会各插一行。PHP 不改表结构，用命名锁（`NamedLock`，MySQL 锁名 `SHA1(库名:平台:openid)`，PostgreSQL 为同一键的 advisory 锁）串行「查找、更新或插入」（`SocialUserRepository::lockIdentity`，锁名 58 个字符、不含租户、最多等 10 秒，等不到按系统异常；写法同短信的命名锁）：社交登录（自动提交）在锁内完成；绑定在 READ COMMITTED 事务里执行（同第 9 节其它锁内读取的事务规则），锁持有到提交或回滚之后，后到的请求读到前者已提交的行并更新它；释放失败不掩盖原异常。释放检查 `RELEASE_LOCK` 的返回值（不是 1 即失败）；保存已成功、只有释放失败时（2026-12-15，复核 38f3e39）照常返回已提交的结果，记一条 warning（保存已提交，锁随连接关闭释放），不向调用方报失败——此时数据已落库，报失败会让调用方误以为没保存；保存本身失败时只抛原异常，不再尝试解释释放结果。集成测试 `testUnlockFailureAfterCommitKeepsResult`（锁被提前释放返回 NULL、连接被 KILL、KILL 后保存抛异常三种）。不用 `SELECT ... FOR UPDATE`：不同 openid 落在同一间隙时会互相死锁。真库集成测试 `SocialUserSaveLockTest`（触发器加闸门锁与子进程固定顺序：两个并发首次保存返回同一编号、只有一行；持锁事务提交前子进程等待、提交后更新这一行）。未做反向验证（去掉锁确认测试失败）。
  - 钉钉新版第二步（`/v1.0/contact/users/me`）返回错误对象、没有 unionId 时：Java（JustAuth 1.16.7 `AuthDingTalkV2Request#getUserInfo` 不校验）先记 2000 再报「未获取到用户标识」；PHP 日志按平台错误码记（同换令牌失败），返回给调用方的原因仍是「未获取到用户标识」（单测 `SocialPlatformClientTest::testDingTalkUserInfoErrorIsClassifiedAsPlatformError`）。
  - 验证范围：钉钉新版有经 FPM 的真实 HTTP 与本地替身；企业微信、微信公众号、微信小程序只有 provider 单测，另有独立复核里本地替身的 HTTP 证据；没有连过真实平台。
- **邮件**（2026-12-15，`app/system/mail/`，照 Go `internal/system/mail` 移植，不引入依赖）：
  - 管理端照 Java 的 `MailAccountController`、`MailTemplateController`、`MailLogController`（精简列表另有 `simple-list` 别名）；三张表不带租户，账号密码明文存取（同 Java）。删除账号前校验没有模板，批量删除不校验存在；模板保存只校验编码唯一（不校验账号），参数名取标题的（可重复）再接内容里标题没有的。日志的 `toMail` 按 Hutool `StrUtil.isNotBlank`（`Validation::isHutoolBlank`）决定是否加条件，按 `FIND_IN_SET(值, to_mails) > 0` 精确匹配（PostgreSQL 照 Java `DbTypeEnum` 用 `POSITION` 写法，`Db::findInSet`）。
  - 发送照 `MailSendServiceImpl`（`MailSendService`）：模板 → 账号 → 参数 → 收件人。当前管理员的邮箱（按请求租户读取、不套数据权限）排在收件人最前，非法地址按 Hutool `Validator.isEmail`（`HutoolEmail`，5039 条样本对照 Hutool 5.8.48 实跑，同 Go testdata）丢弃，收件、抄送、密送各自去重，没有收件人报 1_002_025_001，这些校验都在写日志之前。模板开启写 INIT 日志后交给 `framework/web/AfterResponse` 在响应之后投递（同短信的后台发送，第 9 节「短信」），关闭只写 IGNORE；后台读不到账号时只记日志、日志停在 INIT。日志的 `template_title` 是模板原标题；邮件标题替换参数后按 Java 的替换链反转义实体；正文替换参数后经 `mail/jsoup/Jsoup::formatHtml`（Go `jsoup.go` 逐段移植的 Jsoup 1.24.1 规则，`<pre>` 改 `<div>`，完整文档输出整页；实体表由 `tests/tools/gen-jsoup-entities.py` 从 Go 标准库生成，来源与 MIT 许可见 `jsoup/NOTICE`）。
  - SMTP（`mail/smtp/`）：命令与应答照 Go `smtp.go`（net/smtp、textproto 的多行应答与期望码）用 PHP 流实现：`sslEnable` 为隐式 TLS；只开 `starttlsEnable` 时服务端声明才升级（升级后重新 EHLO）；服务端声明 `AUTH` 或 `AUTH=LOGIN` 时认证（明文连接同样认证）：LOGIN 优先、其次 PLAIN，只声明 `AUTH=LOGIN` 时认证失败、不投递；PLAIN 收到额外的 334 时回 `*` 取消并 QUIT、不投递。EHLO 失败时改用 HELO（没有扩展）。账号的用户名、主机为 Hutool 空白时回退为发件邮箱、`smtp.` 加邮箱域名。RCPT 依次为收件、抄送、密送，密送不进邮件头；From、To、Cc、Subject 按 Java 实跑的宽度 76 折行（`MailHeaders`）。TLS 1.2 起，校验证书链与主机名，系统信任库（单测用 `SmtpOptions::caFile` 指定自签名证书）。限时（2026-12-15 复核 f4f7f7a 后修订）：步骤照 Go 每条命令前取截止的位置划分——问候、EHLO（含改用 HELO）、STARTTLS（含握手与重新 EHLO）、整个认证、MAIL、每个 RCPT、DATA（含正文与最后的 250）各为一步，按账号 `timeout`（毫秒，0 时 60 秒）限时；整封固定不超过 10 分钟（库里超过 10 分钟的历史 `timeout` 也受此约束）；邮件被接收后 QUIT 取 min(单步, 5 秒)、仍受整封截止约束，超时照常算成功。步骤截止与整封截止都是同一单调时钟（`SmtpClock`，默认 hrtime，可注入）上的绝对时刻，每次读、写与 TLS 握手前按两者中较早的剩余时间重设流时限，多行应答与部分写循环中途同样重算，到时不再发起 I/O。已得到的应答失败（如认证 535）不会被随后的收尾（`*`、QUIT，同样受截止约束）超时改报为整体超时。STARTTLS 的 220 之后还有未处理的明文（本对象缓冲或流的 `unread_bytes`）时按应答无法解析终止，不把它当成加密后的应答。结果写回 SUCCESS 与 Message-ID（`<32 位十六进制@本机名>`，本机名取 `gethostname()`），或 FAILURE 与「SMTP 阶段 + 归一化原因（+ 应答码）」；投递中预期之外的异常写 `SMTP {阶段}失败：内部错误` 或 `邮件发送失败：内部错误`（`MailSendService::deliveryResult`，不带异常原文，应用日志只记类名），同样更新为 FAILURE；结果写回邮件日志失败另记应用日志，注明要写的是成功还是失败结果（此时日志仍为 INIT）。三张邮件表照 Java 的 `@TenantIgnore` 不带租户条件。
  - 测试：单测 `SmtpDeadlineTest` 用受控时钟与进程内按脚本应答的受控流（`ScriptedSmtpServer`、`ScriptedSmtpStream`，不联网、不 sleep）覆盖恰好剩余、到时不再读写、多行应答与部分写在截止处停下、QUIT 三种截止、认证拒绝后越过截止仍报 535、历史超长 `timeout`、内部错误文案与 STARTTLS 残留明文；`SmtpSenderTest` 每个用例另起本机假服务端进程（`tests/fixtures/system/mail/fake_smtp.php`，含 STARTTLS、隐式 TLS、不信任的证书、认证机制选择、PLAIN 额外挑战、各阶段拒绝、应答无法解析、DATA 超时与 QUIT 不应答），`MailRulesTest`（isEmail 对照、收件人列拆分、标题反转义、账号回退），`JsoupTest`（8743 条 Jsoup 1.24.1 实跑样本逐字节一致，同 Go testdata；`JSOUP_EXTRA_CASES` 可接额外语料）。E2E 共用 `e2e/go/test_system_mail.py` 全部 7 个用例，SMTP 接收端在用例进程里只绑宿主 127.0.0.1，`e2e/php/mail_hosts.py` 把账号的 `127.0.0.1` 换成 `host.docker.internal`（FPM 经它连宿主回环；连接被拒的用例同样得到 ECONNREFUSED，已实测）。没有连过真实邮箱服务。

## 10. 测试

- 单测放在 `tests/Unit`，在 PHPUnit 配置里登记为 `unit` 测试套件，不连数据库。校验、数据范围计算、序列化、验证码判定这些纯逻辑在这里测。
- 真库集成测试放在 `tests/Integration`，登记为 `integration` 测试套件，连接专用的 MySQL 和 Redis。只读取显式提供的专用库连接配置，缺少时报错退出，不回退到其它库。只跑 `unit` 时不报告集成测试通过。数据库不用内存替身，不指向开发库或生产库。
- 覆盖要求同 Go 第 10 节：带租户的表至少一个两租户用例；数据范围覆盖五种取值；接口测试断言 HTTP 状态、`code` 和 `msg`，至少包含一个单字段校验失败和一个无权限；事务测试覆盖提交后才派发、回滚时没有成功日志和推送。另测常驻进程连续处理两个不同租户的任务或消息时互不串值。
- PostgreSQL 不另建分组：同一个 `integration` 套件与同一批 HTTP 用例用 `e2e/php/run.sh --db postgresql` 在专用 PostgreSQL 上再跑一遍，方言不同的断言在用例里按库分支，只适用于一种库的用例按跳过记录原因（`skipOnPostgres` 等），汇报两种库分别写计数与跳过。没有实跑记录不声明支持。
- E2E 按根规范第 6 节：共用的 HTTP 黑盒用例、断言和夹具在仓库根 `e2e/`（共用部分尚未抽出；PHP 只读引用 `e2e/go` 的租户、登录、验证码、WebSocket、SSE 用例，排除项在 `e2e/php/run_tests.py` 登记，名称失配时报错），`e2e/php/` 只放 FPM、网关、调度进程和代理的启动、就绪检查，以及 PHP 专属的用例或夹具，有需要时才建。每轮独立起库。服务和代理只监听 `127.0.0.1` 的随机端口，并输出实际地址。引用的 `e2e/go` 夹具不改原文件；需要替换时在 `run_tests.py` 里按名称打补丁、找不到目标时报错，例如 `e2e/php/held_lock.py` 替换套餐并发用例的后台持锁夹具：原夹具发出持锁事务后固定等 1 秒就发被测请求，这里改为后台会话取得 MySQL 用户锁（`GET_LOCK`）后再发，并断言 `Innodb_row_lock_waits` 增加（被测请求确实等过行锁），stderr 打印每次的持锁就绪耗时；e2e/go 的 hold 已改为闸门式 `hold(before, after)`（后台事务停在闸门处、确认被测请求阻塞后再放行）时不替换，其余签名报错。
- 汇报按四层分开写：单测、真库集成、HTTP E2E、Vue3 浏览器，每层写明实际连接的数据库和配置；推送和调度另写明是否经过了真实的 FPM、Channel 和网关进程。

## 11. 验收命令

工具链只在容器里运行，不用本机 PHP：镜像 `yudao-family-php:8.4-ftp` 由 `php/docker/php.Dockerfile` 构建（PHP 8.4 FPM、gd、pdo_mysql、pdo_pgsql、pcntl、ftp、phpredis 6.3；2026-12-14 加 ftp 扩展时改了标签，旧的 `yudao-family-php:8.4` 没有 ftp，`composer` 的平台检查不通过），`php/bin/dev <命令>` 以当前用户在容器里执行，Composer 缓存放在 `php/var/`。`php/docker/php.ini` 改动后，部署要重建镜像；E2E 的 FPM 容器只读挂载仓库里的这一份，不必重建。unit 套件里上传与下载响应头的 Java 探针（`FileUploadProbeTest`，22243 条）约占 50 秒。

```bash
docker --context desktop-linux build -f php/docker/php.Dockerfile -t yudao-family-php:8.4-ftp php/docker
php/bin/dev composer install
php/bin/dev composer check     # 依次：validate --strict、php-cs-fixer check（PER-CS 2.0）、
                               # phpstan（level 8）、deptrac（第 3 节的依赖方向）、phpunit --testsuite unit
php/bin/dev composer codegen-check   # 代码生成的 PHP 生成物：落盘后跑 phpstan（level 8）与 php-cs-fixer（第 9 节）
```

真库集成与 HTTP E2E 用 `e2e/php/run.sh`，每轮新建专用网络、MySQL（`--db postgresql` 时为 PostgreSQL，`postgres:17-alpine`，`--postgres-image` 可改）、Redis（随机库名、账号、密码，不映射端口），nginx 只绑 `127.0.0.1` 的随机端口：

```bash
e2e/php/run.sh --integration   # 先跑 integration 套件，再起三个 FPM、推送网关与 nginx 跑 HTTP 用例
e2e/php/run.sh --integration --skip-http   # 只跑集成套件
e2e/php/run.sh --db postgresql --integration   # 同一批集成与 HTTP 用例，主业务库换成 PostgreSQL（根 sql/postgresql 初始化）
e2e/php/run.sh --db postgresql --raw-import test_php_pg_sequence   # 原样导入、不校准序列，验证启动诊断与部署方的校准步骤
e2e/php/run.sh test_tenant     # 只跑指定模块（e2e/go 或 e2e/php 下）
# 推送两轮：SSE 关闭（默认）与开启；复核间隔调短才跑登出断开的用例。
# SSE 相关用例（test_php_push 的 SSE 部分、test_php_review_fixes.SseBracketParamTest）只在第二轮运行，默认一轮会跳过
e2e/php/run.sh --server-env YUDAO_PUSH_RECHECK_INTERVAL=1s
e2e/php/run.sh --server-env YUDAO_SSE_ENABLE=true --server-env YUDAO_SSE_HEARTBEAT_INTERVAL=1s \
  --server-env YUDAO_PUSH_RECHECK_INTERVAL=1s
# 外置文件存储：另起本轮专用的 MinIO、SFTP、FTP 容器，默认模块之外再跑 test_infra_file_storage、test_php_file_storage
e2e/php/run.sh --file-storage
e2e/php/run.sh --file-storage test_infra_file_storage test_php_file_storage
```

`--file-storage` 的容器都在本轮网络里，服务的配置写容器名地址（`E2E_FILE_*`）；用例进程在宿主机上，经只绑 `127.0.0.1` 的映射端口访问，由 `e2e/php/storage_hosts.py` 把共用用例里的容器名地址改连映射端口、`Host` 头不变（SigV4 签名含 Host）。FTP 被动端口与宿主同号映射。S3 虚拟主机风格：MinIO 以 `MINIO_DOMAIN=容器名` 启动，用例建桶后把 MinIO 以「桶名.容器名」为别名接入另一个本轮网络，三个 FPM 也接入该网络。

定时任务调度进程（2026-12-15）：`run.sh` 起推送网关之后再起一个调度进程容器（`php think yudao:job`，`--env-file` 同 FPM，`--stop-timeout 30`），以日志里出现「控制频道已订阅」为就绪，停止信号沿用镜像默认（SIGQUIT，用例另测 SIGTERM）；E2E 里 `YUDAO_JOB_RECONCILE_INTERVAL` 默认 250ms（可用 `--server-env` 覆盖），导出 `E2E_JOB_SCHEDULER_CONTAINER`、`E2E_JOB_RECONCILE_INTERVAL` 给用例，默认模块含 `test_php_job_schedule`，日志为本轮目录的 `scheduler.log`。部署时调度进程整个部署只起一个（本地模式）。

推送网关的配置：`YUDAO_SSE_ENABLE`（默认 false）、`YUDAO_SSE_HEARTBEAT_INTERVAL`（默认 25s）、`YUDAO_PUSH_RECHECK_INTERVAL`（凭据复核间隔，默认 25s）、`YUDAO_GATEWAY_LISTEN`（默认 `127.0.0.1:9502`）、`YUDAO_CHANNEL_LISTEN_HOST`（Channel 服务的监听地址，默认 `127.0.0.1`）；FPM 用 `YUDAO_CHANNEL_HOST`、`YUDAO_CHANNEL_PORT`（默认 `127.0.0.1:2206`）连 Channel。Channel 服务端用 `unserialize` 解析，端口只能在内部网络监听。

集成套件只读 `YUDAO_TEST_DATABASE_URL`、`YUDAO_TEST_REDIS_URL`，缺少时报错，不回退到其它库。不带 `--testsuite` 直接跑 PHPUnit 会连带集成套件。本轮 MySQL 以 `--log-bin-trust-function-creators=1` 启动：集成测试要以普通账号建触发器固定并发顺序（MySQL 8.4 默认开 binlog，否则报 1419）。PostgreSQL 一轮按根 `sql/postgresql/ruoyi-vue-pro.sql` 原样初始化后执行部署方同样要执行的 `php/deploy/postgresql-after-import.sql`（第 13 节「PostgreSQL 主业务库」，输出记在本轮目录的 `pg-after-import.log`，日志打印校准后的 next、used）；`--raw-import` 跳过这一步，保留原样导入的序列（`E2E_RAW_IMPORT=1`），只用于 `test_php_pg_sequence` 一类断言原样状态的用例。默认模块含 `test_php_pg_sequence`、`test_php_datetime_precision`。用例经 `E2E_DB_KIND` 区分库；集成套件以 `--display-skipped` 运行，日志里有每个跳过的原因。

两种库的同一批用例（2026-12-15，PostgreSQL 支持的验收；默认模块，SSE 关闭、复核间隔默认）：

- MySQL 8.4.13：集成 57 个通过、跳过 2 个（`ExplicitIdTest::testPostgresSequenceOverridesRequestedId`、`NamedLockTest::testReadCommittedTransaction` 只在 PostgreSQL 上运行）；HTTP 运行 306 个全部通过、排除 25 个（`run_tests.py`），跳过 12 个：SSE 关闭 10 个、复核间隔默认 25 秒的一组 1 个（同此前），`test_php_review_fixes.ExplicitIdTest` 的 PostgreSQL 用例 1 个。
- PostgreSQL 17.12：集成 57 个通过、跳过 6 个（原因在用例里，`--display-skipped` 打印）：`FileServiceTest` 上传与登记的并发顺序、`SocialUserSaveLockTest` 的两个子进程等锁用例（观测点是 MySQL 触发器里的 `GET_LOCK` 闸门与 PROCESSLIST 的 User lock，PostgreSQL 的等待是轮询，没有等待状态可查；跨连接互斥、限时与释放由 `NamedLockTest` 在两种库上覆盖）、`ExplicitIdTest` 的显式编号照写、显式租户编号、严格模式下多行 INSERT 的 NULL（MySQL 的行为，PostgreSQL 上请求的编号被序列覆盖、没有非严格模式）；HTTP 运行 306 个全部通过、排除 25 个（同 MySQL），跳过 18 个：同上 SSE 与复核间隔 11 个，请求体编号被序列覆盖的 7 个（`test_php_review_fixes.ExplicitIdTest` 5 个、`test_php_job.JobWriteTest` 的显式与负数编号 2 个）。

`run_tests.py` 的排除项失配检查只看本次请求的模块或用例：只跑 `test_system_admin.PackageConsistencyTest` 这类单个类时，同模块其它类的排除项不再算作失配。

每轮日志默认在 `e2e/php/target/runs/<run-id>/`（已忽略，`--log-dir` 可改），nginx 访问日志不记查询串。LOCAL 文件存储用本轮目录下的 `local-files/`，挂进 FPM 容器的 `/var/yudao-e2e-files`，用例经 `E2E_LOCAL_FILE_HOST_DIR`、`E2E_LOCAL_FILE_SERVER_DIR` 在宿主机核对落盘结果，结束时删除。2026-12-06 实跑结果见 `output/family-six-languages.2tS6Q9/php-checkpoint.md`。

## 12. 首版范围与待定事项

- 试做（开工后第一步）：登录、一次 WebSocket 推送、一个定时任务，跑通 FPM、Channel、网关和调度进程。定时任务这一项就是调度样板：覆盖第 3 节的控制链路（后台改任务、手动触发送达调度进程），以及处理器阻塞时时钟和续租照常运行。
- P0：登录、刷新、登出、权限信息与菜单（第一条纵切，直接对着共用 E2E 的租户查询和登录两组），验证码（先关闭验证码打通登录，再接引擎），用户与个人资料、角色、菜单、授权、部门、岗位、字典、租户与套餐（创建租户在一个事务里），五种数据范围，参数配置，文件（DB、LOCAL），登录日志，用户与角色共 7 处操作日志。
- P1：API 访问与错误日志、通知公告与推送、站内信、Redis 监控、定时任务与执行日志、`/infra/ws` 与 `/infra/sse/connect` 长连接、`/infra/sse/close`。
- P2：地区与 IP、数据源配置、代码生成、邮件与短信、社交登录与 OAuth2 管理。
- P0 不含 S3、FTP、SFTP、Excel、邮件、短信、社交登录和 MQ 广播。外置存储与 Excel 在 P1 开工前按 Rust 当时已验收的范围决定是否纳入。
- 待定，实现到对应模块时再定，定了补进本文件：
  - 定时任务：本地模式的对账、控制通道与执行进程已定并实现（2026-12-15，第 3、9 节）；集群模式（认领、续租、`family_job_lease`，若需新表先请用户确认）与 `tokenCleanJob`、`demoJob` 仍待做。
  - Channel 在第 1 节未覆盖的项上（鉴权、多 Worker、重连等）不通过时，换用哪种通道要问用户。
  - Cron 解析：已定（2026-12-15），照 Go 移植 Quartz 解析器，见第 9 节「调度」。
  - BCrypt 写入时用的前缀：读取已实测，`password_verify` 能校验 Java 写入的 `$2a$` 和 PHP 的 `$2y$`；写入到用户模块时再定。
  - 已定（2026-12-06）：令牌用 `random_bytes` 按 v4 生成后去掉连字符；代码风格用 php-cs-fixer（PER-CS 2.0）；依赖方向用 Deptrac；专用库连接配置用 `YUDAO_TEST_DATABASE_URL`、`YUDAO_TEST_REDIS_URL`。
  - Excel 库；浏览器 E2E 工具。（IP 库的读取方式 2026-12-15 已定，见第 9 节「地区与 IP」。）

## 13. 与 Java 的差异

第一条纵切已实现、已验证的差异：

- 验证码的 token 只接受本服务生成的 32 位小写十六进制；坐标限制在 310×155 内；文字点选的点数必须与挑战一致。Java AJ-Captcha 不做这些检查（`/admin-api/system/captcha/check`）。没有实现 AJ 的请求频率限制，Java 基线的配置也是关闭。
- 刷新令牌、登出只在令牌所属租户内生效，别的租户请求时按无效令牌处理、不记日志，与 Go 相同。
- 刷新令牌时用户已停用或删除：返回 400「无效的刷新令牌」，不签发（Java 停用用户照常签发、已删除时系统异常），与 Go 第 13 节相同（`POST /admin-api/system/auth/refresh-token`）。
- 令牌校验只查库（权限撤销、令牌失效以数据库为准，第 7 节），不读 Redis；`oauth2_access_token:{token}` 只在提交后按 Java 格式写入、删除，写删失败只记日志、接口照常成功（Java 写入失败时登录失败）。Redis 按需连接：Redis 不可用时租户查询、令牌校验、权限信息、关闭验证码的登录照常工作，验证码的获取、校验与开启验证码的登录按系统异常失败（集成测试 `RedisFaultTest`）。
- JSON 请求体上限 32 MiB，超出返回 400「请求体过大，请调整后重试」（家族上限，同 Go 第 13 节；Java 不限），在 Content-Type 校验之后、解析之前判断。`post_max_size` 设为 64M，与 nginx `client_max_body_size` 一致（E2E `test_php_hardening`）。
- 字符串字段收到 JSON 小数时，文本取 PHP 浮点的写法（如 `1.0E+25`、`0.1`），Jackson 保留原文；整数（含超出 64 位的，取原文）与 Java 相同。long 字段收到超出 64 位的整数字面量按系统异常，同 Jackson 越界（单测 `WebHardeningTest`）。
- 登录日志的 `username`、`user_ip` 截到 50 个字符，`user_agent` 截到 512 个字符（列宽）；Java 不截断，超长时写库失败。
- 验证码 `check` 不回显 `point`、`wordList`、`pointList`（为 null）；Java 回显整个请求对象。Vue3 的 Verify 组件对 check 只看 `repCode`（`/admin-api/system/captcha/check`）。超过 512 字节的二级票据不查 Redis，直接按失效处理，结果与 Java 相同。
- 权限码未判定时失败关闭：Controller 没有调用 `WebSecurity::authorize`（或 `tenantScope`）就返回成功时，`Guard` 丢弃结果、返回 500 系统异常并记 ERROR 日志（Go 只记日志）。没有对外可见的接口差异，防的是漏写判定。
- `tenant-id`、`visit-tenant-id` 按 Java `NumberUtil.isNumber` + `Long.valueOf` 解析十进制整数（可带正负号与前导零，`01` 是 1）；小数、十六进制、指数写法与超出 long 的值，Java 在 `Long.valueOf` 处抛异常，PHP 按没有传处理（未与 Java 实跑对照）。

PostgreSQL 主业务库（2026-12-15，第 11 节 `--db postgresql`）：`YUDAO_DATABASE_URL` 为 `postgres://`、`postgresql://` 时 ThinkORM 用 pgsql 驱动（`pdo_pgsql`），表由根 `sql/postgresql/ruoyi-vue-pro.sql` 原样建立；MySQL 仍是默认。做法同 Go 第 13 节的 PostgreSQL 约定，PHP 的落点与已验证的差异：

- 主键：表没有默认值，`Db::insert`、`Db::insertRow` 插入前取 `<表名>_seq` 的 nextval（`Db::SEQUENCE_OVERRIDES`：刷新令牌取 `system_oauth2_access_token_seq`，同 Java `@KeySequence`）。请求里的 `id`（含 0、null、负数）一律被序列覆盖，与 Java 在 PostgreSQL 上的 `IdType.INPUT` + `@KeySequence`（`SelectKeyGenerator` 插入前覆盖）相同，所以上面 MySQL 的「显式主键照写」「负数编号按系统异常」在 PostgreSQL 上不适用（集成 `ExplicitIdTest::testPostgresSequenceOverridesRequestedId`、`JobServiceTest`，E2E `test_php_review_fixes.ExplicitIdTest`；只断言 MySQL 行为的用例在 PostgreSQL 上跳过并写明原因）。序列不随事务回滚。ThinkORM 的 `insertGetId`（取 `lastval`）与 `insertAll`（拼成 `INSERT … SELECT … UNION`，参数按文本绑定，列类型不符时报错）在 PostgreSQL 上不用。
- 类型：`deleted` 是 int2，其余 `bit(1)` 列是 bool（`Db::bit` 接受 PHP bool）；`infra_file_content.content` 是 bytea，写入经 `Db::binary`（`decode(?, 'hex')`），读出可能是流（`Db::readBinary`）。
- 时间：timestamp 存到微秒。PHP 写入的当前时间到秒，Java 写入带小数的当前时间；请求里带小数的时间（API 日志的开始、结束时间，短信回调时间等）按微秒存入（MySQL `datetime` 舍入到秒，见上文），读回时 `Db::parseTime` 认可选的 `.ffffff`，响应仍是毫秒时间戳。超过微秒的小数在解析请求时按微秒四舍五入（2026-12-15 修，`JsonBody::parseIsoDateTime`，查询参数经 `Params::parseDateTime` 同样处理）：Java 的 LocalDateTime 留着纳秒，写库时 pgjdbc 与 Connector/J 按微秒 HALF_UP 舍入，修订前 PHP 截断。独立验收 8182cc1 的报告（`test/php/8182cc1-PHP主库双库默认回归与Java日期对照.md`）在固定 Java 上实测租户修改的 `expireTime`：`.654321Z` 两端一致，`.123456789Z` Java 存 `.123457`、PHP 存 `.123456`，`.999999900Z` Java 进到下一秒、详情 4070917231000，PHP 截断后读回 4070917230999。修订后 E2E `test_php_datetime_precision` 经真实租户修改接口，PostgreSQL 17.12 存 `30.654321`、`30.123457`、`31`，详情 4070917230654、4070917230123、4070917231000，同 Java；MySQL 8.4.13 的 `datetime` 由服务端舍入到秒，存 31、30、31 秒（4070917231000、4070917230000、4070917231000）。进位跨秒、跨日按墙上时间处理（单测 `ParamsDateTimeTest`、`JsonBodyTest`）。不写库、直接回显请求时间的接口，Java 回显的是未舍入的纳秒（毫秒部分相同，未逐个对照）。
- 方言片段：`Db::findInSet` 照 Java `DbTypeEnum` 的 `POSITION(',' || CAST(? AS VARCHAR) || ',' IN ',' || 列 || ',') > 0`，值本身带逗号时也能匹配（MySQL `FIND_IN_SET` 不匹配；Java 在两种库上同样如此，集成 `NamedLockTest::testFindInSet`）；日志清理的分批物理删除改为 `DELETE … WHERE id IN (SELECT id … LIMIT n)`；READ COMMITTED 在事务开启之后设置（MySQL 在开启前，集成 `NamedLockTest::testReadCommittedTransaction`）。
- 命名锁：`framework/db/NamedLock` 在 PostgreSQL 上用会话级 advisory 锁，键 `hashtextextended(前缀 || 库名 || ':' || 键, 0)`（64 位，理论上可能与别的锁撞键，撞到时只多等）；`pg_advisory_lock` 不能限时，等待改为每 50 毫秒 `pg_try_advisory_lock` 一次直到期限；释放的返回值按 MySQL `RELEASE_LOCK` 的约定（本会话不持有时查 `pg_locks` 区分 0 与 NULL）。短信签发、社交身份、处理器名三处共用（集成 `NamedLockTest`、`SmsCodeLockTest`、`JobServiceTest` 在两种库上运行）。
- 租户序列（2026-12-15 补部署步骤与诊断，复核 8182cc1）：原样脚本的 `system_tenant_seq` 从 167 开始、未取号，种子 `system_role` 已有 `tenant_id` 167～172 的租户管理员角色。独立验收实测原样导入后首次经接口创建租户返回 1_002_002_001「已经存在名为【租户管理员】的角色」，校准序列后创建得到 173；固定 Java 在原样导入的库上首次创建同样回滚（独立验收另行实证，取到 167），所以这是部署前提，不是 PHP 独有的差异。做法同其它语言已验证的离线部署方式（Rust `rust/deploy/postgresql-after-import.sql`，Go、Node.js 同）：
  - `php/deploy/postgresql-after-import.sql`：部署方独立导入根 SQL 后、首次写入前停服执行（`psql -X -v ON_ERROR_STOP=1 -d <库名> -f php/deploy/postgresql-after-import.sql`）。正文与 Rust 的同名脚本相同：`system_tenant_seq` 推到 `system_tenant.id` 与当前 schema 所有整数 `tenant_id` 列（从 `pg_catalog` 列出）已用的最大编号，`system_oauth2_access_token_seq` 推到两张令牌表的最大编号；只在下一个值不大于已用编号时前移（区分 `is_called`），不回退已超前的序列，可重复执行，读不到的表报错退出，结束时打印 NOTICE `next=… used=…`。根 SQL 不改。
  - 服务启动只读、不改序列：调度进程（`php think yudao:job`）启动时经 `framework/db/SequenceCheck` 读这两个序列（能读序列时读 `last_value`、`is_called`，否则读 `pg_sequences`）与已用的最大编号，落后时按警告写 `[db] system_tenant_seq：下一个值 167 不大于已用编号 172，经接口创建租户会取到已被占用的租户编号（…1_002_002_001…）。请部署方停止全部写入后执行 php/deploy/postgresql-after-import.sql 校准…`，读不到时也记警告，照常启动（FPM 按请求启动，不在每个请求里检查）。
  - `php think yudao:db-check`：同样的只读检查，逐个序列打印「下一个值、已用编号、正常」或以「落后 」开头的上面这行，有落后的序列时退出码 1；主业务库是 MySQL 时打印「主业务库不是 PostgreSQL，没有要检查的序列」、退出码 0。
  - 实测（E2E `test_php_pg_sequence`，PostgreSQL 17.12）：`--raw-import` 一轮原样导入后序列为 167、未取号，调度进程日志有上面的警告且照常订阅控制频道，`db-check` 退出码 1；首次创建租户 1_002_002_001、序列变为 167 已取号；执行脚本后 `db-check` 正常（下一个值 173，已用编号 172），创建得到 173；再次执行不变，前移过的序列不回退；令牌序列落后时同样报出。默认一轮（导入后已执行脚本）把序列退回 167 后重复同一流程。MySQL 8.4.13 上 `db-check` 打印非 PostgreSQL 的提示，创建租户正常。
- 代码生成读 `pg_catalog`（第 9 节「代码生成」）；数据源列表里编号 0 的 URL 是 `jdbc:postgresql://`，菜单 SQL 按 Java 模板的 PostgreSQL 分支生成（`lastval()`，要求 `system_menu.id` 默认取序列，与 Java 相同；E2E 在事务里临时加默认值执行，同 Go）。生成的多选查询条件（`JSON_CONTAINS`）只适用于 MySQL。独立验收 8182cc1 在 PostgreSQL 上跑真实生成的 PHP 另发现三处，尚未处理：DATE 列的 LIKE 条件报 `42883: operator does not exist: date ~~ unknown`（业务码 500）；生成的仓储写 timestamp 时只到秒（`.654321Z` 存 30 秒，与上面租户等手写接口的微秒不同）；主键不叫 `id` 的表（如 `biz_no`）创建时 `Db::insert` 固定写 `id` 列，报 500。生成的后端代码目前只在 MySQL 上完整验证。
- 只实跑过 PostgreSQL 17.12（`postgres:17-alpine`）；其它版本、兼容 PostgreSQL 的库、SSE 开启与文件存储（`--file-storage`）这两种组合在 PostgreSQL 上没有跑，Vue3 浏览器没有跑。

System / Infra 第一组（部门、岗位、字典、菜单、角色与授权、用户、租户与套餐、参数配置、API 日志）已实现、已验证的差异，逐批证据见 `output/family-six-system-infra.PUzvG2/php/checkpoint.md`：

- 不缓存：部门子级、字典、参数配置、角色、菜单、用户、租户与套餐都直接查库（Java 有 Redis / Spring Cache），结果一致、失效时序不同。各模块的 Excel 导出、导入没有实现。
- 一致性增强同 Go：角色菜单分配、建改租户、改套餐在 READ COMMITTED 事务里按固定顺序加锁；停用、删除用户先锁用户行再吊销令牌。`updateTenantRoleMenu` 里其它角色的现有菜单按 Java `getRoleMenuListByRoleId` 取（`super_admin` 为全部菜单）。
- JSON 集合里的 null 成员：`dataScopeDeptIds`、套餐 `menuIds` 写入时按系统异常拒绝（Java 会存 null，同 Go）；内置角色先报 1002002003（照 Java，与 Go 不同）；`postIds` 的 null 直接报「当前岗位不存在」。库里已有的 null 成员读法分两种：角色 `data_scope_dept_ids`、用户 `post_ids` 读取时略过 null（PHP 按其余部门计算数据范围，`[null]` 等同空集合）。Java 保留 null：`DeptDataPermissionRule` 用 `convertList(deptIds, LongValue::new)`，jsqlparser 5.4 的 `LongValue` 只有 `(String)`、`(long)` 两个单参构造器，`Long` 实参编译期选中 `(long)`，null 拆箱 NPE，该用户对带部门列的表的数据权限查询都是系统异常（源码与 `javap` 核对，未实跑）。PHP 不复刻这一失败，是兼容取舍：历史坏数据不让该用户的列表、详情全部 500；写入侧照样拒绝 null，不产生新的坏数据。套餐 `menu_ids` 照 Java 保留 null（详情、分页原样返回，HashSet 顺序里落在 0 号桶；改套餐时参与 `isEqualList` 变化判断；建租户、或租户改到该套餐时写租户管理员角色菜单失败，整个事务回滚、系统异常）。PHP 在写 `system_role_menu` 之前守卫抛出；对应的库约束（`menu_id` NOT NULL，严格 sql_mode 下多行 INSERT 拒绝 NULL）由集成测试 `ExplicitIdTest::testRoleMenuNullIsRejectedByDatabase` 实测（同时断言 sql_mode 含 `STRICT_TRANS_TABLES`）。按 MySQL 文档，非严格模式下多行 INSERT 的 NULL 会改成列的隐式默认值 0 并只报警告；Java 部署若开 `rewriteBatchedStatements=true`（基线只在示例连接串里这样写，不是代码强制）且同一批有 2 行以上、被 Connector/J 改写成多行 INSERT，非严格库上可能写入 0（未实跑），单行或不改写时仍报错。PHP 守卫一律抛出；PHP 以严格模式为前提，不支持非严格库。
- 显式主键：九个 create（部门、岗位、字典类型、字典数据、菜单、角色、用户、租户、套餐）与参数配置一样照写请求的 `id`，统一经 `Db::insertRow`：非 0 时返回请求的编号本身，不用 ThinkORM `insertGetId` 的返回值（那是驱动的 last insert id；集成测试 `ExplicitIdTest` 只把它的实际取值写到 STDERR 作观察，不断言）；null 与 0 由 MySQL 自增，前提是 sql_mode 不含 `NO_AUTO_VALUE_ON_ZERO`（MySQL 默认不含，集成测试断言；含时 0 会作为主键写入，Java 同样）。带 `id` 创建租户时 `TenantSaveReqVO` 唯一的账号校验 `@AssertTrue isUsernameValid`（同时要求 username、password 非空，文案「用户账号、密码不能为空」）恒真（照 Java），不带账号也能过校验，随后建管理员账号失败，系统异常、整体回滚，不留租户与角色（E2E `test_tenant_with_id_but_no_account`）。主键冲突是系统异常、调用方事务整体回滚：用户不留岗位关联与日志，租户不留管理员角色与账号；角色、用户「创建」日志的 bizId 是请求的编号；建租户的管理员角色、账号、用户角色、联系人都在请求的租户编号下（E2E `test_php_review_fixes`）。负数 `id` 照写后按系统异常（2026-12-14 改，同 Java、同 Go）：基线的 Connector/J 9.7.0 按 `BIGINT UNSIGNED` 回填生成键，MyBatis 3.5.19 取 Long 越界抛异常（Go 用基线依赖在 MySQL 8.4 实跑，见 Go 第 13 节）；`Db::insertRow` 写入后对负数编号抛出，调用方没有事务时行保留（部门、岗位、字典类型、字典数据等，E2E `test_system_explicit_id`），在事务里时随之回滚（集成测试 `ExplicitIdTest`）。
- 重名历史数据：租户名、套餐名的查重照 Java `selectOne`，库里已有多个同名未删除行时按系统异常（不是重名业务错误）；单行时仍是 1002015004 / 1002016003。
- 租户 `websites` 的 null 成员保持 null（不再读成空串）：查重时跳过（Java 是 `FIND_IN_SET(NULL, …) > 0`，查不到行），写库时按 `CollUtil.join` 写成文本 `null`，读回是普通的一段 `"null"`；再提交文本 `"null"` 会与之重名。
- 过期时间（`TimestampLocalDateTimeDeserializer`）：Hutool 空白（含全角空格、U+00A0、U+FEFF 等）读成 null，由 `@NotNull` 报 400；文本含大写 `T`（Java `text.contains("T")`，只认大写、任意位置）时按 `ISO_DATE_TIME` 严格解析（只到分、0~9 位小数、`Z` / `±HH:MM[:ss]` 偏移、偏移后的 `[区域]`），带偏移的换到系统时区；只支持 4 位年份，区域名按 tzdb 与 `UTC`/`GMT`/`UT` 前缀的子集判断。进入 ISO 分支后的大小写照 JDK 25 实测（Corretto 25.0.3；基线是 JDK 17，本机没有，ISO 格式器定义自 Java 8 未变）：分隔符 `T`、偏移 `Z` 也认小写（`ISO_LOCAL_DATE_TIME` 的 parseCaseInsensitive 延续到偏移），所以 `…T10:20:30z` 与 `…t10:20:30+09:00[Asia/Tokyo]`（区域名的大写 T 让它进分支）成功；`[区域]` 区分大小写（`[utc]` 失败），没有偏移时不能带区域。只有小写 `t` 的文本（如 `2026-12-06t10:20:30`、`…t10:20:30z`）不进 ISO 分支，Java 走 Hutool `DateUtil.parse` 抛 `DateException`（独立评审 hutool 5.8.48 探针实跑），PHP 同样按系统异常。不含大写 `T` 的写法是 Hutool `DateUtil.parse` 的子集。限制：不带偏移的墙上时间按系统时区构造，系统时区有夏令时的话，跳时区间里不存在的时刻会被 PHP 顺延一小时（Java 的 `LocalDateTime` 原样写入），默认 Asia/Shanghai 没有夏令时，不受影响；小数超过 6 位时 PHP 截到微秒再交给 MySQL 舍入到秒，Java 的纳秒由 Connector/J 传递，`.4999995` 这类第 7 位起的边界是否同样舍入未实跑对照。
- 请求参数：`@RequestParam String`（含参数配置 `get-value-by-key` 的 `key`）在 `name` 不存在时回退 `name[]`，两者都有只用 `name`；SSE 的 `clientId`、`connectionId` 在 Java `SseController` 里也是 `@RequestParam`，同样回退（含 close 的缺参判断）；WebSocket 握手的 `clientId` 是 `ServletRequest#getParameter`，只取第一个值、不回退；`LocalDateTime[]` 查询字段（各分页的 `createTime` 等）转换数组的每一项，任一项格式不对报 400，过滤只用前两项；每项先按 `yyyy-MM-dd HH:mm:ss` 严格解析，失败后照 Spring `TemporalAccessorParser` 回退 `LocalDateTime.parse`（`T` 不区分大小写、0~9 位小数、可带结尾的点，不带偏移；独立验收 JDK 实跑），年份只支持 4 位，小数超过微秒的部分截掉。`name[256]` 以上的下标 Spring 会报越界，PHP 照常转换，未实跑对照。
- 操作日志提交后同步写入，失败只记日志；用户、角色的删除补 updater、update_time（MyBatis-Plus 3.5.18.1 行为）。
- 参数配置的创建、修改不把 `value` 写进 API 日志（有意差异，同 Go）；社交授权码、客户端密钥等有意多删的键见 `apilog/SanitizeKeys.php`。
- API 日志：Java 异步线程写入，PHP 在响应发出后的同一 FPM 进程里同步写入，失败只记日志；超出列宽时 MySQL 拒绝、这条丢失（与 Java 一致）。错误日志的异常列按 PHP 取值：`exception_name` 是类全名（如 `RuntimeException`），类名与方法名取抛出位置的函数，文件只记文件名；栈按 `\tat 类.函数(文件:行)` 的写法、截到 3000 个 UTF-16 码元。trace_id 为空串。
- 多数 datetime 按秒截断写入；租户过期时间、API 日志的时间列带小数秒写入，由 MySQL 按 JDBC 写法舍入。
- 文件客户端与文件记录（阶段 11）：接入 DB、LOCAL 客户端，`/infra/file-config/test`（上传 Java 的 `erweima.jpg` 到 `public/{32 位十六进制}.jpg`，不登记 `infra_file`），文件记录的 get、page、delete、delete-list。FTP、SFTP、S3 客户端在阶段 19 接入（见本节「外置文件存储」）。配置为 null 或库里 storage 与 `@class` 不一致时照 Java（`ReflectUtil.newInstance` 找不到构造器）按系统异常。不缓存客户端，每次查库新建。删除的收紧同 Go：先按顺序校验全部文件的路径、配置并取得存储器，任一不通过时什么都不删（Java 逐个删到出错为止）；记录与 DB 存储内容在同一事务逻辑删除，LOCAL 内容在库里的部分成功后、提交前删除，失败时库里回滚（已删的磁盘文件不恢复）。LOCAL 收紧：写入先写同目录临时文件再改名（Java 直接截断原文件再写）；读写删前按 realpath 确认实际落点在 basePath 之内，经符号链接走出时按系统异常拒绝，建目录前先检查最近一级已存在的祖先；PHP 没有 openat，检查与打开之间的竞态不在防护范围内（Go 用 os.Root）。
- 上传、前端直传登记、预签名与下载（阶段 12）：类型识别移植 Go 的 `filetype` 包（`app/infra/file/filetype`，内嵌 tika-core 3.3.1 的 `tika-mimetypes.xml`，对照 Java 实跑用例表与模型转储 sha256 一致；已知局限见 `FileTypes` 类注释）。上传照 `FileServiceImpl#createFile(InputStream…)`：不信任客户端类型，按内容头部 256 KB 与文件名识别，白名单、图片与 `.bin` 扩展名一致性、补扩展名、空文件名按 SHA-256 命名，路径 `[目录/]yyyyMMdd/文件名`（服务时区，不加时间戳后缀，同日同名覆盖）；内容整体在内存里（单部件 16 MiB 内）。DB 存储器的内容行与记录在同一事务里写入（同 Go，Java 分两次提交、登记失败时留下内容行）；LOCAL 先发布再登记，登记失败时保留文件（同 Java，见第 9 节文件一项）。DB、LOCAL 不支持预签名，按系统异常。前端直传登记的 URL 去用户信息、查询串与片段，Go `url.Parse` 拒绝的地址按系统异常、固定文案不带原 URL（同 Go；Java hutool 能处理的部分写法不同，用例见 `tests/fixtures/infra/file/java_probe.jsonl`）。下载 `/admin-api/infra/file/{configId}/get/**` 免登录、忽略租户、按路径放行（匿名 HEAD 同样放行）：路径取原始 `REQUEST_URI` 里第一个 `/get/` 之后的部分；内容整体读入后输出，不设 `Content-Length`、不支持 Range；文件不存在 HTTP 404 空响应体。`/get` 之后没有 `/` 时不匹配路由（未登录 401、登录后 404，同 Go；Java 匹配后因路径为空按系统异常），匿名的非 GET、HEAD 方法按未登录（同 Go，Java 405）。路由里的 `{x}`、结尾 `/**` 由 `RouteTable` 转成 ThinkPHP 变量规则；路径不是合法 UTF-8 时 ThinkPHP 的路由正则匹配不到（按未匹配路由）。
- 通知公告与站内信（阶段 13）：`/system/notice/*`、`/system/notify-template/*`、`/system/notify-message/*`。站内信模板按编码取时不缓存（Java `@Cacheable notify_template`，改删时清空整个缓存），每次查库，经接口的读写结果相同；同编码有多行未删除模板时发送按系统异常（Java `selectOne` 的 TooManyResultsException）。模板参数（`Map<String, Object>`）与参数名列（`List<String>`）的读写在 `system/notify/NotifyJson`：写出照 yudao ObjectMapper（超出 ±(2^53-1) 的 Long 写成字符串、BigInteger 写数字、Double 按 `Double#toString`、非有限值写带引号的 `Infinity`），读库只取第一个根值、其后忽略；对照 Go 转写的 Java 实跑探针（`tests/fixtures/system/notify/send_probe.jsonl`，55 条）。已知差异：请求体里的小数由 PHP 精确解析，Jackson 对少数写法（如 `1e23` 读成 `9.999999999999999E22`）取值不同，格式化后的文本与写库的数字随之不同（探针里标 knownDouble 的用例，Go 同样）。公告推送（`/system/notice/push`）不在事务里，查到公告即经 Channel 发布，发布失败只记日志、接口照常返回 true；SSE 关闭时不发布（Java SseSenderApi 不发送）。
- Redis 监控（阶段 13）：`/infra/redis/get-monitor-info` 用 phpredis `rawCommand('INFO')` 取原文，按 `infra/redis/JavaProperties`（移植 Go `javaprops`：Properties#load 与 ConcurrentHashMap(8) 的遍历顺序）解析，info 的键顺序与 Java 相同（对照 JDK 17 探针，`tests/fixtures/infra/redis/javaprops/`）；commandStats 照 RedisConvert#build，calls、usec 解析失败按系统异常。与 Java 一致，没有记录的差异。
- OAuth2 客户端与令牌管理（阶段 14）：`/system/oauth2-client/*`、`/system/oauth2-token/*`。客户端不缓存（Java `@Cacheable oauth_client`，增删改清空整个缓存），每次查库；同一 client_id 有多行未删除时查重取第一行（Java `selectOne` 按系统异常，同 Go）。六个列表列按 JacksonTypeHandler 读写（与站内信参数名列共用 `NotifyJson`：null 成员写 `null`，读库时数字、布尔成员取原文）；更新只写非 null 字段。`additionalInformation` 照 hutool `JSONUtil.isTypeJSON` 只看去空白后的首尾字符。令牌分页只列请求租户内未过期的访问令牌；删除、批量删除逐个走登出（不属于请求租户或不存在时什么都不做），登录日志类型 202，不更新最后登录信息，前面的删除不因后面的失败回滚（同 Java，没有事务）。
- 数据源配置（阶段 15）：`/infra/data-source-config/*`。密码按 EncryptTypeHandler（hutool AES/ECB/PKCS5Padding，标准 Base64）加密存储，读取按 hutool 先认十六进制、否则宽松 Base64 解码（`framework/db/Encryptor`，对照 Go 转写的 hutool 实跑值）；密钥 `YUDAO_ENCRYPTOR_PASSWORD`（默认同 Java，只能 16、24、32 字节，启动时检查）。编号 0 的主库由 `YUDAO_DATABASE_URL` 转成 `jdbc:mysql://主机[:端口]/库名`（只保留 charset 等白名单参数，不含密码），`postgres://`、`postgresql://` 转成 `jdbc:postgresql://主机[:端口]/库名`（2026-12-15，同 Go；单测 `JdbcUrlTest`）。连接校验照 Go 只支持 `jdbc:mysql://`、`jdbc:postgresql://`（PDO），主机、库名含 `;` 或 NUL 时按连不上处理（避免拼进 PDO DSN 的其它参数）；MySQL 的 sslMode PREFERRED 按明文连接（Connector/J 先试 TLS，服务端强制 TLS 时 Java 能连上、这里连不上），REQUIRED、VERIFY_* 走 TLS 未经 E2E 验证；连接与读写各限 5 秒。E2E：共用用例按宿主机地址 127.0.0.1:映射端口写库地址，FPM 在容器里连不到，由 `e2e/php/test_php_datasource.py` 换成网络里的数据库容器名与端口（MySQL 3306、PostgreSQL 5432，scheme 随 `E2E_DB_KIND`）原样执行（`run_tests.py` 排除项列出原因）。
- 代码生成（阶段 16）：`/infra/codegen/*` 的 11 个接口。表定义管理的差异与 Go 第 13 节「代码生成（表定义管理）」相同：表结构按数据源的库类型读取：MySQL 读 `information_schema`，PostgreSQL 读 `pg_catalog`（2026-12-15，照 Go `meta.go` 移植：只列当前 schema 的普通表与分区表，列类型按 Go 的 `postgresJDBCType` 映射 JDBC 类型，长度、小数位按 pgjdbc 从 `atttypmod` 换算（bool 为 1，bit 取位数，numeric 取精度与标度，其余为 0），单测 `DatabaseTableReaderTest`；主库为 PostgreSQL 时 HTTP E2E 的导入、同步、预览经它读表），其它库按系统异常；导入先在事务外读完全部表结构，再在一个事务里写本库；`tableNames` 的 null 成员按系统异常；修改请求按文档顺序绑定 `table`、`columns`，报第一个类型错误（同 Jackson，与 Go 的先 `table` 后 `columns` 不同），`columns` 的 null 成员按系统异常。预览与下载只支持前端 Vue3 Element Plus（20）与模板 ONE（1）、SUB（15），其它组合在各项校验之后返回 501；SQL、Vue、TS 与 Java 逐字节一致（56 组夹具），ZIP 的压缩字节与时间戳不同（自写 ZIP：raw deflate、UTF-8 文件名标志，没有目录项）。后端生成本仓库风格的 PHP 而不是 Java：`php/app/{模块}/{业务}/` 下 DO、SaveReqVO、PageReqVO、Repository、Service、Controller、Routes、ErrorCode 8 个文件（类名以数字开头时加 `X` 前缀），Java 的 `yudao.codegen` 配置按其 `application.yaml` 固定（批量删除开、导入与单元测试关），不生成导出 Excel。生成的类型：Long、Integer、Short、Byte 为 int，Boolean 为 bool（库里 bit），LocalDateTime、Date 为 `DateTimeImmutable`（响应为毫秒时间戳），LocalDate（库里 date 列）为 `framework/web/LocalDate`（2026-12-15 修：原先同按 `DateTimeImmutable`，`Db::parseTime` 只认完整日期时间，原生 DATE 的详情、分页 HTTP 200 业务码 500；现读写 `YYYY-MM-DD`，响应照 LocalDateSerializer 输出 `[2000,1,2]`，与 Java 9be291b8 Spring MVC 上海、UTC 实跑相同；请求照 LocalDateDeserializer：ISO 日期或 `日期T时刻`（去一个结尾 `Z`）、`[年,月,日]`、整数按纪元日，空串与 `[]` 为 null，与 Java 实跑 81 组逐条一致，`tests/fixtures/framework/web/local_date/`，单测 `LocalDateTest`；分页查询参数（2026-12-15 修，复核 16bb5e2：固定 Java MVC 与真实生成控制器六组对照四组不同）照 Java 生成的 PageReqVO 绑定：非 BETWEEN 条件是不带 `@DateTimeFormat` 的 `LocalDate`（`QueryBinder::date`），只接受 ISO `yyyy-MM-dd`，空格或 `T` 分隔的日期时间报 400（原先按文本相等，业务码 0、空列表）；BETWEEN 是带 `yyyy-MM-dd HH:mm:ss` 的 `LocalDate[]`（`QueryBinder::dateRange`），每项先按该格式严格解析、只留日期，失败回退 ISO 日期，所以纯日期与空格分隔的日期时间可以、`T` 分隔报 400（原先纯日期 400、`T` 分隔成功），两端按 `yyyy-MM-dd` 比较（`Db::betweenDatesIfPresent`）；报错文案照 Java 实测（`java.time.LocalDate` / `java.time.LocalDate[]`）。重复参数、逗号与下标写法（2026-12-15 修，复核 2b3cb6c：原先下标写法不报错、按没有条件返回全表，重复值取最后一个）照固定 Java 9be291b8 的 Spring 6.2.19 绑定实测（`Params::propDate`、`propDateRange`）：非 BETWEEN 重复时只转换第一个值（第一个为空即 null，后面的值不校验），多值报错的源类型为 `java.lang.String[]`，目标类型带 `@Schema` 注解，任何 `name[下标]`（含非数字下标、与普通写法混用）按系统异常（Java 的嵌套路径自动扩容抛异常，500），`name[]` 按普通参数，逗号不拆、不去空白；BETWEEN 单个值按逗号拆开并逐项去空白，报错的值是整个原文，多个值不去空白，报错的值是出错的那一项，`name[下标]` 按下标放进数组（中间缺的为 null，不去空白，报错的属性是 `name[下标]`、目标类型带 `@Schema @DateTimeFormat`），普通写法与下标写法不看出现的先后、照 Spring 的应用顺序合并（2026-12-15 修，复核 5dd317b：原先按出现顺序，`birthDate[1]=2000-01-02&birthDate=2000-01-02` 时后到的普通写法清掉下标、成了只有下界，多返回下一天的行）：`name` 先整体设置，再按参数名的字典序设置各下标，没有 `name` 时回退的 `name[]` 排在下标之后整体替换，`name` 存在时 `name[]` 不用，转换失败按这个顺序报第一个；下标照 Integer.parseInt（可带 `+`、`-` 与前导零），不是这样的整数、为负或不小于 256（DataBinder 的 autoGrowCollectionLimit）时按系统异常，与别的参数、别的绑定错误无关；空项为 null，查询只取前两个元素（`betweenIfPresent`）。期望来自固定 Java 生成 PageReqVO 的探针（JDK 25 运行；Boot 3.5.16、Spring Framework 6.2.19 的类路径，Spring 与基线相同），41 组夹具 `tests/fixtures/framework/web/date_query/java_9be291b8.tsv`，单测 `ParamsTest::testDateQueryMatchesFixedJava` 逐条重放；混合顺序、`name[]` 与非法下标 30 组夹具 `java_9be291b8_mixed.tsv`（`testDateRangeMixedOrderMatchesFixedJava`），真实生成控制器 HTTP 逐条核对业务码、文案与按 Java 绑定结果推出的命中行（两种顺序都只命中当天的行），独立验收原有的 59 项照常通过；真实生成控制器 HTTP（独立副本，nginx + FPM，EQ 16 组、BETWEEN 25 组）的业务码、报错文案与命中行同夹具一致。DATE 列选 LIKE 条件时 Java 生成的 Mapper 编译不过（`likeIfPresent` 要 String），PHP 照常生成：参数按 EQ 同样绑定（月份文本如 `2000-01` 报 400，原先按文本模糊匹配），SQL 用日期文本 `LIKE '%yyyy-MM-dd%'`，这条 SQL 没有 Java 对照，只验证了与 EQ 相同的绑定和完整日期的命中行（真实生成控制器 16 组）。未覆盖：Spring 默认格式化器先按请求区域的 SHORT 样式解析（如 en-US 的 `1/2/00`），PHP 不支持；非日期字段与 `LocalDateTime[]` 的下标、重复写法未按这套规则核对），BigDecimal、Double、Float 为数字文本（响应原样输出数字），集合为 JSON 数组（多选的查询条件用 MySQL `JSON_CONTAINS`，生成的代码在 PostgreSQL 上不能执行这类条件，未处理）；非日期字段的 BETWEEN 条件按等于。字段的 Java 属性名为空时生成按系统异常；属性名不是合法 PHP 标识符或与已有属性重名的字段不进 PHP 后端文件（SQL、Vue 照 Java 生成）。生成的代码假定表带 BaseDO 的审计列与 `tenant_id`（同 Go）。生成的路由与错误码要手工并入 `route/app.php` 与模块的 `ErrorCode`。
- 文件配置（阶段 9 接入管理接口）：请求 `config`（`Map<String, Object>`）按 hutool `JSONUtil.toBean` 的规则转成 storage 对应的配置类，库里的 `config` 按 `@class`（不认识时取最后一个 `.` 之后的类名兼容老包路径）解析，转换期望来自 Java 实跑探针（`php/tests/fixtures/infra/file/`，同 Go testdata）。修改时照 Java 用库里原有的 storage 解析、写入请求的 storage；库里 `config` 为空串或只含 `Character.isWhitespace` 字符时照 MyBatis-Plus 3.5.18.1 `AbstractJsonTypeHandler`（`StringUtils.isBlank(json) ? null : parse(json)`）读成 null，该行照常可查、可改、可删，响应的 `config` 为 null；非空白而解析不了的库里配置（含不换行空格这类不算 `isWhitespace` 的字符）让读到该行的查询、修改、删除都按系统异常。配置类校验多条违规时按字段声明顺序取第一条。字符串字段收到对象、数组时写紧凑 JSON，数字照原值写（同 Go；Java 经 Jackson 写出再由 hutool 读入，嵌套小数的写法未实跑对照）。一致性收紧同 Go：切换主配置、删除、批量删除在 READ COMMITTED 事务里先按编号锁住全部未删除的配置行，再在锁内判断存在与主配置，三者串行、始终恰好一条主配置（Java 在事务外判断，并发时可能没有主配置或删掉主配置）；批量删除只对请求编号里已锁住的行判定与删除，锁之后才提交的行（例如按请求编号显式新建的配置）不受这次批删影响，不存在的编号照 Java 忽略、含主配置照 Java 整批拒绝；不缓存文件客户端（Java Guava 缓存 10 秒刷新）。

- 短信（阶段 17）：差异与 Go 第 13 节「短信的差异」相同——不缓存渠道客户端与模板、渠道，每次查库新建；渠道请求的超时、不跟随重定向与固定错误文案；验证码绑定签发租户（`tenant_id` 为 0 的旧行不通过）；同一手机号并发签发只有一个成功（PHP 用命名锁，数据库变慢超过 10 秒时同样成立，见第 9 节；E2E `test_php_sms_lease`）；日志不存认证验证码（写入为 `******`，读出认证场景模板的旧日志时遮蔽）；回调只更新该渠道发出的日志、不验签；验证码范围默认 100000～999999 并在启动时校验；匿名找回密码不写操作日志。PHP 另有：后台发送在同一 FPM 进程响应之后执行（第 9 节），没有 Go 停止服务时的等待；Hutool 的 `Instant` 纳秒精度按微秒（PHP 的 DateTime 精度），回调时间写库时带小数秒、由 MySQL 舍入。短信日志的 Excel 导出没有实现（Excel 库待定，第 12 节）。签发写库等锁时客户端断开，PHP 照常提交并走发送流程（第 7 节，实测为关闭渠道写一条 IGNORE 发送日志；Go 随请求取消回滚）。E2E 共用 `e2e/go/test_system_sms.py`，排除 `test_disconnect_before_commit_sends_nothing` 与 `test_disconnect_after_commit_still_sends_once`，PHP 的结果由 `e2e/php/test_php_sms_disconnect.py` 断言。
- 注册与扫码登录（2026-12-14）：`/system/auth/register`、`create-qrcode`、`confirm-qrcode`、`qrcode-login`，行为同 Go（`system/auth/AuthQrcodeStore` 的三段 Lua 与 Java `AdminAuthQrcodeRedisDAO` 逐字相同，键 `auth_qrcode:{id}:{tenantId}`、180 秒，Redis 只存领取凭证的 SHA-256 摘要；注册开关 `system.user.register-enabled` 的值必须恰好是 `true`，经 `infra/api/ConfigApi` 读取；注册不在事务里）。注册账号的校验在同一字段多条违规时按「非空 → 长度 → 字符」取第一条（同 Go，Java 不保证顺序）。与 Java 一致，没有其它差异；E2E 共用 `e2e/go/test_auth_register_qrcode.py`，三段 Lua 另由集成测试 `AuthQrcodeStoreTest` 在真 Redis 上验证。
- 外置文件存储（阶段 19，2026-12-14）：FTP、SFTP、S3 照 Java 各客户端读写，行为对照 Go 第 13 节逐项移植；共用 `e2e/go/test_infra_file_storage.py` 在真实 MinIO、SFTP、FTP 容器上运行（`run.sh --file-storage`）。与 Java 的差异：
  - 删除幂等见第 9 节（同 Rust）；登记失败保留对象，同 Java、与 Rust 的补偿删除不同（原因见第 9 节）。SFTP 删除不存在的文件成功（Java 的 rm 抛异常、记录保留），路径是目录时按系统异常、不递归删除（phpseclib 的 delete 默认递归，先检查）；FTP 文件所在目录不存在时删除也成功（Java 进不去目录时报错）。共用用例 `SftpTest.test_missing_file_and_delete_missing` 排除，由 `e2e/php/test_php_file_storage.py` 断言。
  - FTP 的 Active 照 Java 用主动模式（ext-ftp 发 PORT），Go、Rust 只支持被动模式而按系统异常；共用用例 `FtpTest.test_modes_and_credentials` 排除，主动模式读写与其余模式、凭据错误由 `test_php_file_storage.py` 断言。被动模式不用 PASV 应答里的地址，数据连接连控制连接的主机（同 Go，Java commons-net 只在应答是内网地址时换成控制连接的主机）。并发上传同时建同一目录时，Flysystem 建目录失败即报错，这时再写一次（hutool 以随后能否进入目录为准）。
  - 超时：Java 连接 3 秒、每次读写 10 秒；ext-ftp、phpseclib 只有一个超时，连接与每次读写都是 10 秒。SFTP 连接失败不重试（Flysystem 默认重试 4 次）。S3 连接 2 秒、连续 30 秒每秒不足 1 字节即中止（AWS SDK for Java v2 同步客户端默认连接 2 秒、每次读 30 秒，curl 没有逐次读的时限），重试 3 次。
  - S3 的读写、删除不经 Flysystem 的 S3 适配器，直接调用 AWS SDK：适配器写入固定带 `x-amz-acl`（Java 不带，关闭了 ACL 的桶会拒绝），读取失败也不区分原因。请求与响应只在协议要求时计算校验和、不用分块编码（Java 关闭了 chunkedEncoding），不读取本机的 AWS 配置文件。桶名不满足虚拟主机命名（如少于 3 个字符）时 SDK 改用路径风格（AWS SDK for Java v2 的端点规则同样如此，未实跑对照）。
  - 预签名地址的查询参数顺序、`X-Amz-Date` 等按 AWS SDK for PHP 生成，与 Java SDK 的字符串不同，签名规则相同（共用用例以 MinIO 实际校验）。
- 地区（2026-12-15）：`/system/area/tree` 与 Java 相同（34 个省级节点、3798 个节点、叶子 `children` 为空数组）。`/system/area/get-by-ip` 与 Java 相同（第 9 节，IPv6 同 Java 按非法输入、系统异常）。用户 App 的 `/app-api/system/area/tree` 照 Java 登记（`@PermitAll`、不忽略租户），与 Go 首版不登记不同，共用用例 `test_login_only` 因此排除。
- 社交登录与社交客户端（2026-12-15）：差异与 Go 第 13 节「社交登录与 OAuth2 管理端的差异」相同——不保存可复用的授权材料（`token` 为 NULL、`code` 为空串、`state` 为 NULL，`raw_token_info` 去掉令牌字段；未绑定的社交登录留下 10 分钟、只能取用一次的接续记录代替 Java 按 type + code + state 查库，凭据在两步之间被改动时报「社交平台配置已变更，请重新授权」；管理端详情与分页的 `token`、`code`、`state` 为 null，原始数据去掉凭据字段）；state 一次性且绑定租户、用户类型、平台与社交客户端编号，不一致时不通过也不消耗，第二次使用报 `Illegal state`；授权码与 state 限 256 个字符（登录、社交登录、绑定，按请求参数不正确）；平台返回错误时只给本地文案与平台错误码，网络错误与非 JSON 响应给固定文案，不跟随重定向、不走代理；绑定时在事务里锁定被绑定的用户，用户不存在或已停用时报 1_002_003_003、1_002_003_006；社交登录、绑定、社交客户端写入的 API 日志不记授权码、state 与密钥（`apilog/SanitizeKeys.php`）；昵称、头像超过列宽（32、255）时按字符截断。首次插入时平台没有返回昵称：Java `setNickname(null)` 由 MyBatis-Plus 跳过 null 字段，`nickname varchar(32) NOT NULL` 没有默认值，严格模式下插入失败（读源码推断，未实跑）；PHP 写空串。同一身份并发首次保存 PHP 只得到一行（Java 可能重复，第 9 节）；钉钉新版第二步出错时日志记平台错误码（Java 记 2000），返回原因相同。账号密码登录的绑定在密码与状态校验之后，绑定失败时不签发令牌、不记成功日志（同 Java）。社交客户端不缓存，每次查库。E2E 共用 `e2e/go/test_system_social.py` 全部用例与 `test_auth_login.test_social_binding_after_password`，没有排除项。
- 邮件（2026-12-15）：差异与 Go 第 13 节「邮件的差异」相同——不实现 Java 的 `mail_account`、`mail_template` 缓存，每次查库；每步按绝对截止限时（Java `mail.smtp.timeout` 是单次读超时、连接不限时，`timeout` 为 0 时不限制），整封另有固定 10 分钟上限（Go 取账号时限与 10 分钟的较大值，PHP 对库里超过 10 分钟的历史值同样按 10 分钟截止），QUIT 最多等 5 秒；投递中预期之外的异常 Java 写 `getRootCauseMessage`，PHP 只写受控文案；TLS 校验证书链与主机名（与 Java 相同：Angus Mail 2.0.5 标签提交 `a7a4a37844717d3967418b1640456e49153a7e7c` 的 `core/src/main/java/org/eclipse/angus/mail/util/SocketFetcher.java` 第 637～642 行（文件 SHA-256 `1d0859af…dde88`），`mail.<协议>.ssl.checkserveridentity` 缺省 true 时把端点识别算法设为 `LDAPS`，即校验主机名；2026-12-15 更正原先「JavaMail 默认不校验主机名」的错误说明）；TLS 握手（隐式 TLS 与 STARTTLS）同样受步骤截止与整封截止约束（2026-12-15 修，复评 ff77daf：PHP 阻塞流上的握手不看 `stream_set_timeout`，只按建连时的超时等待，实测截止剩 0.4 秒时等满 5 秒；现非阻塞逐轮推进、每轮按截止等待，单测 `SmtpSenderTest::testStartTlsHandshakeStopsAtDeadline` 对只建 TCP、不回握手的本机端口断言整封截止与步骤截止两种情形都在 0.4 秒结束）；`send_exception` 只记「SMTP 阶段 + 归一化原因 + 数值应答码」（如 `SMTP 连接失败：服务器拒绝连接`、`SMTP 投递超时（3000 毫秒）`），不含服务端回复原文；只实现 LOGIN、PLAIN 两种认证；EHLO 的扩展名同 Java 不分大小写（RFC 5321 第 2.4 节；同一标签提交 `providers/smtp/src/main/java/org/eclipse/angus/mail/smtp/SMTPTransport.java`（SHA-256 `07bd6631…d3b7`）第 1713 行以 `toUpperCase(Locale.ENGLISH)` 存键、第 2588～2604 行 `supportsExtension`、`getExtensionParameter` 同样转大写查；2026-12-15 修，原先按原样大写匹配，服务端写成 `starttls`、`auth` 时会跳过 STARTTLS 或认证，复核 ff77daf）：账号开了 STARTTLS 时小写声明照常升级、升级后重新 EHLO 再认证，没开时不升级（单测 `SmtpSenderTest::testLowerCaseStartTlsFollowsConfiguredTlsPath` 经本机假 SMTP 进程的真实 TLS 握手）；AUTH 的机制名同样不分大小写（RFC 4954）；应答单行不超过 1 MiB（换行落在后一块时同样检查）、一条应答不超过 1000 行且累计 1 MiB（含各行换行），超出按应答无法解析（Java 不限，单测 `SmtpDeadlineTest::testReplySizeLimits`：1001 行、单行超限、三行各 400 KiB 拒绝，恰好 1000 行、累计恰好 1 MiB 照常）；`Message-ID` 为 `<32 位十六进制@本机名>`；MIME 结构与编码字不逐字节对照 JavaMail（编码字一律 B 编码，折行位置照 Java）；发件人名称直接与账号邮箱组成地址。PHP 另有：投递在同一 FPM 进程响应之后执行（第 9 节），没有 Go 停止服务时的等待与取消，FPM 进程被终止时日志停在 INIT；TLS 握手的失败按 OpenSSL 的警告文本归类（证书链或主机名校验失败为「服务器证书校验失败」，超时为超时，其余为「TLS 握手失败」，握手中途连接被关闭也归为后者，Go 为「连接被服务器关闭」）。Jsoup 规则的唯一已知差异同 Go：非法 UTF-8 字节按 U+FFFD（正文来自 JSON 解码，请求里不会出现）。
- 定时任务管理（2026-12-15）：`trigger`、`sync` 经 Channel 交给独立的调度进程、收到回执才返回 true；Channel 不通、3 秒内没有回执或调度进程拒绝时返回 500（Java、Go 在进程内直接执行，没有这种状态）；回执表示已排队，不等执行结果。没有回执时结果未知：调度进程没在运行时不会执行，卡住或回执丢失时之后仍会执行，文案按第 3 节区分「没有发出」「结果未知」，不说失败。库里的变更（创建、修改、暂停、恢复、删除）等一个对账间隔才生效（默认 1 秒，Java 在请求里同步改 Quartz）。同处理器正在执行时手动触发排队，可能延迟到占用结束。直接写库或经 update-status 开启的未登记处理器任务对账不调度（只有 `sync` 会）。执行进程的停止为 10 秒宽限加 3 秒后 SIGKILL。失败结果在根因消息为空时是「短类名: 」（Java 的 null 消息写成「短类名: null」，PHP 的异常消息没有 null）。处理器名并发创建由命名锁串行（Java 靠 Quartz 的 JobKey）；修改时处理器名改成其它未删除任务在用的名字报 1_001_001_001（Java 不校验，同 Go、Rust）；创建时表达式不再触发或请求里是负数编号时按系统异常整体回滚、不留行；`handlerName` 查重取第一行（Java `selectOne` 在库里已有多行同名时报系统异常，同 Go）；`get_next_times` 的 `count` 缺省 5、上限 10000（Java 不限，同 Go）；执行日志分页的 `beginTime`、`endTime` 全空白按 null、有文本不去空白、格式不符报 400（同 Go）。只登记 infra 的三个清理处理器，`tokenCleanJob`、`demoJob` 报 1_001_001_006；Java 的 1_001_001_007（Bean 类型不对）在 PHP 里不会出现。暂停后再开启不补跑错过的触发，同 Go（E2E `test_php_job_schedule` 的调度进程停止、重启用例验证不补跑）。
- Hutool 空白（`Validation::isHutoolBlank`，2026-12-15 修）：补上 `CharUtil.isBlankChar` 里的 U+200C（原先漏掉，同 Go `hutool.IsBlankChar`）；影响 `TimestampLocalDateTimeDeserializer` 的空白判断与用户、邮件里按 Hutool 空白判断的地方，单测 `MailRulesTest::testSplitMails`。
- JSON 请求体只解析根值，其后的内容忽略（同 Jackson 默认的 `FAIL_ON_TRAILING_TOKENS` 关闭、Go `json.Decoder`），`JsonBody::firstRootValue` 按括号与字符串配对截取；根值没有配对完整时仍按语法错误（系统异常）。E2E `test_auth_regressions.LoginJSONTest`。标量根值（2026-12-15 修，独立验收 770b07a 的十组里 `null {}`、`true {}`、`7 {}`、`"sample" {}` 四组原先是系统异常）照 Jackson 2.21.4 只读第一个记号：`null` 之后任何内容都报 request body 缺失，其它标量报「请求参数类型错误」；只含 U+0020 及以下字符的字符串报「请求参数类型错误:」（InvalidFormatException，值为空串）；根层数字之后不是空格、制表、回车、换行，字面量之后是字母、数字、`_`、DEL 或非 ASCII 字节时 Jackson 报语法错误，PHP 同样系统异常。依据是 Jackson 实跑的 81 组判定（`tests/fixtures/framework/web/jackson_root/`，单测 `JsonBodyTest::testRootValueMatchesJackson`），E2E `e2e/php/test_php_json_root.py` 经 Nginx、FPM 断言那十组与 9 组补充。容器起始记号先于语法错误（2026-12-15 修，36a646b 范围外）：Jackson 边读边绑定，根是 `[` 时在起始记号上报「请求参数类型错误」（残缺的数组同样），成员值以 `{`、`[` 开始而目标类型不收（如 String）时报「请求参数类型错误:字段」，都在其后的语法错误之前；之前完整的成员先按顺序转换。修前 PHP 实跑 16 组里 9 组是系统异常（根 `[`、`["sample"`、`[{}` 与 6 组成员容器），Java 证据为 MockMvc 走真实 AuthController 与 GlobalExceptionHandler（`output/php-json-container.r1/`）。实现：`json_decode` 失败时 `IncompleteJsonObject::recover` 扫描根对象的成员，保留出错前完整的成员与正在读的容器成员；DTO 绑定读取成员只有一个入口 `JsonBody::eachMember`（`JsonBody::bind` 与自行转换嵌套结构的 `CodegenUpdateReqVO` 共用，2026-12-15 按 f12cbfe 复核收拢，原先 codegen 自己维护第二条读取路径；共用契约单测 `JsonBodyTest::testBindAndCodegenShareMemberContract`），依次交出、转换、判定，都通过时抛原语法错误。只有 HTTP 请求体（`HttpRequest::jsonBody`）会拿到残缺对象，读库里的 JSON 用 `JsonBody::decode(..., recover: false)` 直接按语法错误（文件配置）。`IncompleteJsonObject` 继承 stdClass 是为了不改 DTO 的 `fromJson(\stdClass)` 签名：读、判断、写属性都抛原语法错误，但 `get_object_vars`、`property_exists`、遍历看到空对象，所以请求体成员只能经 `eachMember` / `bind` 读取。单测 `IncompleteJsonObjectTest`，E2E `test_php_json_root.LoginJsonRootTest::test_container_mismatch_before_syntax_error`（16 组）。成员的转换按请求体里的先后（2026-12-15 修，独立验收 f12cbfe：Java 9be291b8 MockMvc 对 `{"password":{…},"username":[…]}` 报 password，PHP 原先按 VO 字段声明顺序报 username；`JsonBody::bind` 与残缺请求体的转换改按文档顺序，单测 `JsonBodyTest::testFirstConversionErrorFollowsDocumentOrder`、E2E `test_php_json_root` 的 JAVA_MEMBER_ORDER）。「按文档顺序」的范围：只对成员互不重名的 JSON 对象成立（正常请求体由前端 JSON.stringify 生成，不会重名）。同名成员只转换最后一个（json_decode 只留最后的值、位置在第一次出现处，残缺扫描相同；Jackson 逐个转换，前面的值转换失败时 Java 先报），已知差异，只出现在重名的请求体上。已知局限：正在读的容器只看起始记号，容器里已读出的成员（如 `{"menuIds":["abc",`）不逐个转换，PHP 报语法错误，Jackson 应先报该元素的转换错误（未实跑）；只出现在本身有语法错误的请求体上，两边都失败，差在先报哪个错误。已知差异：字符串里落单的 UTF-16 代理（如 `"\ud800"`）Jackson 照收，json_decode 拒绝、按系统异常（根值与成员相同）。

System / Infra 第一组里与 Java 同源的边界（行为与 Java 相同，不是 PHP 的增强，不据此声称更强的保证）：

- 删除套餐：存在、是否被租户使用的检查与逻辑删除不在一个事务里，与 Java 相同。已确认的一致性增强（上面「一致性增强同 Go」）只覆盖角色菜单分配、建改租户、改套餐，不含删除套餐；检查与删除之间新建的租户仍可能引用被删除的套餐。
- 角色菜单分配的套餐共享锁只让「授权」与「改套餐」互相串行；同一角色的两个授权请求之间仍各自读差集再写，差集竞争没有消除，与 Java 相同。
- 自定义部门数据范围：写入（`update-role-data-scope`）拒绝 null 成员，读取略过历史 null。读取一侧不是同源行为，是上面「JSON 集合里的 null 成员」记录的差异（Java 拆箱 NPE）。
- 更新用户：校验关闭数据权限，`updateById` 受数据权限过滤，岗位关联（`updateUserPost`）与日志不受。范围外的用户主行不变，但岗位关联照请求改变、「更新用户」日志照写，与 Java 相同；PHP 不声称关联已随主行隔离（E2E `test_php_review_fixes.UserRelationBoundaryTest`）。

WS/SSE 样板已实现、已验证的差异：

- 网关每隔 `YUDAO_PUSH_RECHECK_INTERVAL`（默认 25 秒）用建连时的令牌复核一次，令牌失效（登出、过期、刷新后作废）时 WebSocket 以 4401 `TOKEN_INVALID` 关闭、SSE 发 `close` TOKEN_INVALID 后结束；复核时数据库或 Redis 故障只记警告、保留连接。Java 的 WebSocket 只在握手时校验，SSE 只在心跳时检查令牌到期时间（`/infra/ws`、`/infra/sse/connect`）。登出两条已实测；禁用、删除用户还没有复核（只查令牌）。
- WebSocket 入站消息上限 64 KiB（超过以 1009 关闭），每条连接的发送缓冲超过 1 MiB 时断开；Java 用 Tomcat 默认缓冲与 `ConcurrentWebSocketSessionDecorator`（5 秒、100 KB）。都没有实测。
- SSE 关闭时，已登录访问 `/infra/sse/connect`、`/infra/sse/close` 由网关直接返回 404，不经过切换租户（`visit-tenant-id`）的权限校验。

下面是已选定、待实现后验证的做法，验证后在这里补上影响的接口：

- 首版不实现 Java 的权限、角色和部门子树缓存，每次查库。
- 调度停机期间错过的触发直接跳过，Java 默认补跑一次。集群模式的认领语义见 Go 第 9 节。
- 操作日志在事务提交后才入队。Java 在方法返回后立即异步写入，外层事务随后回滚时日志可能已经写入。
- 多个字段同时校验失败时按规则声明顺序取第一个（第 4 节），Java 不保证顺序。
- 验证码的一级挑战与二级票据都用 `GETDEL` 原子取出（第 8 节），Java AJ-Captcha 先读后删，并发下可能多次通过。
- WebSocket 与 SSE 连接在用户禁用、删除后由服务端断开（第 9 节，照 Rust 第 9 节）；令牌失效的部分已实现，见上。
