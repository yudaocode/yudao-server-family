# Python 实现约定

继承[根规范](../AGENTS.md)，这里只写 Python 的做法。令牌、提交后副作用等家族约定以 [Rust 规范](../rust/AGENTS.md)和 [Go 规范](../go/AGENTS.md)的对应章节为准，本文件写 Python 的落点和要额外防的坑。验收进度和未验项见 [e2e/进度.md](../e2e/进度.md)。

## 1. 范围与技术栈

- 范围是芋道 Java 后端的 System 与 Infra，独立运行，每个服务进程一个 worker。多实例部署时分别配置集群调度和广播推送（第 9 节）。目录按单包 FastAPI 分层。首批对照的管理端是 Vue3 Element Plus。
- 不在范围：mock 登录、OAuth2 授权码模式与开放接口（`/system/oauth2/*`）、小程序订阅消息（`send-subscribe-message`）。
- App 匿名接口：地区树、按域名查询租户与按类型查询启用字典数据。管理员令牌不能访问会员端。
- 数据库按 `YUDAO_DATABASE_URL` 的协议选驱动：MySQL 协议用 asyncmy，PostgreSQL 协议用 asyncpg，Oracle 用 python-oracledb，SQL Server 用 mssql-python。后两种是可选依赖，用 `uv sync --frozen --extra oracle` 或 `--extra sqlserver` 安装。没有运行记录的数据库不算已支持，见 [e2e/进度.md](../e2e/进度.md)。
- 改动 `pyproject.toml`、验收命令或 E2E 入口时，在同一次变更里更新本文件。

### 配置

服务入口是 `python -m app.main`，在 `python/` 下运行。配置全部来自环境变量，由 `app/config.py` 读取。配置错误的退出码是 2，启动失败（库表缺列、Redis 不通）是 1，错误信息不回显连接串原值。时长写成 `25s`、`500ms` 或毫秒整数。

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `YUDAO_DATABASE_URL` | 必填 | `mysql://`、`postgres://`（`postgresql://`）、`oracle://` 或 `sqlserver://`，后接 `用户:密码@主机:端口/库名`，Oracle 的库名位置写服务名。PostgreSQL 只接受 `sslmode`、`application_name`，SQL Server 只接受 `encrypt`、`trustServerCertificate`，Oracle 不接受查询参数 |
| `YUDAO_REDIS_URL` | 必填 | |
| `YUDAO_SERVER_ADDR` | `127.0.0.1:48080` | 端口 0 取随机端口，实际地址见 JSON 日志「开始监听」 |
| `YUDAO_TIME_ZONE` | `Asia/Shanghai` | |
| `YUDAO_LOG_LEVEL` | `info` | debug、info、warn、error |
| `YUDAO_DATABASE_MAX_OPEN_CONNS` | 见 `DEFAULT_MAX_OPEN_CONNS` | 连接池上限，正整数 |
| `YUDAO_CAPTCHA_ENABLE`、`YUDAO_CAPTCHA_TYPE`、`YUDAO_CAPTCHA_WATER_MARK` | `true`、`blockPuzzle`、芋道源码 | 类型另有 `clickWord`、`pictureWord` |
| `YUDAO_ACCESS_LOG_ENABLE` | `true` | 只管 API 访问日志，错误日志总是记录 |
| `YUDAO_ENCRYPTOR_PASSWORD` | 同 Java | 加密字段的 AES 密钥，16、24 或 32 字节 |
| `YUDAO_SMS_CODE_BEGIN`、`YUDAO_SMS_CODE_END` | 100000、999999 | 0 ≤ 开始 ≤ 结束 ≤ 999999 |
| `YUDAO_OPENAPI_ENABLE` | `true` | 接口文档，第 4 节 |
| `YUDAO_JOB_CLUSTER_ENABLE` | `false` | 定时任务集群模式，第 9 节 |
| `YUDAO_WEBSOCKET_ENABLE` | `true` | |
| `YUDAO_SSE_ENABLE` | `false` | 其余为 `YUDAO_SSE_HEARTBEAT_INTERVAL`、`YUDAO_SSE_EMITTER_TIMEOUT`、`YUDAO_SSE_RETRY_INTERVAL`、`YUDAO_SSE_SEND_TIMEOUT`、`YUDAO_SSE_MAX_SEND_FAILURES` |
| `YUDAO_WEBSOCKET_SENDER_*`、`YUDAO_SSE_SENDER_*` | `local` | 推送发送器与 MQ 地址，第 9 节 |
| `YUDAO_PUSH_RECHECK_INTERVAL` | `25s` | 推送连接的令牌复核间隔，WebSocket 与 SSE 共用，至少 1 毫秒 |
| `YUDAO_WEBSOCKET_CREDENTIAL_CHECK_INTERVAL` | 未设置 | 只作用于 WebSocket，设置时优先于上一项 |
| `YUDAO_SOCIAL_API_BASE_OVERRIDE` | 空 | 只供测试，只接受 `http://127.0.0.1:端口`，启动时打 WARN |

## 2. 已确认的选型

| 方面 | 选择 |
| --- | --- |
| 运行时 | Python 3.12（`requires-python = ">=3.12,<3.13"`）、uv 锁文件、asyncio、Uvicorn 单 worker（h11） |
| HTTP | FastAPI + Pydantic v2，自有异常处理器 |
| 数据访问 | SQLAlchemy 2.x asyncio，只作查询构造；驱动见第 1 节 |
| Redis | redis-py 的 asyncio 客户端 |
| 令牌与密码 | `uuid.uuid4().hex`；密码用 bcrypt 包，与 Java 哈希双向互认 |
| 调度 | 按 Apache-2.0 移植 Quartz 2.5.2 的 `CronExpression`，自行实现调度 |
| 推送 | 默认进程内，可选跨实例广播；WebSocket 用 Starlette 加 Uvicorn 的 wsproto 协议实现，SSE 是自写的 ASGI 流式响应 |
| 验证码 | 服务端自实现，Pillow 出图；AES/ECB 与 PKCS#7 用 cryptography 包 |
| 日志 | 标准库 `logging` 输出 JSON |
| 出站 HTTP | httpx，不用第三方社交平台 SDK |
| 短信 | httpx 直接签名请求各渠道，不引入云厂商 SDK；验证码计数用 Redis Lua（同 Java 的脚本） |
| 邮件 | 标准库 asyncio 流 + ssl 自写 SMTP 客户端，Jsoup 规则自行移植，不引入邮件与 HTML 解析库 |
| Excel | 标准库自写 XLSX 读写，不引入 openpyxl |
| 外置存储 | S3 自写 SigV4 签名 + httpx，FTP 用标准库 ftplib，SFTP 用 paramiko |
| 接口文档 | FastAPI 生成 OpenAPI 3，`framework/web/openapi.py` 补参数、响应结构与分组说明 |
| 测试 | pytest + pytest-asyncio + HTTPX（ASGITransport）；ruff；mypy（strict）；import-linter |
| 代码生成 | Jinja2 |

选型依据与待定事项见第 12 节。

## 3. 目录与依赖方向

```text
python/
├── pyproject.toml          # 项目清单，依赖锁在同目录的 uv.lock
├── app/
│   ├── main.py             # FastAPI 实例、中间件与启动入口（python -m app.main）
│   ├── assembly.py         # 启动装配：构造 service 与推送组件（Services）
│   ├── routes.py           # 路由注册：/admin-api 路由组、SSE 与 WebSocket 挂载
│   ├── lifecycle.py        # 资源打开与表结构检查、停机顺序、uvicorn Server
│   ├── config.py           # 环境变量配置
│   ├── framework/          # 跨业务能力：common/（enums、exception、pojo、util）、config/、db/、web/、security/ …
│   ├── system/
│   │   ├── dept/ post/ dict/ … # 每个功能 router、service、repository、schemas
│   │   ├── models/             # 本模块共用的表映射
│   │   └── enums/              # 每个枚举一个文件；error_code.py 的数值和文案与 Java ErrorCodeConstants 一致
│   └── infra/
│       ├── config/ datasource/ … # 同上；models/、enums/ 同 system
│       ├── file/           # 文件配置、存储器（client/：DB、LOCAL、FTP、SFTP、S3）、文件管理与下载；filetype/ 是 tika-core 类型识别的移植
│       ├── codegen/        # 代码生成：engine/（模板执行、Python 字段类型）、meta/（表结构、命名转换）、templates/
│       ├── redis/ sse/ websocket/ # Redis 监控；SSE 的 get-config、send-demo；WebSocket 演示消息监听
│       └── api/            # 未建：只在 system 有实际跨模块调用时建（R9）
└── tests/                  # 单测与真库集成测试
```

| 包 | 允许导入的本仓库包 |
| --- | --- |
| `app.main`、`app.assembly`、`app.routes`、`app.lifecycle` | system、infra、framework |
| `app.system` | framework，以及 `app.infra.api` |
| `app.infra` | framework |
| `app.framework` | 无 |

- framework 的能力包按根规则第 5 节沿用固定 Java 9be291b8 starter 的实际子包名：已建 protection（`ratelimiter`、`idempotent`）、job（Java `yudao-spring-boot-starter-job`）；`lock4j`、`signature` 及 web 下的 `desensitize`、`encrypt`、`xss` 按需再建，不预建空实现（R15）；在线推送是 websocket、sse 两个包（同 Java `yudao-spring-boot-starter-websocket` 的两个子包），不另立 push。db 对应 Java mybatis starter 的 `mybatis`、`datasource`，名称保留（#3）。纯工具不对应 starter，放 `common/util/`（`text.py`、`collection.py`、`number.py`、`json.py`、`properties.py`），分页对象在 `common/pojo/page.py`、业务异常在 `common/exception/`、公共枚举在 `common/enums/`。现有 common、config（含 JSON 行日志 `logging.py`）、web（含 `multipart.py`、`disposition.py`）、security、tenant、datapermission、db、`common/util/number.py`（Java double、float 的数值转换：`Float.parseFloat` 单精度舍入、最短写法、`Double#valueOf`/`Float#valueOf`，生成代码的 Double、Float 字段在请求体、查询条件与写库时共用）、operatelog、apilog、redis、captcha、ip（同 Java biz-ip starter）、excel、mq、tasks、`common/util/json.py`（任意 JSON 值在 Java 侧的对象模型：Jackson 读成 `Map<String, Object>`、yudao ObjectMapper 写回与 `Object#toString`，同 Go `framework/common/util/json`；响应里经 `web.encoding.RawJson` 原样嵌入）、`common/util/properties.py`（JDK 17 `Properties#load` 与底层 `ConcurrentHashMap` 的遍历顺序，同 Go `framework/common/util/properties`）、websocket、sse（连接、会话与发送器，第 9 节；system 的公告推送直接用 `framework.websocket.sender`、`framework.sse.sender`，不经 `app.infra.api`）。纯工具按类型和行为命名（如 `text.trim_control`、`text.utf16_length`、`web.params.parse_number`），不用 `java_` 一类的来源前缀，对应的 Java 方法写在 docstring 里。业务表、业务 schema 和业务流程留在 system 或 infra。
- 模块改成包时，`__init__.py` 只重新导出公开名，实现按职责放同级文件（根规范第 9.1 节、R2、R22）。`framework/tasks.py` 不是领域能力，不收进 common（R14）。
- `system/permission/` 按 `role/`、`menu/`、`grant/` 分包，`system/social/provider/` 每个平台一个文件、文件名同 Rust。`infra/api/` 只在 system 有实际跨模块调用时建，参数配置现在经 `assembly.py` 注入的取值函数读取，不为统一目录加转发层（R9）。
- 公告推送直接用 `framework.websocket.sender`、`framework.sse.sender`，这是根规范第 9.3 节列明的例外（R9）。
- 测试资源留在 `tests/**/fixtures/`、`tests/**/testdata/`。`excel-compat/` 是 openpyxl 写出样例，独立 venv，不进主依赖（R19）。生成器 `tools/gen_apilog_routes.py` 登记命令、输入与输出（R11）。
- framework 需要业务能力时（令牌校验、权限判定、租户校验、字典、操作日志和 API 日志的写入），在 framework 定义 `Protocol`，由 system 或 infra 实现，`assembly.py` 装配注入。
- Python 不拦循环导入，上表的方向用 import-linter 守住（`pyproject.toml` 的 `[tool.importlinter]`），纳入验收命令。现有三条契约：framework 不导入 system、infra、config 与入口（main、assembly、routes、lifecycle，下同）；system 不导入入口、config、infra（`app.infra.api` 建立后改为只放行该包）；infra 不导入 system、入口、config。
- 不建 Alembic 目录，不预先建空文件或空层。函数名取 Java 方法名的 snake_case，方便对照。

## 4. 路由、校验与线格式

- 路由函数只做三件事：取参、调用 service、包装响应。`Request`、`Response` 等 Starlette 类型只出现在 router 和 `framework/web`。
- 下列默认行为在 `framework/web` 统一处理：
  - FastAPI 校验失败默认返回 422。改成 HTTP 200，`code` 为 400，`msg` 是「请求参数不正确:」加首个字段的文案。文案取自 Java VO 的注解，写在 schema 上，不用 Pydantic 的默认文案。多个字段同时违规时按 schema 字段声明顺序取第一个（同 Go 第 4 节）；Java 不保证这个顺序，记在第 13 节，共用 E2E 只断言单字段失败（[e2e/AGENTS.md](../e2e/AGENTS.md) 第 2 节）。
  - Vue3 用 qs 的 `allowDots` 发查询参数，数组是 `ids[0]=1` 形式。FastAPI 默认按重复的键解析列表，点号写法和下标数组都要从原始查询串自己解析，并设定下标和参数个数的上限，超出时按参数错误处理。
  - 标量转换按字段目标类型，以固定 Java DTO 的实际字段和 Jackson 2.21.4 的默认行为对照，不按类型大类统一推断。已核对的空串情形：`String` 字段保持空串；`Long` 字段视为 null（`UserSaveReqVO.deptId`）；`Set<Long>` 字段报「请求参数类型错误」，不转 null（`UserSaveReqVO.postIds`）；`byte[]`、`char[]` 得到空数组；`Map<String, Object>` 字段（`NotifyTemplateSendReqVO.templateParams`、`FileConfigSaveReqVO.config`）本身收到空串或只有空白的字符串报「请求参数类型错误:」，其它非对象值报「请求参数类型错误:字段」（NotifyProbe 实跑，`body.convert_map`），对象成员里的 `""` 值原样保留。其它类型按实际字段和反序列化器逐个对照。数字和布尔与字符串互转按 Jackson 默认：字符串字段收到数字或布尔转成字符串，数值、布尔字段收到对应的字符串转成该类型。实现可以像 Rust `framework::web` 的 `parse_json_body` 那样先按目标类型解析、出错再修正，但不照搬它对可空集合的放宽（Rust「与 Java 的差异」）。
- 落点：路由函数只收 `Request`，FastAPI 不解析请求体和参数。`framework/web/routing.py` 的 `RouteGroup.route` 登记路由与 `Guard` 依赖（顺序：令牌识别 → 登录 → 租户 → 切换租户），`request.py` 的 `bind_json` 按 `body.py` 的 Jackson 规则逐成员解析（文档顺序、首错即停，`Int32`、`Int64` 标注整数宽度，`Int64List` 为 `Set<Long>`/`List<Long>` 且原位保留 null 成员，`DateTime` 为 LocalDateTime 并按 yudao `TimestampLocalDateTimeDeserializer` 取毫秒时间戳、ISO-8601 或常见日期格式，`StringList` 为 `List<String>` 且 null 成员按系统异常拒绝），再由 `validation.py` 按字段声明顺序取首个违规（`NotNull`、`NotEmpty`、`NotBlank`、`Size`、`Length`、`Pattern`、`Email`、`InEnum` 带 Java 文案）；权限码在参数绑定之后由 `tenant_scope()` / `data_scope()` / `authorize()` 判定。`@RequestParam` 与 GET 查询对象在 `web/params.py`：`required_long`、`required_long_list`（`LongList` 记 null 成员位置）按 Spring 6.2 `NumberUtils.parseNumber`（去全部空白、`0x`/`#` 十六进制）与 MethodArgumentTypeMismatchException 文案；`QueryBinder` 按 Spring 6.2.19 `WebDataBinder.doBind` 绑定：原始参数按名字排序应用，`!name` 默认值、`_name` 标记（Boolean 为 false、数组为空、其它为 null）、`name[]` 依次追加且只在没有 `name` 时生效；字段转换错误按「原始 < 默认值 < 标记 < `[]` 改写」分组、组内按参数名排序取第一个，再按登记顺序校验。标量字段的 `name[...]` 下标（`InvalidPropertyException`）与对 null 的标量走 `name.x` 嵌套路径按系统异常，String 的嵌套路径自动增长成 `""`；重复参数取第一个值转换，失败时数字与 Boolean 按逗号拼接的原文出文案（`String[]` 来源），时间按第一个值；时间类型的文案按 VO 字段注解的源码顺序列出 `@Schema`、`@DateTimeFormat`（生成 VO 每个字段都有 `@Schema`，手写 VO 由路由传 `SCHEMA_FIRST`/`FORMAT_FIRST`）。`tests/framework/fixtures/query_object_bind_probe.tsv` 是固定 Java 9be291b8 `JobLogPageReqVO` 与生成样式 VO 的 200 条实跑结果（`QueryObjectBindProbe.java`），单测逐条比对。还没有接口用到 `allowDots` 的点号写法，未实现，第一个用到的接口补上。
- 未登录、无权限、业务异常和兜底异常由自有异常处理器转成 HTTP 200 加 `code` / `msg`，按根规范第 4 节。拒绝按发生的层次处理，不按成功响应的形式整类排除：认证、权限这一层先拒绝的，下载、导出和 SSE 也照样返回这套 JSON，例如 Java 里未登录的 `/infra/sse/connect` 初始请求被安全管线拦下，返回 HTTP 200 加 `code` 401。进入处理函数之后的分支按 Java 该处理函数的实际状态码和内容类型返回：Java `SseController#connect` 里用户上下文不完整是 HTTP 401、`clientId` 不合法是 HTTP 400、首帧发送或注册失败是 HTTP 503，都是空响应体（固定 Java `SseController#connect`）；下载读取失败、路由边界的错误同样照 Java 实际行为。`/infra/ws` 在 Java 的安全管线里放行，未登录由握手拦截器拒绝，各分支按 Java 握手的实际响应逐一对照，不从 SSE 的结果推导。
- 响应模型放在公共基类里：字段别名统一为 camelCase，不开 `exclude_none`（空值照常输出 `null`），空列表输出 `[]`；整数按根规范第 4 节的边界输出数字或字符串；时间输出毫秒时间戳并使用显式配置的时区。各 schema 不各写一套。
- 每条路由用 FastAPI 依赖登记 Java 的权限码，字符串与 `@PreAuthorize` 一致：菜单查不到就拒绝，`super_admin` 放行，免登录的接口显式标出。
- FastAPI 的 `GET /v3/api-docs`（JSON）和 `/doc.html` 沿用已有公开入口，`YUDAO_OPENAPI_ENABLE=true` 开启，未设置时保持原有行为；设为 `false` 同时关闭。路由只收 `Request`，新增或修改参数时在 `RouteGroup.route` 同步标明 `query`、`body` 或上传、回调参数，鉴权和租户头从 `Access` 生成。返回统一 JSON 的接口用 `result` 标出 `data` 的类型（`X`、`list[X]`、`PageResult[X]`）；导出、下载、SSE、验证码不标，文档里不写成 JSON。分组与说明取 `apilog.routes` 登记的 Java `@Tag`、`@Operation`，与访问日志共用一张表。时间按线格式描述：日期时间是毫秒时间戳，响应里的日期、时间是整数数组。

