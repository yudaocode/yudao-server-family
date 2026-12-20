package auth

import (
	"context"
	"errors"
	"os"
	"testing"
	"time"

	goredis "github.com/redis/go-redis/v9"

	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/enums"
)

func TestQrcodeKeyAndDigest(t *testing.T) {
	id := "0123456789abcdef0123456789abcdef"
	if got := qrcodeKey(tenant.Of(7), id); got != "auth_qrcode:"+id+":7" {
		t.Errorf("租户键 = %q", got)
	}
	if got := qrcodeKey(tenant.Ignore("test"), id); got != "auth_qrcode:"+id {
		t.Errorf("忽略租户键 = %q", got)
	}
	// hutool DigestUtil.sha256Hex("abc")
	if got := sha256Hex("abc"); got != "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad" {
		t.Errorf("sha256Hex = %q", got)
	}
	if a, b := simpleUUID(), simpleUUID(); len(a) != 32 || a == b || !qrcodeHex(a) {
		t.Errorf("simpleUUID = %q, %q", a, b)
	}
}

func qrcodeHex(text string) bool {
	for _, r := range text {
		if (r < '0' || r > '9') && (r < 'a' || r > 'f') {
			return false
		}
	}
	return true
}

func TestRegisterAndQrcodeRequestValidation(t *testing.T) {
	str := func(s string) *string { return &s }
	good := "0123456789abcdef0123456789abcdef"
	cases := []struct {
		request any
		message string
	}{
		{&AuthRegisterReqVO{Nickname: str("n"), Password: str("pass")}, "请求参数不正确:用户账号不能为空"},
		{&AuthRegisterReqVO{Username: str("ab1"), Nickname: str("n"), Password: str("pass")}, "请求参数不正确:用户账号长度为 4-30 个字符"},
		{&AuthRegisterReqVO{Username: str("ab_1"), Nickname: str("n"), Password: str("pass")}, "请求参数不正确:用户账号由 数字、字母 组成"},
		{&AuthRegisterReqVO{Username: str("abcd"), Nickname: str(" "), Password: str("pass")}, "请求参数不正确:用户昵称不能为空"},
		{&AuthRegisterReqVO{Username: str("abcd"), Nickname: str("一二三四五六七八九十一二三四五六七八九十一二三四五六七八九十一"), Password: str("pass")}, "请求参数不正确:用户昵称长度不能超过 30 个字符"},
		{&AuthRegisterReqVO{Username: str("abcd"), Nickname: str("n"), Password: str("")}, "请求参数不正确:密码不能为空"},
		{&AuthRegisterReqVO{Username: str("abcd"), Nickname: str("n"), Password: str("12345678901234567")}, "请求参数不正确:密码长度为 4-16 位"},
		{&AuthRegisterReqVO{Username: str("abcd"), Nickname: str("一二三四五六七八九十一二三四五六七八九十一二三四五六七八九十"), Password: str("pass")}, ""},
		{&AuthQrcodeConfirmReqVO{}, "请求参数不正确:二维码编号不能为空"},
		{&AuthQrcodeConfirmReqVO{QrcodeID: str("0123456789ABCDEF0123456789ABCDEF")}, "请求参数不正确:二维码编号格式不正确"},
		{&AuthQrcodeConfirmReqVO{QrcodeID: &good}, ""},
		{&AuthQrcodePollReqVO{QrcodeID: &good}, "请求参数不正确:领取凭证不能为空"},
		{&AuthQrcodePollReqVO{QrcodeID: &good, Secret: str(good + "0")}, "请求参数不正确:领取凭证格式不正确"},
		{&AuthQrcodePollReqVO{QrcodeID: &good, Secret: &good}, ""},
	}
	for _, c := range cases {
		if got := message(web.Validate(c.request)); got != c.message {
			t.Errorf("%+v: 得到 %q，期望 %q", c.request, got, c.message)
		}
	}
}

// Redis 测试只连环境变量 YUDAO_TEST_REDIS_URL 给的实例，没有则跳过；只写、删 auth_qrcode:{随机编号}:* 键。
func TestQrcodeStoreLua(t *testing.T) {
	raw := os.Getenv("YUDAO_TEST_REDIS_URL")
	if raw == "" {
		t.Skip("未设置 YUDAO_TEST_REDIS_URL，跳过扫码登录 Redis 测试")
	}
	opts, err := goredis.ParseURL(raw)
	if err != nil {
		t.Fatal(err)
	}
	rdb := goredis.NewClient(opts)
	t.Cleanup(func() { _ = rdb.Close() })
	ctx := context.Background()
	store := NewQrcodeStore(rdb)
	scope, other := tenant.Of(1), tenant.Of(2)
	id, secretHash := simpleUUID(), sha256Hex("secret")
	t.Cleanup(func() { rdb.Del(ctx, qrcodeKey(scope, id), qrcodeKey(other, id)) })
	code := func(err error) int {
		var service *exception.ServiceError
		if errors.As(err, &service) {
			return service.Code
		}
		return 0
	}

	if err := store.create(ctx, scope, id, secretHash); err != nil {
		t.Fatal(err)
	}
	if ttl := rdb.TTL(ctx, qrcodeKey(scope, id)).Val(); ttl <= 170*time.Second || ttl > qrcodeExpire {
		t.Fatalf("TTL = %v", ttl)
	}
	// 同编号不覆盖
	if err := store.create(ctx, scope, id, sha256Hex("x")); code(err) != enums.AuthQrcodeInvalid.Code {
		t.Fatalf("重复创建 = %v", err)
	}
	if status, _, err := store.poll(ctx, scope, id, secretHash); err != nil || status != enums.AuthQrcodeStatusWaiting {
		t.Fatalf("等待 = %d, %v", status, err)
	}
	if _, _, err := store.poll(ctx, scope, id, sha256Hex("wrong")); code(err) != enums.AuthQrcodeInvalid.Code {
		t.Fatalf("凭证错误 = %v", err)
	}
	if err := store.confirm(ctx, other, id, 9); code(err) != enums.AuthQrcodeInvalid.Code {
		t.Fatalf("别的租户确认 = %v", err)
	}
	if err := store.confirm(ctx, scope, id, 9); err != nil {
		t.Fatal(err)
	}
	if err := store.confirm(ctx, scope, id, 9); err != nil {
		t.Fatalf("同一用户重复确认 = %v", err)
	}
	if err := store.confirm(ctx, scope, id, 10); code(err) != enums.AuthQrcodeAlreadyConfirmed.Code {
		t.Fatalf("其他用户确认 = %v", err)
	}
	status, userID, err := store.poll(ctx, scope, id, secretHash)
	if err != nil || status != enums.AuthQrcodeStatusConfirmed || userID != 9 {
		t.Fatalf("领取 = %d, %d, %v", status, userID, err)
	}
	if _, _, err := store.poll(ctx, scope, id, secretHash); code(err) != enums.AuthQrcodeInvalid.Code {
		t.Fatalf("重复领取 = %v", err)
	}
	if err := store.confirm(ctx, scope, id, 9); code(err) != enums.AuthQrcodeInvalid.Code {
		t.Fatalf("领取后确认 = %v", err)
	}
}
