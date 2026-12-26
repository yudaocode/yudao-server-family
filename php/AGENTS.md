# PHP 实现约定

继承[根规范](../AGENTS.md)，这里只写 PHP 的做法。契约基线、线格式、租户、事务、测试与运行证据以根规范为准；令牌、提交后副作用这类家族约定，以 [Rust 规范](../rust/AGENTS.md)和 [Go 规范](../go/AGENTS.md)的对应章节为准，本文件只写 PHP 的落点和要额外防的坑。E2E 规则见 [e2e/AGENTS.md](../e2e/AGENTS.md)，验收进度和未验项见 [e2e/进度.md](../e2e/进度.md)。

## 1. 范围与技术栈

- 范围是芋道 Java 后端的 System + Infra，固定基线见根 [README.md](../README.md)。独立运行，默认单节点（进程布局见第 3 节），前端先对接 Vue3 Element Plus。
- 主业务库默认 MySQL，另有 PostgreSQL 与 SQL Server 的适配，差异见第 13 节，各自验收到哪一层见 [e2e/进度.md](../e2e/进度.md)。声明支持某种数据库前，用同一批集成与 HTTP 用例在真库上跑通。
- PHP 8.4、ThinkPHP 8.1、ThinkORM 4、Workerman 4.2 与 Channel 1.2，依赖版本以 `composer.lock` 为准。
- 改动 `composer.json`、验收命令或 E2E 入口时，在同一次变更里更新本文件。

### 配置

FPM、调度进程、网关读同一组环境变量，由 `app/framework/config/YudaoConfig.php` 解析，格式不对时启动失败并指出变量名。跨实例推送的变量由 `app/framework/websocket/message_bus/PushBus.php` 读取。

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `YUDAO_DATABASE_URL` | 必填 | `mysql://`、`postgres://`（`postgresql://`）或 `sqlserver://`，格式为 `用户:密码@主机:端口/库名` |
| `YUDAO_REDIS_URL` | 必填 | `redis://:密码@主机:端口/库号` |
| `YUDAO_TIME_ZONE` | `Asia/Shanghai` | 时间换算与 Cron 使用的时区 |
| `YUDAO_LOG_LEVEL` | `info` | `debug`、`info`、`warn`、`error` |
| `YUDAO_ACCESS_LOG_ENABLE` | `true` | API 访问日志；错误日志没有开关 |
| `YUDAO_OPENAPI_ENABLE` | `false` | 接口文档 |
| `YUDAO_ENCRYPTOR_PASSWORD` | 同 Java | 数据源密码的 AES 密钥，16、24 或 32 字节 |
| `YUDAO_CAPTCHA_ENABLE` | `true` | 登录验证码 |
| `YUDAO_CAPTCHA_TYPE` | `blockPuzzle` | `blockPuzzle`、`clickWord`、`pictureWord` |
| `YUDAO_CAPTCHA_WATER_MARK` | `芋道源码` | 验证码水印 |
| `YUDAO_SMS_CODE_BEGIN`、`YUDAO_SMS_CODE_END` | `100000`、`999999` | 短信验证码范围，启动时校验 |
| `YUDAO_JOB_RECONCILE_INTERVAL` | `1s` | 调度进程对账 `infra_job` 的间隔 |
| `YUDAO_JOB_CLUSTER_ENABLE` | `false` | 定时任务集群模式 |
| `YUDAO_GATEWAY_LISTEN` | `127.0.0.1:9502` | 推送网关监听地址 |
| `YUDAO_CHANNEL_LISTEN_HOST` | `127.0.0.1` | Channel 服务的监听地址 |
| `YUDAO_CHANNEL_HOST`、`YUDAO_CHANNEL_PORT` | `127.0.0.1`、`2206` | FPM、执行进程连接 Channel 的地址 |
| `YUDAO_WEBSOCKET_ENABLE` | `true` | WebSocket |
| `YUDAO_SSE_ENABLE` | `false` | SSE |
| `YUDAO_SSE_HEARTBEAT_INTERVAL` | `25s` | SSE 心跳间隔 |
| `YUDAO_PUSH_RECHECK_INTERVAL` | `25s` | 长连接凭据的复核间隔 |
| `YUDAO_WEBSOCKET_SENDER_TYPE`、`YUDAO_SSE_SENDER_TYPE` | `local` | `local`、`redis`、`rabbitmq`、`kafka`、`rocketmq` |
| `YUDAO_RABBITMQ_URL`、`YUDAO_KAFKA_BOOTSTRAP_SERVERS`、`YUDAO_ROCKETMQ_NAME_SERVER` | 本机默认端口 | 选用对应的总线时设置 |
| `YUDAO_SOCIAL_API_BASE_OVERRIDE` | 空 | 只供测试，把社交平台请求改发到本机替身，生产不设 |

Channel 服务端用 `unserialize` 解析消息，端口只能在可信的内部网络监听。

## 2. 已确认的选型

| 方面 | 选择 | 说明 |
| --- | --- | --- |
| 运行时 | PHP 8.4、Composer | 工具链在容器里运行，见第 11 节 |
| HTTP | ThinkPHP 8.1 显式路由与中间件、ThinkValidate，PHP-FPM 承载 | 线格式见第 4 节 |
| 数据访问 | ThinkORM 4 查询构造器，显式传连接 | 见第 6 节 |
| 常驻进程 | Workerman：独立的调度进程和 WebSocket / SSE 网关 | 进程布局见第 3 节 |
| 进程间通道 | Workerman Channel：提交事务的进程（FPM，或运行定时任务处理器的执行进程）把业务事件直接发给网关；同时承载 FPM 到调度进程的控制命令（手动触发、同步） | 业务事件尽力交付；控制命令带应用层回执 |
| Redis | phpredis 扩展 | 常驻进程处理断线重连 |
| 令牌与密码 | `random_bytes` 按 v4 生成；`password_hash` / `password_verify` | 见第 8 节 |
| 调度 | Workerman 进程内调度；Cron 解析移植 Quartz 2.5.2（`app/framework/job/quartz/`） | 默认单节点，Redis 集群模式见第 9 节 |
| 验证码 | 服务端自实现，GD 出图 | 见第 8 节 |
| 文件 | FTP、SFTP 用 Flysystem 适配器；S3 的读写与预签名直接用 AWS SDK；LOCAL 自写 | S3 不用适配器的原因见第 13 节 |
| Excel | `app/framework/excel/` 自写 XLSX 读写与 CSV 读取，只用 zlib | 见第 9 节 |
| 日志 | Monolog | — |
| 接口文档 | swagger-php 属性生成 OpenAPI 3 | 见第 4 节 |
| 测试与检查 | PHPUnit、PHPStan、php-cs-fixer（PER-CS 2.0）、Deptrac | 见第 10、11 节 |
| 代码生成 | 原生 PHP 模板加输出缓冲 | 见第 9 节 |

Laravel 保留为框架备选，Webman 保留为常驻 HTTP 备选，换用要问用户。

## 3. 进程布局、目录与依赖方向

进程布局（单节点）：

- PHP-FPM 经 `public/index.php` 处理 `/admin-api`、`/app-api` 的 HTTP 请求。
- 调度进程用 `php think yudao:job` 启动，负责时钟、对账与派发。每个实例最多一个，本地模式下整个部署只起一个。
  - 处理器可能长时间阻塞，每次执行由调度进程用 `proc_open` 按数组命令另起 `php think yudao:job-run`：不经 shell，载荷 JSON 走 stdin，stdout、stderr 接调度进程的 stderr。时钟和对账不被处理器阻塞。
  - 处理器的业务事务在执行进程里开启和提交，提交后的推送由执行进程自己经 Channel 发给网关（规则同第 7 节）。调度进程不跑业务事务，不发业务事件。
- 网关用 `php think yudao:gateway` 启动（`app/command/GatewayCommand.php`），一个 Workerman 主进程下起 Channel 服务与网关 Worker。网关 Worker 只能有一个进程，WS、SSE 共用，本机会话都在这个进程里。它承载 `/infra/ws`、`/infra/sse/connect` 和 `/infra/sse/close`（关闭要找到本地会话），经 Channel 接收业务事件。
- Nginx 或等价代理提供同源入口：`/infra/ws`、`/infra/sse/connect`、`/infra/sse/close` 转给网关，其余（含 `/admin-api/infra/sse/get-config`、`/admin-api/infra/sse/send-demo`）转给 PHP-FPM。

后台对任务的操作由 FPM 接收，再交给调度进程：

- 任务定义的增删改、启停只写 `infra_job`，调度进程按 `YUDAO_JOB_RECONCILE_INTERVAL` 短周期对账得知。
- 手动触发不改 `infra_job`，也不推进 Cron 水位，对账看不见它；它和「同步」一起走 Channel 控制消息。请求频道是 `yudao:job:control`，每个请求一个回执频道 `yudao:job:ack:<requestId>`，数据是 JSON。
- FPM 先订阅回执频道再发布，最多等 3 秒。调度进程先把手动触发排进队列（同步先按库重建调度）再回执，不等执行结果。HTTP 收到回执才返回成功。
- 没有成功回执时返回 500，按 `JobControlClient` 的三种情况给文案，不笼统说成失败：
  - 请求帧没有完整写出：「命令没有发出」，可以重试。
  - 已经发出，但期限内没有回执或等待时连接断开：「结果未知」。调度进程没在运行时命令不会执行；它卡住或回执丢失时，命令之后仍会执行。命令不持久化、不去重，所以「执行一次」的文案请用户先看调度日志再决定是否重试；「同步」的文案只说明会按数据库重建各任务的调度，不承诺重复同步没有副作用。
  - 调度进程回执拒绝（正在停止）：没有生效。

