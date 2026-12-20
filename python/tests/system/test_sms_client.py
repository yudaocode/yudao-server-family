"""短信渠道客户端（同 Go 参照 `system/sms/client_test.go`）。渠道请求经 httpx.MockTransport 记录与应答，rewrite_url
指向本地地址、Host 头保留渠道域名。

`fixtures/sms_sign_vectors.txt` 原样复制自 Go 参照的 javaVectors：output/probes/sms/SmsSignProbe.java 按各客户端源码逐行
转写后的输出，固定了时间、随机数与密钥（阿里云、华为云、七牛云的时间为 2026-12-05T04:05:06Z，腾讯云与钉钉为
2025-12-05T04:05:06Z，毫秒 1764907506000）。
"""

from __future__ import annotations

import asyncio
import json
import socket
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.framework.apilog.json_sanitize import quote_json
from app.framework.common.util.json import parse_first
from app.system.enums import CHANNEL_ALIYUN, CHANNEL_DEBUG_DING_TALK, CHANNEL_HUAWEI, CHANNEL_QINIU, CHANNEL_TENCENT
from app.system.sms import client as client_module
from app.system.sms.client import (
    ClientOptions,
    DebugDingTalkSmsClient,
    HuaweiSmsClient,
    SmsChannelError,
    TencentSmsClient,
    http_client,
    new_client,
)
from app.system.sms.map_utils import percent_code
from app.system.sms.types import (
    ChannelProperties,
    JavaError,
    KeyValue,
    ReceiveResult,
    SendResult,
    SmsClient,
    TemplateResult,
)

VECTORS = Path(__file__).parent / "fixtures" / "sms_sign_vectors.txt"
SHANGHAI = ZoneInfo("Asia/Shanghai")
ALIYUN_TIME = datetime(2026, 12, 5, 4, 5, 6, tzinfo=UTC)
TENCENT_TIME = datetime(2025, 12, 5, 4, 5, 6, tzinfo=UTC)
FIXED_NONCE = "0f8fad5b-d9cb-469f-a165-70867728950e"
FIXED_SERIAL_NO = "11111111-2222-4333-8444-555555555555"
SECRET_MARKER = "SECRET_TOKEN_123"
NOT_JSON = "响应不是合法的 JSON"


def vector(name: str) -> str:
    for line in VECTORS.read_text(encoding="utf-8").split("\n"):
        key, _, value = line.partition("=")
        if key == name:
            return value
    raise AssertionError(f"没有向量 {name}")


# ========== 假渠道服务 ==========


@dataclass
class Captured:
    method: str
    host: str
    path: str
    raw_query: str
    body: str
    headers: httpx.Headers


Handler = Callable[[httpx.Request], httpx.Response | Awaitable[httpx.Response]]


def respond(status: int, body: str) -> Handler:
    return lambda _request: httpx.Response(status, content=body.encode("utf-8"))


class FakeChannel:
    def __init__(self, handler: Handler | None = None) -> None:
        self.handler = handler
        self.requests: list[Captured] = []
        self.transport = httpx.MockTransport(self._handle)

    async def _handle(self, request: httpx.Request) -> httpx.Response:
        body = await request.aread()
        self.requests.append(
            Captured(
                method=request.method,
                host=request.headers.get("host", ""),
                path=request.url.path,
                raw_query=request.url.query.decode("ascii"),
                body=body.decode("utf-8"),
                headers=request.headers,
            )
        )
        if self.handler is None:
            return httpx.Response(200, content=b"{}")
        response = self.handler(request)
        if not isinstance(response, httpx.Response):
            response = await response
        return response

    @staticmethod
    def rewrite(raw: str) -> str:
        rest = raw[raw.index("://") + 3 :]
        for index, ch in enumerate(rest):
            if ch in "/?":
                return "http://fake.channel.test" + rest[index:]
        return "http://fake.channel.test"

    def count(self) -> int:
        return len(self.requests)

    def last(self) -> Captured:
        assert self.requests, "渠道没有收到请求"
        return self.requests[-1]

    def options(self, now: datetime, uuid: str = FIXED_NONCE) -> ClientOptions:
        return ClientOptions(
            transport=self.transport,
            time_zone=SHANGHAI,
            now=lambda: now,
            uuid=lambda: uuid,
            rewrite_url=self.rewrite,
        )


def make_client(fake: FakeChannel, now: datetime, props: ChannelProperties) -> SmsClient:
    return new_client(props, fake.options(now))


def params(*pairs: str) -> list[KeyValue]:
    return [KeyValue(pairs[index], parse_first(pairs[index + 1])) for index in range(0, len(pairs) - 1, 2)]


def aliyun_props() -> ChannelProperties:
    return ChannelProperties(id=1, code=CHANNEL_ALIYUN, signature="芋道源码", api_key="LTAIkey", api_secret="aliSecret")


def tencent_props() -> ChannelProperties:
    return ChannelProperties(
        id=2, code=CHANNEL_TENCENT, signature="芋道源码", api_key="AKIDsecretId 1400000001", api_secret="tcSecret"
    )


def huawei_props(callback_url: str | None = "https://example.com/cb?a=1") -> ChannelProperties:
    return ChannelProperties(
        id=3,
        code=CHANNEL_HUAWEI,
        signature="sign",
        api_key="hwAppKey 8824000001",
        api_secret="hwSecret",
        callback_url=callback_url,
    )


def qiniu_props() -> ChannelProperties:
    return ChannelProperties(id=4, code=CHANNEL_QINIU, api_key="qnAccess", api_secret="qnSecret")


def ding_talk_props() -> ChannelProperties:
    return ChannelProperties(id=5, code=CHANNEL_DEBUG_DING_TALK, api_key=SECRET_MARKER, api_secret="SECdingSecret")


def quote(value: str | None) -> str:
    return "nil" if value is None else json.dumps(value, ensure_ascii=False)


