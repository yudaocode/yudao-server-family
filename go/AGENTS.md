# Go 实现约定

继承[根规范](../AGENTS.md)，这里只写 Go 的做法。

## 1. 现状

- MySQL P0 第一阶段（登录纵切）已实现：单 module 装配 Gin、GORM、go-redis 与启动；登录前三个租户接口（`get-id-by-name`、`simple-list`、`get-by-website`）；三种自实现验证码（`/system/captcha/get`、`/check`）；账号密码登录、权限信息、刷新令牌、登出；租户与令牌隔离按第 8 节。注册（`/system/auth/register`，参数 `system.user.register-enabled` 经 `infra/api.ConfigAPI` 读取）与扫码登录（`create-qrcode`、`confirm-qrcode`、`qrcode-login`，Redis 键与三段 Lua 同 `AdminAuthQrcodeRedisDAO`，`internal/system/auth/qrcode.go`）已实现。
- P1-A（System 管理端第一组）已实现：部门、岗位、字典类型与数据、角色、菜单、授权（角色菜单、数据范围、用户角色）、用户与个人中心、租户与租户套餐的管理接口，登录日志、操作日志查询，五种数据范围，操作日志写入。
- P1-B 已实现：参数配置的管理接口；API 访问日志与 API 错误日志的写入（`web.APILog` 中间件、`framework/apilog`）与管理端查询、错误日志处理状态（`internal/infra/logger`）；文件配置与文件的管理端接口（`internal/infra/file`），DB、LOCAL、FTP、SFTP、S3 五种存储都已实现；FTP、SFTP、S3 在本轮专用的 FTP、SFTP、MinIO 容器上验收（`e2e/go/run.sh --file-storage`，主库为 MySQL 与 PostgreSQL 各跑过），没有连过云厂商的对象存储（第 9 节）。
- P1-C 已实现：通知公告的管理接口与推送（`internal/system/notice`）；站内信模板、发送与「我的站内信」（`internal/system/notify`，模板参数用 `framework/javajson`）。
- 短信已实现（`internal/system/sms`，第 9 节）：渠道、模板、日志的管理接口，测试发送，阿里云、腾讯云、华为云、七牛云四个免登录回调，五个渠道客户端（另有钉钉调试渠道）；管理端发送验证码、短信登录、找回密码（`internal/system/auth/sms.go`）。渠道请求只做了单元测试对照，没有连过真实渠道。
- 邮件已实现（`internal/system/mail`，第 9 节）：账号、模板、日志的管理接口与发送；SMTP 用标准库 `net/smtp`，正文按 Jsoup 1.24.1 的规则处理（`jsoup.go` 移植 Jsoup 的分词、建树与输出，实体表用标准库 `html`，不引入依赖）。经 HTTP 的投递只用 E2E 进程内的明文 SMTP 验证，STARTTLS 与隐式 TLS 只有单元测试。
- OAuth2 管理端与社交登录已实现（第 9 节）：OAuth2 客户端的管理接口、访问令牌的分页与强制退出；社交客户端、社交用户的管理接口，社交授权跳转、社交快捷登录、账号密码登录时绑定、个人中心绑定与解绑（`internal/system/social`）。经 HTTP 只用 E2E 的本机钉钉替身验证，其它平台只有请求层的单元测试。OAuth2 授权码模式与开放接口（`/system/oauth2/*`）、小程序订阅消息不在首版。
- 社交平台请求层（`internal/system/social/provider`）：对应 JustAuth 1.16 的授权地址、state 存取（Redis 原子比较删除，state 绑定租户、用户类型、平台与社交客户端）、钉钉（新版）、企业微信、微信公众号、微信小程序的换码与取用户，响应与原始数据去掉凭据字段；不依赖第三方 SDK，只用标准库 HTTP（不跟随重定向、不读代理环境变量）。请求格式按 JustAuth 源码与 Java 实跑的授权地址（`testdata/authorize-probe.txt`）对照，没有连过真实平台。微信公众号授权地址里的 `redirect_uri` 按 JustAuth `GlobalAuthUtils.urlEncode` 把空格编码为 `%20`、`*` 编码为 `%2A`（`~` 照 Java 实跑为 `%7E`），其它平台的 `client_id` 按表单编码（Java 不编码，凭据里没有特殊字符时相同）。出站请求：自带的 HTTP 客户端同样被包装为不跟随重定向，3xx 响应去掉 `Location` 后按普通响应处理，Go 在调用重定向策略前解析 `Location` 的错误也不进日志；响应体上限 8 MiB，超过时报「社交平台响应过大」；非 2xx 只记状态码告警、仍按 JSON 解析（同 JustAuth 不看状态码）；传输错误只记固定分类（超时、域名解析失败、连接被拒绝、证书校验失败等），不带地址与底层错误文本。state：登录回传的空值或超过 128 字节时不查缓存、直接 `Illegal state`（服务端签发的是 32 位十六进制，Java 同样查不到）；签发用 Redis SET 覆盖并重置 24 小时有效期，与 Java `AuthStateRedisCache` 相同，state 是服务端生成的 UUID，不接受外部传入，重复签发冲突只在 UUID 碰撞时出现，不另作处理。凭据字段过滤的键表与 Rust `CREDENTIAL_KEYS` 相同（忽略大小写与下划线）。
- WebSocket 已实现（第 9 节）：`/infra/ws` 的握手、会话、JSON 消息分发与进程内发送（`framework/websocket`），演示消息监听与对 system 的发送入口（`internal/infra/websocket`、`internal/infra/api`）；公告推送的 `transport=WEBSOCKET`。SSE 已实现（第 9 节）：`/infra/sse/connect`、`/infra/sse/close`、心跳与进程内发送（`framework/sse`），管理端 `get-config`、`send-demo` 与公告推送的 `transport=SSE`（`internal/infra/sse`）；与 Java 一样默认关闭，`YUDAO_SSE_ENABLE=true` 打开（`YUDAO_SSE_*` 见第 9 节）。Redis 监控已实现：`/infra/redis/get-monitor-info`（`internal/infra/redis`），INFO 与 INFO commandstats 的文本按 JDK 17 `Properties#load` 解析，键按底层 `ConcurrentHashMap(8)` 的遍历顺序输出（`framework/javaprops`，对照 JDK 17 实跑）。地区与 IP 已实现：管理端 `/system/area/tree`、`/system/area/get-by-ip`（`internal/system/ip`），内嵌 Java 同版本的 `area.csv`、`ip2region.xdb`（`framework/ip`，来源见该目录 NOTICE），IP 的解析与查找对照 Java 实跑。数据源配置已实现：`/infra/data-source-config/*`（`internal/infra/db`），密码按 `EncryptTypeHandler` 加密存储（`framework/db.Encryptor`，对照 hutool 实跑），保存前真实连接校验只支持 `jdbc:mysql://`、`jdbc:postgresql://`（两种都用本轮专用库的真实账号验收）。代码生成的表定义管理已实现：`/infra/codegen/db/table/list`、`create-list`、`update`、`sync-from-db`、`delete`、`delete-list`、`table/list`、`table/page`、`detail`（`internal/infra/codegen`），表结构读取 MySQL（`information_schema`）与 PostgreSQL（`pg_catalog`）；预览与下载 `/infra/codegen/preview`、`download` 已实现，只支持前端 Vue3 Element Plus 与单表（ONE）、主子表的子表（SUB）模板，后端生成 Go 代码（第 9 节），其它组合返回 501。定时任务与执行日志已实现（本地模式，第 9 节）：`/infra/job/*`、`/infra/job-log/*`（`internal/infra/job`），Cron 与调度器在 `framework/job`。Excel 已实现（第 9 节）：System 与 Infra 的 15 个 `export-excel`（不含演示接口）与用户导入模板、导入，读写在 `framework/excel`。PostgreSQL 已支持（第 6 节）：同一份代码按 `YUDAO_DATABASE_URL` 的协议连接 MySQL 或 PostgreSQL，同一批 HTTP E2E 在 PostgreSQL 17 上通过（`e2e/go/run.sh --db postgresql`，第 11 节）。其余 System/Infra 接口还没有实现。
- 已用到的依赖以 `go.mod`、`go.sum` 为准：Go 1.27（`toolchain go1.27.4`）、Gin 1.12、validator v10、GORM 1.31 + MySQL 驱动与 PostgreSQL 驱动（`gorm.io/driver/postgres` 1.6，底层 pgx v5 的 `stdlib`）、pgx v5（主库为 PostgreSQL 时的连接，数据源配置的 PostgreSQL 连接校验，代码生成经 `pgx/v5/stdlib` 打开数据源）、go-redis v9、google/uuid、gorilla/websocket v1.5.3（WebSocket，第 12 节）、`x/crypto/bcrypt`、`x/image`（验证码的字体渲染）、`log/slog`。swaggo/swag 还没有引入；go-quartz 对照未通过、不引入（定时任务的 Cron 移植 Quartz，第 9 节）。
- 错误码与枚举按 Java 的 `module/system/enums` 放在 `internal/system/enums/`（第 3 节）。路由登记用 `web.RouteGroup.Handle(方法, 路径, 访问规则, handler)`，访问规则为 `PermitAll`、`PermitAllTenantIgnore`、`Authenticated`、`RequirePermission(...)`。未匹配的路由与方法不匹配用同一个 `RouteGroup` 的 `NoRoute`、`NoMethod`（第 4 节）。查询参数用 `web.RequestParam`（对应 `@RequestParam`）、`web.ID`、`web.IDs`，查询对象用 `web.BindQuery`（第 4 节）。
- 启动时只读检查本阶段用到的表与列（`information_schema`），缺列直接退出；不建表、不改表。数据库、Redis 连接串解析或连接失败时，错误信息只写固定的格式说明或下游错误，不回显原地址（避免把密码写进日志），`db_test.go`、`redis_test.go` 用合成的密码做回归。
- 环境变量与 Rust 一致：`YUDAO_DATABASE_URL`（`mysql://用户:密码@主机:端口/库名` 或 `postgres://`（`postgresql://`）`用户:密码@主机:端口/库名[?参数]`，必填；PostgreSQL 的参数按 pgx 解析，如 `sslmode`）、`YUDAO_REDIS_URL`（必填）、`YUDAO_SERVER_ADDR`（默认 `127.0.0.1:48080`，`127.0.0.1:0` 取随机端口，实际地址见日志 `msg=开始监听 addr=…`）、`YUDAO_TIME_ZONE`（默认 `Asia/Shanghai`）、`YUDAO_CAPTCHA_ENABLE`（默认 true）、`YUDAO_CAPTCHA_TYPE`（`blockPuzzle` 默认、`clickWord`、`pictureWord`）、`YUDAO_CAPTCHA_WATER_MARK`（默认「芋道源码」）、`YUDAO_LOG_LEVEL`（默认 info，取 debug/info/warn/error，不区分大小写）、`YUDAO_DATABASE_MAX_OPEN_CONNS`（连接池上限，正整数，默认 20，空闲连接取它与 10 的较小值；E2E 用 1 检查事务里有没有另取连接池连接）。`YUDAO_ACCESS_LOG_ENABLE`（`yudao.access-log.enable`，默认 true；只管 API 访问日志，错误日志总是记录）。`YUDAO_ENCRYPTOR_PASSWORD`（`mybatis-plus.encryptor.password`，默认与 Java 相同；加密字段的 AES 密钥，只能是 16、24、32 字节，启动时检查）。`YUDAO_SMS_CODE_BEGIN`、`YUDAO_SMS_CODE_END`（`yudao.sms-code.begin-code`、`end-code`，非负整数，默认 100000、999999，开始不能大于结束；验证码按结束值的位数补零，库里 `code` 列只有 6 位）。`YUDAO_SOCIAL_API_BASE_OVERRIDE`（只供测试，默认空：社交平台的服务端请求改发到 `http://127.0.0.1:端口`，不接受其它主机，启动时打一条 WARN）。`YUDAO_CAPTCHA_ENABLE`、`YUDAO_ACCESS_LOG_ENABLE` 按 Go `strconv.ParseBool` 解析（`1`、`t`、`true`、`TRUE`、`True` 及对应的假值），空值取默认。「开始监听」一行固定按 INFO 输出，不受 `YUDAO_LOG_LEVEL` 影响，日志级别调到 warn、error 时运行入口照样能读出随机端口。
- 验证码素材：底图原样取自 Java `yudao-module-system/src/main/resources/images`（9be291b8，MIT），原版权与许可全文在 `internal/framework/captcha/assets/LICENSE-images.txt`；字体取自 Rust 已裁剪的 Noto Sans / Noto Sans SC 子集，OFL 许可在 `assets/fonts/`。两份许可随 `embed` 一起进二进制。图片目录（`jigsaw/`、`pic-click/`）只放 PNG，许可文件放 `assets/` 根下。
- PostgreSQL 的验收用同一组 HTTP E2E（`run.sh --db postgresql`，`postgres:17-alpine`），默认、单连接池、SSE 开启与文件存储（`--file-storage`）四种组合都在 PostgreSQL 上跑过。只实跑过 MySQL 8.4 与 PostgreSQL 17；其它版本与兼容 PostgreSQL 的国产库未验证，Vue3 浏览器验收只在 MySQL 上做过。
- 范围与 Rust 相同：Boot Mini 的 System + Infra，基线见根 `README.md`。Go 独立运行，首发单节点，先验 Vue3 Element Plus。
- 已确认的选型：Gin、go-playground/validator、GORM、go-redis、google/uuid、`golang.org/x/crypto/bcrypt`、标准库 `text/template` 和 `log/slog`、swaggo/swag。调度的 Cron 移植 Quartz 2.5.2（go-quartz 对照未通过），见第 9 节。其它依赖没有选定，见第 12 节。
- 建立 `go.mod`、验收命令或 E2E 入口时，在同一次变更里更新本文件。

## 2. 目录与依赖方向

```text
go/
├── go.mod                    # 单 module，锁定 toolchain
├── cmd/server/main.go        # 单进程入口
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

- framework 放跨业务能力，计划中的包有 web、security、tenant、datapermission、db、redis、captcha、ip、operatelog、websocket、sse、job，用到时再建（在线推送按 Java 的 `framework.websocket`、`framework.sse` 分成两个包，不另立 push；部门数据权限按 `yudao-spring-boot-starter-biz-data-permission` 的 `framework.datapermission` 命名为 `datapermission`）。业务表、业务 DTO 和业务流程留在 system 或 infra。
- framework 需要业务能力时（令牌校验、权限判定、租户校验、字典、操作日志和 API 日志的写入），在 framework 定义接口，由 system 或 infra 实现，app 注入。
- infra 不引用 system。system 只通过 `internal/infra/api` 调用 infra。
- 只用一个 module。有独立复用、独立发布的需要时再提出拆分。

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

- handler 只做三件事：取参、调用 service、包装响应。业务规则、数据库和 Redis 访问都不写在 handler 里。
- Gin 的类型只出现在 `handler.go` 和 `framework/web`。service 与 repo 的签名里用 `context.Context`，没有 `*gin.Context`。
- 请求体和查询参数用 `framework/web` 的 `BindJSON`、`BindQuery`，handler 不直接调用 Gin 自带的绑定。
- 校验失败的响应按根规范第 4 节：HTTP 200，`code` 为 400，`msg` 是「请求参数不正确:」加首个字段的文案。文案取自 Java VO 的注解，和 DTO 写在一起。多个字段同时违规时，按 DTO 的字段声明顺序取第一个。
- JSON 请求体按固定 Java DTO 的字段类型做 Jackson 默认的标量转换（固定基线用 Jackson 2.21.4），不对非字符串目标一律把 `""` 转成 null：
  - 已核对的空串情形：`String` 字段的 `""` 原样保留；`Long` 字段的 `""` 视为 null（`UserSaveReqVO.deptId`，Vue3 表单会提交 `deptId: ''`）；`Set<Long>` 字段的 `""` 报「请求参数类型错误」，不转 null（`UserSaveReqVO.postIds`）；`byte[]`、`char[]` 得到空数组；`Object` 保留空串，所以 `NotifyTemplateSendReqVO.templateParams`、`FileConfigSaveReqVO.config`（`Map<String, Object>`）里的 `""` 值原样保留。
  - `Map<String, Object>` 字段本身（Jackson 2.21.4 实跑，`output/go/notify-probe`，`web` 的 `TestDecodeMapFieldsMatchJackson`）：`null` 为 null；空串和只含不大于 U+0020 字符的字符串报「请求参数类型错误:」（冒号后为空，`InvalidFormatException` 的原值是空串）；其它字符串、数字、布尔、数组报「请求参数类型错误:字段」。需要键顺序与值的 Java 类型时（站内信等模板参数），字段用 `javajson.Value`：按 LinkedHashMap 读取（重复的键位置不变、取最后的值；整数按大小为 Integer、Long、BigInteger，小数为 Double），`JavaString` 是 Java `toString`，`JSON` 按 yudao ObjectMapper 写回（Long 在 ±(2^53-1) 开区间外写成字符串，非有限 Double 写成字符串）。读取上限同 Jackson `StreamReadConstraints` 的字节输入：嵌套 1000 层、数字 1000 位、属性名 50000 个 UTF-8 字节（实跑：`output/go/jackson-name-limit.Af0IO0`）、字符串值 20,000,000 个 UTF-16 码元，超出按系统异常。
  - 其它类型不按「集合、数组、对象」这类大类统一推断，按固定 Java 的实际 DTO 字段和反序列化器逐个对照。
  - 数字和布尔与字符串互转按 Jackson 默认：`String` 字段收到数字或布尔转成字符串，数值、布尔字段收到对应的字符串转成该类型。
  - 不照搬 Rust `parse_json_body` 对可空集合的放宽（Rust「与 Java 的差异」）。
  - **JSON 标量**（已用 Jackson 2.21.4 逐条实跑，`web.DecodeJSON` 的注释与 `TestDecodeJSONMatchesJackson` 是完整清单；新增标量类型先实跑再实现）：
    - `Integer`、`Long` 收到字符串：按 Java `String#trim` 去掉首尾 `<= U+0020` 的字符（全角空格、NBSP 不去），空串和 `"null"` 视为 null（`"NULL"` 不算）；再按 `Integer.parseInt`、`Long.parseLong`：可带一个 `+`/`-`，BMP 内的 Unicode 十进制数字（阿拉伯-印度、泰文、全角数字）都算，增补平面的数字（如 `𝟏𝟐`）不算；小数、指数、十六进制、下划线和超出范围报「请求参数类型错误:去空白后的原值」。
    - `Integer`、`Long` 收到 JSON 数字：整数字面量超出范围按系统异常；浮点先用未截断的值比较范围（`2147483647.5` 对 `Integer` 越界，系统异常），在范围内再向零截断（`2.9` → 2，`1e2` → 100）。`Long` 收到 `9223372036854775807.0`（即 2^63）取 `Long.MAX_VALUE`。
    - `Boolean`：JSON 整数非 0 为 true（任意大小），JSON 浮点报「请求参数类型错误:字段」；字符串 trim 后只认 `true/True/TRUE`、`false/False/FALSE`，`"1"`、`"yes"`、`"tRue"` 报「请求参数类型错误:原值」。
    - `String`：`"null"` 原样保留，JSON 数字保留原文（`1.50`、`1e2`、`-0`）。
    - 成员按文档顺序处理，第一个错误即返回、之后的输入（包括语法错误）不再看；同名成员依次赋值，最后一个生效（前一个出错时就停在前一个）。根对象之后的输入不解析（`{"a":1} garbage` 正常处理，不按系统异常）。
    - 开头的 UTF-8 BOM 跳过（Spring 按字节交给 Jackson，实跑确认）。只有 JSON 空白的请求体报「请求参数类型错误」，空请求体和 `null` 报「请求参数类型错误: request body 缺失」，未加引号的控制字符、单引号、尾随逗号等语法错误按系统异常。
- **集合字段里的 null 成员**（`[null, 1]`，以及按标量规则得到 null 的成员，如 `Long` 成员收到 `""`）：Java 把 null 留在集合里，各接口的结果不同（已按源码逐个核对），Go 解析时先去掉 null，再按字段的 `nulls` 标签处理（`web.DecodeJSON`）：
  - `nulls:"drop"`：Java 使用前就过滤掉的，直接丢弃（`PermissionAssignRoleMenuReqVO.menuIds`，按租户菜单 `removeIf`）。
  - `nulls:"布尔字段名"`：丢弃并置位同一结构体里的 `json:"-"` 布尔字段，由 service 在 Java 出错的那一步报同样的错误（`UserSaveReqVO.postIds` 报岗位不存在；`PermissionAssignUserRoleReqVO.roleIds` 按系统异常、整体回滚）。
  - 没有标签：按系统异常拒绝，Go 不保存 null 成员（第 13 节）。Java 会把 null 写进库：套餐 `menuIds`、角色 `dataScopeDeptIds` 是 JSON 列（JacksonTypeHandler，写成 `[null]`）；租户 `websites` 不是 JSON，是 `StringListTypeHandler` 的逗号分隔文本列（`CollUtil.join`，null 成员拼成文本 `null`，读回按 `StrUtil.splitTrim` 拆分；源码推断，未实跑）。新增集合字段时按 Java 的实际用法选其中一种。
  - 整个字段为 `null` 时结果为 nil，与 `[]` 区分（例如套餐菜单比较按 `CollUtil.isEqualList`，null 与空集合不相等）。
