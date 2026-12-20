"""五个短信渠道的客户端（同 Go 参照 `system/sms/client.go`），对应 Java framework/sms/core/client/impl 下的
AliyunSmsClient、TencentSmsClient、HuaweiSmsClient、QiniuSmsClient、DebugDingTalkSmsClient 与
SmsClientFactoryImpl#createSmsClient。

请求的地址、头、请求体与签名逐步对照 Java 源码，时间与随机数由 ClientOptions 提供，单测用固定值与 Java 实测输出逐字节
比对。与 Java 一致，不看响应状态码，按响应体 JSON 解析；传输失败只抛出固定阶段文案的 SmsChannelError，不带请求地址
（钉钉的 access_token 在 URL 里）与底层错误链。
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import uuid as uuid_module
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, tzinfo

import httpx

from app.framework.apilog.json_sanitize import quote_json
from app.framework.common.util.json import JsonValue, JsonValueError, object_string, parse_first, write_json
from app.system.enums import (
    AUDIT_CHECKING,
    AUDIT_FAIL,
    AUDIT_SUCCESS,
    CHANNEL_ALIYUN,
    CHANNEL_CODES,
    CHANNEL_HUAWEI,
    CHANNEL_QINIU,
    CHANNEL_TENCENT,
)
from app.system.sms.map_utils import (
    HutoolValue,
    JavaHashMap,
    Kind,
    class_cast_exception,
    from_java_value,
    hash_map_entries,
    hutool_decode_param_map,
    hutool_parse_json,
    hutool_quote,
    hutool_trim,
    java_parse_instant_utc,
    java_parse_integer,
    java_split_space_len,
    java_trim,
    java_url_encode,
    linked_map_entries,
    null_pointer,
    percent_code,
    sub_after_last_space,
    sub_before_last_space,
    wall_clock_at,
)
from app.system.sms.types import (
    ChannelProperties,
    JavaError,
    KeyValue,
    ReceiveResult,
    SendResult,
    SmsClient,
    TemplateResult,
    illegal_argument,
)

# 连接 10 秒、整体 30 秒（Hutool 默认不限时）
CONNECT_TIMEOUT = 10.0
TOTAL_TIMEOUT = 30.0
# 渠道响应体的读取上限，超出按读取失败处理
MAX_RESPONSE_BYTES = 8 << 20


class SmsChannelError(Exception):
    """请求渠道失败，文案按阶段固定，不含请求地址与底层错误。timeout 表示是否因超时失败。"""

    def __init__(self, message: str, *, timeout: bool = False) -> None:
        super().__init__(message)
        self.message = message
        self.timeout = timeout


def _not_json() -> SmsChannelError:
    return SmsChannelError("响应不是合法的 JSON")


def _local_zone() -> tzinfo:
    zone = datetime.now().astimezone().tzinfo
    assert zone is not None
    return zone


@dataclass(frozen=True)
class ClientOptions:
    """创建客户端时的可替换项，默认值即生产配置。

    - transport：发请求用的 httpx 传输层；None 时每次请求新建默认传输（读取代理环境变量，同 Go ProxyFromEnvironment）。
      传入的传输层由调用方负责关闭。
    - time_zone：回调里 Java LocalDateTime 墙上时间所在的时区（服务配置的时区），默认本机时区。
    - now：签名用的当前时间，None 时取当前时间。
    - uuid：阿里云签名随机数与钉钉模拟短信的流水号（Java IdUtil.randomUUID、StrUtil.uuid），None 时生成随机 UUID v4。
    - rewrite_url：测试用，把渠道地址改成本地地址，路径与查询串保持不变；请求的 Host 头仍是渠道的域名。
    """

    transport: httpx.AsyncBaseTransport | None = None
    time_zone: tzinfo = field(default_factory=_local_zone)
    now: Callable[[], datetime] | None = None
    uuid: Callable[[], str] | None = None
    rewrite_url: Callable[[str], str] | None = None


def _random_uuid() -> str:
    """UUID.randomUUID().toString()。"""
    return str(uuid_module.uuid4())


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _assert_not_empty(value: str | None, message: str) -> str:
    """Hutool Assert.assertNotEmpty(String, message)：None 与空串都不行。"""
    if value is None or value == "":
        raise illegal_argument(message)
    return value


def new_client(properties: ChannelProperties, options: ClientOptions | None = None) -> SmsClient:
    """按渠道编码创建客户端，参数断言与异常文案同 Java 各构造函数。"""
    if properties.code not in CHANNEL_CODES:
        # Java：Assert.notNull(channelEnum, String.format("渠道类型(%s) 为空", channelEnum))，此时 channelEnum 为 null
        raise illegal_argument("渠道类型(null) 为空")
    options = options or ClientOptions()
    if properties.code == CHANNEL_TENCENT:
        # 腾讯云先断言 apiSecret，再断言 apiKey
        secret = _assert_not_empty(properties.api_secret, "apiSecret 不能为空")
        key = _assert_not_empty(properties.api_key, "apiKey 不能为空")
        if java_split_space_len(java_trim(key)) != 2:
            raise illegal_argument("腾讯云短信 apiKey 配置格式错误，请配置 为[secretId sdkAppId]")
        return TencentSmsClient(properties, options, key, secret)
    key = _assert_not_empty(properties.api_key, "apiKey 不能为空")
    secret = _assert_not_empty(properties.api_secret, "apiSecret 不能为空")
    if properties.code == CHANNEL_ALIYUN:
        return AliyunSmsClient(properties, options, key, secret)
    if properties.code == CHANNEL_HUAWEI:
        if java_split_space_len(java_trim(key)) != 2:
            raise illegal_argument("华为云短信 apiKey 配置格式错误，请配置 为[accessKeyId sender]")
        return HuaweiSmsClient(properties, options, key, secret)
    if properties.code == CHANNEL_QINIU:
        return QiniuSmsClient(properties, options, key, secret)
    return DebugDingTalkSmsClient(properties, options, key, secret)


# ========== 公共部分 ==========


async def _drop_location(response: httpx.Response) -> None:
    """去掉响应的 Location（同 social provider 的 _DropLocationTransport）：httpx 不跟随重定向时也会解析它，无法解析时
    抛出的错误带原文；去掉后 3xx 按普通响应处理（非 JSON 失败），也就不可能被跟随。"""
    if "location" in response.headers:
        del response.headers["location"]


class _BorrowedTransport(httpx.AsyncBaseTransport):
    """调用方传入的传输层：请求结束时不关闭（AsyncClient 退出时会关闭它的传输层）。"""

    def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
        self._inner = inner

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        return None


def http_client(transport: httpx.AsyncBaseTransport | None) -> httpx.AsyncClient:
    """渠道请求用的 HTTP 客户端：连接 10 秒超时（整体 30 秒由 _round_trip 控制），不跟随重定向（签名过的请求不应
    转发到别的地址），读取代理环境变量。"""
    return httpx.AsyncClient(
        transport=None if transport is None else _BorrowedTransport(transport),
        trust_env=True,
        follow_redirects=False,
        timeout=httpx.Timeout(TOTAL_TIMEOUT, connect=CONNECT_TIMEOUT),
        event_hooks={"response": [_drop_location]},
    )


def _utf8(text: str) -> bytes:
    """String#getBytes(UTF_8)：落单的代理项写成 `?`。"""
    return text.encode("utf-8", "replace")


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(_utf8(text)).hexdigest()