```text
php/
├── composer.json
├── public/index.php        # ThinkPHP HTTP 入口
├── think                   # 调度、网关与工具命令入口
├── config/
├── route/                  # 显式路由：app.php 入口，system.php、infra.php 按模块登记权限码与免登录标记
├── deploy/                 # 部署方执行的脚本（PostgreSQL 序列校准）
├── docker/                 # 运行镜像与 php.ini
├── app/
│   ├── framework/          # 跨业务能力，按 Java starter 的子包分
│   │   ├── common/         # exception、pojo、enums（CommonStatus、UserType、Terminal、DateInterval）
│   │   └── websocket/      # workerman/（WS、SSE 共用的网关）、message_bus/channel/
│   ├── system/
│   │   ├── enums/          # 每个枚举一个文件；ErrorCode.php 单列，数值和文案与 Java ErrorCodeConstants 一致
│   │   └── permission/     # role/、menu/、grant/
│   ├── infra/
│   │   ├── enums/          # 同 system/enums/
│   │   └── api/            # 供 system 调用：参数配置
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

- 目录图只列有子目录约定的层，不是完整清单。
- framework 按能力分目录：apilog、captcha、common、config、datapermission、db、dict、excel、ip、job（含 quartz）、mq、operatelog、protection（限流、幂等）、redis、security、sse、tenant、web（json、binding、exception、middleware）、websocket（workerman、message_bus）。新目录用到时再建，不预建空目录。业务表、业务 DTO 和业务流程留在 system 或 infra。
- framework 需要业务能力时（令牌校验、权限判定、租户校验、字典、操作日志和 API 日志的写入），在 framework 定义接口，由 system 或 infra 实现，在 `app/provider.php` 的容器绑定里注入。`app/provider.php` 只做容器绑定。
- 邮件的本地事件直接使用 ThinkPHP 的 `think\Event` 和 `app/event.php`，不另建 MQ 包。
- 依赖方向由 Deptrac 检查，已纳入 `composer check`（第 11 节）。
- 不建 `database/migrations`，不预先建空文件或空层。方法名沿用 Java 方法名（camelCase），方便对照。

命名与放置：

- 枚举写成 final 类的类型化常量，取值直接进库、进接口、与 int 或 string 比较，不用 `->value`；`ARRAYS` 对应 Java ArrayValuable 的 `ARRAYS`（`@InEnum` 校验）。`SseCloseReason` 只在网关内部用，保留原生 backed enum。
- 根菜单编号是 `MenuDO::ID_ROOT`。`sms/`、`mail/` 的业务文件按 Java 包平铺；`file/client/` 放 FileClient、配置与各存储客户端；`codegen/meta/` 放表结构读取。
- PageParam 绑定 ThinkORM 分页，Responses 构造 `think\Response`，都留在 `framework/web/`。
- `route/app.php` 建 `/admin-api`、`/app-api` 两张表，按顺序调用同目录 `system.php`、`infra.php` 返回的登记函数，再合并登记。ThinkPHP 会加载 `route/` 下全部文件，模块文件只返回函数，不重复登记。
- 移植的库语义保留来源名，并限制使用范围：`framework/job/quartz/`（只供 framework/job 与 infra/job 的 Cron 计算）；`system/mail/jsoup/`、`mail/HutoolEmail.php`（只供 mail）；`sms/client/` 的 JavaLang、JavaMaps、HutoolJson、HutoolDate、JVal、JavaError、BigDec（只供 sms 模块）；`system/job/ConcurrentHashMapOrder.php`（只供 DemoJob）。
- 以下文件由脚本生成，不手改，重建命令写在各文件头：

| 生成物 | 命令（在仓库根执行，另有说明的除外） |
| --- | --- |
| `app/framework/job/quartz/JavaChars.php` | `python3 -I php/tests/tools/gen-quartz-javachars.py` |
| `app/system/mail/jsoup/EntityTable.php` | `php/tests/tools/gen-jsoup-entities.py "$(go env GOROOT)/src/html/entity.go"` |
| `app/framework/apilog/ApiRoutes.php` | 在 `php/` 下 `php think yudao:apilog-routes <Java 仓库根目录>`，Java 基线变化时重新生成 |

- `php/excel-compat/` 是 Excel 库的对照样例，依赖与主工程隔离，不进默认检查。

## 4. 路由、校验与线格式

- Controller 只做三件事：取参、调用 Service、包装响应。`think\Request`、`think\Response` 只出现在 Controller 和 `framework/web`。
- 统一 JSON 接口按根规范第 4 节返回 HTTP 200 加 `code` / `msg`，参数校验失败、未登录、无权限、业务异常和兜底异常由统一的异常处理转换。拒绝按发生的层次处理，不按成功响应的形式整类排除：
  - 认证、权限这一层先拒绝的，下载、导出和 SSE 也返回这套 JSON。例如未登录的 `/infra/sse/connect` 返回 HTTP 200 加 `code` 401，网关里的鉴权拒绝也要写出同样的响应。
  - 进入处理函数之后，按 Java 该处理函数的实际状态码和内容类型返回：`SseController#connect` 里用户上下文不完整是 HTTP 401，`clientId` 不合法是 400，首帧发送或注册失败是 503，都是空响应体。下载读取失败、路由边界的错误同样照 Java 实际行为。
  - `/infra/ws` 在 Java 的安全管线里放行，未登录由握手拦截器拒绝。各分支按 Java 握手的实际响应逐一对照，不从 SSE 的结果推导。
- 校验用 ThinkValidate，文案取自 Java VO 的注解。失败时 `msg` 是「请求参数不正确:」加首个字段的文案，多个字段同时违规时按规则声明顺序取第一个；Java 不保证这个顺序，共用 E2E 只断言单字段失败。
- 查询参数从原始 `QUERY_STRING` 自己解析，不用 `$_GET` 及以它为来源的框架取参：PHP 会把参数名里的点号和空格改成下划线，Vue3 qs `allowDots` 发出的点号写法就丢了。解析器支持点号写法和 `ids[0]=1` 形式的数组，并限制参数个数、数组下标与嵌套深度。
- `multipart/form-data` 由框架自己解析（`framework/web/binding/MultipartForm`、`MultipartReader`、`MultipartDisposition`，规则同 Go 第 4 节）：
  - `php/docker/php.ini` 设 `enable_post_data_reading = Off`，`php://input` 保留原文。必须放在 php.ini 或 FPM 池配置，`.user.ini` 在 SAPI 读取请求体之后才生效。没有关闭，或 PHP 已经解析过（`$_POST`、`$_FILES` 有内容）时，multipart 请求按系统异常拒绝，不把空正文当合法请求。
  - Content-Type 以 `multipart/form-data` 开头（不区分大小写）就对任何方法解析。boundary 严格取，带 `*` 的 RFC 2231 参数名不认（Go 会解码取用）。
  - 上限：整包 32 MiB（声明的 Content-Length 超过时不读正文）、每部件 16 MiB、表单部件 50、部件头 512 字节（原始字节，从分隔行的下一行算起，含结尾空行）、文本字段合计 2 MiB。超限返回 400「上传文件过大，请调整后重试」，其它格式错误按系统异常，错误只用固定分类，不带请求原文。
  - 字符集只支持 UTF-8、ISO-8859-1、US-ASCII，GBK 等保留原值。
  - 解析失败在 401 与租户守卫之后、404、405 与切换租户校验之前报错（`WebSecurity::checkMultipart`），失败时没有请求体参数。
  - 部件内容留在内存里，不落临时文件。
- 标量转换按字段目标类型，以固定 Java DTO 的实际字段和 Jackson 2.21.4 的默认行为对照，不按类型大类推断：
  - 空串：`String` 字段保持空串；`Long` 字段视为 null；`Set<Long>` 字段报「请求参数类型错误」，不转 null；`byte[]`、`char[]` 得到空数组；`Object` 与 `Map<String, Object>` 的值原样保留空串。其它类型按实际字段和反序列化器逐个对照。
  - 数字和布尔与字符串互转：字符串字段收到数字或布尔转成字符串，数值、布尔字段收到对应的字符串转成该类型。
  - 不照搬 Rust `parse_json_body` 对可空集合的放宽。
- 请求体成员只经 `JsonBody::eachMember` / `bind` 读取，不直接遍历 `json_decode` 的结果。读库里的 JSON 用 `JsonBody::decode(..., recover: false)`，直接按语法错误处理。
- 线格式放在统一的响应函数里，各 Controller 不各写一套：
  - 整数是 64 位，按根规范第 4 节的边界输出数字或字符串。
  - PDO 可能把数字列读成字符串，在数据层或响应函数里统一转成数字，不在各处零散 `intval`。
  - 空数组 `json_encode` 出来是 `[]`，Java 的空对象是 `{}`：列表和映射分清，映射为空时显式输出对象。
  - 空值照常输出 `null`。时间输出毫秒时间戳并使用显式配置的时区。`json_encode` 带 `JSON_THROW_ON_ERROR`，中文不转义。
- 每条路由登记 Java 的权限码，字符串与 `@PreAuthorize` 一致，由中间件判定：菜单查不到就拒绝，`super_admin` 放行，免登录的接口显式标出。
- 接口文档用 swagger-php，跨语言只比路径、方法、参数位置和鉴权。JSON 请求体标 `#[RequestVO]`，字段取自 VO 的 `TYPES`；响应标 `#[ResponseVO]`，字段取自响应方法 `@return` 的数组形状（`array{id: int, …}`，由 PHPStan 核对与实现一致），导出与下载只写 `mediaType`。单测要求每个接口都有响应结构。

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
- 主键生成、审计字段和逻辑删除（查询显式加 `deleted = 0`，删除显式写 `deleted = 1`）都经 `framework/db` 的统一入口，各 Repository 不自己处理。`create_time`、`update_time`、`creator`、`updater` 由应用写入。
- 租户按根规范第 5 节和 Go 第 6 节：Repository 方法必须有租户作用域参数，从 `framework/tenant` 的入口取已经加好条件的查询。不用全局 Scope，它覆盖不到联表里的其它表和原生 SQL。
- 每个业务模块一份忽略租户的表清单，对应 Java 的 `@TenantIgnore` 实体，逐项写依据。临时忽略租户显式构造并写明原因。
- 数据范围只在 `system_users`、`system_dept` 两个 Repository 里显式拼条件，规则同 Go 第 6 节，不用全局 Scope 改写。缺少登录用户上下文时拒绝请求，关闭数据范围用显式参数并写明原因。
- 业务 SQL 留在所属功能的 Repository 里。`framework/db` 只放与业务表无关的方言辅助。

## 7. 事务与提交后的副作用