- `@RequestParam` 的类型错误按 Spring 6.2.19 `MethodArgumentTypeMismatchException` 的文案（已实跑）：`请求参数类型错误:Method parameter '参数名': Failed to convert value of type '源类型' to required type '目标类型'; 细节`。单值的源类型是 `java.lang.String`，同名参数出现多次时是 `java.lang.String[]`；`Long` 按 Spring `NumberUtils.parseNumber`（`0x`、`0X`、`#` 前缀按十六进制，细节如 `For input string: "1g" under radix 16`、`Sign character in wrong position`；其余按 `Long.valueOf`，细节 `For input string: "原值"`），多值时第一个就失败的细节是逗号拼接后的整串；`List<Long>` 单值时细节用去掉全部空白的整串、多值时用失败的那个元素；`Boolean` 的细节是 `Invalid boolean value [原值]`。`web.IDs` 返回 `web.LongList`：`ids=1,,2` 的空成员 Spring 转成 null 留在列表里，`NullAt` 记第一个 null 的位置，各删除接口按 Java 逐个处理到 null 时的结果实现（部门受限数据范围报「部门(null)不在数据权限范围内」、全部范围时忽略；角色、租户报不存在；菜单、用户按系统异常整体回滚；岗位、字典、套餐忽略）。单个空值 `ids=` 是空集合（`LongList.Empty`，Spring 6.2.19 实跑：`StringUtils.commaDelimitedListToStringArray` 对空串返回零个成员），与缺参（「请求参数缺失:ids」）、`ids=,`（两个 null 成员）分开：只调 `deleteByIds` 的批删对空集合直接返回 0，不写入也成功；Java 先 `selectByIds` 的接口（字典类型、参数配置的批删）对空集合生成 `IN ()`，按系统异常返回（`web.ErrSelectByIDsEmpty`）。
- `@URL` 按 `java.net.URL` 的构造规则判断（`web.javaURLValid`：只认 JDK 内置协议，端口按 `Integer.parseInt` 且不小于 -1，IPv6 须在方括号内，`jar:` 须含 `!/` 等），用例清单来自 JDK 17 实跑（`javaurl_test.go`）。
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
- 查询参数要能解析 Vue3 实际发出的形式。它用 qs 的 `allowDots` 序列化，数组是 `ids[0]=1`。绑定实现后用真实请求验证。
- 响应里空列表输出 `[]`，不输出 `null`。可空字段用指针，输出 `null`，响应字段不加 `omitempty`。
- `int64` 和时间用 `framework/web` 提供的统一类型：`int64` 按根规范的边界输出数字或字符串，时间输出毫秒时间戳并使用显式配置的时区。状态、类型这类字段沿用 Java 的整数取值。
- 每条路由登记 Java 的权限码，字符串与 Java `@PreAuthorize` 里的一致。免登录的接口显式标出。
- 权限判定放在参数之后：Spring MVC 先解析、校验参数，再进 `@PreAuthorize` 的方法拦截，所以参数错误先返回 400，参数合法才轮到 403。`RequirePermission` 只登记待判定的权限码；handler 绑定、校验完参数后调用 `web.Authorize`，`web.Scopes`、`web.TenantScope`、`web.DataScope` 内部会先调用它。请求结束时权限码仍未判定，按缺陷记 ERROR 日志。
- `web.BindQuery` 对应 Spring 绑定查询对象：首个绑定错误按参数名排序取（Spring 用 TreeMap），绑定错误先于 `@Valid` 的校验错误；`Page(true)` 表示接口参数带 `@Valid`，`Page(false)` 不校验分页范围（如角色分页）。不校验时 `web.Paginate` 按 MyBatis-Plus 分页插件与 `MyBatisUtils#buildPage`：`pageSize=-1` 查全部（`BaseMapperX#selectPage` 对 `PAGE_SIZE_NONE` 直接 `selectList`，`PageUtils#buildPageResult` 不切片；带 `@Valid` 的分页在此之前已被 `@Min(1)` 拒绝，是这条的例外）；显式传空值（`pageNo=`、`pageSize=`）按系统异常（拆箱 NPE）；其它负数的 `pageSize` 不统计、不加 LIMIT，返回全部行、总数 0；`pageSize=0` 列表为空。
- `Set<Long>` 的响应和 JSON 列（`post_ids`、`menu_ids`、`data_scope_dept_ids`）按 Java `HashSet<Long>` 的迭代顺序输出与写入（`db.HashSetOrder`、`web.LongSet`）。同一个桶放到第 9 个元素时 Java 提前扩容（容量小于 64）或把该桶树化（容量达到 64），这两个分支不模拟（第 13 节）。JSON 列读到空白文本时按 MyBatis-Plus `AbstractJsonTypeHandler` 得到 null，不是空集合。
- 存成文本列的切片类型（`db.LongSet`、`db.StringList`、`db.JSONList`）实现 `GormDataType()`。不实现时 nil 的 `Value` 推断不出列类型，gorm 把字段当关联解析失败，绕过配置的日志器向标准输出打印 `failed to parse field`，且每次查询重新解析 schema。新增同类类型照此处理。
- 接口文档在第一条纵切通过后接入，用 swaggo/swag 的注释生成。只对照路径、方法和参数位置。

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
  - 方言片段对照 yudao `DbTypeEnum`、`SqlDialectUtils`：`db.FindInSet`（MySQL `FIND_IN_SET(?, 列) <> 0`，PostgreSQL `POSITION(',' || CAST(? AS VARCHAR) || ',' IN ',' || 列 || ',') > 0`），分批物理删除 `db.DeleteBatchByLessThan`（PostgreSQL 按主键子查询加 `LIMIT`），启动时的结构检查按 `DATABASE()` 或 `current_schema()`。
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
- 管理接口写入前的查重：Java 用 `selectOne` 按非主键条件查一行（部门名、岗位名与编码、字典类型与值、角色名与编码、菜单名、用户名与手机邮箱、租户名、套餐名、参数配置 key 等），Go 取第一行（各包的 `first…` 辅助函数，`Limit(1)`）。库里已有多条命中时 Java 抛 `TooManyResultsException`（系统异常），Go 按第一行继续（第 13 节）。只有这些管理侧查重取第一行；登录按用户名取用户（`user.repo.selectByUsername`）、公开接口按名称取租户（`tenant.Service.GetTenantByName`）、按 key 读取参数配置值（`/infra/config/get-value-by-key`，`config.Service.GetConfigByKey`）照 Java 在多条命中时返回错误（系统异常）。
- 应用层查重只是先查后写，不等于唯一约束：并发写入、绕过接口直接写库都可能留下重复数据。仓库的两份 SQL 只有主键和普通索引，这些列没有唯一索引，Go 不另加，也不声称接口写入的数据一定不重复。

## 7. 事务与提交后的副作用

- 需要原子性的多步写入，由最外层 service 开启一个事务。内层 service 和 repo 使用传入的事务句柄，任何一步返回错误都整体回滚。Java 方法指定了隔离级别时沿用（`db.ReadCommitted`，例如停用、删除用户的 `READ_COMMITTED`）。事务里的所有查询（包括唯一性校验、字典标签）都用事务句柄，不另取连接池连接；`YUDAO_DATABASE_MAX_OPEN_CONNS=1` 的 E2E 会卡住违反这条的代码。
- 先等锁、再读期间别人已提交的行时：MySQL 默认的 REPEATABLE READ 沿用事务里第一次一致性读的快照，等锁之后的普通查询看不到这些行。这类事务用 `db.ReadCommitted`，或者对要读的行加锁读（`clause.Locking`）。
- 加锁顺序固定，避免死锁：令牌是用户行 → 刷新令牌行 → 访问令牌行（签发、刷新、吊销一致）；租户与套餐是租户行 → 套餐行 → 角色菜单。下面几处一致性是 Go 的增强（Java 默认隔离级别、不加锁，第 13 节）：分配角色菜单对租户行、套餐行加共享锁再按套餐菜单过滤，修改租户对租户行加排他锁，再按编号升序对原套餐、新套餐行加共享锁（原套餐只用于互斥，不校验状态，允许从禁用的套餐迁出），创建租户对套餐行加共享锁；修改套餐先对套餐行加排他锁，再调整各租户的角色菜单，二者串行，不会留下套餐之外的授权。
- 事务句柄用参数传递，不放进 `context`。
- 确认提交成功后，最外层 service 直接清理相关缓存，再派发成功的操作日志和本次写入产生的推送。回滚或提交结果不确定时不派发成功事件。
- 请求的 `context` 在提交之前被取消时，`database/sql` 会回滚用它开启的事务，按整体回滚处理；已经提交的不受影响。提交之后的清缓存和派发，使用不随请求取消的 `context`。Java 在客户端断开时的行为没有实测，不据此声称与 Java 一致。
- 权限撤销和令牌失效以数据库为准，查询失败时拒绝授权。普通缓存失效失败要记录，由 TTL 兜底。日志和在线推送尽力交付，进程崩溃时可能丢失。
- 首版不做提交后队列、`SAVEPOINT` 和 outbox。出现需要局部回滚或可靠投递的实际用例时再评估。

## 8. 认证、缓存与验证码

- 访问令牌和刷新令牌用 google/uuid 生成，去掉连字符，是 32 位小写十六进制。写入 `system_oauth2_access_token` 和 `system_oauth2_refresh_token`，访问令牌的 Redis 键是 `oauth2_access_token:{token}`。
- 令牌的租户语义照 Rust 评审收敛后的结果（`rust/AGENTS.md` 第 9 节）：按令牌值识别是全局的；刷新、登出只在令牌所属租户内进行；签发与撤销按同一顺序加行锁。
- 刷新在一个事务里：先锁用户行，再锁刷新令牌行；令牌已不在时返回「无效的刷新令牌」；过期按锁住后的当前行判断，过期时删除该组访问令牌和刷新令牌、提交、清 Redis，再返回 401「刷新令牌已过期」（先于用户状态判断，与 Java 一样过期就删）；没过期而用户停用或删除时返回「无效的刷新令牌」（第 13 节）。锁外的预读只用来定位租户和校验客户端，不据此判过期。
- 审计字段 `creator`、`updater` 照 `DefaultDBFieldHandler` 取本次请求的登录用户：登录请求通常匿名，不写这两列（取列默认值）；请求带着有效令牌时（包括登出、带令牌调登录或刷新）写该用户编号。登录日志、`system_users` 登录后的 `updater`，以及登录、刷新签发的访问令牌与刷新令牌行同理。
- 密码用 BCrypt，强度与 Java 一致。mock 登录只在开发配置里开启。
- Redis 客户端用 go-redis。
- 验证码支持 `blockPuzzle`、`clickWord`、`pictureWord` 三种模式，默认 `blockPuzzle`，一次部署配置一种。引擎和存储接口放 `framework/captcha`，HTTP 接口、配置和登录时的二次校验在 system。
- 一级挑战和二级票据都只能消费一次，用原子的取出并删除实现。键格式与 Java 一致。
- 服务端逻辑自实现：挑战生成、距离或坐标判定、过期与原子消费、登录票据。AJ-Captcha 官方的 Go 示例（module `github.com/TestsLing/aj-captcha-go`）和 Java 只用来对照接口、图片格式和前端行为，滑块和点选按它们对照，`pictureWord` 按 Java 的 `PictureWordCaptchaServiceImpl` 实现。第三方依赖只用于通用的图像合成和字体渲染，标准库能满足时优先用标准库。三种模式用同一个引擎接口，经 go-redis 存取。复用素材（底图、字体）时保留各自的许可。
- 验收按 Java 和 Vue3 的约定，覆盖获取、校验、登录时的二次校验，以及失败、过期和重复提交。

## 9. 调度、推送、文件与代码生成

这些能力不在第一条纵切里，按各自的阶段实现和验收。

- **调度**：`infra_job` 保存任务定义，不读写 `qrtz_*`。优先试用 go-quartz 计算触发时间并做本地调度，先用 Java 生成的 Cron 样本对照下一次触发时间（秒、年、`?`、`L`、`W`、`#`、星期编号、时区）、启停和重试，验收通过后才确定组件。执行日志、失败重试、同步和停机期间错过的触发跳过，由应用层实现。默认是本地模式：只运行一个调度实例，不需要额外的表；停机期间错过的触发不补跑，重启后从下一次有效触发开始。多实例部署走下面的集群模式。
  - 本地模式已实现（集群模式没有实现，`sql/` 不变）。go-quartz 对照未通过（第 12 节），Cron 改为移植 Quartz 2.5.2 `CronExpression`（Apache-2.0；同目录 `LICENSE` 为许可全文，`NOTICE` 写明 Terracotta、IBM 两项原版权、原作者、改写声明与分发要求，两个改写文件的文件头带原版权、许可与改写声明；Quartz 2.5.2 的 jar 与 sources jar 不含 NOTICE）：`cron.go`、`cron_next.go` 逐行对应解析与 `getTimeAfter`（含名称后多余字符被忽略、99/98 标记、`Integer.parseInt` 认 Unicode 数字、`toUpperCase(Locale.US)` 的特殊大小写、`MAX_YEAR` 为当年加 100），`calendar.go` 模拟宽松 `GregorianCalendar` 与 ZoneInfo 的墙上时间换算（夏令时缺口取跳变之后、重叠取第二次），`javachars_gen.go` 由 JDK 17.0.17 生成。年份字段的取值不受 Quartz 校验，展开有界：大于 2999 的取值统一记为哨兵 3000（`getTimeAfter` 遇到即返回 null，取哪个值结果相同，也避开年份过大时的毫秒溢出），不大于 0 的跳过；整个表达式各字段、各段的展开按 Java 循环的迭代次数合计（年份按迭代次数、其它字段每个取值计 1，`L`、`W`、`#` 等不经集合展开的日历取值同样计 1），超过 2^20 时按表达式不正确拒绝；分词之前先限长度 64 KiB（字节），超过的同样按不正确拒绝（第 13 节）。`TestCronMatchesQuartz` 读 `testdata/quartz_probe.tsv.gz`（Quartz 2.5.2 实跑 9740 条：go-quartz 对照的 4000 条、夏令时 1500 条、字符级随机 4000 条、毫秒起点 240 条），原 4000 条必须全部执行，本机时区库与 JDK 不同的 Africa/Casablanca 样本（只在夏令时扩展组）跳过（上限 200 条，当前 135 条），其余全部一致。年份边界分两组：Java oracle 组 `TestCronYearBoundMatchesQuartz` 读 `testdata/year_bound_probe.tsv`（35 个年份与溢出边界表达式 × 3 个起点 × 2 个时区，每条独立 JVM 实跑的 210 条），逐条一致；Go 纯逻辑组 `TestCronYearExpansionIsBounded` 没有 Java 结果可比：Java 在 256 MB 堆下耗尽内存的 5 个表达式（如 `1970-2147483647`、`3001-2147483646`、`0-2147483647/2`）与一个回绕表达式在 Go 报表达式不正确，超过 2999 的单值与范围只留哨兵。两组每项都有 1–2 秒上限、整组 10–20 秒上限（纯逻辑组里合计预算的 4 项要走满约 2^20 次，每项 10 秒、合计 60 秒，`-race` 下同样适用；`TestCronBudgetCoversCalendarBranches` 逐类核对日历取值的计数，`TestCronLengthIsBounded` 核对长度上限），超时立即失败；跑这两组时 `go test` 同样带 `-timeout`。生成器在 `output/family-six-system-infra.PUzvG2/go/cron-probe/` 与 `…/go/year-bound/`。
  - 调度器 `framework/job.Scheduler`：每个调度中的任务一个计时 goroutine，按 Cron 与服务时区（`YUDAO_TIME_ZONE`）算下一次触发；处理器在独立 goroutine 执行，同一处理器（Java 的 JobKey 即处理器名）同一时刻只执行一次：到点时仍在执行（含重试）则跳过本次，手动触发排队。`Schedule` 先算第一次触发：表达式不能解析、没有下一次触发或计算出错时只停止旧的调度、不登记、返回 false（启动与「同步」的计数只算返回 true 的）。到点后先在锁内确认计时所属的 entry 仍是该任务当前的调度（替换、暂停、删除、停止后不执行）；之后没有下一次触发（自然耗尽）或计算出错时移出调度，不动已替换它的新 entry。删除任务（`Remove`）取消它排队中、尚未开始的手动触发，暂停（`Unschedule`）不取消。每次尝试先写 RUNNING 日志、写失败则不执行处理器；失败按 `retry_count` 与 `retry_interval`（毫秒）重试，`execute_index` 从 1 递增；处理器 panic 记为失败；返回 nil 时不写结果。执行日志的创建与记结果各自限时 10 秒、不用处理器的 ctx，处理器被取消后结果照常写入。停止服务时不再触发、不再开始新的尝试（含已到点、尚未写日志的第一次），重试等待与排队的手动触发立即结束；等计时 goroutine 与执行中的处理器至多 10 秒，到期取消处理器的 ctx（写日志期间到期的不再开始处理器、记失败结果），再至多等 3 秒让响应取消的处理器写完日志。等待计时、等待处理器与写执行日志共用这一个总期限（至多 13 秒）：返回前取消执行日志的 ctx，随后关库，不响应取消的处理器之后不再写库，日志停在 RUNNING。
  - 停止服务的顺序（`app.Run`）：收到 SIGTERM 或 Ctrl-C 后先 `Scheduler.Standby`（`Stop` 的第一步，不等待：不再触发、不再开始新的尝试、不再登记调度，正在执行的处理器继续），再 `http.Server.Shutdown` 排空进行中的请求（10 秒），然后 WebSocket、后台短信与邮件，最后由延迟的 `StopJobs` 等处理器结束、关库。对照 Spring 按 SmartLifecycle 阶段从高到低停止：`SchedulerFactoryBean`（phase `Integer.MAX_VALUE`，`stop()` 调用 Quartz `standby()`，spring-context-support 6.2.19 字节码核对）先于 `WebServerGracefulShutdownLifecycle`（Spring Boot 3.5.16 的 `SMART_LIFECYCLE_PHASE` 为 2147482623，即 MAX_VALUE - 1024），之后才销毁 Bean（Quartz `shutdown(true)`）。排空期间完成的请求照常写库；改为开启的任务不再调度（Quartz standby 时同样不触发）。普通 SIGTERM 实跑在 `e2e/go/test_app_shutdown.py`（第 11 节）。
  - 创建、修改的第一次触发：写库之前按表达式算出第一次触发（同时用于「不再触发」的校验），写库成功后按它调度（`Scheduler.ScheduleFirst`），不再从写库完成的时刻重算。写库期间这一时刻已过时立即触发一次，之后从当前时刻起算；一次性表达式（指定到秒与年份）的唯一触发因此不会因写库阻塞而丢失。对照 Java：事务里插入或更新之后、提交之前 Quartz 计算并存进触发器的下一次触发时间，提交后到点；已过时按 Cron 触发器默认的 misfire 策略（`MISFIRE_INSTRUCTION_SMART_POLICY`，即 `FIRE_ONCE_NOW`）立即触发一次。写库出错、是否提交不确定而重读到的行同样按这个时刻调度（表达式与计算时相同、仍为开启时）。切换点的差异见第 13 节。
  - 处理器：infra 的 `jobLogCleanJob`、`accessLogCleanJob`、`errorLogCleanJob`（保留 14 天，每批 100 条），system 的 `tokenCleanJob`（刷新令牌、访问令牌过期 14 天后物理删除）与 `demoJob`（每个未删除的租户一项「用户数量：N」，键顺序按 `ConcurrentHashMap` 依次放入后的遍历顺序，`system/job/chm.go` 模拟 JDK 17 的放入、树化、扩容与搬迁，`TestConcurrentHashMapOrder` 对照 600 组实跑）。其它模块的处理器（ai2、cms、pay 等）没有登记。
  - 清理的截止值（执行日志、访问日志、错误日志的 `create_time`，刷新令牌、访问令牌的 `expires_time`，五张表共用 `db.CleanBefore`）：`db.CleanCutoff` 照 Java `LocalDateTime.now().minusDays(14)`，取服务时区的墙上日期时间按日历减天数、保留墙上时刻，不再经过时区规则（夏令时跳过的时刻照样保留，如 Europe/Berlin 2026-03-30 02:30 减 1 天为 2026-03-29 02:30，`time.AddDate` 会规范化为 03:30；重复的时刻也不选偏移），以墙上值文本（微秒，多余的位截去）交给 MySQL，与列的墙上值比较，各批相同。`TestCleanCutoffMatchesJava` 对照 JDK 17.0.17 实跑的 9 条（`output/family-six-system-infra.PUzvG2/go/r7/cutoff-probe/`，含柏林、纽约的跳过与重复时刻、跨月与闰日）；五张表的实际删除在 E2E（默认时区，截止前 30 秒删除、截止后 2 分钟保留）。
  - 启动时读 `infra_job`，只调度处理器已登记的开启任务；「同步」按库重建调度（处理器未登记的开启任务也调度、到点写失败日志，暂停的停止调度，库里已没有的按删除处理，含只有排队中手动触发、不在调度中的任务：排队随之取消）。任务的改动与调度对齐由 `infra/job.Service` 的一把进程内锁串行（本地模式只有一个调度实例；这把锁不是持久认领，不约束其它进程与直接写库）：创建与修改的处理器名查重、写库、替换调度在锁内，同一处理器名的并发创建或改名只有一个成功；「执行一次」在锁内确认存在后排队，删除之后不会再排队。等锁、校验与查询用请求的 ctx（请求在开始写库之前取消时不再等锁、不做改动，取得锁与取消同时就绪时同样按取消处理），从写库开始改用 `context.WithoutCancel` 加 60 秒时限（长于 MySQL `innodb_lock_wait_timeout` 默认的 50 秒；同操作日志、短信与邮件的写法），写库成功后按写入的值替换调度、不再读库，客户端断开不会留下已提交而未同步到调度的状态。写库返回 MySQL 自己的错误（如主键冲突，单条语句在自动提交下没有写入）时保持当前调度；其它错误（连接中断、超时，是否已提交不确定）时另以 10 秒时限重读本次请求涉及的任务、按库对齐调度：修改、删除按编号，创建只认与本次写入的各列一致的行（含创建者、前后 1 秒的创建时间，显式编号时再比较编号）；重读也失败时保留当前调度并记日志，由「同步」对齐。
- **两种模式共用的执行约束**（其它语言的规范引用本条）：
  - 处理器可能阻塞，调度时钟、认领和续租不能被处理器卡住。Go 在独立的 goroutine 里运行处理器；做不到同进程并行的运行时，按各自规范把处理器放到独立的执行进程。
  - 手动触发（「执行一次」）的 HTTP 接口与 Java 一样提交后立即返回，不等待执行结果。后台执行一次：本地模式下与同一处理器的其它执行串行，集群模式下先取得该任务的租约再执行。手动触发不推进 Cron 水位，失败不重试（家族已确认的做法）。
  - Java 侧的依据：固定 Java 的 `SchedulerManager` 只在 Cron 触发器上放重试参数，手动触发器不带，`JobHandlerInvoker` 读不到时按 0 次处理。Quartz 2.5.2 执行时把 JobDetail 和本次触发器的数据复制进一个新的合并 map，`@PersistJobDataAfterExecution` 只持久化 JobDetail 自身的数据（RAMJobStore 和 JDBC JobStore 都是），不写合并 map，所以 Cron 的重试参数不会留给之后的手动触发。
  - 证据边界：上面的 Quartz 源码已核对；独立的 Quartz 2.5.2 RAMJobStore 样板实跑过一次，Cron 的重试参数设为 3，先执行 Cron 再手动触发同一任务，手动读到 0，JobDetail 里没有留下重试参数。完整的 Java 应用和 JDBC JobStore 没有实跑。手动失败不重试按此视为与 Java 一致；以后实测不同时，记入各语言「与 Java 的差异」一节，家族做法不变。
- **集群模式**（家族数据库认领协议，其它语言的规范引用本条）：显式开启，实现时机跟随实际的多实例部署需求，开工前确认。开关名、宽限与租约时长实现时定。
  - 存储：额外表 `family_job_lease` 每个任务一行，保存已处理水位（最后处理的计划时刻）、租约截止、持有者和单调递增的持有序号。建表脚本随第一个集群实现放进 `sql/family/mysql/`、`sql/family/postgresql/`，由部署方显式安装；从 Java 复制的初始化脚本保持原样，应用仍不建表。只有集群模式在启动时只读检查这张表。`infra_job_log` 照常记录每次实际执行尝试。
  - 认领：短事务，先 `SELECT … FOR UPDATE` 锁 `infra_job` 行，再锁 `family_job_lease` 行，租约行的初始化也在任务行锁下进行。锁内检查任务状态、调度配置仍有效，再判断候选计划时刻 T（UTC）：
    - T 小于或等于已处理水位：拒绝，什么也不改。
    - T 已超出宽限（现在减 T 大于宽限）：只把水位推进到 T，不执行。宽限之内迟到的候选照常认领。不回放更早的历史触发。
    - 上一次认领的处理器仍在运行（租约未过期）：只把水位推进到 T，不执行。
    - 其它情况：把水位推进到 T，写入新的持有者、租约截止和加一后的持有序号。
    - 认领成功后提交并归还连接，再运行处理器。MySQL 命名锁和 PostgreSQL advisory lock 只在持锁期间互斥，迟到的实例仍能拿到，不能代替持久认领。
  - 运行：按持有序号续租和释放。续租失效后协作取消并停止重试；重试沿用同一租约，按尝试次数写日志。租约过期后由后续周期接手；停机或崩溃期间错过、已超出宽限的触发跳过，不补跑。
  - 保证范围：所有实例连同一个可写主库、主库切换保留已提交的认领时，同一计划时刻至多认领一次；同一租约内的重试可以让处理器对同一计划时刻执行多次。暂停、失联或续租超时后仍在运行的处理器可能和下一周期重叠，有外部副作用的处理器按 `(job_id, scheduled_at_utc)` 做幂等。同一个库同一时间只启用一套调度应用，Java Quartz 与本仓库的调度不混跑。
  - 验收：用 Java 生成的 Cron 样本，在独立的 MySQL 和 PostgreSQL 上各测双实例同时与迟到认领、慢任务、被杀与租约过期、暂停改期、重试、手动触发、错过宽限、夏令时和单连接池；主库切换单独验收。
  - 已有证据的边界：只做过数据库机制验证（MySQL 8.4.13、PostgreSQL 17.12，本地检查点记录，不在仓库内）。它证明了两点：先到的会话释放 MySQL 命名锁或 PostgreSQL 事务级 advisory lock 后，迟到的独立会话仍能取得同一把锁；以「任务 + 计划时刻」为唯一键的持久记录让迟到的第二次插入影响 0 行。上面的租约表、水位判断、续租、接管和应用级双实例都没有实跑。