## 5. Service 与错误

- Service 和 Repository 默认是具体的类或函数。`Protocol` 只用在 framework 反向调用业务（第 3 节）和确有多个实现的地方，例如文件存储、推送发送器、验证码存储。
- 业务错误抛 framework 定义的业务异常，带 Java 的错误码和文案，由异常处理器转成响应。service 不构造 HTTP 响应。
- 写操作先校验后落库，校验拆成 `validate_` 开头的函数。
- Java 没有的缓存不加。缓存名、键格式和失效时机照 Java。
- 阻塞调用（Pillow 出图、Excel、BCrypt、同步的存储客户端）放到线程池，不在事件循环里直接跑。

## 6. Repository、SQLAlchemy、租户与数据范围

- SQLAlchemy 只当查询构造用：读用 `select()` 拼条件，写用显式的 `insert()`、`update()` 并列出要写的列。不用 Alembic，不用 `with_loader_criteria` 或事件钩子隐式加条件。
- repository 函数通过参数接收 `AsyncSession`，在连接池和事务上都能运行，自己不开启也不提交事务。会话不放进 `contextvars`。
- MySQL `bit(1)` 列读成布尔、零值更新、时间列与时区由 `tests/integration/test_db_basics.py` 在真库验证（`framework/db/types.py` 的 `Bit`、`LocalDateTime`，时区挂在方言上，默认 `Asia/Shanghai`，`YUDAO_TIME_ZONE` 可配）。SQLAlchemy 2 的 `Row` 自带 `t`、`count` 等属性，原生 SQL 按列别名取值会被遮住，按位置解包或用 `.mappings()`。PostgreSQL（asyncpg，同 Go 参照的做法）：所有插入经 `insert_returning_id`，先取序列的 nextval 写入 id（`<表名>_seq`；`@KeySequence` 不同名的登记在 `db.SEQUENCE_OVERRIDES`，9be291b 只有刷新令牌取 `system_oauth2_access_token_seq`，见第 13 节），对应 Java 在 PostgreSQL 上的 `IdType.INPUT` + `@KeySequence`（请求里带的 id 不生效；MySQL 照 `auto_id` 写正数 id）；`Bit` 在 PostgreSQL 是 bool，逻辑删除列用 `Deleted`（PostgreSQL 脚本里是 int2，读写都是 0/1）；`system_social_user`、`system_social_user_bind` 的主键是 numeric(20,0)，用 `NumericId` 读回 int；`FIND_IN_SET` 经 `db.find_in_set` 按方言生成（PostgreSQL 用 `POSITION`）；启动检查按 `current_schema()`。PostgreSQL 的超长字符串（超出部分全是空格时截掉）、NOT NULL 列写 null 报错，与 MySQL strict 一致；时间列保留微秒（MySQL datetime 到秒）。主键生成和逻辑删除（查询加 `deleted = 0`，删除写 `deleted = 1`）都经 `framework/db` 的统一入口，各 repository 不自己处理。
- `create_time`、`update_time`、`creator`、`updater` 由应用写入。
- 租户按根规范第 5 节和 Go 第 6 节：repository 函数必须有租户作用域参数，从 `framework/tenant` 的入口取已经加好条件的查询。不用 `contextvars` 加全局条件，它在后台任务里没有请求上下文，漏了看不出来。`contextvars` 只用来带请求编号和日志字段。
- 每个业务模块一份忽略租户的表清单，对应 Java 的 `@TenantIgnore` 实体，逐项写依据。临时忽略租户显式构造并写明原因。
- 数据范围只在 `system_users`、`system_dept` 两个 repository 里显式拼条件，规则同 Go 第 6 节，不用切面改写查询。缺少登录用户上下文时拒绝请求，关闭数据范围用显式参数并写明原因。实现：`framework/datapermission/dept.py` 的 `DataScope`（`users()`、`dept()` 生成条件，`DataScope.ignore(原因)` 显式关闭），`web/security.data_scope(request)` 按请求取一次（未登录、非管理员、跨租户访问时不生效；已登录的管理员没有租户上下文时按系统异常，不放开范围），后端 `PermissionService.get_dept_data_permission` 对照 PermissionServiceImpl#getDeptDataPermission。
- 业务 SQL 留在所属功能的 repository 里。`framework/db` 只放与业务表无关的方言辅助。
- TiDB 使用 MySQL 连接串，部署时需启用 `tidb_enable_shared_lock_promotion`，将共享锁提升为排他锁，避免登录和套餐校验的锁定读失效。测试由 `e2e/support/tidb.sh` 在独立库启用。金仓 PG 模式使用 PostgreSQL 连接串，SQLAlchemy 的 asyncpg 方言按 `SHOW server_version_num` 读取兼容版本，避免解析金仓产品版本。
- Oracle、SQL Server 的方言在 `framework/db/dialects.py`，业务 SQL 里遇到的差异收进 `framework/db`，不各写一套：
  - Oracle 用 python-oracledb 的 thin 模式（原生 asyncio）。主键同样先取 `<表名>_seq`；布尔与逻辑删除列是 `number(1)`，按数字读写；没有行级共享锁，用 `FOR UPDATE` 代替，且不与行数限制同用。命名锁是随事务释放的 `DBMS_LOCK`，需要库管理员执行 `GRANT EXECUTE ON DBMS_LOCK TO <应用用户>`。
  - SQL Server 的 mssql-python 只有同步接口，经 `threaded.py` 放到线程里执行。主键是自增列，由数据库生成；请求里带的编号照写，由数据库报错（同 Java），不打开 `IDENTITY_INSERT`。`FOR UPDATE`、`FOR SHARE` 都换成表提示 `WITH (UPDLOCK, ROWLOCK)`，只支持单表的加锁查询。命名锁是随事务释放的 `sp_getapplock`。
  - 代码生成能读 MySQL、PostgreSQL 主库和 Oracle 主库的表结构，Oracle 只读当前 schema 的普通表。主库是 SQL Server 时，列表、导入、同步都按系统异常。
- OceanBase 使用 MySQL 连接串，首次取命名锁时按 `VERSION()` 识别。并发首次 `GET_LOCK` 同一名字时各会话可能都返回成功，所以 `Database.locked_transaction` 先照 MySQL 取 `GET_LOCK(锁名, 0)`，被占用时立即按锁忙；取到后再在事务里插入并立即删除一行占位行（`LockRow` 登记表名与没有默认值的非空列，主键是由锁名算出的负数），行锁保留到事务结束。只有几个会话同时取到锁时，后来的才在占位行上等前一个结束，期间占用一条连接池连接，时长由数据库的锁等待超时决定；等锁超时（错误码 1205）按锁忙，其它错误按系统异常。不能只用占位行：第二次签发会等第一次提交，做不到立即拒绝。新增使用命名锁的功能时，同批登记它的 `LockRow`。

## 7. 事务与提交后的副作用

- 语义同 Go 第 7 节：最外层 service 开启事务，把 `AsyncSession` 作为参数传给内层 service 和 repository，任一步失败整体回滚。Java 方法指定了隔离级别时沿用。
- 不用 SQLAlchemy 的 `after_commit` 事件派发副作用。提交之后还要再等别的步骤时（`Database.locked_transaction` 的 MySQL 释放命名锁、归还连接），用 `framework.db.after_commit` 在会话上登记回调，事务确认提交后、让出事件循环之前由 `locked_transaction` 同步调用，回调里只 `PostCommitTasks.start` 启动任务；之后调用方 `wait` 等它，被取消时 `detach`（任务照常执行完，失败只记日志）。目前用在短信验证码签发（第 13 节）。
- 漏写 `await` 的协程不会执行，靠 lint 和类型检查拦住。
- 客户端断开时 ASGI 服务器可能取消处理协程。取消发生在提交之前时事务回滚，按整体回滚处理；已经提交的不受影响。提交之后的清缓存和派发用 `asyncio.shield` 一类的手段保护，不随请求取消。Java 只实跑过短信验证码签发：客户端断开后照常提交并发送一次（`e2e/tests/test_system_sms.py` 的断开用例）。其它接口没有逐个对照。
- 确认提交成功后，最外层 service 直接清理相关缓存，再派发成功的操作日志和本次写入产生的推送。回滚或提交结果不确定时不派发。不建提交后队列和 outbox。
- 权限撤销和令牌失效以数据库为准，查询失败时拒绝授权。日志和在线推送尽力交付，进程崩溃时可能丢失。

## 8. 认证、缓存与验证码

- 令牌用 `uuid.uuid4().hex`，正好是 32 位小写十六进制。表、Redis 键和租户语义按 Rust 第 9 节：按令牌值识别是全局的，刷新、登出只在令牌所属租户内进行，签发与撤销按同一顺序加行锁。不用 JWT，RuoYi-FastAPI 的不透明令牌写法可以参考。
- 密码用 bcrypt 包，强度与 Java 一致，与 Spring Security `BCryptPasswordEncoder` 双向互认（ASCII、首尾空格、中文、四字节字符、NUL、71 与 72 字节的样本）。73 字节明文两端编码都拒绝。
- 实现：`system/oauth2/token_service.py`，鉴权每次查库，Redis `oauth2_access_token:{token}` 按 Java 的 JSON 字段顺序在提交后写入、撤销后删除，写入失败只记日志。提交后的任务经 `framework/tasks.py` 的 `PostCommitTasks` 执行：保留强引用、不随请求取消，停机时先有界等待（10 秒，超时取消）再关 Redis 和数据库（`app.state.shutdown`）。登录时更新最后登录信息（排他锁锁住用户行）、签发（FOR SHARE 复核启用、插入刷新与访问令牌）、写成功日志在同一事务里，全部查询用这个事务的会话，连接池只有一条连接也不会自锁；刷新再 FOR UPDATE 锁刷新令牌行；登出删除同一刷新令牌下的全部访问令牌与刷新令牌。
- 令牌的请求参数按 Servlet `getParameter`：请求头 `Authorization` 为空时取查询串或表单里第一个名为 `token` 的值，不认 `token[]`。
- Redis 键名、TTL 和租户后缀照 Java。一次性消费用 `GETDEL`。
- 验证码按家族做法：
  - 支持 `blockPuzzle`、`clickWord`、`pictureWord` 三种模式，默认 `blockPuzzle`，一次部署配置一种。键格式与 Java 一致。
  - 服务端逻辑在 `framework/captcha` 自实现：挑战生成、距离或坐标判定、过期、一二级票据的原子消费和登录时的二次校验。AJ-Captcha 官方仓没有 Python 实现；Java 基线与 AJ-Captcha 示例（含官方 Go 示例）只用来对照接口、图片格式和前端行为，`pictureWord` 按 Java 的 `PictureWordCaptchaServiceImpl`。
  - 第三方依赖只用于通用的图像合成和字体渲染，用 Pillow。字体随包内嵌并附许可。
  - 验收覆盖三种模式的获取、校验、登录二次校验，以及失败、过期和重复提交，连接真实 Redis，并与 Vue3 的三种组件联调。
  - 实现在 `framework/captcha/`（`engine.py`、`draw.py`、`codec.py`，图片与字体在 `assets/`，与 Go 同源并附许可），配置 `YUDAO_CAPTCHA_ENABLE`（默认开启）、`YUDAO_CAPTCHA_TYPE`（默认 `blockPuzzle`）、`YUDAO_CAPTCHA_WATER_MARK`。AJ 的 `pointJson` 按它手写的 `,`、`:` 切分解析，前端发的是紧凑 JSON，带空格的 JSON 不保证能解析（与 Java 相同）；坐标数字按 Java `Double.valueOf` 只认 ASCII 数字。二次校验只把空串当作未填写（AJ `StringUtils.isEmpty`），空白票据按缓存不存在返回「验证码已失效」。HAN_ZI 字表与算法来源见 `framework/captcha/NOTICE.txt`（AJ-Captcha，Apache-2.0，许可全文同目录）。

## 9. 调度、推送、文件与日志

- **调度**：任务生命周期、本地模式、执行约束（含手动触发）与集群模式按 Go 第 9 节「调度」「两种模式共用的执行约束」「集群模式」三条。错过的触发同 Quartz：处理器忙时到点的等执行结束后补，暂停时留下计划时刻、恢复后接着补；落后不超过 60 秒的逐个补，超过的只补一次、再从当前时刻起算。启动和「同步」从当前时刻重算。Python 按 Apache-2.0 移植 Quartz 2.5.2 的 `CronExpression`，自行实现本地调度。阻塞调用放入线程池，避免影响事件循环上的时钟和续租。默认本地模式只在单 worker 里调度。
  - 定时任务日志的查询在 `infra/job/log.py`：`/infra/job-log/get`、`/page`，权限码 `infra:job:query`，规则照 JobLogController、JobLogMapper#selectPage（第 13 节）。
  - `framework/job/` 移植 Quartz 2.5.2 `CronExpression`（`cron.py`、`cron_next.py` 等，Apache-2.0，修改说明见同目录 `LICENSE`、`NOTICE`），`tests/framework/job/test_cron.py` 对 Go 参照的 9740 条 Quartz 实跑样本（`testdata/quartz_probe.tsv.gz`，每条 5 次触发）与年份上界样本逐条一致；`scheduler.py` 移植 Go 参照 `scheduler.go`（同一处理器串行、错过的触发逐个补、手动触发排队、重试与 execute_index、停止的宽限与执行日志时限，见模块说明），`handler.py` 是处理器协议与 `NoSuchBeanDefinitionException`、根因文案。`infra/job/` 是任务管理（`/infra/job/*`：创建、修改、改状态、删除、批量删除、执行一次、同步、下次触发时间、分页与导出，校验顺序与错误码同 JobServiceImpl；任务改动与调度对齐在进程内锁里串行、放进不随请求取消的任务，见 `service.py` 说明）、执行日志写入与 `jobLogCleanJob`、`accessLogCleanJob`、`errorLogCleanJob`（`infra/logger/clean.py`、`framework/db/clean.py` 按截止时间分批物理删除）；`system/job/` 是 `tokenCleanJob`、`demoJob`（按租户统计，结果键序按 JDK 17 `ConcurrentHashMap` 遍历序模拟，600 组实跑对照 `tests/system/test_job.py`）。`lifecycle.start_services` 启动时按库同步调度，停机先 standby 再 stop。
  - 集群模式通过 `YUDAO_JOB_CLUSTER_ENABLE=true` 开启，默认关闭。各实例共享数据库和 Redis。认领、续租与释放见 `framework/job/cluster.py`、`claim.lua`、`owner.lua`。到点以 Redis 时钟为准：本机快时等到 Redis 到点再认领，提前超过 5 秒的放弃并记警告；迟到的不设宽限，按上面的规则补。取得执行锁才登记计划时刻，锁被占用时每 0.2 秒重试，不丢本次触发。自动触发认领出错时保留本次计划，用同一令牌再认领，间隔从 1 秒起逐次加 1 秒、最多 15 秒，Redis 恢复后按上面错过触发的规则补上；任务暂停、删除或停机时结束，并按自己的令牌尽力释放锁。应答丢失后再认领，锁还在自己手里，或登记这一时刻的是自己的令牌（计划时刻的键加 `:token`），仍算取得。取得锁后按库复核：到点触发用最新定义执行，任务已暂停、换了处理器或新表达式在这一刻不触发时不执行；手动触发只要任务还在，就按触发时的定义执行。「同步」在 Redis 里写入随机标记（`job:sync`，不用递增序号：Redis 数据丢失后序号从头计，可能与实例记下的旧值相同），其它实例每秒刷新时或恢复任务前发现标记变了，就从当前时刻重建自己的调度（含暂停的任务，处理器没有登记的也算），不补同步之前错过的触发；跟上之前约有 1 秒，其间仍可能补一次。续租出错只在上次确认的租期内重试，令牌已换或租期将尽即按失锁处理。手动触发连续 3 次连不上 Redis 时写失败日志。创建和修改任务按处理器名持有数据库命名锁，多实例并发同名只成功一个；锁忙时最多重试 5 秒，这个上限管不到 OceanBase 上等占位行的时间（第 6 节）。失锁时尽力取消处理器并停止重试，外部副作用由业务保证幂等。此开关只影响调度，推送独立配置。
