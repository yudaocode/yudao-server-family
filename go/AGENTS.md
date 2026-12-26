# Go 实现约定

继承[根规范](../AGENTS.md)，这里只写 Go 的做法。验收进度和未验项见 [e2e/进度.md](../e2e/进度.md)。

## 1. 范围与技术栈

- 范围是 Boot Mini 的 System 与 Infra，单 module、单进程，独立运行。首批对照的管理端是 Vue3 Element Plus。
- 不在范围：mock 登录、OAuth2 开放接口（`/system/oauth2/*`）、小程序订阅消息（`send-subscribe-message`）、需要会员令牌的 `/app-api/infra/file/*`。
- 选型：Gin、go-playground/validator、GORM、go-redis、google/uuid、`golang.org/x/crypto/bcrypt`、gorilla/websocket、swaggo/swag v2，标准库 `text/template` 和 `log/slog`。Go 版本与依赖以 `go.mod`（含 `toolchain`）、`go.sum` 为准。各能力的客户端库和选定理由见第 12 节。
- 数据库驱动编入 MySQL、PostgreSQL（pgx）与 SQL Server，由 `YUDAO_DATABASE_URL` 的协议决定。哪些数据库有运行记录见 [e2e/进度.md](../e2e/进度.md)。
- 启动时只读检查用到的表与列，缺列直接退出，不建表、不改表。数据库、Redis 连接串解析或连接失败时，错误信息只写固定的格式说明或下游错误，不回显原地址，避免把密码写进日志（`db_test.go`、`redis_test.go` 用合成的密码做回归）。
- 验证码素材：底图原样取自 Java `yudao-module-system/src/main/resources/images`（9be291b8，MIT），许可全文在 `internal/framework/captcha/assets/LICENSE-images.txt`；字体取自 Rust 已裁剪的 Noto Sans / Noto Sans SC 子集，OFL 许可在 `assets/fonts/`。两份许可随 `embed` 一起进二进制。图片目录（`jigsaw/`、`pic-click/`）只放 PNG，许可文件放 `assets/` 根下。
- 改动 `go.mod`、验收命令或 E2E 入口时，在同一次变更里更新本文件。

### 配置

进程配置全部来自环境变量，变量名与 Rust 一致。共享运行配置由 `framework/config` 读取，其余由 `internal/app/config.go` 组合。布尔值按 `strconv.ParseBool` 解析，空值取默认；时长写成 Go 时长（`25s`、`500ms`）或毫秒整数。

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `YUDAO_DATABASE_URL` | 必填 | `mysql://`、`postgres://`（`postgresql://`）或 `sqlserver://`，后接 `用户:密码@主机:端口/库名[?参数]`。PostgreSQL 的参数按 pgx 解析（如 `sslmode`），SQL Server 按 go-mssqldb 解析（如 `encrypt`） |
| `YUDAO_REDIS_URL` | 必填 | |
| `YUDAO_SERVER_ADDR` | `127.0.0.1:48080` | `127.0.0.1:0` 取随机端口，实际地址见日志 `msg=开始监听 addr=…` |
| `YUDAO_TIME_ZONE` | `Asia/Shanghai` | |
| `YUDAO_LOG_LEVEL` | `info` | debug/info/warn/error，不区分大小写。「开始监听」一行固定输出，不受级别影响 |
| `YUDAO_DATABASE_MAX_OPEN_CONNS` | 20 | 连接池上限，空闲连接取它与 10 的较小值。E2E 用 1 检查事务里有没有另取连接 |
| `YUDAO_CAPTCHA_ENABLE` | `true` | |
| `YUDAO_CAPTCHA_TYPE` | `blockPuzzle` | 另有 `clickWord`、`pictureWord` |
| `YUDAO_CAPTCHA_WATER_MARK` | 芋道源码 | |
| `YUDAO_ACCESS_LOG_ENABLE` | `true` | 只管 API 访问日志，错误日志总是记录 |
| `YUDAO_ENCRYPTOR_PASSWORD` | 同 Java | 加密字段的 AES 密钥，只能是 16、24、32 字节，启动时检查 |
| `YUDAO_SMS_CODE_BEGIN`、`YUDAO_SMS_CODE_END` | 100000、999999 | 0 ≤ 开始 ≤ 结束 ≤ 999999，验证码按结束值的位数补零 |
| `YUDAO_OPENAPI_ENABLE` | `false` | 接口文档，第 4 节 |
| `YUDAO_JOB_CLUSTER_ENABLE` | `false` | 定时任务集群模式，第 9 节 |
| `YUDAO_SSE_ENABLE` 与 `YUDAO_SSE_*` | `false` | 第 9 节 |
| `YUDAO_WEBSOCKET_SENDER_*`、`YUDAO_SSE_SENDER_*` | `local` | 推送发送器与 MQ 地址，第 9 节 |
| `YUDAO_PUSH_RECHECK_INTERVAL` | 25 秒 | 推送连接的凭据复核间隔，WebSocket 与 SSE 共用，至少 1 毫秒 |
| `YUDAO_WEBSOCKET_CREDENTIAL_CHECK_INTERVAL` | 未设置 | 只作用于 WebSocket，设置时优先于上一项 |
| `YUDAO_SOCIAL_API_BASE_OVERRIDE` | 空 | 只供测试：社交平台的服务端请求改发到 `http://127.0.0.1:端口`，不接受其它主机，启动时打 WARN |

## 2. 目录与依赖方向

```text
go/
├── go.mod                    # 单 module，锁定 toolchain
├── cmd/server/main.go        # 单进程入口
├── deploy/                   # 部署方执行的 SQL（PostgreSQL 导入后的序列校准，第 13 节），服务不执行
└── internal/
    ├── app/                  # 配置、装配依赖、合并路由
    ├── framework/            # 跨业务能力
    ├── system/
    └── infra/
```

| 包 | 允许引用的本仓库包 |
| --- | --- |
| `cmd/server` | app |
| `internal/app` | system、infra、framework |
| `internal/system` | framework，以及 `internal/infra/api` |
| `internal/infra` | framework |
| `internal/framework` | 无 |

- framework 放跨业务能力，新能力用到时再建包（在线推送按 Java 的 `framework.websocket`、`framework.sse` 分成两个包，不另立 push；部门数据权限按 `yudao-spring-boot-starter-biz-data-permission` 的 `framework.datapermission` 命名为 `datapermission`）。业务表、业务 DTO 和业务流程留在 system 或 infra。
- framework 需要业务能力时（令牌校验、权限判定、租户校验、字典、操作日志和 API 日志的写入），在 framework 定义接口，由 system 或 infra 实现，app 注入。
- infra 不引用 system。system 只通过 `internal/infra/api` 调用 infra。
- 只用一个 module。有独立复用、独立发布的需要时再提出拆分。
- framework 的包以 `internal/framework/` 现有目录为准，按根规范第 9 节划分。各层落点：
  - framework：`common/exception` 是业务异常与错误码；`common/util/str` 是 Hutool 字符串规则，`common/util/json` 是按 Jackson 读写的 `json.Value`，`common/util/properties` 是 JDK 17 `Properties#load` 与 `ConcurrentHashMap` 遍历顺序（`json` 与标准库 `encoding/json` 同名，同一文件里两者都用时标准库别名为 `stdjson`）；`dict` 是字典数据与 `DictAPI`，Excel 的字典单元格转换在 `excel/dict_convert.go`（与 `system/dict` 同在一个文件时别名为 `fwdict`）；`config` 是共享运行配置（库、Redis、监听地址、时区、日志级别）与日志初始化，`internal/app/config.go` 组合它并补验证码、API 日志、SSE、加密、短信、社交等配置；公共枚举在 `common/enums`（CommonStatus、UserType、Terminal、DateInterval，与模块 `enums` 同在一个文件时别名为 `commonenums`），Starter 枚举在所属领域（`apilog/operate_type.go`、`sse/close_reason.go`、`ip/area_type.go`、`db/db_type.go`，根规范第 9.2 节；`JobDataKey` 不建，Go 的调度器不经 Quartz JobDataMap 传参）。`web` 保持一个包，按 json、binding、exception 的职责分文件，不拆子包（R24）。
  - system：`module.go` 只做装配、注册与生命周期，framework 反向调用的认证、授权与租户校验在 `system/security/backend.go`（#9）；`enums/` 每个枚举一个文件，错误码在 `error_code.go`（#22）；`permission` 保持单包（R7）；`tenant` 保持单包（R24）；`sms`、`mail` 中共用接收者的业务同包分文件（`sms/map_utils.go` 是 HashMap 顺序与 Hutool JSON 取值，R21）。
  - infra：数据源配置在 `internal/infra/datasource`（接口路径与权限码不变，#15）；`file` 的存储客户端与 service 共用未导出的地址工具，同包保留（R21）；`enums/` 同 system；`codegen` 按 engine、meta、naming、builder、templates 分文件，不拆子包；`module.go` 只做装配、注册与生命周期，迟到注入的字典在 `dicts.go`，给 system 的能力入口（`internal/infra/api` 的实现）在 `api.go`。
  - `framework/protection` 提供限流与幂等能力，处理函数按 Java 注解语义显式调用。`framework/mq` 放进程内事件（邮件经它异步发送）与 WebSocket、SSE 的跨实例推送传输；短信在模块内管理后台任务与停机等待。
  - 错误码与枚举按 Java 的 `module/system/enums` 放 `internal/system/enums/`，infra 同理。
  - app：`app.go` 装配与生命周期，`router.go` 合并路由，`server.go` 监听与优雅停止。
  - 测试资源就近 `testdata/`（R5）。公开文件名不带来源前缀（`web/url.go`、`file/filetype/uri_utils.go`、`regex_utils.go`、`sms/map_utils.go`），Quartz 移植的 `job/javachars_gen.go`、`javastring.go` 与 Jsoup 移植属于 R13 例外。
  - 生成文件（不手改，改生成器后重新生成）：`framework/apilog/routes_gen.go` 由同目录 `gen_routes.go` 生成（`go generate`，读 `YUDAO_JAVA_ROOT` 下 Java 的 system、infra 控制器）；`framework/job/javachars_gen.go` 由 JDK 17.0.17 的字符表生成，`infra/file/filetype/xmlchar_table.go` 由 XML 字符类表生成，这两份的生成器不在仓库里，目前不能在仓内重建，改动前先补生成器（根规范第 9.4 节）。

## 3. 功能目录

业务按功能分包，一个包对应 Java 的一组 Service。以权限为例（角色、菜单、授权同属 Java 的 permission）：

```text
internal/system/permission/
├── handler.go    # Gin handler 与路由登记
├── dto.go        # 请求与响应类型
├── service.go    # Service 构造与共用查询
├── role.go       # 角色的业务规则，菜单、授权分别在 menu.go、assign.go
└── repo.go       # GORM 查询
```

- `internal/system/model/` 放本模块共用的表结构。错误码放 `internal/system/enums/`，数值和文案与 Java `ErrorCodeConstants` 一致。
- 不预先建空文件或空层。DTO 多了再拆文件；查询很少的功能（字典、岗位）不单建 `repo.go`，查询写在 service 文件里的小函数中。
- 调用方向是 handler → service → repo。repo 不调用 service。跨功能调用走对方的 service，跨模块调用走对方的 `api` 包。
- 标识符默认不导出，只导出别的包确实要用的。
- 导出的方法名对应 Java 方法名，例如 `createRole` 对应 `CreateRole`，方便对照。
- 依赖通过构造函数传入。数据库和 Redis 句柄不放在包级变量里。

## 4. Handler、绑定与线格式

- 路由登记用 `web.RouteGroup.Handle(方法, 路径, 访问规则, handler)`，访问规则为 `PermitAll`、`PermitAllTenantIgnore`、`Authenticated`、`RequirePermission(...)`。未匹配的路由与方法不匹配用同一个 `RouteGroup` 的 `NoRoute`、`NoMethod`。查询参数用 `web.RequestParam`（对应 `@RequestParam`）、`web.ID`、`web.IDs`，查询对象用 `web.BindQuery`。
- 接口文档默认关闭。`YUDAO_OPENAPI_ENABLE=true` 时允许匿名读取 `GET /v3/api-docs` 的 OpenAPI JSON。Web 路由在 `RouteGroup.Handle` 登记时用 swaggo/swag v2 解析参数。新增接口时同步声明查询参数、请求体及响应选项，JSON 字段取 DTO 的 `json` 和 `validate` 标签。响应选项有四种：`web.Result[T]()`（统一响应，T 是 `data` 的类型）、`web.JSONResponse[T]()`（不套统一响应，如验证码）、`excel.Download()`、`web.Download(媒体类型)`。对照 Java 时只看路径、方法和参数位置。
- handler 只做三件事：取参、调用 service、包装响应。业务规则、数据库和 Redis 访问都不写在 handler 里。
- Gin 的类型只出现在 `handler.go` 和 `framework/web`。service 与 repo 的签名里用 `context.Context`，没有 `*gin.Context`。
- 请求体和查询参数用 `framework/web` 的 `BindJSON`、`BindQuery`，handler 不直接调用 Gin 自带的绑定。
- 校验失败的响应按根规范第 4 节：HTTP 200，`code` 为 400，`msg` 是「请求参数不正确:」加首个字段的文案。文案取自 Java VO 的注解，和 DTO 写在一起。多个字段同时违规时，按 DTO 的字段声明顺序取第一个。
- JSON 请求体按固定 Java DTO 的字段类型做 Jackson 默认的标量转换（固定基线用 Jackson 2.21.4），不对非字符串目标一律把 `""` 转成 null：
  - 已核对的空串情形：`String` 字段的 `""` 原样保留；`Long` 字段的 `""` 视为 null（`UserSaveReqVO.deptId`，Vue3 表单会提交 `deptId: ''`）；`Set<Long>` 字段的 `""` 报「请求参数类型错误」，不转 null（`UserSaveReqVO.postIds`）；`byte[]`、`char[]` 得到空数组；`Object` 保留空串，所以 `NotifyTemplateSendReqVO.templateParams`、`FileConfigSaveReqVO.config`（`Map<String, Object>`）里的 `""` 值原样保留。
  - `Map<String, Object>` 字段本身（Jackson 2.21.4 实跑，`TestDecodeMapFieldsMatchJackson`）：`null` 为 null；空串和只含不大于 U+0020 字符的字符串报「请求参数类型错误:」（冒号后为空，`InvalidFormatException` 的原值是空串）；其它字符串、数字、布尔、数组报「请求参数类型错误:字段」。需要键顺序与值的 Java 类型时（站内信等模板参数），字段用 `json.Value`（`framework/common/util/json`）：按 LinkedHashMap 读取（重复的键位置不变、取最后的值；整数按大小为 Integer、Long、BigInteger，小数为 Double），`JavaString` 是 Java `toString`，`JSON` 按 yudao ObjectMapper 写回（Long 在 ±(2^53-1) 开区间外写成字符串，非有限 Double 写成字符串）。读取上限同 Jackson `StreamReadConstraints` 的字节输入：嵌套 1000 层、数字 1000 位、属性名 50000 个 UTF-8 字节、字符串值 20,000,000 个 UTF-16 码元，超出按系统异常。
  - 其它类型不按「集合、数组、对象」这类大类统一推断，按固定 Java 的实际 DTO 字段和反序列化器逐个对照。
  - 数字和布尔与字符串互转按 Jackson 默认：`String` 字段收到数字或布尔转成字符串，数值、布尔字段收到对应的字符串转成该类型。
  - 不照搬 Rust `parse_json_body` 对可空集合的放宽（[rust/DIFF.md](../rust/DIFF.md)）。
  - **JSON 标量**（已用 Jackson 2.21.4 逐条实跑，`web.DecodeJSON` 的注释与 `TestDecodeJSONMatchesJackson` 是完整清单；新增标量类型先实跑再实现）：
    - `Integer`、`Long` 收到字符串：按 Java `String#trim` 去掉首尾 `<= U+0020` 的字符（全角空格、NBSP 不去），空串和 `"null"` 视为 null（`"NULL"` 不算）；再按 `Integer.parseInt`、`Long.parseLong`：可带一个 `+`/`-`，BMP 内的 Unicode 十进制数字（阿拉伯-印度、泰文、全角数字）都算，增补平面的数字（如 `𝟏𝟐`）不算；小数、指数、十六进制、下划线和超出范围报「请求参数类型错误:去空白后的原值」。
    - `Integer`、`Long` 收到 JSON 数字：整数字面量超出范围按系统异常；浮点先用未截断的值比较范围（`2147483647.5` 对 `Integer` 越界，系统异常），在范围内再向零截断（`2.9` → 2，`1e2` → 100）。`Long` 收到 `9223372036854775807.0`（即 2^63）取 `Long.MAX_VALUE`。
    - `Boolean`：JSON 整数非 0 为 true（任意大小），JSON 浮点报「请求参数类型错误:字段」；字符串 trim 后只认 `true/True/TRUE`、`false/False/FALSE`，`"1"`、`"yes"`、`"tRue"` 报「请求参数类型错误:原值」。
    - `String`：`"null"` 原样保留，JSON 数字保留原文（`1.50`、`1e2`、`-0`）。
    - 成员按文档顺序处理，第一个错误即返回、之后的输入（包括语法错误）不再看；同名成员依次赋值，最后一个生效（前一个出错时就停在前一个）。根对象之后的输入不解析（`{"a":1} garbage` 正常处理，不按系统异常）。
    - 开头的 UTF-8 BOM 跳过（Spring 按字节交给 Jackson，实跑确认）。只有 JSON 空白的请求体报「请求参数类型错误」，空请求体和 `null` 报「请求参数类型错误: request body 缺失」，未加引号的控制字符、单引号、尾随逗号等语法错误按系统异常。
- **集合字段里的 null 成员**（`[null, 1]`，以及按标量规则得到 null 的成员，如 `Long` 成员收到 `""`）：Java 把 null 留在集合里，各接口的结果不同（已按源码逐个核对），按 Java 的实际用法选下面一种（`web.DecodeJSON`）：
  - 字段类型用 `[]*int64`、`[]*string`：null 原位保留为 nil 指针，由 service 按 Java 的结果处理。套餐 `menuIds`、角色 `dataScopeDeptIds` 是 JSON 列，写成 `[null]`；租户 `websites` 是逗号分隔文本（`CollUtil.join`），写成文本 `null`；分配角色菜单的 `menuIds` 按租户菜单 `removeIf` 去掉。
  - `nulls:"布尔字段名"`：丢弃并置位同一结构体里的 `json:"-"` 布尔字段，由 service 在 Java 出错的那一步报同样的错误（`UserSaveReqVO.postIds` 报岗位不存在；`PermissionAssignUserRoleReqVO.roleIds` 按系统异常、整体回滚）。
  - 字段类型是 `[]int64` 等且没有标签：按系统异常拒绝。`nulls:"drop"` 是直接丢弃，目前没有字段使用。
  - 整个字段为 `null` 时结果为 nil，与 `[]` 区分（例如套餐菜单比较按 `CollUtil.isEqualList`，null 与空集合不相等）。