- **推送**：按 Java 分成 `framework/websocket` 与 `framework/sse` 两个包（各自的会话、发送器），infra 对 system 的发送入口是 `internal/infra/api` 的 `WebSocketSenderAPI`、`SseSenderAPI`（Java `api/websocket`、`api/sse`）。公告推送按 Java 的 `transport` 参数选择，两套连接分别验收。首版只有进程内发送（`sender-type=local`），`go.mod` 不放 MQ 的 SDK。
  - WebSocket（`framework/websocket`）：`/infra/ws` 登记在根路由上、接受所有方法（Spring 的处理器按路径匹配，Spring Security 对这个路径整体放行），不经过租户守卫与 API 日志。令牌照常由 `Authenticate` 从请求头或 `token` 参数取得，不比对用户类型，刷新令牌同样可用；取不到登录用户时不升级，响应 200、无响应体（`LoginUserHandshakeInterceptor` 返回 false）。之后按 Spring 6.2.19 `AbstractHandshakeHandler#doHandshake` 的顺序校验：非 GET 405 并带 `Allow: GET,CONNECT`，`Upgrade` 整值不是 `WebSocket`（不区分大小写）400「Can "Upgrade" only to "WebSocket".」，`Connection` 按逗号拆分后没有 `Upgrade` 或 `upgrade` 400「"Connection" must be "upgrade".」，缺 `Sec-WebSocket-Key` 400，版本不是 13 时 426 并带 `Sec-WebSocket-Version: 13`；这些响应不带 Content-Type。任何来源都可以连接，客户端请求时协商 permessage-deflate。
  - 会话记下登录用户（类型、编号、租户）与合法的 `clientId`（`^[A-Za-z0-9_-]{1,64}$`，不合法按没有）；同一用户、同一 `clientId`、同一租户的旧会话先移除，再以 4001 `REPLACED` 关闭。同一会话的写入串行，单次写入超过 5 秒或失败时断开。
  - 消息：空消息跳过；文本恰为 `ping` 回 `pong`；其余按 `{type, content}`（Jackson 规则，`web.DecodeJSON`）解析后交给同类型的监听（`websocket.Listener`），解析失败、类型为空、没有监听、监听 panic 都只记日志，连接保持。二进制消息以 1003「Binary messages not supported」关闭；文本解码后超过 8192 个 UTF-16 码元以 1009、无效 UTF-8 以 1007 关闭，原因文案取 Tomcat 10.1.55。演示监听 `demo-message-send`（`internal/infra/websocket`）：`toUserId`（Jackson 规则，空串为 null）有值时单发给该管理员，否则群发给全部管理员，都限定在发送者的租户内。
  - 发送（`websocket.Sender`）：信封 `{"type","content"}`，content 是业务对象序列化后的 JSON 文本（`web.Marshal`），信封再序列化一次；按用户、按用户类型、按会话三种目标，传入的租户非 nil 时只发给这个租户的会话（会话目标同样校验租户），nil 时不过滤。停止服务时对全部会话发 1001 并等读循环退出。
  - SSE（`framework/sse`）：`YUDAO_SSE_ENABLE` 默认 false（`yudao.sse.enable`），关闭时不登记 `/infra/sse/*`（已登录 404、匿名 401），`get-config` 的 `sseEnabled` 为 false、路径与间隔为 null，`send-demo` 先校验请求体、再判 `infra:sse:send`，之后 501「SSE 未开启，请配置 yudao.sse.enable=true」，发送入口什么也不做。打开后 `YUDAO_SSE_HEARTBEAT_INTERVAL`（默认 25s）、`YUDAO_SSE_EMITTER_TIMEOUT`（30m）、`YUDAO_SSE_RETRY_INTERVAL`（5s）、`YUDAO_SSE_SEND_TIMEOUT`（3s）写成 Go 时长或毫秒整数，至少 1ms；`YUDAO_SSE_MAX_SEND_FAILURES`（3）至少 1。路径固定 `/infra/sse`，发送者只有 local。
    - `GET /infra/sse/connect`、`POST /infra/sse/close` 登记在根路由上，要求登录（`web.NonAPIGuard`：未登录 401 的统一结果，不过租户守卫，没有 API 日志，切换租户照常），其它方法已登录时 405。`clientId`（`@RequestParam String`，多个值逗号连接）非空且不符合 `^[A-Za-z0-9_-]{1,64}$` 时 400、空响应体；停机中 503、空响应体。成功时响应头 `Content-Type: text/event-stream;charset=UTF-8`、`Cache-Control: no-cache, no-transform`、`X-Accel-Buffering: no`，HTTP/1.x 加 `Connection: keep-alive`，分块传输。
    - 帧照 Spring 6.2.19 `SseEventBuilderImpl`：首帧 `retry:{重连毫秒}`、`event:connected`、`data:{connectionId,heartbeatInterval,retryInterval,serverTime}`；业务消息 `event:{类型去掉 CR/LF，hutool 空白时为 message}`、`id:{事件编号}`、`data:{type,content,eventId,timestamp}`（content 是业务对象序列化后的 JSON 文本）；关闭 `event:close`、`data:{reason,reconnect,message}`；心跳为注释 `:ping {毫秒}`；每个事件以空行结束。data 是单行 JSON，不需要按行拆分。连接编号 `sse:` 加 32 位十六进制，事件编号 32 位十六进制（随机 UUID 去连字符）。
    - 连接按「租户:用户类型:用户编号」索引，同一用户、同一非空 `clientId` 的新连接顶替旧连接（旧连接先移出索引，再收 `close` REPLACED 后结束）。`/close` 的 `connectionId` 必填（缺参 400），不在本节点返回 false，租户、用户类型、用户编号任一与登录用户不同 403，否则发 `close` CLIENT_CLOSE 后返回 true。同一连接的写出由发送锁串行化：等锁超过发送超时跳过本条并记一次失败，连续达到上限时移除；写出失败、连接超时（30 分钟）直接结束、不发 `close`。心跳按固定间隔（上一轮结束后再计时）检查全部连接：登录令牌的过期时间已过发 `close` TOKEN_INVALID，超过 3 个周期没有成功写出按僵尸连接移除，否则发心跳，写出失败移除。停止服务时由 `http.Server#RegisterOnShutdown` 先拒绝新连接、向全部连接发 `close` SHUTDOWN（reconnect 为 true）并结束响应，`Shutdown` 才不会一直等这些长连接（Java 的 `SseHeartbeatScheduler` 生命周期先于 Web 服务优雅停机）。
    - 发送（`sse.Sender`）：指定连接时连接不属于消息租户不投递；用户类型加用户编号时发给该用户（租户为 nil 时不按租户过滤）；只有用户类型时发给该类型的全部用户。`send-demo`（`{toUserId?, text}`，text `@NotEmpty`、不超过 500 个 UTF-16 码元）发 `demo-sse-test`，内容 `{fromUserId,text,single}`，没有 toUserId 时发给请求租户的全部管理员，返回事件编号。
  - 公告推送（`/system/notice/push`）：先按 `id` 查当前租户的公告，不存在按系统异常（hutool `Assert.notNull`），再看 `transport`（`@RequestParam defaultValue` 规则，`web.Params.DefaultString`：缺参或空串为 `WEBSOCKET`，多个值逗号连接，区分大小写），其它值 400「推送方式必须是 WEBSOCKET 或 SSE」；内容是 NoticeDO 经 Jackson 的属性顺序（`BaseDO` 的 createTime、updateTime、creator、updater、deleted 在前，`output/go/notice-json-probe` 实跑），发给请求租户的全部管理员。Java 不开事务，查到即同步发送，Go 相同。
- **文件**：`FileClient` 接口，`storage` 取值照 Java（DB 1、LOCAL 10、FTP 11、SFTP 12、S3 20），五种存储各自验收，不能用一种的验收代替另一种。
  - 现状（`internal/infra/file`）：DB（`infra_file_content`，读取取同配置同路径 `id` 最大的一行，Java `DBFileClient#getContent` 同样按 `id` 排序后取最后一行）与 LOCAL（`basePath` 下的普通文件，经 `os.Root` 限定在 `basePath` 之内；上传先写同目录的临时文件再改名替换；读取按打开后的句柄判断普通文件，目录、命名管道等按不存在）。FTP、SFTP、S3 的客户端库见第 12 节，每次请求按配置新建客户端，FTP、SFTP 每次操作新建一条连接（第 13 节）；连接 3 秒、每次读写 10 秒，照 Java 的 `CONNECTION_TIMEOUT`、`SO_TIMEOUT`。`storage` 不在枚举里时按系统异常（`errUnknownStorage`）。
  - FTP（`ftp.go`）：文件在 `basePath/path`。`mode` 照 hutool `FtpMode.valueOf` 只认 `Active`、`Passive`，其它值按系统异常；只实现被动模式，`Active` 按系统异常（第 13 节）。上传按 hutool `Ftp#mkDirs` 的切分逐级进入目录、进不去就创建，同名覆盖，返回 `formatFileUrl` 的地址；下载时目录或文件不存在（应答 550）返回 404，其它失败按系统异常；删除时目录进不去按系统异常，DELE 被服务器拒绝（含文件不存在）照 hutool `deleteFile` 不报错。
  - SFTP（`sftp.go`）：文件在 `basePath/path`，密码认证（另答键盘交互的提问），不校验主机密钥（与 Java 相同，第 13 节）。上传先建父目录，再截断覆盖写；下载与删除时文件不存在或是目录按系统异常（JSch 的 `get`、`rm` 抛异常，Java 不返回 null）。pkg/sftp 没有逐次读写时限，每次远程操作超过 10 秒由定时器关闭连接。
  - S3（`s3.go`）：访问域名、endpoint、预签名 endpoint 与区域照 `S3FileClient#doInit`（`buildDomain`、`buildEndpoint`、`buildPresignerEndpoint`、`resolveRegion`，`resolveRegion` 起点越过终点时照 Java 的 `StringIndexOutOfBoundsException` 按系统异常），`presignDomain` 由本地签名一次得到；`enablePathStyleAccess` 为 true 时路径风格，否则虚拟主机风格；`enablePublicAccess` 为 null 按公开。endpoint 只能是不带路径、查询串、用户信息的 http 或 https 地址（minio-go 的限制），否则按系统异常。上传先落本机临时文件再按长度单次 PUT，返回 `presignGetUrl`：公开为 `domain/按段编码的对象名`，私有为 24 小时 GET 预签名，对象名是 SVG、HTML、XML 等可携带脚本的类型时带 `response-content-disposition=attachment`；读取不存在的对象按系统异常（SDK 抛 `NoSuchKeyException`），删除不存在的对象照常成功。`/presigned-url` 返回主配置的 24 小时 PUT 预签名地址、访问地址、配置编号与路径；DB、LOCAL、FTP、SFTP 照 Java 抛「不支持的操作」，按系统异常。
  - 验收：地址推导、区域、预签名与公开地址、FTP 目录切分与模式在单元测试（`s3_test.go`、`remote_test.go`，SFTP 另用进程内的 SSH 服务端）；真服务的读写在 `e2e/go/test_infra_file_storage.py`（`run.sh --file-storage`，第 11 节）与 `remote_integration_test.go`（读同一组 `E2E_FILE_*`，未设置时跳过，默认 `go test` 不跑）。云厂商（阿里云、腾讯云、七牛云、华为云、AWS）的对象存储只核对了地址推导，没有连过。
  - 配置 JSON（`infra_file_config.config`）照 Java `JsonUtils`：先写完整类名 `@class`，再按 Java 字段声明顺序写全部字段（null 也写）。读取先按完整类名、再按最后一个 `.` 之后的简单类名匹配，都不匹配时按系统异常（Java 反序列化失败）。请求里的 `config` 按 hutool `JSONUtil.toBean` 的转换规则（字符串、整数、布尔各自的宽松转换，用例来自 hutool 实跑）转换后，按 Java 的约束校验。字符串字段收到 JSON 数字时照 Java 的两次转换：整数照写（`-0` 写成 `0`），小数先按 `Double#toString` 再按 `BigDecimal#toString` 写（如 `1e-7` 写成 `1.0E-7`、`1e21` 写成 `1.0E+21`），溢出的写成 `Infinity`、`-Infinity`（`TestConfigNumberToStringMatchesJava`，39 条，JDK 17.0.17、hutool 5.8.48、Jackson 2.21.4 实跑，见 `output/go/config-number-probe/`）。
  - 主配置按 `selectOne`：没有或多于一行时按系统异常。Java 的客户端缓存（`LoadingCache`）与工厂复用不实现，每次查库建客户端，改配置立即生效。
  - 类型识别在 `file/filetype`：标准库移植 tika-core 3.3.1 的 `MimeTypes` 检测路径并内嵌同一份 `tika-mimetypes.xml`（Apache-2.0，见 `NOTICE`），用例表与差分模糊测试来自 Java 探针（`output/go/tika-probe`）。上传白名单、图片与 `.bin` 的扩展名一致性、补扩展名、按 SHA-256 命名空文件名、路径与文件名校验、`removeUrlQuery`、下载的 `writeAttachment` 响应头，与 Java 探针（`output/go/file-probe`）的 452 条工具函数用例和 22243 条「语料 × 文件名」上传与下载用例逐条一致（`testdata/java_probe.jsonl`、`upload_probe.tsv.gz`）。
  - 下载 `/admin-api/infra/file/{configId}/get/**` 免登录、忽略租户：路径取原始请求 URI 里第一个 `/get/` 之后的部分（去掉查询串），按 `HttpUtils#decodeUrlPath` 解码（`+` 保持字面）；文件不存在返回 HTTP 404、空响应体；流式输出，不设 `Content-Length`，不支持 Range。测试上传的图片 `assets/erweima.jpg` 取自 Java 资源（MIT，`LICENSE-erweima.txt`）。
  - `/app-api/infra/file/*` 需要会员令牌，首版没有会员登录，不登记：匿名 401、管理员令牌 403，与 Java 的响应相同。
- **操作日志与 API 日志**：操作日志用普通函数生成，由最外层 service 在提交成功后入队。应用日志里只记路径，不带查询串。
- **API 访问日志与错误日志**（`framework/apilog` 不依赖 Gin，`web.APILog` 组装记录，`internal/infra/logger` 实现写入与管理端）：
  - 中间件顺序 `Recovery → CORS → APILog → Recovery → Authenticate`：APILog 对应 Java 的 CacheRequestBodyFilter 与 ApiAccessLogFilter（Spring Security 外层），里面那层 Recovery 让处理器 panic 先按系统异常响应。CORS 预检在 APILog 之前结束，不记录。
  - JSON 请求（Content-Type 以 `application/json` 开头，不区分大小写）先把请求体读进内存再放回（上限同 `BindJSON`），之后的读取看到同样的字节与读取错误；超出上限时不缓存，日志里 body 为 null。
  - 只记 `/admin-api`、`/app-api`。进入时取参数表（查询串与表单、multipart 文本字段，多值逗号连接，遍历顺序按 Java HashMap）和请求体，结束后写访问日志。`request_params` 是 `{"query":"<JSON 字符串>","body":"<JSON 字符串>"}`，没有参数时为 null；错误日志的 query 是 JSON 对象、没有参数时为 `{}`。默认 16 个敏感键（`apilog.DefaultSanitizeKeys`）与 `@ApiAccessLog(sanitizeKeys)` 在 query 只删顶层、在 body 递归删除。body 按 Jackson 2.21.4 的规则解析再紧凑输出（`apilog.SanitizeJSON`，用例来自 Jackson 实跑）。
  - 结果码：经统一响应写出的（`web.Success`、`web.Fail`：处理器、拦截器、checkMultipart、404、405）记真实的 code 与 msg；过滤器阶段直接写出的（`web.failFilter`：令牌校验、401、TenantSecurityWebFilter 的 403/400/租户无效）记 0 与空串；下载等不经 CommonResult 的响应记 0。
  - 处理器信息：`Guard` 在 multipart 检查之后、切换租户之前（ApiAccessLogInterceptor 先于 TenantVisitContextInterceptor）登记路由，`operate_module`、`operate_name`、`@ApiAccessLog` 取自 `apilog/routes_gen.go`（由 `gen_routes.go` 从 Java 的 system、infra 控制器生成，`internal/app` 的测试要求每条已登记路由都在表里）；过滤器阶段失败、404、405、multipart 失败没有处理器信息，三列为 NULL 与默认 0。`enable=false` 不记访问日志，`requestEnable=false` 不记 `request_params`（错误日志照记）。
  - 用户：令牌认证成功才有用户编号，匿名为 0，用户类型按路径前缀。租户：取请求的租户编号（`tenant-id`，登录未带时为用户的租户），与路由是否忽略租户无关，都没有时为 0（Java TenantSecurityWebFilter 只在忽略租户的 URL 且没有租户编号时置 ignore，@TenantIgnore 切面在处理器返回后恢复；业务查询照常按路由忽略租户）；访问日志在切换租户换回之后写，记用户自己的租户；错误日志在异常处理时写，记访问的租户。访问日志不写 creator，错误日志写当时的登录用户。
  - 错误日志只在系统异常时写（`web.Fail`、`web.failFilter` 收到非业务错误，以及 panic），业务异常与参数错误不写。`request_params` 截到 8000、`result_msg` 截到 512（UTF-16 码元，`apilog.MaxLength`，Java 在服务层截断），Go 在入队前完成（`Dispatcher.SubmitAccess`、`SubmitError`），排队的记录不持有完整请求体；其它列不截断，超出列宽时按 MySQL strict 的规则写入（超出部分只有空格与 `\t\n\v\f\r` 时截掉并告警、照常写入，有其它字符时写库失败、这条丢失），与 Java 一致；入队前换成落库结果相同的有界副本（`apilog.boundChars`、`boundBytes`：只有空白时留到列宽，否则列宽再加第一个非空白字符），所有字符串列都复制一份，不与请求头、请求行的原文共用底层内存，排队记录的大小有上限而落库结果不变（独立 MySQL 8.4.13 的对照在 `apilog.TestBoundMatchesMySQL`，设置 `YUDAO_TEST_MYSQL_URL` 才运行；样本含多字节字符写满列宽后只有空白、U+0085/U+00A0/U+1680/U+3000/U+FEFF 不算空白、无效 UTF-8 原值与副本同样被拒；`boundBytes` 只在边界落在合法多字节字符中间时退到字符起点，边界上的独立续字节或不完整序列留在超出部分）。
  - 写入在请求之外：`apilog.Dispatcher` 8 个协程、队列 10000，满了丢弃并记警告；停止服务时等队列写完（最多 10 秒）再关库。写入失败只记 ERROR 日志。
  - 管理端：`/infra/api-access-log/get`、`/page`，`/infra/api-error-log/get`、`/page`、`/update-status`（只有未处理的能改，状态值不校验）。两张表按租户读写。清理任务随调度阶段实现。
- **代码生成**：用标准库 `text/template`，模板经 `embed.FS` 内嵌，开启 `missingkey=error`，Vue 模板使用独立的分隔符。先迁一套现有 CRUD，验证生成的 Go 能编译、SQL 输出正确、Vue 通过类型检查。
  - 已实现（`internal/infra/codegen` 的 `engine.go`、`engine_go.go`、`templates/`）：Vue、TS、SQL 模板用 `<% %>`，Go 模板用 `{{ }}`；只含控制动作的行（if、else、end、range、赋值、注释等）去掉行首空白与换行，模拟 Velocity 的指令行。SQL 与 Vue3 Element Plus 的 `index.vue`、`{类名}Form.vue`、`api/.../index.ts` 移植 Java 9be291b8 的 `codegen/sql/sql.vm`、`codegen/vue3/**`，连同 `prettyCode`；Go 代码按 Gofmt 格式化。
  - 生成的 Go 文件：`go/internal/{模块}/{业务}/model.go`、`service.go`、`handler.go`、`errorcode.go`，对应 Java 后端的 DO、Mapper、Service、Controller 与 VO，用本仓库的 `framework/db`、`web`、`exception`，按租户读写，删除写删除人。文件顺序：Go 文件、`sql/sql.sql`、`index.vue`、表单、API。错误码编号留 TODO 由使用者补。
  - 下载按预览的同一组文件打 ZIP（DEFLATE，不含目录项），文件名 `codegen.zip`。
