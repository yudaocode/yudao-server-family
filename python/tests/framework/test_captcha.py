"""验证码：AES 与 PointVO 解析、三种模式的获取与判定、一次性消费（存储用内存实现；真实 Redis 见集成测试）。"""

import asyncio
import base64
import io
import json

import pytest
from PIL import Image

from app.framework.captcha.codec import (
    CaptchaCodecError,
    Point,
    decrypt,
    encrypt,
    generate_key,
    parse_double_as_int,
    parse_point,
    parse_points,
)
from app.framework.captcha.engine import (
    KEY_PREFIX,
    SECOND_KEY_PREFIX,
    CaptchaEngine,
    CaptchaError,
    CaptchaType,
    Generated,
    RepError,
)


class MemoryStore:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.ttls: dict[str, int] = {}

    async def set(self, key: str, value: str, ttl_seconds: int) -> None:
        self.values[key] = value
        self.ttls[key] = ttl_seconds

    async def take(self, key: str) -> str | None:
        await asyncio.sleep(0)
        return self.values.pop(key, None)

    async def delete(self, key: str) -> bool:
        await asyncio.sleep(0)
        return self.values.pop(key, None) is not None


def test_aes_matches_java_vector_and_errors() -> None:
    # Java AESUtil.aesEncrypt("{\"x\":1,\"y\":5}", "0123456789abcdef") 等价于 openssl aes-128-ecb + PKCS#7
    key = "0123456789abcdef"
    encrypted = encrypt('{"x":1,"y":5}', key)
    assert decrypt(encrypted, key) == '{"x":1,"y":5}'
    assert len(base64.b64decode(encrypted)) == 16
    assert encrypt("abc", " ") == "abc"
    assert decrypt("", key) is None
    with pytest.raises(CaptchaCodecError, match="Illegal base64"):
        decrypt("@@@", key)
    with pytest.raises(CaptchaCodecError, match="multiple of 16"):
        decrypt(base64.b64encode(b"short").decode(), key)
    with pytest.raises(CaptchaCodecError, match="Invalid AES key length"):
        encrypt("abc", "short")
    assert len(generate_key()) == 16


def test_point_parsing_follows_aj() -> None:
    assert parse_point('{"secretKey":"k","x":12.9,"y":5}') == Point("k", 12, 5)
    assert parse_point('{"x":"1e10","y":-2147483649}') == Point("", 2147483647, -2147483648)
    assert parse_point('{"x":"abc","y":5}') is None
    assert parse_point('{"x"}') is None
    assert parse_points('[{"x":1,"y":2},{"x":3,"y":4}]') == [Point("", 1, 2), Point("", 3, 4)]
    assert parse_double_as_int(" 3.7d ") == 3
    assert parse_double_as_int("NaN") == 0
    assert parse_double_as_int("-Infinity") == -2147483648
    # Java FloatingDecimal 只认 ASCII 数字
    assert parse_double_as_int(chr(0xFF11) + chr(0xFF12)) is None
    assert parse_double_as_int("1" + chr(0x0662)) is None


def compact(value: object) -> str:
    """前端提交的紧凑 JSON（AJ PointVO#parse 按 `,`、`:` 手写拆分，不认带空格的键）。"""
    return json.dumps(value, separators=(",", ":"))


def decode_image(data: str) -> Image.Image:
    return Image.open(io.BytesIO(base64.b64decode(data)))


