# Python 实现约定

继承[根规范](../AGENTS.md)，这里只写 Python 的做法。契约基线、线格式、租户、事务、测试与运行证据以根规范为准；令牌、提交后副作用这类已在 Rust、Go 确认过的家族约定，以 [Rust 规范](../rust/AGENTS.md)和 [Go 规范](../go/AGENTS.md)的对应章节为准，本文件只写 Python 的落点和要额外防的坑。

## 1. 现状

- 已开工（2026-12，用户要求六种语言同时开工，取代下面「按需立项」的开工时间，不改选型与范围）。第一条纵切已建：MySQL 上的租户查名（`get-id-by-name`、`simple-list`、`get-by-website`）、登录、权限信息、刷新、登出，自实现验证码三种模式（`/system/captcha/get`、`/check` 与登录二次校验），请求相容（Jackson 式请求体、首个违规、租户与切换租户、404/405/500、CORS）。单测、真库集成和 HTTP E2E 的命令与实跑结果见第 10、11 节。System/Infra 其余模块未开始。
- 未验证：PostgreSQL；Vue3 Element Plus 浏览器联调；OpenAPI 与 Java 的导出对照；bcrypt 与 Java 哈希双向互认（只验证了 `$2a$` 前缀的哈希能被本服务校验）。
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
| 推送 | 进程内 Hub，Starlette 自带的 WebSocket 与流式响应 | — |
| 验证码 | 服务端自实现，Pillow 出图；AES/ECB 与 PKCS#7 用 cryptography 包（AJ 票据与 `pointJson` 的编码） | — |
| 日志 | 标准库 `logging` 输出 JSON，loguru 备选 | — |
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
│   │   ├── permission/role/    # router、service、repository、schemas
│   │   ├── models/             # 本模块共用的表映射
│   │   └── error_code.py       # 数值和文案与 Java ErrorCodeConstants 一致
│   └── infra/
│       └── api/            # 供 system 调用：参数配置、WebSocket 与 SSE 发送
└── tests/                  # 单测与真库集成测试
```

| 包 | 允许导入的本仓库包 |
| --- | --- |
| `app.main` | system、infra、framework |
| `app.system` | framework，以及 `app.infra.api` |
| `app.infra` | framework |
| `app.framework` | 无 |

- framework 计划中的包有 web、security、tenant、datascope、db、redis、captcha、ip、operatelog、push、job，用到时再建。业务表、业务 schema 和业务流程留在 system 或 infra。
- framework 需要业务能力时（令牌校验、权限判定、租户校验、字典、操作日志和 API 日志的写入），在 framework 定义 `Protocol`，由 system 或 infra 实现，`main.py` 装配注入。
- Python 不拦循环导入，上表的方向用 import-linter 守住（`pyproject.toml` 的 `[tool.importlinter]`），纳入验收命令。现有两条契约：framework 不导入 system、main、config；system 不导入 main、config。`app.infra` 建立时补上 infra 的两条（import-linter 不接受不存在的模块，不预建空包）。
- 不建 Alembic 目录，不预先建空文件或空层。函数名取 Java 方法名的 snake_case，方便对照。

## 4. 路由、校验与线格式

- 路由函数只做三件事：取参、调用 service、包装响应。`Request`、`Response` 等 Starlette 类型只出现在 router 和 `framework/web`。
- 下列默认行为在 `framework/web` 统一处理，第一条纵切用真实请求逐项验证：
  - FastAPI 校验失败默认返回 422。改成 HTTP 200，`code` 为 400，`msg` 是「请求参数不正确:」加首个字段的文案。文案取自 Java VO 的注解，写在 schema 上，不用 Pydantic 的默认文案。多个字段同时违规时按 schema 字段声明顺序取第一个（同 Go 第 4 节）；Java 不保证这个顺序，记在第 13 节，共用 E2E 只断言单字段失败（根规范第 6 节）。
  - Vue3 用 qs 的 `allowDots` 发查询参数，数组是 `ids[0]=1` 形式。FastAPI 默认按重复的键解析列表，点号写法和下标数组都要从原始查询串自己解析，并设定下标和参数个数的上限，超出时按参数错误处理。
  - 标量转换按字段目标类型，以固定 Java DTO 的实际字段和 Jackson 2.21.4 的默认行为对照，不按类型大类统一推断。已核对的空串情形：`String` 字段保持空串；`Long` 字段视为 null（`UserSaveReqVO.deptId`）；`Set<Long>` 字段报「请求参数类型错误」，不转 null（`UserSaveReqVO.postIds`）；`byte[]`、`char[]` 得到空数组；`Object` 保留空串，所以 `NotifyTemplateSendReqVO.templateParams`、`FileConfigSaveReqVO.config`（`Map<String, Object>`）里的 `""` 值原样保留。其它类型按实际字段和反序列化器逐个对照。数字和布尔与字符串互转按 Jackson 默认：字符串字段收到数字或布尔转成字符串，数值、布尔字段收到对应的字符串转成该类型。实现可以像 Rust `framework::web` 的 `parse_json_body` 那样先按目标类型解析、出错再修正，但不照搬它对可空集合的放宽（Rust「与 Java 的差异」）。
- 当前落点（第一条纵切）：路由函数只收 `Request`，FastAPI 不解析请求体和参数。`framework/web/routing.py` 的 `RouteGroup.route` 登记路由与 `Guard` 依赖（顺序：令牌识别 → 登录 → 租户 → 切换租户），`request.py` 的 `bind_json` 按 `body.py` 的 Jackson 规则逐成员解析（文档顺序、首错即停，`JavaInteger`、`JavaLong` 标注整数宽度），再由 `validation.py` 按字段声明顺序取首个违规；权限码在参数绑定之后由 `tenant_scope()` / `authorize()` 判定。查询参数目前只支持 `name` 与 `name[]`，`allowDots` 的点号与 `ids[0]` 下标写法到第一个用到的接口再实现。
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
- 第一条纵切先实测三处：MySQL `bit(1)` 列读成布尔、零值更新、时间列与时区，已由 `tests/integration/test_db_basics.py` 在真库验证（`framework/db.py` 的 `Bit`、`LocalDateTime`，时区挂在方言上，默认 `Asia/Shanghai`，`YUDAO_TIME_ZONE` 可配）。SQLAlchemy 2 的 `Row` 自带 `t`、`count` 等属性，原生 SQL 按列别名取值会被遮住，按位置解包或用 `.mappings()`。PostgreSQL 的 `<表名>_seq` 主键随 PostgreSQL 验收。主键生成和逻辑删除（查询加 `deleted = 0`，删除写 `deleted = 1`）都经 `framework/db` 的统一入口，各 repository 不自己处理。
- `create_time`、`update_time`、`creator`、`updater` 由应用写入。
- 租户按根规范第 5 节和 Go 第 6 节：repository 函数必须有租户作用域参数，从 `framework/tenant` 的入口取已经加好条件的查询。不用 `contextvars` 加全局条件，它在后台任务里没有请求上下文，漏了看不出来。`contextvars` 只用来带请求编号和日志字段。
- 每个业务模块一份忽略租户的表清单，对应 Java 的 `@TenantIgnore` 实体，逐项写依据。临时忽略租户显式构造并写明原因。
- 数据范围只在 `system_users`、`system_dept` 两个 repository 里显式拼条件，规则同 Go 第 6 节，不用切面改写查询。缺少登录用户上下文时拒绝请求，关闭数据范围用显式参数并写明原因。
- 业务 SQL 留在所属功能的 repository 里。`framework/db` 只放与业务表无关的方言辅助。

## 7. 事务与提交后的副作用

- 语义同 Go 第 7 节：最外层 service 开启事务，把 `AsyncSession` 作为参数传给内层 service 和 repository，任一步失败整体回滚。Java 方法指定了隔离级别时沿用。
- 不用 SQLAlchemy 的 `after_commit` 事件派发副作用。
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
- **推送**：进程内 Hub 同时承载 WebSocket（`/infra/ws`）和 SSE（连接路径 `/infra/sse/connect`），用 Starlette 自带的 WebSocket 与流式响应，不加额外的库。握手用 `?token=`、按租户过滤、登出或禁用后断开、慢连接用有界队列，照 Rust 第 9 节。公告推送按 Java 的 `transport` 参数选择，两套连接分别验收。依赖里不放 MQ 的 SDK。
- **文件**：`FileClient` 接口，`storage` 取值和带 `@class` 的配置 JSON 照 Java。P0 先做 DB 和 LOCAL，上传设大小上限。外置存储的一致性照 Rust 第 7 节：先写对象再登记，登记失败补偿删除，删除幂等。
- **Excel 与外置存储客户端**：候选是 openpyxl、boto3 或 minio、标准库 ftplib、paramiko 或 asyncssh，都没有选。是否进 P1、何时做，在 P1 开工前按 Rust 当时已验收的范围决定（用户已确认的做法），不是 P0、P1 的开工前提。同步库放线程池。导入时任何一张工作表损坏都整体失败，解压有大小上限。
- **操作日志与 API 日志**：操作日志由 service 用普通函数生成，最外层在提交成功后入队，不用装饰器（装饰器不知道外层事务是否已提交）。API 访问日志用中间件，不改写原请求体，敏感字段按 Java `ApiAccessLogFilter#SANITIZE_KEYS` 递归脱敏，应用日志只记路径，不带查询串。
- **地区与 IP**：数据文件用 Java 同版本的 `area.csv` 和 IPv4 v2 `ip2region.xdb`。官方 Python binding 能否读 v2 文件没有核对，先用 Java 生成的样本回归，再决定用 binding 还是自己写读取。部门子树每次查库。
- **代码生成**（P2）：用 Jinja2。Rust 现在用内置的 Velocity 解释器渲染 Java 原模板（见 Rust 规范），家族默认不跨语言共享文件，要共用模板需另行确认。先迁一套前端模板和 Python 后端模板，生成物通过检查后再开放。