def describe_send(result: SendResult) -> str:
    return " ".join(
        [
            str(result.success).lower(),
            quote(result.api_code),
            quote(result.api_msg),
            quote(result.api_request_id),
            quote(result.serial_no),
        ]
    )


def describe_template(result: TemplateResult | None) -> str:
    if result is None:
        return "<nil>"
    status = "nil" if result.audit_status is None else str(result.audit_status)
    return " ".join([quote(result.id), quote(result.content), status, quote(result.audit_reason)])


def describe_receive(result: ReceiveResult) -> str:
    success = "nil" if result.success is None else str(result.success).lower()
    receive_time = "nil"
    if result.receive_time is not None:
        assert result.receive_time.tzinfo is None
        receive_time = result.receive_time.isoformat()
    log_id = "nil" if result.log_id is None else str(result.log_id)
    return " ".join(
        [
            success,
            quote(result.error_code),
            quote(result.error_msg),
            quote(result.mobile),
            receive_time,
            quote(result.serial_no),
            log_id,
        ]
    )


async def expect_java_error(call: Awaitable[object], prefix: str) -> None:
    with pytest.raises(JavaError) as caught:
        await call
    assert str(caught.value).startswith(prefix), str(caught.value)


def expect_java_error_sync(call: Callable[[], object], prefix: str) -> None:
    with pytest.raises(JavaError) as caught:
        call()
    assert str(caught.value).startswith(prefix), str(caught.value)


async def expect_channel_error(call: Awaitable[object], message: str) -> SmsChannelError:
    with pytest.raises(SmsChannelError) as caught:
        await call
    assert str(caught.value) == message
    # 不带底层错误链
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None or caught.value.__suppress_context__
    return caught.value


# ========== 与 Java 签名向量逐字节比对 ==========


async def test_aliyun_send_matches_java_vector() -> None:
    fake = FakeChannel(respond(200, '{"Code":"OK","Message":"OK","BizId":"b1","RequestId":"r1"}'))
    client = make_client(fake, ALIYUN_TIME, aliyun_props())
    result = await client.send_sms(1024, "15601691300", "SMS_207945135", params("code", "9527", "name", '"芋 道*~"'))
    got = fake.last()
    assert got.raw_query == vector("ALIYUN_QUERY")
    assert got.headers["Authorization"] == vector("ALIYUN_AUTH")
    assert (got.method, got.host, got.path, got.body) == ("POST", "dysmsapi.aliyuncs.com", "/", "")
    for name, want in {
        "X-Acs-Action": "SendSms",
        "X-Acs-Version": "2017-05-25",
        "X-Acs-Date": "2026-12-05T04:05:06Z",
        "X-Acs-Signature-Nonce": FIXED_NONCE,
        "X-Acs-Content-Sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
    }.items():
        assert got.headers[name] == want, name
    # 头名保持 Java 的大小写
    assert (b"x-acs-action", b"SendSms") in got.headers.raw
    assert (b"Host", b"dysmsapi.aliyuncs.com") in got.headers.raw
    assert describe_send(result) == 'true "OK" "OK" "r1" "b1"'


async def test_tencent_send_matches_java_vector() -> None:
    fake = FakeChannel(
        respond(
            200,
            '{"Response":{"SendStatusSet":[{"SerialNo":"s1","PhoneNumber":"+8615601691300","Fee":1,"Code":"Ok",'
            '"Message":"send success"}],"RequestId":"r1"}}',
        )
    )
    client = make_client(fake, TENCENT_TIME, tencent_props())
    result = await client.send_sms(1024, "15601691300", "1234567", params("code", "9527", "name", '"芋 道"'))
    got = fake.last()
    assert got.body == vector("TENCENT_BODY")
    assert got.headers["Authorization"] == vector("TENCENT_AUTH")
    assert (got.method, got.host, got.path) == ("POST", "sms.tencentcloudapi.com", "/")
    for name, want in {
        "Content-Type": "application/json; charset=utf-8",
        "X-TC-Action": "SendSms",
        "X-TC-Timestamp": "1764907506",
        "X-TC-Version": "2021-01-11",
        "X-TC-Region": "ap-guangzhou",
    }.items():
        assert got.headers[name] == want, name
    assert describe_send(result) == 'true nil "send success" "r1" "s1"'


async def test_tencent_template_body_matches_java_vector() -> None:
    fake = FakeChannel(
        respond(
            200,
            '{"Response":{"DescribeTemplateStatusSet":[{"TemplateId":1234567,"TemplateContent":"验证码{1}",'
            '"StatusCode":0,"ReviewReply":""}],"RequestId":"r"}}',
        )
    )
    client = make_client(fake, TENCENT_TIME, tencent_props())
    result = await client.get_sms_template("1234567")
    got = fake.last()
    assert got.body == vector("TENCENT_TEMPLATE_BODY")
    assert got.headers["X-TC-Action"] == "DescribeSmsTemplateList"
    assert describe_template(result) == '"1234567" "验证码{1}" 2 ""'


async def test_huawei_send_matches_java_vector() -> None:
    fake = FakeChannel(
        respond(
            200,
            '{"code":"000000","description":"Success","result":[{"total":1,"originTo":"+8615601691300",'
            '"createTime":"2026-12-05T04:05:06Z","from":"8824000001","smsMsgId":"m1","countryId":"CN",'
            '"status":"000000"}]}',
        )
    )
    client = make_client(fake, ALIYUN_TIME, huawei_props())
    result = await client.send_sms(1024, "15601691300", "tpl id", params("code", "9527", "name", '"芋 道"'))
    got = fake.last()
    assert got.body == vector("HUAWEI_BODY")
    assert got.headers["Authorization"] == vector("HUAWEI_AUTH")
    assert (got.method, got.host, got.path) == (
        "POST",
        "smsapi.cn-north-4.myhuaweicloud.com:443",
        "/sms/batchSendSms/v1",
    )
    assert got.headers["X-Sdk-Date"] == "20261205T040506Z"
    assert got.headers["Content-Type"] == "application/x-www-form-urlencoded"
    assert describe_send(result) == 'true "000000" nil nil "m1"'


