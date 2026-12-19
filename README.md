<p align="center">
 <img src="https://img.shields.io/badge/Rust-1.100-blue.svg" alt="Downloads">
 <img src="https://img.shields.io/badge/Go-1.27-blue.svg" alt="Downloads">
 <img src="https://img.shields.io/badge/Node.js-24-blue.svg" alt="Downloads">
 <img src="https://img.shields.io/badge/Python-3.12-blue.svg" alt="Downloads">
 <img src="https://img.shields.io/badge/.NET-10-blue.svg" alt="Downloads">
 <img src="https://img.shields.io/badge/PHP-8.4-blue.svg" alt="Downloads">
 <img src="https://img.shields.io/badge/Vue-3.2-blue.svg" alt="Downloads">
 <img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="Downloads" />
</p>

**严肃声明：现在、未来都不会有商业版本，所有代码全部开源!！**

**「我喜欢写代码，乐此不疲」**  
**「我喜欢做开源，以此为乐」**

我 🐶 在上海艰苦奋斗，早中晚在 top3 大厂认真搬砖，夜里为开源做贡献。

如果这个项目让你有所收获，记得 Star 关注哦，这对我是非常不错的鼓励与支持。

## 🐶 新手必读

* 演示地址【Vue3 + element-plus】：<http://dashboard-vue3.yudao.iocoder.cn>
* 演示地址【Vue3 + vben(ant-design-vue)】：<http://dashboard-vben.yudao.iocoder.cn>
* 演示地址【Vue2 + element-ui】：<http://dashboard.yudao.iocoder.cn>
* 启动文档：各语言目录 `AGENTS.md` 的「验收命令」一节，语言入口见 [技术栈](#-技术栈)
* 视频教程（芋道 Java 版）：<https://doc.iocoder.cn/video/>

## 🐰 技术栈

|      | [Java（参考）](https://gitee.com/zhijiantianya/ruoyi-vue-pro) | [Rust](rust/)     | [Go](go/)       | [Node.js](nodejs/)  | [Python](python/)   | [.NET](dotnet/)     | [PHP](php/)       |
|------|---------------------|-------------------|-----------------|---------------------|---------------------|---------------------|-------------------|
| 支持情况 | ✅                   | ✅                 | ✅               | ✅                   | ✅                   | ✅                   | ✅                 |
| MVC  | Spring MVC          | Axum              | Gin             | NestJS + Express    | FastAPI             | ASP.NET Core        | ThinkPHP          |
| ORM  | MyBatis Plus        | SeaORM            | GORM            | TypeORM             | SQLAlchemy          | SqlSugar            | ThinkORM          |
| 数据库  | MySQL、PostgreSQL、Oracle、SQL Server 等 | MySQL、PostgreSQL  | MySQL           | MySQL               | MySQL               | MySQL               | MySQL             |
| Redis | Redisson            | redis-rs          | go-redis        | node-redis          | redis-py            | StackExchange.Redis | phpredis          |
| 定时任务 | Quartz              | croner + 进程内调度     | 待选型             | 待实现                 | 待实现                 | 待实现                 | 待实现               |
| 消息队列 | Event、Redis、RabbitMQ、Kafka、RocketMQ | 可选 feature：`ws-redis`、`mq-kafka`、`mq-rabbitmq`、`mq-rocketmq` | 待选型 | 暂无 | 暂无 | 暂无 | 暂无 |
| 实时通信 | Spring WebSocket    | WebSocket + SSE   | WebSocket + SSE | 待实现                 | 待实现                 | 待实现                 | Workerman（样板）     |
| 参数校验 | Hibernate Validator | validator         | validator       | class-validator     | Pydantic            | DataAnnotations     | ThinkValidate     |
| 接口文档 | Springdoc           | utoipa            | swaggo（待接入）      | @nestjs/swagger（待接入） | FastAPI OpenAPI     | AspNetCore.OpenApi（待接入） | swagger-php（待接入） |
| 单元测试 | JUnit + Mockito     | cargo test        | go test         | Vitest              | pytest              | xUnit               | PHPUnit           |

## 🐯 平台简介

**芋道**，以开发者为中心，打造中国第一流的快速开发平台，全部开源，个人与企业可 100% 免费使用。

> 有任何问题，或者想要的功能，可以在 _Issues_ 中提给艿艿。
>
> 😜 给项目点点 Star 吧，这对我们真的很重要！

* 管理后台的电脑端：Vue3 提供 `element-plus`、`vben(ant-design-vue)` 两个版本，Vue2 提供 `element-ui` 版本
* 管理后台的移动端：采用 `uni-app` 方案，一份代码多终端适配，同时支持 APP、小程序、H5！
* 多语言后端：Rust、Go、Node.js、Python、.NET、PHP 六种实现，六个目录直接放在仓库根下，各自管理依赖、构建与发布，每套都可以独立运行
* 数据库可使用 MySQL，Rust 另可使用 PostgreSQL（Oracle、SQL Server、MariaDB 及达梦、人大金仓、瀚高等国产数据库为芋道 Java 版能力），详见 [信创兼容与数据库支持](#-信创兼容与数据库支持)
* 消息队列可使用 Redis、RabbitMQ、Kafka、RocketMQ 等（Rust 可选 feature）
* 权限认证使用 Token & Redis，支持多终端、多种用户的认证系统，支持 SSO 单点登录
* 支持加载动态权限菜单，按钮级别权限控制，Redis 缓存提升性能
* 支持 SaaS 多租户，可自定义每个租户的权限，提供透明化的多租户底层封装
* 高效率开发，使用代码生成器可以一键生成前后端代码、SQL 脚本，支持单表、树表、主子表（Rust 沿用 Java 原版模板；Go 生成 Go 后端，支持单表与子表）
* 实时通信，采用 WebSocket + SSE 实现，内置 Token 身份校验，支持 WebSocket 集群（Rust 可选 feature）
* 集成微信小程序、微信公众号、企业微信、钉钉等三方登陆，集成支付宝、微信等支付与退款（三方登陆 Rust 已实现，支付为芋道 Java 版能力）
* 集成阿里云、腾讯云等短信渠道，集成 MinIO 等 S3 云存储服务
* 接口契约：沿用 [yudao-boot-mini `master-jdk17` @ `9be291b8`](https://gitee.com/yudaocode/yudao-boot-mini/commit/9be291b8976509ce2e5efd57f71c51f6abb2a510)，管理端对照 [yudao-ui-admin-vue3 @ `09932226`](https://gitee.com/yudaocode/yudao-ui-admin-vue3/commit/09932226b1a2350dabbbad4b2e9ea52855a1d86d)

## 🐲 信创兼容与数据库支持

芋道 Java 版支持国产操作系统、数据库和中间件，满足信创环境的部署需要：

| 类别       | 支持                                                  | 说明                                                                                                                                                         |
|----------|-----------------------------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------------------|
| 国产操作系统   | 银河麒麟、统信 UOS 等 Linux 系统                              | 参考 [《Linux 部署》](https://doc.iocoder.cn/deployment-linux/)，选择与 CPU 架构匹配的 JDK                                                                              |
| 关系型数据库   | MySQL、MariaDB、Oracle、PostgreSQL、SQL Server          | 默认使用 MySQL                                                                                                                                                 |
| 国产关系型数据库 | 达梦 DM、人大金仓 KingbaseES、openGauss、瀚高 HighGo、OceanBase、TiDB、华为 GaussDB、云和恩墨 MogDB、海量 Vastbase G100、PolarDB、神通 | 参考 [《国产信创数据库》](https://doc.iocoder.cn/xinchuang-db/) |
| 国产缓存     | 东方通 TongRDS、宝兰德 BES CacheDB                         | 替换 Redis，参考 [《国产信创数据库》](https://doc.iocoder.cn/xinchuang-db/)                                                               |
| 国产应用服务器  | 东方通 TongWeb、宝兰德 BES AppServer                       | 替换 Tomcat，参考 [《东方通服务器部署》](https://doc.iocoder.cn/deployment-tong/)、[《宝兰德服务器部署》](https://doc.iocoder.cn/deployment-bes/) |
| 国产 Web 服务器 | 东方通 TongHttpServer                                   | 替换 Nginx，提供静态资源、反向代理，参考 [《东方通服务器部署》](https://doc.iocoder.cn/deployment-tong/)                                                                       |

* 数据库脚本：[`sql`](https://gitee.com/zhijiantianya/ruoyi-vue-pro/tree/master-jdk17/sql) 目录提供 MySQL、Oracle、PostgreSQL、SQL Server、达梦、人大金仓、openGauss、瀚高、OceanBase 的项目初始化脚本（含 Quartz），优先使用对应目录；MariaDB、TiDB 直接使用 MySQL 脚本；GaussDB、MogDB、Vastbase G100 基于 openGauss 脚本导入，PolarDB PostgreSQL 版直接使用 PostgreSQL 脚本；神通需按 [文档](https://doc.iocoder.cn/xinchuang-db/#_9-神通数据库) 调整 openGauss 项目脚本（含 Quartz）后导入
* 其它数据库、后续表结构变更，可参考 [`sql/tools`](https://gitee.com/zhijiantianya/ruoyi-vue-pro/blob/master-jdk17/sql/tools/README.md) 的转换工具及 [《表结构变更（版本升级）》](https://doc.iocoder.cn/sql-update/#_3-数据库转换)，转换后仍需按实际数据库调整、测试

<!-- Family 根目录 sql/mysql、sql/postgresql 的初始化脚本原样复制自 ruoyi-vue-pro master-jdk17 提交 e9cd6d02f397bb0d9a7b52ad73d97381724f240b -->

##  🐳 项目关系

三个项目的功能对比，可见社区共同整理的 [国产开源项目对比](https://www.yuque.com/xiatian-bsgny/lm0ec1/wqf8mn) 表格。

### 后端项目

| 项目                                                                     | Star                                                                                                                                                                                                                                                                                             | 简介                                         |
|------------------------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|--------------------------------------------|
| [ruoyi-vue-family](https://gitee.com/yudaocode/yudao-server-family)    | [![Gitee star](https://gitee.com/yudaocode/yudao-server-family/badge/star.svg?theme=white)](https://gitee.com/yudaocode/yudao-server-family) [![GitHub stars](https://img.shields.io/github/stars/yudaocode/yudao-server-family.svg?style=social&label=Stars)](https://github.com/yudaocode/yudao-server-family) | 支持 Rust、Go、Node.js、Python、.NET、PHP          |
| [ruoyi-vue-pro](https://gitee.com/zhijiantianya/ruoyi-vue-pro)         | [![Gitee star](https://gitee.com/zhijiantianya/ruoyi-vue-pro/badge/star.svg?theme=white)](https://gitee.com/zhijiantianya/ruoyi-vue-pro) [![GitHub stars](https://img.shields.io/github/stars/YunaiV/ruoyi-vue-pro.svg?style=social&label=Stars)](https://github.com/YunaiV/ruoyi-vue-pro)       | 基于 Spring Boot 多模块架构                       |
| [yudao-cloud](https://gitee.com/zhijiantianya/yudao-cloud)             | [![Gitee star](https://gitee.com/zhijiantianya/yudao-cloud/badge/star.svg?theme=white)](https://gitee.com/zhijiantianya/yudao-cloud) [![GitHub stars](https://img.shields.io/github/stars/YunaiV/yudao-cloud.svg?style=social&label=Stars)](https://github.com/YunaiV/yudao-cloud)               | 基于 Spring Cloud 微服务架构                      |
| [Spring-Boot-Labs](https://gitee.com/yudaocode/SpringBoot-Labs)        | [![Gitee star](https://gitee.com/yudaocode/SpringBoot-Labs/badge/star.svg?theme=white)](https://gitee.com/yudaocode/SpringBoot-Labs) [![GitHub stars](https://img.shields.io/github/stars/yudaocode/SpringBoot-Labs.svg?style=social&label=Stars)](https://github.com/yudaocode/SpringBoot-Labs) | 系统学习 Spring Boot & Cloud 专栏                |

### 前端项目

| 项目                                                                         | Star                                                                                                                                                                                                                                                                                                                     | 简介                                     |
|----------------------------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|----------------------------------------|
| [yudao-ui-admin-vue3](https://gitee.com/yudaocode/yudao-ui-admin-vue3)     | [![Gitee star](https://gitee.com/yudaocode/yudao-ui-admin-vue3/badge/star.svg?theme=white)](https://gitee.com/yudaocode/yudao-ui-admin-vue3) [![GitHub stars](https://img.shields.io/github/stars/yudaocode/yudao-ui-admin-vue3.svg?style=social&label=Stars)](https://github.com/yudaocode/yudao-ui-admin-vue3)         | 基于 Vue3 + element-plus 实现的管理后台         |
| [yudao-ui-admin-vben](https://gitee.com/yudaocode/yudao-ui-admin-vben)     | [![Gitee star](https://gitee.com/yudaocode/yudao-ui-admin-vben/badge/star.svg?theme=white)](https://gitee.com/yudaocode/yudao-ui-admin-vben) [![GitHub stars](https://img.shields.io/github/stars/yudaocode/yudao-ui-admin-vben.svg?style=social&label=Stars)](https://github.com/yudaocode/yudao-ui-admin-vben)         | 基于 Vue3 + vben(ant-design-vue) 实现的管理后台 |
| [yudao-mall-uniapp](https://gitee.com/yudaocode/yudao-mall-uniapp)         | [![Gitee star](https://gitee.com/yudaocode/yudao-mall-uniapp/badge/star.svg?theme=white)](https://gitee.com/yudaocode/yudao-mall-uniapp) [![GitHub stars](https://img.shields.io/github/stars/yudaocode/yudao-mall-uniapp.svg?style=social&label=Stars)](https://github.com/yudaocode/yudao-mall-uniapp)                 | 基于 uni-app 实现的商城小程序                    |
| [yudao-ui-admin-vue2](https://gitee.com/yudaocode/yudao-ui-admin-vue2)     | [![Gitee star](https://gitee.com/yudaocode/yudao-ui-admin-vue2/badge/star.svg?theme=white)](https://gitee.com/yudaocode/yudao-ui-admin-vue2) [![GitHub stars](https://img.shields.io/github/stars/yudaocode/yudao-ui-admin-vue2.svg?style=social&label=Stars)](https://github.com/yudaocode/yudao-ui-admin-vue2)         | 基于 Vue2 + element-ui 实现的管理后台           |
| [yudao-ui-admin-uniapp](https://gitee.com/yudaocode/yudao-ui-admin-uniapp) | [![Gitee star](https://gitee.com/yudaocode/yudao-ui-admin-uniapp/badge/star.svg?theme=white)](https://gitee.com/yudaocode/yudao-ui-admin-uniapp) [![GitHub stars](https://img.shields.io/github/stars/yudaocode/yudao-ui-admin-uniapp.svg?style=social&label=Stars)](https://github.com/yudaocode/yudao-ui-admin-uniapp) | 基于 uni-app 实现的管理后台移动端                  |
| [yudao-ui-go-view](https://gitee.com/yudaocode/yudao-ui-go-view)           | [![Gitee star](https://gitee.com/yudaocode/yudao-ui-go-view/badge/star.svg?theme=white)](https://gitee.com/yudaocode/yudao-ui-go-view) [![GitHub stars](https://img.shields.io/github/stars/yudaocode/yudao-ui-go-view.svg?style=social&label=Stars)](https://github.com/yudaocode/yudao-ui-go-view)                     | 基于 Vue3 + naive-ui 实现的大屏报表             |

## 😎 开源协议

**为什么推荐使用本项目？**

① 本项目采用比 Apache 2.0 更宽松的 [MIT License](LICENSE) 开源协议，个人与企业可 100% 免费使用。本项目原创代码采用 MIT 协议，来源代码与资源沿用各自的许可证及版权声明，使用时按对应许可证保留版权与许可声明。

② 代码全部开源，不会像其他项目一样，只开源部分代码，让你无法了解整个项目的架构设计。[国产开源项目对比](https://www.yuque.com/xiatian-bsgny/lm0ec1/wqf8mn)

③ 六种语言各按本语言社区的惯例组织代码，统一以芋道 Java 后端为契约；已实现的功能都附带单元测试与 HTTP E2E，断言来自 Java 基线的源码或实际返回。

## 🤝 项目外包

我们（芋道团队）也是接外包滴，如果你有项目想要外包，可以微信联系【**Aix9975**】。

团队包含专业的项目经理、架构师、前端工程师、后端工程师、测试工程师、运维工程师，可以提供全流程的外包服务。

项目可以是商城、SCRM 系统、OA 系统、物流系统、ERP 系统、HRM 人力资源系统、FMS 财务系统、PMS 项目管理系统、CMS 系统、HIS 系统、支付系统、IM 即时通讯、微信公众号、微信小程序等等。

## 🐼 内置功能

系统内置系统功能、基础设施两大通用模块，与芋道【精简版】的范围一致：

* 通用模块（必选）：系统功能、基础设施，是 Family 的目标范围，各语言按里程碑逐步实现
* 通用模块（可选）与业务系统：工作流程、支付系统、数据报表、会员中心、Mall 电子商城、ERP、WMS、CRM、MES、HRM、FMS、PMS、OA、AI Agent、IoT、IM 等，不在 Family 范围

> 友情提示：本项目以芋道【精简版】yudao-boot-mini 为契约，用六种语言**重新实现**后端，**沿用**芋道的管理端界面。功能标记沿用芋道 Java 版：
>
> * 额外新增的功能，我们使用 🚀 标记。
> * 重新实现的功能，我们使用 ⭐️ 标记。

🙂 核心流程通过 **单元测试** 与 **HTTP E2E** 对照 Java 契约，详细覆盖以各语言规则为准。

### 系统功能

|     | 功能    | 描述                                       | 已实现                                 |
|-----|-------|------------------------------------------|-------------------------------------|
|     | 登录认证  | 账号密码登录、三种验证码、刷新令牌、登出、权限信息与菜单             | Rust、Go、Node.js、Python、.NET、PHP |
|     | 用户管理  | 用户是系统操作者，该功能主要完成系统用户配置                   | Rust、Go                             |
| ⭐️  | 在线用户  | 当前系统中活跃用户状态监控，支持手动踢下线                    | 规划中                                 |
|     | 角色管理  | 角色菜单权限分配、设置角色按机构进行数据范围权限划分               | Rust、Go                             |
|     | 菜单管理  | 配置系统菜单、操作权限、按钮权限标识等                      | Rust、Go                             |
|     | 部门管理  | 配置系统组织机构（公司、部门、小组），树结构展现支持数据权限           | Rust、Go                             |
|     | 岗位管理  | 配置系统用户所属担任职务                             | Rust、Go                             |
| 🚀  | 租户管理  | 配置系统租户，支持 SaaS 场景下的多租户功能                 | Rust、Go                             |
| 🚀  | 租户套餐  | 配置租户套餐，自定每个租户的菜单、操作、按钮的权限                | Rust、Go                             |
|     | 字典管理  | 对系统中经常使用的一些较为固定的数据进行维护                   | Rust、Go                             |
| 🚀  | 短信管理  | 短信渠道、短信模板、短信日志，对接阿里云、腾讯云、华为云、七牛云等短信平台    | Rust、Go                             |
| 🚀  | 邮件管理  | 邮箱账号、邮件模版、邮件发送日志，通过 SMTP 发送              | Rust、Go                             |
| 🚀  | 站内信   | 系统内的消息通知，提供站内信模版、站内信消息                   | Rust、Go                             |
| 🚀  | 操作日志  | 系统正常操作日志记录和查询                            | Rust、Go                             |
| ⭐️  | 登录日志  | 系统登录日志记录查询，包含登录异常                        | Rust、Go                             |
|     | 通知公告  | 系统通知公告信息发布维护，支持 WebSocket、SSE 推送         | Rust、Go                             |
| 🚀  | 应用管理  | 管理 SSO 单点登录的应用，支持多种 OAuth2 授权方式          | 规划中                                 |
| 🚀  | 三方登录  | 社交客户端、社交用户，支持钉钉、企业微信、微信公众号、微信小程序等平台      | Rust                                |
| 🚀  | 地区管理  | 展示省份、城市、区镇等城市信息，支持 IP 对应城市               | Rust、Go                             |

### 基础设施

|     | 功能        | 描述                                                  | 已实现                                 |
|-----|-----------|-----------------------------------------------------|-------------------------------------|
| 🚀  | 代码生成      | 前后端代码的生成，支持预览与下载；Rust 沿用 Java 原版模板，Go 生成 Go 后端与 Vue3 代码 | Rust、Go                             |
| 🚀  | 配置管理      | 对系统动态配置常用参数                                         | Rust、Go                             |
| ⭐️  | 定时任务      | 在线（添加、修改、删除)任务调度包含执行结果日志                            | Rust                                |
| 🚀  | 文件服务      | 支持将文件存储到 S3（MinIO 等）、本地、FTP、SFTP、数据库等                | Rust；Go（数据库、本地）                     |
| 🚀  | 数据源配置     | 管理数据源的连接配置，保存前真实连接校验                                | Rust、Go                             |
| 🚀  | WebSocket | 提供 WebSocket 接入示例，支持一对一、一对多发送方式                     | Rust、Go；PHP（投递样板）                   |
| 🚀  | SSE       | 提供 SSE 长连接与演示发送，与 Java 一样默认关闭                       | Rust、Go；PHP（投递样板）                   |
| 🚀  | API 日志    | 包括 RESTful API 访问日志、异常日志两部分，方便排查 API 相关的问题          | Rust、Go                             |
|     | Redis 监控  | 监控 Redis 数据库的使用情况                                   | Rust、Go                             |
| 🚀  | 消息队列      | WebSocket、SSE 的多实例推送，可选 Redis、Kafka、RabbitMQ、RocketMQ | Rust                                |
| 🚀  | 单元测试      | 各语言按本语言惯例编写单元测试，另有每轮自建专用库的 HTTP E2E                 | Rust、Go、Node.js、Python、.NET、PHP |

### 工作流程

> 目前仅 Java 版支持，见 [ruoyi-vue-pro](https://gitee.com/zhijiantianya/ruoyi-vue-pro) 或 [yudao-cloud](https://gitee.com/zhijiantianya/yudao-cloud)。

![功能图](https://gitee.com/zhijiantianya/ruoyi-vue-pro/raw/f56ca8bf07676f213334ef796db7246e5e95e3a9/.image/common/bpm-feature.png)

基于 Flowable 构建，可支持信创（国产）数据库，满足中国特色流程操作：

| BPMN 设计器                     | 钉钉/飞书设计器                       |
|------------------------------|--------------------------------|
| ![](https://gitee.com/zhijiantianya/ruoyi-vue-pro/raw/f56ca8bf07676f213334ef796db7246e5e95e3a9/.image/工作流设计器-bpmn.jpg) | ![](https://gitee.com/zhijiantianya/ruoyi-vue-pro/raw/f56ca8bf07676f213334ef796db7246e5e95e3a9/.image/工作流设计器-simple.jpg) |

> 历经头部企业生产验证，工作流引擎须标配仿钉钉/飞书 + BPMN 双设计器！！！
>
> 前者支持轻量配置简单流程，后者实现复杂场景深度编排

| 功能列表       | 功能描述                                                                                | 是否完成 |
|------------|-------------------------------------------------------------------------------------|------|
| SIMPLE 设计器 | 仿钉钉/飞书设计器，支持拖拽搭建表单流程，10 分钟快速完成审批流程配置                                                | ✅    |
| BPMN 设计器   | 基于 BPMN 标准开发，适配复杂业务场景，满足多层级审批及流程自动化需求                                               | ✅    |
| 会签         | 同一个审批节点设置多个人（如 A、B、C 三人，三人会同时收到待办任务），需全部同意之后，审批才可到下一审批节点                            | ✅    |
| 或签         | 同一个审批节点设置多个人，任意一个人处理后，就能进入下一个节点                                                     | ✅    |
| 依次审批       | （顺序会签）同一个审批节点设置多个人（如 A、B、C 三人），三人按顺序依次收到待办，即 A 先审批，A 提交后 B 才能审批，需全部同意之后，审批才可到下一审批节点 | ✅    |
| 抄送         | 将审批结果通知给抄送人，同一个审批默认排重，不重复抄送给同一人                                                     | ✅    |
| 驳回         | （退回）将审批重置发送给某节点，重新审批。可驳回至发起人、上一节点、任意节点                                              | ✅    |
| 转办         | A 转给其 B 审批，B 审批后，进入下一节点                                                             | ✅    |
| 委派         | A 转给其 B 审批，B 审批后，转给 A，A 继续审批后进入下一节点                                                 | ✅    |
| 加签         | 允许当前审批人根据需要，自行增加当前节点的审批人，支持向前、向后加签                                                  | ✅    |
| 减签         | （取消加签）在当前审批人操作之前，减少审批人                                                              | ✅    |
| 撤销         | （取消流程）流程发起人，可以对流程进行撤销处理                                                             | ✅    |
| 终止         | 系统管理员，在任意节点终止流程实例                                                                   | ✅    |
| 表单权限       | 支持拖拉拽配置表单，每个审批节点可配置只读、编辑、隐藏权限                                                       | ✅    |
| 超时审批       | 配置超时审批时间，超时后自动触发审批通过、不通过、驳回等操作                                                      | ✅    |
| 自动提醒       | 配置提醒时间，到达时间后自动触发短信、邮箱、站内信等通知提醒，支持自定义重复提醒频次                                          | ✅    |
| 父子流程       | 主流程设置子流程节点，子流程节点会自动触发子流程。子流程结束后，主流程才会执行（继续往下下执行），支持同步子流程、异步子流程                      | ✅    |
| 条件分支       | （排它分支）用于在流程中实现决策，即根据条件选择一个分支执行                                                      | ✅    |
| 并行分支       | 允许将流程分成多条分支，不进行条件判断，所有分支都会执行                                                        | ✅    |
| 包容分支       | （条件分支 + 并行分支的结合体）允许基于条件选择多条分支执行，但如果没有任何一个分支满足条件，则可以选择默认分支                           | ✅    |
| 路由分支       | 根据条件选择一个分支执行（重定向到指定配置节点），也可以选择默认分支执行（继续往下执行）                                        | ✅    |
| 触发节点       | 执行到该节点，触发 HTTP 请求、HTTP 回调、更新数据、删除数据等                                                | ✅    |
| 延迟节点       | 执行到该节点，审批等待一段时间再执行，支持固定时长、固定日期等                                                     | ✅    |
| 拓展设置       | 流程前置/后置通知，节点（任务）前置、后置通知，流程报表，自动审批去重，自定流程编号、标题、摘要，流程报表等                              | ✅    |

### 支付系统

> 目前仅 Java 版支持，见 [ruoyi-vue-pro](https://gitee.com/zhijiantianya/ruoyi-vue-pro) 或 [yudao-cloud](https://gitee.com/zhijiantianya/yudao-cloud)。

|     | 功能   | 描述                        |
|-----|------|---------------------------|
| 🚀  | 应用信息 | 配置商户的应用信息，对接支付宝、微信等多个支付渠道 |
| 🚀  | 支付订单 | 查看用户发起的支付宝、微信等的【支付】订单     |
| 🚀  | 退款订单 | 查看用户发起的支付宝、微信等的【退款】订单     |
| 🚀  | 回调通知 | 查看支付回调业务的【支付】【退款】的通知结果    |
| 🚀  | 接入示例 | 提供接入支付系统的【支付】【退款】的功能实战    |

### 数据报表

> 目前仅 Java 版支持，见 [ruoyi-vue-pro](https://gitee.com/zhijiantianya/ruoyi-vue-pro) 或 [yudao-cloud](https://gitee.com/zhijiantianya/yudao-cloud)。

|     | 功能    | 描述                 |
|-----|-------|--------------------|
| 🚀  | 报表设计器 | 支持数据报表、图形报表、打印设计等  |
| 🚀  | 大屏设计器 | 拖拽生成数据大屏，内置几十种图表组件 |

### 微信公众号

> 目前仅 Java 版支持，见 [ruoyi-vue-pro](https://gitee.com/zhijiantianya/ruoyi-vue-pro) 或 [yudao-cloud](https://gitee.com/zhijiantianya/yudao-cloud)。

|    | 功能     | 描述                            |
|----|--------|-------------------------------|
| 🚀 | 账号管理   | 配置接入的微信公众号，可支持多个公众号           |
| 🚀 | 数据统计   | 统计公众号的用户增减、累计用户、消息概况、接口分析等数据  |
| 🚀 | 粉丝管理   | 查看已关注、取关的粉丝列表，可对粉丝进行同步、打标签等操作 |
| 🚀 | 消息管理   | 查看粉丝发送的消息列表，可主动回复粉丝消息         |
| 🚀 | 模版消息   | 配置和发送模版消息，用于向粉丝推送通知类消息        |
| 🚀 | 自动回复   | 自动回复粉丝发送的消息，支持关注回复、消息回复、关键字回复 |
| 🚀 | 标签管理   | 对公众号的标签进行创建、查询、修改、删除等操作       |
| 🚀 | 菜单管理   | 自定义公众号的菜单，也可以从公众号同步菜单         |
| 🚀 | 素材管理   | 管理公众号的图片、语音、视频等素材，支持在线播放语音、视频 |
| 🚀 | 图文草稿箱  | 新增常用的图文素材到草稿箱，可发布到公众号         |
| 🚀 | 图文发表记录 | 查看已发布成功的图文素材，支持删除操作           |

### 商城系统

> 目前仅 Java 版支持，见 [ruoyi-vue-pro](https://gitee.com/zhijiantianya/ruoyi-vue-pro) 或 [yudao-cloud](https://gitee.com/zhijiantianya/yudao-cloud)。

演示地址：<https://doc.iocoder.cn/mall-preview/>

![功能图](https://gitee.com/zhijiantianya/ruoyi-vue-pro/raw/f56ca8bf07676f213334ef796db7246e5e95e3a9/.image/common/mall-feature.png)

![功能图](https://gitee.com/zhijiantianya/ruoyi-vue-pro/raw/f56ca8bf07676f213334ef796db7246e5e95e3a9/.image/common/mall-preview.png)

### 会员中心

> 目前仅 Java 版支持，见 [ruoyi-vue-pro](https://gitee.com/zhijiantianya/ruoyi-vue-pro) 或 [yudao-cloud](https://gitee.com/zhijiantianya/yudao-cloud)。

|     | 功能   | 描述                               |
|-----|------|----------------------------------|
| 🚀  | 会员管理 | 会员是 C 端的消费者，该功能用于会员的搜索与管理        |
| 🚀  | 会员标签 | 对会员的标签进行创建、查询、修改、删除等操作           |
| 🚀  | 会员等级 | 对会员的等级、成长值进行管理，可用于订单折扣等会员权益      |
| 🚀  | 会员分组 | 对会员进行分组，用于用户画像、内容推送等运营手段         |
| 🚀  | 积分签到 | 回馈给签到、消费等行为的积分，会员可订单抵现、积分兑换等途径消耗 |

### ERP 系统

> 目前仅 Java 版支持，见 [ruoyi-vue-pro](https://gitee.com/zhijiantianya/ruoyi-vue-pro) 或 [yudao-cloud](https://gitee.com/zhijiantianya/yudao-cloud)。

演示地址：<https://doc.iocoder.cn/erp-preview/>

![功能图](https://gitee.com/zhijiantianya/ruoyi-vue-pro/raw/f56ca8bf07676f213334ef796db7246e5e95e3a9/.image/common/erp-feature.png)

### WMS 系统

> 目前仅 Java 版支持，见 [ruoyi-vue-pro](https://gitee.com/zhijiantianya/ruoyi-vue-pro) 或 [yudao-cloud](https://gitee.com/zhijiantianya/yudao-cloud)。

演示地址：<https://doc.iocoder.cn/wms-preview/>

![功能图](https://gitee.com/zhijiantianya/ruoyi-vue-pro/raw/f56ca8bf07676f213334ef796db7246e5e95e3a9/.image/common/wms-feature.png)

![功能图](https://gitee.com/zhijiantianya/ruoyi-vue-pro/raw/f56ca8bf07676f213334ef796db7246e5e95e3a9/.image/common/wms-preview.png)

### CRM 系统

> 目前仅 Java 版支持，见 [ruoyi-vue-pro](https://gitee.com/zhijiantianya/ruoyi-vue-pro) 或 [yudao-cloud](https://gitee.com/zhijiantianya/yudao-cloud)。

演示地址：<https://doc.iocoder.cn/crm-preview/>

![功能图](https://gitee.com/zhijiantianya/ruoyi-vue-pro/raw/f56ca8bf07676f213334ef796db7246e5e95e3a9/.image/common/crm-feature.png)

### MES 系统

> 目前仅 Java 版支持，见 [ruoyi-vue-pro](https://gitee.com/zhijiantianya/ruoyi-vue-pro) 或 [yudao-cloud](https://gitee.com/zhijiantianya/yudao-cloud)。

演示地址：<https://doc.iocoder.cn/mes-preview/>

![功能图](https://gitee.com/zhijiantianya/ruoyi-vue-pro/raw/f56ca8bf07676f213334ef796db7246e5e95e3a9/.image/common/mes-feature.png)

![功能图](https://gitee.com/zhijiantianya/ruoyi-vue-pro/raw/f56ca8bf07676f213334ef796db7246e5e95e3a9/.image/common/mes-preview.png)

### HRM 人力资源管理系统

> 目前仅 Java 版支持，见 [ruoyi-vue-pro](https://gitee.com/zhijiantianya/ruoyi-vue-pro) 或 [yudao-cloud](https://gitee.com/zhijiantianya/yudao-cloud)。

演示地址：<https://doc.iocoder.cn/hrm-preview/>

![功能图](https://gitee.com/zhijiantianya/ruoyi-vue-pro/raw/f56ca8bf07676f213334ef796db7246e5e95e3a9/.image/common/hrm-feature.png)

![预览图](https://gitee.com/zhijiantianya/ruoyi-vue-pro/raw/f56ca8bf07676f213334ef796db7246e5e95e3a9/.image/common/hrm-preview.png)

### FMS 财务管理系统

> 目前仅 Java 版支持，见 [ruoyi-vue-pro](https://gitee.com/zhijiantianya/ruoyi-vue-pro) 或 [yudao-cloud](https://gitee.com/zhijiantianya/yudao-cloud)。

演示地址：<https://doc.iocoder.cn/fms-preview/>

![功能图](https://gitee.com/zhijiantianya/ruoyi-vue-pro/raw/f56ca8bf07676f213334ef796db7246e5e95e3a9/.image/common/fms-feature.png)

![预览图](https://gitee.com/zhijiantianya/ruoyi-vue-pro/raw/f56ca8bf07676f213334ef796db7246e5e95e3a9/.image/common/fms-preview.png)

### PMS 项目管理系统

> 目前仅 Java 版支持，见 [ruoyi-vue-pro](https://gitee.com/zhijiantianya/ruoyi-vue-pro) 或 [yudao-cloud](https://gitee.com/zhijiantianya/yudao-cloud)。

演示地址：<https://doc.iocoder.cn/pms-preview/>

![功能图](https://gitee.com/zhijiantianya/ruoyi-vue-pro/raw/f56ca8bf07676f213334ef796db7246e5e95e3a9/.image/common/pms-feature.png)

![预览图](https://gitee.com/zhijiantianya/ruoyi-vue-pro/raw/f56ca8bf07676f213334ef796db7246e5e95e3a9/.image/common/pms-preview.png)

### OA 协同办公

> 目前仅 Java 版支持，见 [ruoyi-vue-pro](https://gitee.com/zhijiantianya/ruoyi-vue-pro) 或 [yudao-cloud](https://gitee.com/zhijiantianya/yudao-cloud)。

演示地址：<https://doc.iocoder.cn/oa-preview/>

![功能图](https://gitee.com/zhijiantianya/ruoyi-vue-pro/raw/f56ca8bf07676f213334ef796db7246e5e95e3a9/.image/common/oa-feature.png)

![预览图](https://gitee.com/zhijiantianya/ruoyi-vue-pro/raw/f56ca8bf07676f213334ef796db7246e5e95e3a9/.image/common/oa-preview.png)

### AI Agent 平台

> 目前仅 Java 版支持，见 [ruoyi-vue-pro](https://gitee.com/zhijiantianya/ruoyi-vue-pro) 或 [yudao-cloud](https://gitee.com/zhijiantianya/yudao-cloud)。

演示地址：<https://doc.iocoder.cn/ai-preview/>

技术架构：AI Agent 可选用 Spring AI、LangChain4j 或 AgentScope，AI 工作流统一基于 LangGraph4j 构建。

![AI Agent 平台功能图](https://gitee.com/zhijiantianya/ruoyi-vue-pro/raw/77691aa026454f5550bddd02c8b8a60e62b15a71/.image/common/ai-feature.png)

| AI Agent | AI 工作流 | AI 创意坊 |
| :---: | :---: | :---: |
| [![Agent 能力配置](https://gitee.com/zhijiantianya/ruoyi-vue-pro/raw/77691aa026454f5550bddd02c8b8a60e62b15a71/.image/common/ai-agent.png)](https://gitee.com/zhijiantianya/ruoyi-vue-pro/raw/77691aa026454f5550bddd02c8b8a60e62b15a71/.image/common/ai-agent.png) | [![工作流画布编排](https://gitee.com/zhijiantianya/ruoyi-vue-pro/raw/77691aa026454f5550bddd02c8b8a60e62b15a71/.image/common/ai-workflow.png)](https://gitee.com/zhijiantianya/ruoyi-vue-pro/raw/77691aa026454f5550bddd02c8b8a60e62b15a71/.image/common/ai-workflow.png) | [![短剧制作画布](https://gitee.com/zhijiantianya/ruoyi-vue-pro/raw/77691aa026454f5550bddd02c8b8a60e62b15a71/.image/common/ai-drama.png)](https://gitee.com/zhijiantianya/ruoyi-vue-pro/raw/77691aa026454f5550bddd02c8b8a60e62b15a71/.image/common/ai-drama.png) |

### IoT 物联网

> 目前仅 Java 版支持，见 [ruoyi-vue-pro](https://gitee.com/zhijiantianya/ruoyi-vue-pro) 或 [yudao-cloud](https://gitee.com/zhijiantianya/yudao-cloud)。

演示地址：<https://doc.iocoder.cn/iot/build>

![功能图](https://gitee.com/zhijiantianya/ruoyi-vue-pro/raw/f56ca8bf07676f213334ef796db7246e5e95e3a9/.image/common/iot-feature.png)

![预览图](https://gitee.com/zhijiantianya/ruoyi-vue-pro/raw/f56ca8bf07676f213334ef796db7246e5e95e3a9/.image/common/iot-preview.png)

### IM 即时通讯

> 目前仅 Java 版支持，见 [ruoyi-vue-pro](https://gitee.com/zhijiantianya/ruoyi-vue-pro) 或 [yudao-cloud](https://gitee.com/zhijiantianya/yudao-cloud)。

演示地址（Boot）：<https://doc.iocoder.cn/im-preview/>

演示地址（Vue3 + Element Plus）：<http://dashboard-vue3.yudao.iocoder.cn>


![功能图](https://gitee.com/zhijiantianya/ruoyi-vue-pro/raw/f56ca8bf07676f213334ef796db7246e5e95e3a9/.image/common/im-feature.png)

| 聊天界面 | 聊天管理 |
| --- | --- |
| ![聊天界面](https://gitee.com/zhijiantianya/ruoyi-vue-pro/raw/f56ca8bf07676f213334ef796db7246e5e95e3a9/.image/common/im-preview-home.png) | ![聊天管理](https://gitee.com/zhijiantianya/ruoyi-vue-pro/raw/f56ca8bf07676f213334ef796db7246e5e95e3a9/.image/common/im-preview-manager.png) |

## 🐷 演示图

### 系统功能

| 模块       | biu                                                                                                       | biu                                                                                                      | biu                                                                                                        |
|----------|-----------------------------------------------------------------------------------------------------------|----------------------------------------------------------------------------------------------------------|------------------------------------------------------------------------------------------------------------|
| 登录 & 首页  | ![登录](https://gitee.com/yudaocode/yudao-boot-mini/raw/9be291b8976509ce2e5efd57f71c51f6abb2a510/.image/登录.jpg)   | ![首页](https://gitee.com/yudaocode/yudao-boot-mini/raw/9be291b8976509ce2e5efd57f71c51f6abb2a510/.image/首页.jpg)  | ![个人中心](https://gitee.com/yudaocode/yudao-boot-mini/raw/9be291b8976509ce2e5efd57f71c51f6abb2a510/.image/个人中心.jpg) |
| 用户 & 租户  | ![用户管理](https://gitee.com/yudaocode/yudao-boot-mini/raw/9be291b8976509ce2e5efd57f71c51f6abb2a510/.image/用户管理.jpg) | ![租户管理](https://gitee.com/yudaocode/yudao-boot-mini/raw/9be291b8976509ce2e5efd57f71c51f6abb2a510/.image/租户管理.jpg) | ![租户套餐](https://gitee.com/yudaocode/yudao-boot-mini/raw/9be291b8976509ce2e5efd57f71c51f6abb2a510/.image/租户套餐.png) |
| 部门 & 岗位  | ![部门管理](https://gitee.com/yudaocode/yudao-boot-mini/raw/9be291b8976509ce2e5efd57f71c51f6abb2a510/.image/部门管理.jpg) | ![岗位管理](https://gitee.com/yudaocode/yudao-boot-mini/raw/9be291b8976509ce2e5efd57f71c51f6abb2a510/.image/岗位管理.jpg) | -                                                                                                          |
| 菜单 & 角色  | ![菜单管理](https://gitee.com/yudaocode/yudao-boot-mini/raw/9be291b8976509ce2e5efd57f71c51f6abb2a510/.image/菜单管理.jpg) | ![角色管理](https://gitee.com/yudaocode/yudao-boot-mini/raw/9be291b8976509ce2e5efd57f71c51f6abb2a510/.image/角色管理.jpg) | -                                                                                                          |
| 审计日志     | ![操作日志](https://gitee.com/yudaocode/yudao-boot-mini/raw/9be291b8976509ce2e5efd57f71c51f6abb2a510/.image/操作日志.jpg) | ![登录日志](https://gitee.com/yudaocode/yudao-boot-mini/raw/9be291b8976509ce2e5efd57f71c51f6abb2a510/.image/登录日志.jpg) | -                                                                                                          |
| 短信       | ![短信渠道](https://gitee.com/yudaocode/yudao-boot-mini/raw/9be291b8976509ce2e5efd57f71c51f6abb2a510/.image/短信渠道.jpg) | ![短信模板](https://gitee.com/yudaocode/yudao-boot-mini/raw/9be291b8976509ce2e5efd57f71c51f6abb2a510/.image/短信模板.jpg) | ![短信日志](https://gitee.com/yudaocode/yudao-boot-mini/raw/9be291b8976509ce2e5efd57f71c51f6abb2a510/.image/短信日志.jpg) |
| 字典 & 通知  | ![字典类型](https://gitee.com/yudaocode/yudao-boot-mini/raw/9be291b8976509ce2e5efd57f71c51f6abb2a510/.image/字典类型.jpg) | ![字典数据](https://gitee.com/yudaocode/yudao-boot-mini/raw/9be291b8976509ce2e5efd57f71c51f6abb2a510/.image/字典数据.jpg) | ![通知公告](https://gitee.com/yudaocode/yudao-boot-mini/raw/9be291b8976509ce2e5efd57f71c51f6abb2a510/.image/通知公告.jpg) |

### 基础设施

| 模块       | biu                                                                                                       | biu                                                                                                        | biu                                                                                                      |
|----------|-----------------------------------------------------------------------------------------------------------|------------------------------------------------------------------------------------------------------------|----------------------------------------------------------------------------------------------------------|
| 代码生成     | ![代码生成](https://gitee.com/yudaocode/yudao-boot-mini/raw/9be291b8976509ce2e5efd57f71c51f6abb2a510/.image/代码生成.jpg) | ![生成效果](https://gitee.com/yudaocode/yudao-boot-mini/raw/9be291b8976509ce2e5efd57f71c51f6abb2a510/.image/生成效果.jpg)   | -                                                                                                        |
| 文件 & 配置  | ![文件配置](https://gitee.com/yudaocode/yudao-boot-mini/raw/9be291b8976509ce2e5efd57f71c51f6abb2a510/.image/文件配置.jpg) | ![文件管理](https://gitee.com/yudaocode/yudao-boot-mini/raw/9be291b8976509ce2e5efd57f71c51f6abb2a510/.image/文件管理2.jpg)  | ![配置管理](https://gitee.com/yudaocode/yudao-boot-mini/raw/9be291b8976509ce2e5efd57f71c51f6abb2a510/.image/配置管理.jpg) |
| 定时任务     | ![定时任务](https://gitee.com/yudaocode/yudao-boot-mini/raw/9be291b8976509ce2e5efd57f71c51f6abb2a510/.image/定时任务.jpg) | ![任务日志](https://gitee.com/yudaocode/yudao-boot-mini/raw/9be291b8976509ce2e5efd57f71c51f6abb2a510/.image/任务日志.jpg)   | -                                                                                                        |
| API 日志   | ![访问日志](https://gitee.com/yudaocode/yudao-boot-mini/raw/9be291b8976509ce2e5efd57f71c51f6abb2a510/.image/访问日志.jpg) | ![错误日志](https://gitee.com/yudaocode/yudao-boot-mini/raw/9be291b8976509ce2e5efd57f71c51f6abb2a510/.image/错误日志.jpg)   | -                                                                                                        |
| Redis 监控 | ![Redis](https://gitee.com/yudaocode/yudao-boot-mini/raw/9be291b8976509ce2e5efd57f71c51f6abb2a510/.image/Redis.jpg) | -                                                                                                          | -                                                                                                        |