- **推送**：按 Java 分成 `framework/websocket` 与 `framework/sse` 两个包（各自的会话、发送器），默认使用进程内发送器。公告推送按 Java 的 `transport` 参数选择，两套连接分别验收。规则同 Go 参照第 9 节「推送」，下面只写 Python 的落点：
  - 跨实例广播按 [Rust 第 9 节](../rust/AGENTS.md) 的 Java 报文与租户规则。分别设置 `YUDAO_WEBSOCKET_SENDER_TYPE`、`YUDAO_SSE_SENDER_TYPE`，可选 `local`（默认）、`redis`、`rabbitmq`、`kafka`、`rocketmq`。WebSocket 默认开启，用 `YUDAO_WEBSOCKET_ENABLE=false` 关闭。SSE 仍需 `YUDAO_SSE_ENABLE=true`。邮件等进程内事件不受影响。收到的消息缺事件编号或时间时保持 null、照常投递，SSE 此时不写 `id:` 行。Python 默认只安装 Redis 客户端。其它三种传输用 `uv sync --frozen --extra mq` 安装，启动用 `uv run --extra mq python -m app.main`。
  - Redis 复用 `YUDAO_REDIS_URL`。RabbitMQ（`YUDAO_RABBITMQ_URL`）每实例一个自动删除队列。Kafka（`YUDAO_KAFKA_BOOTSTRAP_SERVERS`）每实例独立读取启动时各分区的最新位置，发送失败只记日志。RocketMQ（`YUDAO_ROCKETMQ_NAME_SERVER`）用经典协议广播消费，主题由部署方预建；主题还没建时照常启动、记警告，SDK 定时重新分配队列；NameServer 连不上时启动失败（同 Java）。租户头不合法的消息不投递：Redis 忽略空串，Kafka、RabbitMQ 的空串也算不合法（同 Java），RocketMQ 见第 13 节「WebSocket」。地址与主题名默认值同 Rust，分别用 `YUDAO_WEBSOCKET_SENDER_`、`YUDAO_SSE_SENDER_` 加 `TOPIC`、`CONSUMER_GROUP`、`EXCHANGE`、`QUEUE` 覆盖。
  - WebSocket 的帧读写用 Uvicorn 的 wsproto 协议实现，`pyproject.toml` 加了 `wsproto`（Uvicorn 自带的另一种实现要 `websockets` 包，同样是额外的库；Starlette 只定义 ASGI 接口，不含协议实现）。Uvicorn 默认把带 `Upgrade: websocket` 的请求一律交给 WebSocket 协议、由 wsproto 按自己的规则拒绝，所以 `main.py` 用 `framework.websocket.handler.HandshakeH11Protocol`（h11 协议的子类）：只有通过 Spring 握手前置校验（方法、Upgrade、Connection、Key、版本）的请求才升级，其余照常作为 HTTP 请求到 `/infra/ws` 的 HTTP 路由，按 Spring 的状态码与文案回应。未登录的升级请求在 ASGI 里以 `websocket.http.response` 回 200、空响应体。`ws_max_size` 64 KiB，协商 permessage-deflate。
  - 会话（`websocket/session.py`）的写入用一把锁串行，单次发送限时 5 秒，超时或失败标记关闭；关闭帧只发一次，发出后最多等 5 秒对端的关闭帧。`/infra/ws` 不经过租户守卫与 API 日志（中间件只处理 HTTP），令牌从 `Authorization` 头或第一个 `token` 参数取得后调 `SecurityBackend.check_access_token`，失败按匿名。演示监听在 `infra/websocket/demo.py`。
  - SSE（`framework/sse`）：`/infra/sse/connect`、`/infra/sse/close` 登记在 FastAPI 应用上（不在 `/admin-api` 下），依赖 `web.security.NonApiGuard`（未登录 401 的统一结果，不过租户守卫，切换租户照常）。流式响应是自写的 ASGI `Response`：写出前持连接的发送锁，写出限时 `YUDAO_SSE_SEND_TIMEOUT`；心跳是 `asyncio` 后台任务，在应用 lifespan 里启动。`YUDAO_SSE_*` 的时长写成 Go 时长（`25s`、`500ms`）或毫秒整数，同 Go 参照。
  - 停机：`lifecycle.Server` 重写 Uvicorn 的 `shutdown`，先调 `close_long_connections`（SSE 发 `close` SHUTDOWN 并结束响应，WebSocket 全部会话发 1001），再按 Uvicorn 的顺序等待在途请求；否则长连接会一直占住优雅停机的等待。
  - 公告推送在 `system/notice/router.py`，直接用 framework 的两个发送器；SSE 关闭时 `routes.py` 传入 None，经 SSE 推送不发送、仍返回 true。
- **文件**：`FileClient` 接口，`storage` 取值和带 `@class` 的配置 JSON 照 Java。上传设大小上限。外置存储同 Java 先写对象再登记，登记失败保留写入的内容，不自动删除同名对象。规则同 Go 参照 `internal/infra/file`，差异见第 13 节：
  - `framework/web/multipart.py`、`disposition.py`：按 Tomcat 10.1.55 解析 `multipart/form-data`（上限取 Java 实际配置：整包 32 MiB、每个部件 16 MiB、部件数 50、部件头 512 字节、文本字段合计 2 MiB），文件部件写临时文件、请求结束删除；Spring `ContentDisposition` 取原始文件名；解析失败在过滤器之后、查找处理器之前报错（超限 400「上传文件过大，请调整后重试」，格式错误按系统异常）。
  - `infra/file/filetype/`：标准库移植 tika-core 3.3.1 的 `MimeTypes` 检测路径并内嵌同一份 `tika-mimetypes.xml`（Apache-2.0，见 `NOTICE`），用例表与 Go 参照共用（Java 探针生成）。
  - `infra/file/`：`client/config.py`（五种存储配置的字段、校验文案与 hutool `toBean` 转换，`@class` 先按全名、再按简名）、`client/clients.py`（`DbClient`：`infra_file_content`，读取取同配置同路径 `id` 最大的一行；`LocalClient`：`basePath` 之下逐级 `openat` 加 `O_NOFOLLOW`，上传先写同目录 `.upload.{随机}.tmp` 再改名替换，阻塞调用放线程池）、`config_service.py`（每次查库，按最新配置建客户端；本进程用过的客户端保留到重启，见第 13 节；设为主配置在一个事务里，单删、批删先检查再删，都照 Java 不加锁）、`service.py`（类型白名单与补扩展名、按 SHA-256 命名空文件名、`{目录/}yyyyMMdd/文件名`，上传先写内容再登记、删除先删内容再删记录，各自提交）、`url.py`（`HttpUtils` 路径编解码；`removeUrlQuery` 按 Go `url.Parse` 的语义，见第 13 节）、`attachment.py`（`writeAttachment` 的响应头，流式输出）、`router.py`（配置 8 个、文件 7 个管理端接口与下载）。测试上传的 `assets/erweima.jpg` 取自 Java 资源（MIT，`LICENSE-erweima.txt`）。
  - 下载 `/admin-api/infra/file/{configId}/get/**` 免登录、忽略租户：Starlette 的 `{path:path}` 对应 Spring 结尾的 `**`，另登记不带结尾段的 `/get`；路径放行按 Infra `SecurityConfiguration` 的 `/admin-api/infra/file/*/get/**` 不限方法（`PATH_PERMIT_ALL_TENANT_IGNORE`，`RouteGroup.is_permit_all_path`）。路径取原始请求 URI 里第一个 `/get/` 之后的部分（去掉查询串），按 `HttpUtils#decodeUrlPath` 解码（`+` 保持字面）；文件不存在 HTTP 404、空响应体；不设 `Content-Length`，不支持 Range；HEAD 只读头部识别类型后返回响应头。
- **Excel**：`framework/excel/` 用标准库读写 XLSX、读 CSV（规则移植 Go 参照 `framework/excel`，不引入 openpyxl）：导出响应不设置 `Content-Type` 与 `Content-Disposition`（Java 写出后设置头时响应已提交）；单元格按 Java 字段类型（Long 写文本、Integer/Short/Byte 写数值、LocalDateTime 写日期格 `yyyy-MM-dd HH:mm:ss`、null 不写单元格），列宽按内容；字典列（`dict_convert.py`）写字典标签，找不到为空串。导入按文件头识别格式，不是 XLSX、XLS 的都按 CSV 读（`csv_records.py`，规则同 commons-csv 1.14.1 `CSVFormat.DEFAULT`，不用标准库 `csv`；对照样本 `tests/framework/fixtures/csv_import_probe.jsonl` 由同目录 `CsvImportProbe.java` 生成）。XLSX 读全部工作表，按表头文字匹配列，文本按 `String#trim`，任何一张工作表解析失败整体报错，解压总量与压缩比有上限（POI `ZipSecureFile`）。导出接口：System 的字典类型、字典数据、岗位、角色、租户、登录日志、操作日志、短信模板、短信日志、用户，Infra 的参数配置、API 访问日志、API 错误日志、定时任务、执行日志，共 15 个 `export-excel`；用户导入模板 `get-import-template` 与导入 `/system/user/import`（`updateSupport` 照 `@RequestParam Boolean`；逐行用 `ValidationUtils#validate` 的全部违规作失败原因、手机号邮箱部门校验、数据权限内查账号；范围外的同名账号记「用户账号已经存在」，同 Go）。
- **外置存储**：`infra/file/client/` 的 `s3.py`（自写 SigV4 签名 `sigv4.py` + httpx 异步请求，路径风格与虚拟主机风格，下载先落临时文件，只有 S3 支持预签名 `presigned-url`）、`ftp.py`（标准库 ftplib，主动与被动模式）、`sftp.py`（paramiko，LGPL-2.1，不校验主机密钥，同 Java hutool `Sftp`），FTP 与 SFTP 是同步库，放线程池；每次操作新建连接，连接 3 秒、读写 10 秒超时，不重试。`factory.py` 按存储类型建客户端。先写对象再登记，登记失败不删已写的对象（同公共 E2E 的断言与 Java）。
- **限流、幂等与进程内消息**（规则同 Go 参照 `framework/protection`、`framework/mq`）：`framework/protection/` 的 `ratelimiter.py`（`RateLimiter.check`，默认每 1 秒 100 次、全局级别，另有用户、IP、节点、表达式级别的 Key 解析；Redis 用与 Redisson `RRateLimiter`（OVERALL）相同的三个键与令牌桶 Lua，合并进一个脚本、取 Redis 服务器的 `TIME`；被限流抛 429，文案为空白时用 TOO_MANY_REQUESTS）、`idempotent.py`（`IdempotentGuard.run`，`SET idempotent:{key} "" NX PX`，重复请求抛 900；业务异常（含取消）时默认删 Key，删除失败只记日志）、`key.py`（`KeyContext` 与 `StrUtils#joinMethodArgs`：请求、响应、上传文件与流为空串，对象按 Lombok `类名(字段=值, ...)`，映射排序后拼接）。Python 没有 AOP，注解换成选项值，由路由在业务逻辑前显式调用；表达式级别改为传入函数（不内置 SpEL）。Java 9be291b8 没有启用 `@RateLimiter`、`@Idempotent` 的接口（`AuthController#smsLogin` 的限流是注释掉的），所以只提供能力、不接入接口。`framework/mq/` 是进程内总线 `LocalBus`（按消息的精确类型路由，多个消费者各在一个后台任务里执行，复制发送方的 contextvars，异常只记类型与栈；`wait` 供停机等待），对应 Spring Event + `@Async`；邮件发送使用独立的 LocalBus，短信仍由本模块管理后台任务。外部消息中间件只用于 WebSocket、SSE 广播（见第 9 节），业务消息不接入。
- **操作日志与 API 日志**：操作日志由 service 用普通函数生成，最外层在提交成功后入队，不用装饰器（装饰器不知道外层事务是否已提交）。实现：`framework/operatelog/`（`OperateRecord`、`OperateRequest`、mzt-biz-log 默认模板的 `Diff`、提交后 `dispatch`，匿名或没有租户时不写，写入失败只记日志；`assembly.py` 装配时用 `PostCommitLogWriter` 交给 `PostCommitTasks`，请求取消不影响写入、停机排空），`web/security.operate_request(request)` 取操作人与请求信息，`system/logger/operate_log.py` 写入 `system_operate_log` 并提供 `/system/operate-log/get`、`/page`；角色的创建、更新、删除三处与用户的创建、更新、删除、重置密码四处已接入，创建租户时在新租户下写角色与用户的创建日志。API 访问日志用中间件，不改写原请求体，敏感字段按 Java `ApiAccessLogFilter#SANITIZE_KEYS` 递归脱敏，应用日志只记路径，不带查询串。规则同 Go 参照 `framework/apilog`：
  - `framework/apilog/`：`json_sanitize.py`（按 Jackson 2.21.4 默认配置读树、删键、紧凑输出，浮点按 Java `Double.toString`）、`params.py`（Servlet 参数表按 Java HashMap 遍历序、访问与错误日志两种 `request_params` 格式、`StrUtils#maxLength` 按 UTF-16 码元截断）、`routes.py` 与生成的 `route_table.py`（333 条 Java 路由的 `@Tag`、`@Operation`、`@ApiAccessLog`，由 `tools/gen_apilog_routes.py` 从固定 Java 源码生成，与 Go 的 `routes_gen.go` 逐条核对一致；有意多删的键同 Go）、`exception.py`（Python 异常的列，见第 13 节）、`dispatcher.py`（入队前按服务层截断与 MySQL strict 列宽规则换成有界值，8 个写入任务、有界队列 10000，满了丢弃并告警，停机时有界等待）。
  - `framework/web/apilog_middleware.py`：CORS 之后、系统异常兜底之前，缓存 JSON 请求体与表单参数后原样重放给路由（`Params.of` 复用同一份参数表），`/admin-api`、`/app-api` 请求结束后写访问日志；`framework/web/apilog.py` 记请求属性：路由守卫过了 TenantSecurityWebFilter 那一步才算进入 MVC（之前的 401、租户错误按过滤器直接写出，结果码记 0 与空串、没有处理器信息），统一响应 `success`/`error` 在写出时记 CommonResult 的结果码；405 时 FastAPI 也放了路由，按没有处理器处理。系统异常由 `SystemExceptionMiddleware` 写错误日志（租户取当时的租户，切换租户后是访问的租户；访问日志记用户自己的租户）。`YUDAO_ACCESS_LOG_ENABLE` 默认开启，错误日志没有开关。
  - `infra/logger/`：`ApiLogService` 实现写入（访问日志不写 creator、updater；错误日志写发生异常时的登录用户，处理状态未处理），`/infra/api-access-log/get`、`/page`，`/infra/api-error-log/get`、`/page`、`/update-status`（1_001_002_000、1_001_002_001，状态值不校验，先查再按编号更新、不加锁，同 Java）。两张表按租户读写。
