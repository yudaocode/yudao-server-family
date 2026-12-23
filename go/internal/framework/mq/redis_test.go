package mq

import (
	"reflect"
	"testing"
)

// 对照 Java RedisWebSocketMessage、RedisSseMessage 的大整数样本。
func TestRedisWire(t *testing.T) {
	for channel, sample := range map[string]string{
		WebSocketChannel: `{"headers":{"tenant-id":"1"},"sessionId":null,"userType":2,"userId":"9007199254740993","messageType":"notice-push","messageContent":"{\"id\":1}","eventId":"e1","tenantId":1,"timestamp":1700000000000}`,
		SSEChannel:       `{"headers":{"tenant-id":"1"},"message":{"connectionId":null,"userType":2,"userId":"9007199254740993","messageType":"notice-push","messageContent":"{\"id\":1}","eventId":"e1","tenantId":1,"timestamp":1700000000000}}`,
	} {
		target, p, err := decode(channel, []byte(sample))
		if err != nil || target != nil || p.UserID == nil || *p.UserID != 9007199254740993 {
			t.Fatalf("%s: %+v %v", channel, p, err)
		}
		body, err := encode(channel, target, p)
		if err != nil || string(body) != sample {
			t.Fatalf("%s: %s %v", channel, body, err)
		}
		id := "connection"
		body, err = encode(channel, &id, p)
		if err != nil {
			t.Fatal(err)
		}
		target, got, err := decode(channel, body)
		if err != nil || target == nil || *target != id || !reflect.DeepEqual(got, p) {
			t.Fatalf("%s: %+v %v", channel, got, err)
		}
	}
}

func TestRedisTenantHeader(t *testing.T) {
	_, ws, err := decode(WebSocketChannel, []byte(`{"headers":{"tenant-id":"12"},"messageType":"a","userType":"2"}`))
	if err != nil || ws.TenantID == nil || *ws.TenantID != 12 || *ws.UserType != 2 {
		t.Fatalf("%+v %v", ws, err)
	}
	_, sse, err := decode(SSEChannel, []byte(`{"headers":{"tenant-id":"12"},"message":{"messageType":"a"}}`))
	if err != nil || sse.TenantID != nil {
		t.Fatalf("%+v %v", sse, err)
	}
	for _, s := range []string{`{"messageType":"a","tenantId":"oops"}`, `{"messageType":"a","userId":1.1}`} {
		if _, _, err := decode(WebSocketChannel, []byte(s)); err == nil {
			t.Fatal(s)
		}
	}
}

// 缺少或为 null 的字段照常投递，编号为空串的目标按没有指定处理（Java 的消息类字段都可以为 null）。
func TestWireNullFields(t *testing.T) {
	for channel, samples := range map[string][]string{
		WebSocketChannel: {`{"userType":2,"messageContent":"c"}`,
			`{"sessionId":"","userType":2,"messageType":null,"messageContent":"c","eventId":null,"timestamp":null}`},
		SSEChannel: {`{"message":{"userType":2,"messageContent":"c"}}`,
			`{"message":{"connectionId":"","userType":2,"messageType":null,"messageContent":"c","eventId":null,"timestamp":null}}`},
	} {
		for _, sample := range samples {
			target, p, err := decode(channel, []byte(sample))
			if err != nil || target != nil || !reflect.DeepEqual(p, Push{UserType: new(2), Content: new("c")}) {
				t.Errorf("%s: %+v %v", sample, p, err)
			}
		}
	}
}