async def test_block_puzzle_success_replay_and_ticket() -> None:
    store = MemoryStore()
    engine = CaptchaEngine(CaptchaType.BLOCK_PUZZLE, "芋道源码", store)
    generated = await engine.get()
    assert isinstance(generated, Generated)
    assert decode_image(generated.original_image_base64).size == (310, 155)
    assert generated.jigsaw_image_base64 is not None and generated.word_list is None
    stored = json.loads(store.values[KEY_PREFIX + generated.token])
    assert store.ttls[KEY_PREFIX + generated.token] == 120
    assert 200 <= stored["x"] < 310 and stored["y"] == 5 and stored["secretKey"] == generated.secret_key
    plain = compact({"x": stored["x"] + 4.9, "y": 5})
    assert await engine.check(generated.token, encrypt(plain, generated.secret_key)) is None
    # 一级挑战已消费
    rep = await engine.check(generated.token, encrypt(plain, generated.secret_key))
    assert rep == RepError("6110", "验证码已失效，请重新获取")
    ticket = encrypt(generated.token + "---" + plain, generated.secret_key)
    assert store.values[SECOND_KEY_PREFIX + ticket] == generated.token
    assert store.ttls[SECOND_KEY_PREFIX + ticket] == 180
    assert await engine.verification(ticket) is None
    assert await engine.verification(ticket) == "验证码已失效，请重新获取"
    # AJ StringUtils.isEmpty 只认 null 与空串：空白票据按缓存不存在处理
    assert await engine.verification(" ") == "验证码已失效，请重新获取"
    assert await engine.verification("") == "captchaVerification不能为空"


async def test_block_puzzle_rejects_offset_foreign_token_and_bad_cipher() -> None:
    store = MemoryStore()
    engine = CaptchaEngine(CaptchaType.BLOCK_PUZZLE, "", store)
    generated = await engine.get()
    assert isinstance(generated, Generated)
    x = json.loads(store.values[KEY_PREFIX + generated.token])["x"]
    rep = await engine.check(generated.token, encrypt(compact({"x": x + 6, "y": 5}), generated.secret_key))
    assert rep == RepError("6111", "验证失败")
    assert await engine.check("second-" + "a" * 24, "x") == RepError("6110", "验证码已失效，请重新获取")
    assert await engine.check("null", None) == RepError("6110", "验证码已失效，请重新获取")
    generated = await engine.get()
    assert isinstance(generated, Generated)
    rep = await engine.check(generated.token, "@@@")
    assert rep is not None and rep.code == "0001"


async def test_concurrent_checks_issue_one_ticket() -> None:
    store = MemoryStore()
    engine = CaptchaEngine(CaptchaType.BLOCK_PUZZLE, "芋道源码", store)
    generated = await engine.get()
    assert isinstance(generated, Generated)
    x = json.loads(store.values[KEY_PREFIX + generated.token])["x"]
    pointer = encrypt(compact({"x": x, "y": 5}), generated.secret_key)
    results = await asyncio.gather(*(engine.check(generated.token, pointer) for _ in range(8)))
    assert results.count(None) == 1
    assert sum(1 for item in results if item is not None and item.code == "6110") == 7


async def test_click_word_three_points_in_order() -> None:
    store = MemoryStore()
    engine = CaptchaEngine(CaptchaType.CLICK_WORD, "芋道源码", store)
    generated = await engine.get()
    assert isinstance(generated, Generated)
    assert generated.word_list is not None and len(generated.word_list) == 3
    assert generated.jigsaw_image_base64 is None
    points = json.loads(store.values[KEY_PREFIX + generated.token])
    assert len(points) == 3 and [p["x"] for p in points] == sorted(p["x"] for p in points)
    answer = compact([{"x": p["x"] + 10, "y": p["y"] - 10} for p in points])
    assert await engine.check(generated.token, encrypt(answer, generated.secret_key)) is None


WRONG_POINT = RepError("6111", "验证失败")


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ("[A,B,C,X]", None),  # 多交的点忽略，写得不对也不看
        ("[A,B,C,{bad}]", None),
        ("[X,A,B,C]", WRONG_POINT),
        ("[A,B]", CaptchaError),  # 前面的点都对，比到缺少的点时越界
        ("[A,X]", WRONG_POINT),  # 先遇到错的点
        ("[X]", WRONG_POINT),
        ("[]", CaptchaError),
        ("[A,{bad},C]", CaptchaError),
    ],
)
async def test_click_word_point_count(answer: str, expected: RepError | type[CaptchaError] | None) -> None:
    """ClickWordCaptchaServiceImpl#check 按挑战的点数遍历，循环在 try 之外；挑战都已消费，不通过时不签发票据。"""
    store = MemoryStore()
    engine = CaptchaEngine(CaptchaType.CLICK_WORD, "", store)
    key, token = generate_key(), "a" * 32
    places = {"A": (40, 60), "B": (100, 90), "C": (200, 50)}
    store.values[KEY_PREFIX + token] = "[" + ",".join(Point(key, *at).to_json() for at in places.values()) + "]"
    for name, (x, y) in {**places, "X": (290, 140)}.items():
        answer = answer.replace(name, f'{{"x":{x},"y":{y}}}')
    if isinstance(expected, type):
        with pytest.raises(expected):
            await engine.check(token, encrypt(answer, key))
    else:
        assert await engine.check(token, encrypt(answer, key)) == expected
    ticket = SECOND_KEY_PREFIX + encrypt(token + "---" + answer, key)
    assert list(store.values) == ([ticket] if expected is None else [])


