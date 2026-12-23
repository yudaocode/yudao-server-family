package mq

import (
	"context"
	"testing"
)

// Java WebSocket/SSE 的 Kafka、RabbitMQ、RocketMQ 报文没有 Redis 信封。
func TestPlainWire(t *testing.T) {
	for channel, sample := range map[string]string{
		WebSocketChannel: `{"sessionId":null,"userType":2,"userId":"9007199254740993","messageType":"notice-push","messageContent":"{\"id\":1}","eventId":"e1","tenantId":1,"timestamp":1700000000000}`,
		SSEChannel:       `{"connectionId":null,"userType":2,"userId":"9007199254740993","messageType":"notice-push","messageContent":"{\"id\":1}","eventId":"e1","tenantId":1,"timestamp":1700000000000}`,
	} {
		target, p, err := parse("kafka", channel, []byte(sample), new("2"))
		if err != nil || target != nil || p.UserID == nil || *p.UserID != 9007199254740993 {
			t.Fatalf("%s: %+v %v", channel, p, err)
		}
		bus := transport{channel: channel, typeID: "type", send: func(_ context.Context, b []byte, h map[string]string) error {
			if string(b) != sample || h["tenant-id"] != "1" || h["__TypeId__"] != "type" {
				t.Fatalf("%s: %s %v", channel, b, h)
			}
			return nil
		}}
		if err = bus.Publish(target, p); err != nil {
			t.Fatal(err)
		}
		_, p, err = parse("kafka", channel, []byte(`{"userType":2,"messageType":"notice-push"}`), new("2"))
		if err != nil || channel == WebSocketChannel && (p.TenantID == nil || *p.TenantID != 2) || channel == SSEChannel && p.TenantID != nil {
			t.Fatalf("%s: %+v %v", channel, p, err)
		}
	}
}
