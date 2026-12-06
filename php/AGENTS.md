# PHP 实现约定

继承[根规范](../AGENTS.md)，这里只写 PHP 的做法。契约基线、线格式、租户、事务、测试与运行证据以根规范为准；令牌、提交后副作用这类已在 Rust、Go 确认过的家族约定，以 [Rust 规范](../rust/AGENTS.md)和 [Go 规范](../go/AGENTS.md)的对应章节为准，本文件只写 PHP 的落点和要额外防的坑。

## 1. 现状

- 2026-12-06 按用户「六种语言同时开工」的要求开工（取代下面「开工条件」里的按需立项）。已完成第一条纵切：PHP-FPM + MySQL + Redis 上的租户查名、登录前租户接口、登录、权限信息、刷新、登出，以及自实现的三种验证码。第二步完成单机 WS/SSE 投递样板（同日）：`php think yudao:gateway` 一个 Workerman 主进程下起 Channel 服务与网关 Worker（单进程，WS、SSE 共用），承载 `/infra/ws`、`/infra/sse/connect`、`/infra/sse/close`；FPM 上的 `/admin-api/infra/sse/get-config`、`send-demo` 经 Channel 短连接把消息交给网关。调度进程控制链路样板还没有做。
  - 实跑：单测 `unit` 套件；真库集成 `integration` 套件（本轮专用 MySQL 8.4、Redis 7.4）；HTTP E2E 经 nginx → 三个 FPM 容器（三种验证码各一）与网关容器，跑 `e2e/go` 的租户、登录、验证码、WebSocket、SSE 共用用例与 `e2e/php` 的路由加固、推送网关用例，SSE 关闭、开启各一轮。数量与命令见第 11 节，逐轮证据在 `output/family-six-languages.2tS6Q9/php-*`。
  - 推送已覆盖：真实 FPM → Channel → 网关 → nginx → 客户端；握手各分支、令牌参数与请求头、刷新令牌、两租户隔离、单发与群发、clientId 顶替（WS 4001、SSE REPLACED）、SSE 关闭接口、心跳、登出后 WS 4401 与 SSE TOKEN_INVALID。
  - 推送没有覆盖：Channel 不可用时 FPM 的发布失败路径、网关停机时的 SHUTDOWN、SSE 30 分钟上限、发送缓冲满时断开、禁用用户（复核只查令牌）、数据库或 Redis 故障时保留连接、多 Worker 与多实例、业务写入后的提交后推送（通知公告还没实现）。
  - 没有跑：PostgreSQL、Vue3 浏览器、`e2e/go` 其余用例（用户、角色、文件、通知公告等模块还没实现）、`YUDAO_CAPTCHA_ENABLE=false` 一轮。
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
| 进程间通道 | Workerman Channel：提交事务的进程（FPM，或运行定时任务处理器的执行进程）把业务事件直接发给网关；是否兼作 FPM 到调度进程的手动触发命令（需另加应用层回执），开工时定（第 3 节） | FPM 到网关的业务事件，提交、回滚的派发时机已由独立样板验证（第 1 节）；执行进程方向、控制命令与回执、鉴权、多 Worker、重连等未覆盖 |
| Redis | phpredis 扩展 | 常驻进程断线重连 |
| 令牌 | `random_bytes` 按 v4 生成或 ramsey/uuid；密码用 `password_hash` / `password_verify` | `$2y$` 与 Java `$2a$` 互认 |
| 调度 | Workerman 进程内调度；Cron 解析库待定 | Quartz 语法与 Java 样本对照 |
| 验证码 | 服务端自实现，GD 出图 | — |
| 文件 | Flysystem（本地、S3、FTP、SFTP 适配器），预签名用 S3 SDK | — |
| 日志 | Monolog | — |
| 接口文档 | swagger-php 属性生成 OpenAPI 3 | 在 ThinkPHP 下的用法 |
| 测试 | PHPUnit、PHPStan、代码风格检查；FPM 上的 HTTP 接口测试与 Workerman 网关、调度进程的常驻进程测试分开写 | FPM 接口测试经真实 FPM 还是框架内模拟请求；网关和调度进程起真实进程测的方式 |
| 代码生成 | 原生 PHP 模板加输出缓冲（P2） | 生成物通过检查 |

Laravel 保留为框架备选，Webman 保留为常驻 HTTP 备选，换用要问用户。没有选定的依赖见第 12 节。

## 3. 进程布局、目录与依赖方向

进程布局（单节点）：

