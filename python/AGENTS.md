# Python 实现约定

继承[根规范](../AGENTS.md)，这里只写 Python 的做法。契约基线、线格式、租户、事务、测试与运行证据以根规范为准；令牌、提交后副作用这类已在 Rust、Go 确认过的家族约定，以 [Rust 规范](../rust/AGENTS.md)和 [Go 规范](../go/AGENTS.md)的对应章节为准，本文件只写 Python 的落点和要额外防的坑。

## 1. 现状

- 已开工（2026-12，用户要求六种语言同时开工，取代下面「按需立项」的开工时间，不改选型与范围）。第一条纵切已建：MySQL 上的租户查名（`get-id-by-name`、`simple-list`、`get-by-website`）、登录、权限信息、刷新、登出，自实现验证码三种模式（`/system/captcha/get`、`/check` 与登录二次校验），请求相容（Jackson 式请求体、首个违规、租户与切换租户、404/405/500、CORS）。单测、真库集成和 HTTP E2E 的命令与实跑结果见第 10、11 节。之后已实现 System 的部门、岗位、字典、菜单、角色与授权、操作日志、登录日志管理端（`/system/login-log/get`、`/page`）、用户与个人中心、租户与租户套餐，以及 Infra 参数配置、API 访问日志与错误日志（写入与管理端查询）、文件配置与文件管理（存储只验收 DB 与 LOCAL，S3、FTP、SFTP 只有配置的增删改查，文件读写返回系统异常；含 multipart 解析与 tika-core 类型识别的移植；各模块与 Java 的差异见第 13 节），System 通知公告（含推送 `/system/notice/push`）与站内信（模板、发送、我的站内信），Infra Redis 监控（`/infra/redis/get-monitor-info`），Infra WebSocket（`/infra/ws`，演示消息监听）与 SSE（`/infra/sse/connect`、`/infra/sse/close`，管理端 `get-config`、`send-demo`；与 Java 一样默认关闭，`YUDAO_SSE_ENABLE=true` 打开，第 9 节），System 地区与 IP（`/system/area/tree`、`/system/area/get-by-ip`），Infra 数据源配置（`/infra/data-source-config/*`，连接校验支持 `jdbc:mysql://`、`jdbc:postgresql://`，能连上的 PostgreSQL 在 `run.sh --db postgresql` 里用本轮库验证），System OAuth2 客户端管理与访问令牌管理（`/system/oauth2-client/*`、`/system/oauth2-token/*`，第 9 节；授权码模式与开放接口 `/system/oauth2/*` 同 Go 参照不在首版），System 社交登录（社交客户端与社交用户管理、`/system/auth/social-auth-redirect`、`/system/auth/social-login`、账号密码登录时绑定、个人中心绑定与解绑，第 9 节；经 HTTP 只用 E2E 的本机钉钉替身验证，其它平台只有请求层的单元测试，没有连过真实平台；小程序订阅消息不在首版），System 邮件（账号、模板、日志的管理接口与发送，第 9 节；SMTP 用标准库 asyncio/ssl 自写客户端，正文的 Jsoup 1.24.1 规则经 Go 参照 `jsoup.go` 移植，不引入依赖；经 HTTP 的投递只用 E2E 进程内的明文 SMTP 验证，STARTTLS 与隐式 TLS 只有单元测试，没有连过真实邮箱），System 短信（渠道、模板、日志的管理接口与测试发送，阿里云、腾讯云、华为云、七牛云四个免登录回调，五个渠道客户端（另有钉钉调试渠道）；管理端发送验证码、短信登录、找回密码，第 9 节；渠道请求只有单元测试对照，没有连过真实渠道；两个导出接口等 Excel 库），管理端注册（`/system/auth/register`）与扫码登录（`/system/auth/create-qrcode`、`confirm-qrcode`、`qrcode-login`，第 9 节），Infra 代码生成的表定义管理（`/infra/codegen/db/table/list`、`create-list`、`update`、`sync-from-db`、`delete`、`delete-list`、`table/list`、`table/page`、`detail`，表结构读取 MySQL 与 PostgreSQL）与预览、下载（`/infra/codegen/preview`、`download`，只支持前端 Vue3 Element Plus 与单表、子表模板，后端生成 Python 代码，其它组合返回 501；第 9 节）。定时任务与执行日志因 croniter 对照未通过而暂停，等用户选定 Cron 方案（第 12 节）；System/Infra 其余模块未开始。
- PostgreSQL：同一批 HTTP E2E 已在 PostgreSQL 17.12 上实跑通过（`run.sh --db postgresql`，第 6、11 节）；真库集成测试在两种库上都全量跑（每个集成文件都标了 `postgresql`，方言专属的 4 个用例按库跳过，第 10 节）。
- 未验证：Vue3 Element Plus 浏览器联调；OpenAPI 与 Java 的导出对照；bcrypt 与 Java 哈希双向互认（只验证了 `$2a$` 前缀的哈希能被本服务校验）。
- 设计来源是后端调研页（`ruoyi-backend-survey.html`，不在本仓库）的 Python 面板：用户已确认 49/49 项，即 3 个首版确认点、19 项技术选型、27 个模块。目录按「分层」一项确认的单包 FastAPI，即路线 1。页上标为「尚未实测」的，本文件写在第 2 节表格的「落地前要验证」列或对应章节的待验项里。
- 原定开工条件（按需立项、等共用 E2E 覆盖登录等四组）已被上面的同时开工要求取代；共用用例抽到仓库根 `e2e/` 后，`e2e/python/` 改为只放启动与 Python 专属用例。
- 范围是芋道 Java 后端的 System + Infra，固定基线见根 `README.md`。独立运行，首发单节点：一个进程、一个 worker，不开多进程，因为进程内的调度器和推送 Hub 都只在单 worker 下成立。先验 Vue3 Element Plus。MySQL 先交付，PostgreSQL 用同一批用例实跑通过后再声明支持。
- 建立 `pyproject.toml`、验收命令或 E2E 入口时，在同一次变更里更新本文件。

## 2. 已确认的选型

| 方面 | 选择 | 落地前要验证 |
| --- | --- | --- |
| 运行时 | Python 3.12（`requires-python = ">=3.12,<3.13"`，实跑 3.12.14）、uv 锁文件、asyncio、Uvicorn 单 worker（h11） | 单 worker 吞吐 |
| HTTP | FastAPI + Pydantic v2，自有异常处理器 | 第 4 节列出的默认行为 |
| 数据访问 | SQLAlchemy 2.x asyncio，只作查询构造；驱动参照 RuoYi-FastAPI 的 asyncmy（MySQL）与 asyncpg（PostgreSQL） | `bit(1)`、零值更新、时间时区；PostgreSQL 序列主键 |
| Redis | redis-py 的 asyncio 客户端 | — |
| 令牌 | `uuid.uuid4().hex`；密码用 bcrypt 包 | 与 Java 哈希双向互认（未实测） |
| 调度 | croniter 计算触发时间，调度循环自己写；APScheduler 加表达式转换备选 | Java Cron 样本对照 |
| 推送 | 进程内发送；WebSocket 用 Starlette 的 WebSocket 加 Uvicorn 的 wsproto 协议实现（依赖 `wsproto`），SSE 是自写的 ASGI 流式响应 | — |
| 验证码 | 服务端自实现，Pillow 出图；AES/ECB 与 PKCS#7 用 cryptography 包（AJ 票据与 `pointJson` 的编码） | — |
| 日志 | 标准库 `logging` 输出 JSON，loguru 备选 | — |
| 出站 HTTP | httpx（社交平台的服务端请求；2026-12 随社交登录从开发依赖移到运行依赖，同 Go 不用第三方平台 SDK） | — |
| 短信 | httpx 直接签名请求各渠道（同 Go、Rust 不引入云厂商 SDK）；验证码计数用 Redis Lua（同 Java 的脚本） | 签名与报文对照 Java 实测样本（第 9 节） |
| 邮件 | 标准库：asyncio 流 + ssl 自写 SMTP 客户端，Jsoup 规则自行移植（`html.entities` 实体表），同 Go 不引入邮件与 HTML 解析库 | SMTP 与 Jsoup 对照（第 9 节） |
| 接口文档 | FastAPI 自带的 OpenAPI 3 | — |
| 测试 | pytest + pytest-asyncio + HTTPX（ASGITransport）；ruff；mypy（strict）；import-linter | — |
| 代码生成 | Jinja2（P2） | 生成物通过检查 |

没有选定的依赖见第 12 节。

## 3. 目录与依赖方向

```text
python/
├── pyproject.toml          # 项目清单，依赖锁在同目录的 uv.lock
├── app/
│   ├── main.py             # FastAPI 实例、装配、路由挂载
│   ├── framework/          # 跨业务能力
│   ├── system/
│   │   ├── dept/ post/ dict/ … # 每个功能 router、service、repository、schemas
│   │   ├── models/             # 本模块共用的表映射
│   │   └── error_code.py       # 数值和文案与 Java ErrorCodeConstants 一致
│   └── infra/
│       ├── config/ …       # 同上；models/、error_code.py 同 system
│       ├── file/           # 文件配置、存储器（DB、LOCAL）、文件管理与下载；filetype/ 是 tika-core 类型识别的移植
│       ├── redis/ sse/ websocket/ # Redis 监控；SSE 的 get-config、send-demo；WebSocket 演示消息监听
│       └── api/            # （待建）供 system 调用：参数配置
└── tests/                  # 单测与真库集成测试
```

| 包 | 允许导入的本仓库包 |
| --- | --- |
| `app.main` | system、infra、framework |
| `app.system` | framework，以及 `app.infra.api` |
| `app.infra` | framework |
| `app.framework` | 无 |

- framework 计划中的包有 web、security、tenant、datapermission、db、redis、captcha、ip、operatelog、push、job，用到时再建；已建 web（含 `multipart.py`、`disposition.py`）、security、tenant、datapermission、db、page、text、hashset、operatelog、apilog、redis、captcha、tasks、logging、json_value（任意 JSON 值在 Java 侧的对象模型：Jackson 读成 `Map<String, Object>`、yudao ObjectMapper 写回与 `Object#toString`，同 Go `framework/javajson`；响应里经 `web.encoding.RawJson` 原样嵌入）、javaprops（JDK 17 `Properties#load` 与底层 `ConcurrentHashMap` 的遍历顺序，同 Go `framework/javaprops`）、websocket、sse（连接、会话与进程内发送器，第 9 节；system 的公告推送直接用 `framework.websocket.sender`、`framework.sse.sender`，不经 `app.infra.api`）。纯工具按类型和行为命名（如 `text.trim_control`、`text.utf16_length`、`web.params.parse_number`），不用 `java_` 一类的来源前缀，对应的 Java 方法写在 docstring 里。业务表、业务 schema 和业务流程留在 system 或 infra。
- framework 需要业务能力时（令牌校验、权限判定、租户校验、字典、操作日志和 API 日志的写入），在 framework 定义 `Protocol`，由 system 或 infra 实现，`main.py` 装配注入。
- Python 不拦循环导入，上表的方向用 import-linter 守住（`pyproject.toml` 的 `[tool.importlinter]`），纳入验收命令。现有三条契约：framework 不导入 system、infra、main、config；system 不导入 main、config、infra（`app.infra.api` 建立后改为只放行该包）；infra 不导入 system、main、config。
- 不建 Alembic 目录，不预先建空文件或空层。函数名取 Java 方法名的 snake_case，方便对照。

## 4. 路由、校验与线格式

- 路由函数只做三件事：取参、调用 service、包装响应。`Request`、`Response` 等 Starlette 类型只出现在 router 和 `framework/web`。
- 下列默认行为在 `framework/web` 统一处理，第一条纵切用真实请求逐项验证：
  - FastAPI 校验失败默认返回 422。改成 HTTP 200，`code` 为 400，`msg` 是「请求参数不正确:」加首个字段的文案。文案取自 Java VO 的注解，写在 schema 上，不用 Pydantic 的默认文案。多个字段同时违规时按 schema 字段声明顺序取第一个（同 Go 第 4 节）；Java 不保证这个顺序，记在第 13 节，共用 E2E 只断言单字段失败（根规范第 6 节）。
  - Vue3 用 qs 的 `allowDots` 发查询参数，数组是 `ids[0]=1` 形式。FastAPI 默认按重复的键解析列表，点号写法和下标数组都要从原始查询串自己解析，并设定下标和参数个数的上限，超出时按参数错误处理。
  - 标量转换按字段目标类型，以固定 Java DTO 的实际字段和 Jackson 2.21.4 的默认行为对照，不按类型大类统一推断。已核对的空串情形：`String` 字段保持空串；`Long` 字段视为 null（`UserSaveReqVO.deptId`）；`Set<Long>` 字段报「请求参数类型错误」，不转 null（`UserSaveReqVO.postIds`）；`byte[]`、`char[]` 得到空数组；`Map<String, Object>` 字段（`NotifyTemplateSendReqVO.templateParams`、`FileConfigSaveReqVO.config`）本身收到空串或只有空白的字符串报「请求参数类型错误:」，其它非对象值报「请求参数类型错误:字段」（NotifyProbe 实跑，`body.convert_map`），对象成员里的 `""` 值原样保留。其它类型按实际字段和反序列化器逐个对照。数字和布尔与字符串互转按 Jackson 默认：字符串字段收到数字或布尔转成字符串，数值、布尔字段收到对应的字符串转成该类型。实现可以像 Rust `framework::web` 的 `parse_json_body` 那样先按目标类型解析、出错再修正，但不照搬它对可空集合的放宽（Rust「与 Java 的差异」）。
- 当前落点（第一条纵切）：路由函数只收 `Request`，FastAPI 不解析请求体和参数。`framework/web/routing.py` 的 `RouteGroup.route` 登记路由与 `Guard` 依赖（顺序：令牌识别 → 登录 → 租户 → 切换租户），`request.py` 的 `bind_json` 按 `body.py` 的 Jackson 规则逐成员解析（文档顺序、首错即停，`Int32`、`Int64` 标注整数宽度，`Int64List` 为 `Set<Long>`/`List<Long>` 且原位保留 null 成员，`DateTime` 为 LocalDateTime 并按 yudao `TimestampLocalDateTimeDeserializer` 取毫秒时间戳、ISO-8601 或常见日期格式，`StringList` 为 `List<String>` 且 null 成员按系统异常拒绝），再由 `validation.py` 按字段声明顺序取首个违规（`NotNull`、`NotEmpty`、`NotBlank`、`Size`、`Length`、`Pattern`、`Email`、`InEnum` 带 Java 文案）；权限码在参数绑定之后由 `tenant_scope()` / `data_scope()` / `authorize()` 判定。`@RequestParam` 与 GET 查询对象在 `web/params.py`：`required_long`、`required_long_list`（`LongList` 记 null 成员位置）按 Spring 6.2 `NumberUtils.parseNumber`（去全部空白、`0x`/`#` 十六进制）与 MethodArgumentTypeMismatchException 文案；`QueryBinder` 先收集字段转换错误（按参数名排序取第一个）再按登记顺序校验，支持 `name`、`name[]`、`createTime[0]`/`[1]`、重复参数与逗号分隔的时间区间。`allowDots` 的点号写法到第一个用到的接口再实现。
- 未登录、无权限、业务异常和兜底异常由自有异常处理器转成 HTTP 200 加 `code` / `msg`，按根规范第 4 节。拒绝按发生的层次处理，不按成功响应的形式整类排除：认证、权限这一层先拒绝的，下载、导出和 SSE 也照样返回这套 JSON，例如 Java 里未登录的 `/infra/sse/connect` 初始请求被安全管线拦下，返回 HTTP 200 加 `code` 401。进入处理函数之后的分支按 Java 该处理函数的实际状态码和内容类型返回：Java `SseController#connect` 里用户上下文不完整是 HTTP 401、`clientId` 不合法是 HTTP 400、首帧发送或注册失败是 HTTP 503，都是空响应体（固定 Java `SseController#connect`）；下载读取失败、路由边界的错误同样照 Java 实际行为。`/infra/ws` 在 Java 的安全管线里放行，未登录由握手拦截器拒绝，各分支按 Java 握手的实际响应逐一对照，不从 SSE 的结果推导。
- 响应模型放在公共基类里：字段别名统一为 camelCase，不开 `exclude_none`（空值照常输出 `null`），空列表输出 `[]`；整数按根规范第 4 节的边界输出数字或字符串；时间输出毫秒时间戳并使用显式配置的时区。各 schema 不各写一套。
- 每条路由用 FastAPI 依赖登记 Java 的权限码，字符串与 `@PreAuthorize` 一致：菜单查不到就拒绝，`super_admin` 放行，免登录的接口显式标出。
- 接口文档用 FastAPI 自带的 OpenAPI，第一条纵切通过后导出对照，只比路径、方法、参数位置和鉴权。

## 5. Service 与错误

- Service 和 Repository 默认是具体的类或函数。`Protocol` 只用在 framework 反向调用业务（第 3 节）和确有多个实现的地方，例如文件存储、推送发送器、验证码存储。
- 业务错误抛 framework 定义的业务异常，带 Java 的错误码和文案，由异常处理器转成响应。service 不构造 HTTP 响应。
- 写操作先校验后落库，校验拆成 `validate_` 开头的函数。
- Java 没有的缓存不加。缓存名、键格式和失效时机照 Java。
- 阻塞调用（Pillow 出图、Excel、BCrypt、同步的存储客户端）放到线程池，不在事件循环里直接跑。

## 6. Repository、SQLAlchemy、租户与数据范围