- **地区与 IP**：数据文件用 Java 同版本的 `area.csv` 和 IPv4 v2 `ip2region.xdb`（原样取自 Java 基线 resources，见 `app/framework/ip/NOTICE`）。读取方式：按 ip2region 2.7.0 `Searcher` 的 `checkIP`、`search` 自己实现（`framework/ip`，只用标准库，整份文件读进内存，同 Java `newWithBuffer`），不引入 binding；依据是 Java 9be291b8 对 196 条输入的实跑结果逐条一致（`tests/framework/test_ip.py`，样本复制自 Go 参照）。`Integer#parseInt` 复用 `web.body.parse_decimal_int`，BMP 内的数字与 JDK 17 的 `Character#digit` 一致（37 段、370 个，同一测试核对）。地区树启动后第一次使用时加载、常驻内存；管理端 `/system/area/tree`、`/system/area/get-by-ip` 在 `system/ip/router.py`，只要求登录。用户 App 的地区树是匿名接口（第 1 节）。部门子树每次查库。
- **数据源配置**（`infra/datasource`）：规则同 Go 参照 `go/internal/infra/datasource/`。密码按 `EncryptTypeHandler`（hutool AES/ECB/PKCS5，`framework/db/encryptor.py`）加密写入、读取时解密，期望值与 Go 共用 hutool 实跑样本；密钥 `YUDAO_ENCRYPTOR_PASSWORD`，默认同 Java 的 `mybatis-plus.encryptor.password`，长度不是 16、24、32 字节时启动报配置错误。连接校验（`infra/datasource/jdbc.py`）只认 `jdbc:mysql://`（asyncmy）与 `jdbc:postgresql://`（asyncpg），多个主机依次尝试、总时限 5 秒。编号 0 是主库，取 `YUDAO_DATABASE_URL` 转写成 JDBC 地址。创建、修改先连接校验再写库，连接校验不在事务里。
- **OAuth2 管理**（`system/oauth2`）：规则同 Go 参照 `internal/system/oauth2/client` 与 `internal/system/auth/oauth2_token.go`。客户端的六个 `List<String>` 列按 JacksonTypeHandler 写成 JSON 数组（null 成员写 null，请求体用 `NullableStringList` 保留 null 成员），读取复用站内信模板 params 列的规则（`notify.params.decode_params`）；`redirectUris` 的成员约束用 `validation.Each`；`additionalInformation` 按 hutool `isTypeJSON`（`text.is_type_json`）。更新只写非 null 字段。`client_id` 查重走 selectOne，多行按系统异常。令牌分页只列请求租户内未过期的；删除与批量删除经 `AdminAuthService.logout(..., LOGIN_LOG_TYPE_LOGOUT_DELETE)` 逐个登出，登录日志 202，`accessTokens` 按 `Params.required_string_list` 拆分。
- **社交登录**（`system/social`，平台请求在 `social/provider/`）：规则同 Go 参照 `internal/system/social`（Go 第 9 节「社交登录」各条同样适用，与 Rust 一致）。`provider/` 是 JustAuth 1.16 的移植（共用流程在 `platform.py`，钉钉、企业微信、公众号、小程序的分支各在 `dingtalk.py`、`wecom.py`、`wechat_mp.py`、`wechat_mini_program.py`）：授权地址（Gitee、钉钉新版、企业微信、公众号、开放平台、QQ、微博）、钉钉新版、企业微信、公众号、小程序的换码与取用户，`prepare` 对应 Java `buildAuthRequest` 的平台部分（平台未开启、凭据不全、支付宝不支持、JustAuth 构造检查）。出站请求用 httpx：每次新建 `AsyncClient`（`trust_env=False`、`follow_redirects=False`，连接 10 秒、总计 30 秒），传输层包一层 `_DropLocationTransport`（`provider/http.py`）去掉响应的 `Location`（httpx 不跟随时也会解析它，解析失败的错误带原文），3xx 按普通响应处理；响应体流式读取，超过 8 MiB 报「社交平台响应过大」；不看状态码（同 JustAuth）；运行日志只记固定分类、状态码与长度。JSON 用自带的 `loads`、`dumps`（数字保留原文，键按字典序，同 Go 的 `json.Number` 与 map）。state 存 Redis `social_auth_state:{state}`，Lua 比较并删除；接续记录 `social_auth_continuation:…` 用 `SET … EX 600` 与 `GETDEL`。`SocialService` 的查重（社交客户端按平台 + 用户类型、社交用户按 type + openid、绑定按用户类型 + 社交用户）都走 selectOne，多行按系统异常。`YUDAO_SOCIAL_API_BASE_OVERRIDE`（只供测试，默认空）把平台请求改发到 `http://127.0.0.1:端口`（不接受其它主机，Host 头保留平台域名），设置时启动打一条 WARN。
- **短信**（`system/sms`）：规则同 Go 参照 `internal/system/sms`（Go 第 9 节「短信」各条同样适用）。四张表忽略租户（验证码另按签发租户绑定），渠道与模板每次查库、每次新建客户端；接口含 `list-all-simple` 与 `simple-list` 两个精简列表（只要求登录）。模板保存依次校验渠道存在且开启、编码唯一（selectOne）、渠道侧模板（客户端异常报 1_002_012_002，原因为「Java 类名: 消息」或固定文案）。发送照 `SmsSendServiceImpl`：模板 → 渠道 → 手机号 → 参数，模板与渠道都开启写 INIT 日志后在后台任务发送，否则写 IGNORE；日志的渠道编码取实际渠道；认证验证码的日志正文与参数写 `******`，管理端读出认证场景模板的旧日志时同样遮蔽。后台建不出客户端时只记日志、日志停在 INIT；渠道请求出错或超过 2 分钟记 FAILURE + `EXCEPTION` + 根因文案；写结果不随停机取消；停机时（邮件之后、API 日志之前）最多等 10 秒，到时取消。回调 `/system/sms/callback/{aliyun,tencent,huawei,qiniu}` 免登录、忽略租户：华为云、七牛云空请求体 400，阿里云、腾讯云空串交给解析（系统异常）；表单 POST 时 `@RequestBody` 读到按参数表重拼的请求体（`request.form_post_body`，`java_url_encode`），阿里云、腾讯云读到空串；请求体上限 2 MiB；结果按日志编号或流水号（selectOne）更新，都限定回调的渠道编码；回执时间是渠道报文的墙上时间，按服务时区写入。验证码（`code.py`）照 `SmsCodeServiceImpl` 与 `SmsCodeRedisDAO`：发送间隔按手机号 + 场景、当日条数按手机号，IP 当日与当前小时额度用 Java 原样的 Lua 脚本占用（小时额度不足归还当日额度），同一手机号的签发用数据库命名锁串行（命名空间 `sms_code_send`、键为手机号；MySQL 锁名带库名，PostgreSQL 咨询锁沿用 `sms_code_send_lock:{mobile}`；锁与查询、插入同一事务，没有租期，第 13 节），校验只认该手机号与场景最新的一条，租户不一致报不存在（先于过期、已使用与错误次数），错误次数 `sms_code_validate_count:{id}` 达到 5 次报 1_002_014_006，认领用「未使用」且手机号、场景、租户一致的条件更新。验证码范围 `YUDAO_SMS_CODE_BEGIN`、`YUDAO_SMS_CODE_END`（默认 100000、999999，同 Go 的校验），其余参数固定为 Java 默认值。认证：`send-sms-code`（找回密码场景开启验证码时先校验图形验证码，再查手机号对应的用户，selectOne）、`sms-login`（验证码单独提交，登录日志类型 103、账号为手机号）、`reset-password`（查用户、使用验证码、改密码在一个事务里，数据权限忽略，提交后带有效令牌时写「重置用户密码」操作日志）。
- **邮件**（`system/mail`）：规则同 Go 参照 `internal/system/mail`（Go 第 9 节「邮件」各条同样适用）。三张表忽略租户，账号与模板每次查库；接口含 `list-all-simple` 与 `simple-list` 两个精简列表（只要求登录）。发送照 `MailSendServiceImpl`：模板（selectOne，多行按系统异常）→ 账号 → 参数 → 收件人，当前管理员的邮箱（按请求租户读取、不套数据权限）排在最前，非法地址按 Hutool `Validator.isEmail`（`format.py`，5039 条 Hutool 5.8.48 实跑样本）丢弃，收件、抄送、密送各自去重，没有收件人报 1_002_025_001，都在写日志之前；模板开启时在 INIT 日志事务提交后、归还连接前发布 `_Outgoing`，由 `LocalBus` 在独立任务里调用 `_do_send_mail`，关闭只写 IGNORE；后台读不到账号时只记日志、日志停在 INIT。标题替换参数后按 Java 的替换链反转义实体，日志的 `template_title` 是模板原标题；正文替换参数后经 `jsoup.format_html`（Jsoup 1.24.1 的分词、建树与输出，`<pre>` 改 `<div>`，完整文档输出整页，遍历与输出不递归）。SMTP 在 `smtp.py`：隐式 TLS、按需 STARTTLS、服务端声明 `AUTH` 时认证（LOGIN 优先、其次 PLAIN，只声明 `AUTH=LOGIN` 时认证失败，PLAIN 收到额外的 334 时终止），EHLO 失败改发 HELO；用户名、主机按 Hutool `StrUtil.isBlank` 为空白时回退；RCPT 依次为收件、抄送、密送，密送不进邮件头；From、To、Cc、Subject 按 Java 实跑的宽度 76 折行（`header.py`）；每步按账号 `timeout`（毫秒，0 时 60 秒）限时，整次不超过 10 分钟，QUIT 最多等 5 秒；TLS 用 `ssl.create_default_context`（系统信任库，`SSL_CERT_FILE` 可指定，校验主机名，最低 TLS 1.2）。结果写回 SUCCESS 与 `<32 位十六进制@本机名>`，或 FAILURE 与「SMTP 阶段 + 归一化原因（+ 应答码）」；写结果不随停机取消。总线保留任务强引用，未处理异常只记类型与栈，不记录消息和异常正文。停机时调用 `LocalBus.drain`（提交后副作用之后、API 日志之前）最多等 10 秒，到时取消仍在发送的（关闭连接，日志保持 INIT），再等 1 秒收尾。孤立代理项在邮件头与正文里按 `String#getBytes(UTF_8)` 写成 `?`。
- **注册与扫码登录**（`system/auth`）：规则同 Go 参照 `internal/system/auth/register.go`、`qrcode.go` 与 `internal/system/user/register.go`。注册照 `AdminAuthServiceImpl#register`：开启验证码时先做图形验证码（空报「验证码不能为空」，不通过报 1_002_000_008，不写登录日志）→ `UserAdminService.register_user`（参数 `system.user.register-enabled` 的值不是 `"true"` 报 1_002_003_011，参数经 `assembly.py` 装配的取值函数读 infra 参数配置，system 不导入 infra；租户账号额度的计数受数据权限约束，匿名不限范围；账号唯一；插入开启状态的用户，匿名时 creator 取列默认值）→ 登录日志类型 100、账号为请求的账号并签发令牌。Java 的 registerUser 不在事务里，这里额度、唯一与插入在同一事务。扫码登录照 `AdminAuthQrcodeServiceImpl` 与 `AdminAuthQrcodeRedisDAO`（`auth/qrcode.py`）：编号与领取凭证各是一个 32 位小写十六进制 UUID，Redis Hash `auth_qrcode:{id}:{tenantId}`（忽略租户时不带后缀）只存凭证的 SHA-256 摘要，180 秒，三段 Lua 与 Java 逐字相同；确认要求登录（未登录 401 先于参数校验），同一用户重复确认成功、其他用户报 1_002_000_010，过期或已领取报 1_002_000_009；领取时校验凭证，已确认则原子删除、只能领取一次，用户不存在报 1_002_003_003，状态停用照登录报 1_002_000_001，否则登录日志类型 105、账号为用户名。`create-qrcode`、`qrcode-login` 的访问日志不记请求参数。
- **代码生成**：用 Jinja2。Rust 现在用内置的 Velocity 解释器渲染 Java 原模板（见 Rust 规范），家族默认不跨语言共享文件，要共用模板需另行确认。当前生成 Vue3 Element Plus、Vben2、Python 后端与菜单 SQL，模板范围见第 13 节。表定义管理（`infra/codegen`，规则同 Go 参照 `internal/infra/codegen`）：表结构读取在 `meta/meta.py`（命名转换在 `meta/naming.py`；MySQL `information_schema`、PostgreSQL `pg_catalog`、Oracle `all_objects` 与 `all_tab_cols`，JDBC 类型与 Java 类型照 MyBatis-Plus Generator 3.5.x、pgjdbc 42.7.14 与 ojdbc 23.7，表名按 `String#compareTo` 的 UTF-16 码元排序，排除工作流、Quartz、Oracle 系统表与含 `$` 的表），编号 0 用本服务连接池的连接读取（不开写事务），其它数据源经 `infra/datasource/jdbc.open_connection` 每次新建连接（总时限 5 秒；配置不存在、不是 MySQL 或 PostgreSQL、连不上都按系统异常，同 Java 与 Go）；`builder.py` 照 `CodegenBuilder` 填表与字段的默认值；导入先在事务外读完全部表结构，再在一个事务里写入；同步按字段名比对，已有字段的属性有变化时整行重建（同 Java），写事务里先锁住并核对父表定义行，删除、批量删除、修改同一加锁顺序（第 13 节）；修改的请求体 `table`、`columns` 用 `body.iter_object`、`decode_nested_object`、`array_elements` 按文档顺序逐次绑定，类型错误带完整路径（如 `columns[1].ordinalPosition`）。预览与下载（`engine/engine.py`、`engine/engine_python.py`、`templates/`）：Jinja2 的语句用 `<% %>`、表达式用 `<%= %>`、注释用 `<%# #%>`，只含语句或注释的行整行去掉（模拟 Velocity 2 的 space gobbling，同 Go 参照 `gobbleDirectiveLines`），`StrictUndefined`、不转义、保留末尾换行；`sql/sql.sql` 与 Vue3 的 `index.vue`、`XxxForm.vue`、`api/.../index.ts` 由 Go 参照的模板改写，经 `prettyCode` 后与 Java 逐字节一致。后端生成 7 个 Python 文件（`python/app/<模块>/<业务>/` 下 `__init__`、`models`、`error_code`、`schemas`、`repository`、`service`、`router`），按本仓库的分层与写法（`ReqModel`/`RespModel`、`TenantScope`、逻辑删除补审计列、selectById 取第一行、NOT_NULL 写入、`QueryBinder` 分页），类型取舍见第 13 节（BigDecimal 的请求体在绑定时按 Jackson 规则转成 Decimal、Double 与 Float 转成 float（Float 舍入到单精度，越界为 Infinity，MySQL 写非有限数按系统异常），查询条件按 `new BigDecimal`/`Double#valueOf`/`Float#valueOf` 转换，LocalDateTime 请求体的纳秒按 JDBC 四舍五入到微秒，BigDecimal 响应保留数字原文，LocalDate、LocalTime 响应为数组，多选字段存 JSON 数组文本，非时间字段的 BETWEEN 按等于；主键取表定义的主键列，BaseDO 与租户列只在表里有时生成），导入语句按 ruff isort 排好、长度随表名变化的结构写成展开形式，生成时 `compile` 检查语法；`GenerationCodes` 的校验顺序同 Go（表、字段、主表的子表与关联字段、数据源、主子表命名，最后才是 501）；主子表：Vue3 Element Plus 的 MASTER_NORMAL(10)、MASTER_ERP(11)、MASTER_INNER(12) 三种，Vue 与 `sql/sql.sql` 的基准 `tests/infra/codegen/fixtures/master-golden.json`、`master-fixtures.json` 复制自 PHP 参照（Java 9be291b8 实跑，52 组，其中 2 组 Java 报错），文件顺序同 Java（后端 7 个 → `sql/sql.sql` → `index.vue` → 主表单 → 各子表单 → 各子表列表 → api）；后端子表写在主表包的 7 个文件里：NORMAL、INNER 的子表随主表同一事务保存（一对多按 diffList：主键相同更新、其余新增、请求里没有的旧行删除；一对一 insertOrUpdate；子表字段为 null 时不动子表），另有 `list-by-{关联字段}`/`get-by-{关联字段}`（一对一读到多条时按系统异常，同 Java `selectOne`）；ERP 每个子表单独有 page、create、update、delete、delete-list、get 与 `{SUB}_NOT_EXISTS`（一对一另有 `{SUB}_EXISTS`）；删除主表时按关联编号一并删除子表；子表保存请求同 Java SubDO 不带校验注解。树表按父编号和名字字段生成层级查询、父节点校验与同级重名检查；`list_sub.vue` 同 Java 写死 `row-key="id"`（单测 `test_engine_master.py`）；下载为 DEFLATE、不写目录项的 `codegen.zip`。

## 10. 测试

- 单测放在 `python/tests/`，按被测包组织。校验、数据范围计算、序列化、验证码判定这些纯逻辑不连数据库。
- 真库集成测试连接专用的 MySQL 和 Redis。在 `pyproject.toml` 里注册 `integration` 和 `postgresql` 两个标记并开启 `--strict-markers`；单测命令用 `-m "not integration"` 显式排除，真库集成用 `-m integration` 单独运行，只读取显式提供的专用库连接配置，缺少时报错退出，不回退到其它库。只跑单测时不报告集成测试通过。数据库不用内存替身，不指向开发库或生产库。
- 覆盖要求同 Go 第 10 节：带租户的表至少一个两租户用例；数据范围覆盖五种取值；路由测试断言 HTTP 状态、`code` 和 `msg`，至少包含一个单字段校验失败和一个无权限；事务测试覆盖提交后才派发、回滚时没有成功日志和推送，另测请求取消时的回滚路径。
- PostgreSQL 用例用 `postgresql` 标记，每个集成文件都要标，两种库都运行。没有实跑记录不声明支持某种数据库，汇报写明是否实跑。
  - 用例里的 SQL 按两种库通用的写法：布尔列写 `TRUE`/`FALSE`、读 `列 = TRUE`，`deleted` 写 1/0、读 `deleted + 0`，时间参数传 datetime，PostgreSQL 的 `INSERT … SELECT` 取 `<表名>_seq`。夹具 `Env.insert` 在 PostgreSQL 上先取序列补主键。
  - 与 Java 相同的方言差异写成分支断言：显式 id 的新建（MySQL 照写，PostgreSQL 取序列、请求里的 id 不生效），按条件逻辑删除后的 `update_time`（MySQL 由列定义刷新，PostgreSQL 保持原值）。
  - 方言专属的用例按库跳过，现在只有 `test_sms_code_lock.py` 的命名锁、咨询锁与 OceanBase 占位行、`test_infra_codegen_consistency.py` 的主键 `INCLUDE`、`test_infra_codegen_runtime.py` 的 MySQL 大写固定列，以及 PostgreSQL 的 `test_tenant_sequence.py`。
- E2E 按根规范第 6 节：共用的 HTTP 黑盒用例、断言和夹具在仓库根 `e2e/`（用例在 `e2e/tests/`，夹具在 `e2e/support/`），`e2e/python/` 只放启动、部署、就绪检查与 Python 运行环境适配。每轮独立起库。服务要能监听 `127.0.0.1` 的随机端口，并在日志里输出实际地址。
- 汇报按四层分开写：单测、真库集成、HTTP E2E、Vue3 浏览器，每层写明实际连接的数据库和配置。
- 单测在 `tests/framework`、`tests/system`、`tests/infra` 与 `tests/test_config.py`，不连库，路由守卫用内存 `SecurityBackend`。真库集成在 `tests/integration/`，进程内 ASGI 调用，夹具只读 `YUDAO_TEST_DATABASE_URL`、`YUDAO_TEST_REDIS_URL`，可选 `YUDAO_TEST_CAPTCHA_ENABLE`、`YUDAO_TEST_DATABASE_MAX_OPEN_CONNS`，缺少连接串时以退出码 2 结束。
- 对照样本是 Java 或第三方库的实跑结果，测试逐条比对，不手改期望值。复制自其它语言目录的样本随来源一起更新。

  | 样本 | 来源与对照内容 | 单测 |
  | --- | --- | --- |
  | `testdata/quartz_probe.tsv.gz` | Quartz 2.5.2 的 Cron 触发时间 | `tests/framework/job/test_cron.py` |
  | `query_object_bind_probe.tsv` | 查询对象绑定（MockMvc，200 条） | `test_query_object_bind.py` |
  | `datetime_format_probe.tsv`、`time_range_spring_probe.tsv` | Spring 6.2.19 的时间参数 | `test_pattern_date_time.py`、`test_params.py` |
  | `decimal_notnull_java_probe.tsv` | 生成的 saveReqVO 的 BigDecimal、Double、Float 必填与非法写法（159 条） | `test_java_local_types.py` |
  | `apilog_jackson_probe.tsv` | API 日志的脱敏、参数格式与截断（125 条） | `test_apilog.py` |
  | `email_hibernate_probe.tsv` | Hibernate Validator `@Email`（101 条） | `test_validation.py` |
  | `fixtures/javaprops`、`fixtures/ip` | JDK `Properties` 遍历顺序，`IPUtils#getAreaId`（196 条） | `test_javaprops.py`、`test_ip.py` |
  | `notify_send_probe.jsonl` | 站内信参数的 Jackson 语义（55 条） | `tests/system/test_notify_params.py` |
  | `hutool_is_email.tsv`、`jsoup_cases.tsv.gz` | Hutool `isEmail`、Jsoup 1.24.1 输出 | `test_mail.py`、`test_mail_jsoup.py` |
  | `sms_sign_vectors.txt`、`sms_hutool_probe.tsv` | 短信渠道签名、Hutool JSON 与 Map 取值 | `test_sms_client.py`、`test_sms_map_utils.py` |
  | `social_authorize_probe.txt` | JustAuth 1.16.7 授权地址 | `test_social_provider.py` |
  | `java_probe.jsonl`、`upload_probe.tsv.gz` 与 Tika 探针表 | 文件名、上传下载响应头、类型识别 | `tests/infra/file/`、`tests/infra/filetype/` |
  | `fixtures.json`、`golden.json`、`master-*.json` | Java 代码生成的 SQL 与 Vue 输出 | `tests/infra/codegen/test_engine.py`、`test_engine_master.py` |
  | `java17-character-case.tsv`、`hutool-*-case.tsv` | Java 17 大小写映射、Hutool 命名转换 | `tests/infra/codegen/test_meta.py` |