- `@RequestParam` 的类型错误按 Spring 6.2.19 `MethodArgumentTypeMismatchException` 的文案（已实跑）：`请求参数类型错误:Method parameter '参数名': Failed to convert value of type '源类型' to required type '目标类型'; 细节`。单值的源类型是 `java.lang.String`，同名参数出现多次时是 `java.lang.String[]`；`Long` 按 Spring `NumberUtils.parseNumber`（`0x`、`0X`、`#` 前缀按十六进制，细节如 `For input string: "1g" under radix 16`、`Sign character in wrong position`；其余按 `Long.valueOf`，细节 `For input string: "原值"`），多值时第一个就失败的细节是逗号拼接后的整串；`List<Long>` 单值时细节用去掉全部空白的整串、多值时用失败的那个元素；`Boolean` 的细节是 `Invalid boolean value [原值]`。`web.IDs` 返回 `web.LongList`：`ids=1,,2` 的空成员 Spring 转成 null 留在列表里，`NullAt` 记第一个 null 的位置，各删除接口按 Java 逐个处理到 null 时的结果实现（部门受限数据范围报「部门(null)不在数据权限范围内」、全部范围时忽略；角色、租户报不存在；菜单、用户按系统异常整体回滚；岗位、字典、套餐忽略）。单个空值 `ids=` 是空集合（`LongList.Empty`，Spring 6.2.19 实跑：`StringUtils.commaDelimitedListToStringArray` 对空串返回零个成员），与缺参（「请求参数缺失:ids」）、`ids=,`（两个 null 成员）分开：只调 `deleteByIds` 的批删对空集合直接返回 0，不写入也成功；Java 先 `selectByIds` 的接口（字典类型、参数配置的批删）对空集合生成 `IN ()`，按系统异常返回（`web.ErrSelectByIDsEmpty`）。
- `@URL` 按 `java.net.URL` 的构造规则判断（`web.javaURLValid`：只认 JDK 内置协议，端口按 `Integer.parseInt` 且不小于 -1，IPv6 须在方括号内，`jar:` 须含 `!/` 等），用例清单来自 JDK 17 实跑（`web/url_test.go`）。
- 字符串长度校验对应 Hibernate `@Length`，用 `validate:"length=最小-最大"`（`web` 注册），按 Java `String#length` 的 UTF-16 码元计数（emoji 算 2）。validator 内置的 `min`、`max` 按 rune 计数，不用来表示 `@Length`、`@Size`。
- 参数按 Servlet `request.getParameter`：`web.Parameter`、`web.RequestParam`、`web.ParamsOf` 先取查询串，再取请求体里的参数；同名时查询串优先（空串也算有值）；JSON 体不算参数。请求体参数按 Tomcat 10.1.55 `Request#parseParameters`：
  - `multipart/form-data` 对任何 HTTP 方法都解析（Tomcat 先判 multipart、后判 `parseBodyMethods`）。Content-Type 以 `multipart/form-data` 开头（不区分大小写）就按 multipart 处理（Spring `StandardServletMultipartResolver#isMultipart` 按前缀认定）；缺 boundary、boundary 为空或 Content-Type 参数不合法时按格式错误，不当普通请求。只有合法的顶层表单部件算数：`Content-Disposition` 以 `form-data` 开头（不区分大小写的前缀）且 `name` 有值，按 Tomcat `FileUploadBase#getFieldName`、`#getFileName` 与 `ParameterParser` 解析（`web.formDataPart`，名称和文件名按 `String#trim`，参数名不区分大小写、后出现的覆盖，`name*=` 按 RFC 2231、编码字按 RFC 2047 解码，用例来自 Tomcat 10.1.55 实跑）；其余部件（没有 `Content-Disposition`、`attachment`、没有 `name`）跳过、不计部件数。Tomcat 接受的表单部件再按 Spring 6.2.19 `ContentDisposition.parse` 检查（`web.springDispositionValid`，`StandardMultipartHttpServletRequest#parseRequest` 对每个部件解析，失败是 `MultipartException`）：不带 `=` 的裸参数、值只有一个双引号（如 `name="` 结尾，去引号截取越界）、`size` 不是 long、`filename*` 字符集不是 UTF-8/ISO-8859-1（名称与别名按固定 JDK 17 的 `Charset#aliases()` 全表，ASCII 不区分大小写）或 RFC 5987 编码不合法、编码字的 Base64 或 QP 不合法时整个请求按格式错误（用例来自 Spring 实跑，`spring_disposition_test.go`）。其它未闭合的引号不报错：Spring 和 Go 都把开引号之后的 `;` 当作引号内的字符，后面的参数并进同一段，不以引号结尾的值按原样保留（如 `name="q`）。表单部件里没有 `filename` 的是参数；带 `filename` 的（包括没有值和 `filename=""`）不是参数，写入临时文件留给上传类接口，请求结束时由 `Authenticate` 删除（Tomcat 10.1.55 `ApplicationPart#getSubmittedFileName` 对存在而为空的 filename 返回空串，`Request#parseParts` 只在它为 null 时把部件内容加入参数；Spring 6.2.19 `StandardMultipartHttpServletRequest` 的参数名枚举可能列出该名称，但取值仍调用底层 `getParameterValues`，控制器取不到部件内容，与 Go 跳过相同）。上传类接口取到的文件与原始文件名按 Spring `ContentDisposition.parse` 再解析一次（`web.springFilename`，`StandardMultipartHttpServletRequest#parseRequest` 只把 `getFilename()` 不为 null 的部件当 `MultipartFile`）：参数名只按 ASCII 不区分大小写，`filename*` 优先于 `filename`（RFC 5987，字符集缺省按 US-ASCII），`filename` 里的 RFC 2047 编码字先找 Base64、没有再找 QP，`\` 转义按 Spring 规则去掉；`filename =` 这类 Tomcat 认作文件、Spring 取不到文件名的部件不当上传文件（54 个用例来自 Spring 6.2.19 实跑，`spring_filename_test.go`）。
  - multipart 上限取固定 Java 的实际配置：整个请求 32 MiB（声明的 `Content-Length` 超过时不解析，长度未知时按流式上限）、每个部分 16 MiB（`spring.servlet.multipart`），表单部件数 50、部件头 512 字节、文本字段合计 2 MiB（Tomcat Connector 默认）。超限或格式错误时没有请求体参数，已写的临时文件立即删除；过滤器阶段（取令牌、租户守卫）照常只用查询串，之后按 `DispatcherServlet#checkMultipart` 在查找处理器之前报错（`web.multipartFailure`，在 `Guard`、`NoRoute`、`NoMethod` 的租户守卫之后）：超限 400「上传文件过大，请调整后重试」（Spring 把含 exceed/limit 与 size/length/count 的失败转成 `MaxUploadSizeExceededException`），其它格式错误按系统异常。交给 `Fail` 的错误只用固定分类（超限、缺 boundary、格式错误、Content-Disposition 不合法），不带标准库错误里的请求头或正文原文，日志同样不出现请求内容。
  - 其它只在 POST 时读 `application/x-www-form-urlencoded` 表单体，上限是 Tomcat 默认 `maxPostSize` 2 MiB（Go `ParseForm` 自带 10 MiB）：声明长度超限时不读正文，分块正文读到超限即放弃，都没有请求体参数，查询串照常；只给表单体加上限，JSON 体不受影响。
  - 访问令牌由 `web.ObtainAuthorization` 取：`Authorization` 请求头优先，为空再取 `token` 参数，认证中间件和登出都用它。
- HEAD：GET 路由同时登记 HEAD（`RouteGroup.Handle`，Spring `RequestMethodsRequestCondition` 让 GET 映射接受 HEAD），同一处理器、同样的权限码与租户规则，响应体由 net/http 丢弃。`@PermitAll` 按映射登记的方法放行（`YudaoWebSecurityConfigurerAdapter#getPermitAllUrlsFromAnnotations`，GET 映射不含 HEAD，`permit-all-urls` 只有 `/admin-api/mp/open/**`），所以免登录的 GET 接口收到匿名 HEAD 返回未登录。模块 `AuthorizeRequestsCustomizer` 按路径放行、不限方法的路由（目前只有文件下载 `/admin-api/infra/file/*/get/**`，Infra `SecurityConfiguration`）登记为 `Access.PathPermitAll`，匿名 HEAD 同样免登录，租户守卫照旧。访问日志的模块与操作名按 GET 处理器取，`operate_type` 按请求方法推断为 OTHER。非 GET 路由收到 HEAD 照常 405。
- 未匹配的路由与方法不匹配：未登录 401；已登录时 `/admin-api`、`/app-api` 下先过 `TenantSecurityWebFilter` 同样的租户守卫（越权 403、租户禁用或过期按业务错误、缺租户 400），再返回 404、405。是否忽略租户按路径判断，与 Java 的 `ignoreUrls` 一样不分 HTTP 方法：登记为 `@TenantIgnore` 的路径换了方法也跳过租户校验，但跨租户仍是 403。路径按 `AntPathMatcher` 的字面语义匹配（`web.antMatch`）：分段比较、忽略空段，是否以 `/` 结尾必须一致，所以 `/admin-api/system/tenant/simple-list/` 不算忽略租户，照常校验租户后 404。
- 未匹配的路由（任何路径、任何方法）在 404 之前还过切换租户的校验（`visit-tenant-id` 无权限时 403「您无权切换租户」），方法不匹配不过；依据是源码：`TenantVisitContextInterceptor` 经 `InterceptorRegistry` 全局注册，Spring 默认的 `/**` 静态资源映射也带这些拦截器，`ResourceHttpRequestHandler` 先判资源不存在（404）再判方法，而 405 在查找处理器时就抛出。非 API 路径不经过 `TenantSecurityWebFilter`，当前租户只来自 `tenant-id` 请求头，切换权限在该租户内判定；令牌也不按路径比对用户类型（`getLoginUserType` 只认 `/admin-api`、`/app-api`）。切换租户的排除路径 `/admin-api/system/user/profile/**`、`/admin-api/system/auth/**` 也包含前缀本身。Java 这几条没有实跑。
- HTTP 服务的超时：请求头整体 10 秒（`ReadHeaderTimeout`）；请求体按单次读取的空闲时间 60 秒（`web.WithBodyReadTimeout`，对应 Tomcat 默认 `connectionTimeout`），持续发送的慢请求不受总时长限制；空闲长连接 60 秒。不设 `ReadTimeout`、`WriteTimeout`：它们按整个请求计时，会切断执行较久的处理器和后续的 SSE/WebSocket。
  - 读截止时间设在连接上：有请求体的请求进入时先设一次，每次读取前续期，读到 EOF 才清除；处理器返回时请求体没读完再续期一次。处理器提前返回时 net/http 直接关闭原始请求体并读掉剩余部分（最多 256 KiB），不经过包装，这样这次读取同样受空闲超时约束，停顿的客户端被断开而不是一直占着连接；包装的 `Close` 先续期再关闭。读取已经失败（非 EOF 的错误，例如超时）后不再续期：`Close`、处理器返回和之后的读取沿用已到的截止时间，连接立即关闭，不再多等一个空闲周期。没有请求体的请求（SSE、WebSocket 握手）不设截止时间。`timeout_test.go` 用真实 net/http 服务验证提前返回、主动关闭、读取失败后返回与关闭、长连接复用和无正文的长响应。
- 请求体绑定失败按系统异常时（整数越界、日期时间无法解析），错误与应用日志只写字段路径和分类，不带原值。
- 查询参数要能解析 Vue3 实际发出的形式。它用 qs 的 `allowDots` 序列化，数组是 `ids[0]=1`。
- 响应里空列表输出 `[]`，不输出 `null`。可空字段用指针，输出 `null`，响应字段不加 `omitempty`。
- `int64` 和时间用 `framework/web` 提供的统一类型：`int64` 按根规范的边界输出数字或字符串，时间输出毫秒时间戳并使用显式配置的时区。状态、类型这类字段沿用 Java 的整数取值。
- 每条路由登记 Java 的权限码，字符串与 Java `@PreAuthorize` 里的一致。免登录的接口显式标出。
- 权限判定放在参数之后：Spring MVC 先解析、校验参数，再进 `@PreAuthorize` 的方法拦截，所以参数错误先返回 400，参数合法才轮到 403。`RequirePermission` 只登记待判定的权限码；handler 绑定、校验完参数后调用 `web.Authorize`，`web.Scopes`、`web.TenantScope`、`web.DataScope` 内部会先调用它。请求结束时权限码仍未判定，按缺陷记 ERROR 日志。
- `web.BindQuery` 对应 Spring 绑定查询对象：首个绑定错误按参数名排序取（Spring 用 TreeMap），绑定错误先于 `@Valid` 的校验错误；`Page(true)` 表示接口参数带 `@Valid`，`Page(false)` 不校验分页范围（如角色分页）。不校验时 `web.Paginate` 按 MyBatis-Plus 分页插件与 `MyBatisUtils#buildPage`：`pageSize=-1` 查全部（`BaseMapperX#selectPage` 对 `PAGE_SIZE_NONE` 直接 `selectList`，`PageUtils#buildPageResult` 不切片；带 `@Valid` 的分页在此之前已被 `@Min(1)` 拒绝，是这条的例外）；显式传空值（`pageNo=`、`pageSize=`）按系统异常（拆箱 NPE）；其它负数的 `pageSize` 不统计、不加 LIMIT，返回全部行、总数 0；`pageSize=0` 列表为空。
- `Set<Long>` 的响应和 JSON 列（`post_ids`、`menu_ids`、`data_scope_dept_ids`）按 Java `HashSet<Long>` 的迭代顺序输出与写入（`db.HashSetOrder`、`web.LongSet`）。同一个桶放到第 9 个元素时 Java 提前扩容（容量小于 64）或把该桶树化（容量达到 64），这两个分支不模拟（第 13 节）。JSON 列读到空白文本时按 MyBatis-Plus `AbstractJsonTypeHandler` 得到 null，不是空集合。
- 存成文本列的切片类型（`db.LongSet`、`db.StringList`、`db.JSONList`）实现 `GormDataType()`。不实现时 nil 的 `Value` 推断不出列类型，gorm 把字段当关联解析失败，绕过配置的日志器向标准输出打印 `failed to parse field`，且每次查询重新解析 schema。新增同类类型照此处理。

## 5. Service 与错误

- Service 和 Repo 默认是具体类型。接口只用在两种情况：framework 反向调用业务（第 2 节），或者确实有多个实现，例如文件存储、推送发送器、验证码存储。
- 会失败的函数返回 `error`。业务错误带上 Java 的错误码和文案，由 `framework/web` 统一转成响应。service 不构造 HTTP 响应。
- 业务代码不用 panic 表达错误。意外的 panic 由统一的恢复中间件转成系统异常响应。
- 写操作先校验后落库，校验拆成 `validate` 开头的函数。
- Java 没有的缓存不加。缓存名、键格式和失效时机照 Java。

## 6. Repo、GORM、租户与数据范围

- GORM 只当查询构造用。不启用 AutoMigrate，不用 `gorm.DeletedAt`，不注册改写查询的全局回调或插件。
- repo 函数通过参数接收 `*gorm.DB`，在连接池和事务上都能运行。repo 自己不开启也不提交事务。
- 用结构体更新会跳过零值，而 Java 里 0 是有效取值（例如状态 0 表示开启）。更新时显式指定要写的列。
- 主键生成和逻辑删除都经 `framework/db` 的统一入口，各 repo 不自己处理。方言由连接决定（`db.Open` 按协议分派，`db.IsPostgres(gdb)` 判断），业务代码不写方言分支：
  - 主键：MySQL 用自增列；PostgreSQL 的表没有默认值，`db.InsertRow`、`db.Insert` 先取序列的 `nextval` 写入 `ID` 再插入，对应 Java 在 PostgreSQL 上的 `IdType.INPUT` + `@KeySequence`（MyBatis `SelectKeyGenerator` 插入前无条件覆盖主键，请求里带的 id 不生效）。序列为 `<表名>_seq`，`@KeySequence` 不同名的登记在 `db.sequenceOverrides`（9be291b 只有刷新令牌：`system_oauth2_refresh_token` 取 `system_oauth2_access_token_seq`，与访问令牌共用，见第 13 节）。
  - `deleted` 在 MySQL 是 `bit(1)`、在 PostgreSQL 是 `int2`，统一写 `deleted = 0`/`1`（`db.NotDeleted`、`db.MarkDeleted`）。其余 `bit(1)` 列在 PostgreSQL 是 `bool`：读写用 `db.Bit`（写入布尔参数，MySQL 驱动按 1/0 发送）。`tinyint` 在 PostgreSQL 是 `int2`，Go 用 `int`。
  - `datetime` 在 PostgreSQL 是不带时区的 `timestamp`：连接时注册按服务时区读写的编解码（`db.RegisterTimestamp`），写入先换到服务时区再取墙上时间，与 MySQL 的 `loc` 一致。PostgreSQL 存到微秒（MySQL `datetime` 只到秒），Java 同样写入带小数的当前时间。
  - 方言片段对照 yudao `DbTypeEnum`、`SqlDialectUtils`：`db.FindInSet`（MySQL `FIND_IN_SET(?, 列) <> 0`，PostgreSQL `POSITION(',' || CAST(? AS VARCHAR) || ',' IN ',' || 列 || ',') > 0`，SQL Server `CHARINDEX`），分批物理删除 `db.DeleteBatchByLessThan`（PostgreSQL 按主键子查询加 `LIMIT`，SQL Server 用 `TOP`），启动时的结构检查按 `DATABASE()`、`current_schema()` 或 `SCHEMA_NAME()`。
  - SQL Server（`db/sqlserver.go`）：主键用 IDENTITY，语义同 MySQL 自增；行锁写成表提示，更新锁 `XLOCK, ROWLOCK`，共享锁 `REPEATABLEREAD, ROWLOCK`（`UPDLOCK` 与共享锁相容，删套餐不会等正在创建的租户提交，不能代替 `FOR UPDATE`）；库没有开启 `READ_COMMITTED_SNAPSHOT` 时普通读会等其它事务提交，与 MySQL、PostgreSQL 不同，服务不改这个库级开关；命名锁用事务所有的 `sp_getapplock`；时间参数按服务时区的墙上时间以 `datetime2` 发送（驱动默认发 `datetimeoffset`，与列比较会差一个时区）。真库用例读 `YUDAO_TEST_SQLSERVER_URL`。完整服务的 HTTP 用例通过之前不算已支持，已跑过的范围见 [e2e/进度.md](../e2e/进度.md)。
  - 字符串比较是否区分大小写，MySQL 取决于列的排序规则，PostgreSQL 默认区分；两边各自与同一种库上的 Java 一致即可。
- `create_time`、`update_time`、`creator`、`updater` 由应用写入（PostgreSQL 的脚本没有 `ON UPDATE`）。
- 访问带 `tenant_id` 的表时，repo 函数必须有租户作用域参数，并从 `framework/tenant` 的入口取已经加好条件的查询句柄。租户不从 `context` 里隐式读取。拿到作用域却没有用在查询上，按缺陷处理。
- 每个业务模块有一份忽略租户的表清单，对应 Java 的 `@TenantIgnore` 实体，逐项写依据。清单之外的表默认按租户过滤。临时忽略租户要显式构造并写明原因。
- 联表时每张带租户的表都加条件。更新、删除、计数和存在性检查同样适用。插入时写入 `tenant_id`。
- Redis 缓存键按 Java 的规则加租户后缀，Java `yudao.tenant.ignore-caches` 列出的缓存名不加。
- 数据范围只作用于 `system_users`（`dept_id`、`id`）和 `system_dept`（`id`）。部门条件与本人条件取并集，两者都没有时返回空。在这两个 repo 里显式拼条件（`framework/datapermission` 的 `datapermission.Scope`，由 `web.DataScope` 按登录用户计算并缓存在本次请求里）。Java 用 `DataPermissionUtils.executeIgnore` 或 `@DataPermission(enable = false)` 跳过的地方（切换租户访问、用户类型不是管理后台、`validateUserForCreateOrUpdate`、创建租户、个人中心、子部门查询）同样显式传忽略。
- 受保护入口上缺少登录用户上下文时拒绝请求。关闭数据范围用显式参数并写明原因，对应 Java 的 `@DataPermission(enable = false)`。
- 业务 SQL 留在所属功能的 repo 里。`framework/db` 只放与业务表无关的方言辅助。
- `db.LikeIfPresent` 对应 `LambdaQueryWrapperX#likeIfPresent`：按 Spring `StringUtils.hasText` 判断，只有空白字符（Java `Character.isWhitespace`）的值不加条件。
- 按非主键条件取一行（管理接口写入前的查重，登录取用户与 OAuth2 客户端，公开接口取租户，按 key 读取参数配置值等）：Java 用 `selectOne`，Go 用 `db.SelectOne` 或各包行为相同的函数，库里已有多行时都按系统异常。这些列没有唯一索引，查重不排除并发写入或直接写库留下的重复。
- 应用层查重只是先查后写，不等于唯一约束：并发写入、绕过接口直接写库都可能留下重复数据。仓库的两份 SQL 只有主键和普通索引，这些列没有唯一索引，Go 不另加，也不声称接口写入的数据一定不重复。

## 7. 事务与提交后的副作用

- 需要原子性的多步写入，由最外层 service 开启一个事务。内层 service 和 repo 使用传入的事务句柄，任何一步返回错误都整体回滚。Java 方法指定了隔离级别时沿用（`db.ReadCommitted`，例如停用、删除用户的 `READ_COMMITTED`）。事务里的所有查询（包括唯一性校验、字典标签）都用事务句柄，不另取连接池连接；`YUDAO_DATABASE_MAX_OPEN_CONNS=1` 的 E2E 会卡住违反这条的代码。
- 先等锁、再读期间别人已提交的行时：MySQL 默认的 REPEATABLE READ 沿用事务里第一次一致性读的快照，等锁之后的普通查询看不到这些行。这类事务用 `db.ReadCommitted`，或者对要读的行加锁读（`clause.Locking`）。
- 加锁顺序固定，避免死锁：令牌是用户行 → 刷新令牌行 → 访问令牌行（签发、刷新、吊销一致）；租户与套餐是租户行 → 套餐行 → 角色菜单。下面几处一致性是 Go 的增强（Java 默认隔离级别、不加锁，第 13 节）：分配角色菜单对租户行、套餐行加共享锁再按套餐菜单过滤，修改租户对租户行加排他锁，再按编号升序对原套餐、新套餐行加共享锁（原套餐只用于互斥，不校验状态，允许从禁用的套餐迁出），创建租户对套餐行加共享锁；修改套餐先对套餐行加排他锁，再调整各租户的角色菜单，二者串行，不会留下套餐之外的授权。
- 事务句柄用参数传递，不放进 `context`。
- 确认提交成功后，最外层 service 直接清理相关缓存，再派发成功的操作日志和本次写入产生的推送。回滚或提交结果不确定时不派发成功事件。
- 请求的 `context` 在提交之前被取消时，`database/sql` 会回滚用它开启的事务，按整体回滚处理；已经提交的不受影响。提交之后的清缓存和派发，使用不随请求取消的 `context`。Java 只实跑过短信验证码签发：客户端断开后照常提交并发送一次（`e2e/tests/test_system_sms.py` 的断开用例），所以这个入口脱离请求取消。定时任务从写库开始同样脱离取消（第 9 节）。其它接口没有逐个对照。
- 权限撤销和令牌失效以数据库为准，查询失败时拒绝授权。普通缓存失效失败要记录，由 TTL 兜底。日志和在线推送尽力交付，进程崩溃时可能丢失。
- 不做提交后队列、`SAVEPOINT` 和 outbox。出现需要局部回滚或可靠投递的实际用例时再评估。

## 8. 认证、缓存与验证码

- 访问令牌和刷新令牌用 google/uuid 生成，去掉连字符，是 32 位小写十六进制。写入 `system_oauth2_access_token` 和 `system_oauth2_refresh_token`，访问令牌的 Redis 键是 `oauth2_access_token:{token}`。
- 令牌的租户语义照 Rust 评审收敛后的结果（`rust/AGENTS.md` 第 9 节）：按令牌值识别是全局的；刷新、登出只在令牌所属租户内进行；签发与撤销按同一顺序加行锁。
- 刷新在一个事务里：先锁用户行，再锁刷新令牌行；令牌已不在时返回「无效的刷新令牌」；过期按锁住后的当前行判断，过期时删除该组访问令牌和刷新令牌、提交、清 Redis，再返回 401「刷新令牌已过期」（先于用户状态判断，与 Java 一样过期就删）；没过期而用户停用或删除时返回「无效的刷新令牌」（第 13 节）。锁外的预读只用来定位租户和校验客户端，不据此判过期。
- 审计字段 `creator`、`updater` 照 `DefaultDBFieldHandler` 取本次请求的登录用户：匿名注册或登录时这两列写 SQL NULL；请求带着有效令牌时（包括登出、带令牌调登录或刷新）写该用户编号。登录日志、`system_users` 登录后的 `updater`，以及登录、刷新签发的访问令牌与刷新令牌行同理。
- 密码用 BCrypt，与 Java 双向互认，成本参数与 Java 不同（第 13 节）。
- 注册 `/system/auth/register` 由参数 `system.user.register-enabled` 控制，值不是 `true` 时拒绝。扫码登录是 `create-qrcode`、`confirm-qrcode`、`qrcode-login` 三个接口，只有确认要求登录。
- Redis 客户端用 go-redis。
- 验证码支持 `blockPuzzle`、`clickWord`、`pictureWord` 三种模式，默认 `blockPuzzle`，一次部署配置一种。引擎和存储接口放 `framework/captcha`，HTTP 接口、配置和登录时的二次校验在 system。
- 一级挑战和二级票据都只能消费一次，用原子的取出并删除实现。二级票据为空串时报不能为空，纯空白按已失效处理（同 AJ-Captcha）。键格式与 Java 一致。
- 服务端逻辑自实现：挑战生成、距离或坐标判定、过期与原子消费、登录票据。AJ-Captcha 官方的 Go 示例（module `github.com/TestsLing/aj-captcha-go`）和 Java 只用来对照接口、图片格式和前端行为，滑块和点选按它们对照，`pictureWord` 按 Java 的 `PictureWordCaptchaServiceImpl` 实现。第三方依赖只用于通用的图像合成和字体渲染，标准库能满足时优先用标准库。三种模式用同一个引擎接口，经 go-redis 存取。复用素材（底图、字体）时保留各自的许可。
- 验证按 Java 和 Vue3 的约定，覆盖获取、校验、登录时的二次校验，以及失败、过期和重复提交。