- SQLAlchemy 只当查询构造用：读用 `select()` 拼条件，写用显式的 `insert()`、`update()` 并列出要写的列。不用 Alembic，不用 `with_loader_criteria` 或事件钩子隐式加条件。
- repository 函数通过参数接收 `AsyncSession`，在连接池和事务上都能运行，自己不开启也不提交事务。会话不放进 `contextvars`。
- 第一条纵切先实测三处：MySQL `bit(1)` 列读成布尔、零值更新、时间列与时区，已由 `tests/integration/test_db_basics.py` 在真库验证（`framework/db.py` 的 `Bit`、`LocalDateTime`，时区挂在方言上，默认 `Asia/Shanghai`，`YUDAO_TIME_ZONE` 可配）。SQLAlchemy 2 的 `Row` 自带 `t`、`count` 等属性，原生 SQL 按列别名取值会被遮住，按位置解包或用 `.mappings()`。PostgreSQL（asyncpg，同 Go 参照的做法）：所有插入经 `insert_returning_id`，先取序列的 nextval 写入 id（`<表名>_seq`；`@KeySequence` 不同名的登记在 `db.SEQUENCE_OVERRIDES`，9be291b 只有刷新令牌取 `system_oauth2_access_token_seq`，见第 13 节），对应 Java 在 PostgreSQL 上的 `IdType.INPUT` + `@KeySequence`（请求里带的 id 不生效；MySQL 照 `auto_id` 写正数 id）；`Bit` 在 PostgreSQL 是 bool，逻辑删除列用 `Deleted`（PostgreSQL 脚本里是 int2，读写都是 0/1）；`system_social_user`、`system_social_user_bind` 的主键是 numeric(20,0)，用 `NumericId` 读回 int；`FIND_IN_SET` 经 `db.find_in_set` 按方言生成（PostgreSQL 用 `POSITION`）；启动检查按 `current_schema()`。PostgreSQL 的超长字符串（超出部分全是空格时截掉）、NOT NULL 列写 null 报错，与 MySQL strict 一致；时间列保留微秒（MySQL datetime 到秒）。主键生成和逻辑删除（查询加 `deleted = 0`，删除写 `deleted = 1`）都经 `framework/db` 的统一入口，各 repository 不自己处理。
- `create_time`、`update_time`、`creator`、`updater` 由应用写入。
- 租户按根规范第 5 节和 Go 第 6 节：repository 函数必须有租户作用域参数，从 `framework/tenant` 的入口取已经加好条件的查询。不用 `contextvars` 加全局条件，它在后台任务里没有请求上下文，漏了看不出来。`contextvars` 只用来带请求编号和日志字段。
- 每个业务模块一份忽略租户的表清单，对应 Java 的 `@TenantIgnore` 实体，逐项写依据。临时忽略租户显式构造并写明原因。
- 数据范围只在 `system_users`、`system_dept` 两个 repository 里显式拼条件，规则同 Go 第 6 节，不用切面改写查询。缺少登录用户上下文时拒绝请求，关闭数据范围用显式参数并写明原因。实现：`framework/datapermission.py` 的 `DataScope`（`users()`、`dept()` 生成条件，`DataScope.ignore(原因)` 显式关闭），`web/security.data_scope(request)` 按请求取一次（未登录、非管理员、跨租户访问时不生效），后端 `PermissionService.get_dept_data_permission` 对照 PermissionServiceImpl#getDeptDataPermission。
- 业务 SQL 留在所属功能的 repository 里。`framework/db` 只放与业务表无关的方言辅助。

## 7. 事务与提交后的副作用

- 语义同 Go 第 7 节：最外层 service 开启事务，把 `AsyncSession` 作为参数传给内层 service 和 repository，任一步失败整体回滚。Java 方法指定了隔离级别时沿用。
- 不用 SQLAlchemy 的 `after_commit` 事件派发副作用。提交之后还要再等别的步骤时（`Database.locked_transaction` 的 MySQL 释放命名锁、归还连接），用 `framework.db.after_commit` 在会话上登记回调，事务确认提交后、让出事件循环之前由 `locked_transaction` 同步调用，回调里只 `PostCommitTasks.start` 启动任务；之后调用方 `wait` 等它，被取消时 `detach`（任务照常执行完，失败只记日志）。目前用在短信验证码签发（第 13 节）。
- 漏写 `await` 的协程不会执行，靠 lint 和类型检查拦住。
- 客户端断开时 ASGI 服务器可能取消处理协程。取消发生在提交之前时事务回滚，按整体回滚处理；已经提交的不受影响。提交之后的清缓存和派发用 `asyncio.shield` 一类的手段保护，不随请求取消。Java 在客户端断开时的行为没有实测，不据此声称与 Java 一致。
- 确认提交成功后，最外层 service 直接清理相关缓存，再派发成功的操作日志和本次写入产生的推送。回滚或提交结果不确定时不派发。不建提交后队列和 outbox。
- 权限撤销和令牌失效以数据库为准，查询失败时拒绝授权。日志和在线推送尽力交付，进程崩溃时可能丢失。

## 8. 认证、缓存与验证码

- 令牌用 `uuid.uuid4().hex`，正好是 32 位小写十六进制。表、Redis 键和租户语义按 Rust 第 9 节：按令牌值识别是全局的，刷新、登出只在令牌所属租户内进行，签发与撤销按同一顺序加行锁。不用 JWT，RuoYi-FastAPI 的不透明令牌写法可以参考。
- 密码用 bcrypt 包，强度与 Java 一致。验收项是双向互认：能校验 Java 写入的 `$2a$` 哈希，Java 也能校验 Python 写入的哈希，目前没有实测（E2E 用 htpasswd 生成、集成测试用 bcrypt 包生成后改写成 `$2a$` 前缀，均能登录）。mock 登录只在开发配置里开启。
- 第一条纵切的实现：`system/oauth2/token_service.py`，鉴权每次查库，Redis `oauth2_access_token:{token}` 按 Java 的 JSON 字段顺序在提交后写入、撤销后删除，写入失败只记日志。提交后的任务经 `framework/tasks.py` 的 `PostCommitTasks` 执行：保留强引用、不随请求取消，停机时先有界等待（10 秒，超时取消）再关 Redis 和数据库（`app.state.shutdown`）。登录时更新最后登录信息（排他锁锁住用户行）、签发（FOR SHARE 复核启用、插入刷新与访问令牌）、写成功日志在同一事务里，全部查询用这个事务的会话，连接池只有一条连接也不会自锁；刷新再 FOR UPDATE 锁刷新令牌行；登出删除同一刷新令牌下的全部访问令牌与刷新令牌。
- 令牌的请求参数按 Servlet `getParameter`：请求头 `Authorization` 为空时取查询串或表单里第一个名为 `token` 的值，不认 `token[]`。
- Redis 键名、TTL 和租户后缀照 Java。一次性消费用 `GETDEL`。
- 验证码按家族做法：
  - 支持 `blockPuzzle`、`clickWord`、`pictureWord` 三种模式，默认 `blockPuzzle`，一次部署配置一种。键格式与 Java 一致。
  - 服务端逻辑在 `framework/captcha` 自实现：挑战生成、距离或坐标判定、过期、一二级票据的原子消费和登录时的二次校验。AJ-Captcha 官方仓没有 Python 实现；Java 基线与 AJ-Captcha 示例（含官方 Go 示例）只用来对照接口、图片格式和前端行为，`pictureWord` 按 Java 的 `PictureWordCaptchaServiceImpl`。
  - 第三方依赖只用于通用的图像合成和字体渲染，用 Pillow。字体随包内嵌并附许可。
  - 验收覆盖三种模式的获取、校验、登录二次校验，以及失败、过期和重复提交，连接真实 Redis，并与 Vue3 的三种组件联调。
  - 已实现于 `framework/captcha/`（`engine.py`、`draw.py`、`codec.py`，图片与字体在 `assets/`，与 Go 同源并附许可），配置 `YUDAO_CAPTCHA_ENABLE`（默认开启）、`YUDAO_CAPTCHA_TYPE`（默认 `blockPuzzle`）、`YUDAO_CAPTCHA_WATER_MARK`。三种模式的获取、校验、登录二次校验、失败与重放、并发只过一次已在真实 Redis 上通过 HTTP E2E；Vue3 组件联调未做。AJ 的 `pointJson` 按它手写的 `,`、`:` 切分解析，前端发的是紧凑 JSON，带空格的 JSON 不保证能解析（与 Java 相同）；坐标数字按 Java `Double.valueOf` 只认 ASCII 数字。二次校验只把空串当作未填写（AJ `StringUtils.isEmpty`），空白票据按缓存不存在返回「验证码已失效」。HAN_ZI 字表与算法来源见 `framework/captcha/NOTICE.txt`（AJ-Captcha，Apache-2.0，许可全文同目录）。

## 9. 调度、推送、文件与日志

- **调度**：任务生命周期、本地模式、执行约束（含手动触发）与集群模式按 Go 第 9 节「调度」「两种模式共用的执行约束」「集群模式」三条。Python 用 croniter 计算下一次触发时间，调度循环自己写。处理器里的阻塞调用放线程池，不卡住事件循环上的时钟和续租。croniter 没有列出 Quartz 的 `?`，星期编号也与 Quartz 不同，转换放在 `framework/job` 一处，用 Java 生成的样本实测。APScheduler 是备选，需要一层表达式转换。默认本地模式只在单 worker 里调度。
  - 对照结果（2026-12-09，未通过，定时任务暂停实现）：croniter 7.0.0 加上述转换层（`?` 换 `*`、星期 1–7 换成 0–6、日与星期恰好一个为 `?`），对 Go 参照的 Quartz 2.5.2 实跑样本 `go/internal/framework/job/testdata/quartz_probe.tsv.gz`（9740 条，每条取 5 次触发）只有 7632 条一致：Quartz 接受而 croniter 拒绝 1088 条（`L-n`、`nL`、`LW`、跨越边界的范围如 `9-4`、超出范围的年份等），Quartz 拒绝而 croniter 接受 597 条，触发时间不同 423 条（范围与步长的语义、`W`）。转换层要补齐这些就等于重写 Quartz 的解析，按第 12 节换用哪种方案要问用户，见第 12 节待定。脚本与输出在 `output/family-six-system-infra.PUzvG2/python/r7/croniter_probe.py`、`croniter-probe.out`。
- **推送**：按 Java 分成 `framework/websocket` 与 `framework/sse` 两个包（各自的会话、发送器），只有进程内发送（`sender-type=local`），依赖里不放 MQ 的 SDK。公告推送按 Java 的 `transport` 参数选择，两套连接分别验收。规则同 Go 参照第 9 节「推送」，下面只写 Python 的落点：
  - WebSocket 的帧读写用 Uvicorn 的 wsproto 协议实现，`pyproject.toml` 加了 `wsproto`（Uvicorn 自带的另一种实现要 `websockets` 包，同样是额外的库；Starlette 只定义 ASGI 接口，不含协议实现）。Uvicorn 默认把带 `Upgrade: websocket` 的请求一律交给 WebSocket 协议、由 wsproto 按自己的规则拒绝，所以 `main.py` 用 `framework.websocket.handler.HandshakeH11Protocol`（h11 协议的子类）：只有通过 Spring 握手前置校验（方法、Upgrade、Connection、Key、版本）的请求才升级，其余照常作为 HTTP 请求到 `/infra/ws` 的 HTTP 路由，按 Spring 的状态码与文案回应。未登录的升级请求在 ASGI 里以 `websocket.http.response` 回 200、空响应体。`ws_max_size` 64 KiB，协商 permessage-deflate。
  - 会话（`websocket/session.py`）的写入用一把锁串行，单次发送限时 5 秒，超时或失败标记关闭；关闭帧只发一次，发出后最多等 5 秒对端的关闭帧。`/infra/ws` 不经过租户守卫与 API 日志（中间件只处理 HTTP），令牌从 `Authorization` 头或第一个 `token` 参数取得后调 `SecurityBackend.check_access_token`，失败按匿名。演示监听在 `infra/websocket/demo.py`。
  - SSE（`framework/sse`）：`/infra/sse/connect`、`/infra/sse/close` 登记在 FastAPI 应用上（不在 `/admin-api` 下），依赖 `web.security.NonApiGuard`（未登录 401 的统一结果，不过租户守卫，切换租户照常）。流式响应是自写的 ASGI `Response`：写出前持连接的发送锁，写出限时 `YUDAO_SSE_SEND_TIMEOUT`；心跳是 `asyncio` 后台任务，在应用 lifespan 里启动。`YUDAO_SSE_*` 的时长写成 Go 时长（`25s`、`500ms`）或毫秒整数，同 Go 参照。
  - 停机：`main._Server` 重写 Uvicorn 的 `shutdown`，先调 `close_long_connections`（SSE 发 `close` SHUTDOWN 并结束响应，WebSocket 全部会话发 1001），再按 Uvicorn 的顺序等待在途请求；否则长连接会一直占住优雅停机的等待。
  - 公告推送在 `system/notice/router.py`，直接用 framework 的两个发送器；SSE 关闭时 `main.py` 传入 None，经 SSE 推送不发送、仍返回 true。
- **文件**：`FileClient` 接口，`storage` 取值和带 `@class` 的配置 JSON 照 Java。P0 先做 DB 和 LOCAL，上传设大小上限。外置存储的一致性照 Rust 第 7 节：先写对象再登记，登记失败补偿删除，删除幂等。已实现（规则同 Go 参照 `internal/infra/file`，差异见第 13 节）：
  - `framework/web/multipart.py`、`disposition.py`：按 Tomcat 10.1.55 解析 `multipart/form-data`（上限取 Java 实际配置：整包 32 MiB、每个部件 16 MiB、部件数 50、部件头 512 字节、文本字段合计 2 MiB），文件部件写临时文件、请求结束删除；Spring `ContentDisposition` 取原始文件名；解析失败在过滤器之后、查找处理器之前报错（超限 400「上传文件过大，请调整后重试」，格式错误按系统异常）。
  - `infra/file/filetype/`：标准库移植 tika-core 3.3.1 的 `MimeTypes` 检测路径并内嵌同一份 `tika-mimetypes.xml`（Apache-2.0，见 `NOTICE`），用例表与 Go 参照共用（Java 探针生成）。
  - `infra/file/`：`client_config.py`（五种存储配置的字段、校验文案与 hutool `toBean` 转换，`@class` 先按全名、再按简名）、`client.py`（`DbClient`：`infra_file_content`，读取取同配置同路径 `id` 最大的一行；`LocalClient`：`basePath` 之下逐级 `openat` 加 `O_NOFOLLOW`，上传先写同目录 `.upload.{随机}.tmp` 再改名替换，阻塞调用放线程池）、`config_service.py`（每次查库建客户端，不缓存；设为主配置、单删、批删在 READ COMMITTED 事务里按编号锁全部未删除配置行）、`service.py`（类型白名单与补扩展名、按 SHA-256 命名空文件名、`{目录/}yyyyMMdd/文件名`，DB 上传内容与记录同一事务，批删先校验全部再删）、`url.py`（`HttpUtils` 路径编解码；`removeUrlQuery` 按 Go `url.Parse` 的语义，见第 13 节）、`attachment.py`（`writeAttachment` 的响应头，流式输出）、`router.py`（配置 8 个、文件 7 个管理端接口与下载）。测试上传的 `assets/erweima.jpg` 取自 Java 资源（MIT，`LICENSE-erweima.txt`）。
  - 下载 `/admin-api/infra/file/{configId}/get/**` 免登录、忽略租户：Starlette 的 `{path:path}` 对应 Spring 结尾的 `**`，另登记不带结尾段的 `/get`；路径放行按 Infra `SecurityConfiguration` 的 `/admin-api/infra/file/*/get/**` 不限方法（`PATH_PERMIT_ALL_TENANT_IGNORE`，`RouteGroup.is_permit_all_path`）。路径取原始请求 URI 里第一个 `/get/` 之后的部分（去掉查询串），按 `HttpUtils#decodeUrlPath` 解码（`+` 保持字面）；文件不存在 HTTP 404、空响应体；不设 `Content-Length`，不支持 Range；HEAD 只读头部识别类型后返回响应头。
- **Excel 与外置存储客户端**：候选是 openpyxl、boto3 或 minio、标准库 ftplib、paramiko 或 asyncssh，都没有选。是否进 P1、何时做，在 P1 开工前按 Rust 当时已验收的范围决定（用户已确认的做法），不是 P0、P1 的开工前提。同步库放线程池。导入时任何一张工作表损坏都整体失败，解压有大小上限。
- **操作日志与 API 日志**：操作日志由 service 用普通函数生成，最外层在提交成功后入队，不用装饰器（装饰器不知道外层事务是否已提交）。已实现：`framework/operatelog.py`（`OperateRecord`、`OperateRequest`、mzt-biz-log 默认模板的 `Diff`、提交后 `dispatch`，匿名或没有租户时不写，写入失败只记日志；`main.py` 装配时用 `PostCommitLogWriter` 交给 `PostCommitTasks`，请求取消不影响写入、停机排空），`web/security.operate_request(request)` 取操作人与请求信息，`system/logger/operate_log.py` 写入 `system_operate_log` 并提供 `/system/operate-log/get`、`/page`；角色的创建、更新、删除三处与用户的创建、更新、删除、重置密码四处已接入，创建租户时在新租户下写角色与用户的创建日志。API 访问日志用中间件，不改写原请求体，敏感字段按 Java `ApiAccessLogFilter#SANITIZE_KEYS` 递归脱敏，应用日志只记路径，不带查询串。已实现（规则同 Go 参照 `framework/apilog`）：
  - `framework/apilog/`：`json_sanitize.py`（按 Jackson 2.21.4 默认配置读树、删键、紧凑输出，浮点按 Java `Double.toString`）、`params.py`（Servlet 参数表按 Java HashMap 遍历序、访问与错误日志两种 `request_params` 格式、`StrUtils#maxLength` 按 UTF-16 码元截断）、`routes.py` 与生成的 `route_table.py`（333 条 Java 路由的 `@Tag`、`@Operation`、`@ApiAccessLog`，由 `tools/gen_apilog_routes.py` 从固定 Java 源码生成，与 Go 的 `routes_gen.go` 逐条核对一致；有意多删的键同 Go）、`exception.py`（Python 异常的列，见第 13 节）、`dispatcher.py`（入队前按服务层截断与 MySQL strict 列宽规则换成有界值，8 个写入任务、有界队列 10000，满了丢弃并告警，停机时有界等待）。
  - `framework/web/apilog_middleware.py`：CORS 之后、系统异常兜底之前，缓存 JSON 请求体与表单参数后原样重放给路由（`Params.of` 复用同一份参数表），`/admin-api`、`/app-api` 请求结束后写访问日志；`framework/web/apilog.py` 记请求属性：路由守卫过了 TenantSecurityWebFilter 那一步才算进入 MVC（之前的 401、租户错误按过滤器直接写出，结果码记 0 与空串、没有处理器信息），统一响应 `success`/`error` 在写出时记 CommonResult 的结果码；405 时 FastAPI 也放了路由，按没有处理器处理。系统异常由 `SystemExceptionMiddleware` 写错误日志（租户取当时的租户，切换租户后是访问的租户；访问日志记用户自己的租户）。`YUDAO_ACCESS_LOG_ENABLE` 默认开启，错误日志没有开关。
  - `infra/logger/`：`ApiLogService` 实现写入（访问日志不写 creator、updater；错误日志写发生异常时的登录用户，处理状态未处理），`/infra/api-access-log/get`、`/page`，`/infra/api-error-log/get`、`/page`、`/update-status`（1_001_002_000、1_001_002_001，状态值不校验，先查再按编号更新、不加锁，同 Java）。两张表按租户读写。
