"""注册与扫码登录的 HTTP E2E（主实例）：注册开关、租户账号额度、账号唯一、图形验证码与登录日志；二维码的生成、
等待、确认、领取一次、租户隔离、领取凭证校验与访问日志不记请求参数。

断言来源（Java 基线 9be291b8）：AuthController#register / createAuthQrcode / confirmAuthQrcode / qrcodeLogin、
AdminAuthServiceImpl#register / qrcodeLogin、AdminUserServiceImpl#registerUser（system.user.register-enabled 的值
必须是 "true"）、AdminAuthQrcodeServiceImpl、AdminAuthQrcodeRedisDAO（auth_qrcode:{id}:{tenantId}，180 秒，Hash 的
status / secretHash / userId）、AuthRegisterReqVO、AuthQrcode*ReqVO 的校验文案、ErrorCodeConstants。
断言沿用 e2e/go/test_auth_register_qrcode.py（同一 Java 基线）。
"""

import hashlib
import secrets
import unittest

from e2e_support import (_docker, captcha_enabled, create_admin, create_tenant, create_user, env, redis_ttl, request,
                         root_admin, run_sql, sql_string)
from test_auth_login import PERMISSION_INFO, UNAUTHORIZED, bearer, login, login_logs, solve_block_puzzle, tenant_headers
from test_infra_apilog import access_rows
from test_system_admin import error, invalid, ok, root_token, tag

REGISTER = "/admin-api/system/auth/register"
CREATE_QRCODE = "/admin-api/system/auth/create-qrcode"
CONFIRM_QRCODE = "/admin-api/system/auth/confirm-qrcode"
QRCODE_LOGIN = "/admin-api/system/auth/qrcode-login"
REGISTER_KEY = "system.user.register-enabled"
QRCODE_INVALID = error(1_002_000_009, "二维码已失效或领取凭证不正确，请重新扫码")
QRCODE_ALREADY_CONFIRMED = error(1_002_000_010, "二维码已被其他用户确认，请重新扫码")


def redis_hash(key):
    """读取本轮专用 Redis 的 Hash，不存在时为空字典。"""
    output = _docker("exec", "-e", "REDISCLI_AUTH", env("E2E_REDIS_CONTAINER"), "redis-cli", "--raw", "HGETALL", key,
                     extra_env={"REDISCLI_AUTH": env("E2E_REDIS_PASSWORD")})
    lines = output.splitlines()
    return dict(zip(lines[0::2], lines[1::2]))


def register_body(username, nickname="e2e 注册", password="pass1234"):
    body = {"username": username, "nickname": nickname, "password": password}
    if captcha_enabled():
        body["captchaVerification"] = solve_block_puzzle()
    return body


def register(tenant_id, body, headers=None):
    return request("POST", REGISTER, headers={**tenant_headers(tenant_id), **(headers or {})}, body=body)


def set_register_enabled(value):
    """注册开关是全局参数（无租户列）；value 为 None 时逻辑删除这条参数。"""
    if value is None:
        run_sql(f"UPDATE infra_config SET deleted = b'1' WHERE config_key = {sql_string(REGISTER_KEY)};")
    else:
        run_sql(f"UPDATE infra_config SET value = {sql_string(value)}, deleted = b'0' "
                f"WHERE config_key = {sql_string(REGISTER_KEY)};")


def create_qrcode(tenant_id, headers=None):
    body = request("POST", CREATE_QRCODE, headers={**tenant_headers(tenant_id), **(headers or {})})
    assert body["code"] == 0, body
    return body["data"]


def confirm(token, qrcode_id, tenant_id=None):
    return request("POST", CONFIRM_QRCODE, headers=bearer(token, tenant_id), body={"qrcodeId": qrcode_id})


def poll(tenant_id, qrcode_id, secret, headers=None):
    return request("POST", QRCODE_LOGIN, headers={**tenant_headers(tenant_id), **(headers or {})},
                   body={"qrcodeId": qrcode_id, "secret": secret})