## 9. 调度、推送、文件与代码生成

- **调度**：`infra_job` 保存任务定义，不读写 `qrtz_*`，`sql/` 不变。执行日志、失败重试、同步由应用层实现。默认是本地模式：只运行一个调度实例，停机期间错过的触发不补跑，重启后从下一次有效触发开始。多实例部署走下面的集群模式，两种模式共用 Cron 实现。
  - Cron 移植 Quartz 2.5.2 `CronExpression`（Apache-2.0；同目录 `LICENSE` 为许可全文，`NOTICE` 写明 Terracotta、IBM 两项原版权、原作者、改写声明与分发要求，两个改写文件的文件头带原版权、许可与改写声明；Quartz 2.5.2 的 jar 与 sources jar 不含 NOTICE）：`cron.go`、`cron_next.go` 逐行对应解析与 `getTimeAfter`（含名称后多余字符被忽略、99/98 标记、`Integer.parseInt` 认 Unicode 数字、`toUpperCase(Locale.US)` 的特殊大小写、`MAX_YEAR` 为当年加 100），`calendar.go` 模拟宽松 `GregorianCalendar` 与 ZoneInfo 的墙上时间换算（夏令时缺口取跳变之后、重叠取第二次），`javachars_gen.go` 由 JDK 17.0.17 生成。年份字段的取值不受 Quartz 校验，展开有界：大于 2999 的取值统一记为哨兵 3000（`getTimeAfter` 遇到即返回 null，取哪个值结果相同，也避开年份过大时的毫秒溢出），不大于 0 的跳过；整个表达式各字段、各段的展开按 Java 循环的迭代次数合计（年份按迭代次数、其它字段每个取值计 1，`L`、`W`、`#` 等不经集合展开的日历取值同样计 1），超过 2^20 时按表达式不正确拒绝；分词之前先限长度 64 KiB（字节），超过的同样按不正确拒绝（第 13 节）。`TestCronMatchesQuartz` 读 `testdata/quartz_probe.tsv.gz`（Quartz 2.5.2 实跑 9740 条：go-quartz 对照的 4000 条、夏令时 1500 条、字符级随机 4000 条、毫秒起点 240 条），原 4000 条必须全部执行，本机时区库与 JDK 不同的 Africa/Casablanca 样本（只在夏令时扩展组）跳过（上限 200 条，当前 135 条），其余全部一致。年份边界分两组：Java oracle 组 `TestCronYearBoundMatchesQuartz` 读 `testdata/year_bound_probe.tsv`（35 个年份与溢出边界表达式 × 3 个起点 × 2 个时区，每条独立 JVM 实跑的 210 条），逐条一致；Go 纯逻辑组 `TestCronYearExpansionIsBounded` 没有 Java 结果可比：Java 在 256 MB 堆下耗尽内存的 5 个表达式（如 `1970-2147483647`、`3001-2147483646`、`0-2147483647/2`）与一个回绕表达式在 Go 报表达式不正确，超过 2999 的单值与范围只留哨兵。两组每项都有 1–2 秒上限、整组 10–20 秒上限（纯逻辑组里合计预算的 4 项要走满约 2^20 次，每项 10 秒、合计 60 秒，`-race` 下同样适用；`TestCronBudgetCoversCalendarBranches` 逐类核对日历取值的计数，`TestCronLengthIsBounded` 核对长度上限），超时立即失败；跑这两组时 `go test` 同样带 `-timeout`。
  - 调度器 `framework/job.Scheduler`：每个调度中的任务一个计时 goroutine，按 Cron 与服务时区（`YUDAO_TIME_ZONE`）算下一次触发；处理器在独立 goroutine 执行，同一处理器（Java 的 JobKey 即处理器名）同一时刻只执行一次：到点时仍在执行（含重试）则等它结束，等待期间错过的时刻随后逐个补上，落后超过 60 秒（Java 配置的 `misfireThreshold`）的合并成一次，等待中暂停、删除、替换的作废。手动触发同样排队。`Schedule` 先算第一次触发：表达式不能解析、没有下一次触发或计算出错时只停止旧的调度、不登记、返回 false（启动与「同步」的计数只算返回 true 的）。到点后先在锁内确认计时所属的 entry 仍是该任务当前的调度（替换、暂停、删除、停止后不执行）；之后没有下一次触发（自然耗尽）或计算出错时移出调度，不动已替换它的新 entry。删除任务（`Remove`）取消它排队中、尚未开始的手动触发，暂停（`Unschedule`）不取消。每次尝试先写 RUNNING 日志、写失败则不执行处理器；失败按 `retry_count` 与 `retry_interval`（毫秒）重试，`execute_index` 从 1 递增；处理器 panic 记为失败；返回 nil 时不写结果。执行日志的创建与记结果各自限时 10 秒、不用处理器的 ctx，处理器被取消后结果照常写入。停止服务时不再触发、不再开始新的尝试（含已到点、尚未写日志的第一次），重试等待与排队的手动触发立即结束；等计时 goroutine 与执行中的处理器至多 10 秒，到期取消处理器的 ctx（写日志期间到期的不再开始处理器、记失败结果），再至多等 3 秒让响应取消的处理器写完日志。等待计时、等待处理器与写执行日志共用这一个总期限（至多 13 秒）：返回前取消执行日志的 ctx，随后关库，不响应取消的处理器之后不再写库，日志停在 RUNNING。
  - 停止服务的顺序（`app.Run`）：收到 SIGTERM 或 Ctrl-C 后先 `Scheduler.Standby`（`Stop` 的第一步，不等待：不再触发、不再开始新的尝试、不再登记调度，正在执行的处理器继续），再 `http.Server.Shutdown` 排空进行中的请求（10 秒），然后 WebSocket、后台短信与邮件，最后由延迟的 `StopJobs` 等处理器结束、关库。对照 Spring 按 SmartLifecycle 阶段从高到低停止：`SchedulerFactoryBean`（phase `Integer.MAX_VALUE`，`stop()` 调用 Quartz `standby()`，spring-context-support 6.2.19 字节码核对）先于 `WebServerGracefulShutdownLifecycle`（Spring Boot 3.5.16 的 `SMART_LIFECYCLE_PHASE` 为 2147482623，即 MAX_VALUE - 1024），之后才销毁 Bean（Quartz `shutdown(true)`）。排空期间完成的请求照常写库；改为开启的任务不再调度（Quartz standby 时同样不触发）。普通 SIGTERM 实跑在 `e2e/go/test_app_shutdown.py`（第 11 节）。
  - 创建、修改时解析一次 Cron。写库前计算第一次触发，写库后在同一事务提交前重算（`writePlanned`）。写库期间最后一次触发已过则回滚并报系统异常。第一次触发含当前这一秒（`Cron.FirstFire`，Quartz 的起始时间去掉毫秒、从前一秒起算），「同步」相同；已过的由 `Scheduler.ScheduleFirst` 立即触发。恢复时第一次触发取暂停时刻（暂停的任务不能修改，即 `update_time`）之后的第一个时刻，错过的按落后 60 秒的规则补上。写库出错、是否提交不确定时，重读到相同表达式且仍开启的任务沿用最近一次成功计算的时刻。
  - 处理器：infra 的 `jobLogCleanJob`、`accessLogCleanJob`、`errorLogCleanJob`（保留 14 天，每批 100 条），system 的 `tokenCleanJob`（刷新令牌、访问令牌过期 14 天后物理删除）与 `demoJob`（每个未删除的租户一项「用户数量：N」，键顺序按 `ConcurrentHashMap` 依次放入后的遍历顺序，`system/job/chm.go` 模拟 JDK 17 的放入、树化、扩容与搬迁，`TestConcurrentHashMapOrder` 对照 600 组实跑）。其它模块的处理器（ai2、cms、pay 等）没有登记。
  - 清理的截止值（执行日志、访问日志、错误日志的 `create_time`，刷新令牌、访问令牌的 `expires_time`，五张表共用 `db.CleanBefore`）：`db.CleanCutoff` 照 Java `LocalDateTime.now().minusDays(14)`，取服务时区的墙上日期时间按日历减天数、保留墙上时刻，不再经过时区规则（夏令时跳过的时刻照样保留，如 Europe/Berlin 2026-03-30 02:30 减 1 天为 2026-03-29 02:30，`time.AddDate` 会规范化为 03:30；重复的时刻也不选偏移），以墙上值文本（微秒，多余的位截去）交给 MySQL，与列的墙上值比较，各批相同。`TestCleanCutoffMatchesJava` 对照 JDK 17.0.17 实跑的 9 条（含柏林、纽约的跳过与重复时刻、跨月与闰日）；五张表的实际删除在 E2E（默认时区，截止前 30 秒删除、截止后 2 分钟保留）。
  - 启动时读 `infra_job`，只调度处理器已登记的开启任务；「同步」按库重建调度（处理器未登记的开启任务也调度、到点写失败日志，暂停的停止调度，库里已没有的按删除处理，含只有排队中手动触发、不在调度中的任务：排队随之取消）。任务的改动与调度对齐由 `infra/job.Service` 的一把进程内锁串行（本地模式只有一个调度实例；这把锁不是持久认领，不约束其它进程与直接写库）：创建与修改的处理器名查重、写库、替换调度在锁内，同一处理器名的并发创建或改名只有一个成功；「执行一次」在锁内确认存在后排队，删除之后不会再排队。等锁、校验与查询用请求的 ctx（请求在开始写库之前取消时不再等锁、不做改动，取得锁与取消同时就绪时同样按取消处理），从写库开始改用 `context.WithoutCancel` 加 60 秒时限（长于 MySQL `innodb_lock_wait_timeout` 默认的 50 秒；同操作日志、短信与邮件的写法），写库成功后按写入的值替换调度、不再读库，客户端断开不会留下已提交而未同步到调度的状态。写库返回 MySQL 自己的错误（如主键冲突，单条语句在自动提交下没有写入）时保持当前调度；其它错误（连接中断、超时，是否已提交不确定）时另以 10 秒时限重读本次请求涉及的任务、按库对齐调度：修改、删除按编号，创建只认与本次写入的各列一致的行（含创建者、前后 1 秒的创建时间，显式编号时再比较编号）；重读也失败时保留当前调度并记日志，由「同步」对齐。
- **两种模式共用的执行约束**（其它语言的规范引用本条）：
  - 处理器可能阻塞，调度时钟、认领和续租不能被处理器卡住。Go 在独立的 goroutine 里运行处理器；做不到同进程并行的运行时，按各自规范把处理器放到独立的执行进程。
  - 手动触发（「执行一次」）的 HTTP 接口与 Java 一样提交后立即返回，不等待执行结果。后台执行一次：本地模式下与同一处理器的其它执行串行，集群模式下先取得该任务的租约再执行。手动触发不推进 Cron 水位，失败不重试（家族已确认的做法）。
  - Java 侧的依据：固定 Java 的 `SchedulerManager` 只在 Cron 触发器上放重试参数，手动触发器不带，`JobHandlerInvoker` 读不到时按 0 次处理。Quartz 2.5.2 执行时把 JobDetail 和本次触发器的数据复制进一个新的合并 map，`@PersistJobDataAfterExecution` 只持久化 JobDetail 自身的数据（RAMJobStore 和 JDBC JobStore 都是），不写合并 map，所以 Cron 的重试参数不会留给之后的手动触发。
  - 证据边界：上面的 Quartz 源码已核对；独立的 Quartz 2.5.2 RAMJobStore 样板实跑过一次，Cron 的重试参数设为 3，先执行 Cron 再手动触发同一任务，手动读到 0，JobDetail 里没有留下重试参数。完整的 Java 应用和 JDBC JobStore 没有实跑。手动失败不重试按此视为与 Java 一致；以后实测不同时，记入各语言「与 Java 的差异」一节，家族做法不变。
- **集群模式**（键名、令牌与租约六语言共用；忙时到点的触发在 Go 里等锁释放后再认领，其它语言以各自规范为准）：通过 `YUDAO_JOB_CLUSTER_ENABLE=true` 开启，默认 `false`。各实例用本地 Cron 计算计划时刻，Redis 负责去重与互斥。调度认领不用数据库锁，不改表。创建与修改任务的写事务另持有数据库命名锁（`db.WithNamedLock`）并在锁内重新查重，多个实例同时保存同名处理器时只有一个成功，其余报 1_001_001_001，对应 Quartz 持久化存储中 JobKey 唯一。
  - 同一部署共用 Redis。用 `job:{处理器名}:任务编号:last` 记录最后处理的 UTC 计划时刻（秒），用 `job:{处理器名}:lock` 保存处理器的执行锁。两键用相同的处理器哈希标签，保证 Redis Cluster 同槽。时间标记不随解锁删除。
  - 自动触发用 `framework/job/claim.lua` 按 Redis TIME 计算迟到时间，宽限 5 秒。本机时钟快于 Redis 时返回 `early` 和还差的毫秒，不取锁，等到点后用同一计划再认领，等待合计不超过宽限，停止服务时不再等。差得超过宽限（`early`）或已迟到超过宽限（`expired`）时跳过并记 WARN。计划时刻不晚于已记录值或请求失败时同样跳过。否则用唯一持有令牌和 `SET NX PX` 抢执行锁，取得后才记录该时刻。忙时不记录，每 200 毫秒再认领一次，锁释放后只有一个实例成功。等过锁的触发、等待期间已到点的后续触发和加入调度时已过的第一次触发不算迟到，不受宽限限制，落后超过 60 秒的合并成一次。等锁期间任务暂停、删除或替换的不再认领。手动触发只排队取执行锁，不读写计划时刻。
  - 各实例每秒重读 `infra_job` 同步变更，保留未变更任务的计时器。取得执行锁后普通读库复核：任务已删除或换了处理器时不执行。自动触发还要求任务开启、库里的表达式在这个计划时刻触发，满足时按库里的参数与重试配置执行，因为计划时刻已经认领，其它实例不会补上。手动触发按点击时的参数执行。发现配置过期时立即刷新调度。每次实际尝试先写 `infra_job_log`，写入失败不调用处理器。日志只记录执行结果，不用来认领。
  - 租约 30 秒，执行及重试等待期间每 10 秒续租，重试前也续租。`framework/job/owner.lua` 续租和释放时原子核对持有令牌。Redis 不可用时不降级为无锁执行。失锁后尽力取消并停止重试。Redis 切换丢写、清库或失锁后旧处理器未退出仍可能重复执行，外部副作用需要业务幂等。
  - 验证：HTTP 用例是 `e2e/tests/test_job_cluster.py`（第 11 节）。设置 `YUDAO_TEST_REDIS_URL` 后，`TestClusterClaims`、`TestClusterExecution` 覆盖宽限、忙锁、重复认领、失锁后不重试、手动等锁与令牌校验，`TestClusterWaitsForRedisClock` 覆盖本机时钟偏快时等到点再认领，`TestClusterBusyDelaysFires`、`TestClusterBusyPaused` 覆盖忙时到点的逐个补上与等锁期间暂停，`TestClusterPassedFirstFire` 覆盖加入时已过的第一次触发。设置 `YUDAO_TEST_MYSQL_URL`、`YUDAO_TEST_POSTGRES_URL`（已导入根 SQL 的独立库）后，`TestClusterSavesUniqueHandler` 用单连接池的 4 个实例同时新建与改名成同一处理器，断言只有一个成功。
- **推送**：按 Java 分成 `framework/websocket` 与 `framework/sse` 两个包（各自的会话、发送器），infra 对 system 的发送入口是 `internal/infra/api` 的 `WebSocketSenderAPI`、`SseSenderAPI`（Java `api/websocket`、`api/sse`）。公告推送按 Java 的 `transport` 参数选择，两套连接分别验收。`YUDAO_WEBSOCKET_SENDER_TYPE` 与 `YUDAO_SSE_SENDER_TYPE` 分别配置为 `local`（默认）、`redis`、`rabbitmq`、`kafka` 或 `rocketmq`。发布实例只通过订阅投递一次。Redis 复用 `YUDAO_REDIS_URL`，频道为 `RedisWebSocketMessage` 和 `RedisSseMessage`。其它发送器分别使用 `YUDAO_RABBITMQ_URL`、`YUDAO_KAFKA_BOOTSTRAP_SERVERS`、`YUDAO_ROCKETMQ_NAME_SERVER`，按协议用 `YUDAO_WEBSOCKET_SENDER_` 或 `YUDAO_SSE_SENDER_` 加 `TOPIC`、`CONSUMER_GROUP`、`EXCHANGE`、`QUEUE` 覆盖名称，默认前缀为 `yudao-server-websocket`、`yudao-server-sse`。RocketMQ 预建主题。RabbitMQ 用 amqp091-go 的自动恢复和独立队列，断线后每秒重试直到恢复或停止服务，断线期间发布返回错误；Kafka 用 franz-go 从启动时各分区末端读，组名作客户端标识，不加入消费组，主题不存在时才创建，增加分区后需要重启各实例才会读新分区；RocketMQ 用 rocketmq-client-go 的广播模式。SSE 仍需 `YUDAO_SSE_ENABLE=true`。订阅端收到的 `messageType`、`eventId`、`timestamp` 可以为 null，照常投递；会话或连接编号为空串时按没有指定处理（同 Java）。
  - WebSocket（`framework/websocket`）：`YUDAO_WEBSOCKET_ENABLE` 默认 true（`yudao.websocket.enable`），为 false 时不登记 `/infra/ws`（已登录 404、匿名 401），`get-config` 的 `websocketEnabled` 为 false，发送入口什么也不做，不订阅跨实例频道，与 SSE 的开关互不影响。`/infra/ws` 登记在根路由上、接受所有方法（Spring 的处理器按路径匹配，Spring Security 对这个路径整体放行），不经过租户守卫与 API 日志。令牌照常由 `Authenticate` 从请求头或 `token` 参数取得，不比对用户类型，刷新令牌同样可用；取不到登录用户时不升级，响应 200、无响应体（`LoginUserHandshakeInterceptor` 返回 false）。之后按 Spring 6.2.19 `AbstractHandshakeHandler#doHandshake` 的顺序校验：非 GET 405 并带 `Allow: GET,CONNECT`，`Upgrade` 整值不是 `WebSocket`（不区分大小写）400「Can "Upgrade" only to "WebSocket".」，`Connection` 按逗号拆分后没有 `Upgrade` 或 `upgrade` 400「"Connection" must be "upgrade".」，缺 `Sec-WebSocket-Key` 400，版本不是 13 时 426 并带 `Sec-WebSocket-Version: 13`；这些响应不带 Content-Type。任何来源都可以连接，客户端请求时协商 permessage-deflate。
  - 会话记下登录用户（类型、编号、租户）与合法的 `clientId`（`^[A-Za-z0-9_-]{1,64}$`，不合法按没有）；同一用户、同一 `clientId`、同一租户的旧会话先移除，再以 4001 `REPLACED` 关闭。同一会话的写入串行，单次写入超过 5 秒或失败时断开。
  - 消息：空消息跳过；文本恰为 `ping` 回 `pong`；其余按 `{type, content}`（Jackson 规则，`web.DecodeJSON`）解析后交给同类型的监听（`websocket.Listener`），解析失败、类型为空、没有监听、监听 panic 都只记日志，连接保持。二进制消息以 1003「Binary messages not supported」关闭；文本解码后超过 8192 个 UTF-16 码元以 1009、无效 UTF-8 以 1007 关闭，原因文案取 Tomcat 10.1.55。演示监听 `demo-message-send`（`internal/infra/websocket`）：`toUserId`（Jackson 规则，空串为 null）有值时单发给该管理员，否则群发给全部管理员，都限定在发送者的租户内。
  - 发送（`websocket.Sender`）：信封 `{"type","content"}`，content 是业务对象序列化后的 JSON 文本（`web.Marshal`），信封再序列化一次；按用户、按用户类型、按会话三种目标，传入的租户非 nil 时只发给这个租户的会话（会话目标同样校验租户），nil 时不过滤。停止服务时对全部会话发 1001 并等读循环退出。
  - SSE（`framework/sse`）：`YUDAO_SSE_ENABLE` 默认 false（`yudao.sse.enable`），关闭时不登记 `/infra/sse/*`（已登录 404、匿名 401），`get-config` 的 `sseEnabled` 为 false、路径与间隔为 null，`send-demo` 先校验请求体、再判 `infra:sse:send`，之后 501「SSE 未开启，请配置 yudao.sse.enable=true」，发送入口什么也不做。打开后 `YUDAO_SSE_HEARTBEAT_INTERVAL`（默认 25s）、`YUDAO_SSE_EMITTER_TIMEOUT`（30m）、`YUDAO_SSE_RETRY_INTERVAL`（5s）、`YUDAO_SSE_SEND_TIMEOUT`（3s）写成 Go 时长或毫秒整数，至少 1ms；`YUDAO_SSE_MAX_SEND_FAILURES`（3）至少 1。路径固定 `/infra/sse`。
    - `GET /infra/sse/connect`、`POST /infra/sse/close` 登记在根路由上，要求登录（`web.NonAPIGuard`：未登录 401 的统一结果，不过租户守卫，没有 API 日志，切换租户照常），其它方法已登录时 405。`clientId`（`@RequestParam String`，多个值逗号连接）非空且不符合 `^[A-Za-z0-9_-]{1,64}$` 时 400、空响应体；停机中 503、空响应体。成功时响应头 `Content-Type: text/event-stream;charset=UTF-8`、`Cache-Control: no-cache, no-transform`、`X-Accel-Buffering: no`，HTTP/1.x 加 `Connection: keep-alive`，分块传输。
    - 帧照 Spring 6.2.19 `SseEventBuilderImpl`：首帧 `retry:{重连毫秒}`、`event:connected`、`data:{connectionId,heartbeatInterval,retryInterval,serverTime}`；业务消息 `event:{类型去掉 CR/LF，hutool 空白时为 message}`、`id:{事件编号}`、`data:{type,content,eventId,timestamp}`（content 是业务对象序列化后的 JSON 文本）；关闭 `event:close`、`data:{reason,reconnect,message}`；心跳为注释 `:ping {毫秒}`；每个事件以空行结束。data 是单行 JSON，不需要按行拆分。连接编号 `sse:` 加 32 位十六进制，事件编号 32 位十六进制（随机 UUID 去连字符）。
    - 连接按「租户:用户类型:用户编号」索引，同一用户、同一非空 `clientId` 的新连接顶替旧连接（旧连接先移出索引，再收 `close` REPLACED 后结束）。`/close` 的 `connectionId` 必填（缺参 400），不在本节点返回 false，租户、用户类型、用户编号任一与登录用户不同 403，否则发 `close` CLIENT_CLOSE 后返回 true。同一连接的写出由发送锁串行化：等锁超过发送超时跳过本条并记一次失败，连续达到上限时移除；写出失败、连接超时（30 分钟）直接结束、不发 `close`。心跳按固定间隔（上一轮结束后再计时）检查全部连接：登录令牌的过期时间已过发 `close` TOKEN_INVALID，超过 3 个周期没有成功写出按僵尸连接移除，否则发心跳，写出失败移除。停止服务时由 `http.Server#RegisterOnShutdown` 先拒绝新连接、向全部连接发 `close` SHUTDOWN（reconnect 为 true）并结束响应，`Shutdown` 才不会一直等这些长连接（Java 的 `SseHeartbeatScheduler` 生命周期先于 Web 服务优雅停机）。
    - 发送（`sse.Sender`）：指定连接时连接不属于消息租户不投递；用户类型加用户编号时发给该用户（租户为 nil 时不按租户过滤）；只有用户类型时发给该类型的全部用户。`send-demo`（`{toUserId?, text}`，text `@NotEmpty`、不超过 500 个 UTF-16 码元）发 `demo-sse-test`，内容 `{fromUserId,text,single}`，没有 toUserId 时发给请求租户的全部管理员，返回事件编号。
  - 凭据复核（`security.TokenCheck`，`framework/security/recheck.go`）：WebSocket 与 SSE 每隔复核间隔（第 1 节「配置」）用建连时的令牌重新校验。令牌失效时 WebSocket 以 4401 `TOKEN_INVALID` 关闭，SSE 发 `close` TOKEN_INVALID 后结束；复核时数据库或 Redis 出错只记警告、保留连接。只复核令牌，不查用户是否停用。
  - 公告推送（`/system/notice/push`）：先按 `id` 查当前租户的公告，不存在按系统异常（hutool `Assert.notNull`），再看 `transport`（`@RequestParam defaultValue` 规则，`web.Params.DefaultString`：缺参或空串为 `WEBSOCKET`，多个值逗号连接，区分大小写），其它值 400「推送方式必须是 WEBSOCKET 或 SSE」；内容是 NoticeDO 经 Jackson 的属性顺序（`BaseDO` 的 createTime、updateTime、creator、updater、deleted 在前，Java 实跑），发给请求租户的全部管理员。Java 不开事务，查到即同步发送，Go 相同。