- 代码生成的产物不只比对文本：生成的 Python 包要过 ruff、ruff format 与 mypy strict，再由 `test_infra_codegen_generated.py`、`test_infra_codegen_runtime.py` 导入或挂到路由上，用真库跑增删改查、边界值与两租户隔离。
- 并发与提交后副作用的用例要断言行为本身：`test_sms_code_lock.py`（持锁事务停在插入前时同号请求被拒绝，取消请求后只发一次）、`test_post_commit_logs.py`（提交后取消时操作日志恰好写一次）、`test_infra_codegen_consistency.py`（同步与删除并发）、`test_job_cluster.py`（集群认领）。
- 默认跳过的单测：Tika 差分模糊测试（`TIKA_FUZZ_DIR`）与 Jsoup 加跑语料（`JSOUP_EXTRA_CASES`），改动对应移植代码时打开。

## 11. 验收命令

### 静态检查与单元测试

在 `python/` 下运行，依赖用 `uv sync --frozen` 安装到 `python/.venv`：

```bash
uv run ruff format --check .
uv run ruff check .
uv run mypy                           # strict，范围 app/
uv run lint-imports                   # 第 3 节的依赖方向
uv run pytest -m "not integration"    # 单测
```

### 集成测试

在仓库根运行，每轮自建专用容器，不连其它库：

```bash
e2e/python/run.sh --suite integration                  # pytest -m integration
e2e/python/run.sh --suite integration --db postgresql  # 只跑标了 postgresql 的用例，目前是全部集成文件
```

也可以对自备的专用库直接运行 `YUDAO_TEST_DATABASE_URL=mysql://… YUDAO_TEST_REDIS_URL=redis://… uv run pytest -m integration`。集成测试会改动数据和序列，不指向开发库或生产库。

### HTTP E2E

统一入口是 `e2e/run.sh python`，规则见 [e2e/AGENTS.md](../e2e/AGENTS.md)。Python 的启动脚本 `e2e/python/run.sh` 启动三个验证码模式的服务，默认只跑公共用例。Python 专属用例在 `e2e/python/`，用 `--native` 单独跑。

```bash
e2e/run.sh python --db mysql                     # 公共用例
e2e/run.sh python --db postgresql
e2e/run.sh python --only test_auth_login --db postgresql
e2e/run.sh python --native test_tenant_sequence --db postgresql   # 专属用例
e2e/run.sh python --only test_job_cluster --db mysql --server-env YUDAO_JOB_CLUSTER_ENABLE=true
e2e/python/run.sh --suite all                    # 同一套容器上先集成后 E2E
e2e/python/run.sh --pattern 'test_system_*.py'   # 只跑匹配的用例文件
e2e/python/run.sh --server-env YUDAO_SSE_ENABLE=true --server-env YUDAO_SSE_HEARTBEAT_INTERVAL=1s
```

- `--db` 可选值以 `e2e/python/run.sh --help` 为准。`--file-storage` 另起 MinIO、FTP、SFTP，用于外置存储用例。
- `test_infra_sse.py` 按服务是否开启 SSE 只跑对应的一组，默认跑关闭组。改动推送时两组都要跑。
- `--db postgresql` 用 `sql/postgresql/ruoyi-vue-pro.sql` 初始化，启动服务前执行 `python/deploy/postgresql-after-import.sql`（第 13 节「PostgreSQL 主库的部署步骤」）。`--raw-import` 不执行这份脚本，只配合 `--native test_tenant_sequence` 对照原样导入，其它经接口建租户的用例会报 1_002_002_001。
- 服务实例和社交平台替身从启动到就绪的时限默认 30 秒，磁盘繁忙时导入模块可能超过，用 `--server-timeout` 调整。替身进程提前退出时立即报错，不等到时限。

## 12. 选型依据与待定事项

选型依据：

- 调度不用 croniter 或 APScheduler：croniter 加转换层对 9740 条 Quartz 实跑样本有 2108 条不一致（`L-n`、`LW`、`W`、范围与步长的语义等），补齐等于重写 Quartz 的解析。
- S3 不用 boto3：`S3SigV4Auth` 同类签名自己实现即可，用 httpx 异步发送，不占线程池。通用 `SigV4Auth` 会把路径二次编码，得到 403。
- FTP 用 ftplib：被动模式下用控制连接的主机代替服务端返回的内网地址（`trust_server_pasv_ipv4_address=False`），适配 NAT。并发建同一目录时 `MKD` 返回 550，失败后再 `cwd` 确认。aioftp 在 10 路并发下出现连接失败，不采用。
- SFTP 用 paramiko，只支持密码认证，不校验主机指纹（同 Java）。
- 两笔同路径上传共用一个存储对象，已登记记录的大小可能和对象实际内容不一致。这与库无关，Java 相同。

待定：

- paramiko 是 LGPL-2.1，只导入不修改。这个许可是否可接受，待用户确认。
- 浏览器 E2E 工具未选定。
- 请求体类型错误时回显整个非法值，与 Java 相同。是否截断由家族统一决定，单语言不改。
- 停机时提交后任务最多等 10 秒，是 Python 自定的上限，与其它语言的停机顺序没有对照。

## 13. 与 Java 的差异

### 登录与令牌

- 跨租户刷新与登出（`/system/auth/refresh-token`、`/system/auth/logout`）：刷新令牌不属于请求租户时返回 400「无效的刷新令牌」（Java 在构建用户信息处空指针，返回系统异常）；登出的令牌不属于请求租户时什么都不做、不记日志，照常返回 `true`。同租户的登出与 Java 一样删除同一刷新令牌下的全部访问令牌和刷新令牌。
- 刷新令牌时用户已停用或删除：返回 400「无效的刷新令牌」，不签发，令牌保留。Java `refreshAccessToken` 不看用户状态：停用用户照常签发，用户已删除时构建用户信息空指针、返回系统异常。刷新令牌已过期时与 Java 一致，先删该组令牌再返回 401（不论用户状态）。
- 登录日志的 `username`、`user_ip`、`user_agent` 与 `system_users.login_ip` 按原值写库，同 Java。超长 IP 超过列宽时，MySQL 严格模式和 PostgreSQL 均拒绝写入，登录返回系统异常。
- 租户校验（Java `TenantFrameworkServiceImpl` 有 1 分钟缓存）、OAuth2 客户端、权限与角色都每次查库，停用、过期、撤销立即生效；Redis 的访问令牌缓存只按 Java 格式写入与删除、不读取（供同库的 Java 实例使用）。
- 登录成功时更新最后登录信息、签发令牌、写成功日志在同一事务里（`system/auth/service.py`）。Java `AdminAuthServiceImpl` 不在事务里、先记成功日志再签发，签发失败（例如 OAuth2 客户端重复导致 `TooManyResultsException`）时成功日志和最后登录时间已经落库；Python 整体回滚，只返回系统异常。签发事务锁内复核发现用户刚被停用时返回「登录失败，账号被禁用」并另记一条失败日志（Java 照常签发）。
- 验证码的防御性限制（响应格式不变）：一级 token 必须是 32 位小写十六进制。文字点选与坐标同 Java：按挑战的点逐个比较，多交的点忽略，比到缺少的点时按系统异常、挑战同样作废；坐标不另设范围检查。
- 验证码的一级挑战与二级票据都用 `GETDEL` 原子取出（第 8 节），Java AJ-Captcha 先读后删，并发下可能多次通过。
- 多个字段同时校验失败时按 schema 字段声明顺序取第一个（第 4 节），Java 不保证顺序。
- `tenant-id`、`visit-tenant-id` 不是十进制 Long 时按未传处理。Java 对 `0x10`、`1.0`、`1e2`、`1L` 和超出 Long 的 `tenant-id` 返回 HTTP 500，响应体是 401「账号未登录」（实跑）；`visit-tenant-id` 没有实跑。

### 部门、岗位、字典与参数配置

- 部门子树（`dept_children_ids`）、数据权限每次查库，增删改立即生效（Java 有 Redis 缓存与 LoginUser 上下文缓存）。
- 逻辑删除按 MyBatis-Plus 3.5.18 实测补 `updater`、`update_time`；字典类型删除照 `DictTypeMapper#updateToDelete` 只写 `deleted`、`deleted_time`。
- 本部门及以下（DATA_SCOPE_DEPT_AND_CHILD）在用户没有部门时跳过，同 Java `PermissionServiceImpl#getDeptDataPermission`。

### 角色、菜单、授权与操作日志

- 角色、菜单、角色菜单、用户角色每次查库（Java `role`、`permission_menu_ids`、`menu_role_ids`、`user_role_ids` 缓存），变更立即生效。
- 角色的创建、更新、删除在事务提交后写操作日志（Java 由 mzt-biz-log 在方法返回后异步写入）；匿名请求、回滚的修改不写。角色、用户、租户的操作日志经 `PostCommitLogWriter` 交给与令牌缓存共用的 `PostCommitTasks`：提交后请求被取消（客户端断开）也照常写一次，停机时与缓存任务一起有界排空（10 秒）；Java 的异步写入在停机时不保证完成。
- 赋予角色菜单（`/system/permission/assign-role-menu`）：与 Go 参照相同的增强，在 READ COMMITTED 事务里先对租户行、套餐行加共享锁（FOR SHARE）再读菜单范围并写授权；Java 在事务外读菜单范围，与并发的套餐缩减、租户换套餐可能交错。`menuIds` 显式 null 按系统异常（Java removeIf NPE），null 成员丢弃（租户的历史套餐菜单含 null 时除外，见租户与租户套餐）。
- 同一角色（或同一用户）的并发授权是已知边界，不加锁（与 Java 相同）：赋予角色菜单、赋予用户角色各自读当前授权、按差集增删；两个请求并发时都以提交前的授权为基准，结果可能是两次新增的并集，同一菜单也可能各插一行（`system_role_menu`、`system_user_role` 没有唯一索引）。Java `assignRoleMenu`、`assignUserRole` 同样先查后按差集写，默认隔离级别下有相同风险。上面对租户行、套餐行的共享锁只与套餐缩减、换套餐串行，不串行同一角色的两次授权。
- 赋予角色数据权限的 `dataScopeDeptIds` 含 null 成员时，照 Java 保存到 JSON 列并在角色详情与分页中原样返回。自定义部门范围实际构造查询条件遇到 null 时按 Java 拆箱失败处理，返回系统异常（`framework/datapermission/dept.py`）。赋予用户角色的 `roleIds` 含 null 时不写库按系统异常（Java 插入失败后整体回滚，结果相同）。
- 批量删除菜单的编号含 null 时整体按系统异常（Java 在清缓存时因键为 null 抛异常后回滚，结果相同）；批量删除角色按顺序校验到 null 报「角色不存在」（同 Java）。
- 逻辑删除：按主键删除的角色、菜单补 `updater`、`update_time`；按条件删除的角色菜单、用户角色只改 `deleted`（MyBatis-Plus 3.5.18 逻辑删除的 `delete(Wrapper)` 没有实体可填充）。
- 菜单组件名判重前按 Hutool `StrUtil.isBlank` 跳过（不换行空格、BOM 等也算空白，`text.is_blank`），角色标识按 Spring `hasText`。
- `Set<Long>` 的 JSON 顺序（`list-role-menus`、`list-user-roles`、`dataScopeDeptIds`、写入的 `data_scope_dept_ids`）按 Java HashSet 的桶序（`framework/common/util/collection.py`，与 Go `db.HashSetOrder` 相同，同桶超过 8 个元素时的提前扩容与树化不模拟）。

### 登录日志

- 登录日志管理端照 `LoginLogMapper#selectPage`：`status` 为 true 只要成功（`result = 0`），false 只要失败（`result > 0`），
  按租户读取（`tests/integration/test_system_login_log.py`）。

### 显式 id 与查重

- 创建接口的显式 id：部门、岗位、字典类型、字典数据、角色、菜单、用户、租户套餐、租户的创建按 `BeanUtils.toBean` 带上请求体里的 id：正数照写（主键冲突按系统异常），null、0 自增；MySQL 系负数照写后按生成键越界报系统异常，有事务的创建（角色、用户、租户、定时任务）回滚，无事务的创建（部门、岗位、字典类型、字典数据等）保留行。PostgreSQL 取序列值覆盖请求编号。角色、用户的操作日志 bizId 与用户岗位关联用写入后的编号；创建租户时管理员角色与账号建在该编号的租户下，它们自己的 id 照常自增（`TenantServiceImpl#createRole` 新建 `RoleSaveReqVO`、`TenantConvert#convert02` 手工构造 `UserSaveReqVO`，都不带 id）。参数配置照写请求里的任意非 null id（同 Go）。
- 查重遇到多行（与 Java 相同）：Java 查重用的 `selectOne`（`DeptMapper#selectByParentIdAndName`，岗位按名称与编码，字典类型按名称与类型，字典数据按类型与值，角色按名称与编码，菜单按父菜单与名称、按组件名，用户按账号、手机、邮箱，租户套餐按名称，租户按名称，参数配置按 key）在库里已有重复行（只能由直接写库产生，这些列没有唯一索引）时都按 MyBatis `TooManyResultsException` 返回系统异常、不写库（`db.one_mapping`）。

### 用户与个人中心

- 禁用、删除、批量删除用户在 READ COMMITTED 事务里先锁用户行（FOR UPDATE），同一事务里吊销该用户的令牌（锁序：用户行 → 刷新令牌行 → 逐个删访问令牌 → 删刷新令牌），提交后删除 Redis 访问令牌缓存（失败重试一次后只记日志）。Java `removeAdminUserTokens` 同样在事务里吊销，提交后清缓存、失败重试一次。禁用按匹配行数判断（状态本来就是禁用时再次禁用也吊销，同 Java `updateById`）。
- 用户的四处操作日志在事务提交后写入；模板变量全部为空串时不记录（mzt-biz-log `LogRecordInterceptor#saveLog`）。更新日志的部门名受数据权限约束、岗位名与性别字典标签按 Java `@DiffLogField` 函数取值。
- 旧用户的 `post_ids` 含 null 成员时，修改用户的操作日志按 Java 的真实边界处理。这种数据只能由直接改库产生：
  - Java（真实类在 H2 上实跑）：请求的 `postIds` 增删了其它岗位，或没有传 `postIds` 时，mzt-biz-log 比较岗位时空指针，只记应用日志，不写这条操作日志，修改本身照常成功。只去掉 null、其它岗位不变时照常写。
  - Python：岗位差异比较前忽略 null，并在上述 Java 失败边界跳过操作日志，岗位一项只列其它岗位的增删（`user/admin.py` 的 `_should_skip_legacy_post_ids_log`、`_user_diff`）。
- 创建用户照写请求里的正数 id（见上）。`postIds` 含 null 成员时按 Java `validatePostList` 报「当前岗位不存在」、不写库；批量删除的编号含 null 时整体按系统异常回滚（Java 清缓存键为 null）；个人中心取不到当前用户时按系统异常（Java NPE）。
- 删除用户提交后，清令牌缓存与写「删除用户」操作日志作为同一个提交后任务依次执行：请求在清缓存时提前结束（客户端断开），日志照样写入一次（`test_post_commit_logs.py::test_user_delete_log_written_when_cancelled_during_cache_cleanup`）。调用方取消之后提交后任务里抛出的异常由 `PostCommitTasks` 取回，按安全投影记应用日志，不留 asyncio 带异常原文的「Task exception was never retrieved」（`tests/framework/test_tasks.py`）。
- 头像 `@URL` 按 `java.net.URL` 的解析规则校验（`validation.is_java_url`，移植 Go `javaURLValid`），端口按 `Integer.parseInt`。
- 用户导入（第 9 节「Excel」）逐行处理、单行失败记入 `failureUsernames` 不影响其它行（同 Java）；与 Go 相同，导入时账号与数据权限范围外的已有用户重名记失败。导入文件不支持 xls（BIFF），按系统异常，Java 能读。CSV 固定按 UTF-8 解码，Java 用 JVM 的默认字符集。个人中心在 Java 基线只有 `get`、`update`、`update-password`，没有头像上传接口。

### 租户与租户套餐

