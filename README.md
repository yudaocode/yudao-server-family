# yudao-server-family

yudao-server-family 用多种语言实现芋道 Java 后端的 System（系统管理）和 Infra（基础设施）模块。各语言版本独立运行，管理端接口以固定版本的芋道 Java 后端为契约。

Rust 是仓库的第一种实现，使用 Axum 和 SeaORM，首批以 MySQL 为数据库。各语言的单元和集成测试跟随实现，E2E 放在独立的 `e2e/<lang>/` 目录。

## 契约基线

| 用途 | 仓库 | 分支 | Commit |
| --- | --- | --- | --- |
| Java 后端 | `yudaocode/yudao-boot-mini` | `master-jdk17` | `9be291b8976509ce2e5efd57f71c51f6abb2a510` |
| Vue3 Element Plus 管理端 | `yudao-ui-admin-vue3` | — | `09932226b1a2350dabbbad4b2e9ea52855a1d86d` |

## 仓库入口

- [仓库开发规则](AGENTS.md)
- [Rust 开发规则](rust/AGENTS.md)
- 初始化 SQL：[MySQL](sql/mysql/ruoyi-vue-pro.sql)、[PostgreSQL](sql/postgresql/ruoyi-vue-pro.sql)，原样复制自 `ruoyi-vue-pro` 的 `master-jdk17` 提交 `e9cd6d02f397bb0d9a7b52ad73d97381724f240b`。
- [Rust HTTP E2E](e2e/rust/run.sh)（`e2e/rust/run.sh --help`）
