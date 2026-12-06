"""Infra Redis 监控的 HTTP E2E（与 e2e/go 同名用例相同）：/admin-api/infra/redis/get-monitor-info 对本轮专用 Redis 的 INFO、DBSIZE、
INFO commandstats。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：RedisController（权限 infra:redis:get-monitor-info，
不忽略租户）、RedisConvert#build（command 去掉 cmdstat_，calls、usec 按 Long 解析）、RedisMonitorRespVO（字段顺序
info、dbSize、commandStats）。info 是 Properties：键值与 redis-cli 的 INFO 一致（去掉注释与空行），键的顺序按
ConcurrentHashMap 的遍历顺序，由单元测试 nodejs/src/framework/lang/java-properties.spec.ts（与 Go
internal/framework/javaprops 同一份 JDK 17 探针数据）对照，这里不重复。
"""

import unittest

from e2e_support import _docker, create_tenant, env, request
from test_auth_login import UNAUTHORIZED
from test_system_admin import FORBIDDEN, api, granted_user, login_token, root_token, tag


def redis_cli(*args):
    return _docker("exec", "-e", "REDISCLI_AUTH", env("E2E_REDIS_CONTAINER"), "redis-cli", *args,
                   extra_env={"REDISCLI_AUTH": env("E2E_REDIS_PASSWORD")})


def info_pairs(text):
    pairs = {}
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            key, _, value = line.partition(":")
            pairs[key] = value
    return pairs


class RedisMonitorTest(unittest.TestCase):
    maxDiff = None

    def test_monitor_info(self):
        # 先登录：首次取 root 令牌会写访问令牌、刷新令牌的键；之后的监控请求本身不写 Redis，键数只会因过期减少
        root_token()
        before = int(redis_cli("DBSIZE").strip())
        body = api("GET", "/infra/redis/get-monitor-info")
        after = int(redis_cli("DBSIZE").strip())
        self.assertEqual(body["code"], 0, body)
        data = body["data"]
        self.assertEqual(list(data), ["info", "dbSize", "commandStats"])
        # 键过期只会让数量减少
        self.assertTrue(after <= data["dbSize"] <= before, (before, data["dbSize"], after))

        info = data["info"]
        expected = info_pairs(redis_cli("INFO"))
        self.assertEqual(set(info), set(expected))
        for key in ("redis_version", "redis_mode", "os", "maxmemory_policy", "role"):
            self.assertEqual(info[key], expected[key], key)
        self.assertTrue(all(isinstance(value, str) for value in info.values()))
        # INFO 的文本顺序是分节顺序，Properties 按哈希表的顺序：两者不同
        self.assertNotEqual(list(info), list(expected))

        stats = data["commandStats"]
        self.assertTrue(stats)
        for stat in stats:
            self.assertEqual(list(stat), ["command", "calls", "usec"])
            self.assertIsInstance(stat["calls"], int)
            self.assertIsInstance(stat["usec"], int)
            self.assertFalse(stat["command"].startswith("cmdstat_"), stat)
        commands = {stat["command"]: stat for stat in stats}
        self.assertGreaterEqual(commands["info"]["calls"], 2)
        # 之后的 redis-cli 统计是同一份计数，只会更大（redis-cli 的 AUTH 等命令可能新增条目）
        later = {key[len("cmdstat_"):]: value for key, value in info_pairs(redis_cli("INFO", "commandstats")).items()}
        self.assertLessEqual(set(commands), set(later))
        for command, stat in commands.items():
            self.assertLessEqual(stat["calls"], int(later[command].split("calls=")[1].split(",")[0]), command)

    def test_permission_and_login(self):
        tenant = create_tenant("e2e-redis-" + tag())
        _, _, username, password = granted_user(tenant, ["infra:redis:get-key-list"])
        token = login_token(tenant, username, password)
        self.assertEqual(api("GET", "/infra/redis/get-monitor-info", token=token, tenant_id=tenant), FORBIDDEN)
        _, _, username, password = granted_user(tenant, ["infra:redis:get-monitor-info"])
        token = login_token(tenant, username, password)
        self.assertEqual(api("GET", "/infra/redis/get-monitor-info", token=token, tenant_id=tenant)["code"], 0)
        self.assertEqual(request("GET", "/admin-api/infra/redis/get-monitor-info"), UNAUTHORIZED)


if __name__ == "__main__":
    unittest.main()