- **地区与 IP**：数据文件用 Java 同版本的 `area.csv` 和 IPv4 v2 `ip2region.xdb`（原样取自 Java 基线 resources，见 `app/framework/ip/NOTICE`）。读取方式已定：按 ip2region 2.7.0 `Searcher` 的 `checkIP`、`search` 自己实现（`framework/ip`，只用标准库，整份文件读进内存，同 Java `newWithBuffer`），不引入 binding；依据是 Java 9be291b8 对 196 条输入的实跑结果逐条一致（`tests/framework/test_ip.py`，样本复制自 Go 参照）。`Integer#parseInt` 复用 `web.body.parse_decimal_int`，BMP 内的数字与 JDK 17 的 `Character#digit` 一致（37 段、370 个，同一测试核对）。地区树启动后第一次使用时加载、常驻内存；管理端 `/system/area/tree`、`/system/area/get-by-ip` 在 `system/ip/router.py`，只要求登录。用户 App 的地区树不登记（同 Go 参照）。部门子树每次查库。
- **数据源配置**（`infra/db`）：规则同 Go 参照 `internal/infra/db`。密码按 `EncryptTypeHandler`（hutool AES/ECB/PKCS5，`framework/db_encryptor.py`）加密写入、读取时解密，期望值与 Go 共用 hutool 实跑样本；密钥 `YUDAO_ENCRYPTOR_PASSWORD`，默认同 Java 的 `mybatis-plus.encryptor.password`，长度不是 16、24、32 字节时启动报配置错误。连接校验（`infra/db/jdbc.py`）只认 `jdbc:mysql://`（asyncmy）与 `jdbc:postgresql://`（asyncpg，第 2 节选定的 PostgreSQL 驱动，为此加入依赖），多个主机依次尝试、总时限 5 秒。编号 0 是主库，取 `YUDAO_DATABASE_URL` 转写成 JDBC 地址。创建、修改先连接校验再写库，连接校验不在事务里。
- **OAuth2 管理**（`system/oauth2`）：规则同 Go 参照 `internal/system/oauth2/client` 与 `internal/system/auth/oauth2_token.go`。客户端的六个 `List<String>` 列按 JacksonTypeHandler 写成 JSON 数组（null 成员写 null，请求体用 `NullableStringList` 保留 null 成员），读取复用站内信模板 params 列的规则（`notify.params.decode_params`）；`redirectUris` 的成员约束用 `validation.Each`；`additionalInformation` 按 hutool `isTypeJSON`（`text.is_type_json`）。更新只写非 null 字段。`client_id` 查重走 selectOne，多行按系统异常。令牌分页只列请求租户内未过期的；删除与批量删除经 `AdminAuthService.logout(..., LOGIN_LOG_TYPE_LOGOUT_DELETE)` 逐个登出，登录日志 202，`accessTokens` 按 `Params.required_string_list` 拆分。
- **社交登录**（`system/social`，平台请求在 `social/provider.py`）：规则同 Go 参照 `internal/system/social`（Go 第 9 节「社交登录」各条同样适用，与 Rust 一致）。`provider.py` 是 JustAuth 1.16 的移植：授权地址（Gitee、钉钉新版、企业微信、公众号、开放平台、QQ、微博）、钉钉新版、企业微信、公众号、小程序的换码与取用户，`prepare` 对应 Java `buildAuthRequest` 的平台部分（平台未开启、凭据不全、支付宝不支持、JustAuth 构造检查）。出站请求用 httpx：每次新建 `AsyncClient`（`trust_env=False`、`follow_redirects=False`，连接 10 秒、总计 30 秒），传输层包一层 `_DropLocationTransport` 去掉响应的 `Location`（httpx 不跟随时也会解析它，解析失败的错误带原文），3xx 按普通响应处理；响应体流式读取，超过 8 MiB 报「社交平台响应过大」；不看状态码（同 JustAuth）；运行日志只记固定分类、状态码与长度。JSON 用自带的 `loads`、`dumps`（数字保留原文，键按字典序，同 Go 的 `json.Number` 与 map）。state 存 Redis `social_auth_state:{state}`，Lua 比较并删除；接续记录 `social_auth_continuation:…` 用 `SET … EX 600` 与 `GETDEL`。`SocialService` 的查重（社交客户端按平台 + 用户类型、社交用户按 type + openid、绑定按用户类型 + 社交用户）都走 selectOne，多行按系统异常（Go 参照取第一行，见第 13 节）。`YUDAO_SOCIAL_API_BASE_OVERRIDE`（只供测试，默认空）把平台请求改发到 `http://127.0.0.1:端口`（不接受其它主机，Host 头保留平台域名），设置时启动打一条 WARN。
- **短信**（`system/sms`）：规则同 Go 参照 `internal/system/sms`（Go 第 9 节「短信」各条同样适用）。四张表忽略租户（验证码另按签发租户绑定），渠道与模板每次查库、每次新建客户端；接口含 `list-all-simple` 与 `simple-list` 两个精简列表（只要求登录）。模板保存依次校验渠道存在且开启、编码唯一（selectOne）、渠道侧模板（客户端异常报 1_002_012_002，原因为「Java 类名: 消息」或固定文案）。发送照 `SmsSendServiceImpl`：模板 → 渠道 → 手机号 → 参数，模板与渠道都开启写 INIT 日志后在后台任务发送，否则写 IGNORE；日志的渠道编码取实际渠道；认证验证码的日志正文与参数写 `******`，管理端读出认证场景模板的旧日志时同样遮蔽。后台建不出客户端时只记日志、日志停在 INIT；渠道请求出错或超过 2 分钟记 FAILURE + `EXCEPTION` + 根因文案；写结果不随停机取消；停机时（邮件之后、API 日志之前）最多等 10 秒，到时取消。回调 `/system/sms/callback/{aliyun,tencent,huawei,qiniu}` 免登录、忽略租户：华为云、七牛云空请求体 400，阿里云、腾讯云空串交给解析（系统异常）；表单 POST 时 `@RequestBody` 读到按参数表重拼的请求体（`request.form_post_body`，`java_url_encode`），阿里云、腾讯云读到空串；请求体上限 2 MiB；结果按日志编号或流水号（selectOne）更新，都限定回调的渠道编码；回执时间是渠道报文的墙上时间，按服务时区写入。验证码（`code.py`）照 `SmsCodeServiceImpl` 与 `SmsCodeRedisDAO`：发送间隔按手机号 + 场景、当日条数按手机号，IP 当日与当前小时额度用 Java 原样的 Lua 脚本占用（小时额度不足归还当日额度），同一手机号的签发用数据库命名锁串行（命名空间 `sms_code_send`、键为手机号；MySQL 锁名带库名，PostgreSQL 咨询锁沿用 `sms_code_send_lock:{mobile}`；锁与查询、插入同一事务，没有租期，第 13 节），校验只认该手机号与场景最新的一条，租户不一致报不存在（先于过期、已使用与错误次数），错误次数 `sms_code_validate_count:{id}` 达到 5 次报 1_002_014_006，认领用「未使用」且手机号、场景、租户一致的条件更新。验证码范围 `YUDAO_SMS_CODE_BEGIN`、`YUDAO_SMS_CODE_END`（默认 100000、999999，同 Go 的校验），其余参数固定为 Java 默认值。认证：`send-sms-code`（找回密码场景开启验证码时先校验图形验证码，再查手机号对应的用户，selectOne）、`sms-login`（验证码单独提交，登录日志类型 103、账号为手机号）、`reset-password`（查用户、使用验证码、改密码在一个事务里，数据权限忽略，提交后带有效令牌时写「重置用户密码」操作日志）。
- **邮件**（`system/mail`）：规则同 Go 参照 `internal/system/mail`（Go 第 9 节「邮件」各条同样适用）。三张表忽略租户，账号与模板每次查库；接口含 `list-all-simple` 与 `simple-list` 两个精简列表（只要求登录）。发送照 `MailSendServiceImpl`：模板（selectOne，多行按系统异常）→ 账号 → 参数 → 收件人，当前管理员的邮箱（按请求租户读取、不套数据权限）排在最前，非法地址按 Hutool `Validator.isEmail`（`format.py`，5039 条 Hutool 5.8.48 实跑样本）丢弃，收件、抄送、密送各自去重，没有收件人报 1_002_025_001，都在写日志之前；模板开启写 INIT 日志后在后台任务发送，关闭只写 IGNORE；后台读不到账号时只记日志、日志停在 INIT。标题替换参数后按 Java 的替换链反转义实体，日志的 `template_title` 是模板原标题；正文替换参数后经 `jsoup.format_html`（Jsoup 1.24.1 的分词、建树与输出，`<pre>` 改 `<div>`，完整文档输出整页，遍历与输出不递归）。SMTP 在 `smtp.py`：隐式 TLS、按需 STARTTLS、服务端声明 `AUTH` 时认证（LOGIN 优先、其次 PLAIN，只声明 `AUTH=LOGIN` 时认证失败，PLAIN 收到额外的 334 时终止），EHLO 失败改发 HELO；用户名、主机按 Hutool `StrUtil.isBlank` 为空白时回退；RCPT 依次为收件、抄送、密送，密送不进邮件头；From、To、Cc、Subject 按 Java 实跑的宽度 76 折行（`header.py`）；每步按账号 `timeout`（毫秒，0 时 60 秒）限时，整次不超过 10 分钟，QUIT 最多等 5 秒；TLS 用 `ssl.create_default_context`（系统信任库，`SSL_CERT_FILE` 可指定，校验主机名，最低 TLS 1.2）。结果写回 SUCCESS 与 `<32 位十六进制@本机名>`，或 FAILURE 与「SMTP 阶段 + 归一化原因（+ 应答码）」；写结果不随停机取消。后台任务保留强引用，异常只记日志；停机时（提交后副作用之后、API 日志之前）最多等 10 秒，到时取消仍在发送的（关闭连接，日志保持 INIT），再等 1 秒收尾。孤立代理项在邮件头与正文里按 `String#getBytes(UTF_8)` 写成 `?`。
- **注册与扫码登录**（`system/auth`）：规则同 Go 参照 `internal/system/auth/register.go`、`qrcode.go` 与 `internal/system/user/register.go`。注册照 `AdminAuthServiceImpl#register`：开启验证码时先做图形验证码（空报「验证码不能为空」，不通过报 1_002_000_008，不写登录日志）→ `UserAdminService.register_user`（参数 `system.user.register-enabled` 的值不是 `"true"` 报 1_002_003_011，参数经 `main.py` 装配的取值函数读 infra 参数配置，system 不导入 infra；租户账号额度的计数受数据权限约束，匿名不限范围；账号唯一；插入开启状态的用户，匿名时 creator 取列默认值）→ 登录日志类型 100、账号为请求的账号并签发令牌。Java 的 registerUser 不在事务里，这里额度、唯一与插入在同一事务。扫码登录照 `AdminAuthQrcodeServiceImpl` 与 `AdminAuthQrcodeRedisDAO`（`auth/qrcode.py`）：编号与领取凭证各是一个 32 位小写十六进制 UUID，Redis Hash `auth_qrcode:{id}:{tenantId}`（忽略租户时不带后缀）只存凭证的 SHA-256 摘要，180 秒，三段 Lua 与 Java 逐字相同；确认要求登录（未登录 401 先于参数校验），同一用户重复确认成功、其他用户报 1_002_000_010，过期或已领取报 1_002_000_009；领取时校验凭证，已确认则原子删除、只能领取一次，用户不存在报 1_002_003_003，状态停用照登录报 1_002_000_001，否则登录日志类型 105、账号为用户名。`create-qrcode`、`qrcode-login` 的访问日志不记请求参数。
- **代码生成**（P2）：用 Jinja2。Rust 现在用内置的 Velocity 解释器渲染 Java 原模板（见 Rust 规范），家族默认不跨语言共享文件，要共用模板需另行确认。先迁一套前端模板和 Python 后端模板，生成物通过检查后再开放。表定义管理已实现（`infra/codegen`，规则同 Go 参照 `internal/infra/codegen`）：表结构读取在 `meta.py`（MySQL `information_schema`、PostgreSQL `pg_catalog`，JDBC 类型与 Java 类型照 MyBatis-Plus Generator 3.5.x 与 pgjdbc 42.7.14，表名按 `String#compareTo` 的 UTF-16 码元排序，排除工作流、Quartz、Oracle 系统表与含 `$` 的表），编号 0 用本服务连接池的连接读取（不开写事务），其它数据源经 `infra/db/jdbc.open_connection` 每次新建连接（总时限 5 秒；配置不存在、不是 MySQL 或 PostgreSQL、连不上都按系统异常，同 Java 与 Go）；`builder.py` 照 `CodegenBuilder` 填表与字段的默认值；导入先在事务外读完全部表结构，再在一个事务里写入；同步按字段名比对，已有字段的属性有变化时整行重建（同 Java），写事务里先锁住并核对父表定义行，删除、批量删除、修改同一加锁顺序（第 13 节）；修改的请求体 `table`、`columns` 用 `body.iter_object`、`decode_nested_object`、`array_elements` 按文档顺序逐次绑定，类型错误带完整路径（如 `columns[1].ordinalPosition`）。预览与下载（`engine.py`、`engine_python.py`、`templates/`）：Jinja2 3.1（为此加入依赖）的语句用 `<% %>`、表达式用 `<%= %>`、注释用 `<%# #%>`，只含语句或注释的行整行去掉（模拟 Velocity 2 的 space gobbling，同 Go 参照 `gobbleDirectiveLines`），`StrictUndefined`、不转义、保留末尾换行；`sql/sql.sql` 与 Vue3 的 `index.vue`、`XxxForm.vue`、`api/.../index.ts` 由 Go 参照的模板改写，经 `prettyCode` 后与 Java 逐字节一致。后端生成 7 个 Python 文件（`python/app/<模块>/<业务>/` 下 `__init__`、`models`、`error_code`、`schemas`、`repository`、`service`、`router`），按本仓库的分层与写法（`ReqModel`/`RespModel`、`TenantScope`、逻辑删除补审计列、selectById 取第一行、NOT_NULL 写入、`QueryBinder` 分页），类型取舍见第 13 节（BigDecimal 等按数字原文读入、写库前转 Decimal、响应保留数字原文，LocalDate、LocalTime 响应为数组，多选字段存 JSON 数组文本，非时间字段的 BETWEEN 按等于；主键取表定义的主键列，BaseDO 与租户列只在表里有时生成），导入语句按 ruff isort 排好、长度随表名变化的结构写成展开形式，生成时 `compile` 检查语法；`GenerationCodes` 的校验顺序同 Go（表、字段、主表的子表与关联字段、数据源、主子表命名，最后才是 501）；下载为 DEFLATE、不写目录项的 `codegen.zip`。

## 10. 测试