async def test_qiniu_matches_java_vector() -> None:
    fake = FakeChannel(respond(200, '{"message_id":"m1"}'))
    client = make_client(fake, ALIYUN_TIME, qiniu_props())
    result = await client.send_sms(1024, "15601691300", "tpl-1", params("code", "9527", "name", '"芋 道"'))
    got = fake.last()
    assert got.body == vector("QINIU_BODY")
    assert got.headers["Authorization"] == vector("QINIU_AUTH")
    assert (got.method, got.host, got.path) == ("POST", "sms.qiniuapi.com", "/v1/message/single")
    assert got.headers["X-Qiniu-Date"] == "20261205T040506Z"
    assert got.headers["Content-Type"] == "application/json"
    assert describe_send(result) == 'true nil nil nil "m1"'

    # 模板查询：GET，签名里没有请求体
    fake.handler = respond(200, '{"id":"tpl-1","template":"验证码${code}","audit_status":"passed","reject_reason":""}')
    template = await client.get_sms_template("tpl-1")
    got = fake.last()
    assert got.headers["Authorization"] == vector("QINIU_GET_AUTH")
    assert (got.method, got.path, got.body) == ("GET", "/v1/template/tpl-1", "")
    assert "content-length" not in got.headers
    assert describe_template(template) == '"tpl-1" "验证码${code}" 2 ""'


async def test_ding_talk_matches_java_vector() -> None:
    fake = FakeChannel(respond(200, '{"errcode":0,"errmsg":"ok"}'))
    client = new_client(ding_talk_props(), fake.options(TENCENT_TIME, FIXED_SERIAL_NO))
    result = await client.send_sms(1024, "15601691300", "ignored", params("code", "9527", "name", '"芋 道"'))
    got = fake.last()
    # sign 不做 URL 编码，同 Java
    want_query = f"access_token={SECRET_MARKER}&timestamp=1764907506000&sign={vector('DINGTALK_SIGN')}"
    assert (got.raw_query, got.path, got.method, got.host) == (want_query, "/robot/send", "POST", "oapi.dingtalk.com")
    content = vector("DINGTALK_CONTENT").replace("\\n", "\n")
    # Java 的请求体是 HashMap，遍历顺序为 text 在前、msgtype 在后（HutoolProbe 的 HASHMAP_ORDER 实测）
    assert got.body == '{"text":{"content":' + quote_json(content) + '},"msgtype":"text"}'
    assert got.headers["Content-Type"] == "application/json;charset=UTF-8"
    assert describe_send(result) == f'true "0" nil nil "{FIXED_SERIAL_NO}"'


# ========== 各渠道的响应与异常 ==========


async def test_aliyun_send_and_template_branches() -> None:
    fake = FakeChannel()
    client = make_client(fake, ALIYUN_TIME, aliyun_props())

    # 响应不是 OK
    fake.handler = respond(400, '{"Code":"isv.BUSINESS_LIMIT_CONTROL","Message":"触发限流","RequestId":"r2"}')
    result = await client.send_sms(1, "1", "T", [])
    assert describe_send(result) == 'false "isv.BUSINESS_LIMIT_CONTROL" "触发限流" "r2" nil'
    assert "TemplateParam=%7B%7D" in fake.last().raw_query

    # 重复的参数名：位置取第一次、值取最后一次
    fake.handler = respond(200, '{"Code":"OK"}')
    await client.send_sms(1, "1", "T", params("a", "1", "b", "2", "a", "3"))
    assert "TemplateParam=" + percent_code('{"a":3,"b":2}') in fake.last().raw_query

    async def status(response: str) -> TemplateResult | None:
        fake.handler = respond(200, response)
        return await client.get_sms_template("SMS_1")

    for code, want in {"0": "1", "1": "2", "2": "3", '"1"': "2"}.items():
        template = await status(
            '{"Code":"OK","TemplateCode":"SMS_1","TemplateContent":"内容","TemplateStatus":'
            + code
            + ',"Reason":"原因"}'
        )
        assert describe_template(template) == f'"SMS_1" "内容" {want} "原因"', code
    got = fake.last()
    assert got.raw_query == "TemplateCode=SMS_1"
    assert got.headers["X-Acs-Action"] == "GetSmsTemplate"
    assert await status('{"Code":"isv.TEMPLATE_MISSING","Message":"x"}') is None
    await expect_java_error(status('{"Code":"OK","TemplateStatus":3}'), "IllegalArgumentException: 未知审核状态(3)")
    await expect_java_error(status('{"Code":"OK"}'), "NullPointerException")
    await expect_java_error(status('{"Code":"OK","TemplateStatus":null}'), "NullPointerException")
    template = await status('{"Code":"OK","TemplateStatus":1,"Reason":null}')
    assert describe_template(template) == "nil nil 2 nil"


async def test_aliyun_requires_signature() -> None:
    fake = FakeChannel()
    for signature in (None, "", "  \t", "\u3000"):
        props = ChannelProperties(id=1, code=CHANNEL_ALIYUN, signature=signature, api_key="k", api_secret="s")
        client = make_client(fake, ALIYUN_TIME, props)
        await expect_java_error(client.send_sms(1, "1", "T", []), "IllegalArgumentException: 短信签名不能为空")
    assert fake.count() == 0