- **文件**：`FileClient` 接口，`storage` 取值照 Java（DB 1、LOCAL 10、FTP 11、SFTP 12、S3 20），五种存储各自验收，不能用一种的验收代替另一种。
  - 存储器（`internal/infra/file`）：DB（`infra_file_content`，读取取同配置同路径 `id` 最大的一行，Java `DBFileClient#getContent` 同样按 `id` 排序后取最后一行）与 LOCAL（`basePath` 下的普通文件，经 `os.Root` 限定在 `basePath` 之内；上传先写同目录的临时文件再改名替换；读取按打开后的句柄判断普通文件，目录、命名管道等按不存在）。FTP、SFTP、S3 的客户端库见第 12 节，每次请求按配置新建客户端，FTP、SFTP 每次操作新建一条连接（第 13 节）；连接 3 秒、每次读写 10 秒，照 Java 的 `CONNECTION_TIMEOUT`、`SO_TIMEOUT`。`storage` 不在枚举里时按系统异常（`errUnknownStorage`）。
  - FTP（`ftp.go`）：文件在 `basePath/path`。`mode` 照 hutool `FtpMode.valueOf` 只认 `Active`、`Passive`，其它值按系统异常；被动模式使用 jlaffaye/ftp，主动模式使用标准库 net/textproto，以控制连接本地地址发出 PORT 或 EPRT，仅接受同一服务器 IP 回连。上传按 hutool `Ftp#mkDirs` 的切分逐级进入目录、进不去就创建，同名覆盖，返回 `formatFileUrl` 的地址；下载时目录或文件不存在（应答 550）返回 404，其它失败按系统异常；删除时目录进不去按系统异常，DELE 被服务器拒绝（含文件不存在）照 hutool `deleteFile` 不报错。
  - SFTP（`sftp.go`）：文件在 `basePath/path`，密码认证（另答键盘交互的提问），不校验主机密钥（与 Java 相同，第 13 节）。上传先建父目录，再截断覆盖写；下载与删除时文件不存在或是目录按系统异常（JSch 的 `get`、`rm` 抛异常，Java 不返回 null）。pkg/sftp 没有逐次读写时限，每次远程操作超过 10 秒由定时器关闭连接。
  - S3（`s3.go`）：访问域名、endpoint、预签名 endpoint 与区域照 `S3FileClient#doInit`（`buildDomain`、`buildEndpoint`、`buildPresignerEndpoint`、`resolveRegion`，`resolveRegion` 起点越过终点时照 Java 的 `StringIndexOutOfBoundsException` 按系统异常），`presignDomain` 由本地签名一次得到；`enablePathStyleAccess` 为 true 时路径风格，否则虚拟主机风格；`enablePublicAccess` 为 null 按公开。endpoint 只能是不带路径、查询串、用户信息的 http 或 https 地址（minio-go 的限制），否则按系统异常。上传先落本机临时文件再按长度单次 PUT，返回 `presignGetUrl`：公开为 `domain/按段编码的对象名`，私有为 24 小时 GET 预签名，对象名是 SVG、HTML、XML 等可携带脚本的类型时带 `response-content-disposition=attachment`；读取不存在的对象按系统异常（SDK 抛 `NoSuchKeyException`），删除不存在的对象照常成功。`/presigned-url` 返回主配置的 24 小时 PUT 预签名地址、访问地址、配置编号与路径；DB、LOCAL、FTP、SFTP 照 Java 抛「不支持的操作」，按系统异常。
  - 验证：地址推导、区域、预签名与公开地址、FTP 目录切分与模式在单元测试（`s3_test.go`、`remote_test.go`，SFTP 另用进程内的 SSH 服务端）；真服务的读写在 `e2e/tests/test_infra_file_storage.py`（`run.sh --file-storage`，第 11 节）与 `remote_integration_test.go`（读同一组 `E2E_FILE_*`，未设置时跳过，默认 `go test` 不跑）。云厂商（阿里云、腾讯云、七牛云、华为云、AWS）的对象存储只核对了地址推导。
  - 配置 JSON（`infra_file_config.config`）照 Java `JsonUtils`：先写完整类名 `@class`，再按 Java 字段声明顺序写全部字段（null 也写）。读取先按完整类名、再按最后一个 `.` 之后的简单类名匹配，都不匹配时按系统异常（Java 反序列化失败）。请求里的 `config` 按 hutool `JSONUtil.toBean` 的转换规则（字符串、整数、布尔各自的宽松转换，用例来自 hutool 实跑）转换后，按 Java 的约束校验。字符串字段收到 JSON 数字时照 Java 的两次转换：整数照写（`-0` 写成 `0`），小数先按 `Double#toString` 再按 `BigDecimal#toString` 写（如 `1e-7` 写成 `1.0E-7`、`1e21` 写成 `1.0E+21`），溢出的写成 `Infinity`、`-Infinity`（`TestConfigNumberToStringMatchesJava`，39 条，JDK 17.0.17、hutool 5.8.48、Jackson 2.21.4 实跑）。
  - 主配置按 `selectOne`：没有或多于一行时按系统异常。配置每次查库，改配置立即生效；本进程建过的客户端不移除（第 13 节）。
  - 类型识别在 `file/filetype`：标准库移植 tika-core 3.3.1 的 `MimeTypes` 检测路径并内嵌同一份 `tika-mimetypes.xml`（Apache-2.0，见 `NOTICE`），用例表与差分模糊测试来自 Java 探针。上传白名单、图片与 `.bin` 的扩展名一致性、补扩展名、按 SHA-256 命名空文件名、路径与文件名校验、`removeUrlQuery`、下载的 `writeAttachment` 响应头，与 Java 探针的 452 条工具函数用例和 22243 条「语料 × 文件名」上传与下载用例逐条一致（`testdata/java_probe.jsonl`、`upload_probe.tsv.gz`）。
  - 下载 `/admin-api/infra/file/{configId}/get/**` 免登录、忽略租户：路径取原始请求 URI 里第一个 `/get/` 之后的部分（去掉查询串），按 `HttpUtils#decodeUrlPath` 解码（`+` 保持字面）；文件不存在返回 HTTP 404、空响应体；流式输出，不设 `Content-Length`，不支持 Range。测试上传的图片 `assets/erweima.jpg` 取自 Java 资源（MIT，`LICENSE-erweima.txt`）。
  - `/app-api/infra/file/*` 需要会员令牌，本项目没有会员登录，不登记：匿名 401、管理员令牌 403，与 Java 的响应相同。
- **操作日志与 API 日志**：操作日志用普通函数生成，由最外层 service 在提交成功后入队。应用日志里只记路径，不带查询串。
- **API 访问日志与错误日志**（`framework/apilog` 不依赖 Gin，`web.APILog` 组装记录，`internal/infra/logger` 实现写入与管理端）：
  - 中间件顺序 `Recovery → CORS → Firewall → APILog → Recovery → Authenticate`：Firewall 对应 Tomcat 的编码斜杠拒绝与 Spring Security `StrictHttpFirewall`（第 13 节），APILog 对应 Java 的 CacheRequestBodyFilter 与 ApiAccessLogFilter（Spring Security 外层），里面那层 Recovery 让处理器 panic 先按系统异常响应。CORS 预检在 APILog 之前结束，不记录。
  - JSON 请求（Content-Type 以 `application/json` 开头，不区分大小写）先把请求体读进内存再放回（上限同 `BindJSON`），之后的读取看到同样的字节与读取错误；超出上限时不缓存，日志里 body 为 null。
  - 只记 `/admin-api`、`/app-api`。进入时取参数表（查询串与表单、multipart 文本字段，多值逗号连接，遍历顺序按 Java HashMap）和请求体，结束后写访问日志。`request_params` 是 `{"query":"<JSON 字符串>","body":"<JSON 字符串>"}`，没有参数时为 null；错误日志的 query 是 JSON 对象、没有参数时为 `{}`。默认 16 个敏感键（`apilog.DefaultSanitizeKeys`）与 `@ApiAccessLog(sanitizeKeys)` 在 query 只删顶层、在 body 递归删除。body 按 Jackson 2.21.4 的规则解析再紧凑输出（`apilog.SanitizeJSON`，用例来自 Jackson 实跑）。
  - 结果码：经统一响应写出的（`web.Success`、`web.Fail`：处理器、拦截器、checkMultipart、404、405）记真实的 code 与 msg；过滤器阶段直接写出的（`web.failFilter`：令牌校验、401、TenantSecurityWebFilter 的 403/400/租户无效）记 0 与空串；下载等不经 CommonResult 的响应记 0。
  - 处理器信息：`Guard` 在 multipart 检查之后、切换租户之前（ApiAccessLogInterceptor 先于 TenantVisitContextInterceptor）登记路由，`operate_module`、`operate_name`、`@ApiAccessLog` 取自 `apilog/routes_gen.go`（由 `gen_routes.go` 从 Java 的 system、infra 控制器生成，`internal/app` 的测试要求每条已登记路由都在表里）；过滤器阶段失败、404、405、multipart 失败没有处理器信息，三列为 NULL 与默认 0。`enable=false` 不记访问日志，`requestEnable=false` 不记 `request_params`（错误日志照记）。
  - 用户：令牌认证成功才有用户编号，匿名为 0，用户类型按路径前缀。租户：取请求的租户编号（`tenant-id`，登录未带时为用户的租户），与路由是否忽略租户无关，都没有时为 0（Java TenantSecurityWebFilter 只在忽略租户的 URL 且没有租户编号时置 ignore，@TenantIgnore 切面在处理器返回后恢复；业务查询照常按路由忽略租户）；访问日志在切换租户换回之后写，记用户自己的租户；错误日志在异常处理时写，记访问的租户。访问日志的 creator、updater 写 SQL NULL，错误日志写当时的登录用户。
  - 错误日志只在系统异常时写（`web.Fail`、`web.failFilter` 收到非业务错误，以及 panic），业务异常与参数错误不写。`request_params` 截到 8000、`result_msg` 截到 512（UTF-16 码元，`apilog.MaxLength`，Java 在服务层截断），Go 在入队前完成（`Dispatcher.SubmitAccess`、`SubmitError`），排队的记录不持有完整请求体；其它列不截断，超出列宽时按 MySQL strict 的规则写入（超出部分只有空格与 `\t\n\v\f\r` 时截掉并告警、照常写入，有其它字符时写库失败、这条丢失），与 Java 一致；入队前换成落库结果相同的有界副本（`apilog.boundChars`、`boundBytes`：只有空白时留到列宽，否则列宽再加第一个非空白字符），所有字符串列都复制一份，不与请求头、请求行的原文共用底层内存，排队记录的大小有上限而落库结果不变（独立 MySQL 8.4.13 的对照在 `apilog.TestBoundMatchesMySQL`，设置 `YUDAO_TEST_MYSQL_URL` 才运行；样本含多字节字符写满列宽后只有空白、U+0085/U+00A0/U+1680/U+3000/U+FEFF 不算空白、无效 UTF-8 原值与副本同样被拒；`boundBytes` 只在边界落在合法多字节字符中间时退到字符起点，边界上的独立续字节或不完整序列留在超出部分）。
  - 写入在请求之外：`apilog.Dispatcher` 8 个协程、队列 10000，满了丢弃并记警告；停止服务时等队列写完（最多 10 秒）再关库。写入失败只记 ERROR 日志。
  - 管理端：`/infra/api-access-log/get`、`/page`，`/infra/api-error-log/get`、`/page`、`/update-status`（只有未处理的能改，状态值不校验）。两张表按租户读写。清理任务见「调度」的处理器。
- **代码生成**：用标准库 `text/template`，模板经 `embed.FS` 内嵌，开启 `missingkey=error`，Vue 模板使用独立的分隔符。改动后验证生成的 Go 能编译、SQL 输出正确、Vue 通过类型检查。
  - 实现（`internal/infra/codegen` 的 `engine.go`、`engine_go.go`、`templates/`）：Vue、TS、SQL 模板用 `<% %>`，Go 模板用 `{{ }}`；只含控制动作的行（if、else、end、range、赋值、注释等）去掉行首空白与换行，模拟 Velocity 的指令行。SQL 与 Vue3 Element Plus 的 `index.vue`、`{类名}Form.vue`、`api/.../index.ts` 移植 Java 9be291b8 的 `codegen/sql/sql.vm`、`codegen/vue3/**`，连同 `prettyCode`；Go 代码按 Gofmt 格式化。
  - 生成的 Go 文件：`go/internal/{模块}/{业务}/model.go`、`service.go`、`handler.go`、`errorcode.go`，对应 Java 后端的 DO、Mapper、Service、Controller 与 VO，用本仓库的 `framework/db`、`web`、`exception`，按租户读写，删除写删除人。文件顺序：Go 文件、`sql/sql.sql`、`index.vue`、表单、子表表单、API。错误码编号留 TODO 由使用者补。
  - Vben2 单表和独立子表输出 data.ts、列表、Modal 与 API，沿用 Java 9be291b 的 vue3_vben 结构。TestVben2MatchesJava 对 one 夹具的四个文件做逐字节比对。
  - 树表按 Java 的列表接口生成，父级列为可编辑的 Long，名称列须可编辑。生成物检查本租户父节点、上下级循环、同级重名和删除前是否有子节点。前端使用树选择器和 handleTree，去掉普通表的分页、批量删除。
  - 标准主子表将子表模型、按关联列查询和保存逻辑并入主表包。主表与子表事务内一起新增、差量更新和删除，关联值取主表主键，查询与删除同时受租户和关联列约束。更新时一对多子表省略或为 null 按系统异常回滚（同 Java 遍历 null 列表抛异常），传空数组才清空；含 null 成员时，判过权限、查过主表后才按系统异常回滚。一对一子表为 null 时不改旧数据。读取一对一子表、树表查同级重名时，多于一行按系统异常（同 Java `selectOne`）。无主键子表按主表编号整体替换，共享主键时不另取序列。业务表沿用生成包的租户、逻辑删除及审计列约定。
  - 下载按预览的同一组文件打 ZIP（DEFLATE，不含目录项），文件名 `codegen.zip`。
- **短信**（`internal/system/sms`）：
  - 管理端照 Java 的 `SmsChannelController`、`SmsTemplateController`、`SmsLogController`；渠道与模板的精简列表另有 `simple-list` 别名。模板保存前依次校验渠道存在且开启、编码唯一、渠道侧模板（经客户端查询，异常按 1_002_012_002 带根因文案，审核中、未通过各自报错），参数名按 `notify` 的 `\{(.*?)}` 解析。删除渠道前校验没有模板，批量删除不校验存在。
  - 发送照 `SmsSendServiceImpl`：模板 → 渠道 → 手机号 → 参数（按模板参数名的顺序取值，null 为缺失）；模板与渠道都开启时写 INIT 日志并在后台 goroutine 发送（Java 经 MQ 事件 `@Async`），否则写 IGNORE 日志不发送。日志的渠道编码取实际发送的渠道；认证验证码的日志正文与参数把验证码换成 `******`，渠道收到原值，管理端读出认证场景模板（`SmsSceneEnum` 的模板编码）的旧日志时同样遮蔽。后台建不出客户端时只记日志、日志停在 INIT（Java 的异常在 try 之外）；发送或写结果失败按 FAILURE 写回；后台 goroutine 的 panic 只记类型与栈，日志停在 INIT。发送用 `context.WithoutCancel` 加 2 分钟上限，停止服务时在关库前等发送结束，与 HTTP 停止共用 10 秒上限。
  - 回调 `/system/sms/callback/{aliyun,tencent,huawei,qiniu}` 免登录、忽略租户；华为云、七牛云照 `@RequestBody String` 空请求体 400，阿里云、腾讯云读 `HttpServletRequest` 再解析，空请求体为系统异常。表单 POST（华为云的实际格式）的参数先被 API 日志读走：`@RequestBody` 照 Spring 6.2.19 `ServletServerHttpRequest` 按参数表（查询串在前）重新拼成 `名=值&…`（`web.FormPostBody`，`URLEncoder` 编码），阿里云、腾讯云读到空串。结果有日志编号时按编号更新，否则按流水号 `selectOne`（多行为系统异常），找不到不报错；查找与更新都限定日志的渠道编码为回调的渠道（Java 不校验）。不验签（同 Java 的已配置协议，第 13 节）。华为云表单只按 `&`（与小写 `&amp;`）分隔，`;`、`%26`、`&AMP;` 都不分隔，百分号解出的字节按 `new String(bytes, UTF_8)` 解码，对照 Java 实跑。
  - 客户端（`client.go`）：阿里云 ACS3-HMAC-SHA256、腾讯云 TC3-HMAC-SHA256、华为云 SDK-HMAC-SHA256、七牛云 Qiniu 签名、钉钉调试渠道，地址、头、请求体与签名对照 Java 源码，时间、随机数可注入，单元测试与 Java 实测的样本逐字节一致；用到的 HashMap 遍历顺序、Hutool JSON 取值与 `decodeParamMap` 在 `map_utils.go`，期望值来自 Java 实跑。华为云的模板查询照 Java 不联网，只校验「模板编号 发送方」格式。
  - 验证码额度照 `SmsCodeServiceImpl` 与 `SmsCodeRedisDAO`：发送间隔按手机号加场景，当日条数按手机号，再用 Lua 原子占用 IP 当日与当前小时的额度（键 `sms_code_send_ip_count:{yyyyMMdd}:{ip}`、`sms_code_send_ip_hour_count:{yyyyMMddHH}:{ip}`，小时额度不足时归还当日额度）。IP 取 `X-Forwarded-For`。
  - 验证码签发按手机号串行：查最新一条到插入验证码，在持有数据库命名锁（`db.WithNamedLock`，锁名 `sms_code_send:{mobile}`）的读已提交事务里完成，提交后才释放，锁被占用时报发送过快。锁随会话或事务存在，不按租约过期。事务内只用该事务与 Redis，不另取连接。
    - MySQL 用独占连接上的 `GET_LOCK(SHA1(CONCAT(DATABASE(), ':', 锁名)), 0)`，先取锁再开事务，提交或回滚后 `RELEASE_LOCK`。只有返回 0 算被占用，NULL 等其它返回值与查询出错按系统异常；OceanBase 首次并发 `GET_LOCK` 可能返回 4016，此一瞬时竞争错误按忙锁重试，其他查询错误仍按系统异常；结果不确定时服务端可能已取得锁，丢弃该连接。释放不随请求取消、最多等 3 秒，出错、超时或返回值不是 1 时只记 WARN 并丢弃连接，返回值仍是事务的结果，已提交的验证码照常发送。
    - OceanBase 首次并发 `GET_LOCK` 同一名字时，几个会话可能都返回 1，所以持锁事务开头再调用 `db.LockOceanBaseRow`：插入由锁名算出的负数主键并随即删除，行锁保留到事务结束，同名的另一个事务在插入处等待，等锁超时（1205）按锁被占用处理。其它库上它直接返回。平时仍由 `GET_LOCK` 立即拒绝。新增使用 `db.WithNamedLock` 的功能时一并调用，参数里列出该表没有默认值的非空列。
    - PostgreSQL 用事务内的 `pg_try_advisory_xact_lock(hashtextextended(锁名, 0))`。
  - 验证码校验只认该手机号与场景最新的一条（跨租户取），租户不一致时报不存在，先于过期、已使用与错误次数；按记录编号计错误次数（`sms_code_validate_count:{id}`，达到 5 次报 1_002_014_006）。认领用「未使用」且手机号、场景、租户一致的更新，并发时只有一个成功。验证码写入请求的租户。
  - 验证码提交后的发送（`afterCommit`，经 `runBackground`）：签发事务提交后，查模板与渠道、写发送日志、启动后台发送整体交给计入停机等待的后台任务，脱离请求取消、只执行一次。
    - 准备的结果在互斥锁下交接，只归一方，具体错误恰好由一方交出。请求尚未取消，或取消时准备已有结果，返回该结果，由 HTTP 层记录错误，不另记 WARN。请求取消时准备尚未结束，立即返回「验证码已提交，请求已取消，短信在后台继续发送: context canceled」，准备之后出错由后台记 WARN `[SendSmsCode][请求已取消，验证码短信发送失败]`（带 templateCode）。
    - HTTP 入口（`auth/sms.go` 的 `sendSmsCode`）传入脱离取消的 `context`，客户端在提交前断开时照常提交并发送。上一条的取消分支只对自行传入可取消 `context` 的调用方生效。提交结果不确定（COMMIT 已执行而应答丢失）时按出错返回、不派发，库里可能留下验证码（第 7 节）。
  - 短信与邮件的停机：HTTP 排空与后台等待共用 10 秒（`app/server.go`）。请求处理中的准备算在 HTTP 排空里，客户端已断开的也算；渠道发送算在后台等待里。
    - 预算用尽时只记 WARN「停止服务时仍有短信或邮件在后台发送，不再等待」并关库退出；短信不取消在途的发送，邮件取消并再等 1 秒。没有持久化队列，不补发，此时日志可能停在 INIT、渠道请求是否到达对端不确定，同 Java 的进程内异步发送。
    - 退出码只看 HTTP 排空：`server.Shutdown` 超时为 1，后台等待超时仍为 0。HTTP 排空超时后仍在执行的请求，在后台等待结束之后才发起的发送不再等待，随进程中断。
    - 在途数用互斥锁下的计数与归零时关闭的通道（各包的 `inflight`），不用 `sync.WaitGroup`：排空超时后的请求可能在 `Wait` 期间或之后再发起发送，WaitGroup 要求从零开始的 `Add` 先于 `Wait`，会构成数据竞争。等待开始时那一批已结束即返回 true，在锁内一次判断（`settled`），由 `TestWaitSettledAcrossGenerations`、`TestWaitExpiredAcrossGenerations` 覆盖；停机边界由 `e2e/go/test_app_shutdown.py` 覆盖。
  - 认证：`send-sms-code`（找回密码场景开启验证码时先校验图形验证码，再查手机号对应的用户）、`sms-login`（登录日志类型 103，账号为手机号）、`reset-password`（使用验证码与改密码在一个事务里，同 Java 的 `@Transactional`）。