- **短信**（`internal/system/sms`）：
  - 管理端照 Java 的 `SmsChannelController`、`SmsTemplateController`、`SmsLogController`；渠道与模板的精简列表另有 `simple-list` 别名。模板保存前依次校验渠道存在且开启、编码唯一、渠道侧模板（经客户端查询，异常按 1_002_012_002 带根因文案，审核中、未通过各自报错），参数名按 `notify` 的 `\{(.*?)}` 解析。删除渠道前校验没有模板，批量删除不校验存在。
  - 发送照 `SmsSendServiceImpl`：模板 → 渠道 → 手机号 → 参数（按模板参数名的顺序取值，null 为缺失）；模板与渠道都开启时写 INIT 日志并在后台 goroutine 发送（Java 经 MQ 事件 `@Async`），否则写 IGNORE 日志不发送。日志的渠道编码取实际发送的渠道；认证验证码的日志正文与参数把验证码换成 `******`，渠道收到原值，管理端读出认证场景模板（`SmsSceneEnum` 的模板编码）的旧日志时同样遮蔽。后台建不出客户端时只记日志、日志停在 INIT（Java 的异常在 try 之外）；发送或写结果失败按 FAILURE 写回；后台 goroutine 的 panic 只记类型与栈，日志停在 INIT。发送用 `context.WithoutCancel` 加 2 分钟上限，停止服务时在关库前等发送结束，与 HTTP 停止共用 10 秒上限。
  - 回调 `/system/sms/callback/{aliyun,tencent,huawei,qiniu}` 免登录、忽略租户；华为云、七牛云照 `@RequestBody String` 空请求体 400，阿里云、腾讯云读 `HttpServletRequest` 再解析，空请求体为系统异常。表单 POST（华为云的实际格式）的参数先被 API 日志读走：`@RequestBody` 照 Spring 6.2.19 `ServletServerHttpRequest` 按参数表（查询串在前）重新拼成 `名=值&…`（`web.FormPostBody`，`URLEncoder` 编码），阿里云、腾讯云读到空串。结果有日志编号时按编号更新，否则按流水号 `selectOne`（多行为系统异常），找不到不报错；查找与更新都限定日志的渠道编码为回调的渠道（Java 不校验）。不验签（同 Java 的已配置协议，第 13 节）。华为云表单只按 `&`（与小写 `&amp;`）分隔，`;`、`%26`、`&AMP;` 都不分隔，百分号解出的字节按 `new String(bytes, UTF_8)` 解码，对照 `output/go/sms-probe/HuaweiProbe.java` 的 `DECODEN` 实跑行。
  - 客户端（`client.go`）：阿里云 ACS3-HMAC-SHA256、腾讯云 TC3-HMAC-SHA256、华为云 SDK-HMAC-SHA256、七牛云 Qiniu 签名、钉钉调试渠道，地址、头、请求体与签名对照 Java 源码，时间、随机数可注入，单元测试与 Java 实测的样本逐字节一致；用到的 HashMap 遍历顺序、Hutool JSON 取值与 `decodeParamMap` 在 `javamap.go`，期望值来自 `output/go/sms-probe` 的 Java 探针。华为云的模板查询照 Java 不联网，只校验「模板编号 发送方」格式。
  - 验证码照 `SmsCodeServiceImpl` 与 `SmsCodeRedisDAO`：发送间隔按手机号加场景，当日条数按手机号，再用 Lua 原子占用 IP 当日与当前小时的额度（键 `sms_code_send_ip_count:{yyyyMMdd}:{ip}`、`sms_code_send_ip_hour_count:{yyyyMMddHH}:{ip}`，小时额度不足时归还当日额度）；同一手机号的签发串行：查最新一条到插入验证码在持有数据库命名锁（`db.WithNamedLock`，锁名 `sms_code_send:{mobile}`）的读已提交事务里完成，提交后才释放，锁被占用时报发送过快；MySQL 为独占连接上的 `GET_LOCK(SHA1(CONCAT(DATABASE(), ':', 锁名)), 0)`（先取锁再开事务，提交或回滚后 `RELEASE_LOCK`；`GET_LOCK` 只有返回 0 算被占用，NULL 等其它返回值与查询出错按数据库错误（系统异常），结果不确定时服务端可能已取得锁，丢弃该连接；释放不随请求取消、最多等 3 秒，出错、超时或返回值不是 1 时只记 WARN 并丢弃连接（会话结束、锁随之释放），返回值仍是事务的结果，已提交的验证码照常发送），PostgreSQL 为事务内的 `pg_try_advisory_xact_lock(hashtextextended(锁名, 0))`。锁随会话或事务存在、不按租约过期，写库再慢也不会有第二个签发进入；事务内只用该事务与 Redis，单连接池时不等第二个连接（修订前用 10 秒的 Redis 租约 `sms_code_send_lock:{mobile}`，写库超过 10 秒时第二个签发查不到第一条，两条都写入）。验证码写入请求的租户；校验只认该手机号与场景最新的一条（跨租户取），租户不一致时报不存在（先于过期、已使用与错误次数），按记录编号计错误次数（`sms_code_validate_count:{id}`，达到 5 次报 1_002_014_006），认领用「未使用」且手机号、场景、租户一致的更新，并发时只有一个成功。验证码记录先写、再按场景模板发送，不在事务里；签发事务提交后，查模板与渠道、写发送日志、启动后台发送整体交给计入停机等待的后台任务（`afterCommit`，经 `runBackground`），脱离请求取消、只执行一次（e88ea48 及之前提交后的准备用请求的 ctx，断开即取消查询，验证码留下而不发送；同 Python 115d495）。准备的结果在互斥锁下交接、只归一方：请求尚未取消，或取消时准备已有结果，返回该结果（模板不存在等照常报错，由 HTTP 层记录，不另记 WARN；44d7463 在请求已取消且结果是错误时另记一条 WARN，同一错误既返回又记日志，已去掉）；请求取消时准备尚未结束，立即返回「验证码已提交，请求已取消，短信在后台继续发送: context canceled」（HTTP 层按系统异常写应用日志与 API 错误日志，据此可知验证码已提交），准备之后出错只由后台记 WARN `[SendSmsCode][请求已取消，验证码短信发送失败]`（带 templateCode），具体错误恰好由一方交出。6cfcee4 的交接没有互斥：后台判断「请求未取消、不记日志」之后、交出结果之前请求被取消，调用方选中取消分支时具体错误两边都没有（在旧代码副本插桩复现 200/200，`output/family-six-system-infra.PUzvG2/go/r15/old-sms/old-race.out`）。提交前断开时签发事务回滚，不留验证码、不发送，错误日志不带「验证码已提交」；提交结果不确定（COMMIT 已执行而应答丢失）时按出错返回、不派发，库里可能留下验证码（第 7 节，没有受控用例）。停机：HTTP 排空与后台等待共用 10 秒（`app.go`），请求仍在途的准备算在 HTTP 排空里，已断开请求的准备与渠道发送（`doSendSms`）算在后台等待里；准备与渠道请求各自的上限 `sendTimeout`（2 分钟）长于这个预算，用尽时只记 WARN「停止服务时仍有短信或邮件在后台发送，不再等待」并关库退出（短信、邮件的 `Wait` 在预算已用完时按在途数判断：没有在途发送返回 true、不误报，44d7463 及之前 select 可能随机选中已结束的 ctx 而误报；短信不取消在途的发送，邮件取消并再等 1 秒。在途数是互斥锁下的计数与归零时关闭的通道（各包的 `inflight`），不用 `sync.WaitGroup`：HTTP 排空超时后仍在执行的请求可能在 `Wait` 期间或之后再发起后台发送，WaitGroup 要求从零开始的 `Add` 先于 `Wait`，且 `Wait` 不能随 ctx 结束、只能另起协程，730f2bf 过期的 `Wait` 返回后协程仍在，与之后的 `Add` 构成数据竞争（整包 `-race` 实报）；现在 `Wait` 不留协程、可重复调用，之后的发送照常）；进程退出码只看 HTTP 排空（`server.Shutdown` 超时为 1），后台等待超时仍为 0，没有持久化队列、不补发，此时可能已写发送日志而状态停在 INIT（0），渠道请求是否到达对端不确定（同 Java 进程内异步发送，不改交付契约）。验证的区别：仓内 E2E 的提交后断开用例，模板所在渠道停用，日志为 IGNORE（30），只证明准备完成、没有渠道请求；启用渠道时的真实请求（本机钉钉替身收到一次 `POST /robot/send`，SIGTERM 后等到应答再退出、日志 SUCCESS（10））只在 6cfcee4 的独立验收里实测；10 秒预算用尽、日志停在 INIT 的情形没有实跑。IP 取 `X-Forwarded-For`。
  - 认证：`send-sms-code`（找回密码场景开启验证码时先校验图形验证码，再查手机号对应的用户）、`sms-login`（登录日志类型 103，账号为手机号）、`reset-password`（使用验证码与改密码在一个事务里，同 Java 的 `@Transactional`）。
- **邮件**（`internal/system/mail`）：
  - 管理端照 Java 的 `MailAccountController`、`MailTemplateController`、`MailLogController`；三张表忽略租户，账号密码明文存取（同 Java）。删除账号前校验没有模板，批量删除不校验存在；模板保存只校验编码唯一（不校验账号），参数名取标题的（可重复）再接内容里标题没有的。日志的 `toMail` 按 `MyBatisUtils.findInSet`（`db.FindInSet`，MySQL `FIND_IN_SET(值, to_mails) <> 0`）精确匹配。
  - 发送照 `MailSendServiceImpl`：模板 → 账号 → 参数 → 收件人。当前管理员的邮箱（按请求租户读取、不套数据权限）排在收件人最前，非法地址按 Hutool `Validator.isEmail`（`email.go`，5039 条样本对照 Hutool 5.8.48 实跑）丢弃，收件、抄送、密送各自去重，没有收件人报 1_002_025_001，这些校验都在写日志之前。模板开启写 INIT 日志后在后台 goroutine 发送，关闭只写 IGNORE；后台读不到账号时只记日志、日志停在 INIT。日志的 `template_title` 是模板原标题；邮件标题替换参数后按 Java 的替换链反转义实体；正文替换参数后经 `FormatHTML`（Jsoup 规则，`<pre>` 改 `<div>`，完整文档输出整页）。
  - SMTP（`smtp.go`，对照固定基线实际使用的 Hutool 6.0.0-M22 + Angus Mail 2.0.5，Spring Boot 3.5.16 管理的版本；本机假服务端实跑 `output/go/mail-smtp-probe`）：`sslEnable` 为隐式 TLS；只开 `starttlsEnable` 时服务端声明才升级；服务端声明 `AUTH` 或 `AUTH=LOGIN` 时认证（明文连接同样认证）：LOGIN 优先、其次 PLAIN，`AUTH=LOGIN` 只在同时声明 `AUTH` 时让 LOGIN 可用，只声明 `AUTH=LOGIN` 时认证失败、不投递；PLAIN 收到额外的 334 时终止认证、不投递。账号的用户名、主机按 Hutool `StrUtil.isBlank` 为空白时回退为发件邮箱、`smtp.` 加邮箱域名（`MailAccount#defaultIfEmpty`）。RCPT 依次为收件、抄送、密送，密送不进邮件头；From、To、Cc、Subject 按 Java 实跑的宽度 76 折行（`header.go`，独立实现，不含 Jakarta Mail 源码）。连接、STARTTLS、认证、投递每步按账号 `timeout`（毫秒，0 时 60 秒）限时，整次发送不超过 10 分钟（不小于单步时限），到时关闭连接；邮件被接收后 QUIT 最多等 5 秒。结果写回 SUCCESS 与 Message-ID（`<随机串@本机名>`，不超过 `send_message_id` 列宽），或 FAILURE 与「SMTP 阶段 + 归一化原因（+ 应答码）」。后台发送的 panic 只记类型与调用栈，日志保持当时的状态。停止服务时与短信一起等后台发送结束，到 10 秒上限时取消仍在进行的发送（关闭连接，日志保持 INIT，同 Java 进程退出）。
  - 日志分页的 `toMail` 按 Hutool `StrUtil.isNotBlank`（`framework/hutool.IsBlank`，NBSP、全角空格、U+FEFF 等也算空白）决定是否加条件。
  - `jsoup.go` 移植自 Jsoup 1.24.1（MIT），`email.go` 的正则取自 Hutool 5.8.48，来源与许可全文在 `internal/system/mail/NOTICE`。
- **OAuth2 管理端**（`internal/system/oauth2/client`、`oauth2/token`、`auth/oauth2_token.go`）：
  - 客户端照 `OAuth2ClientController`、`OAuth2ClientServiceImpl`：表忽略租户；`client_id` 唯一；六个列表列按 JacksonTypeHandler 写 JSON 数组（null 成员写 `null`，请求里的集合用 `[]*string` 保留 null 成员），读取用 `notify.DecodeParams`；更新只写非 null 字段；单删校验存在、批量删除不校验，删除写 updater。`additionalInformation` 为空或 hutool `JSONUtil.isTypeJSON`（`framework/hutool`）。授权码模式、开放接口（`/system/oauth2/*`）不在首版。
  - 令牌：`/system/oauth2-token/page` 按请求租户、未过期、id 倒序；`delete`、`delete-list` 照 Java 经 `AdminAuthService#logout(token, LOGOUT_DELETE)`，逐个删除并记 202 登录日志（不更新最后登录信息），不存在的令牌照常成功，别的租户的令牌不受影响（第 8 节令牌隔离）。
- **社交登录**（`internal/system/social`，平台请求在 `social/provider`）：
  - 社交客户端照 `SocialClientController`：按租户；同租户、平台、用户类型唯一；企业微信要 agentId、支付宝小程序要 publicKey；与 Java 一样返回密钥（编辑回显）。小程序订阅消息（`send-subscribe-message`）不在首版。
  - 授权：`/system/auth/social-auth-redirect`（免登录）只用本租户管理员类型、已启用的社交客户端，state 为去掉连字符的 UUID，存 Redis 24 小时并绑定租户、用户类型、平台与客户端编号；`social-login`（免登录）消费 state、向平台换码取用户并保存社交用户（按 type + openid 更新或插入，不保存令牌、授权码与 state），已绑定时签发令牌并记 101 登录日志，未绑定报 1_002_000_005，同时写一条 10 分钟的接续记录（`social_auth_continuation:{租户}:{用户类型}:{平台}:{sha256(code\nstate)}`，值为社交用户编号与客户端凭据指纹）。
  - 绑定：账号密码登录带 `socialType`、`socialCode`、`socialState` 时，密码通过后先取同一 code、state 的接续记录（原子 GETDEL，凭据指纹不一致时报授权失败），没有时再向平台换码；个人中心 `/system/social-user/bind` 只换码。绑定在一个事务里锁定用户（本租户、未删除、未停用），删除该社交用户已有的绑定与该用户在同一平台的绑定后插入新绑定。`unbind` 照 Java 删本人在该平台的全部绑定；绑定、解绑、绑定列表按登录用户自己的租户。
  - 管理端 `social-user/get`、`page` 不返回令牌、授权码与 state，原始数据去掉凭据字段。
  - E2E 用本机社交平台替身（`e2e/go/social_fake.py`，只实现钉钉新版的换码与取用户，只绑 127.0.0.1 随机端口）：`run.sh` 先启动它，再把地址经测试开关 `YUDAO_SOCIAL_API_BASE_OVERRIDE` 传给服务（只接受 `http://127.0.0.1:端口`，Host 头保留平台域名），并以 `E2E_SOCIAL_FAKE_URL` 传给用例。其它平台的请求构造与响应解析只有单元测试。
- **Excel**（`framework/excel`，不引入依赖）：
  - 导出照 `ExcelUtils#write`：响应头 `Content-Disposition: attachment;filename=` 加 `URLEncoder#encode` 的文件名、`Content-Type: application/vnd.ms-excel;charset=UTF-8`，文件名沿用 Java 的 `.xls`，内容是 xlsx。只有一个工作表；表头宋体 14 号加粗、25% 灰底、细边框、居中换行（Fesod 默认头样式）；列宽按单元格 UTF-8 字节数加 2 取最大、上限 255（`LongestMatchColumnWidthStyleStrategy`）。
  - 单元格按 Java 字段类型：Long 写文本（`ExcelUtils` 登记的 Long 转换器），Integer 写数值，LocalDateTime 写 `yyyy-MM-dd HH:mm:ss` 格式的日期序列值（POI `getExcelDate`），null 不写单元格。字典列（`DictConvert`）按 `String#valueOf` 找第一条值相同的字典数据（含停用、按 sort），找不到写空串，值为 null 时不写；短信日志的参数列（`JsonConvert`）写 JSON；操作日志的用户类型有 `@DictFormat` 没有转换器，写整数。文本超过 32767 个 UTF-16 码元时报错。
  - 导出先绑定分页参数（接口有 `@Valid`/`@Validated` 时校验；参数配置导出没有，角色导出有而角色分页没有），再判定权限，`pageSize` 置为 -1 查全部。访问日志的操作分类为 EXPORT（5）。
  - 读取照 `ExcelUtils#read` + Fesod：读全部工作表，每个工作表第一行为表头，按去首尾空白的文本匹配字段（同名取第一列），单元格按 Java `String#trim` 去空白，空行跳过；字符串、数值（按 BigDecimal 的 plain 字符串）、布尔与公式缓存值都能读成 String，Long 列对数值截断、对文本按 `Long.parseLong`，失败为系统异常；字典列只认文本单元格。zip 解压合计不超过 256 MiB，单个条目超过 100 KiB 时压缩比不超过 100，XML 须格式正确。
  - 用户导入（`/system/user/import`）：先绑定 `file`（缺少时 400「请求参数缺失:file」）与 `updateSupport`（查询串或 multipart 文本字段，缺省 false），再判定权限、读取 Excel。按 `AdminUserServiceImpl#importUserList` 在一个 `READ_COMMITTED` 事务里逐行处理：列表为空 1_002_003_004；初始密码取参数 `system.user.init-password`，为空 1_002_003_009；每行按 `UserSaveReqVO` 校验（密码取初始密码），失败原因是全部违规的「字段: 文案」用 `, ` 连接（`web.Violations`：字段按声明顺序、同字段按规则顺序），账号为空白时键为「第 N 行」；再校验手机、邮箱唯一与部门；账号不存在时插入（`post_ids` 为 `[]`，空字段取列默认值），存在且不允许更新时「用户账号已经存在」，禁用管理员时「超级管理员或租户管理员账号不能禁用」，否则只更新非空字段；`failureUsernames` 按 LinkedHashMap 输出（同名覆盖原因、位置不变）；禁用的用户在事务内吊销令牌、提交后清缓存。不写操作日志，不检查租户账号额度（同 Java）。导入模板（`get-import-template`）只需登录，两行示例的性别、状态写字典标签。
  - infra 的导出用 system 的字典：infra 在 system 之前装配，`app` 经 `infra.Module.SetDictAPI(system.Module.DictAPI())` 注入（infra 不引用 system）。

## 10. 测试

- 单元测试写在被测包旁的 `_test.go` 里。校验、数据范围计算、序列化、验证码判定这些纯逻辑，不连数据库就能测。
- 依赖数据库和 Redis 的集成测试也放在 `go/` 里，连接专用的 MySQL 和 Redis，用单独的入口运行。默认的 `go test` 不跑它们，这时不报告它们通过。数据库不用内存替身代替。
- 集成测试的数据由测试自己创建，不指向开发库或生产库。
- 带租户的表至少有一个两租户用例。数据范围覆盖五种取值。
- handler 的测试断言 HTTP 状态、`code` 和 `msg`，至少包含一个单一字段的校验失败和一个无权限。
- 事务的集成测试覆盖两点：成功提交后才触发副作用；内层写入失败或外层回滚时没有成功日志和推送。
- E2E 按根规范第 6 节。共用的黑盒用例、断言和夹具直接放在仓库根 `e2e/`，按职责可以分到 `e2e/tests/` 和 `e2e/support/`。`e2e/go/` 只放 Go 的启动适配和专属用例，有需要时才建。
- 服务要能监听 `127.0.0.1` 的随机端口，并在日志里输出实际地址，供运行入口读取。
- Go 的登录纵切跑通之后，才把租户查询和登录两组用例抽成共用，再用各自独立的 MySQL、Redis 跑 Go 和 Rust。两边共用的断言通过后，再扩展到菜单、角色数据权限和租户隔离。在此之前，Go 的任务不迁移 `e2e/rust/` 里的用例。
- 汇报按四层分开写：单元测试、真库集成、HTTP E2E、Vue3 浏览器。每层写明实际连接的数据库和配置。

## 11. 验收命令

本机 Go 不在默认 PATH 时先 `export PATH=/opt/homebrew/bin:$PATH`。所有命令都用 `GOTOOLCHAIN=local`，依赖以 `go.sum` 为准（`-mod=readonly`），不自动下载工具链。

```bash
cd go
test -z "$(gofmt -l .)"                                # 格式
GOTOOLCHAIN=local go vet -mod=readonly ./...           # 静态检查
GOTOOLCHAIN=local go test -mod=readonly -count=1 ./... # 单元测试，不连数据库与 Redis
GOTOOLCHAIN=local go build -mod=readonly -o bin/yudao-server ./cmd/server # bin/ 由 go/.gitignore 忽略
cd .. && e2e/go/run.sh --keep-logs                     # HTTP E2E，独立的 MySQL 与 Redis 容器
e2e/go/run.sh --keep-logs --db postgresql                                              # 同一批用例，独立的 PostgreSQL 17
e2e/go/run.sh --keep-logs --server-env YUDAO_CAPTCHA_ENABLE=false                       # 关闭验证码
e2e/go/run.sh --keep-logs --log-level error --server-env 'YUDAO_CAPTCHA_WATER_MARK=芋道 测试' # 日志级别与含空格的值
e2e/go/run.sh --keep-logs --server-env YUDAO_DATABASE_MAX_OPEN_CONNS=1                  # 单连接池：事务里另取连接会卡住
e2e/go/run.sh --keep-logs --server-env YUDAO_SSE_ENABLE=true --server-env YUDAO_SSE_HEARTBEAT_INTERVAL=1s # SSE 开启
e2e/go/run.sh --keep-logs --file-storage --test-pattern 'test_infra_file*.py'         # 文件存储：另起 MinIO、SFTP、FTP 容器
```

