"""clickWord 与 pictureWord 两种验证码的 HTTP E2E（各自一个服务实例，与主实例共用库与 Redis）。

断言来源：AJ-Captcha 2.0.0 ClickWordCaptchaServiceImpl（3 个点，容差 HAN_ZI_SIZE = 25）、yudao
PictureWordCaptchaServiceImpl（4 位字母数字，Redis 值为「文字,密钥」，忽略大小写比较，票据用明文输入加密）、
AbstractCaptchaService#verification（二级票据 RUNNING:CAPTCHA:second-{AES(token---明文)}）。
关闭验证码（--server-env YUDAO_CAPTCHA_ENABLE=false）时验证码接口照常工作，登录不校验票据。
与 e2e/go/test_captcha_modes.py 的断言相同。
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

    def test_success_and_login(self):
        token, key, points = self.get()
        answer = [{"x": p["x"] + 10, "y": p["y"] - 10} for p in points]
        checked = self.check(token, key, answer)
        self.assertEqual((checked["repCode"], checked["repData"]["result"]), ("0000", True))
        verification = aes_encrypt(token + "---" + compact(answer), key)
        self.assertEqual(login_with(self.base, verification)["code"], 0)
        self.assertEqual(login_with(self.base, verification)["code"], reused_ticket_code())

    def test_wrong_count_and_offset(self):
        token, key, points = self.get()
        self.assertEqual(self.check(token, key, points[:2])["repCode"], "6111")
        self.assertEqual(self.check(token, key, points)["repCode"], "6110")
        token, key, points = self.get()
        self.assertEqual(self.check(token, key, points + [{"x": 1, "y": 1}])["repCode"], "6111")
        token, key, points = self.get()
        shifted = [dict(points[0]), dict(points[1]), {"x": points[2]["x"], "y": points[2]["y"] + 26}]
        self.assertEqual(self.check(token, key, shifted)["repCode"], "6111")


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