- **邮件**（`internal/system/mail`）：
  - 管理端照 Java 的 `MailAccountController`、`MailTemplateController`、`MailLogController`；三张表忽略租户，账号密码明文存取（同 Java）。删除账号前校验没有模板，批量删除不校验存在；模板保存只校验编码唯一（不校验账号），参数名取标题的（可重复）再接内容里标题没有的。日志的 `toMail` 按 `MyBatisUtils.findInSet`（`db.FindInSet`，MySQL `FIND_IN_SET(值, to_mails) <> 0`）精确匹配。
  - 发送照 `MailSendServiceImpl`：模板 → 账号 → 参数 → 收件人。当前管理员的邮箱（按请求租户读取、不套数据权限）排在收件人最前，非法地址按 Hutool `Validator.isEmail`（`email.go`，5039 条样本对照 Hutool 5.8.48 实跑）丢弃，收件、抄送、密送各自去重，没有收件人报 1_002_025_001，这些校验都在写日志之前。模板开启写 INIT 日志成功后用 `mq.Publish` 发布 `outgoing`，`NewService` 注册的 `doSendMail` 异步消费，停机时由 `mq.Local.Wait` 等待在途发送，关闭只写 IGNORE；后台读不到账号时只记日志、日志停在 INIT。日志的 `template_title` 是模板原标题；邮件标题替换参数后按 Java 的替换链反转义实体；正文替换参数后经 `FormatHTML`（Jsoup 规则，`<pre>` 改 `<div>`，完整文档输出整页）。
  - SMTP（`smtp.go`，对照固定基线实际使用的 Hutool 6.0.0-M22 + Angus Mail 2.0.5，Spring Boot 3.5.16 管理的版本；本机假服务端实跑）：`sslEnable` 为隐式 TLS；只开 `starttlsEnable` 时服务端声明才升级；服务端声明 `AUTH` 或 `AUTH=LOGIN` 时认证（明文连接同样认证）：LOGIN 优先、其次 PLAIN，`AUTH=LOGIN` 只在同时声明 `AUTH` 时让 LOGIN 可用，只声明 `AUTH=LOGIN` 时认证失败、不投递；PLAIN 收到额外的 334 时终止认证、不投递。账号的用户名、主机按 Hutool `StrUtil.isBlank` 为空白时回退为发件邮箱、`smtp.` 加邮箱域名（`MailAccount#defaultIfEmpty`）。RCPT 依次为收件、抄送、密送，密送不进邮件头；From、To、Cc、Subject 按 Java 实跑的宽度 76 折行（`header.go`，独立实现，不含 Jakarta Mail 源码）。连接、STARTTLS、认证、投递每步按账号 `timeout`（毫秒，0 时 60 秒）限时，整次发送不超过 10 分钟（不小于单步时限），到时关闭连接；邮件被接收后 QUIT 最多等 5 秒。结果写回 SUCCESS 与 Message-ID（`<随机串@本机名>`，不超过 `send_message_id` 列宽），或 FAILURE 与「SMTP 阶段 + 归一化原因（+ 应答码）」。后台发送的 panic 只记类型与调用栈，日志保持当时的状态。停止服务时与短信一起等后台发送结束，到 10 秒上限时取消仍在进行的发送（关闭连接，日志保持 INIT，同 Java 进程退出）。
  - 日志分页的 `toMail` 按 Hutool `StrUtil.isNotBlank`（`framework/common/util/str.IsBlank`，NBSP、全角空格、U+FEFF 等也算空白）决定是否加条件。
  - `jsoup.go` 移植自 Jsoup 1.24.1（MIT），`email.go` 的正则取自 Hutool 5.8.48，来源与许可全文在 `internal/system/mail/NOTICE`。
- **OAuth2 管理端**（`internal/system/oauth2/client`、`oauth2/token`、`auth/oauth2_token.go`）：
  - 客户端照 `OAuth2ClientController`、`OAuth2ClientServiceImpl`：表忽略租户；`client_id` 唯一；六个列表列按 JacksonTypeHandler 写 JSON 数组（null 成员写 `null`，请求里的集合用 `[]*string` 保留 null 成员），读取用 `notify.DecodeParams`；更新只写非 null 字段；单删校验存在、批量删除不校验，删除写 updater。`additionalInformation` 为空或 hutool `JSONUtil.isTypeJSON`（`framework/common/util/str`）。
  - 令牌：`/system/oauth2-token/page` 按请求租户、未过期、id 倒序；`delete`、`delete-list` 照 Java 经 `AdminAuthService#logout(token, LOGOUT_DELETE)`，逐个删除并记 202 登录日志（不更新最后登录信息），不存在的令牌照常成功，别的租户的令牌不受影响（第 8 节令牌隔离）。
- **社交登录**（`internal/system/social`，平台请求在 `social/provider`）：
  - 社交客户端照 `SocialClientController`：按租户；同租户、平台、用户类型唯一；企业微信要 agentId、支付宝小程序要 publicKey；与 Java 一样返回密钥（编辑回显）。
  - 授权：`/system/auth/social-auth-redirect`（免登录）只用本租户管理员类型、已启用的社交客户端，state 为去掉连字符的 UUID，存 Redis 24 小时并绑定租户、用户类型、平台与客户端编号；`social-login`（免登录）消费 state、向平台换码取用户并保存社交用户（按 type + openid 更新或插入，不保存令牌、授权码与 state），已绑定时签发令牌并记 101 登录日志，未绑定报 1_002_000_005，同时写一条 10 分钟的接续记录（`social_auth_continuation:{租户}:{用户类型}:{平台}:{sha256(code\nstate)}`，值为社交用户编号与客户端凭据指纹）。
  - 绑定：账号密码登录带 `socialType`、`socialCode`、`socialState` 时，密码通过后先取同一 code、state 的接续记录（原子 GETDEL，凭据指纹不一致时报授权失败），没有时再向平台换码；个人中心 `/system/social-user/bind` 只换码。绑定在一个事务里锁定用户（本租户、未删除、未停用），删除该社交用户已有的绑定与该用户在同一平台的绑定后插入新绑定。`unbind` 照 Java 删本人在该平台的全部绑定；绑定、解绑、绑定列表按登录用户自己的租户。
  - 平台请求层对应 JustAuth 1.16 的授权地址、state 存取与钉钉（新版）、企业微信、微信公众号、微信小程序的换码与取用户，只用标准库 HTTP。请求格式按 JustAuth 源码与 Java 实跑的授权地址（`testdata/authorize-probe.txt`）对照。公众号授权地址里的 `redirect_uri` 按 `GlobalAuthUtils.urlEncode` 把空格编码为 `%20`、`*` 编码为 `%2A`、`~` 编码为 `%7E`；其它平台的 `client_id` 按表单编码（Java 不编码，凭据里没有特殊字符时相同）。
  - 出站请求不跟随重定向、不读代理环境变量：3xx 去掉 `Location` 后按普通响应处理，解析 `Location` 的错误不进日志。响应体上限 8 MiB，超过时报「社交平台响应过大」。非 2xx 只记状态码告警、仍按 JSON 解析（同 JustAuth）。传输错误只记固定分类（超时、域名解析失败、连接被拒绝、证书校验失败等），不带地址与底层错误文本。
  - state 由服务端签发（32 位十六进制），用 Redis SET 覆盖并重置 24 小时有效期；登录回传的空值或超过 128 字节时不查缓存，直接 `Illegal state`。响应与原始数据去掉凭据字段，键表与 Rust `CREDENTIAL_KEYS` 相同（忽略大小写与下划线）。
  - 管理端 `social-user/get`、`page` 不返回令牌、授权码与 state，原始数据去掉凭据字段。
  - E2E 用本机社交平台替身（`e2e/support/social_fake.py`，只实现钉钉新版的换码与取用户，只绑 127.0.0.1 随机端口）：`run.sh` 先启动它，再把地址经测试开关 `YUDAO_SOCIAL_API_BASE_OVERRIDE` 传给服务（只接受 `http://127.0.0.1:端口`，Host 头保留平台域名），并以 `E2E_SOCIAL_FAKE_URL` 传给用例。其它平台的请求构造与响应解析只有单元测试。
- **Excel**（`framework/excel`，不引入依赖）：
  - 导出照 `ExcelUtils#write`：响应头 `Content-Disposition: attachment;filename=` 加 `URLEncoder#encode` 的文件名、`Content-Type: application/vnd.ms-excel;charset=UTF-8`，文件名沿用 Java 的 `.xls`，内容是 xlsx。只有一个工作表；表头宋体 14 号加粗、25% 灰底、细边框、居中换行（Fesod 默认头样式）；列宽按单元格 UTF-8 字节数加 2 取最大、上限 255（`LongestMatchColumnWidthStyleStrategy`）。
  - 单元格按 Java 字段类型：Long 写文本（`ExcelUtils` 登记的 Long 转换器），Integer 写数值，LocalDateTime 写 `yyyy-MM-dd HH:mm:ss` 格式的日期序列值（POI `getExcelDate`），null 不写单元格。字典列（`DictConvert`）按 `String#valueOf` 找第一条值相同的字典数据（含停用、按 sort），找不到写空串，值为 null 时不写；短信日志的参数列（`JsonConvert`）写 JSON；操作日志的用户类型有 `@DictFormat` 没有转换器，写整数。文本超过 32767 个 UTF-16 码元时报错。
  - 导出先绑定分页参数（接口有 `@Valid`/`@Validated` 时校验；参数配置导出没有，角色导出有而角色分页没有），再判定权限，`pageSize` 置为 -1 查全部。访问日志的操作分类为 EXPORT（5）。
  - 读取照 `ExcelUtils#read` + Fesod：读全部工作表，每个工作表第一行为表头，按去首尾空白的文本匹配字段（同名取第一列），单元格按 Java `String#trim` 去空白，空行跳过；字符串、数值（按 BigDecimal 的 plain 字符串）、布尔与公式缓存值都能读成 String，Long 列对数值截断、对文本按 `Long.parseLong`，失败为系统异常；字典列只认文本单元格。zip 解压合计不超过 256 MiB，单个条目超过 100 KiB 时压缩比不超过 100，XML 须格式正确。
  - 用户导入（`/system/user/import`）：先绑定 `file`（缺少或不是 multipart 时按系统异常，同 Java）与 `updateSupport`（查询串或 multipart 文本字段，缺省 false），再判定权限、读取 Excel。按 `AdminUserServiceImpl#importUserList` 在一个 `READ_COMMITTED` 事务里逐行处理：列表为空 1_002_003_004；初始密码取参数 `system.user.init-password`，为空 1_002_003_009；每行按 `UserSaveReqVO` 校验（密码取初始密码），失败原因是全部违规的「字段: 文案」用 `, ` 连接（`web.Violations`：字段按声明顺序、同字段按规则顺序），账号为空白时键为「第 N 行」；再校验手机、邮箱唯一与部门；账号不存在时插入（`post_ids` 为 `[]`，空字段取列默认值），存在且不允许更新时「用户账号已经存在」，禁用管理员时「超级管理员或租户管理员账号不能禁用」，否则只更新非空字段；`failureUsernames` 按 LinkedHashMap 输出（同名覆盖原因、位置不变）；禁用的用户在事务内吊销令牌、提交后清缓存。不写操作日志，不检查租户账号额度（同 Java）。导入模板（`get-import-template`）只需登录，两行示例的性别、状态写字典标签。
  - infra 的导出用 system 的字典：infra 在 system 之前装配，`app` 经 `infra.Module.SetDictAPI(system.Module.DictAPI())` 注入（infra 不引用 system）。

## 10. 测试

- 单元测试写在被测包旁的 `_test.go` 里。校验、数据范围计算、序列化、验证码判定这些纯逻辑，不连数据库就能测。
- 依赖数据库和 Redis 的集成测试也放在 `go/` 里，连接专用的 MySQL 和 Redis，用单独的入口运行。默认的 `go test` 不跑它们，这时不报告它们通过。数据库不用内存替身代替。
- 集成测试的数据由测试自己创建，不指向开发库或生产库。
- 带租户的表至少有一个两租户用例。数据范围覆盖五种取值。
- handler 的测试断言 HTTP 状态、`code` 和 `msg`，至少包含一个单一字段的校验失败和一个无权限。
- 事务的集成测试覆盖两点：成功提交后才触发副作用；内层写入失败或外层回滚时没有成功日志和推送。
- E2E 按根规范第 6 节：共用契约用例在 `e2e/tests/`，夹具在 `e2e/support/`。`e2e/go/` 只放 Go 的启动适配与进程退出、序列部署、生成物编译这类专属验证。
- 服务要能监听 `127.0.0.1` 的随机端口，并在日志里输出实际地址，供运行入口读取。
- 汇报按四层分开写：单元测试、真库集成、HTTP E2E、Vue3 浏览器（按根规范第 7 节）。每层写明实际连接的数据库和配置。

## 11. 验收命令

### 静态检查与单元测试

本机 Go 不在默认 PATH 时先加上。所有命令都用 `GOTOOLCHAIN=local`，依赖以 `go.sum` 为准（`-mod=readonly`），不自动下载工具链。

```bash
cd go
test -z "$(gofmt -l .)"                                # 格式
GOTOOLCHAIN=local go vet -mod=readonly ./...           # 静态检查
GOTOOLCHAIN=local go test -mod=readonly -count=1 ./... # 单元测试，不连数据库与 Redis
GOTOOLCHAIN=local go build -mod=readonly -o bin/yudao-server ./cmd/server # bin/ 由 go/.gitignore 忽略
```

### 集成测试

依赖外部服务的包内用例由环境变量开启，未设置时跳过，这时不报告它们通过。连接本轮专用的容器（随机密码、`127.0.0.1` 随机端口），用完删除。

| 环境变量 | 用例 |
| --- | --- |
| `YUDAO_TEST_REDIS_URL` | 社交 state、扫码登录、限流、幂等、`framework/job` 的集群认领 |
| `YUDAO_TEST_MYSQL_URL` | `TestWithNamedLock`、`TestWithNamedLockMySQLUnanswered`（丢弃锁应答后的处置）、`apilog` 的列宽对照 |
| `YUDAO_TEST_POSTGRES_URL`、`YUDAO_TEST_SQLSERVER_URL` | 命名锁、方言与表结构读取 |
| `YUDAO_TEST_RABBITMQ_URL`、`YUDAO_TEST_RABBITMQ_CONTAINER` | RabbitMQ 断线恢复，会操作该容器 |
| `YUDAO_TEST_KAFKA_BOOTSTRAP_SERVERS`、`YUDAO_TEST_KAFKA_TOPIC` | Kafka 发布与订阅 |
| `E2E_FILE_*` | `remote_integration_test.go`，FTP、SFTP、S3 真服务读写 |

### HTTP E2E

规则见 [e2e/AGENTS.md](../e2e/AGENTS.md)，在仓库根运行。`e2e/go/run.sh` 现场构建服务，起 blockPuzzle（主实例）、clickWord、pictureWord 三个实例，日志在 `e2e/go/target/runs/<run-id>/`，全部选项见 `--help`。

```bash
e2e/run.sh go --db mysql
e2e/run.sh go --db postgresql
e2e/run.sh go --db mysql --server-env YUDAO_CAPTCHA_ENABLE=false            # 关闭验证码
e2e/run.sh go --db mysql --server-env YUDAO_DATABASE_MAX_OPEN_CONNS=1       # 单连接池
e2e/run.sh go --only test_infra_sse --db mysql --server-env YUDAO_SSE_ENABLE=true --server-env YUDAO_SSE_HEARTBEAT_INTERVAL=1s
e2e/run.sh go --only test_infra_file_storage --db mysql --file-storage      # 另起 MinIO、SFTP、FTP 容器
e2e/run.sh go --only test_job_cluster --db mysql --server-env YUDAO_JOB_CLUSTER_ENABLE=true
e2e/run.sh go --native test_app_shutdown --db mysql                         # 专属模块
```

按改动范围选择：

- 认证、验证码、配置或运行入口：默认、关闭验证码、PostgreSQL 三组都跑。关闭验证码时验证码接口照常验证，只有登录不再校验票据。
- SQL、方言或 `framework/db`：MySQL 与 PostgreSQL 都跑。
- 事务、加锁或事务里的查询：必须跑单连接池，事务里另取连接会卡住。
- 推送：SSE 关闭与开启两组都跑。
- FTP、SFTP、S3 或入口的存储部分：跑 `--file-storage`，不带时 `test_infra_file_storage` 整组跳过。
- 日志级别：用 `--log-level` 跑一轮，检查实例日志里除「开始监听」外没有低于该级别的记录。
- `--server-env` 只接受 `YUDAO_` 开头的非连接串配置，不能覆盖 `YUDAO_CAPTCHA_TYPE`、`YUDAO_LOG_LEVEL`，值可含空格、不能含换行。

Go 的专属模块在 `e2e/go/`，用 `--native <模块名>` 运行：

| 模块 | 覆盖 |
| --- | --- |
| `test_app_shutdown` | SIGTERM 的停止顺序、排空、任务处理器与在途短信、邮件 |
| `test_infra_codegen_generated` | 生成物编译后经 HTTP 增删改查，日期、属性名与多时区 |
| `test_tenant_sequence` | PostgreSQL 导入后的租户序列校准。原样导入的对照另加 `--raw-import` |
| `test_runner_env` | 入口的 `--server-env` 传递 |

- 用例里的 SQL 按 MySQL 写，PostgreSQL 上由 `e2e/support/e2e_support.py` 的 `run_sql` 改写，差异较大的语句按 `is_postgres()` 分别给出。显式编号的用例在 PostgreSQL 上断言请求编号被序列值覆盖。

## 12. 依赖选型与待定事项

已选定的依赖：

- 定时任务的 Cron：按 Apache-2.0 移植 Quartz 2.5.2 `CronExpression` 并自写本地调度（第 9 节），不引入依赖。go-quartz 在 4000 条固定种子的差分里只有 2276 条与 Java 一致，校验与触发时间双向不一致，不采用。用户要求改动后原 4000 条差分全部执行，扩展集只有 Casablanca 时区库差异的样本可以跳过。
- WebSocket：gorilla/websocket。握手失败的判断由 `framework/websocket` 按 Spring 的顺序先做，库只负责升级与帧读写。
- 推送的消息队列：RabbitMQ 用 amqp091-go，Kafka 用 franz-go，RocketMQ 用 rocketmq-client-go。
- IP 库：`framework/ip` 自行读取 ip2region v2 XDB（移植 ip2region 2.7.0 的 `Searcher`），不引入依赖。
- 文件存储：S3 用 minio-go（Apache-2.0），FTP 被动模式用 jlaffaye/ftp（ISC），主动模式用标准库，SFTP 用 pkg/sftp（BSD-2-Clause）加 `golang.org/x/crypto/ssh`。
- PostgreSQL 驱动：`gorm.io/driver/postgres`（底层 pgx v5），经 `pgx/v5/stdlib` 打开以便注册时区编解码。
- Excel：`framework/excel` 用标准库 `archive/zip`、`encoding/xml` 读写 xlsx，不引入依赖。
- 邮件：标准库 `net/smtp`；正文处理移植 Jsoup 1.24.1，实体表用标准库 `html`。

待定：额外的静态检查工具、浏览器 E2E 工具，按当时任务的实际需要选。

## 13. 与 Java 的差异

### 基础与认证