- 单测放在 `python/tests/`，按被测包组织。校验、数据范围计算、序列化、验证码判定这些纯逻辑不连数据库。
- 真库集成测试连接专用的 MySQL 和 Redis。在 `pyproject.toml` 里注册 `integration` 和 `postgresql` 两个标记并开启 `--strict-markers`；单测命令用 `-m "not integration"` 显式排除，真库集成用 `-m integration` 单独运行，只读取显式提供的专用库连接配置，缺少时报错退出，不回退到其它库。只跑单测时不报告集成测试通过。数据库不用内存替身，不指向开发库或生产库。
- 覆盖要求同 Go 第 10 节：带租户的表至少一个两租户用例；数据范围覆盖五种取值；路由测试断言 HTTP 状态、`code` 和 `msg`，至少包含一个单字段校验失败和一个无权限；事务测试覆盖提交后才派发、回滚时没有成功日志和推送，另测请求取消时的回滚路径。
- PostgreSQL 用例用单独的标记运行，汇报写明是否实跑。没有实跑记录不声明支持。当前 PostgreSQL 的实跑是 `run.sh --db postgresql` 的 HTTP E2E（第 11 节）与 `run.sh --suite integration --db postgresql`（只跑同时标了 `postgresql` 的集成用例；115d495 时只有 `test_sms_code_lock.py`、`test_post_commit_logs.py` 等少数文件标了，MySQL 已选的 58 个用例在 PostgreSQL 上未选。逐个核对后这 58 个都是两种库通用的：失败只来自用例里按 MySQL 写的 SQL 与断言（`b'1'` 字面量、`CAST(… AS SIGNED)`、`DATE_FORMAT`、`information_schema` 的 `DATABASE()` 与反引号、读出 `bit(1)` 的 `b"\x01"`、时间参数传字符串、`INSERT … SELECT` 不补主键），已改成两种库通用的写法（布尔列写 `TRUE`/`FALSE`，`deleted` 写 1/0、读 `deleted + 0`，布尔列读 `列 = TRUE`，时间参数传 datetime，PostgreSQL 的 `INSERT … SELECT` 取 `<表名>_seq`）；保留的方言差异写成分支断言：显式 id 的新建（MySQL `IdType.AUTO` 照写、重复按系统异常，PostgreSQL `@KeySequence` 取序列、请求里的 id 不生效）与按条件逻辑删除后的 `update_time`（MySQL 列定义 `ON UPDATE CURRENT_TIMESTAMP` 刷新，PostgreSQL 根 SQL 没有触发器、保持原值，Java 相同）。现在每个集成文件都标了 `postgresql`，方言专属的只剩按库跳过的 4 个：`test_sms_code_lock.py` 的 MySQL 命名锁两个、PostgreSQL 咨询锁一个，`test_infra_codegen_consistency.py` 的 PostgreSQL 主键 INCLUDE 一个。夹具 `Env.insert` 在 PostgreSQL 上先取序列补主键，时间列传 datetime）；方言辅助的单测在 `tests/framework/test_db_dialect.py`。
- E2E 按根规范第 6 节：共用的 HTTP 黑盒用例、断言和夹具在仓库根 `e2e/`（目前只有 `e2e/rust/`，共用部分尚未抽出），`e2e/python/` 只放启动、就绪检查和 Python 专属的用例或夹具，有需要时才建。每轮独立起库。服务要能监听 `127.0.0.1` 的随机端口，并在日志里输出实际地址。
- 汇报按四层分开写：单测、真库集成、HTTP E2E、Vue3 浏览器，每层写明实际连接的数据库和配置。
- 当前落点：单测在 `tests/framework`（含 `test_params.py`、`test_datapermission.py`）、`tests/system`、`tests/test_config.py`（不连库，路由守卫用内存 `SecurityBackend`）；真库集成在 `tests/integration/`（`@pytest.mark.integration`，夹具只读 `YUDAO_TEST_DATABASE_URL`、`YUDAO_TEST_REDIS_URL`，可选 `YUDAO_TEST_CAPTCHA_ENABLE`、`YUDAO_TEST_DATABASE_MAX_OPEN_CONNS`，缺少时以退出码 2 结束；进程内 ASGI 调用，覆盖第 6 节三处、两租户、刷新过期与用户停用、票据并发、提交后 Redis 失败、签发中途取消回滚；`test_system_admin.py` 覆盖部门、岗位、字典、参数配置的 CRUD、权限码、五种部门数据范围、两租户与参数位置；`test_system_permission.py` 覆盖角色、菜单、授权、角色操作日志、租户套餐过滤与 JSON 集合的 null 成员；`test_system_user.py` 覆盖用户 CRUD、用户岗位与 `post_ids` 顺序、用户操作日志、禁用删除吊销令牌（库与 Redis）、账号额度、分页筛选与数据范围、个人中心、两租户；`test_system_tenant.py` 覆盖套餐 CRUD 与校验、创建租户整体回滚与管理员开通、换套餐与改套餐的角色菜单传播、系统租户保护、权限码顺序；`test_select_one_rows.py` 覆盖各处查重遇到多行时按系统异常且不写库；`test_post_commit_logs.py` 覆盖提交后取消请求时操作日志恰好写一次与停机排空（MySQL 与 PostgreSQL 都运行）；`test_role_legacy_dept_ids.py` 覆盖 Java 写入的含 null 自定义数据范围旧行；`test_infra_apilog.py` 覆盖访问与错误日志落库的列、请求体脱敏与有意多删的键、MySQL strict 下超宽列的丢失与截空白、`request_params` 截断、管理端查询与处理状态、两租户隔离、权限码与参数先于权限；`test_infra_file.py` 覆盖 DB 与 LOCAL 测试上传后的匿名下载与 HEAD、匿名 POST 405、逻辑删除写入的审计列、批删同时清两种存储、下载接口访问日志的处理器元数据；`test_system_notify.py` 覆盖公告 CRUD、列默认值与 NOT NULL、两租户隔离、删除补审计列，站内信模板忽略租户、参数名写库、同编码多行按系统异常，发送的写库 JSON 与响应原文，我的站内信未读与标记已读只改自己的，参数校验先于权限；`test_infra_redis.py` 覆盖 Redis 监控的键与遍历顺序、命令统计、权限码与未登录）。Redis 监控的单测：`tests/framework/test_javaprops.py` 用 Go 参照 JDK 17.0.17 实跑的 28 个输入（`tests/framework/fixtures/javaprops`，原样复制自 `go/internal/framework/javaprops/testdata`：Redis 7.4、6.0 的 INFO 原文、语法边界、桶冲突与树化）逐条比对键值与遍历顺序；`tests/infra/test_redis_monitor.py` 测命令统计的换算、`Long#valueOf` 的边界与响应格式。站内信的单测：`tests/system/test_notify_params.py` 用 Go 参照 NotifyProbe 的 55 条实跑结果（`tests/system/fixtures/notify_send_probe.jsonl`，由 `go/internal/system/notify/probe_test.go` 逐条转换）比对请求体读取与报错、参数名、缺失校验、格式化、写库与读回的 JSON，另测 params 列的读取规则；`tests/framework/test_json_value.py` 测 Java 对象模型的数字类型、写出边界、toString、读取上限与 `RawJson`。文件模块的单测：`tests/infra/filetype/`（与 Go 参照共用的 Tika 探针表：detect 2210 条、magic 4235 条、文件名 444 条、扩展名 112 条、XML 根元素 100 条与模型转储 SHA-256；差分模糊测试按 `TIKA_FUZZ_DIR` 开启，默认跳过），`tests/infra/file/test_probe.py`（`java_probe.jsonl` 452 条工具函数、`config_number_probe.tsv` 39 条、`upload_probe.tsv.gz` 377 份语料 × 59 个文件名的上传与下载响应头，原样复制自 Go 参照 `go/internal/infra/file/testdata`），`test_local.py`（LOCAL 读写删、255 字节文件名、写入失败保留原内容、符号链接不跟随、命名管道不阻塞、没有权限照常报错），`test_client_config.py`；`tests/framework/test_multipart.py`（Tomcat 上限与部件取舍、Spring 文件名探针 `spring_filename_probe.jsonl`）。`tests/framework/test_apilog.py` 用 Go 参照在 JDK 17 + Jackson 2.21.4 上实跑的 125 条结果（`tests/framework/fixtures/apilog_jackson_probe.tsv`，原样复制自 `output/go/apilog-probe/result.log`）校验脱敏、两种 `request_params` 与截断，并用内存写入器验证中间件的结果码来源、处理器元数据、HEAD、405/404、表单参数、切换租户与访问日志开关，以及每条已登记的路由都有 Java 元数据。推送的单测：`tests/framework/test_websocket.py`（握手前置校验的顺序、状态码与文案，会话登记，按租户投递与发送失败后跳过，ping/pong 与 `{type, content}` 分发，二进制 1003、超过 8192 个 UTF-16 码元 1009，clientId 顶替，演示监听的单发、群发与租户），`tests/framework/test_sse.py`（帧的写法与 hutool 空白、时长配置与报错文案、连接登记与顶替、按租户投递、等锁超时与失败上限、关闭与停机、心跳的令牌到期与僵尸连接、流式响应的结束与客户端断开）。地区与 IP 的单测：`tests/framework/test_ip.py`（`fixtures/ip` 原样复制自 Go 参照 `go/internal/framework/ip/testdata`：Java 9be291b8 对 196 条输入的 `IPUtils#getAreaId` 实跑结果逐条比对，JDK 17 的数字表，`Integer#parseInt` 的边界，地区树与 `format`）。数据源配置的单测：`tests/framework/test_db_encryptor.py`（hutool 5.8.48 实跑的密文与宽松解码，同 Go 参照的样本），`tests/infra/test_data_source.py`（JDBC 地址解析、`sslMode` 的取值、主库展示地址不带密码、不支持与连不上的地址在时限内失败）；能连上的情形在 HTTP E2E 用本轮 MySQL 验证。OAuth2 管理的单测：`tests/system/test_oauth2_admin.py`（列表列的写法与读取、请求体的 null 成员、校验文案与顺序、`isTypeJSON`、`List<String>` 请求参数的拆分）；`client_id` 多行在 `test_select_one_rows.py`，其余在 HTTP E2E `test_system_oauth2.py`。社交登录的单测：`tests/system/test_social_provider.py`（授权地址逐字符对照 JustAuth 1.16.7 实跑的 28 条（`fixtures/social_authorize_probe.txt`，原样复制自 Go 参照 `provider/testdata/authorize-probe.txt`），`prepare` 与构造检查，四个平台的换码请求与响应解析经 `httpx.MockTransport`（Host 头、查询串编码、凭据字段、平台错误不外泄），state 的前置检查与一次性，真实连接已关闭端口、非 JSON、不跟随重定向与无法解析的 `Location`、非 2xx、超过 8 MiB，日志不含密钥与地址，取值函数与脱敏），`tests/system/test_social_service.py`（凭据指纹、接续记录的键、state 绑定、长度与 `@AssertTrue`、响应不返回授权材料），`tests/test_config.py` 的测试开关；真库集成 `tests/integration/test_system_social.py`（`RedisStateStore` 的 TTL、比较删除与 16 路并发，服务层的授权 → 未绑定 → 接续记录 → 登录绑定 → 社交登录全流程、凭据变更、换绑、禁用用户、解绑，社交客户端多行按系统异常）；HTTP E2E `test_system_social.py` 与 `social_fake.py` 沿用 `e2e/go`，`run.sh` 启动替身并以 `YUDAO_SOCIAL_API_BASE_OVERRIDE`、`E2E_SOCIAL_FAKE_URL` 传给服务与用例。邮件的单测：`tests/system/test_mail.py`（Hutool `isEmail` 5039 条（`fixtures/hutool_is_email.tsv`，原样复制自 Go 参照 `mail/testdata`），收件人列的拆分与去重，参数名与标题，邮件头折行对照 Java 实跑，Message-ID，Hutool 账号回退；进程内 asyncio SMTP 服务端上的明文 + LOGIN 投递与邮件内容、六种认证声明、PLAIN 额外挑战、取消与 QUIT 不应答、STARTTLS 与隐式 TLS（`cryptography` 现场签自签名证书）与不信任的证书、拒绝连接、认证与收件人被拒、暂时拒绝、应答无法解析、DATA 超时；后台发送的异常与停机取消），`tests/system/test_mail_jsoup.py`（Jsoup 1.24.1 实跑的 8743 条语料逐字节比对，`fixtures/jsoup_cases.tsv.gz` 原样复制自 Go 参照，`JSOUP_EXTRA_CASES` 可加跑；孤立代理项与 5000 层嵌套），`tests/framework/test_text.py`（Hutool `isBlank`、`isTypeJSON` 样本同 Go 参照）；HTTP E2E `test_system_mail.py` 沿用 `e2e/go`（进程内明文 SMTP，核对收到的邮件）。短信的单测：`tests/system/test_sms_client.py`（五个渠道客户端的地址、头、请求体与签名对照 Java 实测向量（`fixtures/sms_sign_vectors.txt`，取自 Go 参照 `client_test.go` 内嵌的样本），经 `httpx.MockTransport` 的响应解析、回调解析、模板查询、传输失败的固定文案、不跟随重定向、超时与取消），`tests/system/test_sms_javamap.py`（HashMap 遍历顺序、Hutool JSON 取值、`decodeParamMap` 与时间解析，`fixtures/sms_hutool_probe.tsv` 取自 Go 参照 `javamap_test.go` 的 Java 探针结果），`tests/system/test_sms_service.py`（模板参数、遮蔽验证码、验证码范围与补零、租户绑定、`java_url_encode`、后台发送的异常隔离与停机取消），`tests/test_config.py` 的验证码范围；`test_select_one_rows.py` 补短信模板编码多行与重复手机号的验证码发送、找回密码；真库集成 `tests/integration/test_sms_code_lock.py` 覆盖签发的数据库命名锁（持锁事务停在已读最新记录、尚未插入处超过旧 10 秒租期，同一手机号两个场景都按发送过快拒绝、别的手机号照常，放行后只有一条记录、只发一次，间隔与当日序号接着算；写入失败、提交前被取消都回滚、释放锁且不发送；以签发前的 Redis 租期实现为反向对照时该用例失败）与提交后的发送（短信服务换成本地记录器：两种库在发送准备时取消请求、MySQL 在释放命名锁时取消请求，验证码保留、发送恰好调度一次、重试按发送过快拒绝），MySQL 另核对锁名带库名（同实例另一个库的连接拿得到同一手机号的锁、本库拿不到，不带库名的旧锁名两库互相占用）；MySQL 与 PostgreSQL 都运行（`postgresql` 标记）；`tests/framework/test_db_dialect.py` 测锁名的长度与 PostgreSQL 咨询锁键；HTTP E2E `test_system_sms.py` 沿用 `e2e/go`（不访问云厂商：渠道关闭只记 IGNORE，配置不合法时日志停在 INIT；四个回调、验证码的间隔与额度、短信登录与找回密码、租户绑定与并发签发）。注册与扫码登录的单测 `tests/system/test_auth_qrcode.py`（Redis 键、凭证摘要、Lua 结果的解析与报错、校验文案与顺序）；HTTP E2E `test_auth_register_qrcode.py` 沿用 `e2e/go`（注册开关、账号额度、账号唯一、图形验证码与登录日志，二维码的等待、确认、只领取一次、租户隔离、凭证校验与访问日志）。代码生成的单测：`tests/infra/codegen/test_meta.py`（命名转换、MySQL 与 PostgreSQL 的类型转换、`db_type_of_url`、排除表与 UTF-16 排序、导入表名的逗号拆分与字面匹配、`CodegenBuilder` 的默认值），`tests/infra/codegen/test_engine.py`（`fixtures/fixtures.json`、`golden.json` 原样复制自 Go 参照 `codegen/testdata`：56 组 Java 9be291b8 实跑结果，`sql/sql.sql` 与三个 Vue 文件的 SHA-256 逐个相同、Java 报错的一组同样报错；首版之外的前端与模板类型；指令行；55 组生成的 Python 放进临时 `app` 包后过 `ruff check`（不查行宽）、`ruff format --check`、mypy strict，导入后与同表字段核对列、请求与响应的 JSON 名、路由与权限码，并实例化 VO；往模板里注入类型错误时该用例失败；另有 3 组夹具以外的 Python 用例同样过这些检查：业务主键 inventory_no、原生 DATE 与 TIME、BigDecimal、Double、Float、各种时间条件、字符串多选、以下划线开头的属性名，BaseDO 与租户列分别为无、只有 tenant_id 与 deleted、齐全；关键字模块名与空业务名的包路径；生成物的列类型、标记与查询绑定），`tests/framework/test_java_local_types.py`（LocalDate、LocalTime 请求体与响应、BigDecimal 响应原文，对照 Jackson 2.21.4 实跑；必填 BigDecimal、Double、Float 请求体的空白、缺省与非法写法，对照生成的 saveReqVO 经 MockMvc 实跑的 90 条（`fixtures/decimal_notnull_java_probe.tsv` 与探针 `DecimalNotNullProbe.java`）；查询的 ISO 单值、BigDecimal 与 Double 条件、LocalDate 与 LocalTime 区间及报错文案，对照 Spring 6.2.19 DataBinder 实跑；`register_routes`），`tests/framework/test_body.py` 补嵌套对象与数组的原文与路径；真库集成 `tests/integration/test_infra_codegen_generated.py`（本轮库建表 → 导入 → 改多选、Long 集合与七种查询条件 → 预览生成 → 导入生成的包，用生成的 service 增删改查与分页：JSON 数组、Decimal、bit(1)、时间、包含与不包含、租户隔离、NOT_NULL 更新、不存在与类型错误）；`tests/integration/test_infra_codegen_runtime.py`（MySQL 与 PostgreSQL 都运行：生成的包按 `__init__` 说明挂到路由组并登记 API 日志元数据，超级管理员经 HTTP 调六个接口。业务主键 inventory_no、没有租户审计与 deleted 列的表：新增（PostgreSQL 取 `<表名>_seq`）、详情与分页的原生 DATE `[2000,1,2]`、TIME `[3,4,5]`、DECIMAL 原文 `12.30`、Double、毫秒时间戳、字符串多选的 null 成员、`_secret` 属性，日期区间与时间、日期时间、Decimal、Double 的非区间条件命中与不命中、清空的 Decimal 条件、ISO 以外的日期时间与非法 Decimal 的报错，修改（`1e1` 写成 `10.00`、数组写法的日期与时间）、物理删除与批量删除；生成的 Vue3 行主键为 inventoryNo，导出接口与元数据都不存在。id 主键、带租户审计与 deleted 列的表：DATE 相等、TIME 区间、日期时间相等，跨租户不可见，逻辑删除写删除人。NOT NULL 的 DECIMAL、DOUBLE、FLOAT（PostgreSQL 为 numeric、double precision、real）：新增与修改时缺省、null、空白、`"null"` 按「不能为空」、非法写法与布尔按类型错误，都不写库，正常值写库）；`tests/integration/test_infra_codegen_consistency.py`（MySQL 与 PostgreSQL 都运行：同步读完表结构后暂停时删除，同步报不存在且不留活动字段；同步持锁时单个与批量删除等待，提交后连新建字段一起删掉；两个同步同时进入写事务不产生重复字段；读取期间改了表名时按新表名重读；导入表名的逗号拆分、忽略大小写字面比较与空串、只有逗号、带空白、正则写法按表不存在；PostgreSQL 主键 `INCLUDE` 附带列不算主键（单列与联合主键）；更新接口 `columns` 的 null 成员先过权限（403）、表存在性再成功，顶层重复 `table`、`columns` 的类型错误与 null 重置）；`tests/framework/test_body.py` 补 `iter_object` 的逐次出现与按需读取；HTTP E2E `test_infra_codegen.py` 沿用 `e2e/go`（表名前缀改为 `py_e2e_cg`，表结构对照 `e2e/python/fixtures/codegen_*_meta.json`，原样复制自 `e2e/go/fixtures`；预览的后端是 7 个 Python 文件、都能 `compile`，生成的菜单 SQL 在本轮库执行（PostgreSQL 先验原样执行报 `id` 非空约束且行数不变，再按第 13 节的部署前提加默认值后原样执行成功），下载的 zip 与预览一致）。HTTP E2E 入口是 `e2e/python/run.sh`：每轮新建带标签的 MySQL 8.4 与 Redis 7 容器（127.0.0.1 随机端口、随机库名与凭据，根 SQL 只读挂载），`--suite integration|e2e|all`，E2E 用白名单环境起三个验证码模式的服务并从 JSON 日志的「开始监听」读出地址，用例只用标准库；结束时停服务、删本轮容器。`e2e/python/test_*.py` 目前沿用 `e2e/go` 的同名用例（同一 Java 基线），共用部分抽到根 `e2e/` 后改为引用。

## 11. 验收命令

在 `python/` 下运行（依赖按 `uv.lock`，`uv sync --frozen` 安装到 `python/.venv`）：

```bash
uv run ruff format --check .
uv run ruff check .
uv run mypy                           # strict，范围 app/
uv run lint-imports                   # 第 3 节的依赖方向
uv run pytest -m "not integration"    # 单测
```

真库集成与 HTTP E2E 在仓库根运行，每轮自建专用容器，不连其它库：

```bash
e2e/python/run.sh --suite integration   # 只跑 pytest -m integration
e2e/python/run.sh --suite e2e           # 三个验证码模式的服务 + HTTP 用例（默认）
e2e/python/run.sh --suite all           # 同一套容器上先集成后 E2E
e2e/python/run.sh --server-env YUDAO_SSE_ENABLE=true --server-env YUDAO_SSE_HEARTBEAT_INTERVAL=1s  # SSE 开启组
e2e/python/run.sh --db postgresql       # 同一批 HTTP 用例跑在 PostgreSQL 17 上；配 --suite integration 时跑标了 postgresql 的集成用例
e2e/python/run.sh --pattern 'test_system_*.py'  # 只跑匹配的用例文件
e2e/python/run.sh --server-timeout 180  # 服务就绪时限（默认 30 秒）；本机磁盘繁忙时导入模块会超过 30 秒
```

`--db postgresql` 用 `sql/postgresql/ruoyi-vue-pro.sql` 初始化（镜像默认 `postgres:17-alpine`，`--postgres-image` 可换），导入后把 `system_tenant_seq` 推过种子里已用的最大租户编号；用例里按 MySQL 写的 SQL 经 `e2e_support.postgres_sql` 改写（同 Go 参照），`is_postgres()` 分支只用在 Java 在两种库上行为不同的地方（`@KeySequence` 覆盖请求里的主键、比较表达式读成布尔、种子自增值）。真库集成测试按两种库通用的 SQL 写，`--suite integration --db postgresql` 只跑标了 `postgresql` 的用例（`pytest -m "integration and postgresql"`，目前是全部集成文件，见第 10 节）。