def _hmac_sha256(key: bytes, text: str) -> bytes:
    return hmac.new(key, _utf8(text), hashlib.sha256).digest()


def _jackson_object_json(entries: list[KeyValue]) -> str:
    """yudao JsonUtils.toJsonString(LinkedHashMap)：按条目顺序写，值按 Jackson 的写法。"""
    return "{" + ",".join(quote_json(entry.key) + ":" + write_json(entry.value) for entry in entries) + "}"


def _utc(now: datetime) -> datetime:
    return now.astimezone(UTC)


def _iso_seconds(now: datetime) -> str:
    """yyyy-MM-dd'T'HH:mm:ss'Z'（UTC）。"""
    t = _utc(now)
    return f"{t.year:04d}-{t.month:02d}-{t.day:02d}T{t.hour:02d}:{t.minute:02d}:{t.second:02d}Z"


def _compact_seconds(now: datetime) -> str:
    """yyyyMMdd'T'HHmmss'Z'（UTC）。"""
    t = _utc(now)
    return f"{t.year:04d}{t.month:02d}{t.day:02d}T{t.hour:02d}{t.minute:02d}{t.second:02d}Z"


_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def _epoch_seconds(now: datetime) -> int:
    return (_utc(now) - _EPOCH) // timedelta(seconds=1)


def _epoch_millis(now: datetime) -> int:
    return (_utc(now) - _EPOCH) // timedelta(milliseconds=1)


def _out_of_range() -> JavaError:
    """时间超出 Python datetime 的年份范围（Java LocalDateTime 能表示）。"""
    return JavaError("DateTimeException", "时间超出 Python datetime 支持的范围（1-9999 年）")


def java_class_of(value: HutoolValue) -> str:
    """值在 Hutool 里的 Java 类名（只用于异常消息）。"""
    return {
        Kind.NULL: "cn.hutool.json.JSONNull",
        Kind.BOOL: "java.lang.Boolean",
        Kind.STRING: "java.lang.String",
        Kind.INT: "java.lang.Integer",
        Kind.DECIMAL: "java.math.BigDecimal",
        Kind.ARRAY: "cn.hutool.json.JSONArray",
    }.get(value.kind, "cn.hutool.json.JSONObject")