- 六条 E2E 是独立的验收，各自新建并删除容器，改动认证、验证码、配置或运行入口时都要跑；改动 SQL、方言或 `framework/db` 时 MySQL 与 PostgreSQL 两条都要跑；改动事务、加锁或事务里的查询时必须跑单连接池这一条；`test_infra_sse.py` 按服务是否开启 SSE 只跑对应的一组（默认关闭组，SSE 开启这一条跑开启组与心跳用例），改动推送时两组都要跑。关闭验证码时验证码接口照常验收，只有登录不再校验票据（同一票据可重复登录）。`--log-level` 只接受 debug/info/warn/error，跑完检查三个实例的日志里除「开始监听」外没有低于该级别的记录。`--server-env` 只接受 `YUDAO_` 开头、非连接串、非 `YUDAO_CAPTCHA_TYPE`/`YUDAO_LOG_LEVEL` 的项，值可含空格、不能含换行，按行传给用例（`E2E_SERVER_ENV`），`test_runner_env.py` 自检。
- `--file-storage` 另建本轮专用的 MinIO（`minio/minio:RELEASE.2024-05-28T17-19-04Z`）、SFTP（`atmoz/sftp`）、FTP（`delfer/alpine-ftp-server`，被动端口与宿主同号映射；控制端口与 5 个连续被动端口在 20000–32767 里随机选、同时绑住确认可用且互不重叠，docker 绑定时端口冲突则删除该次容器换一组重试，至多 5 次，用尽时报「FTP 夹具端口分配失败」、用例不开始）容器；只绑 127.0.0.1 随机端口，账号与密码随机，经 `--env-file` 与只读挂载的文件传入、不出现在命令行；地址与凭据以 `E2E_FILE_*` 只传给用例进程（调用方自己的同名变量不转发），结束时按名称与本轮标签删除这三个容器。改动 `internal/infra/file` 的 FTP、SFTP、S3 或 `run.sh` 的这部分时要跑这一条；不带此选项时 `test_infra_file_storage.py` 整组跳过。用例（`test_infra_file_storage.py`）：S3 公开与私有两个桶的测试上传、上传下载删除（3 MB、中文与 `+` 文件名、批删）、对象不存在为系统异常、SVG 与 HTML 直链按附件、`/presigned-url` 的 PUT 直传后登记与可携带脚本的文件名、私有桶返回预签名地址，错误密钥与不存在的桶为系统异常、自定义域名、虚拟主机风格；SFTP 的测试上传与下载、上传下载删除（用 `docker exec` 在服务器上独立核对文件）、文件不存在时下载与删除为系统异常、特殊文件名、预签名不支持、错误密码与不可达为系统异常；FTP 绝对与相对两种 `basePath` 的同组用例，下载时文件与目录不存在为 404、文件已被删掉的记录照常删除、主动模式与错误凭据为系统异常，独立核对用 `ftplib`。`test_infra_file.py` 自建的 S3 配置指向没有服务监听的本机端口，连接失败时按系统异常。
- `e2e/go/run.sh --help` 说明全部选项。它现场构建服务，在 `desktop-linux` context 新建本轮专用的 `mysql:8.4`（`--db postgresql` 时为 `postgres:17-alpine`）与 `redis:7-alpine`（随机库名、账号、密码，只绑 127.0.0.1 随机端口，根 `sql/mysql/ruoyi-vue-pro.sql` 或 `sql/postgresql/ruoyi-vue-pro.sql` 只读挂载初始化；PostgreSQL 导入后把 `system_tenant_seq` 推过已用的最大租户编号，见第 13 节），在同一份库与 Redis 上起三个实例（blockPuzzle 主实例、clickWord、pictureWord），用 Python 标准库跑 `e2e/go/test_*.py`，结束后只删除本轮标签的两个容器。日志在 `e2e/go/target/runs/<run-id>/`。
- 用例里的 SQL 按 MySQL 写，`--db postgresql` 时 `e2e_support.run_sql` 先改写（同 Rust 侧：反引号、`b'0'`/`b'1'`（改为不定类型的 `'0'`/`'1'`，`int2` 与 `bool` 列都接受）、`CAST … AS SIGNED`、`LAST_INSERT_ID()`、未写主键的 `INSERT` 补 `nextval('<表名>_seq')`（刷新令牌表照 `db.sequenceOverrides` 取 `system_oauth2_access_token_seq`，`e2e_support.SEQUENCE_OVERRIDES`）；Go 另加 `IFNULL`、`HEX`、`IF`、`DATE_FORMAT`、`列 + 0`、`INTERVAL n 单位`、`DO SLEEP`、命名锁 `GET_LOCK`/`IS_USED_LOCK`（换成 advisory 锁与 `pg_locks`）、`KILL`（`pg_terminate_backend`）），psql 的布尔输出 `t`/`f` 按 1/0 返回；差异较大的语句（建表 DDL、`PROCESSLIST` 换 `pg_stat_activity`、间隙锁换表级 `SHARE` 锁、AES 解密改用 openssl）按 `is_postgres()` 分别给出。显式 id 的用例在 PostgreSQL 上断言请求编号被序列值覆盖。
- 依赖真库的集成测试（第 10 节）还没有建，第一阶段的库与 Redis 路径由 HTTP E2E 覆盖：`test_auth_login.py`（登录纵链）、`test_auth_regressions.py`（普通角色与两个租户、刷新过期与停用用户、刷新令牌当访问令牌、表单令牌、表单与 multipart 请求体超限、multipart 部件 `Content-Disposition` 不合法与媒体类型大小写、重复用户名、未匹配路由的租户守卫、审计字段与 IP 列宽、经登录接口的 JSON 标量与 UTF-16 长度）、`test_captcha_modes.py`、`test_tenant.py`、`test_runner_env.py`、`test_auth_register_qrcode.py`（注册的开关（值必须恰好是 `true`，参数删除同关闭）、租户账号额度、账号租户内唯一、验证码不通过不写登录日志与票据一次性、成功的 100 日志与令牌、访问日志不含密码、校验文案；扫码登录的 Redis 键与摘要、等待、凭证错误、确认要求登录、同一用户重复确认与其他用户 1_002_000_010、别的租户读不到也不消费、领取的 105 日志与令牌、只能领取一次、确认后用户被删除报用户不存在、校验文案、生成与领取不记请求参数；三段 Lua 另由 `internal/system/auth` 的 `TestQrcodeStoreLua` 在 `YUDAO_TEST_REDIS_URL` 上验证）、`test_system_admin.py`（P1-A：参数校验先于权限、两个租户、五种数据范围与批量删部门的范围校验、角色与用户的操作日志及差异文案、停用用户吊销令牌（包括已停用时再次停用）、创建租户配额不足整体回滚且不留角色与成功日志、套餐换菜单传播到租户角色、套餐缩减与角色菜单分配并发、租户换套餐与原套餐改菜单并发（另一个 MySQL / PostgreSQL 会话的事务持锁后停在闸门处（`GatedSession`：闸门为另一会话持有的命名锁，事务用阻塞的 `GET_LOCK` 等它，PostgreSQL 为事务级 advisory 锁），被测请求发出后观察到它的套餐行加锁查询正被这个持锁事务挡住（`wait_blocked_update` 的 `holder`：PostgreSQL 要求 `pg_blocking_pids` 含持锁事务的 pid，MySQL 在本轮容器内以 root 读 `performance_schema.data_lock_waits`，要求挡住它的是持锁事务的连接；换套餐先读的未被持锁的套餐行、别的会话挡住的同类语句都不算）、尚未返回且持锁事务仍在等闸门（闸门 50 秒到期自行放开即失败），才放行提交，没观察到即失败，请求线程的异常在主线程抛出；闸门会话已自行退出时清理不因 KILL 报错而漏等事务结束；先后到达的同样终态由 `test_serial_order_same_result` 单独断言；闸门的竞争者等到放行后按顺序生效、无竞争者时正常提交、闸门前后出错分别在主线程抛出、兜底放行不留会话，由 `GatedSessionTest` 实跑；固定时长持锁的 `HeldSession` 的持锁、正常提交、加锁前与持锁后出错，以及同库另一事务的 SLEEP 不被误认，由 `HeldSessionTest` 实跑；`RowLock`、`wait_blocked_update` 在 `e2e_support`），部门、岗位、字典、菜单与角色菜单的增删改查，部门、岗位、用户岗位、操作日志的两租户隔离，集合 null 成员、`ids=` 空集合、`@RequestParam` 类型错误文案、`@URL`、不校验的角色分页）、`test_infra_config.py`（P1-B 参数配置：增删改查、key 唯一、系统内置不可删、不可见配置不返回值、同 key 多行时读取报错而查重取第一行、请求里的 id 照写与主键冲突、单字段校验、无权限与各租户共享）、`test_infra_apilog.py`（P1-B API 日志：写入的列、统一响应与过滤器的结果码、请求体脱敏与浮点格式、参数配置写入不记 value 与文件登记不记 url（含认证失败等过滤器提前结束、405 与未登记的 App 文件登记）、忽略租户的路由按请求租户归属（带头、登录未带、匿名未带）与切换租户、request_params 截断与超列宽丢弃（超出部分夹空白再跟其它字符同样丢弃）、系统异常的错误日志、文件登记 URL 无法解析时错误日志不带原地址、HEAD 按 GET 处理器记模块与操作名、操作类型 OTHER，免登录接口的匿名 HEAD 在过滤器返回未登录、管理端查询与处理状态、两租户隔离）、`test_infra_file.py`（P1-B 文件，只验收 DB 与 LOCAL：配置的 `@class` 与字段顺序、单字段校验、请求里的 id 照写、主配置切换与删除保护（另一个 MySQL 会话持锁时切换与单删、批删的串行）、主配置多行时上传报错、测试上传，上传的类型白名单与按摘要命名、补扩展名、同路径取最新内容，下载的 inline、attachment、CSP sandbox 与 nosniff 响应头，中文与 `+` 文件名，上传文件名按 Spring `ContentDisposition` 解析（`filename*` 优先、参数名大小写、编码字、`filename =` 不算文件），下载的 HEAD（响应头同 GET、无响应体，按路径放行、匿名同样可下载，管理接口的匿名 HEAD 仍未登录），404 空响应体与路径校验，前端直传登记的类型一致与去查询串，删除同时删存储内容，DB 登记失败不留内容行、批删先校验全部再删，LOCAL 落盘与删除，无权限与两表忽略租户，删除用过的配置后下载与删除即为系统异常、LOCAL 同路径覆盖不留临时文件；自建的 S3 配置只断言文件读写为系统异常，不依赖初始化脚本的示例编号）、`test_infra_websocket.py`（WebSocket：匿名与无效令牌不升级、握手的 405、400、426，访问令牌、刷新令牌与 Authorization 头的 ping/pong，解析失败与无监听不回包，演示消息单发、空串 toUserId 群发与跨租户隔离，clientId 替换 4001，二进制消息 1003；公告推送：两名管理员收到、另一租户收不到，NoticeDO 属性顺序，transport 空串、SSE（关闭时不发送）、大小写与重复参数，公告不存在先于推送方式校验按系统异常，跨租户与无权限；客户端是 `ws_support.py` 的标准库实现）、`test_infra_sse.py`（SSE 关闭：`get-config` 的 null 字段、`send-demo` 校验先于 501、`/infra/sse/connect` 已登录 404 与匿名 401；SSE 开启：匿名与无效令牌 401、`clientId` 不合法与重复参数 400、已登录 POST 405、`token` 参数连接、响应头与 connected 首帧，演示消息单发（含换行与 HTML 字符）、群发与跨租户隔离、校验与权限、`get-config` 不要求权限码，`/close` 的 false、缺参、他人与他租户 403、匿名 401、关闭自己的连接收到 CLIENT_CLOSE 后流结束，clientId 顶替收到 REPLACED，心跳注释，公告经 SSE 推送的字段顺序与租户隔离）、`test_infra_redis.py`（Redis 监控：字段顺序，info 的键集合与几项取值同 redis-cli 的 INFO，键顺序不是 INFO 的文本顺序，dbSize 落在调用前后的 DBSIZE 之间，commandStats 的字段、去掉 cmdstat_ 前缀、计数不超过之后 redis-cli 的统计，无权限 403、匿名 401；键顺序由 `framework/javaprops` 的 `TestMatchesJava` 对照 JDK 17）、`test_system_ip.py`（地区树的省份顺序、字段与节点数，叶子节点 children 为空数组；IP 查地区的格式化、Java trim 与非 ASCII 数字、不合法输入（IPv6、U+00A0 包裹、空串）为系统异常、缺参 400；只要求登录，未登记的 App 地区树匿名 401；IP 的逐条 Java 对照在 `framework/ip` 的 `TestMatchesJava`）、`test_infra_datasource.py`（数据源配置：主库编号 0 的展示与列表首项、本轮库（MySQL 或 PostgreSQL）真实账号的创建与修改、库里的密文用 MySQL `AES_DECRYPT`（PostgreSQL 用 openssl）解出原密码、修改先校验存在再校验连接、错误密码与不存在的库与 Oracle、PostgreSQL 不可达的连接失败、删除写 updater、批量删除忽略不存在的编号与空集合、四个字段的 NotNull、无权限 403 与匿名 401；密文与 hutool 的逐项对照在 `framework/db` 的 `TestEncryptorMatchesHutool`）、`test_infra_codegen.py`（代码生成表定义：数据库表列表按 `String#compareTo` 排序、名称与注释过滤区分大小写、排除工作流与定时任务表、Oracle 系统表、带 `$` 的表与视图，数据源不存在为系统异常；导入的表与字段逐项对照 Java 实跑（`fixtures/codegen_mysql_meta.json`、`codegen_postgres_meta.json`，取自 Rust 同名样本；PostgreSQL 另建枚举、域、数组、已删除的列、分区表与物化视图），无主键表把第一列设为主键，已导入的表从列表移除，同一请求一个事务、后一张失败或重复时整体回滚，表与字段缺注释、表不存在的错误；修改的字符串布尔、NOT_NULL 更新策略、上级菜单与模块名、类名格式、嵌套字段的 NotNull 与带完整路径的类型错误、子表模板的主表与关联字段校验；分页与列表按更新时间倒序；同步时排序位次不一致而全量重建、新增字段、缺注释与表被删除；删除表写 updater、字段只写 deleted，批量删除不校验存在、null 成员与 `tableIds=` 空集合；无权限 403、匿名 401；预览的文件清单与顺序，生成的菜单 SQL 在本库执行后有菜单与 5 个按钮（PostgreSQL 分支用 `lastval()`，在同一事务里给 `system_menu.id` 临时加序列默认值后执行），下载的响应头与 ZIP 内容同预览，缺参 400 先于权限，表不存在、字段为空、数据源不存在、主表没有子表、子表缺关联字段的校验先于 501，前端类型与模板类型不支持时 501）。代码生成模板的 Java 对照在 `internal/infra/codegen` 的 `TestExecuteMatchesJava`（56 组表定义，其中 40 组随机含特殊字符，`sql/sql.sql` 与 Vue、TS 文件同 Java 实跑的摘要逐字节一致，`testdata/golden.json`），`TestGeneratedGoCompiles` 对每组生成的 Go 跑 `go vet`；`test_infra_codegen_generated.py` 经 HTTP 导入、预览业务主键 `inventory_no` 与 `id` 主键两张表（含 bit/bool、DATE、datetime 列，响应加上 deleted），把预览的 Go 文件放进 `go/internal/infra/codegen/testdata/run-*` 临时包（用完删除），`go test` 驱动生成的 Service 连本轮库在服务时区上海与 UTC 下新增、查询、分页、修改、逻辑删除与批量删除，核对 DATE 响应 `[2000,1,2]`、datetime 为毫秒时间戳、deleted 与删除人；另把生成的 handler 登记到回环 HTTP 监听（同库 System 的 SecurityBackend、真实登录的管理员令牌），两个时区下经 HTTP 用 `[2000,1,2]`、`"2000-01-02"`、null、空数组新增与修改，详情原样提交回去不变，新增与修改收到 `["2000","1","2"]`、`[2000,1,2,3]` 为 400「请求参数类型错误:birthDate」、`[2000,2,30]` 为系统异常，修改失败不写库（385f54d 生成的代码在第一个数组新增即系统异常，b2e9481 对前两种也是系统异常）；分页查询的 DATE 条件另由 `test_date_query_eq`、`test_date_query_between` 把查询条件改成 `=`、BETWEEN 后经 HTTP 核对业务码与结果集（第 13 节）；新增的显式编号：MySQL 正数照写、负数照写后系统异常且行保留、同一负数再建为主键冲突，PostgreSQL 取序列值；临时去掉 `deleted` 的默认值：NOT NULL 时新增被拒绝，允许 NULL 时新行为 NULL 且详情、分页查不到（结束后删行、恢复列定义）；MySQL、PostgreSQL 各跑；Vue 类型检查在 `yudao-ui-admin-vue3` 的副本上实跑（`output/go/codegen-vue-check/evidence.md`）：单表与子表的现有 CRUD 无错误，随机表定义的 7 个错误与 Java 模板的输出相同（未用的 `Dayjs` 导入、`byte` 类型、主键不是表单字段）、`test_system_notify.py`（P1-C：公告的增删改查、单字段与 UTF-16 长度、content 为 null 时写库失败、请求里的 id 照写、两租户隔离与权限、单删与批删写删除人与更新时间（A 创建、B 删除）；站内信模板的参数名解析（换行不算、制表符算）与 params 列（含历史数据里的数字、布尔、null 成员、空白文本与根数组之后的多余文本）、单删与批删写删除人、编码唯一与精简列表、单字段校验与列宽、忽略租户；发送时模板参数的键顺序与重复键、超出 JS 安全整数的 Long、Double 与嵌套值的 toString、依次替换、参数缺失与 null、templateParams 为 null 或超列宽时写库失败、模板关闭返回 null、userType 归类；我的站内信的未读列表与 size 默认值（空白与重复参数按 Spring 6.2.19 实跑）、负数、未读计数、标记已读只改自己的未读、管理端分页与两租户隔离）、`test_system_sms.py`（短信，不访问任何渠道：渠道的增删改查、`@URL` 与 NotNull、修改时 null 字段保留、精简列表只要求登录、无权限 403 与匿名 401、批量删除不校验存在；模板的渠道关闭、不存在、华为云模板编号格式错误（1_002_012_002 带 Java 异常类名）、编码重复、参数名解析、修改换渠道、精简列表只含开启的模板，渠道还有模板时单删与批删都拒绝；测试发送的模板不存在、手机号为空、参数缺失、templateParams 为 null，渠道关闭时 IGNORE 日志的各列，配置不合法时后台建不出客户端、日志停在 INIT，日志分页；四个回调按日志编号或流水号更新接收结果、华为云按 UTC 墙上时间、七牛云按服务时区，流水号对不上与空数组照常成功，空请求体的 400 与系统异常，别的渠道的回调不改日志（日志编号与流水号）；发送验证码的手机号未注册、校验、发送间隔、日志与管理端读出遮蔽验证码（含库里旧明文）、访问日志不记验证码、其它场景先写验证码再报模板不存在，短信登录的错误码、成功后的登录日志 103 与重复使用，找回密码的错误 5 次后拒绝、新验证码重新计数、改密后旧密码失效、匿名不写操作日志，当日条数与 IP 每小时额度、小时额度不足时归还当日额度；验证码绑定签发租户（别的租户报不存在且不占错误次数、不认领，租户 0 的旧行都不通过，发送间隔跨租户），同一手机号 6 路并发签发只有一个成功，另一个会话挡住 `system_sms_code` 的插入 13 秒、第 10.5 秒到达的第二个签发仍报发送过快且只有一条验证码与一条日志（修订前的 Redis 租约在两种库上都放进第二条）；另一个会话挡住模板表（签发已提交、发送准备在查模板）时客户端断开，放行后仍写一条发送日志（e88ea48 两种库上都为 0 条），API 错误日志写明「验证码已提交，请求已取消，短信在后台继续发送」，挡住 `system_sms_code` 的插入（尚未提交）时断开，不留验证码、不发送，错误日志不写成已提交；期间关闭种子模板所在的渠道 4，结束后恢复）。渠道客户端的请求与签名、回调解析由 `internal/system/sms` 的单元测试对照 Java 实测样本。`test_system_mail.py`（邮件：账号的 `@Email`、`@Min`/`@Max`、NotNull，增删改查与明文密码，精简列表只要求登录、无权限 403 与匿名 401，还有模板时单删与批删都拒绝；模板的参数名解析、编码唯一、不校验账号、null 字段保留、精简列表只含开启的；发送的校验顺序（接收邮箱为空 400 → 模板 → 账号 → 参数 → 没有合法收件人）且失败时不写日志、templateParams 为 null 为系统异常；模板关闭写 IGNORE 日志的各列；经用例进程内的明文 SMTP（AUTH PLAIN/LOGIN）真实投递：管理员邮箱排最前与去重、RCPT 顺序含密送、认证账号、主题反转义、发件人名称、To/Cc 与无 Bcc 头、Message-ID 同日志、HTML 正文同 Jsoup 1.24.1 实跑（`output/go/mail-e2e-probe`），`toMail` 精确匹配与 Hutool 空白（NBSP、全角空格、U+FEFF 不加条件，U+200B 加条件）；空白用户名用发件邮箱认证，6 个收件人的 To 折行与 Java 实跑逐字节相同、中文长主题折行后每行不超过 76；连接被拒写 FAILURE 与固定原因）。邮件的 STARTTLS、隐式 TLS、证书校验、认证机制选择（含 `AUTH=LOGIN` 与 PLAIN 额外挑战）、取消与 QUIT 收尾、Message-ID 长度、邮件头折行与各阶段失败在 `internal/system/mail` 的 `smtp_test.go`（进程内假服务端），账号回退与后台 panic、停止服务取消在 `service_test.go`；Jsoup 规则的逐字节对照在 `jsoup_test.go`（8743 条 Jsoup 1.24.1 实跑样本，第 13 节「邮件的差异」）。`test_system_oauth2.py`（OAuth2 客户端的校验文案、`isTypeJSON`、client_id 唯一（含种子 default）、列表列的 null 成员与历史数据读取、更新只写非 null、单删写 updater 与批删不校验、权限；访问令牌分页按租户与未过期、id 倒序，强制退出的 202 日志与不更新最后登录、不存在的令牌照常成功、批量删除、跨租户不生效、缺参 400）、`test_system_social.py`（独立租户：社交客户端的校验、唯一（另一租户可同配置）、更新与删除、权限；授权跳转只用启用的客户端、钉钉授权地址；未绑定的社交登录 1_002_000_005、换码请求的凭据、state 一次性，密码错误不消耗接续记录，账号密码登录取用接续记录绑定且不再请求平台、接续记录一次性，绑定后社交登录成功与 101 日志，库里不存令牌、授权码与 state；平台错误不外泄原文、授权码长度、平台类型范围、别的租户的 state 不通过也不被消耗；个人中心绑定、换绑、解绑、管理端详情与分页不返回授权材料、权限与匿名）。`test_auth_login.py` 的 `test_social_binding_after_password` 覆盖登录时没有社交客户端的授权失败。站内信发送的 Java 对照在 `internal/system/notify` 的 `TestSendMatchesJava`（`output/go/notify-probe` 实跑生成）。文件模块的 Java 对照在单元测试：`internal/infra/file`（`TestJavaProbe`、`TestUploadAndAttachmentMatchJava` 约 35 秒，分别要求恰好 452、22243 条并检查读取错误）与 `file/filetype`；LOCAL 存储的覆盖、写入中断与改名失败、错误分类用普通文件与故障注入在 `local_test.go` 验证。`test_infra_job.py`（定时任务：创建与修改的校验顺序（CRON → 处理器名唯一 → 处理器已登记 → 不再触发的表达式按系统异常且不写库）、修改时 handlerParam 为 null 保留与 monitorTimeout 为 null 写 0、改为其它任务在用的处理器名、改状态的三个业务码与只有开启可改、分页过滤与倒序、下次触发时间（缺省 5 个、0 个、负数系统异常、任务不存在为空列表）、删除写 updater 与批删空集合、单字段校验、校验先于权限与匿名 401；执行：暂停的种子 demoJob「执行一次」的成功日志与按租户统计的结果、执行日志的查询与分页过滤，种子 jobLogCleanJob「执行一次」物理删除 14 天前的日志（`DELETE … LIMIT`）与结果文案，未登记处理器的手动触发只写一条失败日志不重试，启动时不调度未登记处理器的种子任务、直接写库的任务同步前不调度，同步后按每秒触发写失败日志并按次数重试（execute_index 1–3），暂停后不再触发；用例结束时恢复种子任务的状态与调度；并发与中断：8 个同一处理器名的创建与 1 个改成该名字的修改同时到达只有一个成功、其余 1_001_001_001、库里只留一个有效任务且「执行一次」的日志记在它名下，暂停与删除在写库阻塞（另一个 MySQL 会话持行锁）时客户端断开、放锁后写库照常提交且不再触发，同一处理器的任务在 15 秒重试等待中占着处理器（不占连接，单连接池同样适用）时另两个任务「执行一次」排队、删除其中一个（或直接写库删除后「同步」）后它保持取消而另一个照常执行，创建（间隙锁挡住显式编号的插入）与修改（行锁）阻塞期间一次性表达式的唯一触发时刻已过、放锁提交后照常触发一次且不再触发；负数编号的创建为系统异常、不留行（先于不再触发的校验）；五张表的清理按截止值删除与保留；执行日志分页的日期按 Spring 实跑的空白、首尾空白、小写 `t`、省略秒与小数秒、2 月 29 日与 U+FEFF）、`test_app_shutdown.py`（普通 SIGTERM：同一份库与 Redis 上另起临时实例，改状态请求阻塞在写库、每秒任务有一次执行停在途中（单连接池时等请求放出连接，否则卡在另一会话锁住的刷新令牌表上）并已观察到它占着处理器（出现「跳过本次触发」）后发信号；以 STANDBY 那一行为观察边界：之后 3 秒在途执行仍未结束、跳过至多 1 行（停止前通过检查、停止后才输出），即新触发不再开始，进程不退出；放锁后恰好多 1 次执行完成且成功（旧执行收尾），之后不再开始执行；基线按执行日志（已结束的条数之外至多一条在途）而不按清理日志计，因为单连接池时请求可能晚于在途执行的清理日志占住连接，在途执行基线之后才输出的清理日志须在 STANDBY 与「处理器已全部结束」之间；另一例（多连接池）锁住访问令牌表，固定在途执行已输出刷新令牌清理日志的相位；放锁后请求照常成功并提交、改为开启的任务不调度，进程以 0 退出，日志顺序为停止接受触发 → HTTP 已排空 → 处理器已全部结束，没有「停止服务时仍有短信或邮件在后台发送」；另一例请求一直阻塞到 10 秒排空时限之后才放锁：`server.Shutdown` 超时、进程以 1 退出，后台等待拿到已结束的期限而没有在途发送，不报这条 WARN（730f2bf 之前的二进制实跑误报）；`run.sh` 为它导出服务可执行文件与连接串）、`test_system_explicit_id.py`（部门、岗位、字典类型、字典数据的创建：正数编号照写并返回，同一编号再建为系统异常且只有一行，省略、null、0 自增，另一租户用已占用的编号为系统异常、原行租户不变，另一租户的新编号归它，四个接口的负数编号照写后按系统异常、行保留，同一负数再建为主键冲突）。`test_oauth2_token_sequence.py`（令牌主键：PostgreSQL 上序列只前移后写入合成旧行，Java 写入（两表都取访问令牌序列）后登录签发、刷新与用 Java 的刷新令牌刷新都成功，编号依次取自访问令牌序列、刷新令牌序列不动；修订前 Family 写入（刷新令牌领先）时未初始化序列的登录为系统异常且不留行，执行第 13 节的初始化后签发与刷新成功，Java 写入的库执行初始化不改变序列、两次执行结果相同；独立 schema 里按同结构副本原样执行初始化，覆盖空库与从未取号（`is_called = false`）的序列保持原状、已有行达到下一可用号才前移；访问令牌主键冲突时同一事务里的刷新令牌回滚；MySQL 上已有行后签发与刷新的编号递增；旧行都保留，合成行用完删除）。调度器的重试、跳过、排队、panic、写日志失败、停止（到期取消后照常写结果、宽限上限、停止后不再开始尝试、写日志期间到期不再开始处理器、返回后不再写日志）、`Standby` 不等待且之后不触发不登记、`ScheduleFirst` 的已过时刻立即触发一次、当前 entry 校验、首次无触发不登记、自然耗尽移出、删除取消排队、`KnownIDs` 含只有排队的任务与根因结果在 `framework/job` 的 `scheduler_test.go`，Cron 的 Quartz 对照见第 9 节；任务服务的等锁与取消同时就绪、写库前取消、数据库服务端错误（MySQL、PostgreSQL）与不确定错误的区分、创建出错后重读的条件在 `infra/job` 的 `service_test.go`（重读的实际库路径没有故障注入的实跑）。
- `test_excel.py`（Excel：15 个导出的文件名与 URL 编码、Content-Type、工作表名、表头，访问日志的操作分类 EXPORT；Long 写文本、Integer 写数值、LocalDateTime 写日期格式的序列值、null 不写单元格、字典列写标签（含布尔字典）、短信日志参数写 JSON、API 错误日志的 Integer 处理用户编号；有 `@Valid`/`@Validated` 的导出校验分页参数（含角色导出），参数配置导出不校验；用户导出的权限与筛选为空只有表头；导入模板只需登录、两行示例与字典标签、匿名 401；导入的新增（初始密码可登录、`post_ids` 为 `[]`、审计字段）、更新非空字段、禁用后吊销令牌、「第 N 行」与只有空白的单元格为 null、管理员不能禁用、同名失败覆盖原因而位置不变、`updateSupport` 缺省 false 与 multipart 文本字段、只有表头 1_002_003_004、缺少文件 400、无权限 403）。xlsx 的读写、样式、列宽、日期序列值与压缩包检查在 `framework/excel` 的单元测试，导入的校验文案与失败顺序在 `system/user` 的 `excel_test.go`。