- PHP-FPM 经 `public/index.php` 处理 `/admin-api` 的 HTTP 请求。
- 一个独立的调度进程，用 `think` 命令启动，只做时钟、认领和续租，认领到的执行（Cron 触发和手动触发）交给执行进程。每个实例最多一个，本地模式下整个部署只起一个。处理器可能长时间阻塞，放到单独的执行进程里运行（Workerman 子进程或按次拉起的进程，建仓时定），时钟和续租不被处理器阻塞（Go 第 9 节「两种模式共用的执行约束」）。处理器的业务事务在执行进程里开启和提交，提交后产生的推送由执行进程自己经 Channel 发给网关（规则同第 7 节），不经调度进程转发；调度进程本身不跑业务事务，不发业务事件。
- 后台增删改任务、暂停恢复和手动触发都由 FPM 接收，再交给调度进程：
  - 任务定义的增删改、启停由 FPM 写 `infra_job`，调度进程经变更通知或短周期对账 `infra_job` 得知。
  - 手动触发不改 `infra_job`，也不推进 Cron 水位，对账看不见它。FPM 要把它作为一条独立、可观察（能查到已送达或失败）的命令交给调度进程，HTTP 先返回，再由调度进程认领后交给执行进程。
  - 具体通道开工时定，由调度样板验证。候选是持久化的触发记录（调度进程读取并回写状态），或 Channel 控制消息。持久触发记录的存储形式、表结构和依赖都没有定；若最终需要新表，建表方案先单独请用户确认，确认后脚本放进仓库根 `sql/family/mysql/`、`sql/family/postgresql/`，由部署方显式安装，与 Go 第 9 节的 `family_job_lease` 同样处理：从 Java 复制的 SQL 保持原样，应用不自建表。Channel 本身只把消息交给发送缓冲、没有送达确认（第 1、7 节），用它就要加应用层回执（调度进程收到后回一条确认，FPM 或运维能查到已送达、超时或失败）。业务事件推送仍按第 7 节尽力交付，不加回执。推送样板只验证了 FPM 到网关的业务事件，不覆盖这条链路。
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
- 第一条纵切先实测：MySQL 的 PDO 位字段（`bit(1)`）读写、零值更新、时间列与时区。PostgreSQL 验收时实测显式读取 `<表名>_seq`、写入主键和事务回滚。主键生成和逻辑删除（查询显式加 `deleted = 0`，删除显式写 `deleted = 1`）都经 `framework/db` 的统一入口，各 Repository 不自己处理。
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
- 客户端断开分两条分支验收，都还没有实测，客户端断开是否会让 FPM 中止脚本也待实测：
  - 断开后处理照常跑完，或断开前事务已经提交：按正常提交验收，写入保留，提交后照常派发推送和成功的操作日志。
  - FPM 在提交之前真的中止了脚本并回滚：验收没有残留写入，没有派发推送和成功的操作日志。本规范不承诺 FPM 会自动回滚，以实测为准。
  - Java 在客户端断开时的行为也没有实测，不据此声称与 Java 一致。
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

- **调度**：任务生命周期、本地模式、执行约束（含手动触发）与集群模式按 Go 第 9 节「调度」「两种模式共用的执行约束」「集群模式」三条。PHP 在独立的 Workerman 调度进程里实现时钟循环、认领和续租，处理器在单独的执行进程里，控制链路见第 3 节，这几项都要用调度样板验证，推送样板不能代替。可借鉴 CRMEB、Niushop 的 workerman/crontab 进程管理。Cron 解析库待定：workerman/crontab 的文档只展示 6 字段秒级写法，没有列特殊字符；dragonmantank/cron-expression 支持 `?`、`L`、`W`、`#` 但只有 5 个字段、没有秒。可能要自己补秒字段和星期编号的转换，用 Java 生成的样本实测后再定。
- **推送**：真实 PHP-FPM 请求经 ThinkORM 写库，最外层确认提交成功后，由 Channel 把应用事件发给网关，网关向已连接的 WebSocket 和 SSE 客户端推送。派发时机已由独立样板证明（第 1 节）：事务进行中收不到，提交后两端收到同一事件，回滚和外层回滚都收不到。以下仍是设计，没有样板验证：握手用 `?token=`、按租户过滤、登出或禁用后断开、慢连接用有界缓冲，照 Rust 第 9 节；公告推送按 Java 的 `transport` 参数选择，两套连接分别验收。依赖里不放 MQ 的 SDK。Channel 只覆盖单机，多实例推送不在首版。
- **文件**：`FileClient` 接口，`storage` 取值和带 `@class` 的配置 JSON 照 Java。P0 先做 DB 和 LOCAL，上传设大小上限。外置存储的一致性照 Rust 第 7 节：先写对象再登记，登记失败补偿删除，删除幂等。S3、FTP、SFTP 用 Flysystem 的适配器，预签名地址另用 S3 的 SDK。是否进 P1、何时做，在 P1 开工前按 Rust 当时已验收的范围决定（用户已确认的做法），不是 P0、P1 的开工前提。
- **Excel**：候选是 PhpSpreadsheet 或 OpenSpout，没有选，何时做的决定方式同上。导入时任何一张工作表损坏都整体失败，解压有大小上限。
- **操作日志与 API 日志**：操作日志由 Service 用普通函数生成，最外层在提交成功后入队，不用属性加中间件（控制器层表达不了内层方法的日志）。API 访问日志用中间件，不改写原请求体，敏感字段按 Java `ApiAccessLogFilter#SANITIZE_KEYS` 递归脱敏，应用日志只记路径，不带查询串。应用日志用 Monolog。
- **地区与 IP**：数据文件用 Java 同版本的 `area.csv` 和 IPv4 v2 `ip2region.xdb`。官方 PHP binding 能否读 v2 文件没有核对，先用 Java 生成的样本回归，再决定用 binding 还是自己写读取。部门子树每次查库。
- **代码生成**（P2）：用原生 PHP 模板加输出缓冲，备选 Twig 或 Blade。先迁一套前端模板和 PHP 后端模板，生成物通过检查后再开放。