## 10. 测试

- 单测放在 `python/tests/`，按被测包组织。校验、数据范围计算、序列化、验证码判定这些纯逻辑不连数据库。
- 真库集成测试连接专用的 MySQL 和 Redis。在 `pyproject.toml` 里注册 `integration` 和 `postgresql` 两个标记并开启 `--strict-markers`；单测命令用 `-m "not integration"` 显式排除，真库集成用 `-m integration` 单独运行，只读取显式提供的专用库连接配置，缺少时报错退出，不回退到其它库。只跑单测时不报告集成测试通过。数据库不用内存替身，不指向开发库或生产库。
- 覆盖要求同 Go 第 10 节：带租户的表至少一个两租户用例；数据范围覆盖五种取值；路由测试断言 HTTP 状态、`code` 和 `msg`，至少包含一个单字段校验失败和一个无权限；事务测试覆盖提交后才派发、回滚时没有成功日志和推送，另测请求取消时的回滚路径。
- PostgreSQL 用例用单独的标记运行，汇报写明是否实跑。没有实跑记录不声明支持。
- E2E 按根规范第 6 节：共用的 HTTP 黑盒用例、断言和夹具在仓库根 `e2e/`（目前只有 `e2e/rust/`，共用部分尚未抽出），`e2e/python/` 只放启动、就绪检查和 Python 专属的用例或夹具，有需要时才建。每轮独立起库。服务要能监听 `127.0.0.1` 的随机端口，并在日志里输出实际地址。
- 汇报按四层分开写：单测、真库集成、HTTP E2E、Vue3 浏览器，每层写明实际连接的数据库和配置。
- 当前落点：单测在 `tests/framework`、`tests/system`、`tests/test_config.py`（不连库，路由守卫用内存 `SecurityBackend`）；真库集成在 `tests/integration/`（`@pytest.mark.integration`，夹具只读 `YUDAO_TEST_DATABASE_URL`、`YUDAO_TEST_REDIS_URL`，可选 `YUDAO_TEST_CAPTCHA_ENABLE`、`YUDAO_TEST_DATABASE_MAX_OPEN_CONNS`，缺少时以退出码 2 结束；进程内 ASGI 调用，覆盖第 6 节三处、两租户、刷新过期与用户停用、票据并发、提交后 Redis 失败、签发中途取消回滚）。HTTP E2E 入口是 `e2e/python/run.sh`：每轮新建带标签的 MySQL 8.4 与 Redis 7 容器（127.0.0.1 随机端口、随机库名与凭据，根 SQL 只读挂载），`--suite integration|e2e|all`，E2E 用白名单环境起三个验证码模式的服务并从 JSON 日志的「开始监听」读出地址，用例只用标准库；结束时停服务、删本轮容器。`e2e/python/test_*.py` 目前沿用 `e2e/go` 的同名用例（同一 Java 基线），共用部分抽到根 `e2e/` 后改为引用。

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
```

也可以对自备的专用库直接运行 `YUDAO_TEST_DATABASE_URL=mysql://… YUDAO_TEST_REDIS_URL=redis://… uv run pytest -m integration`。服务入口 `python -m app.main`（在 `python/` 下），配置见 `app/config.py`：`YUDAO_DATABASE_URL`、`YUDAO_REDIS_URL` 必填，`YUDAO_SERVER_ADDR`（默认 `127.0.0.1:48080`，端口 0 取随机端口）、`YUDAO_TIME_ZONE`、`YUDAO_LOG_LEVEL`、`YUDAO_DATABASE_MAX_OPEN_CONNS` 与验证码三项可选；配置错误退出码 2，启动失败（库表缺列、Redis 不通）退出码 1。

