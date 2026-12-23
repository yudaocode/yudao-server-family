package mq

import (
	"reflect"
	"testing"

	"yudao-server-family/go/internal/framework/common/util/str"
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

// 租户头不是编号时不会变成所有租户都收到的广播；各中间件的处理见 parse 的注释（Java 实跑：output/opus56-go/bus-probe）。
func TestIllegalTenantHeader(t *testing.T) {
	for _, channel := range []string{WebSocketChannel, SSEChannel} {
		for _, tenant := range []string{"null", "1"} {
			body := `{"userType":2,"messageType":"a","tenantId":` + tenant + `}`
			wrap := func(header string) []byte {
				envelope := `{"headers":{"tenant-id":"` + header + `"},`
				if channel == SSEChannel {
					return []byte(envelope + `"message":` + body + `}`)
				}
				return []byte(envelope + body[1:])
			}
			if _, p, err := decode(channel, wrap("oops")); err == nil {
				t.Errorf("%s 报文租户 %s：Redis 非法租户头应丢弃，得到 %+v", channel, tenant, p)
			}
			if _, _, err := decode(channel, wrap("")); err != nil {
				t.Errorf("%s 报文租户 %s：Redis 空租户头应照常投递，得到 %v", channel, tenant, err)
			}
			for _, sender := range []string{"kafka", "rabbitmq", "rocketmq"} {
				for _, header := range []*string{nil, new(""), new("oops")} {
					want := header == nil || sender == "rocketmq" && (*header == "" || tenant == "1")
					_, p, err := parse(sender, channel, []byte(body), header)
					if (err == nil) != want || want && (p.TenantID != nil) != (tenant == "1") {
						t.Errorf("%s %s 报文租户 %s 租户头 %s：投递应为 %v，得到 %v", sender, channel, tenant, str.Value(header), want, err)
					}
				}
			}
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