def cast_item(item: HutoolValue) -> HutoolValue:
    """回调数组元素强转 JSONObject，不是对象时抛 ClassCastException。"""
    if item.kind == Kind.OBJECT:
        return item
    raise class_cast_exception(java_class_of(item))


def parse_item_array(text: str) -> list[HutoolValue]:
    """JSONUtil.parseArray(text) 并把每个元素强转为 JSONObject（阿里云、腾讯云回调）。"""
    return [cast_item(item) for item in hutool_parse_json(text, True).items]


class _BaseClient:
    def __init__(self, properties: ChannelProperties, options: ClientOptions, api_key: str, api_secret: str) -> None:
        self.api_key = api_key
        self.api_secret = api_secret
        self.signature = properties.signature
        self.callback_url = properties.callback_url
        self.transport = options.transport
        self.rewrite_url = options.rewrite_url
        self.time_zone = options.time_zone
        self.now: Callable[[], datetime] = options.now or _utc_now
        self.uuid: Callable[[], str] = options.uuid or _random_uuid

    async def _round_trip(
        self, method: str, raw_url: str, host: str, headers: list[tuple[str, str]], body: str | None
    ) -> str:
        """发一次请求并返回响应体文本，不看状态码（同 Hutool HttpUtils#post、get）。host 是请求的 Host 头。"""
        target = raw_url if self.rewrite_url is None else self.rewrite_url(raw_url)
        try:
            async with asyncio.timeout(TOTAL_TIMEOUT):
                return await self._fetch(method, target, host, headers, body)
        except TimeoutError:
            raise SmsChannelError("请求短信渠道超时", timeout=True) from None

    async def _fetch(
        self, method: str, target: str, host: str, headers: list[tuple[str, str]], body: str | None
    ) -> str:
        # Host 头单独发送（JDK 的 HttpURLConnection 同样忽略显式设置的 Host 头）；其余保持头名的大小写与 Java 一致
        request_headers: list[tuple[bytes, bytes]] = [(b"Host", _utf8(host))]
        request_headers += [(_utf8(name), _utf8(value)) for name, value in headers if name.lower() != "host"]
        async with http_client(self.transport) as client:
            try:
                request = client.build_request(
                    method, target, headers=request_headers, content=None if body is None else _utf8(body)
                )
            except (httpx.InvalidURL, httpx.HTTPError, ValueError, TypeError):
                raise SmsChannelError("请求短信渠道失败") from None
            try:
                response = await client.send(request, stream=True)
            except httpx.TimeoutException:
                raise SmsChannelError("请求短信渠道超时", timeout=True) from None
            except httpx.ConnectError:
                raise SmsChannelError("连接短信渠道失败") from None
            except (httpx.HTTPError, OSError, ValueError):
                raise SmsChannelError("请求短信渠道失败") from None
            try:
                chunks: list[bytes] = []
                size = 0
                async for chunk in response.aiter_bytes():
                    size += len(chunk)
                    if size > MAX_RESPONSE_BYTES:
                        raise SmsChannelError("读取短信渠道响应失败")
                    chunks.append(chunk)
            except httpx.TimeoutException:
                raise SmsChannelError("请求短信渠道超时", timeout=True) from None
            except (httpx.HTTPError, OSError, ValueError):
                raise SmsChannelError("读取短信渠道响应失败") from None
            finally:
                await response.aclose()
        return b"".join(chunks).decode("utf-8", "replace")

    async def _request_object(
        self, method: str, raw_url: str, host: str, headers: list[tuple[str, str]], body: str | None
    ) -> HutoolValue:
        """_round_trip 之后按 JSONUtil.parseObj 解析。"""
        text = await self._round_trip(method, raw_url, host, headers, body)
        try:
            return hutool_parse_json(text, False)
        except JavaError:
            raise _not_json() from None

    def _receive_time(self, item: HutoolValue, key: str) -> datetime | None:
        """取对象某个键的 getLocalDateTime(key, null)，墙上时间超出 datetime 的范围时为 None。"""
        value = item.get(key)
        if value is None:
            return None
        wall = value.local_date_time(self.time_zone, self.now())
        return None if wall is None else wall.to_datetime()

    @staticmethod
    def _long_of(item: HutoolValue, key: str) -> int | None:
        value = item.get(key)
        return None if value is None else value.long()

    @staticmethod
    def _bool_of(item: HutoolValue, key: str) -> bool | None:
        value = item.get(key)
        return None if value is None else value.boolean()


def _audit_status(code: int, mapping: dict[int, int]) -> int:
    if code not in mapping:
        raise illegal_argument(f"未知审核状态({code})")
    return mapping[code]


# ========== 阿里云 ==========

ALIYUN_URL = "https://dysmsapi.aliyuncs.com"
ALIYUN_HOST = "dysmsapi.aliyuncs.com"
ALIYUN_VERSION = "2017-05-25"