`test_infra_sse.py` 按服务是否开启 SSE 只跑对应的一组（默认跑关闭组），改动推送时两组都要跑。

也可以对自备的专用库直接运行 `YUDAO_TEST_DATABASE_URL=mysql://… YUDAO_TEST_REDIS_URL=redis://… uv run pytest -m integration`。服务入口 `python -m app.main`（在 `python/` 下），配置见 `app/config.py`：`YUDAO_DATABASE_URL`（`mysql://用户:密码@主机:端口/库名`，或 `postgres://`、`postgresql://` 同样写法，PostgreSQL 只接受 `sslmode`、`application_name` 两个查询参数）、`YUDAO_REDIS_URL` 必填，`YUDAO_SERVER_ADDR`（默认 `127.0.0.1:48080`，端口 0 取随机端口）、`YUDAO_TIME_ZONE`、`YUDAO_LOG_LEVEL`、`YUDAO_DATABASE_MAX_OPEN_CONNS`、验证码三项与 SSE 六项（`YUDAO_SSE_ENABLE` 默认 false，`YUDAO_SSE_HEARTBEAT_INTERVAL`、`_EMITTER_TIMEOUT`、`_RETRY_INTERVAL`、`_SEND_TIMEOUT`、`_MAX_SEND_FAILURES`，第 9 节）、`YUDAO_ENCRYPTOR_PASSWORD`（加密字段的密钥，默认同 Java，第 9 节「数据源配置」）、`YUDAO_SOCIAL_API_BASE_OVERRIDE`（只供测试，只接受 `http://127.0.0.1:端口`，第 9 节「社交登录」）可选；配置错误退出码 2，启动失败（库表缺列、Redis 不通）退出码 1。

最近一次实跑（2026-12-15，37e1a72 生成物必填 BigDecimal、Double、Float 的 NotNull，提交前）：ruff、ruff format、mypy（223 个文件）、lint-imports 通过，单测 1284 个通过（4 个默认跳过，含对照 MockMvc 实跑的 90 条请求体，比较 84 条，多字段同时为 null 的 2 条 Java 报哪个不固定、NaN 与 Infinity 4 条为已登记差异）；`run.sh --suite integration` 在 MySQL 8.4.13、Redis 7.4.11 上 82 个通过、2 个 PostgreSQL 专用跳过，`--db postgresql` 在 PostgreSQL 17.12 上 82 个通过、2 个 MySQL 专用跳过（新增经 HTTP 的必填 DECIMAL、DOUBLE、FLOAT 1 个；`test_infra_codegen_generated.py` 的非法 Decimal 改在请求体绑定时断言）。修订前的生成物没有起服务复现，依据是旧模板的 `str | None` 与 service 里的 `decimal_of`。上一次（2026-12-15，代码生成 3576b44 复核与 cb28268 升级说明，提交前）：ruff、ruff format、mypy（223 个文件）、lint-imports 通过，单测 1283 个通过（4 个默认跳过，含 Java 17 全部码位的大小写映射对照与两个前代短信锁的固定向量）；`run.sh --suite integration` 在 MySQL 8.4.13、Redis 7.4.11 上 81 个通过、2 个 PostgreSQL 专用跳过，`--db postgresql` 在 PostgreSQL 17.12 上 81 个通过、2 个 MySQL 专用跳过（新增读取失败时复核表定义 3 个、Unicode 表名 1 个、同步后旧编辑页保存 1 个）；`run.sh --pattern test_oauth2_token_sequence.py` 在 PostgreSQL 17.12 上 5 个通过、1 个 MySQL 专用跳过（新增两条序列语句对空序列不跳号：空库下一个 1、两参数对照 2），MySQL 8.4.13 上 1 个通过、5 个跳过。同步后旧编辑页保存的 Java 侧按源码推断，没有起 Java 实跑。上一次（2026-12-15，PostgreSQL 集成补齐 115d495 未选的 58 个用例，提交前）：ruff、ruff format 通过（只改集成用例与本文档）；`run.sh --suite integration --db postgresql` 在 PostgreSQL 17.12、Redis 7.4.11 上 76 个通过、2 个 MySQL 专用跳过（此前 18 个通过），115d495 清单里的 58 个全部选中并通过；`run.sh --suite integration` 在 MySQL 8.4.13 上 76 个通过、2 个 PostgreSQL 专用跳过；两库的用例 ID 集合相同（78 个，`output/family-six-system-infra.PUzvG2/python/r12/c3-id-compare.tsv`）。上一次（2026-12-15，代码生成 6f15bf9 复核：业务主键、BaseDO 与租户列按表、原生 DATE 与 TIME、BigDecimal 原文、查询绑定、包路径与接入说明、PostgreSQL 菜单 SQL 前提，提交前）：ruff、ruff format、mypy（223 个文件）、lint-imports 通过，单测 1261 个通过（4 个默认跳过，含 `test_engine.py` 的 56 组对照、55 组加 3 组 Python 用例的生成物检查）；`run.sh --suite integration` 在 MySQL 8.4.13、Redis 7.4.11 上 76 个通过、2 个 PostgreSQL 专用跳过（含 `test_infra_codegen_runtime.py` 2 个）；`run.sh --suite integration --db postgresql` 在 PostgreSQL 17.12 上 18 个通过、2 个 MySQL 专用跳过（同一文件 2 个）；`run.sh --pattern test_infra_codegen.py` 在 MySQL 8.4.13 与 PostgreSQL 17.12 上各 10 个通过（`--server-timeout 180`，PostgreSQL 先验原样菜单 SQL 报 `id` 非空约束、行数不变，加默认值后成功）。导出 Excel 未生成，不在验收内；生成的 Vue3 页面没有浏览器回执。上一次（2026-12-15，代码生成父表定义加锁、PostgreSQL 主键 INCLUDE、表名字面匹配与 null 成员顺序提交前，针对性回归）：ruff、ruff format、mypy（223 个文件）、lint-imports 通过，单测 1253 个通过（4 个默认跳过）；`run.sh --suite integration` 在 MySQL 8.4.13、Redis 7.4.11 上 74 个通过、1 个 PostgreSQL 专用跳过（`test_infra_codegen_consistency.py` 8 个）；`run.sh --suite integration --db postgresql` 在 PostgreSQL 17.12 上 15 个通过、2 个 MySQL 专用跳过；`run.sh --pattern test_infra_codegen.py` 在 MySQL 8.4.13 与 PostgreSQL 17.12 上各 10 个通过（`--server-timeout 180`）；独立 PostgreSQL 17.12 容器上含主键 INCLUDE 的两张业务表，pgjdbc 42.7.14 `getPrimaryKeys` 与 `MetaReader` 读出的主键列相同（修订前 Python 多出 INCLUDE 列）。上一次（2026-12-15，短信签发提交后发送与锁名带库名提交前，针对性回归）：ruff、ruff format、mypy（223 个文件）、lint-imports 通过，单测 1242 个通过（4 个默认跳过）；`run.sh --suite integration` 在 MySQL 8.4.13、Redis 7.4.11 上 67 个通过（`test_sms_code_lock.py` 6 个、`test_post_commit_logs.py` 3 个）；`run.sh --suite integration --db postgresql` 在 PostgreSQL 17.12 上 7 个通过、2 个 MySQL 专用跳过（同两个文件）；`run.sh --pattern test_system_sms.py` 在 MySQL 8.4.13 与 PostgreSQL 17.12 上各 10 个通过（`--server-timeout 180`）。上一次（2026-12-15，PostgreSQL 端口 0 与刷新令牌序列提交前，针对性回归）：ruff、ruff format、mypy（223 个文件）、lint-imports 通过，单测 1240 个通过（4 个默认跳过）；`run.sh --suite integration` 在 MySQL 8.4.13、Redis 7.4.11 上 64 个通过；`run.sh --pattern` 的 `test_oauth2_token_sequence.py`（PostgreSQL 3 个通过、1 个 MySQL 专用跳过；MySQL 1 个通过、3 个跳过）、`test_auth_login.py`（各 14 个）、`test_system_oauth2.py`（各 3 个）在 MySQL 8.4.13 与 PostgreSQL 17.12 上全部通过（`--server-timeout 180`）。上一次（2026-12-15，代码生成预览、下载与 Jinja2 模板提交前，针对性回归）：ruff、ruff format、mypy（223 个文件）、lint-imports 通过，单测 1227 个通过（4 个默认跳过，含 `test_engine.py` 的 56 组对照与 55 组生成物检查）；`run.sh --suite integration` 在 MySQL 8.4.13、Redis 7.4.11 上 64 个通过（含 `test_infra_codegen_generated.py`）；`run.sh --pattern test_infra_codegen.py` 在 MySQL 8.4.13 与 PostgreSQL 17.12 上各 10 个通过（`--server-timeout 180`）。上一次（2026-12-15，代码生成表定义管理提交前，针对性回归）：ruff、mypy（217 个文件）、lint-imports 通过，单测 1167 个通过（4 个默认跳过）；`run.sh --suite integration` 在 MySQL 8.4.13、Redis 7.4.11 上 63 个通过；`run.sh --pattern test_infra_codegen.py` 在 MySQL 8.4.13 与 PostgreSQL 17.12 上各 8 个通过，改动了连接代码，`test_infra_datasource.py` 在两种库上各 5 个通过（`--server-timeout 180`）。上一次（2026-12-15，短信签发改用数据库命名锁提交前，针对性回归）：ruff、mypy（209 个文件）、lint-imports 通过，单测 1115 个通过（4 个默认跳过）；`run.sh --suite integration` 在 MySQL 8.4.13、Redis 7.4.11 上 63 个通过（含 `test_sms_code_lock.py` 3 个）；同一组用例配签发前的 Redis 租期实现（output 下的副本）跑一遍，`test_slow_transaction_beyond_old_lease_stays_exclusive` 失败（旧租期过后的同号签发没有被拒绝），其余通过；`run.sh --pattern test_system_sms.py` 的短信 HTTP E2E 在 MySQL 8.4.13 与 PostgreSQL 17.12 上各 10 个通过（本机磁盘繁忙，MySQL 一轮用 `--server-timeout 180`）。上一次（2026-12-15，PostgreSQL 提交前）：ruff、mypy（209 个文件）、lint-imports 通过，单测 1114 个通过（4 个默认跳过）；`run.sh --db postgresql` 在 PostgreSQL 17.12、Redis 7.4.11 上 HTTP E2E 共 181 个、173 个通过（SSE 开启组 8 个按默认配置跳过）；`run.sh --suite all` 在 MySQL 8.4.13、Redis 7.4.11 上集成 60 个通过，HTTP E2E 181 个、173 个通过（同样跳过 8 个）。注册与扫码登录提交前（2026-12-14）：单测 1094 个，MySQL 上集成 60 个，HTTP E2E 181 个、173 个通过。再之前（2026-12-09，短信提交前）：ruff、mypy（208 个文件）、lint-imports 通过，单测 1073 个通过（4 个默认跳过）；`run.sh --suite all` 在 MySQL 8.4.13、Redis 7.4.11 上集成 60 个通过，HTTP E2E 共 171 个、163 个通过（SSE 开启组 8 个按默认配置跳过），短信 10 个全部通过。上一次（邮件提交前）：ruff、mypy、lint-imports 通过，单测 969 个通过（3 个 Tika 差分模糊测试与 `JSOUP_EXTRA_CASES` 默认跳过）；`run.sh --suite all` 在 MySQL 8.4.13、Redis 7.4.11 上集成 60 个通过，HTTP E2E 共 161 个、153 个通过（SSE 开启组 8 个按默认配置跳过）；在 `test_select_one_rows.py` 补上邮件模板编码多行的断言后另跑 `--suite integration`，60 个通过。上一次（社交登录提交前）单测 891 个，集成 60 个，HTTP E2E 154 个、146 个通过。再上一次（OAuth2 客户端与令牌管理提交前）单测 804 个，集成 57 个，HTTP E2E 149 个、141 个通过。此前一次（WebSocket、SSE 与公告推送提交前）`run.sh --suite e2e --server-env YUDAO_SSE_ENABLE=true --server-env YUDAO_SSE_HEARTBEAT_INTERVAL=1s` 的 HTTP E2E 共 138 个、136 个通过（SSE 关闭组 2 个跳过）。该次 PostgreSQL 只跑了 HTTP E2E（现在两种库都跑集成，见第 10 节）；只验证了验证码开启的配置。

## 12. 首版范围与待定事项

- P0：登录、刷新、登出、权限信息与菜单（第一条纵切，直接对着共用 E2E 的租户查询和登录两组），验证码（先关闭验证码打通登录，再接引擎），用户与个人资料、角色、菜单、授权、部门、岗位、字典、租户与套餐（创建租户在一个事务里），五种数据范围，参数配置，文件（DB、LOCAL），登录日志，用户与角色共 7 处操作日志。
- P1：API 访问与错误日志、通知公告与推送、站内信、Redis 监控、定时任务与执行日志、`/infra/ws` 与 `/infra/sse/connect` 长连接、`/infra/sse/close`。
- P2：地区与 IP、数据源配置、代码生成、邮件与短信、社交登录与 OAuth2 管理。
- P0 不含 S3、FTP、SFTP、Excel、邮件、短信、社交登录和 MQ 广播。外置存储与 Excel 在 P1 开工前按 Rust 当时已验收的范围决定是否纳入。
- 待定，实现到对应模块时再定，定了补进本文件：
  - 已定：Python 3.12（`>=3.12,<3.13`，实跑 3.12.14）；类型检查 mypy（strict）；依赖方向 import-linter；专用库连接变量 `YUDAO_TEST_DATABASE_URL`、`YUDAO_TEST_REDIS_URL`；真库标记 `integration`、`postgresql`。
  - 已定：IP 库自己按 ip2region 2.7.0 `Searcher` 读取（第 9 节「地区与 IP」，196 条 Java 实跑一致）。
  - croniter 是否最终采用，取决于与 Java 样本的对照。对照不通过时，换用哪种方案要问用户。**2026-12-09 对照未通过**（第 9 节「调度」，9740 条中 2108 条不一致），定时任务与执行日志（`/infra/job/*`、`/infra/job-log/*`）暂停实现，等用户选定方案。可选的做法：照 Go 参照移植 Quartz 2.5.2 `CronExpression`（Apache-2.0，带 LICENSE 与 NOTICE，用同一份 9740 条样本逐条对照）；或试 APScheduler 的 `CronTrigger` 加转换层（同样要过这份样本，表达式语义与 croniter 类似，预计同样不通过）。
  - Excel、S3、FTP、SFTP 的库；浏览器 E2E 工具。

## 13. 与 Java 的差异

第一条纵切已实现并验证的差异（与 Go、Rust 收敛的做法一致）：

- 跨租户刷新与登出（`/system/auth/refresh-token`、`/system/auth/logout`）：刷新令牌不属于请求租户时返回 400「无效的刷新令牌」（Java 在构建用户信息处空指针，返回系统异常）；登出的令牌不属于请求租户时什么都不做、不记日志，照常返回 `true`。同租户的登出与 Java 一样删除同一刷新令牌下的全部访问令牌和刷新令牌。
- 刷新令牌时用户已停用或删除：返回 400「无效的刷新令牌」，不签发，令牌保留。Java `refreshAccessToken` 不看用户状态：停用用户照常签发，用户已删除时构建用户信息空指针、返回系统异常。刷新令牌已过期时与 Java 一致，先删该组令牌再返回 401（不论用户状态）。
- 登录日志的 `username`、`user_ip` 截到 50 个字符，`user_agent` 截到 512 个字符，`system_users.login_ip` 截到 50 个字符（列宽）；Java 不截断，超长值（例如伪造的超长 `X-Forwarded-For`）在 MySQL 严格模式下写库失败、登录返回系统异常。合法 IP 不受影响。
- 租户校验（Java `TenantFrameworkServiceImpl` 有 1 分钟缓存）、OAuth2 客户端、权限与角色都每次查库，停用、过期、撤销立即生效；Redis 的访问令牌缓存只按 Java 格式写入与删除、不读取（供同库的 Java 实例使用）。
- 登录成功时更新最后登录信息、签发令牌、写成功日志在同一事务里（`system/auth/service.py`）。Java `AdminAuthServiceImpl` 不在事务里、先记成功日志再签发，签发失败（例如 OAuth2 客户端重复导致 `TooManyResultsException`）时成功日志和最后登录时间已经落库；Python 整体回滚，只返回系统异常。签发事务锁内复核发现用户刚被停用时返回「登录失败，账号被禁用」并另记一条失败日志（Java 照常签发）。
- 验证码的防御性限制（响应格式不变）：一级 token 必须是 32 位小写十六进制；文字点选提交的点数必须与挑战一致（Java 点数不足时数组越界返回系统异常，多出的点忽略）；坐标限制在 310×155 的图片内。

System 部门、岗位、字典与 Infra 参数配置（已实现并验证）：

- 部门子树（`dept_children_ids`）、数据权限每次查库，增删改立即生效（Java 有 Redis 缓存与 LoginUser 上下文缓存）。
- 逻辑删除按 MyBatis-Plus 3.5.18 实测补 `updater`、`update_time`（Go 参照这几个模块只改 `deleted`）；字典类型删除照 `DictTypeMapper#updateToDelete` 只写 `deleted`、`deleted_time`。
- 本部门及以下（DATA_SCOPE_DEPT_AND_CHILD）在用户没有部门时跳过（与 Go 一致）；Java 以 null 为键查 `@Cacheable` 的子部门缓存，行为未实测。
- 未实现：岗位、字典类型、字典数据、参数配置的 `export-excel`（Excel 在 P1 决定）。

System 角色、菜单、授权与操作日志（已实现并验证）：