最近一次实跑（2026-12-06，提交 8e5aa24，见 `output/family-six-languages.2tS6Q9/python-checkpoint.md` 阶段二）：上面五条全部通过，单测 61 个；`run.sh --suite all` 在 MySQL 8.4.13、Redis 7.4.11 上集成 13 个、HTTP E2E 23 个全部通过。只验证了 MySQL、验证码开启的配置。

## 12. 首版范围与待定事项

- P0：登录、刷新、登出、权限信息与菜单（第一条纵切，直接对着共用 E2E 的租户查询和登录两组），验证码（先关闭验证码打通登录，再接引擎），用户与个人资料、角色、菜单、授权、部门、岗位、字典、租户与套餐（创建租户在一个事务里），五种数据范围，参数配置，文件（DB、LOCAL），登录日志，用户与角色共 7 处操作日志。
- P1：API 访问与错误日志、通知公告与推送、站内信、Redis 监控、定时任务与执行日志、`/infra/ws` 与 `/infra/sse/connect` 长连接、`/infra/sse/close`。
- P2：地区与 IP、数据源配置、代码生成、邮件与短信、社交登录与 OAuth2 管理。
- P0 不含 S3、FTP、SFTP、Excel、邮件、短信、社交登录和 MQ 广播。外置存储与 Excel 在 P1 开工前按 Rust 当时已验收的范围决定是否纳入。
- 待定，实现到对应模块时再定，定了补进本文件：
  - 已定：Python 3.12（`>=3.12,<3.13`，实跑 3.12.14）；类型检查 mypy（strict）；依赖方向 import-linter；专用库连接变量 `YUDAO_TEST_DATABASE_URL`、`YUDAO_TEST_REDIS_URL`；真库标记 `integration`、`postgresql`。
  - croniter 是否最终采用，取决于与 Java 样本的对照。对照不通过时，换用哪种方案要问用户。
  - IP 库的读取方式；Excel、S3、FTP、SFTP 的库；浏览器 E2E 工具。