- 语义同 Go 第 7 节：最外层 Service 在一个连接上开启事务，把同一个连接作为参数传给内层 Service 和 Repository，任一步失败整体回滚。Java 方法指定了隔离级别时沿用。
- 内层 Service 不自己开启事务：ThinkORM 在已有事务里再开启会变成保存点，家族不用保存点。
- 不用 ORM 的提交后回调（afterCommit 一类）派发副作用。
- 确认提交成功后，最外层 Service 直接清理相关缓存，再派发成功的操作日志和本次写入产生的推送。回滚或提交结果不确定时不派发。不建提交后队列和 outbox。
- 推送经 Channel 发给网关，只由最外层 Service 在提交成功后发出，内层 Service 不发布。
- Channel 不可用时提交已经生效，发布失败只记录日志，接口照常返回，属于尽力交付。发布成功只说明消息交给了内核发送缓冲，没有送达确认。
- 客户端断开按两条分支处理：
  - 断开后处理照常跑完，或断开前事务已经提交：写入保留，提交后照常派发推送和成功的操作日志。
  - FPM 在提交之前真的中止了脚本并回滚：没有残留写入，没有派发推送和成功的操作日志。本规范不承诺 FPM 会自动回滚，以实测为准。
  - nginx 转发到 FPM 时，等锁期间断开的请求不会中止脚本，放行后照常提交，属于第一条分支。短信验证码签发的断开用例取自 Java 实跑（`e2e/tests/test_system_sms.py`），结果相同。
- 权限撤销和令牌失效以数据库为准，查询失败时拒绝授权。日志和在线推送尽力交付，进程崩溃时可能丢失。

## 8. 认证、缓存与验证码

- 令牌是 32 位小写十六进制，用 `random_bytes` 按 v4 规则生成后去掉连字符。表、Redis 键和租户语义按 Rust 第 9 节：按令牌值识别是全局的，刷新、登出只在令牌所属租户内进行，签发与撤销按同一顺序加行锁。不用 JWT 或 Sanctum，中间件直接查令牌。
- 密码用 `password_hash` / `password_verify`，cost 10（Java 默认 4，只影响计算耗时），与 Java 双向互认。PHP 生成的 `$2y$` 前缀统一写成 Java 的 `$2a$`，读取兼容 `$2a$`、`$2y$`、`$2b$`。没有实现 Java 的 mock 登录。
- Redis 用 phpredis。键名、TTL 和租户后缀照 Java。一次性消费用 `GETDEL`。
- 验证码按家族做法：
  - 支持 `blockPuzzle`、`clickWord`、`pictureWord` 三种模式，一次部署配置一种。键格式与 Java 一致。
  - 服务端逻辑在 `framework/captcha` 自实现：挑战生成、距离或坐标判定、过期、一二级票据的原子消费和登录时的二次校验。`pictureWord` 按 Java 的 `PictureWordCaptchaServiceImpl`。不用 ThinkCaptcha、gregwar/captcha 一类的字符验证码，也不直接依赖 fastknife/ajcaptcha。
  - 第三方依赖只用于通用的图像合成和字体渲染，用 GD 扩展。字体随包内嵌并附许可。
  - 验收覆盖三种模式的获取、校验、登录二次校验，以及失败、过期和重复提交，连接真实 Redis，并与 Vue3 的三种组件联调。

## 9. 调度、推送、文件与日志

### 调度

任务生命周期、本地模式与集群协议按 Go 第 9 节，默认单节点本地调度。处理器忙时到点的处理与 Go 不同，见下文「调度进程」。

Cron 解析：

- `app/framework/job/quartz/` 移植 Quartz 2.5.2 `CronExpression`（Apache-2.0，`LICENSE` 为许可全文，`NOTICE` 写明原版权、改写声明与分发要求）。不采用 workerman/crontab、dragonmantank/cron-expression，它们不接受 Java 可用的表达式。
- 行为与 Go 第 9 节一致：名称后多余字符被忽略、99/98 标记、Unicode 数字、`toUpperCase(Locale.US)` 的特殊大小写、int 按 32 位回绕、`MAX_YEAR` 为当年加 100、64 KiB 长度上限、整个表达式展开合计 2^20 次上限、年份大于 2999 记为哨兵。`JavaCalendar` 模拟宽松 `GregorianCalendar` 的墙上时间换算，时区切换取自 PHP 自带时区库，因此与 JDK 时区库版本不同的时区可能有偏差。
- 非法表达式抛 `InvalidCronException`（「CRON 表达式不正确」，Quartz 原因在 `getReason()`）；计算时 Java 的运行时异常抛 `CronComputeException`；没有下一次触发返回 null。`nextTimes` 对应 `CronUtils#getNextTimes`。
- 改动解析器后跑 `tests/Unit/framework/job/CronExpressionTest.php`，它逐条重放 Quartz 实跑样本。

任务管理（`app/infra/job/`）：

- 实现 `/infra/job/*` 与 `/infra/job-log/*`，校验顺序、错误码和权限照 Java `JobServiceImpl`、`JobController`。FPM 只写 `infra_job`：创建直接以开启状态写入，`update-status`、`delete` 只改库，由调度进程按库对齐。`trigger`（先校验任务存在）与 `sync` 走第 3 节的控制通道。
- 处理器名并发：Java 靠 Quartz 的 JobKey 挡住后到的同名创建，PHP 用命名锁串行「查重、写库、提交」，创建和修改走同一把锁（`JobRepository::lockHandlerName`，经 `framework/db/NamedLock`，最多等 10 秒）。写入已提交、只是释放失败时照常返回，记一条警告，锁随连接关闭释放；写入本身失败时只抛原异常。
- OceanBase 的同名锁首次并发申请可能分到不同的锁编号，改用任务表自己的主键行锁（`JobRepository::lockHandlerRow`）：在 READ COMMITTED 事务里插入由处理器名算出的负数编号并随即删除，同名的另一个事务在插入处等待。
- 修改在取锁后才读取任务，用当时的处理器名决定是否查重。

调度进程（`JobCommand`、`JobSchedulerRuntime`）：

- 单个 Workerman 进程，每 0.1 秒 tick。决策都在 `framework/job/JobScheduler`，它不读时钟、不起进程，由单测覆盖。
- 同一处理器（Java 的 JobKey，`@DisallowConcurrentExecution`）同一时刻只有一个执行。Cron 到点时处理器仍在执行（含重试），跳过本次触发并记日志；Go、Node.js 会在执行结束后补上，PHP 不补。
- 手动触发排队，处理器空闲后按先后开始，同一批里先于 Cron 触发。删除任务取消它排队中的手动触发，暂停不取消。
- 已到期的任务从当前时刻起算下一次，错过的触发不补跑；Cron 耗尽或计算出错时移出调度。

对账（`JobReconciler`）：

- 启动时按「从现在起」调度已登记处理器的开启任务，之后按行签名只处理变化的行。
- 新增或变化行的首次触发照 Quartz（`FirstFire`）：`update_time` 距今 0～10 秒时取 `nextValidTimeAfter(update_time − 1 秒)`，已过则立即触发一次，否则取现在之后的下一个时刻。
- 处理器未登记的开启任务只可能来自直接写库，对账不调度，只有 `sync` 会按 Java 全量重建，触发时写失败日志。

集群模式（`YUDAO_JOB_CLUSTER_ENABLE=true`）：

- 同一部署共用数据库和 Redis。调度进程通过 `app/framework/job/JobLease.php` 和同目录 `claim.lua`、`owner.lua` 执行 Go 第 9 节协议。拿锁后复核任务：计划触发按库里的最新定义执行，已暂停、换了处理器或新表达式这一刻不触发时跳过。
- 令牌经标准输入传给执行进程，每次尝试前再续租。手动触发经 Channel 发送，共用频道时用 `job:trigger:<requestId>` 去重 30 秒。Redis 故障时不降级为无锁执行，副作用仍需业务幂等。
- 续租（`JobLeaseKeeper`）：锁 30 秒，每 10 秒续一次。Redis 答复锁已不在时马上终止执行进程。Redis 出错时每秒重试，剩余租期不足 10 秒仍未确认就按失锁处理。终止先发 SIGTERM，超过宽限再 SIGKILL。执行进程在尝试前遇到 Redis 出错时，隔 1 秒共试 5 次，仍不能确认就不运行处理器。
- 认领窗口：计划时刻晚于 Redis 时间为 `early`，早于 5 秒以上为 `expired`，两者都不写 `:last`。`early` 每 100 毫秒、Redis 出错每 1 秒重试，都只在计划时刻后的 5 秒内，之后跳过并记警告。手动触发遇到锁被占用或 Redis 出错时留在队首、每秒重试，Redis 持续出错 30 秒后放弃并记日志。

执行进程（`JobRunCommand`、`JobExecutor`，照 Java `JobHandlerInvoker`）：

- 每次尝试先写一条运行中的执行日志（`execute_index` 等于尝试序号），再运行处理器，最后写结果。写日志失败时不运行处理器。
- 失败结果是根因的「短类名: 消息」（`RootCauseMessage`）。未登记处理器为 `NoSuchBeanDefinitionException: No bean named 'x' available`。
- Cron 触发按 `retry_count`、`retry_interval`（毫秒）重试；手动触发不重试、不推进 Cron 水位。

停止：

- 调度进程收到 SIGTERM、SIGINT、SIGQUIT 后不再触发、不再开始执行，排队的手动触发丢弃。对执行进程先发 SIGUSR1（不再开始新的尝试，重试等待结束），等 10 秒再 SIGTERM（处理器运行中抛 `JobTerminatedException`，结果记为失败），再等 3 秒 SIGKILL（`JobProcessSupervisor`）。
- 被 SIGKILL 的执行进程不再写结果，那次的执行日志停在运行中。
- SIGQUIT 是 PHP 镜像默认的 StopSignal，也是 Workerman 的优雅停止，要等连接数归零才退出，而 Channel 客户端断开后会自动重连。所以停止流程结束后工作进程直接退出，不要改回等连接归零。
- 前台运行时 Workerman 主进程收到信号后延后 1 秒才转给工作进程。容器的停止宽限要覆盖 10 秒加 3 秒再加这 1 秒，部署取 30 秒。

处理器：

- `framework/job/JobHandlerRegistry` 按 Java Bean 名登记，在 `app/provider.php` 构造：infra 的 `jobLogCleanJob`、`accessLogCleanJob`、`errorLogCleanJob`，system 的 `tokenCleanJob`、`demoJob`。未登记的名字报 1_001_001_006。
- 清理处理器用 `Db::cleanBefore`：保留 14 天、每批 100 条、最多 Short.MAX_VALUE 批，截止值是墙上时间的日历减法，物理删除、不带租户条件（同 Java 的 `@TenantIgnore`）。
- `tokenCleanJob` 先清刷新令牌、再清访问令牌（`expires_time` 早于当前时间减 14 天，不看 `deleted` 与租户），Redis 里的令牌缓存不动。
- `demoJob`（Java `@TenantJob`）取全部未删除的租户，含停用与过期的，每个租户统计未删除的用户数，某个租户出错不影响别的租户，没有租户时不写结果。结果键的顺序按 `ConcurrentHashMap` 的遍历顺序（`ConcurrentHashMapOrder`）。