- 不实现 Java 的权限、角色、菜单缓存与 OAuth2 客户端缓存，每次查库（`get-permission-info`、带权限码的路由、登录与刷新）。
- `validTenant` 每次查库，不实现 Java `TenantFrameworkServiceImpl` 的 1 分钟缓存：租户停用或过期后立即生效。
- 令牌按 Rust 第 9 节：跨租户刷新返回 400「无效的刷新令牌」（Java 为系统异常），跨租户登出什么都不做；访问令牌以数据库为准，Redis 的 `oauth2_access_token:{token}` 只按 Java 格式写入与删除。
- 刷新令牌时用户已停用或删除：返回 400「无效的刷新令牌」，不签发，刷新令牌和已签发的访问令牌保留。Java `refreshAccessToken` 不看用户状态：停用用户照常签发，用户已删除时构建用户信息 NPE、返回系统异常。刷新令牌已过期时与 Java 一致，先删除该组令牌并返回 401（不论用户状态）。
- JSON 请求体上限 32 MiB，超出返回 400「请求体过大，请调整后重试」，在解析之前判断；Java（Spring + Tomcat）对 JSON 体没有同值的限制（`maxPostSize` 只管表单）。
- multipart 解析失败（第 4 节）：Java 在文本字段合计超过 `maxPostSize` 时保留已经加入的字段，过滤器能读到排在前面的 `token`，受保护接口随后返回 400「上传文件过大」；Go 不复刻这种半解析状态，失败时一律没有请求体参数，令牌只放在这种请求体里时返回 401。顶层 Content-Type 是其它 `multipart/*`（如 `multipart/mixed`）时 Java 在 `DispatcherServlet` 阶段仍按部件解析，Go 不解析。Go 过滤器阶段与 `checkMultipart` 用同一个判断（不区分大小写的 `multipart/form-data` 前缀）；Java 过滤器阶段的 Tomcat 参数要求媒体类型去空白、转小写后恰好是 `multipart/form-data`，所以前导空白或 `multipart/form-dataX` 这类变体两边看到的参数不同。编码字的字符集名合法但 JVM 不支持（如 `=?x-unknown?B?YQ==?=`）时 Spring 报错，Go 接受。顶层 Content-Type 的参数用 Go 标准库 `mime.ParseMediaType` 严格解析后取 boundary，不合法即按格式错误；Tomcat `FileUploadBase#getBoundary` 用 `ParameterParser` 宽松解析（`;` 与 `,` 都当分隔符、重复参数取后一个、不校验 token 字符），所以逗号分隔、值冲突的重复 `boundary` 等边角写法 Java 能解析、Go 报格式错误。保留标准库的校验，不模拟 Tomcat 的宽松语法。带 `name` 且 Content-Type 为 `multipart/mixed` 的嵌套部件，Tomcat 展开为同名的多个文件，Go 整个跳过。
- `Content-Disposition` 的 RFC 2231、RFC 2047 解码只支持 UTF-8、ISO-8859-1、US-ASCII，其它字符集（如 GBK）保留原值，Java 能解码；上传文件名同样如此（Spring 对照里 `=?GBK?B?...?=` 解码为中文，Go 保留原值，是 `spring_filename_test.go` 里唯一登记的差异）。Spring 对照中报错的部分无效编码字（Base64 或 QP 不合法），Go 同样按格式错误拒绝；不符合编码字格式的值 Go 按普通字面量处理，Tomcat 的参数解码对其中某些写法可能报错。这些畸形值没有穷尽对照。部件头的行语法按 Go `textproto`，与 Tomcat 不一致的畸形头没有逐一对照。
- 请求头整体读取上限 10 秒；Tomcat 的 `connectionTimeout`（60 秒）按单次读取的空闲时间计算，请求头发送很慢但不停顿的客户端在 Java 上能等更久。请求体与空闲长连接都按 60 秒，与 Tomcat 默认一致（第 4 节）。
- 字符串转整数时认的 Unicode 十进制数字按 Go 内置的 Unicode 版本，Java 17 的 `Character.digit` 用较早的 Unicode 版本；只有新版 Unicode 增加的数字写法可能不同，没有逐个对照。
- 多个字段同时校验失败时按 DTO 字段声明顺序取第一个，同一字段按标签顺序取第一条规则（第 4 节），Java 不保证顺序。
- 邮箱校验（`@Email`，`web/bind.go` 的 `validateEmail`）只有国际化域名不同：这里不转成 ASCII，长度按原文算。Hibernate Validator 用 `IDN.toASCII` 转换后再检查，转换后过长或含禁用字符的域名 Java 拒绝，本端通过（按源码得出，没有实跑）。
- 验证码的一级挑战与二级票据都用原子的取出并删除（第 8 节），并发校验只签发一张票据、并发登录只有一次通过；Java AJ-Captcha 先读后删，并发下可能多次通过。
- 验证码 `check` 只接受本服务生成的 32 位小写十六进制 token，坐标只比较容差，不限制在图片范围内；文字点选同 AJ 按挑战的点逐个比较，多出的点忽略，比到缺少的点时按系统异常、挑战同样作废；不实现 AJ 的请求频率限制（Java 基线未开启）。一次部署只启用一种类型，请求里的 `captchaType` 不参与分发。
- 未实现 mock 登录。
- 写入密码的 BCrypt 成本参数为 10，Java 默认为 4。两边互认，只影响计算耗时。
- `tenant-id`、`visit-tenant-id` 不是十进制 Long 时一律按未传处理。Java 对 `0x10`、`1.0`、`1e2`、`1L` 和超出 Long 的 `tenant-id` 返回 HTTP 500，响应体是 401「账号未登录」（实跑）；`visit-tenant-id` 没有实跑。
- 非 API 路径带 `visit-tenant-id`、不带 `tenant-id` 且两者不同时按系统异常处理：Java 在没有租户的上下文里查用户角色，租户插件取不到租户编号而抛异常（按源码推断，未实跑；Java 的角色缓存命中时结果可能不同）。

### System 管理端

- 不实现 Java 的部门子树（`dept_children_ids`）、字典、用户角色与角色菜单缓存，每次查库；改角色、菜单、部门后立即生效，不存在缓存未失效的窗口。
- 操作日志在事务提交成功后同步写入（响应返回之前），写入失败只记 ERROR 日志，不影响业务结果；回滚时不写。Java 由 mzt-biz-log 在方法返回后经 `createOperateLogAsync`（`@Async`）写入，外层事务随后回滚时日志可能已经写入。创建租户时的角色、用户日志在整个事务提交后记在新租户下。
- 用户昵称或头像变化时 Java 经 `AdminUserProducer` 发布的 `AdminUserProfileUpdateMessage` 应用事件在 mini 基线里没有监听者，不发布。
- 访问令牌、刷新令牌按令牌值查询时取第一行，Java `selectOne` 在同一令牌有多行时抛异常；令牌是随机值，正常不会重复。
- 创建接口请求体里的 `id`：Java 经 `BeanUtils.toBean` 或 MapStruct 同名映射带进实体，MyBatis-Plus 自增主键非 null 时写入该列（主键冲突按系统异常）。Go 的各创建接口同样照写。部门、岗位、字典、菜单、角色、用户、租户、套餐的创建按 `db.AutoID` 照写正数编号，null 与 0 自增，主键冲突（含部门、岗位另一租户已占用的编号）按系统异常（`e2e/tests/test_system_explicit_id.py`）。部门、岗位、字典的负数编号同 Java 照写后按系统异常、行保留：基线的 MyBatis 3.5.19、MyBatis-Plus 3.5.18.1（AUTO）、Connector/J 9.7.0 与同样的 JDBC 参数在 MySQL 8.4 上实跑（自动提交，同基线四个创建方法没有事务），`-5` 写入后驱动按 `BIGINT UNSIGNED` 回填生成键 18446744073709551611，MyBatis 取 Long 越界抛 `ExecutorException`（根因 `SQLDataException`），行已提交；HTTP 响应按 `GlobalExceptionHandler` 的兜底为系统异常（由源码推断，未起完整 Java 服务）。Go 写入后由 `db.CheckGeneratedKey` 返回同样的系统异常。PostgreSQL 上 `id-type` 适配为 INPUT、DO 带 `@KeySequence`，插入前无条件取序列值覆盖主键：请求里的正数、负数、重复编号都不生效、照常创建（定时任务同样不再报负数编号），按 MyBatis-Plus 3.5.18.1 `TableInfoHelper#genKeyGenerator` 与 MyBatis 3.5.19 `SelectKeyGenerator` 源码推断（与 Rust 相同，未起 Java 服务实跑），Go 的行为由 `test_system_explicit_id.py` 等用例覆盖。
- 角色菜单分配、创建与修改租户、修改套餐之间加锁并用 `READ_COMMITTED`（第 7 节），并发时不会留下套餐之外的角色菜单；Java 用默认隔离级别、不加锁，并发下可能留下。单次请求的结果相同。
- `Set<Long>` 输出与写入顺序不模拟 `HashMap` 同一个桶第 9 个元素时的提前扩容和树化（第 4 节），只有大量编号对容量同余时与 Java 不同，影响 JSON 数组顺序和套餐菜单是否「变化」的判断。

### 参数配置与 API 日志

- API 日志写入用有界队列（8 个协程、10000 条），满了丢弃；Java 用 Spring 默认的异步线程池（8 个核心线程、无界队列）。停止服务时最多等 10 秒写完队列。
- 错误日志的异常列没有 Java 的异常类与栈元素（第 9 节）：`exception_name` 是 Go 错误或 panic 值的类型，`exception_message`、`exception_root_cause_message` 是「类型简称: 文本」（根因取 `errors.Unwrap` 链；非 error 的 panic 值同样用类型简称），`exception_stack_trace` 是 Go 调用栈（截到 3000 个字符），类名、文件、方法、行号取调用 `web.Fail`（或发生 panic）的业务函数，不是错误产生的位置。前端只展示这些字段。
- LOCAL 存储的上传先完整写入同目录的临时文件（`.upload.{随机}.tmp`，长度固定，写满 255 字节的文件名同样能上传）、关闭后改名替换，写入或改名失败时删掉临时文件、原有内容不变；Java `FileUtil.writeFromStream` 直接截断原文件再写，中断时留下半截内容。读取时只有不存在、某一级不是目录、不是普通文件（目录、命名管道等，按打开后的句柄判断）返回 404，其它错误（如没有权限）按系统异常；Java 用 `File#isFile` 判断，取不到文件状态的情况也当作不存在返回 404。经符号链接走出 `basePath` 的路径由 `os.Root` 拒绝、按系统异常，Java 按规范化后的路径前缀判断、不解析符号链接（没有做对照样本）。
- 文件类型识别（`file/filetype`）的 XML 根元素由手写的序言解析器提取，只近似 JDK 内置 Xerces：UCS-4、EBCDIC 起始的文档一律取不到根元素，GBK、Big5、Shift_JIS、EUC 声明的文档近似解码，差分模糊测试仍有 2 例不一致（根元素之后紧跟非法字节且带 DOCTYPE 内部实体、XML 1.1 加内部实体引用），详见 `filetype.go` 的包注释。合法的 UTF-8 XML 1.0 方面，固定 tika-core 3.3.1 + JDK17 的无名检测与 Go 对四类普通 SVG 实测一致：直接写字面 `xmlns` 两侧都是 `image/svg+xml`；内部子集用 ATTLIST 给默认 `xmlns`、内部实体提供 `xmlns`、只有 `<!DOCTYPE svg>` 加字面 `xmlns` 三类两侧都是 `text/plain`。Go 的根元素提取器不展开内部实体，这属于实现范围；上述之外的实体写法没有逐一实跑。这些只涉及畸形、少见编码或少见 DTD 写法的 XML，用例表与上传探针没有差异，保留现有解析范围。
- 访问日志的参数表遍历顺序按 Java `HashMap` 计算，不模拟同一个桶超过 8 个键时的树化；表单与 multipart 字段名的首次出现顺序按 Go 解析得到，查询串的拆分规则按 Go `url.ParseQuery`（第 4 节）。
- 请求体里的浮点数按 Java `Double.toString` 的格式输出最短的十进制；JDK 17 的 `FloatingDecimal` 个别值不是最短（如 `1e23` 输出 `9.999999999999999E22`），这些值与 Java 不同（`common/util/json` 的 `TestDoubleStringKnownDifference`、`apilog` 的 `TestSanitizeJSONDoubleKnownDifference` 断言 Go 现状）。请求体里的非法 UTF-8 逐字节替换为 U+FFFD，Java 解码器对截断的多字节序列可能只替换一次。
- JSON 请求体超过 32 MiB 时不缓存，访问日志与错误日志里 body 为 null；Java 不限大小，照常解析。
- 有意差异：参数配置的创建与修改（`/infra/config/create`、`/update`）的 API 日志在请求参数里再删除 `value`，文件登记（`/infra/file/create`）再删除 `url`（`apilog.familySanitizeKeys`），访问日志与错误日志都不记。Java 这些接口没有 `@ApiAccessLog(sanitizeKeys)`，会记下不可见配置的值与带预签名查询串、用户信息的登记地址，而查看 API 日志与这些管理权限相互独立。多删的键与处理器元数据分开取（`apilog.FamilySanitizeKeys`）：匹配到路由时按方法与路由模式，认证失败、租户校验等过滤器提前结束、还没有匹配处理器时同样删除；没有匹配到路由（404、405，包括 Go 没有登记的 `/app-api/infra/file/create`）时按规整后的请求路径与规则里的路径比较、不看方法。这些行的模块、操作名与操作类型仍按 Java 为空。其余列与元数据照常。
- 文件登记的 URL 带 `?` 而 Go `url.Parse` 无法解析时（控制字符、不合法的 `%` 转义、端口不是数字、主机含空格、未闭合的 IPv6 方括号等）按系统异常，消息是固定的「文件 URL 无法解析」，不带原地址。Java `HttpUtils#removeUrlQuery` 用 hutool `UrlBuilder` 不抛异常：能被 `java.net.URL` 接受的照常去掉查询串（控制字符与多余的 `%` 编码进路径，主机的空格与端口原样保留），`MalformedURLException` 时退回 `new File(url).toURI()`，把整串（含查询串）拼在工作目录后存为 `file:` 地址。以上由 hutool 5.8.48 实跑。
- 没有 OpenTelemetry：`trace_id` 恒为空串，与 Java 未挂探针时一致。`response_body` 恒为 NULL（基线没有路由开启 `responseEnable`）。

### 文件

- FTP、SFTP 每次操作新建一条连接并登录，用完断开，没有 Java 的共享连接与 `reconnectIfTimeout`；结果相同，每次多一次 TCP 与登录（SFTP 还有 SSH 握手）往返。S3 客户端同样按请求新建，不保留连接池以外的状态。
- SFTP 不校验服务器的主机密钥，与 Java 相同（hutool `JschUtil` 把 `StrictHostKeyChecking` 设为 no）：网络上的中间人可以冒充服务器取得密码与文件。只在可信网络里使用，补主机密钥校验需要先在配置里加字段，与 Java 的配置格式不同，暂不做。
- 有意差异：上传接口（`/infra/file/upload`）写 S3 时，SVG、HTML、XML 等可携带脚本的类型带 `Content-Disposition: attachment`，公开桶的直链打开时按附件下载。Java 的流式上传（`upload(InputStream, …)`）不设这个头，只有字节数组上传（测试上传等）设置，所以 Java 公开桶里经上传接口写入的 SVG 直链按对象的类型内联打开（按源码推断，没有用 Java 实跑）。其它类型与私有桶的预签名地址（带 `response-content-disposition`）与 Java 相同。
- S3 的 endpoint 不能带路径（minio-go 的 endpoint 只有主机与端口），带路径、查询串或用户信息时按系统异常；Java 的 `endpointOverride` 对带路径的地址如何处理没有实跑。minio-go 的重试次数限为 3（默认 10，不可达的 endpoint 要等很久），没有对照 AWS SDK for Java v2 的重试次数与退避间隔。
- S3、SFTP 读取不存在的文件按系统异常、FTP 按 404，与 Java 各存储器的行为一致；DB、LOCAL 按 404。
- 文件配置每次查库，改配置、换主配置后立即生效；Java 的 `LoadingCache` 每 10 秒刷新，多实例时刷新前可能沿用旧配置。建过的客户端同 Java `FileClientFactoryImpl` 不移除：本进程用过的配置删除后，其中的文件仍能下载、删除，直到重启；只改 `storage` 时沿用原来的存储器。用过的 DB 存储器，配置换成别的类型后仍能下载、删除，上传写入内容行后报错，同 Java `DBFileClient`。本进程没用过的，几种情况都按系统异常。
- FTP、SFTP 用到时才连接，配置正确就算用过；Java 建客户端时就连接，连不上的不算用过，这时再删除配置，服务器恢复后也不能访问其中的文件。
- 主配置切换、单删、批删照 Java 不加锁：切换在事务里先全部置为非主、再设目标，不看更新行数；单删、批删没有事务。所以切换与删除并发时，可能没有主配置，或删掉刚被设为主配置的行。
- 上传先写内容再登记，不开事务，登记失败时内容留在存储器里，与 Java 相同。测试上传（`/file-config/test`）照 Java 只写内容、不登记。
- 登记文件记录、删除每个文件的内容、删除记录各限时 60 秒，超时按系统异常；Java 不另设时限。
- 上传写内容时随请求取消：客户端这时断开会中断写入，数据库或对象存储已经写成的，只留下内容、没有记录。Java 不因断开中断，会继续登记。写完内容之后断开，两边都照常登记。
- 批删文件按编号升序处理；Java 的 `selectByIds` 没有指定顺序。中途出错时，已删内容的是哪些文件可能不同；逐个校验并删内容、全部成功才删记录的行为与 Java 相同。
- 存储配置有多处约束同时不满足时按字段声明顺序取第一条（S3 的七牛域名检查排最后），Java Hibernate Validator 的顺序不固定。
- HEAD 的响应头细节没有对照 Tomcat：Go 由 net/http 丢弃响应体，处理器写出的内容不超过缓冲（2 KiB）时 `Content-Length` 与 GET 相同，更长的不带 `Content-Length`；Tomcat 的 HEAD（Servlet 6 `HttpServlet#doHead` 的无响应体包装）何时给出 `Content-Length` 没有实跑。HEAD 的状态码、权限、`Content-Type`、`Content-Disposition` 等由处理器决定的头与 GET 一致（单元测试与 E2E 覆盖）；文件下载的 HEAD 与 GET 一样会读取存储里的内容。
- multipart 里有多个 `file` 部件时取第一个，Java 数据绑定按多文件处理；单个文件与 Java 相同。
- 请求防火墙（`web.Firewall`）照 Tomcat 连接器与 Spring Security 的 `StrictHttpFirewall` 检查请求方法、路径和查询串，被拒绝时在路由前返回空响应体，`CONNECT` 为 HTTP 501，其余为 400；`OPTIONS *` 由 `web.WithServerOptions` 应答，同 Tomcat，主机写法不合法时为 400，同样带 `Allow`。`Host` 头（绝对形式时是地址里的主机）的写法由 `web.WithHostCheck` 在 CORS、访问日志和路由之前检查，不合法时为 400，`CONNECT` 除外。检查项见 `web/firewall.go` 的注释，状态码对照 `web/testdata/` 下的 `firewall_java_probe.tsv` 与 `firewall_java_host.tsv`（固定 Java 依赖的实跑样本）。与 Java 的差异：
  - 防火墙排在 API 日志之前，不写访问日志。Java 的 ApiAccessLogFilter 在 Spring Security 之前，非编码斜杠的请求可能写一条。
  - Java 拒绝编码的 U+2028 时，响应体是 401「账号未登录」的 JSON（实跑），其它被拒绝的写法没有逐个对照响应体。不完整的百分号编码由 net/http 先返回 400，响应体是它自己的文案。
  - 除 `Host` 外不查请求头，也不查参数名。
  - 绝对形式的请求目标（`http://主机/路径`）里主机、端口与 `Host` 头不一致（不区分大小写）时，Go 以地址里的为准、照常处理，Java 返回 400。用户信息里有不完整的百分号编码（`http://us%zz@主机/`）时，net/http 先返回 400，Java 不解码、照常处理。`OPTIONS *?q=1` 这类带查询串的 `*` 也先返回 400，Java 与 `OPTIONS *` 相同。这几处都是实跑，都在进入处理器之前由 net/http 决定，没有另写解析。
  - 主机写法不合法时状态码同 Java，另有三处不同：
    - `OPTIONS *` 以外的请求被拒时，Go 的响应体为空（net/http 先拒绝时是它自己的文案），Tomcat 是 HTML 错误页。
    - 绝对形式的地址里 IPv6 缺右方括号，如 `http://[::1.2.3.4:/`，net/http 先返回 400，Java 为 200（实跑）。写在 `Host` 头里时照 Tomcat 处理，`[::1.2.3.4:` 照常进入路由。
    - `OPTIONS *` 的 `Host` 含 `{` 等 net/http 不允许的字符时，两端都是 400，但由 net/http 先返回，不带 `Allow`，Java 带（实跑）。缺少或重复 `Host` 时也由 net/http 先拒绝，Go 这一侧只核对过源码。
- 下载响应的 `Content-Type` 只写识别出的类型，不带 charset；Java 实际响应带 `;charset=UTF-8`（`server.servlet.encoding.force: true`，实跑）。
- 上传路径里的日期按 `YUDAO_TIME_ZONE`，Java 按 JVM 默认时区；两边按同一时区部署时相同。
- 请求里 `config` 的字段值是 JSON 对象或数组、目标字段是字符串时，Go 输出紧凑 JSON；hutool `toString` 在键顺序与数字格式上的边角没有逐一对照（字符串、整数、小数、布尔的转换已按实跑对照）。小数沿用 `Double#toString` 的已知差异（`1e23` 写成 `1.0E+23`，Java 为 `9.999999999999999E+22`）。请求里的 `config` 是普通 Map，经 `encoding/json` 读取，不检查 Jackson `StreamReadConstraints` 的长度与深度上限，Java 超限时按系统异常。

### 通知公告与站内信

- 逻辑删除照 MyBatis-Plus 3.5.18.1：按编号删除（`deleteById`、`deleteByIds`）同时写 `updater`、`update_time`（`db.MarkDeletedBy`，匿名时 `updater` 为 NULL）；按条件删除（`delete(Wrapper)`，如清理关联表）只写 `deleted`（`db.MarkDeleted`）。新增删除时按 Java 调用的方法选。
- 站内信发送按编码取模板时每次查库，不经 Java 的 Redis 缓存（`@Cacheable` `notify_template`）。Java 在模板修改、删除时清空整个缓存，经接口读写的结果相同；直接改库时 Java 在缓存失效前沿用旧模板，Go 立即生效。按编码命中多个未删除的模板时与 Java 一样报错（系统异常）。
- JSON 请求体只有 `json.Value` 字段按 Jackson `StreamReadConstraints` 检查读取上限（第 4 节）；其它字段与未知成员经 `encoding/json` 解析，不检查属性名字节数、数字位数、嵌套深度与字符串长度，Jackson 超限时按系统异常，Go 照常处理（嵌套超过 10000 层时 `encoding/json` 报错，同为系统异常）。
- 模板参数里的 Double 与公告、API 日志相同，按最短十进制输出（`1e23` 与 JDK 17 不同，第 13 节上文）；JSON 请求体字符串里落单的代理项（`\ud800` 这类转义）一律读成 U+FFFD（`encoding/json` 与 `common/util/json` 相同），Java 留下落单的代理项、写库时成为 `?`。
- 站内信模板历史 `params` 列按 Jackson `List<String>` 读取（数字保留原文、布尔写成 `true`/`false`、null 成员保留，对象与数组按系统异常；只读第一个根值，其后的文本与第二个根值忽略，`JsonUtils` 的 ObjectMapper 不开 `FAIL_ON_TRAILING_TOKENS`）；其它 `List<String>` 请求字段（如租户 `websites`）的成员是数字、布尔时，Go 按请求参数不正确，Jackson 转成字符串。

