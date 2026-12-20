//! 多实例的推送总线，对应 Java `yudao.websocket.sender-type` 与 `yudao.sse.sender-type` 的 `redis`、
//! `kafka`、`rabbitmq`、`rocketmq` 发送器（`RedisWebSocketMessageSender`、`KafkaWebSocketMessageSender`、
//! `RabbitMQWebSocketMessageSender`、`RocketMQWebSocketMessageSender` 及各自的 `*MessageConsumer`，SSE 的
//! `*SseMessageSender` 相同）。归 WebSocket 所有；SSE 经 `websocket` 模块的 crate 内入口复用同一实现。
//!
//! 本模块不依赖连接表：收到的消息经 [`Deliver`] 回调交给 `websocket`、`sse` 的发送器投递。公开的
//! 类型（[`SenderType`]、[`SenderNames`]、[`SenderBrokers`]、[`SenderError`]）由这两个模块重新导出。
//! 连接、发布与订阅的传输在 `crate::mq`，这里只决定报文（[`wire`]）、类型头与租户头。
//!
//! 发送时只发布到总线，不直接投递；每个实例（含发送方自己）从总线收到后按会话编号、用户、
//! 用户类型与租户投递给本实例的连接，与 Java 各 `*MessageConsumer` 相同。报文与 Java 互通：
//! - Redis：频道 `RedisWebSocketMessage`（字段平铺，附 `headers`）、`RedisSseMessage`
//!   （`{"headers", "message"}`），对应 `RedisMQTemplate#send`。
//! - Kafka、RabbitMQ、RocketMQ：消息体是 `KafkaWebSocketMessage` 等平铺 JSON；Kafka 与 RabbitMQ
//!   带 Spring 的 `__TypeId__` 类型头。
//!
//! 各发送器分别由 cargo 特性 `ws-redis`、`mq-kafka`、`mq-rabbitmq`、`mq-rocketmq` 编入
//! （`yudao-server` 用同名特性转发），默认构建只有进程内的 `local`。选择未编入的发送器时启动失败，
//! 错误里列出已编入的发送器。
//!
//! 文件：`config`（发送器类型、主题与地址、启动错误）、`publish`（发布端、发送出口与收到报文后的投递）、
//! `start`（按类型连接总线）、`wire`（报文编解码）。

// 没有编入任何总线发送器时，发布与订阅只有类型、没有调用方
#![cfg_attr(
    not(any(
        feature = "ws-redis",
        feature = "mq-kafka",
        feature = "mq-rabbitmq",
        feature = "mq-rocketmq"
    )),
    allow(dead_code)
)]

#[cfg(all(
    test,
    any(feature = "mq-kafka", feature = "mq-rabbitmq", feature = "mq-rocketmq")
))]
mod cluster_tests;
mod config;
mod publish;
mod start;
mod wire;

pub use config::{SenderBrokers, SenderError, SenderNames, SenderType};
pub(crate) use publish::{Deliver, Outbound};
pub(crate) use wire::{BusMessage, Kind};