- 创建租户在一个事务里插入租户、在新租户里建租户管理员角色（授予套餐菜单）、管理员账号与授角色、回写联系人；任一步失败整体回滚，提交后在新租户下写「创建角色」「创建用户」操作日志。创建租户照写请求里的正数 id（见上）。
- 并发一致性增强（与 Go 参照相同，Java 默认隔离级别且不加锁）：修改租户、修改套餐在 READ COMMITTED 事务里先锁租户行或套餐行（FOR UPDATE）；创建租户、修改租户对套餐行加共享锁，换套餐时原、新套餐行按编号升序加锁，与赋予角色菜单（对租户行、套餐行加共享锁）串行。
- 套餐 `menuIds` 的 null 成员按 JSON null 写入，租户 `websites` 的 null 成员按文本 `null` 写入。库里已有的历史套餐（Java 写入的 `menu_ids` 含 null、为 `[]` 或空白文本；列是 NOT NULL）保持 Java 的对外语义（`framework/common/util/collection.py` 的 `parse_long_set_keep_null`）：套餐详情与分页原样返回 null 成员（HashSet 的 0 号桶，同桶按插入顺序）、`[]`，空白文本按 MyBatis-Plus 读成 null；用含 null 的套餐创建租户、租户换入该套餐时，租户管理员角色授权写 `menu_id` 为 NULL 失败，按系统异常整体回滚（Java `assignRoleMenu` 批量插入时 MyBatis-Plus 按 NOT_NULL 策略省略 `menu_id` 列，在 MySQL 默认的严格模式下报「没有默认值」后 `@DSTransactional` 回滚，结果相同；非严格模式下 Java 会写入 0，这里不跟随；Python 在写入前抛出）；赋予角色菜单时请求里的 null 成员只在租户套餐也含 null 时保留并同样失败；修改这类套餐时库里的集合与请求按 `CollUtil.isEqualList` 不相等，照常传播到使用它的租户（`test_system_tenant.py::test_historical_package_null_and_empty_menus`）。`[]` 与空白文本的套餐与 Java 一样能创建租户，管理员角色没有菜单。删除租户、套餐按 MyBatis-Plus 3.5.18 deleteById/deleteByIds 补 `updater`、`update_time`。租户名、套餐名查重多行按系统异常（Java `selectOne`，见上）。

### API 访问日志与错误日志

- 有意多删的请求参数键（与 Go 参照相同）：参数配置创建、修改的 `value`，文件登记的 `url`，社交登录与绑定的授权码与 state，社交客户端、OAuth2 客户端的密钥，批量删除令牌的 `accessTokens`，短信登录与找回密码的 `code`；认证失败、没有匹配到路由时按路径同样删除。Java 这些接口没有 `@ApiAccessLog(sanitizeKeys)`，会原样记下。
- 写入用 8 个任务加有界队列（10000 条），队列满时丢弃并告警；Java 用 Spring 默认异步线程池（无界队列）。停机时最多等 10 秒写完。
- 错误日志的异常列：`exception_name` 是 Python 异常类全名（如 `app.infra.config.service.SelectByIdsEmptyError`、`builtins.RuntimeError`），`exception_message`、`exception_root_cause_message` 是「类名: 摘要」，根因沿 `__cause__`、未被抑制的 `__context__` 链取（最多 16 层，防环）；栈为「全名: 摘要」加 `\tat 模块.函数限定名(文件:行)`，抛出处在前，原因链按 Java 的 `Caused by: ` 接在后面，截到 3000 个字符；`exception_class_name` 等取抛出处的帧（类名是模块名加限定名里方法之前的部分）。Java 为 Java 异常类与栈元素，Go 参照为 Go 类型与第一个业务帧。
- 异常的安全投影（`framework/common/exception/safe_exception.py`，有意差异）：错误日志的三列与应用日志 JSON 的 `error` 字段（`framework/config/logging.py` 的 `JsonFormatter`，截到 8000 个字符）用同一投影，普通异常、嵌套原因与无法转成文本的异常（`<unprintable>`）都经过它。摘要只看异常文本的前 4096 个字符，去掉控制字符与行分隔符并合并空白，屏蔽 URL 里的用户名密码（到最后一个 `@`）、`Bearer`/`Basic`/`Digest`/`Negotiate`/`NTLM` 凭据、敏感键（含 pass、pwd、token、secret、credential、authorization、cookie、session、api/private/access key 的键，按「键 + `:`/`=`」逐个匹配，值里嵌套的键与带引号的 JSON 键同样处理，引号值允许反斜杠转义；Authorization、Cookie 一直屏蔽到末尾）后的值、JWT、邮箱地址、手机号与单引号字面量（驱动回显的数据值，如 `Duplicate entry '…'`；`key`、`column`、`table`、`database` 后面的标识符保留），最多 300 个字符；正则都用占有式量词与反向断言，长串匹配是线性时间。这是尽力而为的启发式，不保证无泄漏：没有引号、带空格的值只屏蔽第一个词，双引号里的数据值不屏蔽，pass、session 等子串会多屏蔽无关键的值。栈只有位置，不带局部变量与源码行。Java 把异常消息、根因与栈原样写进错误日志和应用日志。单测全用合成占位值（`tests/framework/test_safe_exception.py`）。
- 日志故障隔离：访问日志、错误日志在组装或入队时出错只记应用日志（同一安全投影），业务响应、「系统异常」响应与原异常照常返回（`test_apilog.py::test_log_assembly_failure_keeps_business_response`、`test_log_enqueue_failure_keeps_business_response`，用 caplog 断言应用日志里只有屏蔽后的值）。Java `ApiAccessLogFilter#createApiAccessLog`、`GlobalExceptionHandler#createExceptionLog` 同样捕获 Throwable 只打日志，响应结果相同；差异是 Java 的这条应用日志带整条日志对象的 JSON 与原始异常，这里只记方法、路径与安全投影。
- 请求参数的脱敏键与业务读取一致：参数表里的 `name[]`（`Params.all` 在 `name` 缺失时回退读取，同 Spring）在 `name` 是敏感键时一并删除（如 `refreshToken[]`），Java `MapUtil.removeAny` 只删完全同名的键（有意多删）。JSON 请求体与 Jackson 探针数据不受影响。
- PUT、PATCH、DELETE 的 `application/x-www-form-urlencoded` 表单体按 Spring Boot 默认启用的 FormContentFilter 读成参数（如 `/infra/api-error-log/update-status` 的 `processStatus` 放在表单里），与查询串合并：参数名与同名的值都是查询串在前（`FormContentRequestWrapper#getParameterNames`、`getParameterValues`，spring-web 6.2.19 字节码核对）；按 Content-Type 的 charset 解码（没有时按 Spring Boot 强制的请求编码 UTF-8；POST 由 Tomcat 一律按 UTF-8），各段按 `FormHttpMessageConverter` 去首尾空白、丢弃空段。差异：Python 不认识的 charset 按 UTF-8 解码，Java 在过滤器里抛异常；没有 `=` 的段 Java 记为 null 值（绑定按缺参，日志里为 `null`），这里不取；非法百分号编码 Java 在过滤器里抛异常，这里按替换字符解码；Java 不限表单长度，这里沿用 POST 的 2 MiB 上限保护内存，超过时没有表单参数。
- `trace_id` 取空串（未接入链路追踪，同 Go）。
- `Double.toString` 按最短十进制表示，JDK 17 个别值不是最短（如 `1e23` 输出 `9.999999999999999E22`，Python 与 Go 输出 `1.0E23`）。

### 文件

- S3、FTP、SFTP（第 9 节「外置存储」）：每次操作新建连接、配置改动立即生效；预签名上传（`/infra/file/presigned-url`）先做文件名、目录与类型校验，S3 主配置给出 24 小时的 PUT 预签名上传地址与访问地址（公开访问为拼接地址，私有为 GET 预签名），DB、LOCAL、FTP、SFTP 按系统异常（Java `presignPutUrl` 同样抛 `UnsupportedOperationException`）。主动模式 FTP 在 Docker NAT 下被服务端拒绝（`500 Illegal PORT command`），测试只用被动模式。
- 不实现 Java 的 `LoadingCache`，每次查库：改配置、换主配置后立即生效。本进程用过的客户端同 Java `FileClientFactoryImpl` 保留到重启：配置删除后，该配置下的文件仍能下载、删除；改 `storage` 后存储器类型不变，新配置仍按原类型解析。配置换成别的类型时，DB 存储器仍能读取、删除，只有拼访问 URL 失败；其它存储器按系统异常。没有用过的配置删除后按系统异常。FTP、SFTP 第一次使用时连上服务器才算用过，连不上按系统异常、不固定存储器类型（同 Java）。
- 主配置切换、单删、批删照 Java 不加锁，切换与删除并发时，可能没有主配置，或删掉刚被设为主配置的行。
- 上传先写内容再登记，各自提交，登记失败时新内容留在存储器里（DB 存储器是内容行），与 Java 相同。测试上传照 Java 只写内容、不登记。
- 删除同 Java：先删存储内容再删记录，DB 内容行单独提交，删除内容失败时记录保留。批删按编号升序逐个校验路径并删除内容，最后一次删除全部记录，中途出错时已删的内容不恢复、记录全部保留。
- 逻辑删除照 MyBatis-Plus 3.5.18：文件配置、文件记录按编号删除写 `updater`、`update_time`；DB 内容行按配置与路径条件删除（`FileContentMapper#deleteByConfigIdAndPath` 的 `delete(Wrapper)`）只改 `deleted`，`updater` 不变，`update_time` 由列定义的 `ON UPDATE CURRENT_TIMESTAMP` 刷新。与 Java 相同。
- LOCAL 上传先完整写入同目录的临时文件（`.upload.{16 位十六进制}.tmp`，长度固定，写满 255 字节的文件名同样能上传）再改名替换，写入或改名失败时删掉临时文件、原有内容不变（Java `FileUtil.writeFromStream` 直接截断原文件再写）。`basePath` 之下逐级用目录描述符打开、带 `O_NOFOLLOW`，任何一级是符号链接都按系统异常拒绝，删除只删链接本身（比 Go `os.Root` 更严：Go 允许不走出 `basePath` 的符号链接；macOS 对指向目录的链接返回 ENOTDIR，统一按符号链接报错）。`basePath` 本身可以是符号链接。读取时只有不存在、某一级是普通文件、不是普通文件（目录、命名管道等，按打开后的句柄判断，打开不阻塞）返回 404，其它错误（如没有权限）按系统异常；Java 用 `File#isFile`，取不到状态也当不存在。
- 文件登记的 URL 带 `?` 时按 Go `net/url.Parse` 的语义去掉查询串、用户信息与锚点（同 Go 参照）；无法解析时（控制字符、不合法的 `%` 转义、端口不是数字、主机含空格、未闭合的 IPv6 方括号等）按系统异常，消息固定为「文件 URL 无法解析」、不带原地址。Java hutool `UrlBuilder` 不抛异常，`MalformedURLException` 时退回 `file:` 加工作目录的地址。没有协议的相对地址与 Go 一样拼在进程工作目录后成为 `file:` 地址。
- 存储配置有多处约束同时不满足时按字段声明顺序取第一条（S3 的七牛域名检查排最后），Java Hibernate Validator 的顺序不固定。`config` 里的字段值是 JSON 对象或数组、目标字段是字符串时输出紧凑 JSON（键按请求里的顺序）；hutool `toString` 的键顺序与数字格式边角没有逐一对照（字符串、整数、小数、布尔的转换已按实跑 39 条对照）。
- 下载 `/admin-api/infra/file/{configId}/get`（`get` 之后没有 `/`）与 Java 一样匹配 `/get/**`，路径为空按系统异常；路径放行不限方法，匿名的 POST 等到达下载路径时与 Java 一样返回 405（`RouteGroup.is_permit_all_path`，`errors._unmatched`）。
- HEAD 由下载处理器处理，只读取头部（识别类型所需的字节）后返回与 GET 相同的 `Content-Type`、`Content-Disposition` 等响应头，不读其余内容、不带 `Content-Length`；Tomcat HEAD 是否给出 `Content-Length` 没有实跑。GET 流式输出，不设 `Content-Length`、不支持 Range。普通文件下载响应的 `Content-Type` 只写识别出的类型，不带 charset；代码生成 ZIP 单独返回 `application/zip;charset=UTF-8`。Java 普通文件实际响应带 `;charset=UTF-8`（`server.servlet.encoding.force: true`，实跑），该差异仍待 Python 文件附件层单独对齐。
- 请求方法与地址由 `framework/web/firewall.py` 分两段检查，WebSocket 升级请求也一样。检查项见该文件开头，由哪一段拒绝、状态码和响应体是否为空对照 `tests/framework/fixtures/http_firewall_probe.tsv`（固定 Java 依赖的实跑样本）。通过之后下载路径再按解码后的内容校验：
  - `ConnectorMiddleware` 对应 Tomcat 连接器，放在最外层。拒绝时不带 CORS 响应头，不写访问日志，`CONNECT` 为 HTTP 501，其余为 400。Java 的响应体是 Tomcat 的 HTML 错误页（`TRACE` 为空），这里都为空。
  - `HttpFirewallMiddleware` 对应 Spring Security 的 `StrictHttpFirewall`，放在 CORS 与访问日志之内、认证之前。拒绝时为 HTTP 400：方法不允许时响应体为空，路径不允许时是 401「账号未登录」的 JSON，都同 Java。
- multipart 里有多个 `file` 部件时取第一个（Java 数据绑定按多文件处理）。`directory` 传成文件部件时当作没有传，Java 按类型错误报参数不正确。解析失败时一律没有请求体参数（Java 在文本字段合计超过 `maxPostSize` 时保留已加入的字段）；顶层 Content-Type 是其它 `multipart/*` 时不解析；boundary 按 Go `mime.ParseMediaType` 的严格语法取（Tomcat 的逗号分隔、重复参数取后一个不模拟）；`Content-Disposition` 的 RFC 2231、RFC 2047 解码只支持 UTF-8、ISO-8859-1、US-ASCII，其它字符集（如 GBK）保留原值（同 Go）。
- 上传路径里的日期按 `YUDAO_TIME_ZONE`，Java 按 JVM 默认时区；两边按同一时区部署时相同。

### 通知公告与站内信

规则同 Go 参照 `go/internal/system/notice`、`go/internal/system/notify`。
- 站内信模板按编码取时每次查库（Java `getNotifyTemplateByCodeFromCache` 经 Redis 缓存 `notify_template`，修改、删除清空整个缓存），经接口读写的结果相同；Python 不读写这个缓存键，同库的 Java 实例改了模板后自己清缓存。
- 模板编码查重与发送时按编码取模板照 Java `selectOne`：库里同编码有多行未删除的模板时按系统异常、不写库。
- 发送时 `templateParams` 的读取、写库与响应照 Jackson 2.21.4 + yudao ObjectMapper（`framework/common/util/json.py`，NotifyProbe 55 条实跑）：重复的键保留第一次出现的位置、取最后的值；超出 JS 安全整数范围的 Long 写成字符串，BigInteger 照写数字；小数按 Java `Double#toString`，`1e23` 这类 JDK 17 不是最短十进制的值与 Java 不同（同第 13 节 API 日志一条）。内容按 hutool `StrUtil.format` 依次替换，值为 null 的键跳过。
- 历史或导入的 `params` 列按 Jackson `List<String>` 读取：数字取原文、布尔转文本、null 成员保留（发送时报「模板参数(null)缺失」），成员是对象或数组时按系统异常；只读第一个根值，其后的内容忽略。
- `get-unread-list` 的 `size` 按 Spring 6.2.19 `defaultValue = "10"` 的实跑规则（`web.params.default_int`，同 Go `Params.DefaultInt`）；负数按系统异常，0 返回空列表。`update-read` 的 `ids=`（空集合）按系统异常（Java 生成 `IN ()`）。
- 公告推送 `/system/notice/push` 同 Go 参照第 9 节：先查公告（不存在按系统异常），再判 `transport`（缺参或空串为 WEBSOCKET，区分大小写，其它值 400）；内容按 NoticeDO 的 Jackson 属性顺序，发给请求租户的全部在线管理员；不开事务。

### Redis 监控

规则同 Go 参照 `go/internal/infra/redis`。
- INFO、INFO commandstats 的原文按 `framework/common/util/properties.py` 解析，`info` 的键序与 Java 的 `Properties` 序列化一致；`dbSize`、`calls`、`usec` 是 Long（超出 JS 安全整数范围写字符串）。统计值取不到或不是整数时按系统异常（Java `NumberFormatException`）；`Long#valueOf` 只认 ASCII 数字（Java 还接受其它文字的数字，Redis 的统计不会出现）。
- redis-py 按严格 UTF-8 解码 INFO 原文，遇到非法字节按系统异常（Lettuce 替换为 U+FFFD）；Redis 的 INFO 是 ASCII，不涉及。

### WebSocket

规则同 Go 参照 `framework/websocket`，Go 第 13 节「WebSocket 与公告推送」中与库无关的几条同样适用：`Allow` 固定为 `GET,CONNECT`，同一会话串行发送、单次超过 5 秒或失败时断开、没有 100 KB 缓冲上限，停机 1001 不带原因，会话编号使用 UUID 防止跨实例重号，发送成功只按 DEBUG 记类型与事件编号。