### 推送

- FPM 在事务提交后经 Workerman Channel 向本机网关发布，网关内的演示监听器与 HTTP 公告使用相同的推送策略。默认本机投递，跨实例时用第 1 节的 `YUDAO_WEBSOCKET_SENDER_TYPE`、`YUDAO_SSE_SENDER_TYPE` 选择总线。
- 跨实例发送只发布一次，发送实例也通过订阅接收。每个启用总线的协议在网关增加两个 Worker，阻塞调用不进入长连接事件循环。订阅结果走独立的本地投递频道，不能回发 MQ。消息不持久补投，仍按租户和用户过滤。
- RabbitMQ、Kafka 扩展默认镜像不带，给 `docker/php.Dockerfile` 传 `--build-arg WITH_RABBITMQ=1`、`--build-arg WITH_KAFKA=1`。主题、消费组、交换机、队列的配置前缀沿用 Rust。预建 Kafka 和 RocketMQ 主题 `yudao-server-websocket`、`yudao-server-sse`，各网关能够连接服务端公布的地址。
- 断线恢复：只在消息写出之前换连接，写出之后失败不重发，记错误日志。RocketMQ 连接空闲 60 秒或已被对端关闭时重建。RabbitMQ 每次发布前重新声明交换机确认连接可用，再等发布确认。Kafka 以投递回执判断结果，3 秒未送达按失败处理。订阅进程出错后隔 1 秒由 Workerman 重新拉起，中断期间的推送不补发。

### 文件

- `FileClient` 接口，`storage` 取值和带 `@class` 的配置 JSON 照 Java，支持 DB、LOCAL、FTP、SFTP、S3。每次操作按库里的配置新建客户端和连接，构造只解析配置、不访问网络。构造过的配置记在 Redis（`LoadedFileClients`），配置删除后据此判断能否继续使用，见第 13 节。
- 只有 S3 支持预签名（`/infra/file/presigned-url`，PUT 与 GET 各 24 小时），其它存储器按系统异常。
- 上传先写内容再登记，没有事务。登记失败时保留内容，DB 存储也一样（同 Java），不做补偿删除：路径 `[目录/]yyyyMMdd/文件名` 同日同名复用，另一个请求可能已覆盖它并即将登记成功，无法确认归属时保留可恢复的孤儿对象。
- S3 下载读出整个对象：`S3FileClient::bodyResource` 对普通 Guzzle 流直接取出底层资源，装饰流才逐块复制到 `php://temp`；读中断、部分写或回卷失败都关闭临时流并抛「读取 S3 对象失败：…」。
- 删除不存在的对象：S3 成功；FTP 进不去所在目录时抛异常，文件不存在或服务器拒绝删除时按成功（同 Java）；SFTP 照 Java JSch `rm` 抛异常，记录保留。

### Excel

- `app/framework/excel/` 自写最小 XLSX，不引入 PhpSpreadsheet、OpenSpout（两者都要求 ext-zip，镜像没有）。`ZipWriter`、`ZipReader` 只用 zlib。
- 写出照 EasyExcel `ExcelUtils.write`：工作表「数据列表」、表头样式、列宽、Long 与 String 为文本、Integer 为数值、LocalDateTime 为日期数值、null 不写。响应没有 `Content-Type` 与 `Content-Disposition`（`ExcelResponses`）：Java 设置这两个头时响应已提交，不生效。
- 读取照 `ExcelUtils.read`，由 `ExcelReader` 按文件头识别：`50 4B 03 04` 为 XLSX，`D0 CF 11 E0 A1 B1 1A E1` 为 XLS（报错），其它内容都按 CSV，不看文件名。
- 转 Long 时数值与文本都按 `new BigDecimal(原文).longValue()`：只取整数部分，超出 long 取低 64 位；公式单元格用缓存值。
- CSV（`CsvReader`）照 Fesod 的 commons-csv `CSVFormat.DEFAULT`：开头的 BOM 跳过，非法 UTF-8 按 JDK 换成 U+FFFD；空行跳过，全是空单元格的行（如 `,,`）保留；双引号没有配对时丢弃该条并结束，配对之后有非空白字符时报错。不用 `fgetcsv`、`str_getcsv`，它们的引号与换行规则不同。Java 实跑样本在 `tests/fixtures/framework/excel/csv-java.txt`。
- 字典转换用 `DictConvert`，字典由 `system/dict/ExcelDictLookup` 每次查库，不缓存。
- 用户导入（`UserImportService`）照 `importUserList`，在 READ COMMITTED 事务里执行。任何一张工作表损坏都整体失败；解压总量上限 256 MiB、单条压缩比上限 100 倍（Java 没有总量上限）。

### 操作日志与 API 日志

- 操作日志由 Service 用普通函数生成，最外层在提交成功后写入，不用属性加中间件（控制器层表达不了内层方法的日志）。写入失败只记日志。
- API 访问日志用全局中间件 `framework/web/middleware/ApiAccessLog.php`（Cors 之后、Authenticate 之前），不改写原请求体，敏感字段按 Java `ApiAccessLogFilter#SANITIZE_KEYS` 递归脱敏。系统异常的错误日志由 `ExceptionHandle` 记下、同一中间件写入。写入在 `end` 阶段，此时 FPM 已发出响应。
- 应用日志用 Monolog，只记路径，不带查询串。
- Java 路由元数据 `ApiRoutes.php` 由 `php think yudao:apilog-routes` 生成（第 3 节），不手改。

### 地区与 IP

- 数据文件用 Java 同版本的 `area.csv` 和 IPv4 v2 `ip2region.xdb`，来源与 SHA-256 写在 `app/framework/ip/NOTICE`，更新数据文件时同步 NOTICE 与单测里的 SHA-256。
- 查询用薄兼容层：`XdbSearcher.php` 移植自 ip2region 官方 PHP 绑定（Apache-2.0，`LICENSE.ip2region`），只保留按整数查询；`IPUtils` 按 Java 的 `trim`、`Searcher#checkIP` 与 `Integer#parseInt` 把字符串转成整数，不合法（含 IPv6、空串）按系统异常。不用 `ip2long`，它拒绝 Java 接受的多种写法。
- FPM 每次请求按文件模式随机读。`/system/area/get-by-ip` 查不到地区为「未知」。
- `/system/area/tree` 只要求登录；`/app-api/system/area/tree` 免登录、不忽略租户（同 Java `@PermitAll`）。
- 部门子树每次查库。

### 代码生成

- `app/infra/codegen/`，模板是 `templates/{sql,vue3,vben2,php}/*.tpl`，`CodegenEngine` 在静态闭包里 `include` 加输出缓冲渲染，变量只有 `$ctx`，模板里的警告转成异常。
- 换行约定：只有指令的行顶格写（PHP 吞掉 `?>` 后的换行），以输出标签结尾的行补 `<?= "\n" ?>`，PHP 模板第一行写 `<?= "<?php\n" ?>`。生成的 PHP 先经 `token_get_all(TOKEN_PARSE)` 检查语法。
- 单测 `CodegenEngineTest` 对照 Java 实跑夹具，断言 SQL、Vue、TS 逐字节一致。改模板或 `engine/` 后另跑 `php/bin/dev composer codegen-check`，它不在 `composer check` 里。
- 生成的路由与错误码要手工并入 `route/system.php` 或 `route/infra.php` 与模块的 `enums/ErrorCode`。

### 短信

- `app/system/sms/`。保存与发送的校验顺序、IGNORE/INIT 日志、回调按日志编号或流水号更新、验证码的发送间隔与 IP 额度（Lua 原子占用）、错误次数与认领，均照 Go 第 9 节（`SmsSendService`、`SmsCodeService`）。
- 同一手机号的签发锁用命名锁（`SmsCodeRepository::tryLockMobile`），不等待，持有到写库结束或连接关闭，拿不到时报「短信发送过于频繁」。不用带租期的 Redis 锁：写库排队超过租期时，后到的签发会读到旧记录再插入。
- OceanBase 首次并发 `GET_LOCK` 同一名字时，几个会话可能都成功，所以取到命名锁后再占一把行锁（`SmsCodeRepository::lockMobileRow`）：在 READ COMMITTED 事务里插入由手机号算出的负数主键并随即删除，再读最新记录、写入。同一手机号的另一个事务在插入处等待，写法同定时任务的 `lockHandlerRow`。
- 后台发送：模板与渠道都开启时写 INIT 日志后交给 `framework/web/AfterResponse`，在 ThinkPHP 的 `HttpEnd` 事件里执行，先于 API 访问日志的写入。占用的仍是这个 FPM 进程，发送结束前不接新请求；FPM 进程被终止时日志停在 INIT。不在 HTTP 请求里时由调用方 `runPending`。
- 渠道客户端（`sms/client/`）自写阿里云、腾讯云、华为云、七牛云与钉钉调试渠道的签名请求。传输用 curl：连接 10 秒、整体 30 秒、不跟随重定向、只允许 http/https、响应上限 8 MiB，错误按阶段的固定文案，不带地址。
- 回调的表单 POST 按参数表重新拼成 `名=值&…`；免登录、忽略租户。
- 找回密码的取用户、使用验证码、改密码在一个事务里，提交后写「重置用户密码」操作日志。

### 社交登录

