package mq

import (
	"cmp"
	"net"
	"net/url"
	"os"
	"os/exec"
	"testing"
	"time"
)

// 库默认重试 5 次、约 25 秒后不再恢复。
func TestRabbitRecoveryKeepsRetrying(t *testing.T) {
	c := rabbitRecovery().ReconnectionConfig
	if c.MaxRetryCount < 1_000_000 || c.RetryInterval != time.Second {
		t.Fatalf("%+v", c)
	}
}

// TestRabbitSurvivesLongOutage 停 RabbitMQ 60 秒（长于库默认的重试总时长）再启动，两个订阅者各收到一次。
// 只在设置 YUDAO_TEST_RABBITMQ_URL 与 YUDAO_TEST_RABBITMQ_CONTAINER（本轮独立容器，映射端口固定）时运行。
func TestRabbitSurvivesLongOutage(t *testing.T) {
	address, container := os.Getenv("YUDAO_TEST_RABBITMQ_URL"), os.Getenv("YUDAO_TEST_RABBITMQ_CONTAINER")
	if address == "" || container == "" {
		t.Skip("未指定测试 RabbitMQ")
	}
	target, err := url.Parse(address)
	if err != nil {
		t.Fatal("测试 RabbitMQ 地址不合法")
	}
	c := Config{Type: "rabbitmq", Exchange: "go-recovery", Queue: "go-recovery", address: address}
	received := make([]chan string, 2)
	var buses []Bus
	for i := range received {
		inbox := make(chan string, 8)
		received[i] = inbox
		bus, err := SubscribePush(t.Context(), nil, c, WebSocketChannel, func(_ *string, p Push) { inbox <- p.EventID })
		if err != nil {
			t.Fatal(err)
		}
		defer bus.Close()
		buses = append(buses, bus)
	}
	expect := func(id string) {
		t.Helper()
		for i, inbox := range received {
			select {
			case got := <-inbox:
				if got != id {
					t.Fatalf("订阅者 %d 收到 %s，期望 %s", i, got, id)
				}
			case <-time.After(10 * time.Second):
				t.Fatalf("订阅者 %d 没有收到 %s", i, id)
			}
		}
	}
	// 显式指定 context：环境里的 DOCKER_HOST 优先于 DOCKER_CONTEXT，会把命令发到别的节点
	dockerContext := cmp.Or(os.Getenv("YUDAO_TEST_DOCKER_CONTEXT"), "desktop-linux")
	docker := func(command string) {
		t.Helper()
		if out, err := exec.Command("docker", "--context", dockerContext, command, container).CombinedOutput(); err != nil {
			t.Fatalf("docker %s：%v %s", command, err, out)
		}
	}
	if err := buses[0].Publish(nil, Push{MessageType: "a", EventID: "before"}); err != nil {
		t.Fatal(err)
	}
	expect("before")
	docker("stop")
	time.Sleep(time.Minute)
	if err := buses[0].Publish(nil, Push{MessageType: "a", EventID: "down"}); err == nil {
		t.Fatal("断线期间发布应返回错误")
	}
	docker("start")
	waitDialable(t, target.Host)
	// 两个实例的重连有先后，等各自恢复后再发业务消息
	deadline := time.Now().Add(60 * time.Second)
	for i, bus := range buses {
		for bus.Publish(nil, Push{MessageType: "a", EventID: "probe"}) != nil {
			if time.Now().After(deadline) {
				t.Fatalf("实例 %d 没有恢复发布", i)
			}
			time.Sleep(500 * time.Millisecond)
		}
	}
	time.Sleep(time.Second)
	for _, inbox := range received {
		for len(inbox) > 0 {
			if id := <-inbox; id != "probe" {
				t.Fatalf("恢复后收到断线期间的消息 %s", id)
			}
		}
	}
	if err := buses[1].Publish(nil, Push{MessageType: "a", EventID: "after"}); err != nil {
		t.Fatal(err)
	}
	expect("after")
	time.Sleep(time.Second)
	for i, inbox := range received {
		if len(inbox) != 0 {
			t.Fatalf("订阅者 %d 重复收到 %s", i, <-inbox)
		}
	}
}

func waitDialable(t *testing.T, address string) {
	t.Helper()
	for deadline := time.Now().Add(60 * time.Second); time.Now().Before(deadline); time.Sleep(500 * time.Millisecond) {
		if conn, err := net.DialTimeout("tcp", address, time.Second); err == nil {
			_ = conn.Close()
			return
		}
	}
	t.Fatal("RabbitMQ 没有重新启动")
}