class RegisterTest(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.tenant = create_tenant("e2e-register-" + tag())

    def user_count(self, username):
        return int(run_sql(f"SELECT COUNT(*) FROM system_users WHERE tenant_id = {self.tenant} "
                           f"AND username = {sql_string(username)};")[0][0])

    def test_register_logs_in_and_rejects_duplicate(self):
        username = "e2ereg" + tag()
        body = register(self.tenant, register_body(username, nickname="新同学"))
        self.assertEqual(body["code"], 0, body)
        self.assertEqual(list(body["data"]), ["userId", "accessToken", "refreshToken", "expiresTime"])
        user_id = body["data"]["userId"]
        # 匿名注册没有操作人：creator 取列默认值空串
        row = run_sql(f"SELECT username, nickname, status, tenant_id, password LIKE '$2a$%', creator = '', "
                      f"login_ip IS NOT NULL FROM system_users WHERE id = {user_id};")
        self.assertEqual(row, [[username, "新同学", "0", self.tenant, "1", "1", "1"]])
        self.assertEqual(login_logs(self.tenant, username), [["100", "0"]])
        self.assertEqual(run_sql(f"SELECT user_id FROM system_login_log WHERE tenant_id = {self.tenant} "
                                 f"AND username = {sql_string(username)};"), [[str(user_id)]])
        # 注册签发的令牌可用；新用户没有角色
        info = request("GET", PERMISSION_INFO, headers=bearer(body["data"]["accessToken"], self.tenant))
        self.assertEqual(info["code"], 0, info)
        self.assertEqual((info["data"]["user"]["id"], info["data"]["roles"]), (user_id, []))
        # 新密码可以登录
        self.assertEqual(login(username, "pass1234", headers=tenant_headers(self.tenant))["code"], 0)
        # 账号重复：不写登录日志、不插入
        self.assertEqual(register(self.tenant, register_body(username)), error(1_002_003_000, "用户账号已经存在"))
        self.assertEqual(self.user_count(username), 1)
        self.assertEqual(login_logs(self.tenant, username), [["100", "0"], ["100", "0"]])
        # 账号只在租户内唯一
        other = create_tenant("e2e-register-other-" + tag())
        self.assertEqual(register(other, register_body(username))["code"], 0)

    def test_register_switch(self):
        username = "e2eoff" + tag()
        try:
            for value in ("false", "TRUE", "", None):
                with self.subTest(value=value):
                    set_register_enabled(value)
                    self.assertEqual(register(self.tenant, register_body(username)),
                                     error(1_002_003_011, "注册功能已关闭"))
        finally:
            set_register_enabled("true")
        self.assertEqual(self.user_count(username), 0)
        self.assertEqual(login_logs(self.tenant, username), [])
        self.assertEqual(register(self.tenant, register_body(username))["code"], 0)

    def test_register_account_quota(self):
        run_sql(f"UPDATE system_tenant SET account_count = 1 WHERE id = {self.tenant};")
        create_user(self.tenant, "e2equota" + tag(), "pass1234")
        username = "e2eq" + tag()
        self.assertEqual(register(self.tenant, register_body(username)),
                         error(1_002_003_008, "创建用户失败，原因：超过租户最大租户配额(1)！"))
        self.assertEqual(self.user_count(username), 0)

    def test_register_validation(self):
        cases = [
            ({"nickname": "n", "password": "pass1234"}, "用户账号不能为空"),
            ({"username": "  ", "nickname": "n", "password": "pass1234"}, "用户账号不能为空"),
            ({"username": "ab", "nickname": "n", "password": "pass1234"}, "用户账号长度为 4-30 个字符"),
            ({"username": "ab_cd", "nickname": "n", "password": "pass1234"}, "用户账号由 数字、字母 组成"),
            ({"username": "abcd", "nickname": " ", "password": "pass1234"}, "用户昵称不能为空"),
            ({"username": "abcd", "nickname": "n" * 31, "password": "pass1234"}, "用户昵称长度不能超过 30 个字符"),
            ({"username": "abcd", "nickname": "n"}, "密码不能为空"),
            ({"username": "abcd", "nickname": "n", "password": "123"}, "密码长度为 4-16 位"),
        ]
        for body, message in cases:
            with self.subTest(body=body):
                self.assertEqual(register(self.tenant, body), invalid(message))
        self.assertEqual(request("POST", REGISTER, body=register_body("e2enotenant")),
                         error(400, "请求的租户标识未传递，请进行排查"))

    @unittest.skipUnless(captcha_enabled(), "验证码关闭时注册不校验验证码")
    def test_register_captcha(self):
        username = "e2ecap" + tag()
        body = {"username": username, "nickname": "n", "password": "pass1234"}
        self.assertEqual(register(self.tenant, body), invalid("验证码不能为空"))
        body["captchaVerification"] = "x"
        self.assertEqual(register(self.tenant, body),
                         error(1_002_000_008, "验证码不正确，原因：验证码已失效，请重新获取"))
        # 验证码不通过不写登录日志（与登录不同）、不插入
        self.assertEqual(login_logs(self.tenant, username), [])
        self.assertEqual(self.user_count(username), 0)
        # 票据只能用一次
        body["captchaVerification"] = solve_block_puzzle()
        self.assertEqual(register(self.tenant, body)["code"], 0)
        body["username"] = "e2ecap" + tag()
        self.assertEqual(register(self.tenant, body)["code"], 1_002_000_008)

    def test_register_password_not_in_access_log(self):
        agent = "e2e-register-" + tag()
        password = "Pw" + secrets.token_hex(5)
        body = register(self.tenant, register_body("e2elog" + tag(), password=password), headers={"User-Agent": agent})
        self.assertEqual(body["code"], 0, body)
        row = access_rows(agent)[0]
        self.assertEqual((row["request_url"], row["operate_name"]), ("/admin-api/system/auth/register", "注册用户"))
        self.assertNotIn(password, row["request_params"])


class QrcodeLoginTest(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.root = root_admin()
        self.tenant = str(self.root["tenant_id"])

    def test_create_confirm_and_claim_once(self):
        created = create_qrcode(self.tenant)
        self.assertEqual(list(created), ["qrcodeId", "secret", "qrContent", "expiresIn"])
        qrcode_id, secret = created["qrcodeId"], created["secret"]
        self.assertRegex(qrcode_id, "^[0-9a-f]{32}$")
        self.assertRegex(secret, "^[0-9a-f]{32}$")
        self.assertNotEqual(qrcode_id, secret)
        # 二维码内容不含领取凭证；Redis 只存凭证摘要，键带租户
        self.assertEqual((created["qrContent"], created["expiresIn"]), ("YuDaoLogin:" + qrcode_id, 180))
        key = f"auth_qrcode:{qrcode_id}:{self.tenant}"
        self.assertEqual(redis_hash(key), {"status": "0", "secretHash": hashlib.sha256(secret.encode()).hexdigest()})
        self.assertTrue(0 < redis_ttl(key) <= 180)
        self.assertEqual(redis_hash("auth_qrcode:" + qrcode_id), {})

        # 等待确认；凭证不正确
        self.assertEqual(poll(self.tenant, qrcode_id, secret), ok({"status": 0, "login": None}))
        self.assertEqual(poll(self.tenant, qrcode_id, "0" * 32), QRCODE_INVALID)
        # 确认要求登录；同一用户重复确认成功，其他用户不能覆盖
        self.assertEqual(request("POST", CONFIRM_QRCODE, headers=tenant_headers(self.tenant),
                                 body={"qrcodeId": qrcode_id}), UNAUTHORIZED)
        self.assertEqual(confirm(root_token(), qrcode_id), ok(True))
        self.assertEqual(confirm(root_token(), qrcode_id), ok(True))
        other = "e2eqrb" + tag()
        create_admin(self.tenant, other, "pass1234")
        other_token = login(other, "pass1234")["data"]["accessToken"]
        self.assertEqual(confirm(other_token, qrcode_id), QRCODE_ALREADY_CONFIRMED)
        self.assertEqual(redis_hash(key)["userId"], str(self.root["user_id"]))
        # 别的租户读不到这个二维码，也不会消费它
        stranger = create_tenant("e2e-qr-stranger-" + tag())
        self.assertEqual(poll(stranger, qrcode_id, secret), QRCODE_INVALID)
        self.assertEqual(poll(self.tenant, qrcode_id, "0" * 32), QRCODE_INVALID)

        logs_before = login_logs(self.tenant, self.root["username"])
        claimed = poll(self.tenant, qrcode_id, secret)
        self.assertEqual(claimed["code"], 0, claimed)
        self.assertEqual(claimed["data"]["status"], 1)
        login_vo = claimed["data"]["login"]
        self.assertEqual(list(login_vo), ["userId", "accessToken", "refreshToken", "expiresTime"])
        self.assertEqual(login_vo["userId"], self.root["user_id"])
        self.assertEqual(request("GET", PERMISSION_INFO, headers=bearer(login_vo["accessToken"]))["code"], 0)
        self.assertEqual(login_logs(self.tenant, self.root["username"]), [["105", "0"]] + logs_before)
        # 只能领取一次；领取后不能再确认
        self.assertEqual(redis_hash(key), {})
        self.assertEqual(poll(self.tenant, qrcode_id, secret), QRCODE_INVALID)
        self.assertEqual(confirm(root_token(), qrcode_id), QRCODE_INVALID)

    def test_unknown_and_deleted_user(self):
        self.assertEqual(confirm(root_token(), "f" * 32), QRCODE_INVALID)
        self.assertEqual(poll(self.tenant, "f" * 32, "f" * 32), QRCODE_INVALID)
        # 确认后用户被删除：领取时报用户不存在，二维码已被消费
        username = "e2eqrdel" + tag()
        user_id = create_admin(self.tenant, username, "pass1234")
        token = login(username, "pass1234")["data"]["accessToken"]
        created = create_qrcode(self.tenant)
        self.assertEqual(confirm(token, created["qrcodeId"]), ok(True))
        run_sql(f"UPDATE system_users SET deleted = b'1' WHERE id = {user_id};")
        self.assertEqual(poll(self.tenant, created["qrcodeId"], created["secret"]), error(1_002_003_003, "用户不存在"))
        self.assertEqual(redis_hash(f"auth_qrcode:{created['qrcodeId']}:{self.tenant}"), {})
        self.assertEqual(login_logs(self.tenant, username), [["100", "0"]])

    def test_validation(self):
        good = "a" * 32
        confirm_cases = [({}, "二维码编号不能为空"), ({"qrcodeId": ""}, "二维码编号不能为空"),
                         ({"qrcodeId": "A" * 32}, "二维码编号格式不正确"), ({"qrcodeId": "a" * 31}, "二维码编号格式不正确")]
        for body, message in confirm_cases:
            with self.subTest(body=body):
                self.assertEqual(request("POST", CONFIRM_QRCODE, headers=bearer(root_token()), body=body),
                                 invalid(message))
        poll_cases = [({"secret": good}, "二维码编号不能为空"), ({"qrcodeId": "g" * 32, "secret": good}, "二维码编号格式不正确"),
                      ({"qrcodeId": good}, "领取凭证不能为空"), ({"qrcodeId": good, "secret": good + "0"}, "领取凭证格式不正确")]
        for body, message in poll_cases:
            with self.subTest(body=body):
                self.assertEqual(request("POST", QRCODE_LOGIN, headers=tenant_headers(self.tenant), body=body),
                                 invalid(message))
        # 未登录先于参数校验
        self.assertEqual(request("POST", CONFIRM_QRCODE, headers=tenant_headers(self.tenant), body={}), UNAUTHORIZED)
        self.assertEqual(request("POST", CREATE_QRCODE), error(400, "请求的租户标识未传递，请进行排查"))

    def test_access_log_skips_request_params(self):
        agent = "e2e-qrcode-" + tag()
        created = create_qrcode(self.tenant, headers={"User-Agent": agent})
        self.assertEqual(poll(self.tenant, created["qrcodeId"], created["secret"], headers={"User-Agent": agent}),
                         ok({"status": 0, "login": None}))
        rows = access_rows(agent, count=2)
        self.assertEqual(sorted((row["request_url"], row["operate_name"], row["request_params"]) for row in rows),
                         [(CREATE_QRCODE, "生成扫码登录二维码", None), (QRCODE_LOGIN, "电脑轮询领取扫码登录结果", None)])


if __name__ == "__main__":
    unittest.main()