- `app/system/social/`，平台请求在 `social/provider/`。社交客户端按租户，同租户、平台、用户类型唯一；企业微信要 agentId，支付宝小程序要 publicKey；与 Java 一样返回密钥供编辑回显。小程序订阅消息（`send-subscribe-message`）不在范围。
- 授权（`/system/auth/social-auth-redirect`）只用本租户管理员类型、已启用的社交客户端。state 存 Redis 24 小时，绑定租户、用户类型、平台与客户端编号，Lua 比较一致才删除。
- `social-login` 消费 state、换码并保存社交用户，不保存令牌、授权码与 state。已绑定时签发令牌并记 101 登录日志；未绑定报 1_002_000_005，同时写一条 10 分钟、只能取用一次的接续记录（`social_auth_continuation:{租户}:{用户类型}:{平台}:{sha256(code\nstate)}`）。
- 账号密码登录带社交参数时，密码通过后先取接续记录，凭据指纹不一致时报授权失败，没有时再换码；个人中心 `/system/social-user/bind` 只换码。绑定在一个事务里锁定用户，删除该社交用户已有的绑定与该用户在同一平台的绑定后插入。`unbind` 删本人在该平台的全部绑定。
- 换码与取用户实现钉钉新版、企业微信、微信公众号、微信小程序（同 Go），其它平台在换码时报授权失败。传输规则同短信渠道，且不走代理。
- 同一身份并发首次保存：Java 可能各插一行，PHP 不改表结构，用命名锁串行「查找、更新或插入」（`SocialUserRepository::lockIdentity`，最多等 10 秒）。绑定事务为 READ COMMITTED，锁持有到提交或回滚之后。保存成功、只有释放失败时照常返回并记警告。不用 `SELECT ... FOR UPDATE`：不同 openid 落在同一间隙时会互相死锁。
- `YUDAO_SOCIAL_API_BASE_OVERRIDE` 只接受 `http://127.0.0.1:端口` 与 `http://host.docker.internal:端口`，设置时启动日志记警告。

### 邮件

- `app/system/mail/`，不引入依赖。三张邮件表照 Java 的 `@TenantIgnore` 不带租户，账号密码明文存取。日志按收件人精确匹配，经 `Db::findInSet`。邮箱账号、邮件模板与短信渠道、短信模板的精简列表另有 `simple-list` 别名。
- 发送（`MailSendService`）：模板、账号、参数、收件人依次校验，都在写日志之前。当前管理员的邮箱排在收件人最前，非法地址按 `HutoolEmail` 丢弃，收件、抄送、密送各自去重，没有收件人报 1_002_025_001。
- 模板开启时，INIT 日志提交成功后发布 `MailSendMessage`，由 `app/event.php` 注册的 `MailSendConsumer` 在当前请求内接收，通过 `AfterResponse` 在 HttpEnd 投递。事件不带账号密码，禁止将事件内容写到应用日志。关闭模板只写 IGNORE。
- 正文替换参数后经 `mail/jsoup/Jsoup::formatHtml`（Jsoup 1.24.1 规则的移植，来源与 MIT 许可见 `jsoup/NOTICE`）。
- SMTP（`mail/smtp/`）用 PHP 流实现：
  - `sslEnable` 为隐式 TLS；只开 `starttlsEnable` 时服务端声明才升级，升级后重新 EHLO。TLS 1.2 起，校验证书链与主机名。STARTTLS 的 220 之后还有未处理的明文时终止。
  - 服务端声明 `AUTH` 时认证，LOGIN 优先、其次 PLAIN。只声明 `AUTH=LOGIN` 时认证失败、不投递。EHLO 失败时改用 HELO。
  - RCPT 依次为收件、抄送、密送，密送不进邮件头。邮件头按宽度 76 折行。
  - 每一步按账号 `timeout`（毫秒，0 时 60 秒）限时，整封不超过 10 分钟，QUIT 最多等 5 秒且超时照常算成功。截止是同一单调时钟（`SmtpClock`）上的绝对时刻，每次读、写与 TLS 握手前重算剩余时间，到时不再发起 I/O。收尾超时不覆盖已得到的应答失败。
- 结果写回 SUCCESS 与 Message-ID，或 FAILURE 与「SMTP 阶段 + 归一化原因（+ 应答码）」。预期之外的异常只写受控文案，应用日志只记类名。结果写回失败另记应用日志，注明要写的是成功还是失败结果。

## 10. 测试

- 单测放在 `tests/Unit`，登记为 `unit` 测试套件，不连数据库。校验、数据范围计算、序列化、验证码判定这些纯逻辑在这里测。
- 真库集成测试放在 `tests/Integration`，登记为 `integration` 测试套件，连接专用的数据库和 Redis。只读 `YUDAO_TEST_DATABASE_URL`、`YUDAO_TEST_REDIS_URL`，缺少时报错退出，不回退到其它库。只跑 `unit` 时不报告集成测试通过。数据库不用内存替身，不指向开发库或生产库。
- 覆盖要求同 Go 第 10 节：带租户的表至少一个两租户用例；数据范围覆盖五种取值；接口测试断言 HTTP 状态、`code` 和 `msg`，至少包含一个单字段校验失败和一个无权限；事务测试覆盖提交后才派发、回滚时没有成功日志和推送。另测常驻进程连续处理两个不同租户的任务或消息时互不串值。
- 其它数据库不另建分组：同一个 `integration` 套件与同一批 HTTP 用例换库再跑，方言不同的断言在用例里按库分支，只适用于一种库的用例按跳过记录原因（`onlyMySql` 等），分别汇报计数与跳过。没有实跑记录不声明支持。
- E2E 遵循根规范第 6 节和 [e2e/AGENTS.md](../e2e/AGENTS.md)。FPM、网关、调度进程、代理与容器地址转换留在 `e2e/php/`，接口测试统一在 `e2e/tests/`，不按 PHP 的实际差异过滤。SMTP 通过 `E2E_MAIL_SMTP_HOST` 选择容器可达的宿主地址，数据库通过 `E2E_DB_SERVER_HOST` 和 `E2E_DB_PORT` 指向本轮独立库。
- 汇报按四层分开写：单测、真库集成、HTTP E2E、Vue3 浏览器，每层写明实际连接的数据库和配置；推送和调度另写明是否经过了真实的 FPM、Channel 和网关进程。脱离本仓库的 Channel 样板只证明通道机制，不算业务验收。

## 11. 验收命令

工具链只在容器里运行，不用本机 PHP。镜像 `yudao-family-php:8.4-ftp` 由 `php/docker/php.Dockerfile` 构建，`php/bin/dev <命令>` 以当前用户在容器里执行，Composer 缓存放在 `php/var/`。`php/docker/php.ini` 改动后，部署要重建镜像；E2E 的 FPM 容器只读挂载仓库里的这一份，不必重建。

### 静态检查与单元测试

```bash
docker build -f php/docker/php.Dockerfile -t yudao-family-php:8.4-ftp php/docker
php/bin/dev composer install
php/bin/dev composer check     # 依次：validate --strict、php-cs-fixer check（PER-CS 2.0）、
                               # phpstan（level 8）、deptrac（第 3 节的依赖方向）、phpunit --testsuite unit
php/bin/dev composer codegen-check   # 代码生成的 PHP 生成物：落盘后跑 phpstan（level 8）与 php-cs-fixer
```

不带 `--testsuite` 直接跑 PHPUnit 会连带集成套件。

### 集成测试

`e2e/php/run.sh` 每轮新建专用网络、数据库、Redis（随机库名、账号、密码），nginx 只绑 `127.0.0.1` 的随机端口：

```bash
e2e/php/run.sh --integration --skip-http                  # 只跑集成套件
e2e/php/run.sh --db postgresql --integration --skip-http  # 换成 PostgreSQL
```

- MySQL 以 `--log-bin-trust-function-creators=1` 启动，集成测试要以普通账号建触发器固定并发顺序。
- 直接运行 PHPUnit 时加它的 `--display-skipped` 参数，可看到每个跳过的原因。
- SQL Server 没有接入 `run.sh`，集成测试连接自备的独立库，镜像构建时加 `--build-arg WITH_SQLSERVER=1`。

### HTTP E2E

统一入口是 `e2e/run.sh php`，参数转给 `e2e/php/run.sh`，后者也可以直接运行：

```bash
e2e/run.sh php                                 # 默认模块
e2e/php/run.sh --integration                   # 先跑集成套件，再起三个 FPM、网关、调度进程与 nginx 跑 HTTP 用例
e2e/php/run.sh test_tenant                     # 只跑指定模块（e2e/tests 或 e2e/php 下）
e2e/php/run.sh --db postgresql --raw-import test_php_pg_sequence   # 原样导入、不校准序列
e2e/php/run.sh --file-storage                  # 另起 MinIO、SFTP、FTP，加跑外置存储用例
# 推送：SSE 默认关闭，相关用例只在开启时运行；复核间隔调短才跑登出断开的用例
e2e/php/run.sh --server-env YUDAO_PUSH_RECHECK_INTERVAL=1s
e2e/php/run.sh --server-env YUDAO_SSE_ENABLE=true --server-env YUDAO_SSE_HEARTBEAT_INTERVAL=1s \
  --server-env YUDAO_PUSH_RECHECK_INTERVAL=1s
# 集群模式
e2e/run.sh php --only test_job_cluster --db mysql --server-env YUDAO_JOB_CLUSTER_ENABLE=true
```

- `--db` 默认 mysql，可选值以 `e2e/php/run.sh --help` 为准。脚本能启动不等于已验收，结果见 [e2e/进度.md](../e2e/进度.md)。
- PostgreSQL 按根 `sql/postgresql/ruoyi-vue-pro.sql` 原样初始化后执行 `php/deploy/postgresql-after-import.sql`；`--raw-import` 跳过这一步，只用于断言原样状态的用例。
- `--file-storage` 的服务配置写容器名地址，用例进程经只绑 `127.0.0.1` 的映射端口访问，由 `e2e/php/storage_hosts.py` 转换地址、`Host` 头不变（SigV4 签名含 Host）。
- 调度进程以日志里出现「控制频道已订阅」为就绪，停止宽限 30 秒。公共调度用例在 `e2e/tests/test_job_schedule.py`，PHP 专项在 `e2e/php/test_php_job_schedule.py`。
- 每轮日志默认在 `e2e/php/target/runs/<run-id>/`（已忽略，`--log-dir` 可改），nginx 访问日志不记查询串。

## 12. 选型依据与待定事项

- Cron 解析移植 Quartz：现成的 PHP 库不接受 Java 可用的表达式语料（第 9 节）。
- Excel 自写：两个候选库都要求 ext-zip。`php/excel-compat/` 保留两库与 Java 样例的对照，只供改动读写规则时参考。
- ip2region 用官方绑定的查询部分加薄兼容层：第三方包拒绝 Java 接受的输入，自写读取器等于重写二进制索引。
- 不用 Flysystem 的 S3 适配器，原因见第 13 节「外置文件存储」。
- 不含 mock 登录、会员登录、小程序订阅消息，以及其它业务模块的定时任务处理器。
- 待定：
  - Channel 在鉴权、多 Worker、重连等方面不满足要求时，换用哪种通道要问用户。
  - 浏览器 E2E 工具。
  - PostgreSQL 序列校准是否把访问日志、审计类表排除在租户编号的候选之外（第 13 节「PostgreSQL 主业务库」）。

