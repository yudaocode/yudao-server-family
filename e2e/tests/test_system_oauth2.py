"""System OAuth2 管理端的 HTTP E2E（主实例）。"""

import unittest

from system_oauth2 import (
    OAuth2ClientCases, OAuth2TokenCases,
)


class OAuth2ClientTest(OAuth2ClientCases, unittest.TestCase):
    pass


class OAuth2TokenTest(OAuth2TokenCases, unittest.TestCase):
    pass


if __name__ == "__main__":
    unittest.main()