- 角色、菜单、角色菜单、用户角色每次查库（Java `role`、`permission_menu_ids`、`menu_role_ids`、`user_role_ids` 缓存），变更立即生效。
- 角色的创建、更新、删除在事务提交后写操作日志（Java 由 mzt-biz-log 在方法返回后异步写入）；匿名请求、回滚的修改不写；操作日志的超长文本按列宽截断。`creator`、`updater` 不写（Java 异步线程里取不到登录用户）。角色、用户、租户的操作日志经 `PostCommitLogWriter` 交给与令牌缓存共用的 `PostCommitTasks`：提交后请求被取消（客户端断开）也照常写一次，停机时与缓存任务一起有界排空（10 秒）；Java 的异步写入在停机时不保证完成。
- 赋予角色菜单（`/system/permission/assign-role-menu`）：与 Go 参照相同的增强，在 READ COMMITTED 事务里先对租户行、套餐行加共享锁（FOR SHARE）再读菜单范围并写授权；Java 在事务外读菜单范围，与并发的套餐缩减、租户换套餐可能交错。`menuIds` 显式 null 按系统异常（Java removeIf NPE），null 成员丢弃（租户的历史套餐菜单含 null 时除外，见租户与租户套餐）。
- 同一角色（或同一用户）的并发授权是已知边界，不加锁（与 Java 相同）：赋予角色菜单、赋予用户角色各自读当前授权、按差集增删；两个请求并发时都以提交前的授权为基准，结果可能是两次新增的并集，同一菜单也可能各插一行（`system_role_menu`、`system_user_role` 没有唯一索引）。Java `assignRoleMenu`、`assignUserRole` 同样先查后按差集写，默认隔离级别下有相同风险。上面对租户行、套餐行的共享锁只与套餐缩减、换套餐串行，不串行同一角色的两次授权。
- 赋予角色数据权限的 `dataScopeDeptIds` 含 null 成员时，读取请求体时按系统异常拒绝（与 Go 一致；Java 会把 null 写进 JSON 列）。库里已有的含 null 旧行（如 Java 写入的 `[null]`、`[42,null]`）读取时丢弃 null、保留有效编号：角色详情与分页的 `dataScopeDeptIds` 不含 null（Java 原样返回 null 成员），自定义数据范围只按有效编号计算，不报错（`tests/integration/test_role_legacy_dept_ids.py`）。赋予用户角色的 `roleIds` 含 null 时不写库按系统异常（Java 插入失败后整体回滚，结果相同）。
- 批量删除菜单的编号含 null 时整体按系统异常（Java 在清缓存时因键为 null 抛异常后回滚，结果相同）；批量删除角色按顺序校验到 null 报「角色不存在」（同 Java）。
- 逻辑删除：按主键删除的角色、菜单补 `updater`、`update_time`；按条件删除的角色菜单、用户角色只改 `deleted`（MyBatis-Plus 3.5.18 逻辑删除的 `delete(Wrapper)` 没有实体可填充，Go 参照四处都只改 `deleted`）。
- 菜单组件名判重前按 Hutool `StrUtil.isBlank` 跳过（不换行空格、BOM 等也算空白，`text.is_blank`），角色标识按 Spring `hasText`；Go 参照两处都用 `strings.TrimSpace`。
- `Set<Long>` 的 JSON 顺序（`list-role-menus`、`list-user-roles`、`dataScopeDeptIds`、写入的 `data_scope_dept_ids`）按 Java HashSet 的桶序（`framework/hashset.py`，与 Go `db.HashSetOrder` 相同，同桶超过 8 个元素时的提前扩容与树化不模拟）。
- 未实现：角色的 `export-excel`、操作日志的 `export-excel`。
- 登录日志管理端照 `LoginLogMapper#selectPage`：`status` 为 true 只要成功（`result = 0`），false 只要失败（`result > 0`），
  按租户读取；未实现 `export-excel`（`tests/integration/test_system_login_log.py`）。

创建接口的显式 id（已实现并验证）：部门、岗位、字典类型、字典数据、角色、菜单、用户、租户套餐、租户的创建按 `BeanUtils.toBean` 带上请求体里的 id：正数照写（主键冲突按系统异常），null、0 自增；负数保守地按自增处理（Java 会写入负数主键，回填结果未实证，与 Go 参照一致）。角色、用户的操作日志 bizId 与用户岗位关联用写入后的编号；创建租户时管理员角色与账号建在该编号的租户下，它们自己的 id 照常自增（`TenantServiceImpl#createRole` 新建 `RoleSaveReqVO`、`TenantConvert#convert02` 手工构造 `UserSaveReqVO`，都不带 id）。参数配置照写请求里的任意非 null id（同 Go）。Go 参照的用户、租户仍忽略请求 id，Python 按 Java 照写。

查重遇到多行（与 Java 相同）：Java 查重用的 `selectOne`（`DeptMapper#selectByParentIdAndName`，岗位按名称与编码，字典类型按名称与类型，字典数据按类型与值，角色按名称与编码，菜单按父菜单与名称、按组件名，用户按账号、手机、邮箱，租户套餐按名称，租户按名称，参数配置按 key）在库里已有重复行（只能由直接写库产生，这些列没有唯一索引）时都按 MyBatis `TooManyResultsException` 返回系统异常、不写库（`db.one_mapping`）。Go 参照多处取主键最小的一行比较，Python 不跟随。

System 用户与个人中心（已实现并验证）：

- 禁用、删除、批量删除用户在 READ COMMITTED 事务里先锁用户行（FOR UPDATE），同一事务里吊销该用户的令牌（锁序：用户行 → 刷新令牌行 → 逐个删访问令牌 → 删刷新令牌），提交后删除 Redis 访问令牌缓存（失败重试一次后只记日志）。Java 吊销在事务里、缓存删除不重试。禁用按匹配行数判断（状态本来就是禁用时再次禁用也吊销，同 Java `updateById`）。
- 用户的四处操作日志在事务提交后写入；模板变量全部为空串时不记录（mzt-biz-log `LogRecordInterceptor#saveLog`）。更新日志的部门名受数据权限约束、岗位名与性别字典标签按 Java `@DiffLogField` 函数取值。
- 创建用户照写请求里的正数 id（见上）。`postIds` 含 null 成员时按 Java `validatePostList` 报「当前岗位不存在」、不写库；批量删除的编号含 null 时整体按系统异常回滚（Java 清缓存键为 null）；个人中心取不到当前用户时按系统异常（Java NPE）。
- 修改用户缺少 `id`（同 Java）：旧用户为 null、`updateById` 不更新；有岗位时插入 `user_id` 为 NULL 的用户岗位失败，否则只要 `nickname` 或 `avatar` 非 null，`publishUserProfileUpdatedIfChanged` 读旧用户字段 NPE，都按系统异常返回；两者都为 null 时返回成功。都不写库、不记日志（`test_system_user.py`）。
- 删除用户提交后，清令牌缓存与写「删除用户」操作日志作为同一个提交后任务依次执行：请求在清缓存时提前结束（客户端断开），日志照样写入一次（`test_post_commit_logs.py::test_user_delete_log_written_when_cancelled_during_cache_cleanup`）。调用方取消之后提交后任务里抛出的异常由 `PostCommitTasks` 取回，按安全投影记应用日志，不留 asyncio 带异常原文的「Task exception was never retrieved」（`tests/framework/test_tasks.py`）。
- 头像 `@URL` 按 `java.net.URL` 的解析规则校验（`validation.is_java_url`，移植 Go `javaURLValid`），端口按 `Integer.parseInt`。
- 未实现：用户的 `export-excel`、`import-excel`、`get-import-template`。个人中心在 Java 基线只有 `get`、`update`、`update-password`，没有头像上传接口。

System 租户与租户套餐（已实现并验证）：

- 创建租户在一个事务里插入租户、在新租户里建租户管理员角色（授予套餐菜单）、管理员账号与授角色、回写联系人；任一步失败整体回滚，提交后在新租户下写「创建角色」「创建用户」操作日志。创建租户照写请求里的正数 id（见上）。
- 并发一致性增强（与 Go 参照相同，Java 默认隔离级别且不加锁）：修改租户、修改套餐在 READ COMMITTED 事务里先锁租户行或套餐行（FOR UPDATE）；创建租户、修改租户对套餐行加共享锁，换套餐时原、新套餐行按编号升序加锁，与赋予角色菜单（对租户行、套餐行加共享锁）串行。
- 套餐 `menuIds`、租户 `websites` 的 null 成员按系统异常拒绝（与 Go 一致；Java 会写进库）。库里已有的历史套餐（Java 写入的 `menu_ids` 含 null、为 `[]` 或空白文本；列是 NOT NULL）保持 Java 的对外语义（`hashset.parse_long_set_keep_null`）：套餐详情与分页原样返回 null 成员（HashSet 的 0 号桶，排在最前）、`[]`，空白文本按 MyBatis-Plus 读成 null；用含 null 的套餐创建租户、租户换入该套餐时，租户管理员角色授权写 `menu_id` 为 NULL 失败，按系统异常整体回滚（Java `assignRoleMenu` 批量插入时 MyBatis-Plus 按 NOT_NULL 策略省略 `menu_id` 列，在 MySQL 默认的严格模式下报「没有默认值」后 `@DSTransactional` 回滚，结果相同；非严格模式下 Java 会写入 0，这里不跟随；Python 在写入前抛出）；赋予角色菜单时请求里的 null 成员只在租户套餐也含 null 时保留并同样失败；修改这类套餐时库里的集合与请求按 `CollUtil.isEqualList` 不相等，照常传播到使用它的租户（`test_system_tenant.py::test_historical_package_null_and_empty_menus`）。`[]` 与空白文本的套餐与 Java 一样能创建租户，管理员角色没有菜单。删除租户、套餐按 MyBatis-Plus 3.5.18 deleteById/deleteByIds 补 `updater`、`update_time`（Go 参照只改 `deleted`）。租户名、套餐名查重多行按系统异常（Java `selectOne`，见上）。
- 未实现：租户的 `export-excel`。

Infra API 访问日志与错误日志（已实现并验证，与 Go 参照收敛的做法一致）：

- 有意多删的请求参数键（与 Go 参照相同）：参数配置创建、修改的 `value`，文件登记的 `url`，社交登录与绑定的授权码与 state，社交客户端、OAuth2 客户端的密钥，批量删除令牌的 `accessTokens`，短信登录与找回密码的 `code`；认证失败、没有匹配到路由时按路径同样删除。Java 这些接口没有 `@ApiAccessLog(sanitizeKeys)`，会原样记下。
- 写入用 8 个任务加有界队列（10000 条），队列满时丢弃并告警；Java 用 Spring 默认异步线程池（无界队列）。停机时最多等 10 秒写完。
- 错误日志的异常列：`exception_name` 是 Python 异常类全名（如 `app.infra.config.service.SelectByIdsEmptyError`、`builtins.RuntimeError`），`exception_message`、`exception_root_cause_message` 是「类名: 摘要」，根因沿 `__cause__`、未被抑制的 `__context__` 链取（最多 16 层，防环）；栈为「全名: 摘要」加 `\tat 模块.函数限定名(文件:行)`，抛出处在前，原因链按 Java 的 `Caused by: ` 接在后面，截到 3000 个字符；`exception_class_name` 等取抛出处的帧（类名是模块名加限定名里方法之前的部分）。Java 为 Java 异常类与栈元素，Go 参照为 Go 类型与第一个业务帧。
- 异常的安全投影（`framework/safe_exception.py`，有意差异）：错误日志的三列与应用日志 JSON 的 `error` 字段（`logging.JsonFormatter`，截到 8000 个字符）用同一投影，普通异常、嵌套原因与无法转成文本的异常（`<unprintable>`）都经过它。摘要只看异常文本的前 4096 个字符，去掉控制字符与行分隔符并合并空白，屏蔽 URL 里的用户名密码（到最后一个 `@`）、`Bearer`/`Basic`/`Digest`/`Negotiate`/`NTLM` 凭据、敏感键（含 pass、pwd、token、secret、credential、authorization、cookie、session、api/private/access key 的键，按「键 + `:`/`=`」逐个匹配，值里嵌套的键与带引号的 JSON 键同样处理，引号值允许反斜杠转义；Authorization、Cookie 一直屏蔽到末尾）后的值、JWT、邮箱地址、手机号与单引号字面量（驱动回显的数据值，如 `Duplicate entry '…'`；`key`、`column`、`table`、`database` 后面的标识符保留），最多 300 个字符；正则都用占有式量词与反向断言，长串匹配是线性时间。这是尽力而为的启发式，不保证无泄漏：没有引号、带空格的值只屏蔽第一个词，双引号里的数据值不屏蔽，pass、session 等子串会多屏蔽无关键的值。栈只有位置，不带局部变量与源码行。Java 把异常消息、根因与栈原样写进错误日志和应用日志。单测全用合成占位值（`tests/framework/test_safe_exception.py`）。
- 日志故障隔离：访问日志、错误日志在组装或入队时出错只记应用日志（同一安全投影），业务响应、「系统异常」响应与原异常照常返回（`test_apilog.py::test_log_assembly_failure_keeps_business_response`、`test_log_enqueue_failure_keeps_business_response`，用 caplog 断言应用日志里只有屏蔽后的值）。Java `ApiAccessLogFilter#createApiAccessLog`、`GlobalExceptionHandler#createExceptionLog` 同样捕获 Throwable 只打日志，响应结果相同；差异是 Java 的这条应用日志带整条日志对象的 JSON 与原始异常，这里只记方法、路径与安全投影。
- 请求参数的脱敏键与业务读取一致：参数表里的 `name[]`（`Params.all` 在 `name` 缺失时回退读取，同 Spring）在 `name` 是敏感键时一并删除（如 `refreshToken[]`），Java `MapUtil.removeAny` 只删完全同名的键（有意多删）。JSON 请求体与 Jackson 探针数据不受影响。
- PUT、PATCH、DELETE 的 `application/x-www-form-urlencoded` 表单体按 Spring Boot 默认启用的 FormContentFilter 读成参数（如 `/infra/api-error-log/update-status` 的 `processStatus` 放在表单里），与查询串合并：参数名与同名的值都是查询串在前（`FormContentRequestWrapper#getParameterNames`、`getParameterValues`，spring-web 6.2.19 字节码核对）；按 Content-Type 的 charset 解码（没有时按 Spring Boot 强制的请求编码 UTF-8；POST 由 Tomcat 一律按 UTF-8），各段按 `FormHttpMessageConverter` 去首尾空白、丢弃空段。差异：Python 不认识的 charset 按 UTF-8 解码，Java 在过滤器里抛异常；没有 `=` 的段 Java 记为 null 值（绑定按缺参，日志里为 `null`），这里不取；非法百分号编码 Java 在过滤器里抛异常，这里按替换字符解码；Java 不限表单长度，这里沿用 POST 的 2 MiB 上限保护内存，超过时没有表单参数。
- 未实现：两张表的 `export-excel`；`trace_id` 取空串（未接入链路追踪，同 Go）。
- `Double.toString` 按最短十进制表示，JDK 17 个别值不是最短（如 `1e23` 输出 `9.999999999999999E22`，Python 与 Go 输出 `1.0E23`）。

Infra 文件配置、存储与文件管理（已实现并验证，做法与 Go 参照第 13 节「P1-B 文件」收敛，另注明与 Go 不同处）：