class AliyunSmsClient(_BaseClient):
    async def send_sms(self, log_id: int, mobile: str, api_template_id: str, params: list[KeyValue]) -> SendResult:
        if self.signature is None or hutool_trim(self.signature) == "":
            raise illegal_argument("短信签名不能为空")
        response = await self._request(
            "SendSms",
            [
                ("PhoneNumbers", mobile),
                ("SignName", self.signature),
                ("TemplateCode", api_template_id),
                ("TemplateParam", _jackson_object_json(linked_map_entries(params))),
                ("OutId", str(log_id)),
            ],
        )
        code = response.str_of("Code")
        return SendResult(
            success=code == "OK",
            serial_no=response.str_of("BizId"),
            api_request_id=response.str_of("RequestId"),
            api_code=code,
            api_msg=response.str_of("Message"),
        )

    def parse_receive_status(self, text: str) -> list[ReceiveResult]:
        return [
            ReceiveResult(
                success=self._bool_of(item, "success"),
                error_code=item.str_of("err_code"),
                error_msg=item.str_of("err_msg"),
                mobile=item.str_of("phone_number"),
                receive_time=self._receive_time(item, "report_time"),
                serial_no=item.str_of("biz_id"),
                log_id=self._long_of(item, "out_id"),
            )
            for item in parse_item_array(text)
        ]

    async def get_sms_template(self, api_template_id: str) -> TemplateResult | None:
        response = await self._request("GetSmsTemplate", [("TemplateCode", api_template_id)])
        if response.str_of("Code") != "OK":
            return None
        item = response.get("TemplateStatus")
        status = None if item is None else item.integer()
        if status is None:
            raise null_pointer('Cannot invoke "java.lang.Integer.intValue()" because "templateStatus" is null')
        audit = _audit_status(status, {0: AUDIT_CHECKING, 1: AUDIT_SUCCESS, 2: AUDIT_FAIL})
        return TemplateResult(
            id=response.str_of("TemplateCode"),
            content=response.str_of("TemplateContent"),
            audit_status=audit,
            audit_reason=response.str_of("Reason"),
        )

    async def _request(self, api_name: str, query: list[tuple[str, str]]) -> HutoolValue:
        """AliyunSmsClient#request（ACS3-HMAC-SHA256）。"""
        query = sorted(query, key=lambda param: param[0])
        query_string = "&".join(percent_code(name) + "=" + percent_code(value) for name, value in query)
        # 空请求体，短信 API 是 RPC 接口，参数都在 query 里
        hashed_payload = _sha256_hex("")
        # TreeMap 的键顺序：host、x-acs-action、x-acs-content-sha256、x-acs-date、x-acs-signature-nonce、x-acs-version
        headers = [
            ("host", ALIYUN_HOST),
            ("x-acs-action", api_name),
            ("x-acs-content-sha256", hashed_payload),
            ("x-acs-date", _iso_seconds(self.now())),
            ("x-acs-signature-nonce", self.uuid()),
            ("x-acs-version", ALIYUN_VERSION),
        ]
        canonical_headers = "".join(f"{name}:{java_trim(value)}\n" for name, value in headers)
        signed = ";".join(name for name, _ in headers)
        canonical_request = f"POST\n/\n{query_string}\n{canonical_headers}\n{signed}\n{hashed_payload}"
        string_to_sign = "ACS3-HMAC-SHA256\n" + _sha256_hex(canonical_request)
        signature = _hmac_sha256(_utf8(self.api_secret), string_to_sign).hex()
        headers += [
            (
                "Authorization",
                f"ACS3-HMAC-SHA256 Credential={self.api_key}, SignedHeaders={signed}, Signature={signature}",
            ),
            # Hutool 的 POST 默认表单类型
            ("Content-Type", "application/x-www-form-urlencoded;charset=UTF-8"),
        ]
        return await self._request_object("POST", ALIYUN_URL + "?" + query_string, ALIYUN_HOST, headers, "")


# ========== 腾讯云 ==========

TENCENT_HOST = "sms.tencentcloudapi.com"
TENCENT_VERSION = "2021-01-11"
TENCENT_REGION = "ap-guangzhou"


def _required_text(item: HutoolValue, key: str) -> str:
    """statusResult.get(key).toString()：缺少键抛 NullPointerException，值为 JSON null 时是 "null"。"""
    value = item.get(key)
    if value is None:
        raise null_pointer(
            'Cannot invoke "Object.toString()" because the return value of "cn.hutool.json.JSONObject.get(Object)" '
            "is null"
        )
    text = value.to_str()
    return "null" if text is None else text


_NPE_GET_ARRAY = (
    'Cannot invoke "cn.hutool.json.JSONArray.getJSONObject(int)" because the return value of '
    '"cn.hutool.json.JSONObject.getJSONArray(String)" is null'
)


