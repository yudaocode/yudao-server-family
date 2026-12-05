"""run.sh 传给用例的配置自检：--server-env 按行传递，值里的空格原样保留，布尔配置按服务（Go strconv.ParseBool）解析。"""

import os
import re
import unittest

from e2e_support import captcha_enabled, server_env


class RunnerEnvTest(unittest.TestCase):

    def test_server_env_lines(self):
        lines = [line for line in os.environ.get("E2E_SERVER_ENV", "").split("\n") if line]
        self.assertEqual(len(lines), int(os.environ.get("E2E_SERVER_ENV_COUNT", "0")), lines)
        for line in lines:
            key, sep, _ = line.partition("=")
            self.assertEqual(sep, "=", line)
            self.assertRegex(key, r"^YUDAO_[A-Z0-9_]+$")
            self.assertNotIn(key, ("YUDAO_DATABASE_URL", "YUDAO_REDIS_URL", "YUDAO_SERVER_ADDR", "YUDAO_CAPTCHA_TYPE",
                                   "YUDAO_LOG_LEVEL"))
        self.assertEqual(set(server_env()), {line.partition("=")[0] for line in lines})

    def test_captcha_flag_parses(self):
        value = server_env().get("YUDAO_CAPTCHA_ENABLE", "")
        expected = value == "" or re.fullmatch(r"1|t|T|TRUE|true|True", value) is not None
        self.assertEqual(captcha_enabled(), expected)


if __name__ == "__main__":
    unittest.main()