- S3、FTP、SFTP 首版没有客户端：这些配置下的上传、下载、删除、测试上传返回系统异常，Java 实际读写对应存储；配置的增删改查与 Java 一致。未验收，补实现前不声明支持。预签名上传（`/infra/file/presigned-url`）先做文件名、目录与类型校验，再一律按系统异常（Java DB、LOCAL 的 `presignPutUrl` 同样抛 `UnsupportedOperationException`）。
- 不实现 Java 的文件客户端缓存（`LoadingCache` 与 `FileClientFactoryImpl` 里建好的客户端），每次查库建客户端：改配置、换主配置后立即生效；删除用过的配置后，该配置下文件的下载、删除立即按系统异常、记录保留（Java 本进程用过的配置删除后仍能读写，直到重启）。
- 设为主配置、单删、批删在 READ COMMITTED 事务里先按编号顺序锁住全部未删除的配置行，在锁内判断目标是否存在、是否主配置，三者串行，始终恰好一条主配置；事务外的存在性校验照旧先做，错误码与顺序不变（Java 切换时目标被并发删除会让所有配置都不是主配置，删除时目标被并发设为主配置会删掉主配置）。
- DB 存储器的上传先读完内容，再在同一事务里插入内容行与文件记录，登记失败时不留内容行；单删、批删的记录与 DB 内容行在同一事务里逻辑删除（Java 分开提交）。LOCAL 的磁盘内容与记录跨资源：上传先发布到磁盘再登记，登记失败时新内容留在磁盘上（与 Java 相同）；删除在记录逻辑删除之后、提交之前删磁盘文件，删磁盘失败时记录回滚。批删先按编号顺序校验全部文件（路径、配置、能取得存储器）再删除，任一不通过时什么都不删（Java 已删掉之前文件的存储内容）。测试上传照 Java 只写内容、不登记。
- 逻辑删除照 MyBatis-Plus 3.5.18：文件配置、文件记录按编号删除写 `updater`、`update_time`；DB 内容行按配置与路径条件删除（`FileContentMapper#deleteByConfigIdAndPath` 的 `delete(Wrapper)`）只改 `deleted`，`updater` 不变，`update_time` 由列定义的 `ON UPDATE CURRENT_TIMESTAMP` 刷新。与 Java 相同，Go 参照三处都只改 `deleted`。
- LOCAL 上传先完整写入同目录的临时文件（`.upload.{16 位十六进制}.tmp`，长度固定，写满 255 字节的文件名同样能上传）再改名替换，写入或改名失败时删掉临时文件、原有内容不变（Java `FileUtil.writeFromStream` 直接截断原文件再写）。`basePath` 之下逐级用目录描述符打开、带 `O_NOFOLLOW`，任何一级是符号链接都按系统异常拒绝，删除只删链接本身（比 Go `os.Root` 更严：Go 允许不走出 `basePath` 的符号链接；macOS 对指向目录的链接返回 ENOTDIR，统一按符号链接报错）。`basePath` 本身可以是符号链接。读取时只有不存在、某一级是普通文件、不是普通文件（目录、命名管道等，按打开后的句柄判断，打开不阻塞）返回 404，其它错误（如没有权限）按系统异常；Java 用 `File#isFile`，取不到状态也当不存在。
- 文件登记的 URL 带 `?` 时按 Go `net/url.Parse` 的语义去掉查询串、用户信息与锚点（同 Go 参照）；无法解析时（控制字符、不合法的 `%` 转义、端口不是数字、主机含空格、未闭合的 IPv6 方括号等）按系统异常，消息固定为「文件 URL 无法解析」、不带原地址。Java hutool `UrlBuilder` 不抛异常，`MalformedURLException` 时退回 `file:` 加工作目录的地址（实跑见 Go 参照 `output/go/file-url-probe/`）。没有协议的相对地址与 Go 一样拼在进程工作目录后成为 `file:` 地址。
- 存储配置有多处约束同时不满足时按字段声明顺序取第一条（S3 的七牛域名检查排最后），Java Hibernate Validator 的顺序不固定。`config` 里的字段值是 JSON 对象或数组、目标字段是字符串时输出紧凑 JSON（键按请求里的顺序）；hutool `toString` 的键顺序与数字格式边角没有逐一对照（字符串、整数、小数、布尔的转换已按实跑 39 条对照）。
- 下载 `/admin-api/infra/file/{configId}/get`（`get` 之后没有 `/`）与 Java 一样匹配 `/get/**`，路径为空按系统异常；路径放行不限方法，匿名的 POST 等到达下载路径时与 Java 一样返回 405（`RouteGroup.is_permit_all_path`，`errors._unmatched`）。Go 参照这两处分别返回 401。
- HEAD 由下载处理器处理，只读取头部（识别类型所需的字节）后返回与 GET 相同的 `Content-Type`、`Content-Disposition` 等响应头，不读其余内容、不带 `Content-Length`；Tomcat HEAD 是否给出 `Content-Length` 没有实跑。GET 流式输出，不设 `Content-Length`、不支持 Range。下载响应的 `Content-Type` 只写识别出的类型，不带 charset；Java 经 Tomcat 输出时是否追加 charset 没有实跑核对。
- 下载路径不经过 Spring Security `StrictHttpFirewall`：Java 在进入控制器前拒绝含 `..` 段、`//`、编码的 `/`、`\`、`%`、`;` 等的请求，这里按解码后的路径校验（多数返回「文件路径不正确」或 404），没有逐项对照 Java 的拒绝响应（同 Go）。
- multipart 里有多个 `file` 部件时取第一个（Java 数据绑定按多文件处理）。解析失败时一律没有请求体参数（Java 在文本字段合计超过 `maxPostSize` 时保留已加入的字段）；顶层 Content-Type 是其它 `multipart/*` 时不解析；boundary 按 Go `mime.ParseMediaType` 的严格语法取（Tomcat 的逗号分隔、重复参数取后一个不模拟）；`Content-Disposition` 的 RFC 2231、RFC 2047 解码只支持 UTF-8、ISO-8859-1、US-ASCII，其它字符集（如 GBK）保留原值（同 Go）。
- 上传路径里的日期按 `YUDAO_TIME_ZONE`，Java 按 JVM 默认时区；两边按同一时区部署时相同。

System 通知公告与站内信（已实现并验证，规则同 Go 参照 `internal/system/notice`、`internal/system/notify`）：

- 站内信模板按编码取时每次查库（Java `getNotifyTemplateByCodeFromCache` 经 Redis 缓存 `notify_template`，修改、删除清空整个缓存），经接口读写的结果相同；Python 不读写这个缓存键，同库的 Java 实例改了模板后自己清缓存。
- 模板编码查重与发送时按编码取模板照 Java `selectOne`：库里同编码有多行未删除的模板时按系统异常、不写库（Go 参照查重取主键最小的一行）。
- 发送时 `templateParams` 的读取、写库与响应照 Jackson 2.21.4 + yudao ObjectMapper（`framework/json_value`，NotifyProbe 55 条实跑）：重复的键保留第一次出现的位置、取最后的值；超出 JS 安全整数范围的 Long 写成字符串，BigInteger 照写数字；小数按 Java `Double#toString`，`1e23` 这类 JDK 17 不是最短十进制的值与 Java 不同（同第 13 节 API 日志一条）。内容按 hutool `StrUtil.format` 依次替换，值为 null 的键跳过。
- 历史或导入的 `params` 列按 Jackson `List<String>` 读取：数字取原文、布尔转文本、null 成员保留（发送时报「模板参数(null)缺失」），成员是对象或数组时按系统异常；只读第一个根值，其后的内容忽略。
- `get-unread-list` 的 `size` 按 Spring 6.2.19 `defaultValue = "10"` 的实跑规则（`web.params.default_int`，同 Go `Params.DefaultInt`）；负数按系统异常，0 返回空列表。`update-read` 的 `ids=`（空集合）按系统异常（Java 生成 `IN ()`）。
- 公告推送 `/system/notice/push` 同 Go 参照第 9 节：先查公告（不存在按系统异常），再判 `transport`（缺参或空串为 WEBSOCKET，区分大小写，其它值 400）；内容按 NoticeDO 的 Jackson 属性顺序，发给请求租户的全部在线管理员；不开事务。

Infra Redis 监控（已实现并验证，规则同 Go 参照 `internal/infra/redis`）：

- INFO、INFO commandstats 的原文按 `framework.javaprops` 解析，`info` 的键序与 Java 的 `Properties` 序列化一致；`dbSize`、`calls`、`usec` 是 Long（超出 JS 安全整数范围写字符串）。统计值取不到或不是整数时按系统异常（Java `NumberFormatException`）；`Long#valueOf` 只认 ASCII 数字（Java 还接受其它文字的数字，Redis 的统计不会出现）。
- redis-py 按严格 UTF-8 解码 INFO 原文，遇到非法字节按系统异常（Lettuce 替换为 U+FFFD）；Redis 的 INFO 是 ASCII，不涉及。

Infra WebSocket 的差异（规则同 Go 参照 `framework/websocket`，Go 第 13 节「WebSocket 与公告推送的差异」中与库无关的几条同样适用：`Allow` 固定为 `GET,CONNECT`，同一会话串行发送、单次超过 5 秒或失败时断开、没有 100 KB 缓冲上限，停机 1001 不带原因，会话编号从 0 递增的十六进制只出现在日志里，发送成功只按 DEBUG 记类型与事件编号）：

- 文本消息超过 64 KiB（UTF-8 字节，`ws_max_size`）时由 Uvicorn 以 1009 关闭，原因是 Uvicorn 的「Message exceeds the maximum size (65536 bytes)」；64 KiB 之内按 UTF-16 码元数判断，超过 8192 时与 Tomcat 一样带原因关闭。无效 UTF-8 由 wsproto 以 1007 关闭，原因是 Python 解码错误的文本（Go 为 Tomcat 的文案）。
- 通过 Spring 前置校验后由 wsproto 完成握手：Key 只要求存在、不校验格式（同 Tomcat）。同名握手头出现多次时前置校验取第一个值、wsproto 取最后一个，两者不一致时由 wsproto 拒绝（400 或 426，带 wsproto 的文案），Spring 的取值规则没有逐项对照。
- permessage-deflate 由 wsproto 协商，参数没有与 Tomcat 逐项对照，只影响帧的压缩方式。
- 连接建立后不再复核凭据（同 Java）：登出、禁用、令牌失效后已建立的 WebSocket 会话保持到断开；SSE 只在心跳时按登录令牌的过期时间发 `close` TOKEN_INVALID（同 Java）。第 9 节「推送」原计划照 Rust 定期复核，未实现，见下面「已选定、待实现」。

Infra SSE 的差异：规则同 Go 参照 `framework/sse`，Go 第 13 节「SSE 的差异」各条同样适用（客户端断开时由 ASGI 的 `http.disconnect` 立即移除连接，写出限时为发送超时，只登记 GET，`path`、`sender-type` 不可配置、时长用 Go 写法或毫秒整数，先注册、持发送锁写出响应头与 connected）。

System 地区与 IP：规则与样本同 Go 参照（Go 第 13 节「地区与 IP 的差异」同样适用：用户 App 的地区树不登记；IPv6 按不合法、系统异常；IP 的 196 条输入与 Java 库级实跑逐条一致，未经 Java 服务的 HTTP 层对照）。

Infra 数据源配置的差异（Go 第 13 节「数据源配置的差异」各条同样适用：只认 MySQL、PostgreSQL 两种地址，其它一律 1_001_007_001；超时 5 秒；JDBC 地址的解析范围；主库只展示白名单参数；密钥长度不对时启动失败）。Python 自己的几处：

- MySQL 的 `sslMode`（`useSSL`）：DISABLED 明文；PREFERRED（默认）先以 TLS 连接、不校验证书，失败再以明文重试（asyncmy 带上 TLS 后不会自己退回明文）；REQUIRED 用 TLS、不校验证书；VERIFY_CA 校验证书链；VERIFY_IDENTITY 再校验主机名。证书用系统信任库，`trustCertificateKeyStoreUrl` 等参数不转换。只有明文连接实跑（E2E 用 `useSSL=false` 与 `sslMode=DISABLED`）。
- PostgreSQL 的 `sslmode` 原样交给 asyncpg（`ssl=true` 时为 verify-full），`currentSchema`、`ApplicationName` 作为启动参数；能连上的情形在 `run.sh --db postgresql` 的本轮库上实跑（`sslmode=disable`、`currentSchema=public`），TLS 没有实跑。
- JDBC 库名与查询串里不合法的 `%` 转义、查询串里的 `;` 按无法连接处理（同 Go `url.ParseQuery`、`PathUnescape`），库名解出的不是合法 UTF-8 时同样按无法连接。

System OAuth2 管理的差异：

- PostgreSQL 的 OAuth2 令牌序列（与 Java 相同，记录切换步骤）：Java 9be291b 的 `OAuth2RefreshTokenDO` 与 `OAuth2AccessTokenDO` 都是 `@KeySequence("system_oauth2_access_token_seq")`，Python 照此让刷新令牌取访问令牌序列（`db.SEQUENCE_OVERRIDES`，同 Go 参照）。修订前按表名取 `system_oauth2_refresh_token_seq`，库里有 Java 写入的刷新令牌时，下一个编号与已有主键冲突（23505 `pk_system_oauth2_refresh_token`，登录整笔回滚）。修订前的 Python（或 Go、.NET 修订前的版本）写过刷新令牌的库，刷新令牌编号可能超过访问令牌序列，部署修订版前在停服或无签发时执行一次（服务启动时不改库，根 SQL 不改；只前移、不回退，Java 写入的库执行也无害；用三参数 `setval`：两张表都没有达到 `last_value` 的编号时保留序列原来的 `is_called`，未取过号的空库下一个编号仍是 1，不跳号，否则推到已用的最大编号并标记已取）：
  `SELECT setval('system_oauth2_access_token_seq', GREATEST(s.last_value, m.id), s.is_called OR m.id >= s.last_value) FROM system_oauth2_access_token_seq s, (SELECT GREATEST((SELECT COALESCE(MAX(id), 0) FROM system_oauth2_refresh_token), (SELECT COALESCE(MAX(id), 0) FROM system_oauth2_access_token)) AS id) m;`
  切换的前提：「停服或无签发」指所有会写这两张表的进程都已停止签发，包括仍在运行的修订前 Python 实例、按表名取刷新序列的其它语言旧版本和运维脚本；它们停下之后再执行上面的语句，之后只启动修订版。默认序列（根 SQL 的 `CACHE 1`）下语句在静止数据上重复执行结果相同，这一点与正向切换都在真库验证过（下面的 E2E，以及 5c0fb7a 的独立升级验收）。部署若把序列改成 `CACHE` 大于 1，已缓存号段的旧连接在 `setval` 之后仍会先用完旧号段，须让这些连接全部退出（重启所有连上该库的进程）后再恢复签发；这是部署前提，没有实测。上线后回切到按表名取 `system_oauth2_refresh_token_seq` 的旧版本时，修订版写入的刷新令牌编号来自访问令牌序列，旧的刷新序列可能落后于表里已有的主键：同样先停下所有签发，执行
  `SELECT setval('system_oauth2_refresh_token_seq', GREATEST(s.last_value, m.id), s.is_called OR m.id >= s.last_value) FROM system_oauth2_refresh_token_seq s, (SELECT COALESCE(MAX(id), 0) AS id FROM system_oauth2_refresh_token) m;`
  再启动旧版本（访问令牌两版都取 `system_oauth2_access_token_seq`，不用处理）；E2E 按旧版本的取号方式（`nextval` 刷新序列直接插入）验证了这条语句的对齐与重复执行，没有运行真实的旧版本进程。签发前已提交的动作不随签发失败回滚，漏跑升级语句导致签发失败、补跑语句之后：注册已建好的账号直接用注册的账号密码登录（再次注册报 1_002_003_000 用户账号已经存在）；短信登录已核销的验证码要重新获取；扫码登录已领取的二维码要重新生成并扫码；密码登录时已绑定的社交账号保持绑定，直接再登录。修订前的两参数写法（`setval(序列, GREATEST(last_value, …))`）在未取过号的空库上把序列标记为已取，第一个编号从 2 开始；三参数写法在 E2E 里换到临时序列与表上验证（空库下一个 1、已有 1 时 2、已取到 5 且最大 3 时 6、最大 9 时 10，两参数对照在空库得 2）。
  HTTP E2E `test_oauth2_token_sequence.py`（沿用 `e2e/go`）在 PostgreSQL 上覆盖 Java 写入的旧行、修订前 Family 写入的旧行（未初始化时登录回滚、初始化后签发与刷新成功）与访问令牌冲突时刷新令牌一并回滚、回切前对齐旧刷新序列、两条语句对未取过号的空序列不跳号，MySQL 上覆盖已有令牌行后的签发与刷新。
- OAuth2 客户端（与租户 `websites`）请求体里 `List<String>` 的数字成员：Jackson 取输入原文，Python 取解析后的值的文本，整数相同，小数与指数写法可能不同（`1e5` 得到 `1E+5`，`-0` 得到 `0`）。经前端提交的总是字符串，没有为此单独解析。

System 社交登录的差异：Go 第 13 节「社交登录与 OAuth2 管理端的差异」各条同样适用（不保存令牌、授权码与 state，接续记录代替 Java 按 type + code + state 的查库，state 一次性且绑定租户、用户类型、平台与社交客户端，授权码与 state 限 256 个字符，平台错误只给本地文案与错误码、不跟随重定向、不走代理环境变量，绑定时锁定用户并校验不存在与停用，API 日志不记授权码、state 与密钥，昵称、头像按列宽截断，客户端每次查库）。Python 自己的几处：

- 查重与 Java 一样走 selectOne：同租户同平台同用户类型的社交客户端、同 type + openid 的社交用户、同用户类型 + 社交用户的绑定有多行时按系统异常（社交授权跳转、社交登录、绑定、创建与修改社交客户端、解绑都如此），不写库；Go 参照在社交客户端查重、社交用户的保存与解绑处取编号最小的一行。
- 传输错误的固定分类按 Python 的异常类型给出（超时、证书校验失败、TLS 握手失败、域名解析失败、连接被拒绝、连接被关闭、连接失败、请求失败），与 Go 的分类名不完全相同，都不带地址与底层错误文本。

System 邮件的差异：Go 第 13 节「邮件的差异」各条同样适用（账号、模板不缓存；每步限时、整次 10 分钟上限、QUIT 最多等 5 秒、停机 10 秒后取消；TLS 校验证书链与主机名；`send_exception` 只记「SMTP 阶段 + 归一化原因 + 应答码」，同 Go 的文案；只实现 LOGIN、PLAIN；Message-ID 为 `<32 位十六进制@本机名>`；编码字一律 B 编码，折行位置按 Java 实跑；正文的 Jsoup 处理与 Jsoup 1.24.1 实跑逐字节一致）。Python 自己的几处：

- EHLO 的扩展名按大写折叠后匹配（同 JavaMail，服务端写成小写 `auth` 时照常认证；Go 参照的 `net/smtp` 不折叠）。PLAIN 被要求继续应答时直接断开连接（同 Java；Go 先回 `*` 再 QUIT），都不投递。
- 停机取消后台发送用 asyncio 任务取消，取消原因不写进日志（日志保持 INIT，同 Go）；发送成功后的写库不随取消中断。
- 邮件头宽度按字符计：编码之后的邮件头只有 ASCII，只有不需要编码的非 ASCII 发件地址（`@Email` 允许）与 Go 按字节计的折行位置不同。
- Jsoup 移植（`jsoup.py`）按码点处理，Java 按 UTF-16：孤立代理项在文本与属性里写成 `&#x..;`、相邻的高低代理合成一个字符（同 Java）；`script`/`style` 原文与注释里保持原样，发送时按 `?` 编码。

System 短信的差异：Go 第 13 节「短信的差异」各条同样适用（不缓存渠道客户端与模板；验证码范围默认 6 位、启动时校验；验证码绑定签发租户，租户为 0 的旧行不通过；同一手机号并发签发只有一个成功；短信日志不存认证验证码、读出时遮蔽旧日志，API 日志不记 `sms-login`、`reset-password` 的 `code`；回调只更新该渠道的日志，日志的渠道编码取实际渠道；回调不验签）。Python 自己的几处：

- 同一手机号签发的互斥用数据库命名锁（`Database.locked_transaction`，命名空间 `sms_code_send`、键为手机号：MySQL `GET_LOCK(锁名, 0)` 在提交后才释放，锁名在服务端按 `CONCAT('yudao:sms_code_send:', SHA1(CONCAT(COALESCE(DATABASE(), ''), ':', 手机号)))` 拼出，与 PHP、Node.js 相同，共用一台 MySQL 的不同应用库互不误判、本库同一手机号仍互斥；PostgreSQL `pg_try_advisory_xact_lock`，咨询锁本身按库区分，键沿用 b90cf6d 的名称 `sms_code_send_lock:{手机号}` 的 SHA-256 前 8 字节），查最新记录、发送间隔与当日条数的判断、插入在这个锁的同一事务与连接里，没有租期；事务固定 READ COMMITTED（MySQL 默认 REPEATABLE READ、部署把 PostgreSQL 默认级别调高时，拿到锁之后的查询可能看不到上一个持有者刚提交的验证码；支持的部署不需要改数据库默认隔离级别）；Go 参照用 10 秒的 Redis 锁，事务慢过租期时会失去互斥（2026-12-14 四路复核的共同问题 1）。持锁连接断开时插入回滚、锁同时释放；MySQL 释放锁失败时作废连接、不覆盖已提交的签发结果。没拿到锁照旧按发送过快（1_002_014_005）。签发事务确认提交后立即把整个发送（查模板与渠道、写发送日志、启动后台发送）交给 `PostCommitTasks`：之后在释放命名锁、归还连接或发送准备时请求被取消，发送照常执行且只执行一次，提交前取消则回滚、不发送；请求没被取消时等发送准备结束，模板、渠道、手机号的错误照常返回（Java 同步执行，没有取消）。提交本身被取消时结果不确定，按未提交处理、不发送（验证码可能已写入，重试受发送间隔约束）。混版切换（新旧版本共用同一个业务库同时签发）按前代与数据库分别看（各前代的锁：b90cf6d 的 MySQL 锁名是原样的 `sms_code_send_lock:手机号`，只在超过 64 个字符时换成 `yudao:` + SHA-256 摘要，合法手机号远不到；b90cf6d 的 PostgreSQL 键是 `sms_code_send_lock:手机号` 的 SHA-256 前 8 字节；115d495 的 MySQL 锁名与本版是同一个带库名的 SHA-1 表达式，PostgreSQL 键取 `sms_code_send:手机号`，与本版不同）：
  | 前代 → 本版 | MySQL | PostgreSQL |
  | --- | --- | --- |
  | b90cf6d | 两把不同的锁，不能并存：先排空旧实例的签发再启动本版 | 同一把锁，可以短时并存（交叉签发仍互斥） |
  | 115d495 | 同一把锁，可以短时并存 | 两把不同的锁，不能并存：先排空旧实例的签发再启动本版 |
  「不能并存」时两版可能各自依据同一条旧记录写入，排空指停止同一业务库上所有该前代实例的签发（停止旧实例或摘流量并等在途请求结束）；旧事务结束后本版在两种库上都照常取锁。依据：独立验收用两个前代提交里实际的 `locked_transaction` 与本版在两条真连接上配对（MySQL 8.4.13、PostgreSQL 17.12，`test/python/cb28268-前代共锁与切换回退独立核对.md`）；仓内 `test_db_dialect.py` 把两个前代对同一手机号的锁名与键写成字面量（用各自提交的原函数算出，不随当前哈希函数变化），`test_sms_code_lock.py` 按 b90cf6d 的公式独立计算 PostgreSQL 键持锁验证本版拒绝、释放后照常签发，MySQL 核对服务端拼出的锁名。首发是单进程单 worker（第 1 节），按停旧启新部署时满足排空条件。
- 后台发送用 asyncio 任务，异常只记异常类型（不带原文，可能含手机号与参数）；停机时到上限取消仍在发送的（Go 只等待不取消），已发出的结果照常写回。
- 渠道请求超过 2 分钟按发送出错记 `EXCEPTION`，原因为 `TimeoutError`（Go 为 context 超时的文案）。
- 渠道请求用 httpx（连接 10 秒、整体 30 秒、不跟随重定向、响应上限 8 MiB，同 Go）。httpx 读代理时在 macOS 上还会读系统代理设置、且不自动绕过 127.0.0.1（Linux 上只读环境变量，同 Go）；单测用 `NO_PROXY=*` 固定。
- 回调报文里的 Java `LocalDateTime` 超出 Python datetime 的 1–9999 年时：阿里云、腾讯云的回执时间为空，华为云、七牛云按 `DateTimeException` 处理（文案是 Python 自己的说明）；纳秒截到微秒。数字按 Java 的 UTF-16 码元判断，增补平面的数字不算数字（同 Java，Go 参照接受）。

Infra 代码生成的差异：Go 第 13 节「代码生成（表定义管理）的差异」的前三条同样适用（只读 MySQL、PostgreSQL 的表结构；导入的表结构在事务开始前全部读取，读取失败的错误在该表的位置报出，事务只写本库；`tableNames` 含 null 成员按系统异常）。Python 自己的几处：

- 修改请求的 `table`、`columns` 按文档顺序逐次出现绑定（`body.iter_object`），同时有类型错误时报先出现的那个（同 Jackson；Go 参照固定先 `table`）；顶层重复出现时前一次的类型错误先报出，后一次覆盖前一次、为 null 时重置为 null（同 Jackson 的流式反序列化）。`columns` 的 null 成员同 Java 9be291b8：`@Valid` 跳过，绑定后先过权限、表存在性（子表模板再过主表存在性，关联字段查找先遇到 null 成员时按 `CollUtil.findOne` 的 NPE 为系统异常），之后随 `BeanUtils.toBean` 与 `convertList` 的非空过滤跳过，其余照常更新并成功（此前按系统异常，同 Go）。
- 导入、同步的表名同 Java `addInclude` 按逗号拆开（去掉空段），任一名字与表名忽略大小写相等即匹配（同 `String#equalsIgnoreCase`：UTF-16 长度相同且逐字符按 Java 17 `Character` 的单码点映射先比大写、再比大写转小写，`…_I` 能匹配 `…_ı` 与 `…_i`、`…_İ` 能匹配 `…_i`、`ß` 与 `ẞ` 相等而与 `SS` 不等；此前按 Python `str.lower()` 整串比较，这几处判为不等。生成用到的 hutool `equalsIgnoreCase`、`endWithIgnoreCase`、`upperFirst`、`lowerFirst` 同用这套映射，与 Python 3.12 的差异按 corretto 17.0.17 对全部码位实测导出的映射表核对，见 `tests/infra/codegen/fixtures/java17-character-case.tsv`），多张匹配时取排序后的第一张；有意差异：不把用户提交的名字当正则全匹配（Java `tableNameMatches` 的正则分支在本进程的事件循环上执行，回溯开销高的模式会阻塞所有请求；字面比较的成本与表数、名字数成正比），空串与只有逗号按导入的表不存在（Java 空串不加 include、取排除系统表后排序的第一张表，只有逗号时不加任何过滤）；名字前后的空白不去掉（同 Java）。固定的排除规则 `EXCLUDE_TABLES` 仍按正则（配置在代码里）。
- 同步在写事务外读取表结构（编号 0 的主库与外部数据源都不在持锁期间占用连接），写事务（READ COMMITTED）里先 `SELECT … FOR UPDATE` 锁住活动的父表定义行并重新核对：读取期间被删除时报表定义不存在、不写字段；表名或数据源被修改时本次不写入，按新定义重读（最多 3 次，仍在变化时按系统异常）。按旧表名或旧数据源读取失败（连不上、表不存在、注释为空等）时同样先锁住复核，表定义已删除报表定义不存在、已改名或换数据源按新定义重读，未变才报这次读取的错误（此前直接报旧来源的错误）。删除、批量删除（编号升序）、修改按同一顺序先锁父表定义行，同一表定义的同步与删除、并发同步在锁上串行，已删除的表不留下活动字段、不产生重复字段。Java 没有这把锁（同步与删除并发时可能给已删除的表留下活动字段）。
- 同步后用旧编辑页保存（与 Java 相同，不改）：同步把有变化的字段删除重建（已有字段每次都判为修改，编号全换），之后用同步前打开的编辑页保存时，子表关联字段 `subJoinColumnId` 只在请求的 `columns` 里查找（Java `updateCodegen` 的 `CollUtil.findOne(updateReqVO.getColumns(), …)`，不查库里的活动字段），旧编号在请求里，校验通过；表与字段按 `updateById` 更新，带 `deleted = 0` 条件（MyBatis-Plus `@TableLogic`），旧编号的字段已逻辑删除、更新 0 行不报错。结果是返回成功、`sub_join_column_id` 保留旧编号、活动字段的修改没有生效，之后生成主表时按子表的字段不存在（1_001_004_011）报错；重新打开编辑页再保存即可。Java 侧是按 9be291b8 源码推断，没有起 Java 实跑同一流程；Python 的行为由 `test_infra_codegen_consistency.py` 在两种库上实测。
- PostgreSQL 主键列按主键约束的 `pg_constraint.conkey`（同 pgjdbc 42.7.14 `getPrimaryKeys`），主键索引 `INCLUDE` 的附带列不算主键（此前按 `pg_index.indkey`，附带列被当成主键，影响普通字段的默认主键标识与生成代码）。
- 预览与下载的取舍同 Go 第 13 节同名一节的后四条（只支持 Vue3 Element Plus 与 ONE、SUB，其它在校验之后 501；SQL 与 Vue 逐字节一致，ZIP 的压缩字节与时间戳不同；Java 的 `yudao.codegen` 配置按 `application.yaml` 固定，不生成导出 Excel），后端生成 Python 而不是 Java：Long 为 int（Int64），Integer、Short、Byte 为 int（Int32），Boolean 为 bool（库里 `Bit`），LocalDateTime、Date 为 datetime（响应毫秒时间戳），LocalDate（原生 DATE）为 date、库里 `Date`、响应 `[年,月,日]`（同 Java 9be291b8 开着芋道 Jackson 配置时在上海与 UTC 下的详情、分页），LocalTime（原生 TIME）为 time、库里 `Time`（MySQL 驱动读出的 timedelta 由 SQLAlchemy 换成 time）、响应 `[时,分]`、秒或纳秒非 0 时加秒、纳秒（jsr310 LocalTimeSerializer），请求体两者按 jsr310 反序列化器（Jackson 2.21.4 实跑：ISO 字符串先 trim、`[年,月,日]` 与 `[时,分(,秒(,纳秒))]` 数组、LocalDate 的整数按 epoch 天数，写法不符报「请求参数类型错误:原值」，布尔、小数等报「请求参数类型错误:字段」）；BigDecimal 请求在绑定时转 Decimal（`JavaDecimal`：数字按原文；字符串 trim 后为空或为 `null` 时为 null，再过 `@NotNull`，同 Java 9be291b8 生成的 saveReqVO 经 MockMvc 实跑的 90 条（`tests/framework/fixtures/decimal_notnull_java_probe.tsv`）：缺省、null、空白、`"null"` 报「请求参数不正确:xx不能为空」，`"NULL"`、`"abc"` 等不是十进制写法时报「请求参数类型错误:trim 后的原文」，布尔、数组、对象报「请求参数类型错误:字段」；此前按字符串读入、写库前才转换，必填字段的空白通过校验后成为 None 被丢掉，新增按库的 NOT NULL 失败。已知差异：Java 的 Double、Float 接受 `"NaN"`、`"Infinity"`，这里按类型错误；多个必填字段同时为 null 时 Java 报哪一个不固定），响应按 `BigDecimal#toString` 原样输出 JSON 数字（`12.30` 保留末尾零，不经浮点；共用编码器此前把 Decimal 转成 float）；Double、Float 写入同 BigDecimal、响应为 float；集合存 JSON 数组文本（Long、Integer 集合的请求按 `Int64List`，String 集合按 `NullableStringList`，null 成员原位保留，同 Java 的 `List<String>`；此前按系统异常）；主键固定 Long，非日期字段的 BETWEEN 按等于。生成的 Python 过 ruff（不查行宽：注释与文案随表定义变长）、ruff format 与 mypy strict。
- 生成物的分页条件按 Java pageReqVO 的绑定：BETWEEN 的 LocalDateTime、LocalDate、LocalTime 数组带 `@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")`，LocalDate 取日期、LocalTime 取时间，失败时回退 ISO 写法（Spring 6.2.19 实跑）；非 BETWEEN 的三种时间字段没有 `@DateTimeFormat`，只认 ISO（`yyyy-MM-dd`、`HH:mm[:ss]`、`yyyy-MM-ddTHH:mm[:ss]`，`2000-01-02 03:04:05` 按「请求参数不正确」，同 Java；此前把原文直接交给列类型，绑定时报系统异常）；Spring 随服务端 Locale 变化的本地化短写法（zh-CN 的 `2000/1/2` 等）不支持。BigDecimal 条件去掉全部空白、为空时为 null（Vue 清空输入框时不再报类型错误），失败文案取 `new BigDecimal` 的常见几种（首个非法字符、多个小数点、没有数字）；Double、Float 条件的失败文案按 `Double#valueOf` 的 `For input string`，未单独实跑，`1.5d`、`NaN`、十六进制等 Java 能读的写法按失败。
- 生成物的主键与表结构：主键取表定义标记的主键列（属性名不是 `id` 时请求与响应按该属性名，PostgreSQL 新增经 `insert_returning_id(…, pk=主键列)` 取 `<表名>_seq`；公共方法默认 `pk="id"`，原有调用不变）。BaseDO 与租户的列只在表里有同名列时生成：没有 `tenant_id` 的表不按租户过滤、新增不写租户（相当于 Java 把表配进 `yudao.tenant.ignore-tables`；Java 生成的 DO 固定继承 BaseDO、多租户拦截器默认给所有表加条件，这类表在 Java 上需另行配置），没有 `deleted` 的表物理删除（Java `@TableLogic` 要求该列），审计列只写表里有的（没有任何可写列的修改不发 UPDATE）。Vue3 列表的 `row-key`、编辑、删除与多选取主键的属性名（Java 模板写死 `id`，主键属性不是 `id` 的表在 Java 上同样取不到；`id` 主键的表与 Java 逐字节相同），详情与删除的请求参数仍是 `id`（同 Java 控制器 `@RequestParam("id")`）。以下划线开头的 Java 属性名生成去掉前导下划线的 Python 属性加显式别名（Pydantic 把前导下划线当私有属性），重名时加下划线后缀。模块名、业务名是 Python 关键字时包路径加下划线后缀（`import` → `import_`），业务名为空时取类名的下划线写法，Python 文件的路径与导入一致，前端路径同 Java 不变（此前预览按语法错误报系统异常）。PostgreSQL 的 `timestamptz`、`timetz` 与 `bit(n)` 布尔列没有专门处理（元数据分别识别为 LocalDateTime、LocalTime 与 Boolean，生成物按无时区时间与 boolean 读写），不在支持范围。
- 生成物的接入（`__init__.py` 写明）：包整体放在 `app/<模块>/<业务>/`，repository、service、router 从本包的 `models` 导入表与转换函数（此前说明要把表移出 `models.py`，与生成的导入矛盾）；在 `main.py` 向管理后台路由组登记 `router.register`，同时用 `app.framework.apilog.routes.register_routes(router.API_ROUTES)` 登记六个接口的 Java 元数据（`@Tag`、`@Operation`，否则访问日志没有模块与操作名、`test_every_registered_route_has_java_metadata` 不通过）；用户 App 场景本仓库没有 `/app-api` 路由组，需先新建。生成的 Vue3 页面、API 与菜单 SQL 仍带导出按钮、`exportXxx` 请求与 `export` 权限（与 Java 模板相同），Python 不生成 `/export-excel`，router.py 写明 Excel 阶段补齐前该操作不可用、部署时隐藏按钮或不分配 export 权限；验收不把导出计为通过。
- PostgreSQL 菜单 SQL 的部署前提（与 Java 相同，不改模板与根 SQL）：`sql/sql.sql` 的 PostgreSQL 分支省略 `system_menu.id`、父菜单编号取 `lastval()`，与 Java 9be291b8 `sql.vm` 的输出逐字节相同（56 组摘要对照）；根 SQL 的 `system_menu.id` 没有默认值、`system_menu_seq` 单独存在，原样执行在第一条 INSERT 报 23502（not-null）并整块回滚，Java 产物同样不能直接执行（Go 第 13 节代码生成条、.NET 规范同一说明）。部署时先执行一次 `ALTER TABLE system_menu ALTER COLUMN id SET DEFAULT nextval('system_menu_seq');`（菜单服务按 `insert_returning_id` 先取同一序列再写 id，加默认值不影响），之后同一份 SQL 原样执行；HTTP E2E 在 PostgreSQL 上先验原样执行失败、行数不变，再加默认值执行成功，结束时去掉默认值。另一处与 Java 相同、不改：设置里修改的类名显示文字含单引号时直接代入菜单 SQL 的字符串字面量（Java `sql.vm` 同样不转义），SQL 无法执行，需在设置里避免单引号。

与 Java 相同、记录在案的行为（不改）：

- 请求体字段类型错误时，Java `GlobalExceptionHandler` 用 `InvalidFormatException.getValue()` 拼出「请求参数类型错误:值」，原样回显整个非法值（可能很长）；Python 照做。整数按 `Integer.parseInt` 逐位累加、越界即停，超长数字串不做大整数转换。
- 同一 `client_id` 有多行未删除的 OAuth2 客户端、同一租户下有同名未删除用户、同名租户以及上面列出的各处查重遇到多行时都按系统异常（MyBatis `selectOne` 的 `TooManyResultsException`），不任取一行。
- `@Email` 按 Hibernate Validator 8.0.3 `EmailValidator`：本地部分不超过 64 个 UTF-16 单元并匹配其正则；域名不以 `.` 结尾，经 `IDN.toASCII`（IDNA2003，未分配码位拒绝）后不超过 255 个字符，再匹配域名、`[IPv4]`、`[IPv6:…]` 三种形式（`validation.is_email`）。`tests/framework/fixtures/email_hibernate_probe.tsv` 是 JDK 17.0.17 上 `EmailProbe.java` 的 101 条实跑结果，单测逐条比对。
- `@DateTimeFormat LocalDateTime[]` 查询参数（如 `createTime`）按 Spring 6.2.19 `WebDataBinder` 绑定：单个值按逗号切分、逐项 `trim`、空白为 null；重复参数不切分不 trim；`createTime[i]` 逐项转换，下标按 `Integer.parseInt`（非法下标、负数、超过自动增长上限 256 且值合法时按系统异常），参数按名字排序依次应用，`createTime[]` 只在没有 `createTime` 时最后应用；错误文案区分整体与逐项（`web/params.py` `QueryBinder.time_range`）。`tests/framework/fixtures/time_range_spring_probe.tsv` 是 `BinderProbe.java` 的 60 条实跑结果，单测逐条比对。
- 没有 `Content-Type` 的请求：没有请求体时报「请求体缺失」，有请求体时 POST/PUT/PATCH 报 `Content-Type 'application/octet-stream' is not supported`（Spring `readWithMessageConverters`）。路径不匹配尾斜杠（Spring 6），`/path/` 按不存在的路径处理，不做 307 重定向。Java 正则的 `\d`、`\w` 只认 ASCII。
- 连接串格式在配置阶段校验（退出码 2，信息不回显原值）；`YUDAO_DATABASE_URL` 未写端口时 MySQL 取 3306、PostgreSQL 取 5432，PostgreSQL 显式写 `:0` 时配置错误（不改连默认端口），MySQL 的显式 `:0` 保留修订前的行为取 3306；启动失败只在库表缺列时回显表名与列名，其它异常只记类型。
- 先查后写、不加锁（同 Java）：删除租户套餐先按套餐编号数租户、再逻辑删除，与并发的创建租户、换套餐之间没有锁；错误日志 `update-status` 先查处理状态、再按编号更新，并发时两次都可能成功（第 9 节）。

下面是已选定、待实现后验证的做法，验证后在这里补上影响的接口：

- 调度停机期间错过的触发直接跳过，Java 默认补跑一次。集群模式的认领语义见 Go 第 9 节。
- 多个字段同时校验失败时按 schema 字段声明顺序取第一个（第 4 节），Java 不保证顺序。
- 验证码的一级挑战与二级票据都用 `GETDEL` 原子取出（第 8 节），Java AJ-Captcha 先读后删，并发下可能多次通过。
- WebSocket 与 SSE 连接定期复核凭据，登出、禁用、令牌失效后由服务端断开（照 Rust 第 9 节）。Java 的 WebSocket 只在握手时校验；Java 的 SSE 在心跳时断开令牌已到期的连接，但不感知登出、禁用和撤销。这几种情形逐一对照 Java 验收。现状同 Java、未实现复核（Go 参照同样未实现），是否实现与家族其它语言一起定。
- 外置存储登记失败时补偿删除对象（第 9 节，照 Rust 第 7 节），Java 不补偿。

未决（首轮评审记录，未改）：

- 请求体类型错误回显整个非法值：与 Java 相同，是否截断要家族统一决定，单语言不改。
- 停机时提交后任务的等待上限（10 秒）是 Python 自定，其它语言的停机顺序未对照。