async def test_tencent_branches() -> None:
    fake = FakeChannel()
    client = make_client(fake, TENCENT_TIME, tencent_props())

    async def send(response: str) -> SendResult:
        fake.handler = respond(200, response)
        return await client.send_sms(1, "13800000000", "100", params("k", "1.0"))

    result = await send(
        '{"Response":{"Error":{"Code":"AuthFailure.SignatureFailure","Message":"签名失败"},"RequestId":"r1"}}'
    )
    assert describe_send(result) == 'false "AuthFailure.SignatureFailure" "签名失败" "r1" nil'
    assert '"TemplateParamSet":["1.0"]' in fake.last().body
    result = await send(
        '{"Response":{"SendStatusSet":[{"Code":"LimitExceeded.PhoneNumberDailyLimit","Message":"超限","SerialNo":""}],'
        '"RequestId":"r1"}}'
    )
    assert describe_send(result) == 'false nil "超限" "r1" ""'
    for body, error_class in {
        "{}": "NullPointerException",
        '{"Response":null}': "NullPointerException",
        '{"Response":{"RequestId":"r"}}': "NullPointerException",
        '{"Response":{"SendStatusSet":[]}}': "NullPointerException",
        '{"Response":{"SendStatusSet":"abc"}}': "JSONException",
        '{"Response":[1]}': "ClassCastException",
    }.items():
        await expect_java_error(send(body), error_class)
    # SendStatusSet 里是数字：Hutool 当成空对象，各字段都是 null
    assert describe_send(await send('{"Response":{"SendStatusSet":[1]}}')) == "false nil nil nil nil"

    # 没有 SignName 时 Hutool 不写该键
    props = ChannelProperties(id=2, code=CHANNEL_TENCENT, api_key="AKIDsecretId 1400000001", api_secret="tcSecret")
    no_sign = make_client(fake, TENCENT_TIME, props)
    fake.handler = respond(200, '{"Response":{"SendStatusSet":[{"Code":"Ok"}]}}')
    await no_sign.send_sms(1, "1", "2", [])
    assert (
        fake.last().body == '{"PhoneNumberSet":["1"],"SmsSdkAppId":"1400000001","TemplateId":"2","TemplateParamSet":[]}'
    )


async def test_tencent_template_branches() -> None:
    fake = FakeChannel()
    client = make_client(fake, TENCENT_TIME, tencent_props())

    async def get(template_id: str, response: str) -> TemplateResult | None:
        fake.handler = respond(200, response)
        return await client.get_sms_template(template_id)

    def status_set(item: str) -> str:
        return '{"Response":{"DescribeTemplateStatusSet":[' + item + '],"RequestId":"r"}}'

    for code, want in {"1": "1", "0": "2", "-1": "3"}.items():
        template = await get(
            "007", status_set('{"TemplateContent":"内容","StatusCode":' + code + ',"ReviewReply":"回复"}')
        )
        assert describe_template(template) == f'"007" "内容" {want} "回复"', code
    assert fake.last().body == '{"International":0,"TemplateIdSet":[7]}'
    await expect_java_error(
        get("1", status_set('{"TemplateContent":"c","StatusCode":2,"ReviewReply":"r"}')),
        "IllegalArgumentException: 未知审核状态(2)",
    )
    for item in (
        '{"StatusCode":0,"ReviewReply":"r"}',
        '{"TemplateContent":"c","ReviewReply":"r"}',
        '{"TemplateContent":"c","StatusCode":0}',
        "",
    ):
        await expect_java_error(get("1", status_set(item)), "NullPointerException")
    await expect_java_error(
        get("1", '{"Response":{"Error":{"Code":"X","Message":"m"},"RequestId":"r"}}'), "NullPointerException"
    )
    # ReviewReply 为 JSON null 时 toString 是 "null"
    template = await get("1", status_set('{"TemplateContent":"c","StatusCode":0,"ReviewReply":null}'))
    assert describe_template(template) == '"1" "c" 2 "null"'

    before = fake.count()
    for template_id, message in {
        "abc": 'For input string: "abc"',
        "": 'For input string: ""',
        " 1": 'For input string: " 1"',
        "2147483648": 'For input string: "2147483648"',
        "1.5": 'For input string: "1.5"',
    }.items():
        await expect_java_error(client.get_sms_template(template_id), "NumberFormatException: " + message)
    assert fake.count() == before


async def test_huawei_branches() -> None:
    fake = FakeChannel()
    client = make_client(fake, ALIYUN_TIME, huawei_props())

    async def send(response: str) -> SendResult:
        fake.handler = respond(200, response)
        return await client.send_sms(9, "13800000000", "tpl", [])

    # 密钥不正确：没有 result
    result = await send('{"code":"E000510","description":"Unauthorized"}')
    assert describe_send(result) == 'false "E000510" "Unauthorized" nil nil'
    assert fake.last().body == (
        "from=8824000001&to=13800000000&templateId=tpl&templateParas=%5B%5D"
        "&statusCallback=https%3A%2F%2Fexample.com%2Fcb%3Fa%3D1&extend=9"
    )
    # code 不是 000000（APICode 取 result[0].status）
    result = await send('{"code":"E200015","description":"x","result":[{"smsMsgId":"m2","status":"E200015"}]}')
    assert describe_send(result) == 'false "E200015" nil nil "m2"'
    for body, error_class in {
        '{"code":"000000","result":[]}': "NullPointerException",
        '{"code":"000000","result":null}': "NullPointerException",
        '{"code":"000000","result":"abc"}': "JSONException",
        '{"code":"000000","result":{"a":1}}': "ClassCastException",
        '{"code":"000000","result":[[1]]}': "ClassCastException",
        '{"code":"000000","result":["{"]}': "JSONException",
        '{"code":"000000","result":[null,1]}': "NullPointerException",
    }.items():
        await expect_java_error(send(body), error_class)

    # 回调地址与手机号为空时整段不写（含前面的 &）
    no_callback = make_client(fake, ALIYUN_TIME, huawei_props(callback_url=None))
    fake.handler = respond(200, '{"code":"000000","result":[{"smsMsgId":"m"}]}')
    await no_callback.send_sms(9, "", "tpl", [])
    assert fake.last().body == "from=8824000001&templateId=tpl&templateParas=%5B%5D&extend=9"

    # 模板查询不联网：只校验「编号 sender」
    before = fake.count()
    template = await client.get_sms_template("tpl8823 sender")
    assert describe_template(template) == '"tpl8823 sender" nil 2 nil'
    for template_id in ("tpl", "a b c", "a  b", "", " "):
        await expect_java_error(
            client.get_sms_template(template_id), "IllegalArgumentException: 格式不正确，需要满足：apiTemplateId sender"
        )
    # 末尾空串被去掉后是两段
    assert await client.get_sms_template("a b ") is not None
    assert fake.count() == before