class TencentSmsClient(_BaseClient):
    def __init__(self, properties: ChannelProperties, options: ClientOptions, api_key: str, api_secret: str) -> None:
        super().__init__(properties, options, api_key, api_secret)
        self.secret_id = sub_before_last_space(api_key)
        self.sdk_app_id = sub_after_last_space(api_key)

    async def send_sms(self, log_id: int, mobile: str, api_template_id: str, params: list[KeyValue]) -> SendResult:
        # TreeMap 的键顺序；SignName 为 null 时 Hutool 不写该键
        body = '{"PhoneNumberSet":[' + hutool_quote(mobile) + "]"
        if self.signature is not None:
            body += ',"SignName":' + hutool_quote(self.signature)
        body += ',"SmsSdkAppId":' + hutool_quote(self.sdk_app_id)
        body += ',"TemplateId":' + hutool_quote(api_template_id)
        body += ',"TemplateParamSet":[' + ",".join(hutool_quote(object_string(p.value)) for p in params) + "]}"
        response = await self._request("SendSms", body)

        result = response.object_of("Response")
        if result is None:
            raise null_pointer(
                'Cannot invoke "cn.hutool.json.JSONObject.getJSONObject(String)" because "responseResult" is null'
            )
        failure = result.object_of("Error")
        if failure is not None:
            return SendResult(
                success=False,
                api_request_id=result.str_of("RequestId"),
                api_code=failure.str_of("Code"),
                api_msg=failure.str_of("Message"),
            )
        statuses = result.array_of("SendStatusSet")
        if statuses is None:
            raise null_pointer(_NPE_GET_ARRAY)
        send_result = statuses.object_at(0)
        if send_result is None:
            raise null_pointer('Cannot invoke "cn.hutool.json.JSONObject.getStr(Object)" because "sendResult" is null')
        return SendResult(
            success=send_result.str_of("Code") == "Ok",
            api_request_id=result.str_of("RequestId"),
            serial_no=send_result.str_of("SerialNo"),
            api_msg=send_result.str_of("Message"),
        )

    def parse_receive_status(self, text: str) -> list[ReceiveResult]:
        return [
            ReceiveResult(
                success=item.str_of("report_status") == "SUCCESS",
                error_code=item.str_of("errmsg"),
                error_msg=item.str_of("description"),
                mobile=item.str_of("mobile"),
                receive_time=self._receive_time(item, "user_receive_time"),
                serial_no=item.str_of("sid"),
            )
            for item in parse_item_array(text)
        ]

    async def get_sms_template(self, api_template_id: str) -> TemplateResult | None:
        # Integer.valueOf(apiTemplateId) 先于请求执行
        template_id = java_parse_integer(api_template_id, 32)
        body = '{"International":0,"TemplateIdSet":[' + str(template_id) + "]}"
        response = await self._request("DescribeSmsTemplateList", body)

        result = response.object_of("Response")
        if result is None:
            raise null_pointer(
                'Cannot invoke "cn.hutool.json.JSONObject.getJSONArray(String)" because the return value of '
                '"cn.hutool.json.JSONObject.getJSONObject(String)" is null'
            )
        statuses = result.array_of("DescribeTemplateStatusSet")
        if statuses is None:
            raise null_pointer(_NPE_GET_ARRAY)
        status_result = statuses.object_at(0)
        if status_result is None:
            raise null_pointer('Cannot invoke "cn.hutool.json.JSONObject.get(Object)" because "statusResult" is null')
        # 按 Java 的求值顺序：TemplateContent、StatusCode、ReviewReply
        content = _required_text(status_result, "TemplateContent")
        item = status_result.get("StatusCode")
        code = None if item is None else item.integer()
        if code is None:
            raise null_pointer(
                'Cannot invoke "java.lang.Integer.intValue()" because the return value of '
                '"cn.hutool.json.JSONObject.getInt(Object)" is null'
            )
        audit = _audit_status(code, {1: AUDIT_CHECKING, 0: AUDIT_SUCCESS, -1: AUDIT_FAIL})
        reason = _required_text(status_result, "ReviewReply")
        return TemplateResult(id=api_template_id, content=content, audit_status=audit, audit_reason=reason)

    async def _request(self, action: str, payload: str) -> HutoolValue:
        """TencentSmsClient#request（TC3-HMAC-SHA256）。"""
        now = self.now()
        utc = _utc(now)
        date = f"{utc.year:04d}-{utc.month:02d}-{utc.day:02d}"
        timestamp = str(_epoch_seconds(now))
        canonical_headers = (
            f"content-type:application/json; charset=utf-8\nhost:{TENCENT_HOST}\nx-tc-action:{action.lower()}\n"
        )
        signed_headers = "content-type;host;x-tc-action"
        canonical_request = f"POST\n/\n\n{canonical_headers}\n{signed_headers}\n{_sha256_hex(payload)}"
        credential_scope = date + "/sms/tc3_request"
        string_to_sign = f"TC3-HMAC-SHA256\n{timestamp}\n{credential_scope}\n{_sha256_hex(canonical_request)}"
        secret_date = _hmac_sha256(_utf8("TC3" + self.api_secret), date)
        secret_service = _hmac_sha256(secret_date, "sms")
        secret_signing = _hmac_sha256(secret_service, "tc3_request")
        signature = _hmac_sha256(secret_signing, string_to_sign).hex()
        headers = [
            ("Content-Type", "application/json; charset=utf-8"),
            ("X-TC-Action", action),
            ("X-TC-Timestamp", timestamp),
            ("X-TC-Version", TENCENT_VERSION),
            ("X-TC-Region", TENCENT_REGION),
            (
                "Authorization",
                f"TC3-HMAC-SHA256 Credential={self.secret_id}/{credential_scope}, "
                f"SignedHeaders={signed_headers}, Signature={signature}",
            ),
        ]
        return await self._request_object("POST", "https://" + TENCENT_HOST, TENCENT_HOST, headers, payload)