- 文本消息超过 64 KiB（UTF-8 字节，`ws_max_size`）时由 Uvicorn 以 1009 关闭，原因是 Uvicorn 的「Message exceeds the maximum size (65536 bytes)」；64 KiB 之内按 UTF-16 码元数判断，超过 8192 时与 Tomcat 一样带原因关闭。无效 UTF-8 由 wsproto 以 1007 关闭，原因是 Python 解码错误的文本（Go 为 Tomcat 的文案）。
- 通过 Spring 前置校验后由 wsproto 完成握手：Key 只要求存在、不校验格式（同 Tomcat）。同名握手头出现多次时前置校验取第一个值、wsproto 取最后一个，两者不一致时由 wsproto 拒绝（400 或 426，带 wsproto 的文案），Spring 的取值规则没有逐项对照。
- RocketMQ 的 WebSocket 报文没有 `tenantId`、租户头又不合法时，消息丢弃并记日志。Java 的 RocketMQ 客户端吞掉钩子的异常，消息按没有租户继续投递、不按租户过滤（按 5.3.2 客户端源码，没有实跑）。这里有意不照搬，避免跨租户投递。
- permessage-deflate 由 wsproto 协商，参数没有与 Tomcat 逐项对照，只影响帧的压缩方式。
- `framework/security/push_recheck.py` 默认每 25 秒复核令牌，失效时 WebSocket 以 4401 关闭，SSE 发送 `close TOKEN_INVALID`。数据库或 Redis 故障时记录警告并保留连接。两者读 `YUDAO_PUSH_RECHECK_INTERVAL`，WebSocket 优先用 `YUDAO_WEBSOCKET_CREDENTIAL_CHECK_INTERVAL`。Java 的 WebSocket 仅握手时认证，SSE 仅在心跳时校验过期时间。

### SSE

规则同 Go 参照 `framework/sse`，Go 第 13 节「SSE」各条同样适用（客户端断开时由 ASGI 的 `http.disconnect` 立即移除连接，写出限时为发送超时，只登记 GET，`path` 不可配置、时长用 Go 写法或毫秒整数，先注册、持发送锁写出响应头与 connected）。

### App 接口、地区与 IP

- App 的地区树与字典查询要求租户，按域名查询租户忽略租户过滤，响应只含 id、name。
- 地区与 IP：规则与样本同 Go 参照（Go 第 13 节「地区与 IP」同样适用：IPv6 按不合法、系统异常；IP 的 196 条输入与 Java 库级实跑逐条一致，未经 Java 服务的 HTTP 层对照）。

### 数据源配置

只认 `jdbc:mysql://`、`jdbc:postgresql://` 两种地址，其它一律 1_001_007_001（Go 另支持 SQL Server、openGauss、金仓）。Go 第 13 节「数据源配置」中这几条同样适用：超时 5 秒；JDBC 地址的解析范围；主库只展示白名单参数；密钥长度不对时启动失败。Python 自己的几处：

- MySQL 的 `sslMode`（`useSSL`）：DISABLED 明文；PREFERRED（默认）先以 TLS 连接、不校验证书，失败再以明文重试（asyncmy 带上 TLS 后不会自己退回明文）；REQUIRED 用 TLS、不校验证书；VERIFY_CA 校验证书链；VERIFY_IDENTITY 再校验主机名。证书用系统信任库，`trustCertificateKeyStoreUrl` 等参数不转换。只有明文连接实跑（E2E 用 `useSSL=false` 与 `sslMode=DISABLED`）。
- PostgreSQL 的 `sslmode` 原样交给 asyncpg（`ssl=true` 时为 verify-full），`currentSchema`、`ApplicationName` 作为启动参数；能连上的情形在 `run.sh --db postgresql` 的本轮库上实跑（`sslmode=disable`、`currentSchema=public`），TLS 没有实跑。
- JDBC 库名与查询串里不合法的 `%` 转义、查询串里的 `;` 按无法连接处理（同 Go `url.ParseQuery`、`PathUnescape`），库名解出的不是合法 UTF-8 时同样按无法连接。

### PostgreSQL 主库的部署步骤

与 Java 相同的部署前提，根 SQL 与服务启动都不改序列：
- 执行部署脚本前将 `search_path` 的首个可用 schema 设为业务 schema。候选表、固定表与序列均按 `current_schema()` 限定，缺少固定表或序列、业务 schema 内带整数 `tenant_id` 的分区根表位于其它 schema 时，在推进前报错。`--raw-import` 只用于 `--suite e2e --db postgresql`，集成测试会改动序列。
- 原样导入根 `sql/postgresql/ruoyi-vue-pro.sql` 后 `system_tenant_seq` 为 167、未取号，而种子 `system_role` 已有 tenant_id 为 167～172 的「租户管理员」角色（`system_tenant` 只到 166）：首次经接口创建租户取到 167，在新租户下查重角色报 1_002_002_001「已经存在名为【租户管理员】的角色」，整笔回滚、序列照样前移（Java 相同）。部署方在导入之后、首次建租户之前，停下所有会取号或写带 tenant_id 表的进程，执行一次 `psql -X -v ON_ERROR_STOP=1 -d <库名> -f python/deploy/postgresql-after-import.sql`（取号规则同已验证的 `rust/deploy`、`go/deploy` 的同名脚本）：把租户序列推到 `system_tenant` 与当前 schema 里所有整数 tenant_id 列已用的最大编号，把 `system_oauth2_access_token_seq` 推到两张令牌表的最大编号（与下面「OAuth2 令牌序列」的三参数语句条件等价）；只在下一次取号不大于已用编号时前移（区分 `is_called`），不回退已超前的序列、不改数据、可重复执行；候选表从 `pg_catalog` 列出，部署账号读不到的表报 permission denied 退出、序列不改；末尾按同一候选重扫，仍落后时报错。脚本另有两处保护：候选表与三张固定表里有对当前账号生效的行级安全（`row_security_active`：开了 RLS 且不是表所有者、没有 BYPASSRLS、不是超级用户，或设了 FORCE）时报错并列出表名，两条序列都不改，脚本不关闭、不绕过行级安全，换表所有者、BYPASSRLS 角色或超级用户执行；两条序列放在同一个 DO 块里先查后改：行级安全、全部最大编号、两条序列的状态与要前移序列的 UPDATE 权限都核对通过才 `setval`，任一失败时两条都不变（`setval` 不随事务回滚，所以不靠事务；检查之后第二条 `setval` 被取消等极端情况会只改一条，重跑即可）；核对段同样先查行级安全。执行前提、账号权限与 `CACHE` 的限制写在脚本头部。服务启动不读写序列（`--raw-import` 的 E2E 核对三个实例启动后仍为 167、未取号）。
- 验证：HTTP E2E 与真库集成各有一份 `test_tenant_sequence.py`（E2E 的在 `e2e/python/`），覆盖原样导入首建失败、执行脚本后首建成功、重复执行、超前不回退、部署账号无权限、行级安全隐藏高位行，以及令牌序列缺 UPDATE 时两条都不变。`run.sh --db postgresql` 导入后执行同一文件，核对行在本轮日志 `after-import.log`。

### System OAuth2 管理的差异

- PostgreSQL 的 OAuth2 令牌序列（与 Java 相同，记录切换步骤）：Java 9be291b 的 `OAuth2RefreshTokenDO` 与 `OAuth2AccessTokenDO` 都是 `@KeySequence("system_oauth2_access_token_seq")`，Python 照此让刷新令牌取访问令牌序列（`db.SEQUENCE_OVERRIDES`，同 Go 参照）。早期版本按表名取过 `system_oauth2_refresh_token_seq`，由它们写过刷新令牌的库，刷新令牌编号可能超过访问令牌序列，升级时先在停服或无签发时执行一次（服务启动时不改库，根 SQL 不改；只前移、不回退，Java 写入的库执行也无害；用三参数 `setval`：两张表都没有达到 `last_value` 的编号时保留序列原来的 `is_called`，未取过号的空库下一个编号仍是 1，不跳号，否则推到已用的最大编号并标记已取）：
  `SELECT setval('system_oauth2_access_token_seq', GREATEST(s.last_value, m.id), s.is_called OR m.id >= s.last_value) FROM system_oauth2_access_token_seq s, (SELECT GREATEST((SELECT COALESCE(MAX(id), 0) FROM system_oauth2_refresh_token), (SELECT COALESCE(MAX(id), 0) FROM system_oauth2_access_token)) AS id) m;`
  「停服或无签发」指所有会写这两张表的进程都已停止签发，包括旧版本实例、其它语言实例和运维脚本。默认序列（`CACHE 1`）下可以重复执行。部署把序列改成 `CACHE` 大于 1 时，持有旧号段的连接要全部退出后再恢复签发，这一条没有实测。回切到按表名取 `system_oauth2_refresh_token_seq` 的旧版本时，同样先停下所有签发，执行
  `SELECT setval('system_oauth2_refresh_token_seq', GREATEST(s.last_value, m.id), s.is_called OR m.id >= s.last_value) FROM system_oauth2_refresh_token_seq s, (SELECT COALESCE(MAX(id), 0) AS id FROM system_oauth2_refresh_token) m;`
  再启动旧版本。漏跑升级语句导致签发失败、补跑之后：注册已建好的账号直接登录；短信登录要重新获取验证码；扫码登录要重新生成二维码并扫码；密码登录时已绑定的社交账号保持绑定；直接社交登录要重新发起授权。
  验证用例是 `test_oauth2_token_sequence.py`。

### 社交登录的差异

Go 第 13 节「社交登录的差异与 OAuth2 管理端」各条同样适用（不保存令牌、授权码与 state，接续记录代替 Java 按 type + code + state 的查库，state 一次性且绑定租户、用户类型、平台与社交客户端，授权码与 state 限 256 个字符，平台错误只给本地文案与错误码、不跟随重定向、不走代理环境变量，绑定时锁定用户并校验不存在与停用，API 日志不记授权码、state 与密钥，昵称、头像按列宽截断，客户端每次查库）。Python 自己的几处：

- 查重与 Java 一样走 selectOne：同租户同平台同用户类型的社交客户端、同用户类型 + 社交用户的绑定有多行时按系统异常，不写库。同 type + openid 的社交用户有多行时取编号最小的一行；Java 用 `selectFirstOne` 取第一行，没有指定排序。
- 传输错误的固定分类按 Python 的异常类型给出（超时、证书校验失败、TLS 握手失败、域名解析失败、连接被拒绝、连接被关闭、连接失败、请求失败），与 Go 的分类名不完全相同，都不带地址与底层错误文本。

### 邮件

Go 第 13 节「邮件」各条同样适用（账号、模板不缓存；每步限时、整次 10 分钟上限、QUIT 最多等 5 秒、停机 10 秒后取消；TLS 校验证书链与主机名；`send_exception` 只记「SMTP 阶段 + 归一化原因 + 应答码」，同 Go 的文案；只实现 LOGIN、PLAIN；Message-ID 为 `<32 位十六进制@本机名>`；编码字一律 B 编码，折行位置按 Java 实跑；正文的 Jsoup 处理与 Jsoup 1.24.1 实跑逐字节一致）。Python 自己的几处：

- EHLO 的扩展名按大写折叠后匹配（同 JavaMail，服务端写成小写 `auth` 时照常认证；Go 参照的 `net/smtp` 不折叠）。PLAIN 被要求继续应答时直接断开连接（同 Java；Go 先回 `*` 再 QUIT），都不投递。
- 停机取消后台发送用 asyncio 任务取消，取消原因不写进日志（日志保持 INIT，同 Go）；发送成功后的写库不随取消中断。
- 邮件头宽度按字符计：编码之后的邮件头只有 ASCII，只有不需要编码的非 ASCII 发件地址（`@Email` 允许）与 Go 按字节计的折行位置不同。
- Jsoup 移植（`jsoup.py`）按码点处理，Java 按 UTF-16：孤立代理项在文本与属性里写成 `&#x..;`、相邻的高低代理合成一个字符（同 Java）；`script`/`style` 原文与注释里保持原样，发送时按 `?` 编码。

### 短信

Go 第 13 节「短信」各条同样适用（不缓存渠道客户端与模板；验证码范围默认 6 位、启动时校验；验证码绑定签发租户，租户为 0 的旧行不通过；同一手机号并发签发只有一个成功；短信日志不存认证验证码、读出时遮蔽旧日志，API 日志不记 `sms-login`、`reset-password` 的 `code`；回调只更新该渠道的日志，日志的渠道编码取实际渠道；回调不验签）。Python 自己的几处：

- 同一手机号签发的互斥用数据库命名锁（`Database.locked_transaction`，命名空间 `sms_code_send`、键为手机号：MySQL `GET_LOCK(锁名, 0)` 在提交后才释放，锁名在服务端按 `CONCAT('yudao:sms_code_send:', SHA1(CONCAT(COALESCE(DATABASE(), ''), ':', 手机号)))` 拼出，与 PHP、Node.js 相同，共用一台 MySQL 的不同应用库互不误判、本库同一手机号仍互斥；PostgreSQL `pg_try_advisory_xact_lock`，咨询锁本身按库区分，键是 `sms_code_send_lock:{手机号}` 的 SHA-256 前 8 字节），查最新记录、发送间隔与当日条数的判断、插入在这个锁的同一事务与连接里，没有租期；事务固定 READ COMMITTED（MySQL 默认 REPEATABLE READ、部署把 PostgreSQL 默认级别调高时，拿到锁之后的查询可能看不到上一个持有者刚提交的验证码；支持的部署不需要改数据库默认隔离级别）。持锁连接断开时插入回滚、锁同时释放；MySQL 释放锁失败（报错，或 `RELEASE_LOCK` 没有返回 1）时作废连接、不覆盖已提交的签发结果。没拿到锁照旧按发送过快（1_002_014_005）；OceanBase 取到 `GET_LOCK` 后还要占用占位行，等占位行超时同样按发送过快（第 6 节）。签发事务确认提交后立即把整个发送（查模板与渠道、写发送日志、启动后台发送）交给 `PostCommitTasks`：之后在释放命名锁、归还连接或发送准备时请求被取消，发送照常执行且只执行一次，提交前取消则回滚、不发送；请求没被取消时等发送准备结束，模板、渠道、手机号的错误照常返回（Java 同步执行，没有取消）。提交本身被取消时结果不确定，按未提交处理、不发送（验证码可能已写入，重试受发送间隔约束）。早期版本的锁名或键不同，升级时先停掉同一业务库上旧实例的签发、等在途请求结束，再启动新版本。
- 后台发送用 asyncio 任务，异常只记异常类型（不带原文，可能含手机号与参数）；停机时到上限取消仍在发送的（Go 只等待不取消），已发出的结果照常写回。
- 渠道请求超过 2 分钟按发送出错记 `EXCEPTION`，原因为 `TimeoutError`（Go 为 context 超时的文案）。
- 渠道请求用 httpx（连接 10 秒、整体 30 秒、不跟随重定向、响应上限 8 MiB，同 Go）。httpx 读代理时在 macOS 上还会读系统代理设置、且不自动绕过 127.0.0.1（Linux 上只读环境变量，同 Go）；单测用 `NO_PROXY=*` 固定。
- 回调报文里的 Java `LocalDateTime` 超出 Python datetime 的 1–9999 年时：阿里云、腾讯云的回执时间为空，华为云、七牛云按 `DateTimeException` 处理（文案是 Python 自己的说明）；纳秒截到微秒。数字按 Java 的 UTF-16 码元判断，增补平面的数字不算数字（同 Java，Go 参照接受）。

### 代码生成

Go 第 13 节「代码生成」中关于表定义管理的前三条同样适用（外部数据源只读 MySQL、PostgreSQL 的表结构，主库另支持 Oracle，见第 6 节；导入的表结构在事务开始前全部读取，读取失败的错误在该表的位置报出，事务只写本库；`tableNames` 含 null 成员按系统异常）。Python 自己的几处：

- 修改请求的 `table`、`columns` 按文档顺序逐次出现绑定（`body.iter_object`），同时有类型错误时报先出现的那个（同 Jackson）；顶层重复出现时前一次的类型错误先报出，后一次覆盖前一次、为 null 时重置为 null（同 Jackson 的流式反序列化）。`columns` 的 null 成员同 Java 9be291b8：`@Valid` 跳过，绑定后先过权限、表存在性（子表模板再过主表存在性，关联字段查找先遇到 null 成员时按 `CollUtil.findOne` 的 NPE 为系统异常），之后随 `BeanUtils.toBean` 与 `convertList` 的非空过滤跳过，其余照常更新并成功。
- 导入、同步的表名同 Java `addInclude` 按逗号拆开（去掉空段，不去前后空白），与表名忽略大小写相等即匹配，多张匹配时取排序后的第一张。忽略大小写按 Java 17 `String#equalsIgnoreCase`：UTF-16 长度相同，逐字符先比大写、再比大写转小写（`…_I` 匹配 `…_ı` 与 `…_i`，`ß` 等于 `ẞ`、不等于 `SS`）。生成用到的 hutool `equalsIgnoreCase`、`endWithIgnoreCase` 用同一套映射。
- 命名转换逐个 UTF-16 码元判断大小写（Hutool 5.8.48 的 `upperFirst`、`lowerFirst`、`NamingCase`）：补充平面字母与 `ǅ` 这类标题大小写字母原样保留，Python 3.12 认作大小写而 Java 17 不认的 17 个 BMP 字符按非大小写。MyBatis-Plus `underlineToCamel`（javaField 的默认值）在补充平面与标题大小写上的差异未对齐。
- 表名为 null 或空串时，排除系统表后取排序的第一张表；只有逗号时不加过滤，系统表也在内。与 Java 相同。
- 有意差异：不把用户提交的表名当正则全匹配，Java `tableNameMatches` 的正则分支放在事件循环上执行会被高回溯的模式阻塞。固定的排除规则 `EXCLUDE_TABLES` 仍按正则。
- 同步在写事务外读取表结构（编号 0 的主库与外部数据源都不在持锁期间占用连接），写事务（READ COMMITTED）里先 `SELECT … FOR UPDATE` 锁住活动的父表定义行并重新核对：读取期间被删除时报表定义不存在、不写字段；表名或数据源被修改时本次不写入，按新定义重读（最多 3 次，仍在变化时按系统异常）。按旧表名或旧数据源读取失败（连不上、表不存在、注释为空等）时同样先锁住复核，表定义已删除报表定义不存在、已改名或换数据源按新定义重读，未变才报这次读取的错误。数据源配置只在读取表结构时取一次：读取期间同一编号的配置被修改或删除时，仍按已读到的结构写入，同 Java。删除、批量删除（编号升序）、修改按同一顺序先锁父表定义行，同一表定义的同步与删除、并发同步在锁上串行，已删除的表不留下活动字段、不产生重复字段。Java 没有这把锁（同步与删除并发时可能给已删除的表留下活动字段）。
- 同步后用旧编辑页保存（与 Java 相同，不改）：同步把有变化的字段删除重建（已有字段每次都判为修改，编号全换），之后用同步前打开的编辑页保存时，子表关联字段 `subJoinColumnId` 只在请求的 `columns` 里查找（Java `updateCodegen` 的 `CollUtil.findOne(updateReqVO.getColumns(), …)`，不查库里的活动字段），旧编号在请求里，校验通过；表与字段按 `updateById` 更新，带 `deleted = 0` 条件（MyBatis-Plus `@TableLogic`），旧编号的字段已逻辑删除、更新 0 行不报错。结果是返回成功、`sub_join_column_id` 保留旧编号、活动字段的修改没有生效，之后生成主表时按子表的字段不存在（1_001_004_011）报错；重新打开编辑页再保存即可。Java 侧按源码推断，未实跑；Python 由 `test_infra_codegen_consistency.py` 覆盖。
- PostgreSQL 主键列按主键约束的 `pg_constraint.conkey`（同 pgjdbc 42.7.14 `getPrimaryKeys`），主键索引 `INCLUDE` 的附带列不算主键。
- 预览与下载的取舍同 Go 第 13 节「代码生成」：支持 Vue3 Element Plus（20）、Vben2（30）的单表、树表、子表和三种主表模板，其它前端在校验之后返回 501；SQL 与 Vue 逐字节一致，ZIP 的压缩字节与时间戳不同；Java 的 `yudao.codegen` 配置按 `application.yaml` 固定。后端生成 Python 而不是 Java，类型对应如下：

  | Java | Python | 响应与边界 |
  | --- | --- | --- |
  | Long、Integer、Short、Byte | int（Int64、Int32、Int16、Int8） | Byte 的查询参数只认 -128 到 127，请求体按 Jackson 支持无符号写法 |
  | Boolean | bool | 库里用 `Bit` |
  | LocalDateTime、Date | datetime | 毫秒时间戳 |
  | LocalDate（原生 DATE） | date | `[年,月,日]` |
  | LocalTime（原生 TIME） | time | `[时,分]`，秒或纳秒非 0 时加秒、纳秒 |
  | BigDecimal | Decimal（`JavaDecimal`） | 按 `BigDecimal#toString` 原样输出数字，保留末尾零，不经浮点 |
  | Double、Float | float（`JavaDouble`、`JavaFloat`） | 按 `Double#toString` 的写法（`1.0E100`） |
  | List | JSON 数组文本 | null 成员原位保留 |

