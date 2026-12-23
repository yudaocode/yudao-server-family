"""clickWord 与 pictureWord 两种验证码的 HTTP E2E（各自一个服务实例，与主实例共用库与 Redis）。

断言来源：AJ-Captcha 2.0.0 ClickWordCaptchaServiceImpl（3 个点，容差 HAN_ZI_SIZE = 25；取出挑战即作废，按挑战的点依次
比较：多交的点忽略，先遇到错点是 6111；前面都对但只交 1、2 个点时下标越界，交 0 个点时 `[]` 解析成含一个 null 的列表、
比较时空指针，都按系统异常）、yudao
PictureWordCaptchaServiceImpl（4 位字母数字，Redis 值为「文字,密钥」，忽略大小写比较，票据用明文输入加密）、
AbstractCaptchaService#verification（二级票据 RUNNING:CAPTCHA:second-{AES(token---明文)}）。
关闭验证码（--server-env YUDAO_CAPTCHA_ENABLE=false）时验证码接口照常工作，登录不校验票据。
"""

import json
import unittest

from e2e_support import aes_encrypt, env, redis_get, request, reused_ticket_code, root_admin

LOGIN = "/admin-api/system/auth/login"


def compact(value):
    return json.dumps(value, separators=(",", ":"))


def login_with(base_url, verification):
    root = root_admin()
    return request("POST", LOGIN, base_url=base_url, headers={"tenant-id": str(root["tenant_id"])},
                   body={"username": root["username"], "password": root["password"],
                         "captchaVerification": verification})


class ClickWordTest(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.base = env("E2E_BASE_URL_CLICK_WORD")

    def get(self):
        body = request("POST", "/admin-api/system/captcha/get", base_url=self.base,
                       body={"captchaType": "clickWord"})
        self.assertEqual(body["repCode"], "0000", body)
        data = body["repData"]
        self.assertEqual(len(data["wordList"]), 3)
        self.assertIsNone(data["jigsawImageBase64"])
        points = json.loads(redis_get("RUNNING:CAPTCHA:" + data["token"]))
        self.assertEqual(len(points), 3)
        self.assertTrue(all(point["secretKey"] == data["secretKey"] for point in points))
        return data["token"], data["secretKey"], [{"x": p["x"], "y": p["y"]} for p in points]

    def check(self, token, key, points):
        return request("POST", "/admin-api/system/captcha/check", base_url=self.base,
                       body={"captchaType": "clickWord", "token": token, "pointJson": aes_encrypt(compact(points), key)})

    def assert_passed_once(self, token, key, answer):
        """通过后挑战作废，票据（用提交的完整明文加密）只能登录一次。"""
        checked = self.check(token, key, answer)
        self.assertEqual((checked.get("repCode"), (checked.get("repData") or {}).get("result")), ("0000", True), checked)
        self.assertEqual(self.check(token, key, answer)["repCode"], "6110")
        verification = aes_encrypt(token + "---" + compact(answer), key)
        self.assertEqual(login_with(self.base, verification)["code"], 0)
        self.assertEqual(login_with(self.base, verification)["code"], reused_ticket_code())

    def assert_consumed(self, token, key, points, answer):
        """没有通过：挑战同样作废，再交正确答案是 6110；提交的内容换不到票据。"""
        self.assertEqual(self.check(token, key, points)["repCode"], "6110")
        for plain in (answer, points):
            verification = aes_encrypt(token + "---" + compact(plain), key)
            self.assertEqual(login_with(self.base, verification)["code"], reused_ticket_code())

    def test_success_and_login(self):
        token, key, points = self.get()
        self.assert_passed_once(token, key, [{"x": p["x"] + 10, "y": p["y"] - 10} for p in points])

    def test_extra_points_are_ignored(self):
        for extra in (1, 100):
            with self.subTest(extra=extra):
                token, key, points = self.get()
                self.assert_passed_once(token, key, points + [{"x": 1, "y": 1}] * extra)

    def test_missing_point_after_correct_ones_is_system_error(self):
        for count in (2, 1, 0):
            with self.subTest(count=count):
                token, key, points = self.get()
                body = self.check(token, key, points[:count])
                self.assertEqual((body.get("code"), body.get("msg"), body.get("repCode")), (500, "系统异常", None), body)
                self.assert_consumed(token, key, points, points[:count])

    def test_first_wrong_point_fails_whatever_the_count(self):
        def wrong(point):
            return {"x": point["x"], "y": point["y"] + 26}

        cases = {
            "第三点偏 26": lambda p: [p[0], p[1], wrong(p[2])],
            "只交一点且偏 26": lambda p: [wrong(p[0])],
            "交两点、第二点偏 26": lambda p: [p[0], wrong(p[1])],
            "错点在前、后面补齐正确三点": lambda p: [wrong(p[0]), *p],
        }
        for name, build in cases.items():
            with self.subTest(name):
                token, key, points = self.get()
                answer = build(points)
                self.assertEqual(self.check(token, key, answer).get("repCode"), "6111")
                self.assert_consumed(token, key, points, answer)


class PictureWordTest(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.base = env("E2E_BASE_URL_PICTURE_WORD")

    def get(self):
        body = request("POST", "/admin-api/system/captcha/get", base_url=self.base,
                       body={"captchaType": "pictureWord"})
        self.assertEqual(body["repCode"], "0000", body)
        data = body["repData"]
        self.assertTrue(data["originalImageBase64"])
        self.assertIsNone(data["jigsawImageBase64"])
        code, _, key = redis_get("RUNNING:CAPTCHA:" + data["token"]).partition(",")
        self.assertRegex(code, "^[A-Z2-9]{4}$")
        self.assertEqual(key, data["secretKey"])
        return data["token"], key, code

    def check(self, token, value):
        return request("POST", "/admin-api/system/captcha/check", base_url=self.base,
                       body={"captchaType": "pictureWord", "token": token, "pointJson": value})

    def test_case_insensitive_success_and_login(self):
        token, key, code = self.get()
        typed = code.lower()
        self.assertEqual(self.check(token, typed)["repCode"], "0000")
        self.assertEqual(self.check(token, typed)["repCode"], "6110")
        verification = aes_encrypt(token + "---" + typed, key)
        self.assertEqual(login_with(self.base, verification)["code"], 0)
        self.assertEqual(login_with(self.base, verification)["code"], reused_ticket_code())

    def test_wrong_code_consumes_challenge(self):
        token, _, code = self.get()
        self.assertEqual(self.check(token, "0000")["repCode"], "6111")
        self.assertEqual(self.check(token, code)["repCode"], "6110")


if __name__ == "__main__":
    unittest.main()