# ========== 华为云 ==========

HUAWEI_URL = "https://smsapi.cn-north-4.myhuaweicloud.com:443/sms/batchSendSms/v1"
HUAWEI_HOST = "smsapi.cn-north-4.myhuaweicloud.com:443"
HUAWEI_SIGNED_HEADER = "content-type;host;x-sdk-date"


def _append_to_body(parts: list[str], key: str, value: str | None) -> None:
    """HuaweiSmsClient#appendToBody：值为 null 或空串时整段（含前面的 &）都不写。"""
    if value:
        parts.append(key + java_url_encode(value))


class HuaweiSmsClient(_BaseClient):
    def __init__(self, properties: ChannelProperties, options: ClientOptions, api_key: str, api_secret: str) -> None:
        super().__init__(properties, options, api_key, api_secret)
        self.access_key = sub_before_last_space(api_key)
        self.sender = sub_after_last_space(api_key)

    async def send_sms(self, log_id: int, mobile: str, api_template_id: str, params: list[KeyValue]) -> SendResult:
        paras = "[" + ",".join(quote_json(object_string(param.value)) for param in params) + "]"
        parts: list[str] = []
        _append_to_body(parts, "from=", self.sender)
        _append_to_body(parts, "&to=", mobile)
        _append_to_body(parts, "&templateId=", api_template_id)
        _append_to_body(parts, "&templateParas=", paras)
        _append_to_body(parts, "&statusCallback=", self.callback_url)
        _append_to_body(parts, "&extend=", str(log_id))
        response = await self._request("/sms/batchSendSms/v1/", "POST", "".join(parts))

        item = response.get("result")
        if item is None:
            # 例如说：密钥不正确
            return SendResult(success=False, api_code=response.str_of("code"), api_msg=response.str_of("description"))
        results = item.as_array()
        if results is None:
            raise null_pointer(_NPE_GET_ARRAY)
        send_result = results.object_at(0)
        if send_result is None:
            raise null_pointer('Cannot invoke "cn.hutool.json.JSONObject.getStr(Object)" because "sendResult" is null')
        return SendResult(
            success=response.str_of("code") == "000000",
            serial_no=send_result.str_of("smsMsgId"),
            api_code=send_result.str_of("status"),
        )

    async def _request(self, uri: str, method: str, request_body: str) -> HutoolValue:
        """HuaweiSmsClient#request（SDK-HMAC-SHA256）。签名用的 uri 末尾带 `/`，实际请求的地址不带（Java 现状）。"""
        sdk_date = _compact_seconds(self.now())
        canonical_headers = (
            f"content-type:application/x-www-form-urlencoded\nhost:{HUAWEI_HOST}\nx-sdk-date:{sdk_date}\n"
        )
        canonical_request = (
            f"{method}\n{uri}\n\n{canonical_headers}\n{HUAWEI_SIGNED_HEADER}\n{_sha256_hex(request_body)}"
        )
        string_to_sign = f"SDK-HMAC-SHA256\n{sdk_date}\n{_sha256_hex(canonical_request)}"
        signature = _hmac_sha256(_utf8(self.api_secret), string_to_sign).hex()
        headers = [
            ("Content-Type", "application/x-www-form-urlencoded"),
            ("X-Sdk-Date", sdk_date),
            (
                "Authorization",
                f"SDK-HMAC-SHA256 Access={self.access_key}, SignedHeaders={HUAWEI_SIGNED_HEADER}, "
                f"Signature={signature}",
            ),
        ]
        return await self._request_object(method, HUAWEI_URL, HUAWEI_HOST, headers, request_body)

    def parse_receive_status(self, text: str) -> list[ReceiveResult]:
        params = hutool_decode_param_map(text)
        status = params.get("status")
        # 按 Java 的求值顺序：updateTime（Instant.parse）先于 extend（Long.valueOf）
        update_time = java_parse_instant_utc(params.get("updateTime"))
        log_id = java_parse_integer(params.get("extend"), 64)
        # UTC 的墙上时间原样作为服务时区的 LocalDateTime（Java 现状）
        receive_time = update_time.to_datetime()
        if receive_time is None:
            raise _out_of_range()
        return [
            ReceiveResult(
                success=status == "DELIVRD",
                error_code=status,
                error_msg=params.get("statusDesc"),
                mobile=params.get("to"),
                receive_time=receive_time,
                serial_no=params.get("smsMsgId"),
                log_id=log_id,
            )
        ]

    async def get_sms_template(self, api_template_id: str) -> TemplateResult | None:
        """华为的模板查询与发送是两套密钥，Java 不请求渠道，只校验「模板编号 sender」的格式。"""
        if java_split_space_len(api_template_id) != 2:
            raise illegal_argument("格式不正确，需要满足：apiTemplateId sender")
        return TemplateResult(id=api_template_id, audit_status=AUDIT_SUCCESS)