## 12. 待定事项

下面几项都不是开工的前提，实现到对应模块时再定，定了之后补进本文件。

- 定时任务的 Cron 组件：go-quartz 对照未通过（`output/go/quartz-fuzz/evidence.md`：4000 条固定种子差分只有 2276 条一致，校验与触发时间双向不一致），改为按 Apache-2.0 移植 Quartz 2.5.2 `CronExpression` 并自写本地调度（第 9 节），不引入依赖。用户已确认这一选择（2026-12），并要求跑完整差分：原 4000 条全部执行，扩展集里只有 Casablanca 时区库差异的 135 条按配置跳过。
- WebSocket 选 gorilla/websocket v1.5.3（无传递依赖；握手失败的判断由 `framework/websocket` 按 Spring 的顺序先做，库只负责升级与帧读写）。
- IP 库的读取方式已定：`framework/ip` 自行读取 ip2region v2 XDB（移植 ip2region 2.7.0 的 `Searcher`），不引入依赖。
- 文件存储的客户端已定：S3 用 minio-go v7.4.1（Apache-2.0，S3 协议、SigV4 签名与预签名，MinIO 实跑验收），FTP 用 jlaffaye/ftp v0.2.4（ISC，只有被动模式），SFTP 用 pkg/sftp v1.13.13（BSD-2-Clause）加已有的 golang.org/x/crypto/ssh。
- PostgreSQL 驱动选 `gorm.io/driver/postgres` v1.6.0（MIT，底层 pgx v5，已有依赖），连接经 `pgx/v5/stdlib` 打开以便注册时区编解码。
- Excel 不引入依赖：`framework/excel` 用标准库 `archive/zip`、`encoding/xml` 读写 xlsx（第 9 节）。
- 没有选定的依赖：各 MQ 的 SDK，静态检查工具，浏览器 E2E 工具。按当时任务的实际需要选。
- 集成测试的单独入口用环境变量：依赖 Redis 的包内用例读 `YUDAO_TEST_REDIS_URL`（如 `social/provider` 的 state 存取），`framework/db` 的 `TestWithNamedLock` 读 `YUDAO_TEST_MYSQL_URL`、`YUDAO_TEST_POSTGRES_URL`，`TestWithNamedLockMySQLUnanswered` 读前者（经测试内的 TCP 代理吞掉 `RELEASE_LOCK`、丢弃 `GET_LOCK` 已执行后的回包，核对超时返回、连接丢弃与服务端释放锁；不建表、不写数据；取锁与释放各返回值的处置由 `TestWithNamedLockMySQLOutcomes` 的脚本化驱动覆盖，默认就跑），未设置时跳过，默认 `go test` 不跑、不报告通过；跑时连本轮专用的 Redis、数据库容器（随机密码、127.0.0.1 随机端口），用完删除。

## 13. 与 Java 的差异

第一阶段已实现并经单元测试或 HTTP E2E 验证的差异（响应格式不变）：

- 不实现 Java 的权限、角色、菜单缓存与 OAuth2 客户端缓存，每次查库（`get-permission-info`、带权限码的路由、登录与刷新）。
- `validTenant` 每次查库，不实现 Java `TenantFrameworkServiceImpl` 的 1 分钟缓存：租户停用或过期后立即生效。
- 令牌按 Rust 第 9 节：跨租户刷新返回 400「无效的刷新令牌」（Java 为系统异常），跨租户登出什么都不做；访问令牌以数据库为准，Redis 的 `oauth2_access_token:{token}` 只按 Java 格式写入与删除。
- 登录日志的 `username`、`user_ip` 截到 50 个字符，`user_agent` 截到 512 个字符，`system_users.login_ip` 截到 50 个字符（列宽）；Java 不截断，超长值（例如伪造的超长 `X-Forwarded-For`）交给数据库，MySQL 严格模式下写库失败、登录返回系统异常。合法 IP 不受影响。
- 刷新令牌时用户已停用或删除：返回 400「无效的刷新令牌」，不签发，刷新令牌和已签发的访问令牌保留。Java `refreshAccessToken` 不看用户状态：停用用户照常签发，用户已删除时构建用户信息 NPE、返回系统异常。刷新令牌已过期时与 Java 一致，先删除该组令牌并返回 401（不论用户状态）。
- JSON 请求体上限 32 MiB，超出返回 400「请求体过大，请调整后重试」，在解析之前判断；Java（Spring + Tomcat）对 JSON 体没有同值的限制（`maxPostSize` 只管表单）。
- multipart 解析失败（第 4 节）：Java 在文本字段合计超过 `maxPostSize` 时保留已经加入的字段，过滤器能读到排在前面的 `token`，受保护接口随后返回 400「上传文件过大」；Go 不复刻这种半解析状态，失败时一律没有请求体参数，令牌只放在这种请求体里时返回 401。顶层 Content-Type 是其它 `multipart/*`（如 `multipart/mixed`）时 Java 在 `DispatcherServlet` 阶段仍按部件解析，Go 不解析。Go 过滤器阶段与 `checkMultipart` 用同一个判断（不区分大小写的 `multipart/form-data` 前缀）；Java 过滤器阶段的 Tomcat 参数要求媒体类型去空白、转小写后恰好是 `multipart/form-data`，所以前导空白或 `multipart/form-dataX` 这类变体两边看到的参数不同。编码字的字符集名合法但 JVM 不支持（如 `=?x-unknown?B?YQ==?=`）时 Spring 报错，Go 接受。顶层 Content-Type 的参数用 Go 标准库 `mime.ParseMediaType` 严格解析后取 boundary，不合法即按格式错误；Tomcat `FileUploadBase#getBoundary` 用 `ParameterParser` 宽松解析（`;` 与 `,` 都当分隔符、重复参数取后一个、不校验 token 字符），所以逗号分隔、值冲突的重复 `boundary` 等边角写法 Java 能解析、Go 报格式错误。保留标准库的校验，不模拟 Tomcat 的宽松语法。带 `name` 且 Content-Type 为 `multipart/mixed` 的嵌套部件，Tomcat 展开为同名的多个文件，Go 整个跳过。
- `Content-Disposition` 的 RFC 2231、RFC 2047 解码只支持 UTF-8、ISO-8859-1、US-ASCII，其它字符集（如 GBK）保留原值，Java 能解码；上传文件名同样如此（Spring 对照里 `=?GBK?B?...?=` 解码为中文，Go 保留原值，是 `spring_filename_test.go` 里唯一登记的差异）。Spring 对照中报错的部分无效编码字（Base64 或 QP 不合法），Go 同样按格式错误拒绝；不符合编码字格式的值 Go 按普通字面量处理，Tomcat 的参数解码对其中某些写法可能报错。这些畸形值没有穷尽对照。部件头的行语法按 Go `textproto`，与 Tomcat 不一致的畸形头没有逐一对照。
- 请求头整体读取上限 10 秒；Tomcat 的 `connectionTimeout`（60 秒）按单次读取的空闲时间计算，请求头发送很慢但不停顿的客户端在 Java 上能等更久。请求体与空闲长连接都按 60 秒，与 Tomcat 默认一致（第 4 节）。
- 字符串转整数时认的 Unicode 十进制数字按 Go 内置的 Unicode 版本，Java 17 的 `Character.digit` 用较早的 Unicode 版本；只有新版 Unicode 增加的数字写法可能不同，没有逐个对照。
- 多个字段同时校验失败时按 DTO 字段声明顺序取第一个，同一字段按标签顺序取第一条规则（第 4 节），Java 不保证顺序。
- 验证码的一级挑战与二级票据都用原子的取出并删除（第 8 节），并发校验只签发一张票据、并发登录只有一次通过；Java AJ-Captcha 先读后删，并发下可能多次通过。
- 验证码 `check` 只接受本服务生成的 32 位小写十六进制 token，坐标限制在 310×155 内、按 int64 比较，文字点选的点数必须与挑战一致；不实现 AJ 的请求频率限制（Java 基线未开启）。一次部署只启用一种类型，请求里的 `captchaType` 不参与分发。
- 未实现 mock 登录。
- 非 API 路径带 `visit-tenant-id`、不带 `tenant-id` 且两者不同时按系统异常处理：Java 在没有租户的上下文里查用户角色，租户插件取不到租户编号而抛异常（按源码推断，未实跑；Java 的角色缓存命中时结果可能不同）。

P1-A（System 管理端第一组）的差异：

- 不实现 Java 的部门子树（`dept_children_ids`）、字典、用户角色与角色菜单缓存，每次查库；改角色、菜单、部门后立即生效，不存在缓存未失效的窗口。
- 操作日志在事务提交成功后同步写入（响应返回之前），写入失败只记 ERROR 日志，不影响业务结果；回滚时不写。Java 由 mzt-biz-log 在方法返回后经 `createOperateLogAsync`（`@Async`）写入，外层事务随后回滚时日志可能已经写入。创建租户时的角色、用户日志在整个事务提交后记在新租户下。
- 用户昵称或头像变化时 Java 经 `AdminUserProducer` 发布的 `AdminUserProfileUpdateMessage` 应用事件在 mini 基线里没有监听者，不发布。
- 操作日志写库前按列宽截断：`action`、`extra` 2000 个字符，`request_url` 255，`user_ip` 50，`user_agent` 512。Java `LogRecordServiceImpl` 不截断，超长时异步写库失败、这条日志丢失（业务结果不受影响）。
- 管理接口写入前的查重（第 6 节）在库里已有多条命中时 Go 取第一行继续，Java `selectOne` 抛 `TooManyResultsException` 返回系统异常。登录取用户、公开接口取租户、按 key 读取参数配置值与 Java 一样报错。应用层查重不排除并发写入或直接写库留下的重复（这些列没有唯一索引）。
- 创建接口请求体里的 `id`：Java 经 `BeanUtils.toBean` 或 MapStruct 同名映射带进实体，MyBatis-Plus 自增主键非 null 时写入该列（主键冲突按系统异常）。参数配置、文件配置、通知公告与站内信模板已照写（E2E 覆盖）。部门、岗位、字典类型、字典数据的创建按 `db.AutoID` 照写正数编号，null 与 0 自增，主键冲突（含部门、岗位另一租户已占用的编号）按系统异常，MySQL 8.4 实跑见 `e2e/go/test_system_explicit_id.py`。负数编号同 Java 照写后按系统异常、行保留：基线的 MyBatis 3.5.19、MyBatis-Plus 3.5.18.1（AUTO）、Connector/J 9.7.0 与同样的 JDBC 参数在 MySQL 8.4 上实跑（`output/family-six-system-infra.PUzvG2/go/r5/java-id/`，自动提交，同基线四个创建方法没有事务），`-5` 写入后驱动按 `BIGINT UNSIGNED` 回填生成键 18446744073709551611，MyBatis 取 Long 越界抛 `ExecutorException`（根因 `SQLDataException`），行已提交；HTTP 响应按 `GlobalExceptionHandler` 的兜底为系统异常（由源码推断，未起完整 Java 服务）。Go 写入后由 `db.CheckGeneratedKey` 返回同样的系统异常。PostgreSQL 上 `id-type` 适配为 INPUT、DO 带 `@KeySequence`，插入前无条件取序列值覆盖主键：请求里的正数、负数、重复编号都不生效、照常创建（定时任务同样不再报负数编号），按 MyBatis-Plus 3.5.18.1 `TableInfoHelper#genKeyGenerator` 与 MyBatis 3.5.19 `SelectKeyGenerator` 源码推断（与 Rust 相同，未起 Java 服务实跑），Go 在 PostgreSQL 17 上实跑（`test_system_explicit_id.py` 等）。菜单、角色、用户、租户、套餐的创建仍忽略请求里的 `id`、一律自增，排在后续修订。
- 角色菜单分配、创建与修改租户、修改套餐之间加锁并用 `READ_COMMITTED`（第 7 节），并发时不会留下套餐之外的角色菜单；Java 用默认隔离级别、不加锁，并发下可能留下。单次请求的结果相同。
- 集合字段的 null 成员（第 4 节）：套餐 `menuIds`、角色 `dataScopeDeptIds`、租户 `websites` 含 null 时 Go 按系统异常拒绝、不写库；Java 把 null 写进库（两个 JSON 列之后读到 `[null]`，`websites` 逗号文本里是 `null`）。其余字段与 Java 的结果一致。
- `Set<Long>` 输出与写入顺序不模拟 `HashMap` 同一个桶第 9 个元素时的提前扩容和树化（第 4 节），只有大量编号对容量同余时与 Java 不同，影响 JSON 数组顺序和套餐菜单是否「变化」的判断。

P1-B（参数配置、API 日志）的差异：

- API 日志写入用有界队列（8 个协程、10000 条），满了丢弃；Java 用 Spring 默认的异步线程池（8 个核心线程、无界队列）。停止服务时最多等 10 秒写完队列。
- 错误日志的异常列没有 Java 的异常类与栈元素（第 9 节）：`exception_name` 是 Go 错误或 panic 值的类型，`exception_message`、`exception_root_cause_message` 是「类型简称: 文本」（根因取 `errors.Unwrap` 链；非 error 的 panic 值同样用类型简称），`exception_stack_trace` 是 Go 调用栈（截到 3000 个字符），类名、文件、方法、行号取调用 `web.Fail`（或发生 panic）的业务函数，不是错误产生的位置。前端只展示这些字段。
- LOCAL 存储的上传先完整写入同目录的临时文件（`.upload.{随机}.tmp`，长度固定，写满 255 字节的文件名同样能上传）、关闭后改名替换，写入或改名失败时删掉临时文件、原有内容不变；Java `FileUtil.writeFromStream` 直接截断原文件再写，中断时留下半截内容。读取时只有不存在、某一级不是目录、不是普通文件（目录、命名管道等，按打开后的句柄判断）返回 404，其它错误（如没有权限）按系统异常；Java 用 `File#isFile` 判断，取不到文件状态的情况也当作不存在返回 404。经符号链接走出 `basePath` 的路径由 `os.Root` 拒绝、按系统异常，Java 按规范化后的路径前缀判断、不解析符号链接（没有做对照样本）。
- 删除文件配置后，Go 每次查库建客户端，该配置下文件的下载、删除立即按系统异常，记录保留。Java `FileConfigServiceImpl` 删除时只让 `LoadingCache` 失效，`FileClientFactoryImpl` 不移除已经建好的客户端，所以本进程用过的配置删除后仍能下载、删除，直到重启；本进程没用过的配置取到 null、按系统异常。保留 Go 的行为（`test_deleted_config_fails_immediately`）。
- 文件类型识别（`file/filetype`）的 XML 根元素由手写的序言解析器提取，只近似 JDK 内置 Xerces：UCS-4、EBCDIC 起始的文档一律取不到根元素，GBK、Big5、Shift_JIS、EUC 声明的文档近似解码，差分模糊测试仍有 2 例不一致（根元素之后紧跟非法字节且带 DOCTYPE 内部实体、XML 1.1 加内部实体引用），详见 `filetype.go` 的包注释。合法的 UTF-8 XML 1.0 方面，固定 tika-core 3.3.1 + JDK17 的无名检测与 Go 对四类普通 SVG 实测一致：直接写字面 `xmlns` 两侧都是 `image/svg+xml`；内部子集用 ATTLIST 给默认 `xmlns`、内部实体提供 `xmlns`、只有 `<!DOCTYPE svg>` 加字面 `xmlns` 三类两侧都是 `text/plain`（样本与两侧结果见 `output/opus-go.tv8f3W/p1-b-file-audit/xml-normal-doc.hSCT2s`）。Go 的根元素提取器不展开内部实体，这属于实现范围；上述之外的实体写法没有逐一实跑。这些只涉及畸形、少见编码或少见 DTD 写法的 XML，用例表与上传探针没有差异，保留现有解析范围。
- 访问日志的参数表遍历顺序按 Java `HashMap` 计算，不模拟同一个桶超过 8 个键时的树化；表单与 multipart 字段名的首次出现顺序按 Go 解析得到，查询串的拆分规则按 Go `url.ParseQuery`（第 4 节）。
- 请求体里的浮点数按 Java `Double.toString` 的格式输出最短的十进制；JDK 17 的 `FloatingDecimal` 个别值不是最短（如 `1e23` 输出 `9.999999999999999E22`），这些值与 Java 不同（`javajson` 的 `TestDoubleStringKnownDifference`、`apilog` 的 `TestSanitizeJSONDoubleKnownDifference` 断言 Go 现状）。请求体里的非法 UTF-8 逐字节替换为 U+FFFD，Java 解码器对截断的多字节序列可能只替换一次。
- JSON 请求体超过 32 MiB 时不缓存，访问日志与错误日志里 body 为 null；Java 不限大小，照常解析。
- 有意差异：参数配置的创建与修改（`/infra/config/create`、`/update`）的 API 日志在请求参数里再删除 `value`，文件登记（`/infra/file/create`）再删除 `url`（`apilog.familySanitizeKeys`），访问日志与错误日志都不记。Java 这些接口没有 `@ApiAccessLog(sanitizeKeys)`，会记下不可见配置的值与带预签名查询串、用户信息的登记地址，而查看 API 日志与这些管理权限相互独立。多删的键与处理器元数据分开取（`apilog.FamilySanitizeKeys`）：匹配到路由时按方法与路由模式，认证失败、租户校验等过滤器提前结束、还没有匹配处理器时同样删除；没有匹配到路由（404、405，包括 Go 没有登记的 `/app-api/infra/file/create`）时按规整后的请求路径与规则里的路径比较、不看方法。这些行的模块、操作名与操作类型仍按 Java 为空。其余列与元数据照常。
- 文件登记的 URL 带 `?` 而 Go `url.Parse` 无法解析时（控制字符、不合法的 `%` 转义、端口不是数字、主机含空格、未闭合的 IPv6 方括号等）按系统异常，消息是固定的「文件 URL 无法解析」，不带原地址。Java `HttpUtils#removeUrlQuery` 用 hutool `UrlBuilder` 不抛异常：能被 `java.net.URL` 接受的照常去掉查询串（控制字符与多余的 `%` 编码进路径，主机的空格与端口原样保留），`MalformedURLException` 时退回 `new File(url).toURI()`，把整串（含查询串）拼在工作目录后存为 `file:` 地址。实跑见 `output/go/file-url-probe/`（hutool 5.8.48）。
- 没有 OpenTelemetry：`trace_id` 恒为空串，与 Java 未挂探针时一致。`response_body` 恒为 NULL（基线没有路由开启 `responseEnable`）。

P1-B 文件（第 9 节）的差异：