## 10. 测试

- 单测放在 `tests/Unit`，在 PHPUnit 配置里登记为 `unit` 测试套件，不连数据库。校验、数据范围计算、序列化、验证码判定这些纯逻辑在这里测。
- 真库集成测试放在 `tests/Integration`，登记为 `integration` 测试套件，连接专用的 MySQL 和 Redis。只读取显式提供的专用库连接配置，缺少时报错退出，不回退到其它库。只跑 `unit` 时不报告集成测试通过。数据库不用内存替身，不指向开发库或生产库。
- 覆盖要求同 Go 第 10 节：带租户的表至少一个两租户用例；数据范围覆盖五种取值；接口测试断言 HTTP 状态、`code` 和 `msg`，至少包含一个单字段校验失败和一个无权限；事务测试覆盖提交后才派发、回滚时没有成功日志和推送。另测常驻进程连续处理两个不同租户的任务或消息时互不串值。
- PostgreSQL 用例在 `integration` 套件里用单独的分组运行，汇报写明是否实跑。没有实跑记录不声明支持。
- E2E 按根规范第 6 节：共用的 HTTP 黑盒用例、断言和夹具在仓库根 `e2e/`（共用部分尚未抽出；PHP 只读引用 `e2e/go` 的租户、登录、验证码、WebSocket、SSE 用例，排除项在 `e2e/php/run_tests.py` 登记，名称失配时报错），`e2e/php/` 只放 FPM、网关、调度进程和代理的启动、就绪检查，以及 PHP 专属的用例或夹具，有需要时才建。每轮独立起库。服务和代理只监听 `127.0.0.1` 的随机端口，并输出实际地址。
- 汇报按四层分开写：单测、真库集成、HTTP E2E、Vue3 浏览器，每层写明实际连接的数据库和配置；推送和调度另写明是否经过了真实的 FPM、Channel 和网关进程。

## 11. 验收命令

工具链只在容器里运行，不用本机 PHP：镜像 `yudao-family-php:8.4` 由 `php/docker/php.Dockerfile` 构建（PHP 8.4 FPM、gd、pdo_mysql、pdo_pgsql、pcntl、phpredis 6.3），`php/bin/dev <命令>` 以当前用户在容器里执行，Composer 缓存放在 `php/var/`。

```bash
docker --context desktop-linux build -f php/docker/php.Dockerfile -t yudao-family-php:8.4 php/docker
php/bin/dev composer install
php/bin/dev composer check     # 依次：validate --strict、php-cs-fixer check（PER-CS 2.0）、
                               # phpstan（level 8）、deptrac（第 3 节的依赖方向）、phpunit --testsuite unit
```

真库集成与 HTTP E2E 用 `e2e/php/run.sh`，每轮新建专用网络、MySQL、Redis（随机库名、账号、密码，不映射端口），nginx 只绑 `127.0.0.1` 的随机端口：