# ========== 七牛云 ==========

QINIU_HOST = "sms.qiniuapi.com"
QINIU_URL = "https://" + QINIU_HOST
# Java Instant 的范围（秒）
_INSTANT_MIN_SECONDS = -31557014167219200
_INSTANT_MAX_SECONDS = 31556889864403199


def qiniu_send_body(api_template_id: str, mobile: str, log_id: int, params: list[KeyValue]) -> str:
    """七牛发送请求的 JSON（Hutool JSONUtil.toJsonStr(LinkedHashMap)）。parameters 是 CollStreamUtil.toMap 得到的
    HashMap，Hutool 按它的遍历顺序写出，值为 null 的键不写。"""
    members: list[str] = []
    for entry in hash_map_entries(params):
        value = from_java_value(entry.value)
        if value.kind == Kind.NULL:
            continue
        members.append(hutool_quote(entry.key) + ":" + value.write_hutool(True))
    return (
        '{"template_id":'
        + hutool_quote(api_template_id)
        + ',"mobile":'
        + hutool_quote(mobile)
        + ',"parameters":{'
        + ",".join(members)
        + '},"seq":'
        + hutool_quote(str(log_id))
        + "}"
    )


def convert_qiniu_audit_status(status: str | None) -> int:
    """QiniuSmsClient#convertSmsTemplateAuditStatus。未知状态的文案沿用 Java 里的
    String.format("未知审核状态(%str)", status)：`%s` 之后多出字面量 "tr"。"""
    if status is None:
        raise null_pointer('Cannot invoke "String.hashCode()" because "<local2>" is null')
    mapping = {"passed": AUDIT_SUCCESS, "reviewing": AUDIT_CHECKING, "rejected": AUDIT_FAIL}
    if status not in mapping:
        raise illegal_argument(f"未知审核状态({status}tr)")
    return mapping[status]


class QiniuSmsClient(_BaseClient):
    async def send_sms(self, log_id: int, mobile: str, api_template_id: str, params: list[KeyValue]) -> SendResult:
        body = qiniu_send_body(api_template_id, mobile, log_id, params)
        response = await self._request("POST", "/v1/message/single", body)
        failure = response.str_of("error")
        if failure:
            return SendResult(
                success=False,
                api_code=failure,
                api_request_id=response.str_of("request_id"),
                api_msg=response.str_of("message"),
            )
        return SendResult(success=response.contains_key("message_id"), serial_no=response.str_of("message_id"))

    async def get_sms_template(self, api_template_id: str) -> TemplateResult | None:
        response = await self._request("GET", "/v1/template/" + api_template_id, None)
        template_id = response.str_of("id")
        content = response.str_of("template")
        audit = convert_qiniu_audit_status(response.str_of("audit_status"))
        return TemplateResult(
            id=template_id, content=content, audit_status=audit, audit_reason=response.str_of("reject_reason")
        )

    async def _request(self, method: str, path: str, body: str | None) -> HutoolValue:
        """QiniuSmsClient#request：body 为 None 表示没有请求体（GET）。"""
        sign_date = _compact_seconds(self.now())
        headers = [
            ("HOST", QINIU_HOST),
            ("Authorization", self._sign(method, path, body or "", sign_date)),
            ("Content-Type", "application/json"),
            ("X-Qiniu-Date", sign_date),
        ]
        return await self._request_object(method, QINIU_URL + path, QINIU_HOST, headers, body)

    def _sign(self, method: str, path: str, body: str, sign_date: str) -> str:
        """QiniuSmsClient#getSignature：HMAC-SHA1 的 URL 安全 Base64（Hutool digestBase64(data, true) 不带填充）。"""
        data = (
            f"{method.upper()} {path}\nHost: {QINIU_HOST}\nContent-Type: application/json\n"
            f"X-Qiniu-Date: {sign_date}\n\n{body}"
        )
        digest = hmac.new(_utf8(self.api_secret), _utf8(data), hashlib.sha1).digest()
        return f"Qiniu {self.api_key}:" + base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")

    def parse_receive_status(self, text: str) -> list[ReceiveResult]:
        items = hutool_parse_json(text, False).array_of("items")
        results: list[ReceiveResult] = []
        if items is None:
            return results
        for element in items.items:
            item = cast_item(element)
            state = item.str_of("status")
            mobile = item.str_of("mobile")
            # LocalDateTimeUtils.ofEpochSecond(statusObj.getLong("delivrd_at"))：null 拆箱抛 NullPointerException
            delivered = self._long_of(item, "delivrd_at")
            if delivered is None:
                raise null_pointer(
                    'Cannot invoke "java.lang.Long.longValue()" because the return value of '
                    '"cn.hutool.json.JSONObject.getLong(Object)" is null'
                )
            if not _INSTANT_MIN_SECONDS <= delivered <= _INSTANT_MAX_SECONDS:
                raise JavaError("DateTimeException", "Instant exceeds minimum or maximum instant")
            wall = wall_clock_at(delivered, 0, self.time_zone)
            receive_time = None if wall is None else wall.to_datetime()
            if receive_time is None:
                raise _out_of_range()
            results.append(
                ReceiveResult(
                    success=state == "DELIVRD",
                    error_msg=state,
                    mobile=mobile,
                    receive_time=receive_time,
                    serial_no=item.str_of("message_id"),
                    log_id=self._long_of(item, "seq"),
                )
            )
        return results


