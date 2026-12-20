// Package mq 消息队列，对应 Java yudao-spring-boot-starter-mq 在 System、Infra 里的用法：首版只有进程内总线（Local），
// 等价于 Java 的 Spring Event（ApplicationContext#publishEvent）加 @EventListener @Async 的消费者。
//
// Redis Stream / Pub/Sub、Kafka、RabbitMQ、RocketMQ 的适配按需再做（go.mod 不放 MQ 的 SDK）。
//
// 现状：短信、邮件的后台发送（Java SmsProducer/SmsSendConsumer、MailProducer/MailSendConsumer）在 system/sms、
// system/mail 里各自实现，带停机等待的专门语义，未迁到这里；新模块需要进程内异步消息时用本包。
package mq

import (
	"context"
	"fmt"
	"log/slog"
	"reflect"
	"runtime/debug"
	"sync"
)

// Handler 消息的消费者。ctx 保留发送方的值（租户、登录用户等，对应 Java TTL 透传），但不随发送方的请求取消。
type Handler[T any] func(ctx context.Context, message T)

// Local 进程内总线：按消息的 Go 类型路由，同一类型可有多个消费者，按订阅顺序各在一个后台 goroutine 里执行
// （Java @Async，Spring 的多个监听器）。消费者的 panic 只记类型与栈，不影响发送方与其它消费者。
type Local struct {
	mu        sync.RWMutex
	consumers map[reflect.Type][]func(context.Context, any)
	running   inflight
}

// NewLocal 创建进程内总线。
func NewLocal() *Local {
	return &Local{consumers: map[reflect.Type][]func(context.Context, any){}}
}

// Subscribe 订阅类型为 T 的消息（Java @EventListener 方法参数的类型）。
func Subscribe[T any](bus *Local, handler Handler[T]) {
	key := reflect.TypeFor[T]()
	bus.mu.Lock()
	defer bus.mu.Unlock()
	bus.consumers[key] = append(bus.consumers[key], func(ctx context.Context, message any) {
		handler(ctx, message.(T))
	})
}

// Publish 发送一条消息，立即返回（Java publishEvent + @Async）；返回投递到的消费者数，没有消费者时为 0。
func Publish[T any](ctx context.Context, bus *Local, message T) int {
	key := reflect.TypeFor[T]()
	bus.mu.RLock()
	consumers := bus.consumers[key]
	bus.mu.RUnlock()
	detached := context.WithoutCancel(ctx)
	for _, consume := range consumers {
		bus.running.add()
		go func() {
			defer bus.running.done()
			defer func() {
				if recovered := recover(); recovered != nil {
					// 只记类型，不记值与消息体：可能含手机号、验证码这类参数
					slog.Error("[mq][消费消息 panic]", "message", key.String(), "panic", fmt.Sprintf("%T", recovered),
						"stack", string(debug.Stack()))
				}
			}()
			consume(detached, message)
		}()
	}
	return len(consumers)
}

// Wait 等待在途的消费结束（停止服务时用）；ctx 先结束且等待开始时那一批仍未结束时返回 false。可重复调用，之后照常可以发送。
func (l *Local) Wait(ctx context.Context) bool {
	return l.running.wait(ctx)
}

// inflight 在途的消费数，计数归零时关闭 idle。不用 sync.WaitGroup：停机等待超时之后仍可能有新的发送，
// WaitGroup 要求从 0 增加的 Add 先于 Wait，且 Wait 不能随 ctx 结束（同 system/sms 的 inflight）。
type inflight struct {
	mu    sync.Mutex
	count int
	idle  chan struct{} // count 从 0 变为 1 时新建，归零时关闭
}

func (f *inflight) add() {
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.count == 0 {
		f.idle = make(chan struct{})
	}
	f.count++
}

func (f *inflight) done() {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.count--
	if f.count == 0 {
		close(f.idle)
	}
}

func (f *inflight) wait(ctx context.Context) bool {
	f.mu.Lock()
	if f.count == 0 {
		f.mu.Unlock()
		return true
	}
	idle := f.idle
	f.mu.Unlock()
	select {
	case <-idle:
		return true
	case <-ctx.Done():
	}
	// 等待开始时那一批已结束：计数此刻为零，或已开始新的一批（新的 idle 只在归零之后才建）
	f.mu.Lock()
	defer f.mu.Unlock()
	return f.count == 0 || f.idle != idle
}