## 13. 与 Java 的差异

第一条纵切已实现并验证的差异（与 Go、Rust 收敛的做法一致）：

- 跨租户刷新与登出（`/system/auth/refresh-token`、`/system/auth/logout`）：刷新令牌不属于请求租户时返回 400「无效的刷新令牌」（Java 在构建用户信息处空指针，返回系统异常）；登出的令牌不属于请求租户时什么都不做、不记日志，照常返回 `true`。同租户的登出与 Java 一样删除同一刷新令牌下的全部访问令牌和刷新令牌。
- 刷新令牌时用户已停用或删除：返回 400「无效的刷新令牌」，不签发，令牌保留。Java `refreshAccessToken` 不看用户状态：停用用户照常签发，用户已删除时构建用户信息空指针、返回系统异常。刷新令牌已过期时与 Java 一致，先删该组令牌再返回 401（不论用户状态）。
- 登录时带社交绑定参数（`socialType`、`socialCode`、`socialState`）且账号密码通过后返回 501「功能未实现/未开启」，不签发令牌；社交登录在 P2。
- 登录日志的 `username`、`user_ip` 截到 50 个字符，`user_agent` 截到 512 个字符，`system_users.login_ip` 截到 50 个字符（列宽）；Java 不截断，超长值（例如伪造的超长 `X-Forwarded-For`）在 MySQL 严格模式下写库失败、登录返回系统异常。合法 IP 不受影响。
- 租户校验（Java `TenantFrameworkServiceImpl` 有 1 分钟缓存）、OAuth2 客户端、权限与角色都每次查库，停用、过期、撤销立即生效；Redis 的访问令牌缓存只按 Java 格式写入与删除、不读取（供同库的 Java 实例使用）。
- 登录成功时更新最后登录信息、签发令牌、写成功日志在同一事务里（`system/auth/service.py`）。Java `AdminAuthServiceImpl` 不在事务里、先记成功日志再签发，签发失败（例如 OAuth2 客户端重复导致 `TooManyResultsException`）时成功日志和最后登录时间已经落库；Python 整体回滚，只返回系统异常。签发事务锁内复核发现用户刚被停用时返回「登录失败，账号被禁用」并另记一条失败日志（Java 照常签发）。
- 验证码的防御性限制（响应格式不变）：一级 token 必须是 32 位小写十六进制；文字点选提交的点数必须与挑战一致（Java 点数不足时数组越界返回系统异常，多出的点忽略）；坐标限制在 310×155 的图片内。