## 13. 与 Java 的差异

没有特别说明的，与 Java 一致。「未实跑」指该说法只有源码或文档依据。

### 认证与请求

- 验证码的 token 只接受本服务生成的 32 位小写十六进制，Java 不查。坐标不限制在图片范围内；文字点选按挑战的点逐个比较，多交的点忽略，前面都对、比到缺少的点时按系统异常，挑战作废，都同 Java。没有实现 AJ 的请求频率限制，Java 基线的配置也是关闭。
- 验证码 `check` 不回显 `point`、`wordList`、`pointList`（为 null），Java 回显整个请求对象；Vue3 的 Verify 组件只看 `repCode`。
- 验证码的一级挑战与二级票据都用 `GETDEL` 原子取出，Java AJ-Captcha 先读后删，并发下可能多次通过。
- 刷新令牌、登出只在令牌所属租户内生效，别的租户请求时按无效令牌处理、不记日志。
- 刷新令牌时用户已停用或删除：返回 400「无效的刷新令牌」，不签发。Java 对停用用户照常签发，对已删除用户系统异常。
- 令牌校验只查库，不读 Redis。`oauth2_access_token:{token}` 只在提交后按 Java 格式写入、删除，写删失败只记日志（Java 写入失败时登录失败）；禁用、删除和导入用户后清缓存，失败时先重试一次（同 Java `removeAdminUserTokens`），登出、刷新不重试。Redis 按需连接：不可用时租户查询、令牌校验、权限信息、关闭验证码的登录照常工作，验证码相关的请求按系统异常失败。
- 权限码未判定时失败关闭：Controller 没有调用 `WebSecurity::authorize`（或 `tenantScope`）就返回成功时，`Guard` 丢弃结果、返回 500 并记 ERROR 日志。没有对外可见的接口差异，防的是漏写判定。
- 不实现 Java 的权限、角色和部门子树缓存，部门子级、字典、参数配置、菜单、用户、租户与套餐也都直接查库；结果一致，失效时序不同。
- 注册与扫码登录与 Java 一致，三段 Lua 与 `AdminAuthQrcodeRedisDAO` 相同，Redis 只存领取凭证的 SHA-256 摘要。同一字段多条违规时按「非空、长度、字符」取第一条，Java 不保证顺序。
- `tenant-id`、`visit-tenant-id` 按十进制整数解析（可带正负号与前导零）；其它写法按没有传处理。Java 对 `0x10`、`1.0`、`1e2`、`1L` 和超出 Long 的 `tenant-id` 返回 HTTP 500，响应体是 401「账号未登录」（实跑）；`visit-tenant-id` 没有实跑。
- 登录日志与用户表的登录 IP 不截断，超长时写库失败、按系统异常（同 Java）。审计字段照 MyBatis-Plus 填充：插入写 creator、updater，按主键更新与逻辑删除写 updater，匿名请求写 NULL；令牌按条件删除不填充。

### JSON 与参数绑定

- JSON 请求体上限 32 MiB，超出返回 400「请求体过大，请调整后重试」（Java 不限），在 Content-Type 校验之后、解析之前判断。`post_max_size` 设为 64M，与 nginx `client_max_body_size` 一致。
- 请求体只解析根值，其后的内容忽略（同 Jackson）；标量根值、根层记号之后的语法错误按 Jackson 2.21.4 判定。容器起始记号的类型错误先于其后的语法错误报出（`IncompleteJsonObject::recover`）。
- 根对象的成员按出现先后逐次绑定，同名成员各自转换，最后一次生效；数字长度超过 1000 时按系统异常；字符串字段收到数字取原文。
- 已知差异：
  - 嵌套对象与残缺请求体里的同名成员只转换最后一个，Jackson 逐个转换。
  - 残缺请求体里正在读的容器只看起始记号，容器内已读出的成员不逐个转换（未实跑）。
  - 嵌套对象、数组里的字符串字段收到 JSON 小数时，文本取 PHP 浮点的写法（如 `1.0E+25`），Jackson 保留原文。
  - 字符串里落单的 UTF-16 代理，Jackson 照收，PHP 按系统异常。
- `@RequestParam String` 在 `name` 不存在时回退 `name[]`，两者都有只用 `name`；SSE 的 `clientId`、`connectionId` 同样回退。WebSocket 握手的 `clientId` 只取第一个值、不回退。
- `LocalDateTime[]` 查询字段转换数组的每一项，任一项格式不对报 400，过滤只用前两项。先按 `yyyy-MM-dd HH:mm:ss` 严格解析，失败后回退 ISO（不带偏移）。年份只支持 4 位，小数按微秒四舍五入。数组下标上限为 255。`JobLogPageReqVO` 的标量 `beginTime`、`endTime` 重复时只转换第一个值，带下标按系统异常。
- `LocalDate` 查询参数（代码生成的分页接口）：非 BETWEEN 只接受 ISO `yyyy-MM-dd`；BETWEEN 每项先按 `yyyy-MM-dd HH:mm:ss` 解析、只留日期，失败回退 ISO 日期。重复参数、逗号与下标写法按 Spring 6.2.19 的应用顺序（`Params::propDate`、`propDateRange`）。不支持 Spring 按请求区域的 SHORT 样式。
- 时间戳字段（`TimestampLocalDateTimeDeserializer`）：
  - Hutool 空白（含 U+200C、全角空格等，`Validation::isHutoolBlank`）读成 null。
  - 文本含大写 `T` 时按 `ISO_DATE_TIME` 严格解析，带偏移的换到系统时区，区域名区分大小写；不含大写 `T` 的写法支持 Hutool `DateUtil.parse` 的子集，只有小写 `t` 的按系统异常。只支持 4 位年份。
  - 系统时区有夏令时时，跳时区间里不存在的时刻会被 PHP 顺延一小时，Java 原样写入；默认 Asia/Shanghai 不受影响。
- 超过微秒的小数在解析时按微秒四舍五入，与 Java 经 JDBC 写库的结果一致；MySQL `datetime` 再由服务端舍入到秒。
- 邮箱校验（`@Email`，`Validation::isEmail`）不把国际化域名转成 ASCII，长度按原文算。Hibernate Validator 用 `IDN.toASCII` 转换后再检查，含未分配或禁用字符、从右到左文字与其它字符混排、转换后过长的域名 Java 拒绝，本端通过。本端的结论来自源码，没有实跑。

### 部门、角色、用户与租户

- 一致性增强同 Go：角色菜单分配、建改租户、改套餐在 READ COMMITTED 事务里按固定顺序加锁；停用、删除用户先锁用户行再吊销令牌。删除套餐（单删、批删）先按编号升序对套餐行加排他锁，再计数引用的租户，与建租户、换套餐的共享锁串行；Java 的检查与删除不在一个事务里。
- 角色菜单分配的套餐共享锁只让「授权」与「改套餐」互相串行；同一角色的两个授权请求之间仍各自读差集再写，与 Java 相同，不声称更强的保证。
- JSON 集合里的 null 成员：
  - `dataScopeDeptIds`、套餐 `menuIds` 写入时按系统异常拒绝，Java 会存 null；内置角色先报 1002002003。`postIds` 的 null 直接报「当前岗位不存在」。
  - 库里已有的 null：角色 `data_scope_dept_ids`、用户 `post_ids` 读取时略过。Java 会因拆箱 NPE 让该用户的数据权限查询都报系统异常（未实跑），PHP 不复刻。
  - 套餐 `menu_ids` 照 Java 保留 null；建租户或改到该套餐时写角色菜单失败，整个事务回滚。PHP 以严格 `sql_mode` 为前提，不支持非严格库。
- 显式主键（MySQL）：创建接口照写请求的 `id`，统一经 `Db::insertRow` 返回请求的编号；null 与 0 由数据库自增，前提是 `sql_mode` 不含 `NO_AUTO_VALUE_ON_ZERO`。负数编号写入后按系统异常（同 Java），没有事务的创建行保留，有事务的随之回滚。主键冲突按系统异常、事务整体回滚。PostgreSQL 与 SQL Server 的规则见下文。
- 带 `id` 创建租户时不带账号也能过校验，随后建管理员账号失败，系统异常、整体回滚（同 Java）。
- 租户名、套餐名查重照 Java `selectOne`，库里已有多个同名未删除行时按系统异常。
- 租户 `websites` 的 null 成员查重时跳过，写库时成为文本 `null`，读回是普通的一段 `"null"`。
- 更新用户：范围外的用户主行不变，但岗位关联照请求改变、「更新用户」日志照写，与 Java 相同，不声称关联已随主行隔离。
- 用户导入读 xlsx 与 CSV，xls（BIFF）按系统异常，Java 的 Fesod 能读。
- 用户导入的 CSV 固定按 UTF-8 解码。Java 用 JVM 的默认字符集：是 UTF-8 时两边相同，设成其它字符集时 Java 随之改变，PHP 不变。
- 用户导入的行全部读入内存，受 `memory_limit`（镜像为 256M）限制，Java 受 JVM 堆限制。CSV 只算解析，普通内容 4 MiB（约 5.5 万行）约用 64 MiB，16 MiB（约 22 万行）约用 242 MiB；每行只有一个字符时，1 MiB（约 52 万行）约用 190 MiB，4 MiB（约 210 万行）约用 745 MiB。超限时请求失败。
- 多数 datetime 按秒截断写入；租户过期时间、API 日志的时间列带小数秒写入。

### 参数配置与 API 日志

- 参数配置的创建、修改不把 `value` 写进 API 日志；社交授权码、客户端密钥等有意多删的键见 `apilog/SanitizeKeys.php`。Java 原样记下。
- API 日志：Java 异步线程写入，PHP 在响应发出后的同一 FPM 进程里写入，失败只记日志；超出列宽时这条丢失（与 Java 一致）。错误日志的异常列按 PHP 取值：`exception_name` 是类全名，类名与方法名取抛出位置的函数，栈按 `\tat 类.函数(文件:行)` 的写法、截到 3000 个 UTF-16 码元。trace_id 为空串。
- 操作日志在提交后写入；Java 在方法返回后立即异步写入，外层事务随后回滚时日志可能已经写入。

### 文件