### WebSocket 与公告推送

- 握手失败的判断按 Spring 的顺序先做，之后 gorilla 还要求 `Sec-WebSocket-Key` 是 16 字节的 Base64，不是时 400、无响应体；Tomcat 不校验 Key 的格式，照常升级。
- 非 GET 的 `Allow` 固定为 `GET,CONNECT`，Java 由 `Set.of(GET, CONNECT)` 的迭代顺序决定，各次启动可能不同。HTTP/2 的 CONNECT 握手（RFC 8441）不支持，按非 GET 返回 405。
- 文本消息超过 64 KiB（字节）时由 gorilla 以 1009 关闭、不带原因；64 KiB 之内按解码后的 UTF-16 码元数判断，超过 8192 时与 Tomcat 一样带原因关闭。
- 推送连接定期复核建连令牌（第 9 节「凭据复核」），登出、过期或删除后主动关闭；Java 的 WebSocket 只在握手时认证，SSE 只在心跳时按建连令牌的过期时间关闭。家族共同做法，同 .NET、PHP。
- 同一会话的发送：Java `ConcurrentWebSocketSessionDecorator(5000ms, 100KB)` 在另一个发送进行中时先缓冲，缓冲超过 100 KB 或发送超过 5 秒时终止会话；Go 串行写入（后来的发送等待前一个完成），单次写入超过 5 秒或失败时断开，没有缓冲上限。
- 停止服务时 Go 对全部会话发 1001、不带原因；Tomcat 关闭时的关闭码与原因没有实跑。会话编号按 Tomcat 的方式从 0 递增、十六进制，只出现在日志里。Java 每次发送成功按 INFO 记下消息内容，Go 只按 DEBUG 记类型与事件编号，不记内容。
- permessage-deflate 由 gorilla 协商（服务端与客户端都不保留上下文）；Tomcat 的协商参数没有逐项对照，只影响帧的压缩方式。
- 未实现 mock 登录（上文），所以不会出现模拟用户在 `/infra/ws` 上用户类型为 null 的空指针。

### Redis 监控

- INFO 的文本由 go-redis 原样取得后按 `Properties#load` 解析，与 Lettuce 解码后的字符串相同；非法 UTF-8 的替换规则不同（Go 逐字节替换），Redis 的 INFO 是 ASCII，不涉及。
- calls、usec 按 Long#valueOf 只接受 ASCII 数字（Java 的 Character#digit 还接受其它文字的数字）。取不到或不是整数时两边都按系统异常。

### 数据源配置

- 连接校验：Java 用 JDBC `DriverManager`，类路径上有哪些驱动就能校验哪些数据库；Go 只编入 MySQL、PostgreSQL、SQL Server 驱动，`jdbc:opengauss://`（MogDB 同样用它）、`jdbc:kingbase8://` 也经 PostgreSQL 驱动连接，其它地址（Oracle、达梦等）和 SQL Server 的实例名写法一律 1_001_007_001。openGauss 系账号的口令须按 MD5 保存（`password_encryption_type` 为 0 或 1），默认的 SHA256 认证 pgx 不支持，按连不上处理。SQL Server 地址里的 `serverName`、`portNumber` 属性覆盖前面的主机与端口。超时 5 秒（Connector/J 默认不限时，pgjdbc 默认 10 秒）。
- JDBC 地址按 `jdbc:类型://主机[:端口][,主机…][/库名][?参数]` 解析，多个主机依次尝试；前缀区分大小写、不去空白，Connector/J 的 `address=(…)` 与带 `用户@` 的主机不支持（未对照 Connector/J 的解析）。MySQL 只转换 `sslMode`、`useSSL`（默认 PREFERRED），go-sql-driver 在明文连接上自动取服务端公钥完成 caching_sha2_password 认证，相当于 `allowPublicKeyRetrieval=true`；其余参数不转换。PostgreSQL 转换 `sslmode`（只写 `ssl=true` 时为 verify-full）、`currentSchema`、`ApplicationName`，库名为空时用用户名。
- 主库（编号 0）取 `YUDAO_DATABASE_URL` 转写成 `jdbc:mysql://主机:端口/库名`（PostgreSQL 为 `jdbc:postgresql://…`），只保留 `ssl-mode`、`sslmode`、`charset`、`collation`、`timezone`、`application_name` 参数，密码与其它参数不展示；Java 展示主库的原始 JDBC 地址。
- 加密密钥长度不对时 Go 启动失败；Java 在第一次读写加密字段时报错。

### 代码生成

- 表结构读取 MySQL（`information_schema`，对应 MyBatis-Plus Generator 3.5.x 的查询与类型转换）与 PostgreSQL（`pg_catalog`，当前 schema 的普通表与分区表，JDBC 类型名按 pgjdbc 42.7.14 `getColumns`，与 Rust 相同）；PostgreSQL 的对照样本取自 Rust 侧的 Java 实测，Go 在 E2E 里逐项比对。其它数据库与 Java 一样连不上时为系统异常。
- 导入的表结构在事务开始前全部读取，读取失败的错误在该表的位置报出（与 Java 逐张读取时的第一个错误相同）；事务只写本库。连接池为 1 时不会因为在事务里再取主库连接而等待。
- 生成的一对一子表更新时，请求里没有旧记录的编号，Go 替换旧记录；Java 的 `insertOrUpdate` 另插一行，之后读取该子表因多行报错（按源码推断，未实跑）。
- 导入的 `tableNames` 与 Java 一样按正则匹配，用的是 Go 的 RE2：Java 支持而 RE2 不支持的写法（反向引用、环视、占有量词）按系统异常返回；没有闭合的 `{1` 在 Java 是系统异常，RE2 当普通字符，按表不存在返回（名称按逗号拆开，`a{1,2}` 就会这样）。
- 预览、下载时，树表的父级列不是可编辑的 Long、名称列不可编辑，或子表关联列不是整型业务字段，返回 400；Java 不检查，照样生成。
- 修改请求里 `table` 与 `columns` 的绑定先 `table` 后 `columns`，同时有类型错误时报 `table` 的；Jackson 按文档顺序报第一个。`columns` 的 null 成员按系统异常（按源码推断 Java 在之后的转换或写库时出错，同为系统异常，未实跑）。
- 预览与下载支持 Vue3 Element Plus（20）的 ONE（1）、TREE（2）、MASTER_NORMAL（10）、SUB（15）和 Vben2（30）的 ONE、SUB；其它前端、主表（ERP、内嵌）返回 501，在表、字段、子表、关联字段、数据源与主子表 `$` 符号的校验之后。后端生成 Go 而不是 Java，Java 的 `yudao.codegen` 配置按其 `application.yaml` 的取值固定（批量删除开、导入与单元测试关、VO 类型 10）。导出 Excel 沿用列表字段与筛选，普通分页校验后查全部，树表用列表，字典按请求缓存。
- 生成的 Go 类型：
  - Long 为 int64，Integer、Short、Byte 为 int32，Boolean 为 bool，BigDecimal、Double、Float 为 `json.Number`，集合为 `db.JSONList`，主键固定 int64。日期时间在模型里是 `time.Time`；响应里 LocalDate 为 `web.LocalDate`，输出 `[年,月,日]`、不换时区，LocalDateTime、Date 为毫秒时间戳。非日期字段的 BETWEEN 条件按等于。
  - 模型的 `deleted` 只读（`gorm:"column:deleted;->"`）：新增不写、取列默认值，过滤与删除经 `db.NotDeleted`、`db.MarkDeletedBy`。所以 `deleted` 列须有默认值 0：NOT NULL 且没有默认值时新增被数据库拒绝，允许 NULL 且没有默认值时新行查不到，Java 的 INSERT 同样不写这一列（源码推断）。由 `TestGeneratedDeletedWithoutDefault` 覆盖。旧版本生成的模型显式写 false，在 PostgreSQL 的 int2 列上失败，要重新生成或改成同样的只读标注。
  - 新增照写请求里的编号（PostgreSQL 由序列覆盖）。MySQL 上负数编号写入后经 `db.CheckGeneratedKey` 按系统异常、行保留，与部门等手写创建相同。
- 生成物请求体里的 LocalDate（`web.LocalDate`，写库经 `TimePtr` 转回 `time.Time`）照 Jackson 2.21.4 `LocalDateDeserializer`，样本是 `go/internal/framework/web/testdata/` 的 `local_date_java_probe.tsv` 与 `date_query_java_probe.tsv`，由 `json_localdate_test.go` 逐行对照：
  - 数组 `[年,月,日]` 取那一天，空数组为 null。首个元素不是 JSON 整数、读完日之后不是数组结尾，返回 400「请求参数类型错误:字段路径」；数值超出 int、日期不存在（含月、日位置不是整数）按系统异常。
  - 字符串按 `String.trim` 去首尾空白，为空时为 null。第 11 个字符是大写 `T` 的按 ISO_LOCAL_DATE_TIME 取日期，结尾的 `Z` 直接去掉、不换服务时区；其余按 ISO_LOCAL_DATE。不合法返回 400「请求参数类型错误:{去掉空白后的原文}」。年份为 4 位，或 `+` 加 5 位以上。
  - JSON 浮点、布尔、对象为 400。
  - 得到的时刻是服务时区里那一天的开始（`web.startOfDay`，同 `LocalDate.atStartOfDay(zone)`）：零点落在夏令时间隙里的取跳变之后，零点出现两次的取较早的。
  - 差异：JSON 整数 Java 为纪元日，Go 按毫秒时间戳取服务时区的那一天（生成的 Vue 表单提交的就是毫秒）。合法而超出 1–9999 的年份 Java 接受，Go 按系统异常。服务时区跳过整天的历史日期（如 `Pacific/Apia` 的 2011-12-30）Java 接受，Go 按系统异常，不挪到相邻的日期。
  - 边界：MySQL 驱动按服务时区的零点读 DATE，零点不存在的那天（如 `America/Havana` 2024-03-10）读回前一天；PostgreSQL 与没有零点跳变的时区不受影响。
- 生成的分页查询里 DATE、DATETIME 列的条件照 `pageReqVO.vm` 的字段类型与注解，错误文案里的目标类型带字段注解（`@Schema`，BETWEEN 另加 `@DateTimeFormat`）。固定 Java 生成的分页 VO 有 DATE 查询条件时缺少导入、编译不过，对照样本是按模板声明补齐导入后的 Spring 6.2.19 实跑（`web/testdata/date_query_java_probe.tsv`，`TestLocalDateQueryMatchesJava` 对三种 Accept-Language 逐条比较）：
  - DATE 的 BETWEEN 是带 `@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")` 的 `LocalDate[]`（`web.QueryBinder#LocalDateRange`）：元素先按严格的 `yyyy-MM-dd HH:mm:ss` 取日期，再回退 ISO `yyyy-MM-dd`，带 `T` 的为 400。只有一端时为 `>=` 或 `<=`。
  - DATE 的 `=`、`!=`、`>`、`>=`、`<`、`<=` 是不带 `@DateTimeFormat` 的 `LocalDate`（`QueryBinder#LocalDate`），只认 ISO 日期，多个值取第一个。
  - DATETIME 的 BETWEEN 是同样注解的 `LocalDateTime[]`（`QueryBinder#DateTimeRange`）：先按严格的 `yyyy-MM-dd HH:mm:ss`，再回退 ISO 带 `T` 的写法，小数 0–9 位（秒后只有小数点也合法）。
  - 数组参数有三种写法：单个值按 `,` 拆分、各段 trim，失败时报整个原值（源类型 String）；多个同名值逐个转换不拆分，失败时报逐元素回退里第一个失败的值（源类型 String[]）；`name[0]`、`name[1]` 再逐个覆盖。
  - 日期条件总是请求里的那一天，按日期文本绑定（`db.LocalDateValue`、`db.BetweenLocalDateIfPresent`），与驱动换算 `time.Time` 无关。PostgreSQL 对 0 年及以前写纪元（0 年为 `0001-01-01 BC`），MySQL 照写 `0000-01-01`（`TestLocalDateEra`）。
  - LIKE 按显式格式化的文本包含匹配（`db.LikeDateIfPresent`、`db.LikeDateTimeIfPresent`）：DATE 为 `yyyy-MM-dd`，DATETIME 固定 6 位小数，两库结果相同，不受会话 DateStyle 影响。Java 对日期列的 LIKE 编译不过，没有对照结果。
  - 旧版本生成的代码按 `time.Time` 绑定或调用 `db.LikeTextIfPresent`，要重新生成才走新规则。
  - 差异：Spring 不带注解的 LocalDate 先按随 Accept-Language 变化的 SHORT 风格解析（如 `1/2/00`），Go 只认 ISO、报 400。超出 1–9999 的带符号年份 Go 报 400。`!name`、`_name` 与非数组属性的 `name[0]` 按没有这个参数处理。BETWEEN 只读下标 0、1。
  - 没有对照：非 BETWEEN 的 DATETIME 条件按文本原样比较；数字、布尔列的 LIKE 在 PostgreSQL 没有隐式转换。
- 手写模块的 `LocalDateTime[]`（`PropTimeRange`/`QueryBinder#TimeRange`）与单个 `LocalDateTime`（`PropTime`/`QueryBinder#Time`，执行日志的 `beginTime`、`endTime`）与生成的 DATETIME BETWEEN 同一套规则。错误文案里的注解顺序随 VO 的声明，用 `web.SchemaThenFormat` 或 `web.FormatThenSchema` 登记。固定 Java 绑定真实 VO 的 403 行样本在 `web/testdata/hand_datetime_java_probe.tsv`，由 `TestHandDateTimeMatchesJava` 与 `e2e/tests/test_hand_datetime_query.py` 逐行对照。
- 带 `@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")` 的 `LocalDateTime` 有两种写法：按模式写，或回退 ISO。两种写法的年份都按 EXCEEDS_PAD 解析，年份为 4 位，或 `+` 加 5 位以上。`+02000-01-02 12:00:00`、`+02000-01-02T12:00:00` 即 2000 年；`+2000`、`02000` 为 400。`web.ParseDateTime` 照此解析，范围限 1–9999。生成的 DATETIME BETWEEN、多个同名值的回退位置，以及手写模块的 `PropTime`、`PropTimeRange` 同样适用。合法而超出 1–9999 的年份（`+12000`、`-0001`、`+00000`）Java 接受，Go 仍为 400（已登记的差异）。自定义 `javaType=Date` 的 BETWEEN 字段，模板声明为 `Date[]`，生成代码用 `QueryBinder#DateRange`（`web.PropDateRange`）。Spring 的 `DateFormatter` 按 SimpleDateFormat 非宽松模式解析，规则如下：没有 ISO 回退，带 `T` 为 400；数字位数不限，`2000-1-2 1:2:3` 合法，`99999` 年也合法；解析到秒即止，`12:00:00.5`、`12:00:00x` 都按 12:00:00；不认 `+` 年份。错误的目标类型为 `java.util.Date[]`、`java.util.Date`，`name[i]` 的目标带 `@Schema @DateTimeFormat`。多个同名值有一个失败时，报第一个有文本的值。Java 实跑结果在 `web/testdata/date_range_java_probe.tsv`（三种 Accept-Language，服务时区为上海），由 `TestDateRangeMatchesJava` 逐条比较业务码、完整文案与取值。没有对照的部分：`Date[]` 的逐元素回退走 `Date(String)`，`Date.parse` 认得的写法（如 `2000/01/02 12:00:00`）Java 可能回退成功，Go 不认；服务时区里不存在的墙上时间（夏令时拨快的间隙），Go 按非宽松 GregorianCalendar 的源码判为解析失败，未实跑；固定 Java 的 `pageReqVO.vm` 只在 LocalDateTime 条件下导入 `DateTimeFormat`，`Date` 列的 Java 分页 VO 本身编译不过，探针补齐了导入。
- 生成的 Go 字段名：Java 只要求 `javaField` 非空，`$price`、`_1`、`x_1` 都是合法且互不相同的 Java 属性。Go 字段名按固定映射得到（`codegen.goFieldName`）：`id` 为 `ID`；Go 标识符不认的字符（`$` 等货币符号、连接标点、组合记号、字母数字）写成 `U` 加至少四位大写十六进制码点，例如 `$price` 为 `U0024price`；首字符不是大写字母时加 `X`，例如 `_1`、`x_1` 都映射为 `X_1`，汉字开头加 `X`。映射重名时由 `assignGoFields` 去重，不略过任何列：先排主键与 BaseDO 列，再排普通列，各按列顺序处理；遇到已占用的名字依次加 `_2`、`_3`。已占用的名字包括 PageReqVO 的 `Page`，普通列另包括模型的固定字段 `ID`、`TenantID`、`Creator`、`CreateTime`、`Updater`、`UpdateTime`、`Deleted`。按此规则，`_1`、`x_1` 生成 `X_1`、`X_1_2`；业务主键表里普通的 `id` 列为 `ID_2`；`page` 为 `Page_2`。gorm 列名照 `columnName`。Java 允许生成含重名字段的源码。Go 保留全部原始 `javaField` 名字，按列序给重复项加未使用的后缀，例 `fee, fee, fee_2, Fee` 生成 `fee, fee_3, fee_2, Fee`。JSON、查询字段和前端使用相同名称，数据库中的生成配置保持不变。没有标主键字段时，`id` 列按主键生成（模型的 `ID` 固定对应 `id` 列）。字段名恰为 `CreatedAt`、`UpdatedAt` 时，gorm 标签加 `autoCreateTime:false`、`autoUpdateTime:false`：gorm v1.31.2 按名字给这两个时间、整数字段自动填时间，Java 则照写 null。验证：单元测试为 `TestGoFieldName`、`TestGoFieldsUniqueNoSkip`（含 `go vet`）、`TestGoFieldsImplicitPrimary`；E2E 为 `test_infra_codegen_generated.py` 的 `test_field_names`，经管理端保存属性名、下载 ZIP，编译后经 HTTP 新增、修改，再从详情与直接 SQL 读回。
- 模板里的 Velocity 写法按本次用到的情况移植：大小写转换用 Go 的 Unicode 映射（Java 按默认区域）；字典类型为 null 按空串；`#set` 赋 null 时保留旧值的行为没有模拟（56 组对照未出现差异）。
- 单表预览的 SQL、Vue、TS 与 Java 逐字节一致，ZIP 的压缩字节、时间戳与 Java 不同。

### 地区与 IP

- 用户 App 的地区树、字典数据和租户域名查询均免登录。地区树和字典需租户，域名查询忽略租户；使用管理员令牌访问 App 接口时返回 403。
- IP 的校验与查找按 ip2region 2.7.0 `Searcher#checkIP`、`search` 移植，输入按 Java `String#trim` 与 JDK 17 `Integer#parseInt`（BMP 的 37 段十进制数字），196 条输入与 Java 9be291b8 库级实跑逐条一致（`internal/framework/ip/testdata`），未经 Java 服务的 HTTP 层对照。只有 IPv4 的 v2 XDB，IPv6 按不合法处理，与 Java 相同按系统异常；错误日志的异常类名与文案按 Go 的错误记录。
- 查到的地区编号不在 `area.csv` 时返回「未知」，与 Java 相同；内嵌的这份 XDB 的全部区域都在 `area.csv` 里，实际不会出现。

### 短信