与 Java 相同、记录在案的行为（不改）：

- 请求体字段类型错误时，Java `GlobalExceptionHandler` 用 `InvalidFormatException.getValue()` 拼出「请求参数类型错误:值」，原样回显整个非法值（可能很长）；Python 照做。整数按 `Integer.parseInt` 逐位累加、越界即停，超长数字串不做大整数转换。
- 同一 `client_id` 有多行未删除的 OAuth2 客户端、同一租户下有同名未删除用户、同名租户时都按系统异常（MyBatis `selectOne` 的 `TooManyResultsException`），不任取一行。
- 没有 `Content-Type` 的请求：没有请求体时报「请求体缺失」，有请求体时 POST/PUT/PATCH 报 `Content-Type 'application/octet-stream' is not supported`（Spring `readWithMessageConverters`）。路径不匹配尾斜杠（Spring 6），`/path/` 按不存在的路径处理，不做 307 重定向。Java 正则的 `\d`、`\w` 只认 ASCII。
- 连接串格式在配置阶段校验（退出码 2，信息不回显原值）；启动失败只在库表缺列时回显表名与列名，其它异常只记类型。

下面是已选定、待实现后验证的做法，验证后在这里补上影响的接口：

- 首版不实现 Java 的权限、角色和部门子树缓存，每次查库。
- 调度停机期间错过的触发直接跳过，Java 默认补跑一次。集群模式的认领语义见 Go 第 9 节。
- 操作日志在事务提交后才入队。Java 在方法返回后立即异步写入，外层事务随后回滚时日志可能已经写入。
- 多个字段同时校验失败时按 schema 字段声明顺序取第一个（第 4 节），Java 不保证顺序。
- 验证码的一级挑战与二级票据都用 `GETDEL` 原子取出（第 8 节），Java AJ-Captcha 先读后删，并发下可能多次通过。
- WebSocket 与 SSE 连接定期复核凭据，登出、禁用、令牌失效后由服务端断开（第 9 节，照 Rust 第 9 节）。Java 的 WebSocket 只在握手时校验；Java 的 SSE 在心跳时断开令牌已到期的连接，但不感知登出、禁用和撤销。这几种情形逐一对照 Java 验收。
- 外置存储登记失败时补偿删除对象（第 9 节，照 Rust 第 7 节），Java 不补偿。

未决（首轮评审记录，未改）：

- 请求体类型错误回显整个非法值：与 Java 相同，是否截断要家族统一决定，单语言不改。
- 停机时提交后任务的等待上限（10 秒）是 Python 自定，其它语言的停机顺序未对照。
