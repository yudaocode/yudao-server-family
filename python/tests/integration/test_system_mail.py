"""邮件发送的真库集成：账号端口越界时，后台发送把邮件日志写成失败。"""

from __future__ import annotations

import asyncio

import pytest

from .conftest import Env
from .test_system_admin import suffix, super_admin

pytestmark = [pytest.mark.integration, pytest.mark.postgresql]


@pytest.mark.parametrize("port", [70000, -2])
async def test_port_out_of_range_writes_failure(env: Env, port: int) -> None:
    """Java 抛 IllegalArgumentException: port out of range，doSendMail 捕获后写 FAILURE、不写 Message-ID。"""
    admin = await super_admin(env)
    code = "it-" + suffix()
    account = {
        "mail": f"{code}@example.com",
        "username": "u",
        "password": "p",
        "host": "127.0.0.1",
        "port": port,
        "sslEnable": False,
        "starttlsEnable": False,
        "timeout": 2000,
    }
    account_id = await admin.created("/system/mail-account/create", account)
    template = {"name": code, "code": code, "accountId": account_id, "title": "t", "content": "x", "status": 0}
    await admin.created("/system/mail-template/create", template)
    body = {"toMails": ["to@example.com"], "templateCode": code, "templateParams": {}}
    log_id = await admin.created("/system/mail-template/send-mail", body)
    sql = "SELECT send_status, send_exception, send_message_id, send_time FROM system_mail_log WHERE id = :i"
    for _ in range(300):
        rows = await env.sql(sql, i=log_id)
        if rows[0][0] != 0:
            break
        await asyncio.sleep(0.1)
    assert [tuple(row[:3]) for row in rows] == [(20, "SMTP 连接失败：无法连接服务器", None)]
    assert rows[0][3] is not None