- 不实现 Java 的渠道客户端缓存与模板、渠道的本地缓存：每次查库、每次新建客户端，改配置立即生效。
- 渠道请求用独立的 HTTP 客户端：连接 10 秒、整体 30 秒超时，不跟随重定向（Hutool 默认不设超时）；传输失败只返回固定的阶段文案（不带请求地址与底层错误链），模板校验时这段文案进 1_002_012_002 的原因，Java 是 Hutool 异常的根因消息。响应体与回调报文只按严格 JSON 解析（Hutool 还接受单引号、无引号键、尾逗号与 XML），响应体按 UTF-8 解码、上限 8 MiB；字符串转数字不接受千分位与指数写法；HashMap 的红黑树桶不模拟（模板参数碰不到）；空指针等 JDK 异常文案按 JDK 17 的写法重建，未逐条实测。
- 照 Java 保留、与真实渠道可能不符的写法：钉钉的 `sign` 不做 URL 编码；七牛云模板查询把模板编号原样拼进路径；腾讯云模板查询的响应带 `Error` 时同 Java 按空指针处理。
- 验证码范围默认 100000～999999；Java `application.yaml` 配的是 9999～9999（为了测试方便），可用 `YUDAO_SMS_CODE_BEGIN`、`YUDAO_SMS_CODE_END` 改成相同的值。启动时要求 0 ≤ 起始 ≤ 结束 ≤ 999999（`system_sms_code.code` 在 MySQL、PostgreSQL 都是 varchar(6)）；Java 不校验，起始大于结束时发送报 IllegalArgumentException，超过 6 位时写库失败。其余验证码参数固定为 Java 的默认值，不可配置（当日条数 10 在 `today_index` 的 tinyint/int2 之内）。
- 验证码绑定签发租户：`system_sms_code.tenant_id` 写入请求的租户（Java `SmsCodeDO` 为 `@TenantIgnore`，此列恒为 0，同一手机号在 A 租户收到的验证码可在 B 租户登录或找回密码）。租户不一致时报 1_002_014_000，不占错误次数、不认领；`tenant_id` 为 0 的旧行在任何租户都不通过，升级时未用的验证码需重新获取；与 Java 共用一个库时，Java 发出的验证码 Go 不认，Go 发出的 Java 仍认。发送间隔、每日条数仍按手机号跨租户计算，IP 额度不变。忽略租户的上下文签发与使用都报系统异常（认证接口不会出现）。与 Rust 的做法一致。
- 同一手机号并发签发只有一个成功、其余报发送过快（Java 先查最新一条再插入，并发时都通过，当日序号重复）。串行用数据库命名锁（MySQL `GET_LOCK`，OceanBase 上再加一把行锁，PostgreSQL 事务级 advisory 锁，第 9 节），Java 没有对应的锁；各语言的锁名未对齐，同一库上混跑多种实现时互不串行。
- **OAuth2 令牌序列**（PostgreSQL）：Java 9be291b 的 `OAuth2RefreshTokenDO` 与 `OAuth2AccessTokenDO` 都是 `@KeySequence("system_oauth2_access_token_seq")`，Go 照此让刷新令牌取访问令牌序列（`db.sequenceOverrides`）。早期的 Go 版本按表名取 `system_oauth2_refresh_token_seq`，它写过的库里刷新令牌编号可能超过访问令牌序列，升级前在停服或无签发时执行一次（服务启动时不改库，根 SQL 不改）：
  `SELECT setval('system_oauth2_access_token_seq', GREATEST(s.last_value, t.high), s.is_called OR t.high >= s.last_value) FROM system_oauth2_access_token_seq s, (SELECT GREATEST((SELECT COALESCE(MAX(id), 0) FROM system_oauth2_refresh_token), (SELECT COALESCE(MAX(id), 0) FROM system_oauth2_access_token)) AS high) t;`
  只在两张表的最大编号已达到序列的下一个可用号（已取过号为 `last_value + 1`，从未取号即 `is_called = false` 时为 `last_value`）时把序列推到该编号（下一个为最大编号 + 1），否则保持原值与 `is_called`：Java 写入的库不变，空库与从未取号的序列（新库为 1/false，下一个是 1）不会被改成已调用；重复执行结果相同，只前移、不回退。两参数的 `setval` 会把从未取号的序列改成已调用，下一个号多跳一位（不冲突），所以用三参数。`system_oauth2_refresh_token_seq` 之后不再使用。执行窗口要覆盖同库所有签发令牌的进程（含 Java 与其它实现），执行后再启动当前版本；回切到早期版本时，停写期间先把 `system_oauth2_refresh_token_seq` 用同样的三参数 `setval` 推到两表最大编号之后，否则它按旧序列取号会撞上已写入的刷新令牌。序列设了 CACHE 大于 1 时，已连接会话缓存的号段在 `setval` 后仍会发出，须旧连接全部断开后再恢复签发（默认 CACHE 1，大于 1 未实测）。MySQL 两张表各自自增，不受影响。验证在 `e2e/tests/test_oauth2_token_sequence.py`。
- 短信日志不存认证验证码：新写的日志正文与参数是 `******`；管理端读出认证场景模板的日志时把参数里的 `code` 与正文里出现的该值换成 `******`（库里 Java 写入的旧日志），非认证模板原样。API 访问日志与错误日志不记 `sms-login`、`reset-password` 的 `code`（`apilog.familySanitizeKeys`），手机号照记。
- 回调只更新该渠道发出的日志（日志编号与流水号都限定渠道编码），Java 一个渠道的回调可以改写其它渠道的日志。日志的渠道编码取实际渠道，Java 取模板上冗余的渠道编码（渠道改编码后两者不同）。回调仍不验签：各家的验签要额外的配置（如回调密钥），按厂商能力另定，不凭空加参数导致正常回执失联。
- 华为云回调表单里不完整的 UTF-8 百分号序列（如 `%E8%8A`）按 Java 解成一个 U+FFFD。
- `create_ip` 列宽 15 放不下 IPv6，写库失败，与 Java 相同。`X-Forwarded-For` 取值与代理部署边界没有与 Java 对照。
- 匿名找回密码不写「重置用户密码」操作日志：Java 异步写入时 `user_id` 为 null，违反 NOT NULL 而丢失，Go 直接跳过（`operatelog.Dispatch` 对匿名请求一律不写）。

### 邮件

- 不实现 Java 的 `mail_account`、`mail_template` 缓存：每次查库，修改立即生效。
- 每步限时（Java `mail.smtp.timeout` 是单次读超时、连接不限时，`timeout` 为 0 时不限制），整次发送另有 10 分钟上限（Java 没有），QUIT 最多等 5 秒；停止服务超过 10 秒时取消仍在进行的发送；TLS 校验证书链与主机名（同固定 Java，Angus Mail 2.0.5 默认校验主机名），用系统信任库。
- `send_exception` 只记「SMTP 阶段 + 归一化原因 + 数值应答码」，如 `SMTP 投递失败：服务器永久拒绝，应答码 550`、`SMTP 连接失败：服务器拒绝连接`、`SMTP 投递超时（3000 毫秒）`、`SMTP 认证失败：服务器对 PLAIN 认证要求继续应答`，不含服务端回复原文（Java 为根因异常类名与消息，如 `AuthenticationFailedException: No authentication mechanisms supported by both server and client`）。只实现 LOGIN、PLAIN 两种认证（JavaMail 还有 DIGEST-MD5、NTLM、XOAUTH2）。PLAIN 被要求继续应答时 Go 经 `net/smtp` 回 `*` 取消后 QUIT，Java 直接断开连接，两者都不投递。EHLO 的扩展名按服务端原样的大写匹配（`net/smtp` 不折叠大小写；JavaMail 折叠，服务端写成小写 `auth` 时 Java 照常认证，Go 视为没有声明，实跑 `lower_auth`）。
- `Message-ID` 为 `<32 位十六进制@本机名>`（JavaMail 为 `<哈希.序号.毫秒@本机名>`，本机实跑本机名为 localhost）；本机名不是字母、数字、`-`、`.` 或总长超过 255 时用 localhost。MIME 结构（multipart/mixed 里一段 Base64 的 UTF-8 HTML，Java 对 ASCII 正文用 7bit）与编码字不逐字节对照 JavaMail：编码字一律 B 编码（Java 在 ASCII 占多数时用 Q 编码，编码字的切分也不同），折行位置按 Java 的规则（To、Cc、ASCII 主题与纯中文发件人名称与 Java 实跑逐字节相同）。没有名称时 From 只有邮箱（同 Java）。发件人名称直接与账号邮箱组成地址（Hutool 先拼成 `名称 <邮箱>` 再解析，名称含 `<`、`,` 等字符时结果不同）。
- 正文的 Jsoup 处理（`jsoup.go`）与 Jsoup 1.24.1 实跑逐字节一致：`jsoup_test.go` 固定 8743 条（手选 2743 条含全部 2125 个 HTML5 实体名、超深嵌套与超长文本，种子 20260722 的随机 4000 条与变异 2000 条，`testdata/jsoup_cases.tsv.gz`），另用种子 4242、777 各跑过 9 万、4 万条未入库的语料也全部一致（`JSOUP_EXTRA_CASES` 可复跑）。唯一已知差异：非法 UTF-8 字节 Go 原样保留，Java 为 U+FFFD；正文来自 JSON 解码，请求里不会出现。

### 社交登录的差异与 OAuth2 管理端

安全相关的几条与 Rust 一致。

- 不保存可复用的授权材料：`system_social_user` 的 `token` 为 NULL、`code` 为空串、`state` 为 NULL，`raw_token_info` 去掉令牌字段；Java 原样保存令牌、授权码与 state，并在 `authSocialUser` 里先按 type + code + state 查库复用社交用户。Go 用 Redis 接续记录代替这条查库：未绑定的社交登录留下 10 分钟、只能取用一次的记录（键里只有授权码与 state 的摘要），随后带同一 code、state 的账号密码登录取用它，不再请求平台；社交客户端的凭据在两步之间被改动时报「社交平台配置已变更，请重新授权」。个人中心绑定不取用接续记录。管理端详情与分页的 `token`、`code`、`state` 为 null，原始数据去掉凭据字段（库里 Java 写入的旧数据同样处理）。
- state 一次性且绑定上下文：Java JustAuth 只检查 state 是否存在、不删除，任何租户与客户端都能复用；Go 的 state 绑定租户、用户类型、平台与社交客户端编号，比较一致才原子删除，不一致时不通过也不消耗，同一 state 第二次使用报 `Illegal state`。
- 授权码与 state 限 256 个字符（登录、社交登录、绑定，按请求参数不正确返回）；Java 不限制，超长值写库时失败。
- 平台返回错误时只给本地文案与平台错误码（如「社交平台返回错误（错误码 invalidAuthCode） [DINGTALK_V2]」），网络错误与非 JSON 响应给固定文案；Java 的 JustAuth 把平台的 message 原文放进 1_002_018_000。平台请求不跟随重定向、不走 `HTTP(S)_PROXY`。
- 绑定时在事务里锁定被绑定的用户，用户不存在或已停用时报 1_002_003_003、1_002_003_006；Java 不校验用户。账号密码登录的绑定在密码与状态校验之后，绑定失败时不签发令牌、不记成功日志（同 Java）。
- 社交登录、绑定的 API 日志不记 `code`、`state`、`socialCode`、`socialState`，社交客户端与 OAuth2 客户端的写入不记密钥，批量删除令牌不记 `accessTokens`（`apilog.familySanitizeKeys`，与参数配置的有意差异同一机制）。
- 社交用户的昵称、头像超过列宽（32、255）时按字符截断；Java 写库失败。
- OAuth2 客户端与社交客户端每次查库，不实现 Java 的客户端缓存，修改立即生效。

### SSE

- 客户端断开时 Go 由请求上下文立即得知并移除连接；Java 要等下一次写出（业务消息或心跳）失败才移除。每次写出设发送超时时间（默认 3 秒）的写截止时间，超时按写出失败移除；Java 的写出阻塞到 Tomcat 的套接字超时，期间其它发送等锁、按跳过计数。
- 只登记 GET：Spring 的 `@GetMapping` 同样接受 HEAD（建立一条收不到响应体的连接），Go 对 HEAD 按方法不匹配处理（已登录 405、匿名 401）。
- `yudao.sse.path` 固定为 `/infra/sse`，发送方式见第 9 节。时长环境变量用 Go 的写法（`25s`、`500ms`）或毫秒整数，不接受 Spring 的 `PT25S`、`1d`。
- 连接建立时 Java 先把 connected 事件写进缓冲再注册、注册失败时丢弃；Go 先注册、持发送锁写出响应头与 connected，注册之后到达的消息排在其后，顺序与 Java 相同。

### 定时任务

- 调度默认只运行一个实例。集群模式按第 9 节认领，Redis 保留认领记录时同一计划时刻至多认领一次，同一租约内的重试可能让处理器执行多次。两种模式都不补跑停机期间错过的触发（集群模式只在宽限内接受迟到的候选）。Java 启动时补上，落后不超过 60 秒的逐个补，超过的合并成一次（Quartz 2.5.2 实跑）；Go 没有保存下次触发时间。
- 启动时只调度处理器已登记的开启任务，未登记的跳过并记警告（与 Rust 相同）。Java 启动只恢复 Quartz 存储（`qrtz_*`）里已有的任务，全新的库什么都不跑；根 SQL 的 `infra_job` 有四个开启的其它模块任务（每 5 秒的 `ai2IndexJob` 等），照 `infra_job` 全部调度会不断写失败日志。「同步」与单个任务的创建、修改、改状态照 Java 调度未登记的处理器，到点写失败日志（结果 `NoSuchBeanDefinitionException: No bean named '…' available`，同 Java 的根因信息）。
- 修改时处理器名改成其它未删除任务在用的名字报 1_001_001_001（与 Rust 相同）。Java 不校验，Quartz 仍按旧的 JobKey 执行旧处理器；Go 按任务编号调度、执行新处理器。
- Cron 触发落后超过 60 秒时，Go 在处理器空闲后立即合并执行一次；Java 由后台的错过扫描改期后执行，时间可能稍晚（Quartz 2.5.2 源码推断，未实跑）。
- `get_next_times` 的 `count` 上限 10000，超过按系统异常；Java 不设上限（很大的值会长时间计算并占用内存）。负数同 Java 为系统异常。
- 处理器内部出错时，执行日志的结果取 `errors.Unwrap` 链最内层错误的文本（包装的上下文与完整链只进运行日志）；Java `getRootCauseMessage` 是根因异常的「类简称: 信息」，Go 的错误没有对应的类名。未登记处理器的文案（`NoSuchBeanDefinitionException: …`）照 Java 重建。
- 停止服务时先停止接受触发、再排空 HTTP，顺序同 Spring（第 9 节）。等执行中的处理器至多 10 秒，到期取消处理器的 ctx，再至多等 3 秒，之后不再等待、不再写执行日志；停止开始后已到点而尚未写日志的触发不再执行（Quartz 已交给线程池的触发照常执行，未实跑），重试等待随之结束（Java 的 `refireImmediately` 在工作线程里继续，未实跑）。Java 一侧的停止顺序由字节码中的阶段值与 Spring 的 `DefaultLifecycleProcessor` 规则推断，没有起完整 Java 服务对照 SIGTERM。固定 Java 的 `application-dev.yaml`、`application-local.yaml` 都配了 `spring.quartz.wait-for-jobs-to-complete-on-shutdown: true`（Spring 默认 false），关闭时一直等到执行中的任务结束，没有时限；local 默认还排除了 `QuartzAutoConfiguration`，不开启调度（接口报「定时任务 - 已禁用」）。
- 暂停后恢复时错过的触发同 Java 补上（Quartz 2.5.2 实跑），暂停时刻取 `infra_job.update_time`。MySQL 的该列只到秒、四舍五入，暂停后不到半秒内的那次触发可能不补；暂停时还在等处理器的触发作废，Java 恢复后照常补；集群中恢复后补上期间，其它实例先认领了更晚的时刻时，余下的不再补。直接写库的暂停任务恢复时同样按 `update_time` 补，Java 要先「同步」才有触发器。
- 创建任务时请求里的负数编号：Java `createJob` 有事务（`@Transactional(rollbackFor = Exception.class)`），插入后回填生成键越界的 `ExecutorException`（同部门等创建，r5 实跑）随之回滚、不留行，HTTP 为系统异常；Go 在写库之前返回同样文本的系统异常、不写库（Java 的回滚由源码推断，未起 Java 服务实跑）。表达式不再触发与负数编号同时出现时，两边都先报负数编号（Java 先插入、再加入 Quartz）。
- 执行日志分页的 `beginTime`、`endTime` 按 Spring 6.2.19 `DataBinder` 实跑（43 条，`web/testdata/datetime_format_probe.tsv`，`TestPropTimeMatchesSpring` 逐条对照值与错误文案）：全是 `Character.isWhitespace` 空白（含全角空格，不含不间断空格、U+0085、U+FEFF）的为 null；有文本时不去首尾空白，带空白的为类型错误；主格式 `yyyy-MM-dd HH:mm:ss` 严格（不接受小数秒、单个数字的月日时、2 月 30 日），失败时回退 ISO `LocalDateTime.parse`（`T` 不区分大小写，秒可省略，小数 1–9 位）；多个值取第一个。差异只有一条：ISO 回退接受带 `+` 的 5 位以上年份（如 `+12026-01-02T03:04`），超出 MySQL `datetime` 的范围，Go 按类型错误。其它模块的 `PropTimeRange`（时间范围）共用同一个严格的解析，但仍按自己的规则去首尾空白；两者的错误文案（字段注解的顺序、拆分与多值的报错值）按真实 VO 逐条对照（见代码生成一组末尾的手写模块说明）。
- 修改时 `handlerParam` 为 null：Java 的 `updateById` 跳过 null、库里保留原参数，但 `SchedulerManager#updateJob` 把请求里的 null 写进新 Cron 触发器，之后 Cron 执行读到 null，「执行一次」与「同步」仍读库里的原参数。Go 只以库为准，Cron 与手动执行都用库里的原参数。创建时参数为 null 两边相同（库与触发器都是 null）；空串照常写入。
- 同一处理器名的并发创建：Java 先查重再插入，两个请求都通过查重时后到的在 Quartz 加入调度（JobKey 即处理器名）时抛 `ObjectAlreadyExistsException`、整体回滚为系统异常，未并发时为 1_001_001_001。Go 在进程内串行，后到的都是 1_001_001_001，库里同样只留一个有效任务。修改改名时 Go 用同一约束（Java 不校验，见上）。
- 暂停不取消排队中的「执行一次」：Go 仍在处理器空闲后执行；Java `pauseJob` 同时暂停该任务尚未触发的手动触发器，恢复后才执行（Quartz 2.5.2 实跑）。Go 的排队只在内存里，留到恢复会随重启丢失，所以不改。删除两边都取消。
- Cron 自然耗尽（之后没有触发时间）后 Go 移出调度，之后修改、重新开启按新的表达式调度；按 Quartz 源码，Java 的触发器完成后连同非持久的任务一起移除，之后 `rescheduleJob` 找不到旧触发器时不调度、`resumeJob` 什么也不做，要「同步」才恢复（未实跑）。
- 表达式展开合计超过 2^20 次迭代（如年份 `1970-2147483647`，或上千段逗号分隔的大范围）时报 CRON 表达式不正确；Java 在单段过大的输入上耗尽内存或不终止（实测 256 MB 堆下 OOM），段数多而每段不大的长列表 Java 照常解析（耗时随段数增长），Go 同样拒绝（未逐条实跑 Java；合计 2^20 以内的照常解析，如 1000 段 `1970-2999`）。表达式超过 64 KiB（字节）时 Go 不解析、报 CRON 表达式不正确；Java 不限长度，能解析的照常往下走，再因 `cron_expression` 列为 varchar(32) 写库失败、按系统异常返回（由源码与表结构推断，未实跑）。年份大于约 2.92 亿时 Java 的毫秒数 long 溢出、结果取决于回绕，Go 一律视为不再触发（实测样本都与 Java 相同）。
- `demoJob` 各租户按编号升序依次执行（Java `parallelStream` 并行），结果的键顺序按依次放入后的 `ConcurrentHashMap` 遍历顺序；Java 桶内顺序随并行写入的先后变化。
- Cron 的时区换算用 Go 读取的时区库。Africa/Casablanca 的未来日期本机时区库（macOS 与 Go 自带的 `zoneinfo.zip`）与 JDK 17.0.17 的 tzdata 相差一小时，服务时区设为该时区时触发时刻随时区库；默认的 Asia/Shanghai 不受影响。

### PostgreSQL

- 用根 SQL 原样初始化 PostgreSQL 后，`system_tenant_seq` 从 167 开始，而种子 `system_role` 已有 `tenant_id` 为 167～172 的「租户管理员」角色：第一次经接口新建的租户取到 167 时报 1_002_002_001「已经存在名为【租户管理员】的角色」、整笔回滚而序列照样前移，直到序列越过 172（与 Rust 第 8 节的记录相同；Java 同一脚本用同一序列，按源码推断同样如此）。根 SQL 不改，服务启动不改库（不检查、不校准序列）；独立导入根 SQL 后、首次创建租户前，由部署方在停服且没有其它取号方时执行 `go/deploy/postgresql-after-import.sql`（与 Rust `rust/deploy/` 的同名脚本同一写法）：把 `system_tenant_seq` 推到 `system_tenant` 与当前 schema 所有整数 `tenant_id` 列已用的最大编号，`system_oauth2_access_token_seq` 推到两张令牌表的最大编号（同本节「短信」里令牌序列的三参数语句），只在下一个值不大于已用编号时前移、不回退已超前的序列、可重复执行；候选表从 `pg_catalog` 列出，末尾按同一候选核对、仍落后时报错。改动任何序列之前先预检：三张固定表与两条序列存在，候选表的 `tenant_id` 列与固定表的 `id` 列可读，候选表上没有对当前账号生效的行级安全策略（`relrowsecurity` 且账号不是超级用户、没有 BYPASSRLS，且表 FORCE 或账号不是所有者），两条序列有 SELECT 与 UPDATE；有一项不满足就列出全部问题报「部署账号 … 看不到完整的行集或改不了序列，未改动任何序列」退出，提示改用表的所有者、超级用户或带 BYPASSRLS 的账号，不关闭也不绕过策略。预检的原因：策略只放行一部分行时，MAX 与末尾核对同样被过滤、脚本会误报成功；令牌序列缺 UPDATE 时，租户序列已推进而令牌序列没动。setval 不随事务回滚，预检之后若在两段之间中断，按脚本头部的两条查询分别核对两条序列，修好后完整重跑（只前移、可重复）。原样导入执行后下一个租户为 173。`e2e/go/run.sh --db postgresql` 导入后、启动服务前执行同一文件；`--raw-import` 不执行，供 `test_tenant_sequence.py` 做原样对照。MySQL 根 SQL 的 `AUTO_INCREMENT` 为 173，不需要处理。
- 代码生成的菜单 SQL 照 Java 模板：PostgreSQL 分支按 `lastval()` 取菜单编号，要求 `system_menu.id` 默认取 `system_menu_seq`；根 SQL 的表没有默认值，原样执行会因 `id` 为 null 失败（Java 相同）。
- `timestamp` 存到微秒：按秒给出的时间范围（如 `createTime[1]` 与创建时刻同一秒）在 PostgreSQL 上查不到同一秒内稍后写入的行，MySQL `datetime` 只到秒时能查到；Java 在两种库上相同。

### Excel

- 只读取 xlsx。xls（BIFF）与 CSV 按系统异常拒绝（`framework/excel.ErrUnsupportedFormat`）；Java 的 Fesod 按内容识别，三种都能读。
- 字典列每次导出、导入按请求查库（同一请求内复用），不实现 Java `DictFrameworkUtils` 的 1 分钟缓存：改字典后立即生效。
- 导出的工作簿在内存里生成后一次写出；Java 边生成边写响应流。数据量很大时 Go 占用更多内存。
- 列宽按 Fesod 的同一规则计算并写成 `<col width>`，表头与日期的样式按 Fesod 默认值手写，没有与 POI 生成的 xlsx 逐字节对照（单元格类型、取值、表头文本与工作表名由 E2E 解析验证）。
- 用户导入时按数据权限查不到、但租户内已有同名账号：记为「用户账号已经存在」（与 Rust 相同）；Java `selectByUsername` 受数据权限约束，查不到就再插入一个同名账号。
- 导入的校验失败原因字段按 `UserSaveReqVO` 声明顺序、同字段按规则顺序拼接（与 Rust 相同）；Java 的 `ConstraintViolationException` 按 `HashSet` 遍历，顺序不确定。
- 导入更新是否「匹配到行」按事务内加锁的查询判断（MySQL 驱动返回变化的行数），与 Java 的匹配行数语义相同。