- 生成物的请求体：
  - LocalDate、LocalTime 按 jsr310 反序列化器：ISO 字符串先 trim，也认数组写法，LocalDate 的整数按 epoch 天数。写法不符报「请求参数类型错误:原值」，布尔、小数等报「请求参数类型错误:字段」。
  - BigDecimal 在绑定时转换：数字取原文；字符串 trim 后为空或为 `null` 时为 null，再过 `@NotNull`。字符串先过 Jackson `NumberInput.looksLikeValidNumber`（`1.`、`.5` 认，`1.e5`、`.e5`、`1e` 不认），再按 JDK 17 `new BigDecimal` 的指数与小数位数范围，不符报「请求参数类型错误:原文」。不带引号的数字越界按系统异常。
  - Double、Float 的空白与 `"null"` 同上，另认 `"NaN"`、`"Infinity"`、`"INF"` 及带负号的两种。超出范围不报错（上溢为 Infinity、下溢为 0.0），Float 从十进制直接舍入到单精度。
  - 多个必填字段同时为 null 时，Java 报哪一个不固定。
- 生成物写库照 Java 的 JDBC：
  - BigDecimal 的范围与舍入交给库：超出列范围两种库都是系统异常，多出的小数位按库四舍五入。
  - MySQL 不能存非有限数，执行前按系统异常；PostgreSQL 照存，响应按 Jackson 输出 `"Infinity"`、`"NaN"` 字符串。有限值按 float 交给驱动，不经 Decimal。
  - Float 在 MySQL 按单精度的最短十进制写法发送，在 PostgreSQL 传单精度值本身。
  - 元数据把 MySQL `float`、`double`、`real` 与 PostgreSQL `float4`、`float8` 都映射成 Double（同 MyBatis-Plus Generator），只有手工改 javaType 才生成 Float。单精度列按 Double 写入 0.1 后同值等查不命中，与 Java 相同，生成的服务保持精确等值查询。默认 Double 读取 PostgreSQL real 时，末位可能与 pgjdbc 的文本读取不同。
  - LocalDateTime（ISO 写法）的纳秒四舍五入到微秒，可进到下一秒、跨午夜，带 `Z` 或偏移时先换到服务时区。`9999-12-31T23:59:59.9999995` 进位到 10000 年：Java 写 MySQL 报错、写 PostgreSQL 成功，Python datetime 只到 9999 年，两库都按系统异常，不静默截断。查询条件里的同一个值保留 `.999999`，Java 没有实跑。
- 主键固定 Long。非时间字段的 BETWEEN 按等于，`age[0]=1` 这样的下标写法按系统异常（Java 生成数组按区间绑定）。查询条件里 LocalTime 的秒小数截断到微秒。
- 生成的 Python 过 ruff（不查行宽）、ruff format 与 mypy strict。
- 树表生成 /list，省略分页和批量删除，新增、修改校验父节点及同级名称，禁止将自己或后代设为上级，删除前检查子节点。Vben2 生成与 Java 相同的四个文件，Java 的 Vben2 模板没有树表和主子表专用分支。
- 生成物的分页条件按 Java pageReqVO 的绑定：BETWEEN 的 LocalDateTime、LocalDate、LocalTime 数组带 `@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")`，LocalDate 取日期、LocalTime 取时间，失败时回退 ISO 写法（Spring 6.2.19 实跑）；非 BETWEEN 的三种时间字段没有 `@DateTimeFormat`，只认 ISO（`yyyy-MM-dd`、`HH:mm[:ss]`、`yyyy-MM-ddTHH:mm[:ss]`，`2000-01-02 03:04:05` 按「请求参数不正确」，同 Java）；Spring 随服务端 Locale 变化的本地化短写法（zh-CN 的 `2000/1/2` 等）不支持。BigDecimal 条件去掉全部空白、为空时为 null（Vue 清空输入框时不再报类型错误），失败文案取 `new BigDecimal` 的常见几种（首个非法字符、多个小数点、没有数字）；Double、Float 条件按 `Double#valueOf`、`Float#valueOf`（`number.parse_float`）：`1.5d`、`1.5F`、`NaN`、`Infinity`、十六进制 `0x1.8p1` 这些 Java 能读的写法照常转换，超出范围为 Infinity 或 0.0，Float 舍入到单精度；失败文案按 `For input string`，与转换规则一样按 JDK 源码推断，未单独实跑。
- 生成物的主键与固定列：
  - 主键取表定义标记的主键列，属性名不是 `id` 时请求与响应按该属性名，PostgreSQL 新增取 `<表名>_seq`。没有主键标记时按 `id` 生成，同名的 `id` 列让给它。Vue3 列表的 `row-key`、编辑、删除与多选取主键的属性名（Java 模板写死 `id`），详情与删除的请求参数仍是 `id`。
  - BaseDO 与租户的列只在表里有同名物理列时生成，按 `column_name` 识别，改 javaField 只改变 JSON 属性名，租户过滤、写租户与逻辑删除照常。没有 `tenant_id` 的表不按租户过滤（相当于 Java 配进 `yudao.tenant.ignore-tables`），没有 `deleted` 的表物理删除，审计列只写表里有的，没有可写列的修改不发 UPDATE。普通列的 javaField 与固定列标准名相同时仍是普通字段（Java 把它排除出 DO）。
  - MySQL 的固定列名不分大小写（`TENANT_ID`、`Deleted`），表映射写物理列名、以标准名作 SQLAlchemy 的 `key`。PostgreSQL 只认完全相同的列名，带引号的 `"TENANT_ID"` 是普通列。
  - deleted 的响应照 Java RespVO 的字段类型：MySQL `bit(1)` 为 `true`/`false`，PostgreSQL `int2` 为 `0`/`1`。查询条件同样按 javaType 绑定。
- 生成物的命名：
  - Python 属性名取 javaField 的下划线写法，JSON 名由 alias 保持原 javaField。先按 NFKC 归一化（解析器会把 `ofﬁce` 与 `office` 视为同名），非法字符换成下划线，去掉前导下划线（Pydantic 把前导下划线当私有属性），结果以数字开头或为空时补 `field_` 前缀。
  - 每个字段都生成，属性名不重复：普通写法按字段顺序先到先得，不能等于别的字段的 javaField（VO 开着 `populate_by_name`，按名字也能填值）、`id` 或固定列标准名，冲突时加下划线后缀。
  - 两个字段的 javaField 完全相同时，请求体同一个键填给两项，响应取后一项。Java 生成的 VO 编译不过，不在可用组合内。
  - 模块名、业务名是 Python 关键字时包路径加下划线后缀（`import_`），业务名为空时取类名的下划线写法，前端路径同 Java 不变。
- PostgreSQL 的 `timestamptz`、`timetz` 与 `bit(n)` 布尔列没有专门处理，不在支持范围。
- 生成物的接入（`__init__.py` 写明）：包整体放在 `app/<模块>/<业务>/`，repository、service、router 从本包的 `models` 导入表与转换函数；在 `app/assembly.py` 装配生成的服务，在 `app/routes.py` 向管理后台的 `routes` 或用户 App 的 `app_routes` 登记 `router.register`，第三个参数传 `s.dicts`。同时用 `app.framework.apilog.routes.register_routes(router.API_ROUTES)` 登记各接口的 Java 元数据（否则访问日志没有模块与操作名、`test_every_registered_route_has_java_metadata` 不通过）。
- 生成的 `GET /export-excel` 复用分页或树表列表的参数绑定和租户范围。管理后台校验 `:export` 权限，用户 App 要求登录。分页查询先校验参数，再用 `export_page` 取全部匹配行。按响应字段的顺序导出，字典列写标签，多选无字典时写 JSON 数组。`tests/integration/test_infra_codegen_runtime.py` 在两种库上挂载生成物并经 HTTP 检查导出。
- PostgreSQL 菜单 SQL 的部署前提（与 Java 相同，不改模板与根 SQL）：`sql/sql.sql` 的 PostgreSQL 分支省略 `system_menu.id`、父菜单编号取 `lastval()`，与 Java 9be291b8 `sql.vm` 的输出逐字节相同（56 组摘要对照）；根 SQL 的 `system_menu.id` 没有默认值、`system_menu_seq` 单独存在，原样执行在第一条 INSERT 报 23502（not-null）并整块回滚，Java 产物同样不能直接执行。部署时先执行一次 `ALTER TABLE system_menu ALTER COLUMN id SET DEFAULT nextval('system_menu_seq');`（菜单服务按 `insert_returning_id` 先取同一序列再写 id，加默认值不影响），之后同一份 SQL 原样执行；HTTP E2E 在 PostgreSQL 上先验原样执行失败、行数不变，再加默认值执行成功，结束时去掉默认值。另一处与 Java 相同、不改：设置里修改的类名显示文字含单引号时直接代入菜单 SQL 的字符串字面量（Java `sql.vm` 同样不转义），SQL 无法执行，需在设置里避免单引号。

### 定时任务与执行日志

- 停机期间错过的触发直接跳过，启动后从当前时刻起算；暂停留下的计划时刻只在内存里，重启后不补。Java 会补上，落后不超过 60 秒的逐个补，超过的合并成一次。
- 修改任务换了处理器时查重，已被其它任务使用就报处理器已存在；Java 只在创建时查。
- 执行日志管理端照 JobLogController、JobLogMapper#selectPage（9be291b8）：JobLogDO 标注 @TenantIgnore（表没有 tenant_id），各租户看到同一批日志，请求仍按普通接口带租户；`get` 按逻辑删除过滤，不存在为 `data: null`；`page` 的 `jobId` 相等、`handlerName` 模糊（不转义 `%`、`_`）、`beginTime` 为 `begin_time >=`、`endTime` 为 `end_time <=`（运行中的行 `end_time` 为 NULL，带 `endTime` 时不命中）、`status` 相等，id 倒序。`beginTime`、`endTime` 是单个 `@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss") LocalDateTime`（不是区间数组）：不去首尾空白，失败回退 ISO（`T` 不区分大小写、秒可省略、小数 0–9 位，`10:00:00.` 这样只有小数点也接受），多个值取第一个，没有文本（`Character#isWhitespace`，全角空格算空白，U+00A0、U+0085、U+FEFF 不算）为 null，报错文案与源类型（单值 String、多值 String[]）同 Spring 6.2.19 实跑（`tests/framework/fixtures/datetime_format_probe.tsv`）。差异：带 `+` 的 5 位以上年份 Java 能解析（如 `+12026-01-02T03:04`），这里按格式错误（同 Go）。秒的小数按驱动的写法四舍五入到微秒（纳秒第 7 位起四舍五入，可进位到秒、跨日），再作为参数比较：MySQL 根 SQL 的 `begin_time`、`end_time` 是 `datetime`（只到秒），PostgreSQL 是 `timestamp`（存到微秒），两种库都按带微秒的参数比较，如 `endTime=…04.9999995` 进位成 `…05` 后命中 `end_time` 为 `…05` 的行（集成用例两库都断言）。下标与默认值参数（`beginTime[0]`、`!beginTime`、`_status`、`jobId[]`、`handlerName.x` 等）按 Spring `WebDataBinder` 处理（第 5 节 `QueryBinder`），与固定 Java 9be291b8 MockMvc 实跑的 200 条对照。区间条件与生成物的 LocalDateTime 条件用同一个 ISO 回退。公共用例 `e2e/tests/test_infra_job_log.py` 逐份对照 Java 的真实 HTTP 响应（`e2e/support/fixtures/job_log_java_9be291b8.json`），值与 JobLogRespVO 的键序相同，外壳的键序不同：Java 9be291b8 自 f88f8d2158（2025-07-22）起 CommonResult 输出 `code、msg、data`、PageResult 输出 `total、list`，仓库共用约定与本服务是 `code、data、msg` 与 `list、total`，属全仓响应外壳的约定，不在本模块单独改。

### 与 Java 相同、记录在案的行为

- 请求体字段类型错误时，Java `GlobalExceptionHandler` 用 `InvalidFormatException.getValue()` 拼出「请求参数类型错误:值」，原样回显整个非法值（可能很长）；Python 照做。整数按 `Integer.parseInt` 逐位累加、越界即停，超长数字串不做大整数转换。
- 同一 `client_id` 有多行未删除的 OAuth2 客户端、同一租户下有同名未删除用户、同名租户以及上面列出的各处查重遇到多行时都按系统异常（MyBatis `selectOne` 的 `TooManyResultsException`），不任取一行。
- `@Email` 按 Hibernate Validator 8.0.3 `EmailValidator`：本地部分不超过 64 个 UTF-16 单元并匹配其正则；域名不以 `.` 结尾，经 `IDN.toASCII`（IDNA2003，未分配码位拒绝）后不超过 255 个字符，再匹配域名、`[IPv4]`、`[IPv6:…]` 三种形式（`validation.is_email`）。`tests/framework/fixtures/email_hibernate_probe.tsv` 是 JDK 17.0.17 上 `EmailProbe.java` 的 101 条实跑结果，单测逐条比对。
- `@DateTimeFormat LocalDateTime[]` 查询参数（如 `createTime`）按 Spring 6.2.19 `WebDataBinder` 绑定：单个值按逗号切分、逐项 `trim`、空白为 null；重复参数不切分不 trim；`createTime[i]` 逐项转换，下标按 `Integer.parseInt`（非法下标、负数、超过自动增长上限 256 且值合法时按系统异常），参数按名字排序依次应用，`createTime[]` 只在没有 `createTime` 时最后应用（`!createTime` 默认值、`_createTime` 标记为空数组同样只在没有 `createTime` 时生效）；错误文案区分整体与逐项，逐项文案按 VO 字段注解的源码顺序列出 `@Schema`、`@DateTimeFormat`（生成 VO 与参数配置等为 `@Schema` 在前，字典类型、租户与套餐、短信、错误日志、任务日志等手写 VO 为 `@DateTimeFormat` 在前，第 5 节），整体文案不带注解（`web/params.py` `QueryBinder.time_range`）。`tests/framework/fixtures/time_range_spring_probe.tsv` 是 `BinderProbe.java` 的 60 条实跑结果，单测逐条比对；默认值、标记与注解顺序另由 `query_object_bind_probe.tsv` 对照。
- 没有 `Content-Type` 的请求：没有请求体时报「请求体缺失」，有请求体时 POST/PUT/PATCH 报 `Content-Type 'application/octet-stream' is not supported`（Spring `readWithMessageConverters`）。路径不匹配尾斜杠（Spring 6），`/path/` 按不存在的路径处理，不做 307 重定向，404 消息中的资源路径为 `path`。Java 正则的 `\d`、`\w` 只认 ASCII。
- 连接串格式在配置阶段校验（退出码 2，信息不回显原值）；`YUDAO_DATABASE_URL` 未写端口时 MySQL 取 3306、PostgreSQL 取 5432，PostgreSQL 显式写 `:0` 时配置错误（不改连默认端口），MySQL 显式写 `:0` 时取 3306；启动失败只在库表缺列时回显表名与列名，其它异常只记类型。
- 先查后写、不加锁（同 Java）：删除租户套餐先按套餐编号数租户、再逻辑删除，与并发的创建租户、换套餐之间没有锁；错误日志 `update-status` 先查处理状态、再按编号更新，并发时两次都可能成功（第 9 节）。