- 上传的 `directory` 传成文件部件时当作没有传，Java 按类型错误报参数不正确。
- 下载响应的 `Content-Type` 只写识别出的类型，不带 charset；Java 实际响应带 `;charset=UTF-8`（`server.servlet.encoding.force: true`，实跑）。
- 文件配置按 hutool `JSONUtil.toBean` 的规则转成 storage 对应的配置类，库里的 `config` 按 `@class` 解析，不认识时取最后一个 `.` 之后的类名。库里 `config` 为空白时读成 null，该行照常可查、可改、可删；非空白而解析不了时按系统异常。
- 主配置切换、单删、批删照 Java 不加锁，切换与删除并发时，可能没有主配置，或删掉刚被设为主配置的行。
- 文件客户端每次按库里的配置新建，修改立即生效；Java 的客户端留在进程内，10 秒刷新配置，改 `storage` 后仍用原来的存储器。
- 配置删除后，本实例用过的仍能下载、删除文件，重启后按系统异常，同 Java。一次 PHP-FPM 启动算一个实例，命令行常驻进程各算一个。Redis 的 `file_client:{编号}` 只记实例与配置指纹，不含配置和口令。与 Java 不同的是：配置修改后没再用过就删除的、超过 30 天没用过的，都按系统异常。
- 删除文件同 Java：逐个校验路径、取存储器并删除内容，任一失败即停止，全部成功后才逻辑删除记录，没有事务。批量删除按编号升序，Java 不指定顺序。
- LOCAL 写入先写同目录临时文件再改名。读写删前按 realpath 确认落点在 basePath 之内，经符号链接走出时按系统异常拒绝。PHP 没有 openat，检查与打开之间的竞态不在防护范围内。
- 类型识别移植 Go 的 `filetype` 包（内嵌 tika-core 3.3.1 的类型表），已知局限见 `FileTypes` 类注释。
- 前端直传登记的 URL 去用户信息、查询串与片段，不合法的地址按系统异常，固定文案不带原 URL；hutool 能处理的部分写法不同。
- 下载 `/admin-api/infra/file/{configId}/get/**` 免登录、忽略租户，内容整体读入后输出，不设 `Content-Length`、不支持 Range。结尾 `/**` 匹配零个或多个路径段，`/get` 进入控制器后按系统异常（同 Java）。
- `HttpFirewall` 中间件最先执行，照 StrictHttpFirewall 与 Tomcat 返回 HTTP 400、空响应体：
  - 原始路径含 `//`、`.`/`..` 段、分号、`%3b`、`%2e`、`%2f`、`%25`、`%5c`、`%00`、`%0a`、`%0d`、编码的 U+2028、U+2029，或百分号编码不完整、解码后不是合法 UTF-8。
  - 路径或查询串里有未编码的双引号、`#`、尖括号、方括号、反斜杠、`^`、反引号、花括号、竖线，或非可打印 ASCII。编码后的写法放行，如 `ids%5B%5D=`。
  - 请求方法不是 DELETE、GET、HEAD、OPTIONS、PATCH、POST、PUT；`TRACE` 在 nginx 就返回 405。
  - Java 拒绝编码的 U+2028 时，响应体是 401「账号未登录」的 JSON，拒绝 `TRACE`、`PROPFIND` 时为空（实跑）。其它被拒绝的写法没有逐个对照响应体。

### 外置文件存储

- 登记失败保留对象，同 Java（第 9 节「文件」）。
- SFTP 删除不存在的文件抛异常、记录保留（同 Java）；路径是目录时按系统异常、不递归删除。
- FTP 的 Active 用主动模式（同 Java）。被动模式不用 PASV 应答里的地址，数据连接连控制连接的主机；Java 只在应答是内网地址时替换。并发上传同时建同一目录失败时再写一次。
- 超时：FTP、SFTP 连接与每次读写都是 10 秒（Java 连接 3 秒、读写 10 秒），SFTP 连接失败不重试。S3 连接 2 秒、连续 30 秒每秒不足 1 字节即中止，重试 3 次。
- S3 不经 Flysystem 适配器：它写入固定带 `x-amz-acl`（Java 不带，关闭了 ACL 的桶会拒绝），读取失败也不区分原因。请求与响应只在协议要求时计算校验和，不用分块编码，不读取本机的 AWS 配置文件。桶名不满足虚拟主机命名时改用路径风格。
- 预签名地址的查询参数顺序与 Java SDK 不同，签名规则相同。

### 通知公告、站内信与 Redis 监控

- 站内信模板按编码取时不缓存，同编码有多行未删除模板时发送按系统异常（同 Java）。模板参数与参数名列经 `system/notify/NotifyJson` 读写；请求体里少数小数写法（如 `1e23`）PHP 精确解析，与 Jackson 取值不同，文本随之不同。
- 公告推送不在事务里，查到公告即发布，发布失败只记日志、接口照常返回 true；所选推送方式（WebSocket、SSE）关闭时不发布，同样返回 true。
- Redis 监控与 Java 一致，info 的键顺序相同。

### WebSocket 与 SSE

- 网关每隔 `YUDAO_PUSH_RECHECK_INTERVAL` 用建连时的令牌复核一次，令牌失效（登出、过期、刷新后作废）时 WebSocket 以 4401 `TOKEN_INVALID` 关闭、SSE 发 `close` TOKEN_INVALID 后结束；复核时数据库或 Redis 故障只记警告、保留连接。Java 的 WebSocket 只在握手时校验，SSE 只在心跳时检查令牌到期时间。
- 复核只查令牌，不单独查用户状态。禁用、删除用户时令牌一并吊销，连接在下一次复核时断开。
- WebSocket 入站消息上限 64 KiB；文本消息解码后超过 8192 个 UTF-16 码元以 1009 关闭、非法 UTF-8 以 1007 关闭，原因用 Tomcat 原文。每条连接的发送缓冲超过 1 MiB 时断开；Java 用 `ConcurrentWebSocketSessionDecorator`（5 秒、100 KB）。
- WebSocket 关闭时的 `/infra/ws`，SSE 关闭时的 `/infra/sse/connect`、`/infra/sse/close`，已登录访问由网关直接返回 404，不经过切换租户的权限校验；匿名访问为 401。
- 停机时 SSE 发 `close` SHUTDOWN 后结束，WebSocket 以 1001 关闭。
- 主动关闭连接都走 `PushGateway::close()`：先写完发送缓冲再断开，对端一直不读时按下面的时限释放。Workerman 自己的 `close()` 没有时限，不能直接调用。
  - 时限取 Tomcat 的默认值：HTTP 响应和 SSE 是 60 秒；WebSocket 状态码为 1000 或对端的关闭帧不带状态码时是 20 秒，其它状态码是 50 毫秒。以 1009 关闭时先保留连接一秒，再按 50 毫秒计。Java 的 60 秒和 50 毫秒已实跑，20 秒只核对过 Tomcat 10.1.55 源码。
  - Tomcat 发送 WebSocket 关闭帧按总时限计算。PHP 是整个时限内一个字节都没写出才断开，还在写出就继续等，所以从最后一次写出到释放最长接近两个时限。
  - 以 50 毫秒这一档关闭时（如 4401、4001、1001），缓冲有积压而客户端没有及时读取，剩余数据和关闭码都可能收不到，客户端不能只靠关闭码判断断开原因。Java 的时限同样是 50 毫秒。

### OAuth2 客户端与令牌管理

- 客户端不缓存。同一 client_id 有多行未删除时按系统异常（同 Java）。
- 令牌分页只列请求租户内未过期的访问令牌；删除、批量删除逐个走登出，不属于请求租户或不存在时什么都不做，前面的删除不因后面的失败回滚（同 Java）。

### 数据源配置

- 密码按 EncryptTypeHandler（AES/ECB/PKCS5Padding，标准 Base64）加密存储。编号 0 的主库由 `YUDAO_DATABASE_URL` 转成对应的 JDBC 地址，不含密码。
- 连接校验支持 `jdbc:mysql://`、`jdbc:postgresql://`、`jdbc:sqlserver://`；主机、库名含 `;` 或 NUL 时按连不上处理。连接与读写各限 5 秒。
- MySQL 的 sslMode PREFERRED 按明文连接，Connector/J 先试 TLS，服务端强制 TLS 时 Java 能连上、这里连不上。

### 代码生成

- 表结构按数据源的库类型读取：MySQL 读 `information_schema`，PostgreSQL 读 `pg_catalog`，SQL Server 读 `sys` 目录视图，其它库按系统异常。导入先在事务外读完全部表结构，再在一个事务里写本库。`tableNames` 的成员按逗号拆开，逐个按正则匹配表名，编译不了的正则按系统异常；为 null 或空串时取排除系统表后的第一张表（同 Java）。`columns` 的 null 成员按系统异常；修改请求按文档顺序绑定，报第一个类型错误。
- 预览与下载支持 Vue3 Element Plus（20）、Vben2（30）和模板 ONE、TREE、SUB、MASTER_NORMAL、MASTER_ERP、MASTER_INNER，其它前端在各项校验后返回 501。ZIP 的压缩字节与时间戳不同。
- 后端生成本仓库风格的 PHP 而不是 Java：`php/app/{模块}/{业务}/` 下 DO、SaveReqVO、PageReqVO、Repository、Service、Controller、Routes、ErrorCode（类名以数字开头时加 `X` 前缀）。Java 的 `yudao.codegen` 配置按其 `application.yaml` 固定。单表、主表与树表均生成 export-excel。
- 类型：Long、Integer、Short、Byte 为 int，Boolean 为 bool，LocalDateTime、Date 为 `DateTimeImmutable`，LocalDate 为 `framework/web/LocalDate`（响应为 `[2000,1,2]`），BigDecimal、Double、Float 为数字文本，集合为 JSON 数组。
- 多选列以 JSON 值匹配：MySQL 用 `JSON_CONTAINS`，PostgreSQL 转为 jsonb 后用 `@>`，SQL Server 用 `OPENJSON`，字符串与数字分开匹配。非日期字段的 BETWEEN 条件按等于。
- DATE 列选 LIKE 条件时 Java 生成的 Mapper 编译不过，PHP 按日期相等匹配。
- 字段的 Java 属性名为空时生成按系统异常；不是合法 PHP 标识符或重名的字段不进 PHP 后端文件，SQL、Vue 照 Java 生成。生成的代码假定表带 BaseDO 的审计列与 `tenant_id`。
- PostgreSQL 的菜单 SQL 用 `lastval()`，要求 `system_menu.id` 默认取序列（与 Java 相同）；生成的仓储要求有对应的 `表名_seq`。

### 短信