async def test_qiniu_branches() -> None:
    fake = FakeChannel()
    client = make_client(fake, ALIYUN_TIME, qiniu_props())

    async def send(response: str) -> SendResult:
        fake.handler = respond(200, response)
        return await client.send_sms(9, "13800000000", "tpl", params("k", '"v"'))

    result = await send('{"error":"BadToken","message":"bad token","request_id":"rid"}')
    assert describe_send(result) == 'false "BadToken" "bad token" "rid" nil'
    # error 为空串按成功
    assert describe_send(await send('{"error":"","message_id":"m"}')) == 'true nil nil nil "m"'
    assert describe_send(await send("{}")) == "false nil nil nil nil"
    # message_id 为 null 仍算包含
    assert describe_send(await send('{"message_id":null}')) == "true nil nil nil nil"

    async def get(response: str) -> TemplateResult | None:
        fake.handler = respond(200, response)
        return await client.get_sms_template("tpl-1")

    for audit, want in {"passed": "2", "reviewing": "1", "rejected": "3"}.items():
        template = await get('{"id":"tpl-1","template":"t","audit_status":"' + audit + '","reject_reason":"r"}')
        assert describe_template(template) == f'"tpl-1" "t" {want} "r"', audit
    # Java 的 String.format("未知审核状态(%str)", status) 在状态后多出字面量 "tr"
    await expect_java_error(get('{"audit_status":"weird"}'), "IllegalArgumentException: 未知审核状态(weirdtr)")
    await expect_java_error(get('{"error":"NotFound","message":"x"}'), "NullPointerException")


async def test_ding_talk_branches() -> None:
    fake = FakeChannel()
    client = new_client(ding_talk_props(), fake.options(TENCENT_TIME, FIXED_SERIAL_NO))

    async def send(response: str) -> SendResult:
        fake.handler = respond(200, response)
        return await client.send_sms(1, "13800000000", "x", [])

    serial = quote(FIXED_SERIAL_NO)
    for response, want in {
        '{"errcode":310000,"errmsg":"sign not match"}': f'false "310000" nil nil {serial}',
        '{"errcode":"0","errorMsg":"ok"}': f'true "0" "ok" nil {serial}',
        '{"errcode":0.0}': f'false "0.0" nil nil {serial}',
        "{}": f"false nil nil nil {serial}",
        "": f"false nil nil nil {serial}",
        "null": f"false nil nil nil {serial}",
        '{"errcode":null}': f"false nil nil nil {serial}",
    }.items():
        assert describe_send(await send(response)) == want, response
    for response in ("[1]", "not json", '"x"', " ", f"<html>{SECRET_MARKER}</html>"):
        await expect_channel_error(send(response), NOT_JSON)

    # 内容里的模板参数：重复键只出现一次，值是 Java toString
    fake.handler = respond(200, '{"errcode":0}')
    await client.send_sms(7, "m", "x", params("a", "1", "b", '{"x":[1,null,"s"]}', "a", "2.50", "c", "null"))
    assert fake.last().body == (
        '{"text":{"content":"【模拟短信】\\n手机号：m\\n短信日志编号：7\\n'
        '模板参数：{a=2.5, b={x=[1, null, s]}, c=null}"},'
        '"msgtype":"text"}'
    )

    # 模板与回调
    assert describe_template(await client.get_sms_template("tpl")) == '"tpl" "" 2 ""'
    expect_java_error_sync(
        lambda: client.parse_receive_status("[]"), "UnsupportedOperationException: 模拟短信客户端，暂时无需解析回调"
    )


# ========== 传输与响应 ==========


def _closed_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
    return port


def _to_local(port: int) -> Callable[[str], str]:
    def rewrite(raw: str) -> str:
        return f"http://127.0.0.1:{port}" + FakeChannel.rewrite(raw).removeprefix("http://fake.channel.test")

    return rewrite


async def test_connection_refused_uses_fixed_text(monkeypatch: pytest.MonkeyPatch) -> None:
    # 默认传输层读取代理配置（含 macOS 的系统代理），本机地址需要 NO_PROXY 才不走代理
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NO_PROXY", "*")
    port = _closed_port()
    # 默认传输层（transport=None）与调用方传入的传输层
    transport = httpx.AsyncHTTPTransport()
    try:
        for supplied in (None, transport):
            options = ClientOptions(transport=supplied, time_zone=SHANGHAI, rewrite_url=_to_local(port))
            client = new_client(ding_talk_props(), options)
            error = await expect_channel_error(client.send_sms(1, "1", "x", []), "连接短信渠道失败")
            assert not error.timeout
            for leaked in (SECRET_MARKER, "127.0.0.1", str(port), "refused"):
                assert leaked not in str(error)
    finally:
        await transport.aclose()