async def test_click_word_accepts_points_left_of_image() -> None:
    """AJ 只比较容差：首字靠左时，容差内的负坐标同样通过。"""
    store = MemoryStore()
    engine = CaptchaEngine(CaptchaType.CLICK_WORD, "", store)
    key = generate_key()
    token = "a" * 32
    for x, expected in ((-12, None), (-13, RepError("6111", "验证失败"))):
        store.values[KEY_PREFIX + token] = f"[{Point(key, 13, 60).to_json()}]"
        assert await engine.check(token, encrypt(compact([{"x": x, "y": 60}]), key)) == expected


@pytest.mark.parametrize(
    ("kind", "x", "y", "passed"),
    [
        # 滑块：x 是闭区间 ±5，小数向零截断；y 必须相等（BlockPuzzleCaptchaServiceImpl#check）
        (CaptchaType.BLOCK_PUZZLE, 225, 5, True),
        (CaptchaType.BLOCK_PUZZLE, 235.9, 5, True),
        (CaptchaType.BLOCK_PUZZLE, 224.9, 5, False),
        (CaptchaType.BLOCK_PUZZLE, 236, 5, False),
        (CaptchaType.BLOCK_PUZZLE, 230, 4, False),
        # 文字点选：两轴都是闭区间 ±25（ClickWordCaptchaServiceImpl#check）
        (CaptchaType.CLICK_WORD, 205, 30, True),
        (CaptchaType.CLICK_WORD, 255, 30, True),
        (CaptchaType.CLICK_WORD, 204, 30, False),
        (CaptchaType.CLICK_WORD, 256, 30, False),
        (CaptchaType.CLICK_WORD, 230, 55, False),
    ],
)
async def test_check_boundaries(kind: CaptchaType, x: float, y: int, passed: bool) -> None:
    """边界取自 captcha-2.0.0 的实际运行结果。"""
    store = MemoryStore()
    engine = CaptchaEngine(kind, "", store)
    key, token = generate_key(), "a" * 32
    block = kind is CaptchaType.BLOCK_PUZZLE
    stored = Point(key, 230, 5 if block else 29).to_json()
    store.values[KEY_PREFIX + token] = stored if block else f"[{stored}]"
    answer = {"x": x, "y": y}
    rep = await engine.check(token, encrypt(compact(answer if block else [answer]), key))
    assert rep == (None if passed else RepError("6111", "验证失败"))


async def test_picture_word_case_insensitive() -> None:
    store = MemoryStore()
    engine = CaptchaEngine(CaptchaType.PICTURE_WORD, "芋道源码", store)
    generated = await engine.get()
    assert isinstance(generated, Generated)
    assert decode_image(generated.original_image_base64).size == (120, 40)
    code, _, key = store.values[KEY_PREFIX + generated.token].partition(",")
    assert len(code) == 4 and key == generated.secret_key
    assert await engine.check(generated.token, code.lower()) is None
    ticket = encrypt(generated.token + "---" + code.lower(), key)
    assert store.values[SECOND_KEY_PREFIX + ticket] == generated.token
    generated = await engine.get()
    assert isinstance(generated, Generated)
    assert await engine.check(generated.token, "0000") == RepError("6111", "验证失败")
    assert await engine.check(generated.token, "0000") == RepError("6110", "验证码已失效，请重新获取")
