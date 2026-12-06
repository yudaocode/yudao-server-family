"""PHP E2E 的用例入口：由 e2e/php/run.sh 以白名单环境调用。

共用的契约用例目前在 e2e/go（租户、登录、验证码三种模式、WebSocket、SSE），只读引用，不复制、不修改；
e2e/php 只放 PHP 专属的用例（ThinkPHP 路由加固、PHP 已登记的差异、推送网关）。两处的 e2e_support 都取 e2e/go 的同一份。
e2e/go 的用例随 Go 的实现演进；其中断言了 PHP 本阶段没有实现的功能的，按 EXCLUDED 显式排除并在输出里列出原因，
PHP 的实际行为由 e2e/php 的用例断言。
用法：python3 -I -B run_tests.py <模块名>...（模块在 e2e/go 或 e2e/php 下）
"""

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
GO_DIR = os.path.join(os.path.dirname(HERE), "go")

# 排除清单：每项是（用例编号或用例类的若干写法，原因）（php/AGENTS.md 第 13 节「与 Java 的差异」）。写到类名时排除整个类。
# 同一项列出 e2e/go 已提交版本与工作区版本的不同名称，任一匹配即生效；所在模块已加载却一个都没匹配到时报错退出，
# 防止 e2e/go 改名后排除项悄悄失效。
EXCLUDED = [
    (("test_auth_login.AuthLoginTest.test_social_binding_is_not_implemented",  # e2e/go 已提交：断言 501，与下面重复
      "test_auth_login.AuthLoginTest.test_social_binding_after_password"),  # e2e/go 改为照 Java 断言社交平台未配置
     "登录时绑定社交账号不在 PHP 本阶段，返回 501，由 e2e/php/test_php_differences.py 断言（不重复执行）"),
    (("test_infra_websocket.NoticePushTest",), "通知公告模块（/system/notice/*）还没有实现"),
    (("test_infra_sse.SseEnabledTest.test_notice_push_over_sse",), "通知公告模块（/system/notice/*）还没有实现"),
]


def _excluded_entry(test_id):
    for index, (ids, _) in enumerate(EXCLUDED):
        for key in ids:
            if test_id == key or test_id.startswith(key + "."):
                return index
    return None


def _flatten(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from _flatten(item)
        else:
            yield item


def main(names):
    if not names:
        print("用法：run_tests.py <模块名>...", file=sys.stderr)
        return 2
    # e2e/php 在前：PHP 专属模块优先；e2e_support 只存在于 e2e/go
    sys.path[:0] = [HERE, GO_DIR]
    loaded = unittest.defaultTestLoader.loadTestsFromNames(names)
    suite = unittest.TestSuite()
    excluded = []
    modules = set()
    matched = set()
    for test in _flatten(loaded):
        modules.add(test.id().split(".", 1)[0])
        entry = _excluded_entry(test.id())
        if entry is None:
            suite.addTest(test)
        else:
            excluded.append((test.id(), entry))
            matched.add(entry)
    stale = [ids for index, (ids, _) in enumerate(EXCLUDED)
             if index not in matched and ids[0].split(".", 1)[0] in modules]
    if stale:
        for ids in stale:
            print(f"排除项没有匹配到用例（e2e/go 可能改了名称）：{' / '.join(ids)}", file=sys.stderr)
        return 2
    for test_id, entry in excluded:
        print(f"排除 {test_id}：{EXCLUDED[entry][1]}", file=sys.stderr)
    result = unittest.TextTestRunner(verbosity=2, stream=sys.stderr).run(suite)
    print(f"运行 {result.testsRun} 个，排除 {len(excluded)} 个", file=sys.stderr)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