async def test_transport_failures_use_fixed_text(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeChannel()
    client = new_client(ding_talk_props(), fake.options(TENCENT_TIME))

    def raising(error: Exception) -> Handler:
        def handler(_request: httpx.Request) -> httpx.Response:
            raise error

        return handler

    leak = f"https://oapi.dingtalk.com/robot/send?access_token={SECRET_MARKER} 127.0.0.1"
    for failure, message, timeout in (
        (httpx.ConnectError(leak), "连接短信渠道失败", False),
        (httpx.ConnectTimeout(leak), "请求短信渠道超时", True),
        (httpx.ReadTimeout(leak), "请求短信渠道超时", True),
        (httpx.RemoteProtocolError(leak), "请求短信渠道失败", False),
        (httpx.ProxyError(leak), "请求短信渠道失败", False),
        (OSError(leak), "请求短信渠道失败", False),
    ):
        fake.handler = raising(failure)
        channel_error = await expect_channel_error(client.send_sms(1, "1", "x", []), message)
        assert channel_error.timeout is timeout
        assert SECRET_MARKER not in str(channel_error)

    # 读取响应体时失败
    class BrokenStream(httpx.AsyncByteStream):
        def __init__(self, error: Exception) -> None:
            self._error = error

        async def __aiter__(self) -> AsyncIterator[bytes]:
            yield b"{"
            raise self._error

    fake.handler = lambda _request: httpx.Response(200, stream=BrokenStream(httpx.ReadError(leak)))
    await expect_channel_error(client.send_sms(1, "1", "x", []), "读取短信渠道响应失败")
    fake.handler = lambda _request: httpx.Response(200, stream=BrokenStream(httpx.ReadTimeout(leak)))
    read_timeout = await expect_channel_error(client.send_sms(1, "1", "x", []), "请求短信渠道超时")
    assert read_timeout.timeout

    # 整体超时
    monkeypatch.setattr(client_module, "TOTAL_TIMEOUT", 0.05)

    async def slow(_request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(5)
        return httpx.Response(200, content=b"{}")

    fake.handler = slow
    total_timeout = await expect_channel_error(client.send_sms(1, "1", "x", []), "请求短信渠道超时")
    assert total_timeout.timeout

    # 调用方取消：取消照常向上传递
    monkeypatch.setattr(client_module, "TOTAL_TIMEOUT", 30.0)
    task = asyncio.create_task(client.send_sms(1, "1", "x", []))
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_invalid_url_uses_fixed_text() -> None:
    fake = FakeChannel()
    options = ClientOptions(transport=fake.transport, time_zone=SHANGHAI, rewrite_url=lambda raw: raw + "\x00")
    client = new_client(ding_talk_props(), options)
    await expect_channel_error(client.send_sms(1, "1", "x", []), "请求短信渠道失败")
    assert fake.count() == 0


async def test_non_json_and_non_success_status_responses() -> None:
    fake = FakeChannel()
    for props in (aliyun_props(), tencent_props(), huawei_props(), qiniu_props(), ding_talk_props()):
        client = make_client(fake, TENCENT_TIME, props)
        # 网关错误页回显请求参数：不能出现在错误里
        fake.handler = respond(502, f"<html>Bad Gateway {SECRET_MARKER}</html>")
        await expect_channel_error(client.send_sms(1, "13800000000", "tpl", []), NOT_JSON)
        # 空响应体
        fake.handler = respond(200, "")
        if props.code != CHANNEL_DEBUG_DING_TALK:
            await expect_channel_error(client.send_sms(1, "13800000000", "tpl", []), NOT_JSON)

    # 非 2xx 但是 JSON：与 Hutool 一样照常解析
    aliyun = make_client(fake, ALIYUN_TIME, aliyun_props())
    fake.handler = respond(500, '{"Code":"isp.RAM_PERMISSION_DENY","Message":"denied"}')
    result = await aliyun.send_sms(1, "1", "T", [])
    assert describe_send(result) == 'false "isp.RAM_PERMISSION_DENY" "denied" nil nil'
    # 响应体里的非法 UTF-8 按替换字符解码
    fake.handler = lambda _request: httpx.Response(200, content=b'{"Code":"\xe8\x8a","Message":"m"}')
    result = await aliyun.send_sms(1, "1", "T", [])
    assert result.api_code == "\ufffd"


async def test_redirects_are_not_followed() -> None:
    hits = 0

    def redirect(_request: httpx.Request) -> httpx.Response:
        nonlocal hits
        hits += 1
        return httpx.Response(302, headers={"Location": "/elsewhere"}, content=b"")

    fake = FakeChannel(redirect)
    client = make_client(fake, ALIYUN_TIME, aliyun_props())
    await expect_channel_error(client.send_sms(1, "1", "T", []), NOT_JSON)
    assert hits == 1
    # 无法解析的 Location 也不会带着原文报错
    fake.handler = lambda _request: httpx.Response(302, headers={"Location": f"http://[{SECRET_MARKER}"})
    await expect_channel_error(client.send_sms(1, "1", "T", []), NOT_JSON)


async def test_oversized_response_is_rejected() -> None:
    fake = FakeChannel(lambda _request: httpx.Response(200, content=b"a" * (9 << 20)))
    client = make_client(fake, ALIYUN_TIME, aliyun_props())
    await expect_channel_error(client.send_sms(1, "1", "T", []), "读取短信渠道响应失败")


async def test_http_client_settings() -> None:
    async with http_client(None) as http:
        assert http.trust_env
        assert not http.follow_redirects
        assert http.timeout.connect == 10.0
        assert http.timeout.read == 30.0

    # 调用方传入的传输层在请求结束后不关闭
    class Recording(httpx.AsyncBaseTransport):
        closed = False

        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=b'{"Code":"OK"}')

        async def aclose(self) -> None:
            self.closed = True

    transport = Recording()
    client = new_client(aliyun_props(), ClientOptions(transport=transport, time_zone=SHANGHAI))
    assert (await client.send_sms(1, "1", "T", [])).success
    assert not transport.closed


# ========== new_client ==========


@pytest.mark.parametrize(
    ("code", "key", "secret", "want"),
    [
        ("OTHER", "k", "s", "IllegalArgumentException: 渠道类型(null) 为空"),
        ("", "k", "s", "IllegalArgumentException: 渠道类型(null) 为空"),
        ("aliyun", "k", "s", "IllegalArgumentException: 渠道类型(null) 为空"),
        (CHANNEL_ALIYUN, None, "s", "IllegalArgumentException: apiKey 不能为空"),
        (CHANNEL_ALIYUN, "", "s", "IllegalArgumentException: apiKey 不能为空"),
        (CHANNEL_ALIYUN, "k", None, "IllegalArgumentException: apiSecret 不能为空"),
        (CHANNEL_ALIYUN, None, None, "IllegalArgumentException: apiKey 不能为空"),
        (CHANNEL_QINIU, "k", "", "IllegalArgumentException: apiSecret 不能为空"),
        (CHANNEL_DEBUG_DING_TALK, None, "s", "IllegalArgumentException: apiKey 不能为空"),
        (CHANNEL_TENCENT, None, None, "IllegalArgumentException: apiSecret 不能为空"),
        (CHANNEL_TENCENT, None, "s", "IllegalArgumentException: apiKey 不能为空"),
        (
            CHANNEL_TENCENT,
            "id",
            "s",
            "IllegalArgumentException: 腾讯云短信 apiKey 配置格式错误，请配置 为[secretId sdkAppId]",
        ),
        (
            CHANNEL_TENCENT,
            "a b c",
            "s",
            "IllegalArgumentException: 腾讯云短信 apiKey 配置格式错误，请配置 为[secretId sdkAppId]",
        ),
        (
            CHANNEL_TENCENT,
            "a  b",
            "s",
            "IllegalArgumentException: 腾讯云短信 apiKey 配置格式错误，请配置 为[secretId sdkAppId]",
        ),
        (CHANNEL_HUAWEI, None, "s", "IllegalArgumentException: apiKey 不能为空"),
        (CHANNEL_HUAWEI, "a b", None, "IllegalArgumentException: apiSecret 不能为空"),
        (
            CHANNEL_HUAWEI,
            "ak",
            "s",
            "IllegalArgumentException: 华为云短信 apiKey 配置格式错误，请配置 为[accessKeyId sender]",
        ),
        (
            CHANNEL_HUAWEI,
            "a b c",
            "s",
            "IllegalArgumentException: 华为云短信 apiKey 配置格式错误，请配置 为[accessKeyId sender]",
        ),
    ],
)
def test_new_client_assertions(code: str, key: str | None, secret: str | None, want: str) -> None:
    props = ChannelProperties(id=1, code=code, api_key=key, api_secret=secret)
    with pytest.raises(JavaError) as caught:
        new_client(props, ClientOptions(time_zone=SHANGHAI))
    assert str(caught.value) == want


def test_new_client_accepts_valid_channels() -> None:
    for code in (CHANNEL_ALIYUN, CHANNEL_QINIU, CHANNEL_DEBUG_DING_TALK):
        assert new_client(ChannelProperties(id=1, code=code, api_key="k", api_secret="s")) is not None


@pytest.mark.parametrize(
    ("key", "first", "second"),
    [("id app", "id", "app"), (" id app", " id", "app"), ("id app ", "id app", "")],
)
def test_combined_key_splits_on_last_space_of_raw_value(key: str, first: str, second: str) -> None:
    tencent = new_client(ChannelProperties(id=1, code=CHANNEL_TENCENT, api_key=key, api_secret="s"))
    assert isinstance(tencent, TencentSmsClient)
    assert (tencent.secret_id, tencent.sdk_app_id) == (first, second)
    huawei = new_client(ChannelProperties(id=1, code=CHANNEL_HUAWEI, api_key=key, api_secret="s"))
    assert isinstance(huawei, HuaweiSmsClient)
    assert (huawei.access_key, huawei.sender) == (first, second)


def test_new_client_defaults() -> None:
    base = new_client(aliyun_props())
    assert isinstance(base, client_module.AliyunSmsClient)
    assert not isinstance(base, DebugDingTalkSmsClient)
    assert base.transport is None
    assert base.rewrite_url is None
    assert base.time_zone is not None
    first, second = base.uuid(), base.uuid()
    assert first != second
    assert len(first) == 36
    assert first[14] == "4"
    assert first.count("-") == 4
    assert abs((datetime.now(UTC) - base.now()).total_seconds()) < 60


# ========== 回调 ==========


def parse_receive(client: SmsClient, text: str) -> list[str]:
    return [describe_receive(result) for result in client.parse_receive_status(text)]


def test_aliyun_receive_status() -> None:
    client = make_client(FakeChannel(), ALIYUN_TIME, aliyun_props())
    got = parse_receive(
        client,
        '[{"send_time":"2026-12-05 04:05:06","report_time":"2026-12-05 04:05:08","success":true,'
        '"err_msg":"用户接收成功",'
        '"err_code":"DELIVERED","phone_number":"15601691300","sms_size":"1","biz_id":"b1","out_id":"1024"},'
        '{"report_time":"2026-12-05T04:05:09","success":"false","err_code":"MOBILE_NOT_ON_SERVICE","phone_number":"2",'
        '"biz_id":"b2","out_id":9007199254740993},'
        '{"report_time":"bad","success":"yes","out_id":"x"},{"success":null,"out_id":null},{}, null]',
    )
    assert got == [
        'true "DELIVERED" "用户接收成功" "15601691300" 2026-12-05T04:05:08 "b1" 1024',
        'false "MOBILE_NOT_ON_SERVICE" nil "2" 2026-12-05T04:05:09 "b2" 9007199254740993',
        "true nil nil nil nil nil nil",
        "nil nil nil nil nil nil nil",
        "nil nil nil nil nil nil nil",
    ]
    assert parse_receive(client, "[]") == []
    for text, error_class in {
        "": "JSONException",
        "{}": "JSONException",
        "abc": "JSONException",
        "[": "JSONException",
        "null": "JSONException",
        "[1]": "ClassCastException",
        '["x"]': "ClassCastException",
        "[[]]": "ClassCastException",
    }.items():
        expect_java_error_sync(partial(client.parse_receive_status, text), error_class)


def test_tencent_receive_status() -> None:
    client = make_client(FakeChannel(), TENCENT_TIME, tencent_props())
    got = parse_receive(
        client,
        '[{"user_receive_time":"2026-12-05 04:05:08","nationcode":"86","mobile":"15601691300",'
        '"report_status":"SUCCESS",'
        '"errmsg":"DELIVRD","description":"用户短信送达成功","sid":"s1"},'
        '{"user_receive_time":"2026-12-05 04:05:09","mobile":"2","report_status":"FAIL","errmsg":"MK:0001",'
        '"description":"失败","sid":"s2"},{}]',
    )
    assert got == [
        'true "DELIVRD" "用户短信送达成功" "15601691300" 2026-12-05T04:05:08 "s1" nil',
        'false "MK:0001" "失败" "2" 2026-12-05T04:05:09 "s2" nil',
        "false nil nil nil nil nil nil",
    ]
    for text in ("", '{"a":1}', "not json", "[1]"):
        with pytest.raises(JavaError):
            client.parse_receive_status(text)


def test_huawei_receive_status() -> None:
    client = make_client(FakeChannel(), ALIYUN_TIME, huawei_props())
    got = parse_receive(
        client,
        "status=DELIVRD&statusDesc=ok&to=%2B8615601691300&smsMsgId=m1&updateTime=2026-12-05T04%3A05%3A06Z&extend=1024",
    )
    assert got == ['true "DELIVRD" "ok" "+8615601691300" 2026-12-05T04:05:06 "m1" 1024']
    # 带偏移的时间换成 UTC 墙上时间；状态不是 DELIVRD 时 success 为 False（不是 None）
    got = parse_receive(client, "status=UNDELIV&updateTime=2026-12-05T12%3A05%3A06%2B08%3A00&extend=-5")
    assert got == ['false "UNDELIV" nil nil 2026-12-05T04:05:06 nil -5']
    for text, want in {
        "status=DELIVRD&extend=1": "NullPointerException: text",
        "status=DELIVRD&updateTime=2026-12-05T04%3A05%3A06Z": "NumberFormatException: Cannot parse null string",
        "updateTime=2026-12-05T04%3A05%3A06Z&extend=abc": 'NumberFormatException: For input string: "abc"',
        "updateTime=2026-12-05T04%3A05%3A06Z&extend=9223372036854775808": (
            'NumberFormatException: For input string: "9223372036854775808"'
        ),
        "updateTime=2026-12-05+04%3A05%3A06Z&extend=1": "DateTimeParseException",
        "updateTime=2026-12-05T04%3A05%3A06&extend=1": "DateTimeParseException",
        "updateTime=&extend=1": "DateTimeParseException",
        "": "NullPointerException: text",
        "updateTime=2026-12-05T04:05:06Z&updateTime=bad&extend=1": "DateTimeParseException",
        "updateTime=2026-12-05T04:05:06Z&extend=1&extend=2x": "NumberFormatException",
        "https://example.com/cb": "NullPointerException: text",
        # Java 能表示、Python datetime 不能表示的年份
        "updateTime=%2B12026-12-05T04%3A05%3A06Z&extend=1": "DateTimeException",
    }.items():
        expect_java_error_sync(partial(client.parse_receive_status, text), want)
    # 最后一个同名参数生效
    got = parse_receive(client, "updateTime=bad&updateTime=2026-12-05T04:05:06Z&extend=1&extend=2")
    assert got == ["false nil nil nil 2026-12-05T04:05:06 nil 2"]


def test_qiniu_receive_status() -> None:
    client = make_client(FakeChannel(), ALIYUN_TIME, qiniu_props())
    got = parse_receive(
        client,
        '{"items":[{"status":"DELIVRD","mobile":"15601691300","delivrd_at":1764907508,"message_id":"m1","seq":"1024",'
        '"extra":1},{"status":"REJECTD","mobile":"2","delivrd_at":"1764907509","message_id":"m2","seq":7}]}',
    )
    assert got == [
        'true nil "DELIVRD" "15601691300" 2025-12-05T12:05:08 "m1" 1024',
        'false nil "REJECTD" "2" 2025-12-05T12:05:09 "m2" 7',
    ]
    # 没有 items 与 items 为空：convertList 返回空列表
    for text in ("{}", '{"items":null}', '{"items":[]}'):
        assert parse_receive(client, text) == []
    for text, error_class in {
        "": "JSONException",
        "[]": "JSONException",
        "abc": "JSONException",
        '{"items":5}': "JSONException",
        '{"items":{"a":1}}': "ClassCastException",
        '{"items":"abc"}': "JSONException",
        '{"items":[1]}': "ClassCastException",
        '{"items":[null]}': "ClassCastException",
        '{"items":[{"status":"DELIVRD"}]}': "NullPointerException",
        '{"items":[{"delivrd_at":"x"}]}': "NullPointerException",
        '{"items":[{"delivrd_at":9e18}]}': "DateTimeException",
        '{"items":[{"delivrd_at":1e30}]}': "DateTimeException",
        # Java 能表示、Python datetime 不能表示的年份
        '{"items":[{"delivrd_at":300000000000}]}': "DateTimeException",
    }.items():
        expect_java_error_sync(partial(client.parse_receive_status, text), error_class)
    # items 是 JSON 数组文本时按数组解析（Hutool getJSONArray 的行为）
    assert len(parse_receive(client, '{"items":"[{\\"status\\":\\"DELIVRD\\",\\"delivrd_at\\":1764907508}]"}')) == 1