```bash
e2e/php/run.sh --integration   # 先跑 integration 套件，再起三个 FPM、推送网关与 nginx 跑 HTTP 用例
e2e/php/run.sh --integration --skip-http   # 只跑集成套件
e2e/php/run.sh test_tenant     # 只跑指定模块（e2e/go 或 e2e/php 下）
# 推送两轮：SSE 关闭（默认）与开启；复核间隔调短才跑登出断开的用例
e2e/php/run.sh --server-env YUDAO_PUSH_RECHECK_INTERVAL=1s
e2e/php/run.sh --server-env YUDAO_SSE_ENABLE=true --server-env YUDAO_SSE_HEARTBEAT_INTERVAL=1s \
  --server-env YUDAO_PUSH_RECHECK_INTERVAL=1s
```

推送网关的配置：`YUDAO_SSE_ENABLE`（默认 false）、`YUDAO_SSE_HEARTBEAT_INTERVAL`（默认 25s）、`YUDAO_PUSH_RECHECK_INTERVAL`（凭据复核间隔，默认 25s）、`YUDAO_GATEWAY_LISTEN`（默认 `127.0.0.1:9502`）、`YUDAO_CHANNEL_LISTEN_HOST`（Channel 服务的监听地址，默认 `127.0.0.1`）；FPM 用 `YUDAO_CHANNEL_HOST`、`YUDAO_CHANNEL_PORT`（默认 `127.0.0.1:2206`）连 Channel。Channel 服务端用 `unserialize` 解析，端口只能在内部网络监听。

集成套件只读 `YUDAO_TEST_DATABASE_URL`、`YUDAO_TEST_REDIS_URL`，缺少时报错，不回退到其它库。不带 `--testsuite` 直接跑 PHPUnit 会连带集成套件。

每轮日志默认在 `e2e/php/target/runs/<run-id>/`（已忽略，`--log-dir` 可改），nginx 访问日志不记查询串。2026-12-06 实跑结果见 `output/family-six-languages.2tS6Q9/php-checkpoint.md`。

## 12. 首版范围与待定事项

- 试做（开工后第一步）：登录、一次 WebSocket 推送、一个定时任务，跑通 FPM、Channel、网关和调度进程。定时任务这一项就是调度样板：覆盖第 3 节的控制链路（后台改任务、手动触发送达调度进程），以及处理器阻塞时时钟和续租照常运行。
- P0：登录、刷新、登出、权限信息与菜单（第一条纵切，直接对着共用 E2E 的租户查询和登录两组），验证码（先关闭验证码打通登录，再接引擎），用户与个人资料、角色、菜单、授权、部门、岗位、字典、租户与套餐（创建租户在一个事务里），五种数据范围，参数配置，文件（DB、LOCAL），登录日志，用户与角色共 7 处操作日志。
- P1：API 访问与错误日志、通知公告与推送、站内信、Redis 监控、定时任务与执行日志、`/infra/ws` 与 `/infra/sse/connect` 长连接、`/infra/sse/close`。
- P2：地区与 IP、数据源配置、代码生成、邮件与短信、社交登录与 OAuth2 管理。
- P0 不含 S3、FTP、SFTP、Excel、邮件、短信、社交登录和 MQ 广播。外置存储与 Excel 在 P1 开工前按 Rust 当时已验收的范围决定是否纳入。
- 待定，实现到对应模块时再定，定了补进本文件：
  - 任务定义变更用通知还是短周期对账；手动触发命令的通道；处理器执行进程的形式。
  - Channel 在第 1 节未覆盖的项上（鉴权、多 Worker、重连等）不通过时，换用哪种通道要问用户。
  - Cron 解析库，取决于与 Java 样本的对照。
  - BCrypt 写入时用的前缀：读取已实测，`password_verify` 能校验 Java 写入的 `$2a$` 和 PHP 的 `$2y$`；写入到用户模块时再定。
  - 已定（2026-12-06）：令牌用 `random_bytes` 按 v4 生成后去掉连字符；代码风格用 php-cs-fixer（PER-CS 2.0）；依赖方向用 Deptrac；专用库连接配置用 `YUDAO_TEST_DATABASE_URL`、`YUDAO_TEST_REDIS_URL`。
  - IP 库的读取方式；Excel 库；浏览器 E2E 工具。

## 13. 与 Java 的差异

第一条纵切已实现、已验证的差异：

- 登录时绑定社交账号（`socialType` 等三个字段）不在本阶段：账号密码通过后返回 501「功能未实现/未开启」，与 Go 相同（`POST /admin-api/system/auth/login`）。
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
- 外置存储登记失败时补偿删除对象（第 9 节，照 Rust 第 7 节），Java 不补偿。