- 不缓存渠道客户端与模板、渠道，每次查库新建；渠道请求有超时、不跟随重定向，错误用固定文案。
- 验证码绑定签发租户，`tenant_id` 为 0 的旧行不通过；同一手机号并发签发只有一个成功。验证码范围在启动时校验。
- 日志不存认证验证码（写入为 `******`，读出认证场景模板的旧日志时遮蔽）。回调只更新该渠道发出的日志、不验签。匿名找回密码不写操作日志。
- 后台发送在同一 FPM 进程响应之后执行，没有 Go 停止服务时的等待。签发写库等锁时客户端断开，PHP 照常提交并走发送流程（第 7 节）。
- Hutool 的 `Instant` 纳秒精度按微秒。

### 社交登录

- 不保存可复用的授权材料：`token` 为 NULL、`code` 为空串、`state` 为 NULL，原始数据去掉凭据字段。未绑定的社交登录用接续记录（第 9 节）代替 Java 按 type + code + state 查库，凭据在两步之间被改动时报「社交平台配置已变更，请重新授权」。
- state 一次性且绑定租户、用户类型、平台与客户端编号，不一致时不通过也不消耗，第二次使用报 `Illegal state`。授权码与 state 限 256 个字符。
- 凭据只取本租户启用的社交客户端，不合并 yaml 的全局配置，不缓存。
- 平台返回错误时只给本地文案与平台错误码，网络错误与非 JSON 响应给固定文案。
- 绑定时锁定被绑定的用户，不存在或已停用时报 1_002_003_003、1_002_003_006；绑定失败时不签发令牌、不记成功日志（同 Java）。
- 昵称、头像超过列宽时按字符截断。平台没有返回昵称时写空串，Java 会因列没有默认值插入失败（未实跑）。
- 同一身份并发首次保存只得到一行，Java 可能重复。
- 钉钉新版第二步出错时日志记平台错误码，Java 记 2000，返回原因相同。

### 邮件

- 不实现 `mail_account`、`mail_template` 缓存。
- 限时按绝对截止（第 9 节「邮件」），Java `mail.smtp.timeout` 是单次读超时、连接不限时。Go 整封取账号时限与 10 分钟的较大值，PHP 对超过 10 分钟的历史值同样按 10 分钟截止。
- `send_exception` 只记阶段、归一化原因与数值应答码，不含服务端回复原文；Java 写 `getRootCauseMessage`。TLS 握手失败按 OpenSSL 的警告文本归类。
- 只实现 LOGIN、PLAIN 两种认证。EHLO 扩展名与 AUTH 机制名不分大小写。应答单行不超过 1 MiB，一条应答不超过 1000 行且累计 1 MiB，Java 不限。
- `Message-ID` 为 `<32 位十六进制@本机名>`；编码字一律 B 编码，MIME 结构不逐字节对照 JavaMail。
- 投递在同一 FPM 进程响应之后执行，进程被终止时日志停在 INIT。
- Jsoup 规则的唯一已知差异：非法 UTF-8 字节按 U+FFFD。

### 定时任务

- `trigger`、`sync` 经 Channel 交给独立的调度进程，收到回执才返回 true；没有成功回执时返回 500（第 3 节）。Java 在进程内直接执行，没有这种状态。
- 库里的变更等一个对账间隔才生效，Java 在请求里同步改 Quartz。
- 处理器忙时到点的触发跳过，不补触发；Java 的 Quartz 在执行结束后按 misfire 规则补上。停机、暂停期间错过的触发也直接跳过；Java 会补上，落后不超过 60 秒的逐个补，超过的合并成一次。
- 同处理器正在执行时手动触发排队，可能延迟到占用结束。
- 直接写库或经 `update-status` 开启的未登记处理器任务对账不调度，只有 `sync` 会。
- 失败结果在根因消息为空时是「短类名: 」，Java 的 null 消息写成「短类名: null」。
- 修改时处理器名改成其它未删除任务在用的名字报 1_001_001_001，Java 不校验。创建时库里已有多行同名，按系统异常（同 Java）。
- 创建时「不再触发」在插入之后校验（同 Java 源码顺序），写库被锁挡到一次性表达式的唯一时刻过去时创建得 500；Go 在写库前后各算一次，写库期间最后一次触发已过时同样回滚、报系统异常。修改时 PHP 在写库前校验，与 Java 源码顺序相反。两者都未经 Java 实跑。
- `get_next_times` 的 `count` 缺省 5、上限 10000，Java 不限。
- `demoJob` 各租户按编号升序依次执行，Java `parallelStream` 并行。Java 的 1_001_001_007（Bean 类型不对）在 PHP 里不会出现。

### PostgreSQL 主业务库

`YUDAO_DATABASE_URL` 为 `postgres://`、`postgresql://` 时用 `pdo_pgsql`，表由根 `sql/postgresql/ruoyi-vue-pro.sql` 原样建立。

- 主键：表没有默认值，`Db::insert`、`Db::insertRow` 插入前取 `<表名>_seq` 的 nextval，刷新令牌取 `system_oauth2_access_token_seq`（`Db::SEQUENCE_OVERRIDES`，同 Java `@KeySequence`）。请求里的 `id` 一律被序列覆盖，与 Java 在 PostgreSQL 上相同。不用 ThinkORM 的 `insertGetId` 与 `insertAll`。
- 类型：`deleted` 是 int2，其余 `bit(1)` 列是 bool（`Db::bit`）；`infra_file_content.content` 是 bytea，写入经 `Db::binary`，读出可能是流（`Db::readBinary`）。
- 时间：timestamp 存到微秒。PHP 写入的当前时间到秒，Java 带小数；请求里带小数的时间按微秒存入，读回时 `Db::parseTime` 认可选的 `.ffffff`，响应仍是毫秒时间戳。
- 方言：`Db::findInSet` 照 Java `DbTypeEnum` 用 `POSITION` 写法；日志清理的分批物理删除用 `DELETE … WHERE id IN (SELECT id … LIMIT n)`；READ COMMITTED 在事务开启之后设置，MySQL 在开启前。
- 命名锁：用会话级 advisory 锁，键为 `hashtextextended(前缀 || 库名 || ':' || 键, 0)`，每 50 毫秒 `pg_try_advisory_lock` 一次直到期限。短信签发、社交身份、处理器名三处共用。
- openGauss 通过相同的 pgsql 配置连接，兼容版本为 9.2：`framework/db/PostgresConnection` 通过 `pg_get_serial_sequence` 识别自增列。下面的校准脚本依赖新版目录，不能直接用于 openGauss。

部署前提：根 SQL 导入后，租户序列落后于种子数据里已用的租户编号，首次创建租户会报 1_002_002_001 并回滚，Java 同样如此。

- 部署方导入根 SQL 后、首次写入前停服执行：

  ```bash
  psql -X -v ON_ERROR_STOP=1 -d <库名> -f php/deploy/postgresql-after-import.sql
  ```

- 脚本把 `system_tenant_seq` 推到 `system_tenant.id` 与所有整数 `tenant_id` 列的最大编号，把 `system_oauth2_access_token_seq` 推到两张令牌表的最大编号。只前移、不回退，可重复执行。脚本关闭行级安全，权限不足或受策略影响时报错退出，序列不动。
- 访问日志按请求头记下租户编号，任何带不存在租户编号的请求都会抬高「已用编号」：启动诊断随之报落后，再执行脚本会把序列推得很远。
- 调度进程启动时经 `framework/db/SequenceCheck` 只读检查这两个序列，落后或无法判断时记警告，照常启动。FPM 不在每个请求里检查。
- `php think yudao:db-check` 做同样的检查：都正常或主业务库不是 PostgreSQL 时退出码 0，有落后的为 1，没有落后但有判断不了的为 2（没有序列的 SELECT 权限，或候选表对当前账号启用了行级安全）。部署脚本只把 0 当作通过。

### SQL Server 主业务库

`YUDAO_DATABASE_URL` 写 `sqlserver://用户:密码@主机:端口/库名[?encrypt=…&trustServerCertificate=…]`，两个参数同 mssql-jdbc，默认加密并校验证书。表由根 `sql/sqlserver/ruoyi-vue-pro.sql` 原样建立。

- 驱动：默认镜像不带，构建时加 `--build-arg WITH_SQLSERVER=1`（ODBC Driver 18 与 pdo_sqlsrv，构建即接受微软的许可条款）。
- 主键：表用 IDENTITY。请求里的 `id` 为 0 或没给时由数据库生成；给出其它编号时数据库拒绝（错误 544），按系统异常返回，不打开 `IDENTITY_INSERT`。
- 锁：`lock(true)` 写成 `WITH (XLOCK, ROWLOCK)`，共享锁写成 `WITH (REPEATABLEREAD, ROWLOCK)`；不用 `UPDLOCK`，它与共享锁相容，建租户与删套餐会同时通过检查。命名锁用会话级 `sp_getapplock`，按库隔离。会话级 `SET`（隔离级别、`LOCK_TIMEOUT`）用 `$conn->connect()->exec()`：ThinkORM 的 `execute` 走预处理，语句返回后设置即失效。
- 查询：分页用 `OFFSET … FETCH`，多选列用 `OPENJSON` 匹配，逗号列表用 `CHARINDEX`，批量清理用 `DELETE TOP`。
- 代码生成的 Java 类型按 Generator 的 `SqlServerTypeConvert` 换算。数据源不支持命名实例（`主机\实例`）。
- 一条语句最多 2100 个参数，`IN` 的编号更多时会失败。

### Oracle 镜像

`docker/php-oracle.Dockerfile` 只提供带 pdo_oci 的 PHP 环境，不代表服务支持 Oracle：`YUDAO_DATABASE_URL` 和数据源配置都不接受 Oracle 地址。运行结果记在 [e2e/进度.md](../e2e/进度.md)。

```bash
docker build -f php/docker/php-oracle.Dockerfile -t yudao-family-php:8.4-oracle php/docker
```

- Oracle Instant Client 依赖 glibc，装不进默认的 Alpine 镜像，所以单独用 Debian 版的 `php:8.4-fpm`。构建时从 Oracle 官网下载，构建即接受 Oracle 的许可条款。
- Instant Client 取下载时的最新版，没有固定版本，也不校验摘要。要求可复现时先固定版本再构建。pdo_oci 固定为 1.2.0。
- 不含 pdo_pgsql、pdo_sqlsrv 和 RabbitMQ、Kafka 扩展，不能代替默认镜像。