# ========== 钉钉（调试） ==========

DING_TALK_HOST = "oapi.dingtalk.com"


def _map_get_str(value: JsonValue, key: str) -> str | None:
    """Hutool MapUtil.getStr(map, key)：缺少键或值为 null 时是 None，其余是 Java 的 toString。"""
    if not isinstance(value, dict):
        return None
    item = value.get(key)
    return None if item is None else object_string(item)


class DebugDingTalkSmsClient(_BaseClient):
    async def send_sms(self, log_id: int, mobile: str, api_template_id: str, params: list[KeyValue]) -> SendResult:
        # 请求地址：sign 不做 URL 编码，同 Java（String.format 直接拼接）
        timestamp = _epoch_millis(self.now())
        sign_data = _hmac_sha256(_utf8(self.api_secret), f"{timestamp}\n{self.api_secret}")
        sign = base64.b64encode(sign_data).decode("ascii")
        request_url = (
            f"https://{DING_TALK_HOST}/robot/send?access_token={self.api_key}&timestamp={timestamp}&sign={sign}"
        )

        # 内容：模板参数是 LinkedHashMap#toString
        pairs = ", ".join(entry.key + "=" + object_string(entry.value) for entry in linked_map_entries(params))
        content = f"【模拟短信】\n手机号：{mobile}\n短信日志编号：{log_id}\n模板参数：{{{pairs}}}"
        # 请求体是 java.util.HashMap，Jackson 按它的遍历顺序写出
        root: JavaHashMap[str] = JavaHashMap()
        root.put("msgtype", '"text"')
        root.put("text", '{"content":' + quote_json(content) + "}")
        body = "{" + ",".join(quote_json(key) + ":" + value for key, value in root.items()) + "}"

        headers = [("Content-Type", "application/json;charset=UTF-8")]
        text = await self._round_trip("POST", request_url, DING_TALK_HOST, headers, body)
        # JsonUtils.parseObject(text, Map.class)：空串为 null，其余必须是 JSON 对象（或字面量 null）
        error_code: str | None = None
        error_msg: str | None = None
        if text != "":
            try:
                response = parse_first(text)
            except JsonValueError:
                raise _not_json() from None
            if response is not None and not isinstance(response, dict):
                raise _not_json()
            error_code = _map_get_str(response, "errcode")
            error_msg = _map_get_str(response, "errorMsg")
        return SendResult(success=error_code == "0", serial_no=self.uuid(), api_code=error_code, api_msg=error_msg)

    def parse_receive_status(self, text: str) -> list[ReceiveResult]:
        raise JavaError("UnsupportedOperationException", "模拟短信客户端，暂时无需解析回调")

    async def get_sms_template(self, api_template_id: str) -> TemplateResult | None:
        return TemplateResult(id=api_template_id, content="", audit_status=AUDIT_SUCCESS, audit_reason="")


__all__ = [
    "CONNECT_TIMEOUT",
    "MAX_RESPONSE_BYTES",
    "TOTAL_TIMEOUT",
    "AliyunSmsClient",
    "ClientOptions",
    "DebugDingTalkSmsClient",
    "HuaweiSmsClient",
    "QiniuSmsClient",
    "SmsChannelError",
    "TencentSmsClient",
    "convert_qiniu_audit_status",
    "http_client",
    "new_client",
    "qiniu_send_body",
]
