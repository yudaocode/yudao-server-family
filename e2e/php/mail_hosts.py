"""PHP 运行 e2e/go 邮件用例（test_system_mail）时的 SMTP 地址换算。

用例进程里的 SMTP 接收端（SmtpSink）只绑宿主机 127.0.0.1 的随机端口，账号的 host 写 127.0.0.1；PHP 的 FPM 在本轮
Docker 网络里，连 127.0.0.1 是容器自己。加载用例模块后替换它的 account_body()：host 为 127.0.0.1 时改成
E2E_MAIL_SMTP_HOST（run.sh 传 host.docker.internal，Docker Desktop 把它转到宿主回环）。端口、断言与请求内容不变；
「连接被拒」用例连的是宿主机上已关闭的端口，经 host.docker.internal 同样得到 ECONNREFUSED（已实测）。
"""

import os


def install(modules):
    """test_system_mail 已加载且提供了 E2E_MAIL_SMTP_HOST 时替换；找不到替换目标时报错（e2e/go 改名后不悄悄失效）。"""
    module = modules.get("test_system_mail")
    host = os.environ.get("E2E_MAIL_SMTP_HOST", "")
    if module is None or not host:
        return None
    original = getattr(module, "account_body", None)
    if not callable(original):
        raise RuntimeError("test_system_mail.account_body 不存在（e2e/go 可能改了名称）")

    def account_body(port=25, **overrides):
        body = original(port, **overrides)
        if body.get("host") == "127.0.0.1":
            body["host"] = host
        return body

    module.account_body = account_body
    return "test_system_mail.account_body"