- FTP 只实现被动模式：`mode` 为 `Active` 时上传、下载、删除、测试上传按系统异常（jlaffaye/ftp 没有主动模式），Java 用 commons-net 照常以主动模式传输。
- FTP、SFTP 每次操作新建一条连接并登录，用完断开，没有 Java 的共享连接与 `reconnectIfTimeout`；结果相同，每次多一次 TCP 与登录（SFTP 还有 SSH 握手）往返。S3 客户端同样按请求新建，不保留连接池以外的状态。
- SFTP 不校验服务器的主机密钥，与 Java 相同（hutool `JschUtil` 把 `StrictHostKeyChecking` 设为 no）：网络上的中间人可以冒充服务器取得密码与文件。只在可信网络里使用，补主机密钥校验需要先在配置里加字段，与 Java 的配置格式不同，暂不做。
- 有意差异：上传接口（`/infra/file/upload`）写 S3 时，SVG、HTML、XML 等可携带脚本的类型带 `Content-Disposition: attachment`，公开桶的直链打开时按附件下载。Java 的流式上传（`upload(InputStream, …)`）不设这个头，只有字节数组上传（测试上传等）设置，所以 Java 公开桶里经上传接口写入的 SVG 直链按对象的类型内联打开（按源码推断，没有用 Java 实跑）。其它类型与私有桶的预签名地址（带 `response-content-disposition`）与 Java 相同。
- S3 的 endpoint 不能带路径（minio-go 的 endpoint 只有主机与端口），带路径、查询串或用户信息时按系统异常；Java 的 `endpointOverride` 对带路径的地址如何处理没有实跑。minio-go 的重试次数限为 3（默认 10，不可达的 endpoint 要等很久），没有对照 AWS SDK for Java v2 的重试次数与退避间隔。
- S3、SFTP 读取不存在的文件按系统异常、FTP 按 404，与 Java 各存储器的行为一致；DB、LOCAL 按 404。
- 不实现 Java 的文件客户端缓存（`LoadingCache`，按编号缓存客户端与主配置），每次查库，改配置、换主配置后立即生效，Java 在缓存刷新前可能沿用旧客户端。
- 设为主配置、单删、批删在事务里先按编号顺序锁住全部未删除的配置行（`lockConfigs`，READ COMMITTED），在锁内判断目标是否存在、是否主配置，三者串行，始终恰好一条主配置。Java `updateFileConfigMaster` 带 `@Transactional`，存在校验在事务内但只是普通读取、不持行锁，随后整表置非主、按编号置主（目标已被并发逻辑删除时更新 0 行、不报错）；`deleteFileConfig`、`deleteFileConfigList` 不带事务，读取并判断主配置后再删除。所以切换时目标被并发删除会让所有配置都不是主配置，删除时目标被并发设为主配置会删掉主配置。事务外的存在性校验照旧先做，错误码与顺序不变；只在并发时结果不同（切换回滚并返回「文件配置不存在」，删除返回主配置不允许删除）。
- DB 存储器的上传在事务外读完内容，再在同一事务里插入内容行与文件记录，登记失败时不留内容行；单删、批删的记录与 DB 内容行在同一事务里逻辑删除。Java 分开提交：登记失败时内容行留在库里，删除时先删内容。LOCAL 的磁盘内容与记录跨资源，不是原子操作：上传先把内容发布到磁盘再登记，登记失败时新内容留在磁盘上（与 Java 相同）；删除在记录的逻辑删除成功后、提交前删磁盘文件，删磁盘失败时记录回滚，提交失败时磁盘文件已删而记录保留。测试上传（`/file-config/test`）照 Java 只写内容、不登记。
- 批删文件先按编号顺序校验全部文件（路径、配置编号、能取得存储器）再删除，任一不通过时什么都不删，返回第一个出错文件的错误（与 Java 逐个删除时遇到的第一个错误相同）；Java 已删掉之前文件的存储内容，记录全部保留。
- 存储配置有多处约束同时不满足时按字段声明顺序取第一条（S3 的七牛域名检查排最后），Java Hibernate Validator 的顺序不固定。
- HEAD 的响应头细节没有对照 Tomcat：Go 由 net/http 丢弃响应体，处理器写出的内容不超过缓冲（2 KiB）时 `Content-Length` 与 GET 相同，更长的不带 `Content-Length`；Tomcat 的 HEAD（Servlet 6 `HttpServlet#doHead` 的无响应体包装）何时给出 `Content-Length` 没有实跑。HEAD 的状态码、权限、`Content-Type`、`Content-Disposition` 等由处理器决定的头与 GET 一致（单元测试与 E2E 覆盖）；文件下载的 HEAD 与 GET 一样会读取存储里的内容。
- multipart 里有多个 `file` 部件时取第一个，Java 数据绑定按多文件处理；单个文件与 Java 相同。
- 下载路径不经过 Spring Security `StrictHttpFirewall`：Java 在进入控制器前拒绝含 `..` 段、`//`、编码的 `/`、`\`、`%`、`;` 等的请求，Go 按解码后的路径校验（多数返回「文件路径不正确」或 404）。没有逐项对照 Java 的拒绝响应。
- `/admin-api/infra/file/{configId}/get`（`get` 之后没有 `/`）不匹配路由，按未匹配路由返回 401；Java 匹配 `/get/**` 后因路径为空返回系统异常。Java 的路径放行不限方法，匿名的 POST、PUT、DELETE 等到达下载路径时 Java 返回 405，Go 只对 GET、HEAD 放行，其它方法按未登录返回 401（`RouteGroup.NoMethod` 不看路径规则）。
- 下载响应的 `Content-Type` 只写识别出的类型，不带 charset；Java 经 Tomcat 输出时是否追加 charset 没有实跑核对。
- 上传路径里的日期按 `YUDAO_TIME_ZONE`，Java 按 JVM 默认时区；两边按同一时区部署时相同。
- 请求里 `config` 的字段值是 JSON 对象或数组、目标字段是字符串时，Go 输出紧凑 JSON；hutool `toString` 在键顺序与数字格式上的边角没有逐一对照（字符串、整数、小数、布尔的转换已按实跑对照）。小数沿用 `Double#toString` 的已知差异（`1e23` 写成 `1.0E+23`，Java 为 `9.999999999999999E+22`）。请求里的 `config` 是普通 Map，经 `encoding/json` 读取，不检查 Jackson `StreamReadConstraints` 的长度与深度上限，Java 超限时按系统异常。

P1-C 通知公告与站内信的差异：

- 逻辑删除照 MyBatis-Plus 3.5.18.1 对 BaseDO 的 `deleteById`、`deleteByIds` 同时写 `updater`、`update_time`（`db.MarkDeletedBy`）：公告与站内信模板已照写（E2E 覆盖）。P1-A 各模块与参数配置、文件配置、文件记录的删除仍只写 `deleted`（`db.MarkDeleted`），这些实体同样继承 BaseDO，排在后续修订。
- 站内信发送按编码取模板时每次查库，不经 Java 的 Redis 缓存（`@Cacheable` `notify_template`）。Java 在模板修改、删除时清空整个缓存，经接口读写的结果相同；直接改库时 Java 在缓存失效前沿用旧模板，Go 立即生效。按编码命中多个未删除的模板时与 Java 一样报错（系统异常）。
- JSON 请求体只有 `javajson.Value` 字段按 Jackson `StreamReadConstraints` 检查读取上限（第 4 节）；其它字段与未知成员经 `encoding/json` 解析，不检查属性名字节数、数字位数、嵌套深度与字符串长度，Jackson 超限时按系统异常，Go 照常处理（嵌套超过 10000 层时 `encoding/json` 报错，同为系统异常）。
- 模板参数里的 Double 与公告、API 日志相同，按最短十进制输出（`1e23` 与 JDK 17 不同，第 13 节上文）；JSON 请求体字符串里落单的代理项（`\ud800` 这类转义）一律读成 U+FFFD（`encoding/json` 与 `javajson` 相同），Java 留下落单的代理项、写库时成为 `?`。
- 站内信模板历史 `params` 列已按 Jackson `List<String>` 读取（数字保留原文、布尔写成 `true`/`false`、null 成员保留，对象与数组按系统异常；只读第一个根值，其后的文本与第二个根值忽略，`JsonUtils` 的 ObjectMapper 不开 `FAIL_ON_TRAILING_TOKENS`）；P1-A 其它 `List<String>` 请求字段（如租户 `websites`）仍经 `encoding/json`，成员是数字、布尔时 Go 按请求参数不正确，Jackson 转成字符串，排在后续修订。

WebSocket 与公告推送的差异：

- 握手失败的判断按 Spring 的顺序先做，之后 gorilla 还要求 `Sec-WebSocket-Key` 是 16 字节的 Base64，不是时 400、无响应体；Tomcat 不校验 Key 的格式，照常升级。
- 非 GET 的 `Allow` 固定为 `GET,CONNECT`，Java 由 `Set.of(GET, CONNECT)` 的迭代顺序决定，各次启动可能不同。HTTP/2 的 CONNECT 握手（RFC 8441）不支持，按非 GET 返回 405。
- 文本消息超过 64 KiB（字节）时由 gorilla 以 1009 关闭、不带原因；64 KiB 之内按解码后的 UTF-16 码元数判断，超过 8192 时与 Tomcat 一样带原因关闭。
- 同一会话的发送：Java `ConcurrentWebSocketSessionDecorator(5000ms, 100KB)` 在另一个发送进行中时先缓冲，缓冲超过 100 KB 或发送超过 5 秒时终止会话；Go 串行写入（后来的发送等待前一个完成），单次写入超过 5 秒或失败时断开，没有缓冲上限。
- 停止服务时 Go 对全部会话发 1001、不带原因；Tomcat 关闭时的关闭码与原因没有实跑。会话编号按 Tomcat 的方式从 0 递增、十六进制，只出现在日志里。Java 每次发送成功按 INFO 记下消息内容，Go 只按 DEBUG 记类型与事件编号，不记内容。
- permessage-deflate 由 gorilla 协商（服务端与客户端都不保留上下文）；Tomcat 的协商参数没有逐项对照，只影响帧的压缩方式。
- 未实现 mock 登录（上文），所以不会出现模拟用户在 `/infra/ws` 上用户类型为 null 的空指针。

Redis 监控的差异：

- INFO 的文本由 go-redis 原样取得后按 `Properties#load` 解析，与 Lettuce 解码后的字符串相同；非法 UTF-8 的替换规则不同（Go 逐字节替换），Redis 的 INFO 是 ASCII，不涉及。
- calls、usec 按 Long#valueOf 只接受 ASCII 数字（Java 的 Character#digit 还接受其它文字的数字）。取不到或不是整数时两边都按系统异常。

数据源配置的差异：

- 连接校验：Java 用 JDBC `DriverManager`，类路径上有哪些驱动就能校验哪些数据库；Go 只编入 MySQL、PostgreSQL 驱动，其它地址（Oracle、SQL Server 等）一律 1_001_007_001。超时 5 秒（Connector/J 默认不限时，pgjdbc 默认 10 秒）。
- JDBC 地址按 `jdbc:类型://主机[:端口][,主机…][/库名][?参数]` 解析，多个主机依次尝试；前缀区分大小写、不去空白，Connector/J 的 `address=(…)` 与带 `用户@` 的主机不支持（未对照 Connector/J 的解析）。MySQL 只转换 `sslMode`、`useSSL`（默认 PREFERRED），go-sql-driver 在明文连接上自动取服务端公钥完成 caching_sha2_password 认证，相当于 `allowPublicKeyRetrieval=true`；其余参数不转换。PostgreSQL 转换 `sslmode`（只写 `ssl=true` 时为 verify-full）、`currentSchema`、`ApplicationName`，库名为空时用用户名；能连上的 PostgreSQL 只实跑过 `sslmode=disable` 与 `currentSchema=public`（`run.sh --db postgresql`）。
- 主库（编号 0）取 `YUDAO_DATABASE_URL` 转写成 `jdbc:mysql://主机:端口/库名`（PostgreSQL 为 `jdbc:postgresql://…`），只保留 `ssl-mode`、`sslmode`、`charset`、`collation`、`timezone`、`application_name` 参数，密码与其它参数不展示；Java 展示主库的原始 JDBC 地址。
- 加密密钥长度不对时 Go 启动失败；Java 在第一次读写加密字段时报错。

代码生成（表定义管理）的差异：

- 表结构读取 MySQL（`information_schema`，对应 MyBatis-Plus Generator 3.5.x 的查询与类型转换）与 PostgreSQL（`pg_catalog`，当前 schema 的普通表与分区表，JDBC 类型名按 pgjdbc 42.7.14 `getColumns`，与 Rust 相同）；PostgreSQL 的对照样本取自 Rust 侧的 Java 实测，Go 在 E2E 里逐项比对，数据源指定其它 `currentSchema` 只在 Rust 侧实跑过。其它数据库与 Java 一样连不上时为系统异常。
- 导入的表结构在事务开始前全部读取，读取失败的错误在该表的位置报出（与 Java 逐张读取时的第一个错误相同）；事务只写本库。连接池为 1 时不会因为在事务里再取主库连接而等待。
- 导入时 `tableNames` 含 null 成员按系统异常拒绝；Java 的 `null` 名称让表名过滤不生效，导入按名称排序后的第一张表。
- 修改请求里 `table` 与 `columns` 的绑定先 `table` 后 `columns`，同时有类型错误时报 `table` 的；Jackson 按文档顺序报第一个。`columns` 的 null 成员按系统异常（按源码推断 Java 在之后的转换或写库时出错，同为系统异常，未实跑）。
- 预览与下载只支持前端 Vue3 Element Plus（20）与模板 ONE（1）、SUB（15）；其它前端、树表、主表（ERP、内嵌）返回 501，在表、字段、子表、关联字段、数据源与主子表 `$` 符号的校验之后。后端生成 Go 而不是 Java，Java 的 `yudao.codegen` 配置按其 `application.yaml` 的取值固定（批量删除开、导入与单元测试关、VO 类型 10），不生成导出 Excel。
- 生成的 Go 类型：Long 为 int64，Integer、Short、Byte 为 int32，Boolean 为 bool（库里 bit），日期时间为 `time.Time`（响应里 LocalDate 为 `web.LocalDate`，照 JavaTimeModule `LocalDateSerializer` 输出 `[年,月,日]`、取值本身的年月日不换时区，固定 Java 在上海与 UTC 都实跑出 `[2000,1,2]`；LocalDateTime、Date 照旧为毫秒时间戳），BigDecimal、Double、Float 为 `json.Number`，集合为 `db.JSONList`；主键固定 int64；非日期字段的 BETWEEN 条件按等于。模型的 `deleted` 只读（`gorm:"column:deleted;->"`）：新增不写、取列默认值（MyBatis-Plus 插入时为 null 的 deleted 按 NOT_NULL 策略不写，同手写模型），过滤与删除经 `db.NotDeleted`、`db.MarkDeletedBy` 写 0/1，MySQL `bit(1)` 与 PostgreSQL `int2` 都接受（修订前按 `db.Bit` 写布尔，PostgreSQL 的 int2 列新增时 pgx 编码失败）。支持边界：`deleted` 列须有默认值 0（同根 SQL 的 `bit(1) DEFAULT b'0'`、`int2 DEFAULT 0`）；NOT NULL 且没有默认值时新增被数据库拒绝（MySQL 严格模式 1364、PostgreSQL 23502），允许 NULL 且没有默认值时新行为 NULL、带 `deleted = 0` 的详情与分页都查不到，两种情况 Java 的 INSERT 同样不写这一列、结果相同（MyBatis-Plus 源码推断，未起 Java 实跑），Go 在两库上实跑（`TestGeneratedDeletedWithoutDefault`）。d11a0e1 之前生成的模型新增时显式写 false，这类自定义表此前能写入；接入的旧模型要重新生成（或把 `Deleted` 改成同样的只读标注），没有默认值的表先补 `DEFAULT 0`（已有 NULL 的行按需改成 0）。LocalDate 的请求字段为 `web.LocalDate`（写库经 `TimePtr` 转回 `time.Time`）：数组照 Jackson `LocalDateDeserializer`，`[年,月,日]` 取服务时区那一天、空数组为 null；错误按 Java 的异常类型分开（`web.localDateArray` 重放 Jackson 读取的记号：首个记号要是整数，月、日各取 `nextIntValue(-1)`，再要求 END_ARRAY）：首个元素不是 JSON 整数（字符串、null、浮点、数组）、读完日之后不是数组结尾（`[2000,1,2,3]`、`[2000,1]`，多一项先于日期校验）是 `MismatchedInputException`，`GlobalExceptionHandler`（9be291b8 第 197–205 行）返回 400「请求参数类型错误:字段路径」；超出 int（`InputCoercionException`）与日期不存在（`[2000,2,30]`，以及月、日位置不是整数而按 -1 的 `[2000,1,null]`）是 `JsonMappingException`，系统异常。逐条对照 Node.js 车道的 Java 探针（`nodejs/src/framework/web/testdata/local-date-java-probe.tsv` 的 DESER 行，`json_localdate_test.go` 的 `TestLocalDateBindErrors` 标了行号）；b2e9481 把这些形状一律按系统异常。详情返回的值可原样提交回去。服务时区跳过整天的历史日期（如 `Pacific/Apia` 的 2011-12-30）没有当地零点，请求体的数组与字符串都按日期不存在（系统异常）而 Java 接受，不挪到相邻的日期（`TestLocalDateWithoutMidnight`，没有起 HTTP 实跑）；分页查询的 DATE 条件（`PropLocalDate`、`PropLocalDateRange`）没有这项校验，会落到相邻日期的零点，未修订。标量里的 JSON 浮点、布尔、对象照 Java 为 400（「Expected array or string」，探针第 22、30、31、66 行）；字符串照 `LocalDateDeserializer` 的字符串分支（`web.localDateString`）：`String.trim` 去掉首尾 U+0020 及以下的字符（全角空格不算）、为空时为 null；第 11 个字符是大写 `T` 的按 ISO 日期时间取日期（秒可省略、小数 0–9 位，24 时、60 秒与数字时区不合法；以 `Z` 结尾的照 `Instant.parse` 在 UTC 取日期，即文本里的日期、不换服务时区），其余按 ISO_LOCAL_DATE（4 位年份、2 月 30 日等不合法）；不合法是 `InvalidFormatException`，返回 400「请求参数类型错误:{去掉空白后的原文}」（同一处理器第 197–200 行取 `getValue()`），结果都是服务时区那一天的零点。探针 DESER 行复制为 `go/internal/framework/web/testdata/local_date_java_probe.tsv`（Node.js 车道 c5323d9），`TestLocalDateStringMatchesJava` 在上海与 UTC 逐行对照 81 行，E2E `test_infra_codegen_generated.py` 的 HTTP 用例覆盖 `Z`、带空白的 T 输入、全空白、整数与四种 400。保留的差异：JSON 整数 Java 为纪元日（`10958` 为 2000-01-02，`946742400000` 超出范围为系统异常），Go 仍按毫秒时间戳取服务时区的那一天（同 LocalDateTime 的线格式，管理端以外的调用方可能按毫秒提交）；带符号的年份（`-0001-01-01`、`+12000-01-02`）Java 接受，超出 MySQL DATE 的范围，Go 按系统异常。2cd1251 及之前字符串与整数沿用 LocalDateTime 的入口：整数串按毫秒、`2000-01-02 00:00:00` 与 `2000/01/02` 被接受，不合法的字符串为系统异常，带 `Z` 的换到服务时区再取日期（上海的 `2000-01-02T23:00:00Z` 存成 01-03），且不截到零点（时刻带小数时 MySQL 写 DATE 可能进位）。修订前（385f54d）数组请求为系统异常；响应格式不变（已在 385f54d 验收）。生成的新增照写请求里的编号（PostgreSQL 由序列覆盖，同手写），MySQL 上负数编号写入后经 `db.CheckGeneratedKey` 按系统异常、行保留：Java `serviceImpl.vm` 单表的 create 为 `BeanUtils.toBean` + `mapper.insert`、没有事务，DO 为 `@TableId`（MySQL 适配为 AUTO），与部门等手写创建同一条路径（负数回填生成键越界的实跑见下文「创建接口请求体里的 `id`」）；修订前生成的代码直接返回负数编号并成功。
- 生成的分页查询里 DATE 列（LocalDate）的条件照 `pageReqVO.vm` 的字段类型与注解（修订前 BETWEEN 按 `LocalDateTime[]` 绑定、纯日期报 400 而带 `T` 的能查，其余条件按文本原样比较、带空格与 `T` 的写法不报错）：BETWEEN 为带 `@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")` 的 `LocalDate[]`（`web.QueryBinder#LocalDateRange`），元素先按严格的 `yyyy-MM-dd HH:mm:ss` 取日期、再回退 ISO `yyyy-MM-dd`，带 `T` 的为 400「请求参数不正确:Failed to convert …」；单个值按 `,` 拆分、各段 trim，多个值逐个转换不拆分，`name[0]`、`name[1]` 再逐个覆盖，三种写法报错的源类型、属性名与值同 Spring；多个值里有一个带注解转换失败时，Spring 的 `TypeConverterDelegate` 回退为逐元素按不带注解的 LocalDate 转换，报回退中第一个失败的值（`2000-01-02&bad` 报 `bad`，`2000-01-02 00:00:00&bad` 报前一个，b587b27 一律报首值），Go 只认 ISO、回退不会成功（en-US 的 `1/2/00&2000-01-03` Java 成功，归入下面的本地化格式差异）；mapper 的 `betweenIfPresent` 只有一端时为 `>=` 或 `<=`。`=`、`!=`、`>`、`>=`、`<`、`<=` 为不带注解的 `LocalDate`（`QueryBinder#LocalDate`），只认 `yyyy-MM-dd`，带空格或 `T` 的日期时间为 400，多个值取第一个。取值为服务时区那一天的零点，与新增写库同一个取值（时区跳过整天的边界同上）。LIKE 按文本绑定、对列的文本形式（`yyyy-MM-dd`，DATETIME 为 `yyyy-MM-dd HH:mm:ss`）包含匹配（`db.LikeTextIfPresent`）：PostgreSQL 没有 date、timestamp 到 text 的隐式转换，先 `CAST(列 AS TEXT)`（b587b27 及之前生成的 `列 LIKE ?` 在 PostgreSQL 报 `operator does not exist: date ~~ unknown`（42883），系统异常；MySQL 一直可用）；固定 Java 的 `mapper.vm` 对 LIKE 调 `likeIfPresent(SFunction, String)`，传 LocalDate、LocalDateTime 编译不过，没有 Java 结果，两库只各自实测（`test_date_query_like`；DATETIME 列走同一个函数，没有实跑）；数字、布尔列的 LIKE 在 PostgreSQL 同样没有隐式转换，未修订、未实跑。固定 Java 的 `pageReqVO.vm` 只在有 LocalDateTime 条件时导入时间类、从不导入 `java.time.LocalDate`，有 DATE 查询条件时生成的 Java 分页 VO 本身编译不过；Java 对照是按模板声明的类型与注解补齐导入后的 Spring 6.2.19 实跑（Node.js 车道 d3630c9 的探针 `output/family-six-system-infra.PUzvG2/nodejs/codegen-date-query/`，结果复制为 `web/testdata/date_query_java_probe.tsv`；`TestLocalDateQueryMatchesJava` 对三种 Accept-Language 的 EQ 111 行、BETWEEN 108 行逐条比较业务码、文案与取值；BETWEEN 后 60 行为 Go r17 在同一探针上追加的多个同名值与下标用例，`output/family-six-system-infra.PUzvG2/go/r17/java-date-probe/`）。`test_infra_codegen_generated.py` 的 `test_date_query_eq`、`test_date_query_between`、`test_date_query_like` 在本轮库上把查询条件改成 `=`、BETWEEN、LIKE，两种主键、上海与 UTC 下经生成 handler 的 HTTP 核对纯日期、带空格、带 `T` 等写法的业务码与结果集（按 id 倒序，另一个租户同日期的行不出现）。与 Java 的差异：Spring 不带注解的 LocalDate 先按随 Accept-Language 变化的 SHORT 风格解析（不带语言头与 en-US 时 `1/2/00`、zh-CN 时 `2000/1/2` 也能命中），Go 只认 ISO、报 400；带符号或超过 4 位的年份（`+12000-01-02`、`-0001-01-01`）Go 报 400；`!name`、`_name` 字段标记与非数组属性上的 `name[0]`（Java 系统异常）等 DataBinder 通用写法，Go 的查询绑定按没有这个参数处理；BETWEEN 只读下标 0、1（Java 还转换校验 `name[2]` 起的元素）。非 BETWEEN 的 LocalDateTime（datetime 列）在 `pageReqVO.vm` 同样是不带注解的字段（ISO 写法），Go 生成物仍按文本原样比较，未修订、未对照。
- 模板里的 Velocity 写法按本次用到的情况移植：大小写转换用 Go 的 Unicode 映射（Java 按默认区域）；字典类型为 null 按空串；`#set` 赋 null 时保留旧值的行为没有模拟（56 组对照未出现差异）。
- 预览的 SQL、Vue、TS 与 Java 逐字节一致，ZIP 的压缩字节、时间戳与 Java 不同。

地区与 IP 的差异：

- 用户 App 的地区树 `/app-api/system/area/tree`（Java `AppAreaController`，`@PermitAll`）首版不登记，按未匹配路由处理（匿名 401、已登录 404）。
- IP 的校验与查找按 ip2region 2.7.0 `Searcher#checkIP`、`search` 移植，输入按 Java `String#trim` 与 JDK 17 `Integer#parseInt`（BMP 的 37 段十进制数字），196 条输入与 Java 9be291b8 库级实跑逐条一致（`internal/framework/ip/testdata`），未经 Java 服务的 HTTP 层对照。只有 IPv4 的 v2 XDB，IPv6 按不合法处理，与 Java 相同按系统异常；错误日志的异常类名与文案按 Go 的错误记录。
- 查到的地区编号不在 `area.csv` 时返回「未知」，与 Java 相同；内嵌的这份 XDB 的全部区域都在 `area.csv` 里，实际不会出现。

短信的差异：

- 不实现 Java 的渠道客户端缓存与模板、渠道的本地缓存：每次查库、每次新建客户端，改配置立即生效。
- 渠道请求用独立的 HTTP 客户端：连接 10 秒、整体 30 秒超时，不跟随重定向（Hutool 默认不设超时）；传输失败只返回固定的阶段文案（不带请求地址与底层错误链），模板校验时这段文案进 1_002_012_002 的原因，Java 是 Hutool 异常的根因消息。响应体与回调报文只按严格 JSON 解析（Hutool 还接受单引号、无引号键、尾逗号与 XML），响应体按 UTF-8 解码、上限 8 MiB；字符串转数字不接受千分位与指数写法；HashMap 的红黑树桶不模拟（模板参数碰不到）；空指针等 JDK 异常文案按 JDK 17 的写法重建，未逐条实测。
- 照 Java 保留、与真实渠道可能不符的写法：钉钉的 `sign` 不做 URL 编码；七牛云模板查询把模板编号原样拼进路径；腾讯云模板查询的响应带 `Error` 时同 Java 按空指针处理。
- 验证码范围默认 100000～999999；Java `application.yaml` 配的是 9999～9999（为了测试方便），可用 `YUDAO_SMS_CODE_BEGIN`、`YUDAO_SMS_CODE_END` 改成相同的值。启动时要求 0 ≤ 起始 ≤ 结束 ≤ 999999（`system_sms_code.code` 在 MySQL、PostgreSQL 都是 varchar(6)）；Java 不校验，起始大于结束时发送报 IllegalArgumentException，超过 6 位时写库失败。其余验证码参数固定为 Java 的默认值，不可配置（当日条数 10 在 `today_index` 的 tinyint/int2 之内）。
- 验证码绑定签发租户：`system_sms_code.tenant_id` 写入请求的租户（Java `SmsCodeDO` 为 `@TenantIgnore`，此列恒为 0，同一手机号在 A 租户收到的验证码可在 B 租户登录或找回密码）。租户不一致时报 1_002_014_000，不占错误次数、不认领；`tenant_id` 为 0 的旧行在任何租户都不通过，升级时未用的验证码需重新获取；与 Java 共用一个库时，Java 发出的验证码 Go 不认，Go 发出的 Java 仍认。发送间隔、每日条数仍按手机号跨租户计算，IP 额度不变。忽略租户的上下文签发与使用都报系统异常（认证接口不会出现）。与 Rust 的做法一致。
- 同一手机号并发签发只有一个成功、其余报发送过快（Java 先查最新一条再插入，并发时都通过，当日序号重复）。串行用数据库命名锁（MySQL `GET_LOCK`、PostgreSQL 事务级 advisory 锁，第 9 节），Java 没有对应的锁；各语言的锁名未对齐，同一库上混跑多种实现时互不串行。
- PostgreSQL 的 OAuth2 令牌序列：Java 9be291b 的 `OAuth2RefreshTokenDO` 与 `OAuth2AccessTokenDO` 都是 `@KeySequence("system_oauth2_access_token_seq")`，Go 照此让刷新令牌取访问令牌序列（`db.sequenceOverrides`）；修订前按表名取 `system_oauth2_refresh_token_seq`，从 Java 切换过来时下一个刷新令牌编号与 Java 已写的主键冲突（23505 `pk_system_oauth2_refresh_token`，登录整笔回滚）。修订前的 Go 已写过刷新令牌的库，刷新令牌编号可能超过访问令牌序列，部署修订版前在停服或无签发时执行一次（服务启动时不改库，根 SQL 不改）：
  `SELECT setval('system_oauth2_access_token_seq', GREATEST(s.last_value, t.high), s.is_called OR t.high >= s.last_value) FROM system_oauth2_access_token_seq s, (SELECT GREATEST((SELECT COALESCE(MAX(id), 0) FROM system_oauth2_refresh_token), (SELECT COALESCE(MAX(id), 0) FROM system_oauth2_access_token)) AS high) t;`
  只在两张表的最大编号已达到序列的下一个可用号（已取过号为 `last_value + 1`，从未取号即 `is_called = false` 时为 `last_value`）时把序列推到该编号（下一个为最大编号 + 1），否则保持原值与 `is_called`：Java 写入的库不变，空库与从未取号的序列（新库为 1/false，下一个是 1）不会被改成已调用；重复执行结果相同，只前移、不回退。两参数的 `setval` 会把从未取号的序列改成已调用，下一个号多跳一位（不冲突），所以用三参数。`system_oauth2_refresh_token_seq` 之后不再使用。执行窗口要覆盖同库所有签发令牌的进程（含 Java 与其它实现），执行后再启动修订版；回切到修订前的 Go 时，停写期间先把 `system_oauth2_refresh_token_seq` 用同样的三参数 `setval` 推到两表最大编号之后，否则旧版按旧序列取号会撞上修订版写入的刷新令牌。序列设了 CACHE 大于 1 时，已连接会话缓存的号段在 `setval` 后仍会发出，须旧连接全部断开后再恢复签发（默认 CACHE 1，大于 1 未实测）。MySQL 两张表各自自增，不受影响。验收在 `e2e/go/test_oauth2_token_sequence.py`。
- 短信日志不存认证验证码：新写的日志正文与参数是 `******`；管理端读出认证场景模板的日志时把参数里的 `code` 与正文里出现的该值换成 `******`（库里 Java 写入的旧日志），非认证模板原样。API 访问日志与错误日志不记 `sms-login`、`reset-password` 的 `code`（`apilog.familySanitizeKeys`），手机号照记。
- 回调只更新该渠道发出的日志（日志编号与流水号都限定渠道编码），Java 一个渠道的回调可以改写其它渠道的日志。日志的渠道编码取实际渠道，Java 取模板上冗余的渠道编码（渠道改编码后两者不同）。回调仍不验签：各家的验签要额外的配置（如回调密钥），按厂商能力另定，不凭空加参数导致正常回执失联。
- 华为云回调表单里不完整的 UTF-8 百分号序列（如 `%E8%8A`）按 Java 解成一个 U+FFFD（此前逐字节各一个）。
- 待复核、未改：`create_ip` 列宽 15 放不下 IPv6，Java 同样写库失败；`X-Forwarded-For` 取值与代理部署边界未与 Java 对照，不改线格式。
- 匿名找回密码不写「重置用户密码」操作日志：Java 异步写入时 `user_id` 为 null，违反 NOT NULL 而丢失，Go 直接跳过（`operatelog.Dispatch` 对匿名请求一律不写）。

邮件的差异：

- 不实现 Java 的 `mail_account`、`mail_template` 缓存：每次查库，修改立即生效。
- 每步限时（Java `mail.smtp.timeout` 是单次读超时、连接不限时，`timeout` 为 0 时不限制），整次发送另有 10 分钟上限（Java 没有），QUIT 最多等 5 秒；停止服务超过 10 秒时取消仍在进行的发送；TLS 校验证书链与主机名（JavaMail 默认不校验主机名），系统信任库。
- `send_exception` 只记「SMTP 阶段 + 归一化原因 + 数值应答码」，如 `SMTP 投递失败：服务器永久拒绝，应答码 550`、`SMTP 连接失败：服务器拒绝连接`、`SMTP 投递超时（3000 毫秒）`、`SMTP 认证失败：服务器对 PLAIN 认证要求继续应答`，不含服务端回复原文（Java 为根因异常类名与消息，如 `AuthenticationFailedException: No authentication mechanisms supported by both server and client`）。只实现 LOGIN、PLAIN 两种认证（JavaMail 还有 DIGEST-MD5、NTLM、XOAUTH2）。PLAIN 被要求继续应答时 Go 经 `net/smtp` 回 `*` 取消后 QUIT，Java 直接断开连接，两者都不投递。EHLO 的扩展名按服务端原样的大写匹配（`net/smtp` 不折叠大小写；JavaMail 折叠，服务端写成小写 `auth` 时 Java 照常认证，Go 视为没有声明，实跑 `lower_auth`）。
- `Message-ID` 为 `<32 位十六进制@本机名>`（JavaMail 为 `<哈希.序号.毫秒@本机名>`，本机实跑本机名为 localhost）；本机名不是字母、数字、`-`、`.` 或总长超过 255 时用 localhost。MIME 结构（multipart/mixed 里一段 Base64 的 UTF-8 HTML，Java 对 ASCII 正文用 7bit）与编码字不逐字节对照 JavaMail：编码字一律 B 编码（Java 在 ASCII 占多数时用 Q 编码，编码字的切分也不同），折行位置按 Java 的规则（To、Cc、ASCII 主题与纯中文发件人名称与 Java 实跑逐字节相同）。没有名称时 From 只有邮箱（同 Java）。发件人名称直接与账号邮箱组成地址（Hutool 先拼成 `名称 <邮箱>` 再解析，名称含 `<`、`,` 等字符时结果不同）。
- 正文的 Jsoup 处理（`jsoup.go`）与 Jsoup 1.24.1 实跑逐字节一致：`jsoup_test.go` 固定 8743 条（手选 2743 条含全部 2125 个 HTML5 实体名、超深嵌套与超长文本，种子 20260722 的随机 4000 条与变异 2000 条，`testdata/jsoup_cases.tsv.gz`），另用种子 4242、777 各跑过 9 万、4 万条未入库的语料也全部一致（`JSOUP_EXTRA_CASES` 可复跑）。唯一已知差异：非法 UTF-8 字节 Go 原样保留，Java 为 U+FFFD；正文来自 JSON 解码，请求里不会出现。

社交登录与 OAuth2 管理端的差异（安全相关的几条与 Rust 一致）：

- 不保存可复用的授权材料：`system_social_user` 的 `token` 为 NULL、`code` 为空串、`state` 为 NULL，`raw_token_info` 去掉令牌字段；Java 原样保存令牌、授权码与 state，并在 `authSocialUser` 里先按 type + code + state 查库复用社交用户。Go 用 Redis 接续记录代替这条查库：未绑定的社交登录留下 10 分钟、只能取用一次的记录（键里只有授权码与 state 的摘要），随后带同一 code、state 的账号密码登录取用它，不再请求平台；社交客户端的凭据在两步之间被改动时报「社交平台配置已变更，请重新授权」。个人中心绑定不取用接续记录。管理端详情与分页的 `token`、`code`、`state` 为 null，原始数据去掉凭据字段（库里 Java 写入的旧数据同样处理）。
- state 一次性且绑定上下文：Java JustAuth 只检查 state 是否存在、不删除，任何租户与客户端都能复用；Go 的 state 绑定租户、用户类型、平台与社交客户端编号，比较一致才原子删除，不一致时不通过也不消耗，同一 state 第二次使用报 `Illegal state`。
- 授权码与 state 限 256 个字符（登录、社交登录、绑定，按请求参数不正确返回）；Java 不限制，超长值写库时失败。
- 平台返回错误时只给本地文案与平台错误码（如「社交平台返回错误（错误码 invalidAuthCode） [DINGTALK_V2]」），网络错误与非 JSON 响应给固定文案；Java 的 JustAuth 把平台的 message 原文放进 1_002_018_000。平台请求不跟随重定向、不走 `HTTP(S)_PROXY`。
- 绑定时在事务里锁定被绑定的用户，用户不存在或已停用时报 1_002_003_003、1_002_003_006；Java 不校验用户。账号密码登录的绑定在密码与状态校验之后，绑定失败时不签发令牌、不记成功日志（同 Java）。
- 社交登录、绑定的 API 日志不记 `code`、`state`、`socialCode`、`socialState`，社交客户端与 OAuth2 客户端的写入不记密钥，批量删除令牌不记 `accessTokens`（`apilog.familySanitizeKeys`，与 P1-B 的有意差异同一机制）。
- 社交用户的昵称、头像超过列宽（32、255）时按字符截断；Java 写库失败。
- OAuth2 客户端与社交客户端每次查库，不实现 Java 的客户端缓存，修改立即生效。

SSE 的差异：

- 客户端断开时 Go 由请求上下文立即得知并移除连接；Java 要等下一次写出（业务消息或心跳）失败才移除。每次写出设发送超时时间（默认 3 秒）的写截止时间，超时按写出失败移除；Java 的写出阻塞到 Tomcat 的套接字超时，期间其它发送等锁、按跳过计数。
- 只登记 GET：Spring 的 `@GetMapping` 同样接受 HEAD（建立一条收不到响应体的连接），Go 对 HEAD 按方法不匹配处理（已登录 405、匿名 401）。
- `yudao.sse.path`、`sender-type` 不可配置（固定 `/infra/sse`、local）。时长环境变量用 Go 的写法（`25s`、`500ms`）或毫秒整数，不接受 Spring 的 `PT25S`、`1d`。
- 连接建立时 Java 先把 connected 事件写进缓冲再注册、注册失败时丢弃；Go 先注册、持发送锁写出响应头与 connected，注册之后到达的消息排在其后，顺序与 Java 相同。

定时任务的差异（本地模式，第 9 节）：

- 启动时只调度处理器已登记的开启任务，未登记的跳过并记警告（与 Rust 相同）。Java 启动只恢复 Quartz 存储（`qrtz_*`）里已有的任务，全新的库什么都不跑；根 SQL 的 `infra_job` 有四个开启的其它模块任务（每 5 秒的 `ai2IndexJob` 等），照 `infra_job` 全部调度会不断写失败日志。「同步」与单个任务的创建、修改、改状态照 Java 调度未登记的处理器，到点写失败日志（结果 `NoSuchBeanDefinitionException: No bean named '…' available`，同 Java 的根因信息）。
- 修改时处理器名改成其它未删除任务在用的名字报 1_001_001_001（与 Rust 相同）。Java 不校验，Quartz 仍按旧的 JobKey 执行旧处理器；Go 按任务编号调度、执行新处理器。
- Cron 到点时同一处理器仍在执行（含重试等待）则跳过本次并记日志；Java `@DisallowConcurrentExecution` 让触发器阻塞，处理器结束后按 Quartz 的错过策略决定是否补一次。手动触发两边都排队。
- `get_next_times` 的 `count` 上限 10000，超过按系统异常；Java 不设上限（很大的值会长时间计算并占用内存）。负数同 Java 为系统异常。
- 处理器内部出错时，执行日志的结果取 `errors.Unwrap` 链最内层错误的文本（包装的上下文与完整链只进运行日志）；Java `getRootCauseMessage` 是根因异常的「类简称: 信息」，Go 的错误没有对应的类名。未登记处理器的文案（`NoSuchBeanDefinitionException: …`）照 Java 重建。
- 停止服务时先停止接受触发、再排空 HTTP，顺序同 Spring（第 9 节）。等执行中的处理器至多 10 秒，到期取消处理器的 ctx，再至多等 3 秒，之后不再等待、不再写执行日志；停止开始后已到点而尚未写日志的触发不再执行（Quartz 已交给线程池的触发照常执行，未实跑），重试等待随之结束（Java 的 `refireImmediately` 在工作线程里继续，未实跑）。Java 一侧的停止顺序由字节码中的阶段值与 Spring 的 `DefaultLifecycleProcessor` 规则推断，没有起完整 Java 服务对照 SIGTERM。固定 Java 的 `application-dev.yaml`、`application-local.yaml` 都配了 `spring.quartz.wait-for-jobs-to-complete-on-shutdown: true`（Spring 默认 false），关闭时一直等到执行中的任务结束，没有时限；local 默认还排除了 `QuartzAutoConfiguration`，不开启调度（接口报「定时任务 - 已禁用」）。
- 创建、修改的第一次触发在写库之前计算，Java 在插入或更新之后、提交之前计算：两者相差一条写库语句的耗时。恰在这段时间里到点的最后一次触发，Go 照常触发一次，Java 按「不再触发」回滚、报系统异常（由源码推断，未实跑）。写库阻塞期间到点的触发两边都在提交后触发一次（Go 实跑见 `test_infra_job.py`）。暂停后恢复（`update-status` 改为开启）时 Go 从当前时刻起算，Java `resumeJob` 对暂停期间错过的触发按 misfire 策略补一次（未改，未实跑）。
- 创建任务时请求里的负数编号：Java `createJob` 有事务（`@Transactional(rollbackFor = Exception.class)`），插入后回填生成键越界的 `ExecutorException`（同部门等创建，r5 实跑）随之回滚、不留行，HTTP 为系统异常；Go 在写库之前返回同样文本的系统异常、不写库（Java 的回滚由源码推断，未起 Java 服务实跑）。表达式不再触发与负数编号同时出现时，两边都先报负数编号（Java 先插入、再加入 Quartz）。
- 执行日志分页的 `beginTime`、`endTime` 按 Spring 6.2.19 `DataBinder` 实跑（`output/family-six-system-infra.PUzvG2/go/r7/date-probe/`，43 条，`web/testdata/datetime_format_probe.tsv`，`TestPropTimeMatchesSpring` 逐条对照值与错误文案）：全是 `Character.isWhitespace` 空白（含全角空格，不含不间断空格、U+0085、U+FEFF）的为 null；有文本时不去首尾空白，带空白的为类型错误；主格式 `yyyy-MM-dd HH:mm:ss` 严格（不接受小数秒、单个数字的月日时、2 月 30 日），失败时回退 ISO `LocalDateTime.parse`（`T` 不区分大小写，秒可省略，小数 1–9 位）；多个值取第一个。差异只有一条：ISO 回退接受带 `+` 的 5 位以上年份（如 `+12026-01-02T03:04`），超出 MySQL `datetime` 的范围，Go 按类型错误。其它模块的 `PropTimeRange`（时间范围）共用同一个严格的解析，但仍按自己的规则去首尾空白，没有逐条对照 Spring。
- 修改时 `handlerParam` 为 null：Java 的 `updateById` 跳过 null、库里保留原参数，但 `SchedulerManager#updateJob` 把请求里的 null 写进新 Cron 触发器，之后 Cron 执行读到 null，「执行一次」与「同步」仍读库里的原参数。Go 只以库为准，Cron 与手动执行都用库里的原参数。创建时参数为 null 两边相同（库与触发器都是 null）；空串照常写入。
- 同一处理器名的并发创建：Java 先查重再插入，两个请求都通过查重时后到的在 Quartz 加入调度（JobKey 即处理器名）时抛 `ObjectAlreadyExistsException`、整体回滚为系统异常，未并发时为 1_001_001_001。Go 在进程内串行，后到的都是 1_001_001_001，库里同样只留一个有效任务。修改改名时 Go 用同一约束（Java 不校验，见上）。
- 暂停不取消排队中的「执行一次」：Go 仍在处理器空闲后执行；按 Quartz 源码，`pauseJob` 同时暂停该任务尚未触发的手动触发器，恢复后才执行（未实跑）。删除两边都取消。
- Cron 自然耗尽（之后没有触发时间）后 Go 移出调度，之后修改、重新开启按新的表达式调度；按 Quartz 源码，Java 的触发器完成后连同非持久的任务一起移除，之后 `rescheduleJob` 找不到旧触发器时不调度、`resumeJob` 什么也不做，要「同步」才恢复（未实跑）。
- 表达式展开合计超过 2^20 次迭代（如年份 `1970-2147483647`，或上千段逗号分隔的大范围）时报 CRON 表达式不正确；Java 在单段过大的输入上耗尽内存或不终止（实测 256 MB 堆下 OOM），段数多而每段不大的长列表 Java 照常解析（耗时随段数增长），Go 同样拒绝（未逐条实跑 Java；合计 2^20 以内的照常解析，如 1000 段 `1970-2999`）。表达式超过 64 KiB（字节）时 Go 不解析、报 CRON 表达式不正确；Java 不限长度，能解析的照常往下走，再因 `cron_expression` 列为 varchar(32) 写库失败、按系统异常返回（由源码与表结构推断，未实跑）。年份大于约 2.92 亿时 Java 的毫秒数 long 溢出、结果取决于回绕，Go 一律视为不再触发（实测样本都与 Java 相同）。
- `demoJob` 各租户按编号升序依次执行（Java `parallelStream` 并行），结果的键顺序按依次放入后的 `ConcurrentHashMap` 遍历顺序；Java 桶内顺序随并行写入的先后变化。
- Cron 的时区换算用 Go 读取的时区库。Africa/Casablanca 的未来日期本机时区库（macOS 与 Go 自带的 `zoneinfo.zip`）与 JDK 17.0.17 的 tzdata 相差一小时，服务时区设为该时区时触发时刻随时区库；默认的 Asia/Shanghai 不受影响。

PostgreSQL 的差异与登记：

- 用根 SQL 原样初始化 PostgreSQL 后，`system_tenant_seq` 从 167 开始，而种子 `system_role` 已有 `tenant_id` 为 167～172 的「租户管理员」角色：第一次经接口新建的租户取到 167 时报 1_002_002_001，直到序列越过 172（与 Rust 第 13 节相同的登记；Java 同一脚本用同一序列，按源码推断同样如此）。根 SQL 不改；`e2e/go/run.sh --db postgresql` 导入后把该序列推过已用的最大租户编号，部署时可同样处理。
- 代码生成的菜单 SQL 照 Java 模板：PostgreSQL 分支按 `lastval()` 取菜单编号，要求 `system_menu.id` 默认取 `system_menu_seq`；根 SQL 的表没有默认值，原样执行会因 `id` 为 null 失败（Java 相同）。
- `timestamp` 存到微秒：按秒给出的时间范围（如 `createTime[1]` 与创建时刻同一秒）在 PostgreSQL 上查不到同一秒内稍后写入的行，MySQL `datetime` 只到秒时能查到；Java 在两种库上相同。

Excel 的差异（第 9 节）：

- 只读取 xlsx。xls（BIFF）与 CSV 按系统异常拒绝（`framework/excel.ErrUnsupportedFormat`）；Java 的 Fesod 按内容识别，三种都能读。
- 字典列每次导出、导入按请求查库（同一请求内复用），不实现 Java `DictFrameworkUtils` 的 1 分钟缓存：改字典后立即生效。
- 导出的工作簿在内存里生成后一次写出；Java 边生成边写响应流。数据量很大时 Go 占用更多内存。
- 列宽按 Fesod 的同一规则计算并写成 `<col width>`，表头与日期的样式按 Fesod 默认值手写，没有与 POI 生成的 xlsx 逐字节对照（单元格类型、取值、表头文本与工作表名由 E2E 解析验证）。
- 用户导入缺少 `file` 部件时返回 400「请求参数缺失:file」（与 Rust 相同）；Java 的 `MissingServletRequestPartException` 没有对应的处理器，按系统异常返回。
- 用户导入时按数据权限查不到、但租户内已有同名账号：记为「用户账号已经存在」（与 Rust 相同）；Java `selectByUsername` 受数据权限约束，查不到就再插入一个同名账号。
- 导入的校验失败原因字段按 `UserSaveReqVO` 声明顺序、同字段按规则顺序拼接（与 Rust 相同）；Java 的 `ConstraintViolationException` 按 `HashSet` 遍历，顺序不确定。
- 导入更新是否「匹配到行」按事务内加锁的查询判断（MySQL 驱动返回变化的行数），与 Java 的匹配行数语义相同。

下面是已确认、尚未涉及接口的做法：

- 调度默认只运行一个实例。集群模式按第 9 节认领，同一计划时刻至多认领一次，同一租约内的重试可能让处理器执行多次。两种模式都不补跑停机期间错过的触发（集群模式只在宽限内接受迟到的候选），Java 默认补跑一次。
