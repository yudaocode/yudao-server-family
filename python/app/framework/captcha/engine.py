"""图片验证码引擎，按 AJ-Captcha 2.0.0 的 BlockPuzzleCaptchaServiceImpl、ClickWordCaptchaServiceImpl 与 yudao 的
PictureWordCaptchaServiceImpl 自实现：挑战生成、距离或坐标判定、过期与原子消费、登录票据。

键格式与 Java 一致：一级 `RUNNING:CAPTCHA:{token}`（120 秒），二级 `RUNNING:CAPTCHA:second-{AES(token---明文)}`
（180 秒，值为 token）。与 AJ 不同的防御性处理（响应格式不变）：一级挑战与二级票据都用原子的取出并删除，并发请求
只有一个能通过；token 必须是本引擎生成的 32 位小写十六进制，一级与二级键不会互相顶替；坐标限制在 310×155 的图片内；
文字点选的点数必须与挑战一致。未实现 AJ 的请求频率限制（Java 基线 req-frequency-limit-enable: false）。

引擎只依赖 `CaptchaStore`，Redis 适配在 framework.redis；HTTP 接口、配置和登录时的二次校验在 system。
Pillow 出图放到线程池执行，不占事件循环。

来源与许可：HAN_ZI 字表取自 AJ-Captcha（Apache License 2.0），见同目录 NOTICE.txt 与 LICENSE-Apache-2.0.txt。
"""

from __future__ import annotations

import asyncio
import enum
import re
import threading
import uuid
from dataclasses import dataclass
from typing import Protocol

from PIL import Image

from app.framework.captcha import draw
from app.framework.captcha.codec import (
    CaptchaCodecError,
    Point,
    decrypt,
    encrypt,
    generate_key,
    parse_point,
    parse_points,
    random_int,
    random_range,
)

KEY_PREFIX = "RUNNING:CAPTCHA:"
SECOND_KEY_PREFIX = "RUNNING:CAPTCHA:second-"
EXPIRES_SECONDS = 120
SECOND_EXPIRES_SECONDS = 180
SLIP_OFFSET = 5
HAN_ZI_SIZE = 25
HAN_ZI_SIZE_HALF = HAN_ZI_SIZE // 2
IMAGE_WIDTH = 310
IMAGE_HEIGHT = 155
WORD_COUNT = 4
PICTURE_CHARS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CAPTCHA_INVALID = "验证码已失效，请重新获取"
_TOKEN_RE = re.compile(r"[0-9a-f]{32}")

# AJ ClickWordCaptchaServiceImpl.HAN_ZI
HAN_ZI = (
    "的一了是我不在人们有来他这上着个地到大里说就去子得也和那要下看天时过出小么起你都把好还多没为又可家学只以主会样年想生同老中"
    "十从自面前头道它后然走很像见两用她国动进成回什边作对开而己些现山民候经发工向事命给长水几义三声于高手知理眼志点心战二问但"
    "身方实吃做叫当住听革打呢真全才四已所敌之最光产情路分总条白话东席次亲如被花口放儿常气五第使写军吧文运再果怎定许快明行因别"
    "飞外树物活部门无往船望新带队先力完却站代员机更九您每风级跟笑啊孩万少直意夜比阶连车重便斗马哪化太指变社似士者干石满日决百"
    "原拿群究各六本思解立河村八难早论吗根共让相研今其书坐接应关信觉步反处记将千找争领或师结块跑谁草越字加脚紧爱等习阵怕月青半"
    "火法题建赶位唱海七女任件感准张团屋离色脸片科倒睛利世刚且由送切星导晚表够整认响雪流未场该并底深刻平伟忙提确近亮轻讲农古黑"
    "告界拉名呀土清阳照办史改历转画造嘴此治北必服雨穿内识验传业菜爬睡兴形量咱观苦体众通冲合破友度术饭公旁房极南枪读沙岁线野坚"
    "空收算至政城劳落钱特围弟胜教热展包歌类渐强数乡呼性音答哥际旧神座章帮啦受系令跳非何牛取入岸敢掉忽种装顶急林停息句区衣般报"
    "叶压慢叔背细"
)


class CaptchaType(enum.StrEnum):
    """验证码类型，对应前端 captchaType 与 aj.captcha.type。一次部署配置一种。"""

    BLOCK_PUZZLE = "blockPuzzle"
    CLICK_WORD = "clickWord"
    PICTURE_WORD = "pictureWord"


class CaptchaStore(Protocol):
    """验证码的键值存储（AJ CaptchaCacheService）。"""

    async def set(self, key: str, value: str, ttl_seconds: int) -> None: ...

    async def take(self, key: str) -> str | None:
        """原子地读取并删除，同一个键并发调用时只有一个拿到值。"""
        ...

    async def delete(self, key: str) -> bool:
        """删除，返回删除前是否存在。"""
        ...


@dataclass(frozen=True, slots=True)
class RepError:
    """AJ RepCodeEnum 的失败响应。"""

    code: str
    msg: str


def rep_blank(field: str) -> RepError:
    return RepError("0011", field + "不能为空")


REP_INVALID = RepError("6110", CAPTCHA_INVALID)
REP_COORDINATE = RepError("6111", "验证失败")
REP_FAILED = RepError("6112", "获取验证码失败,请联系管理员")


@dataclass(frozen=True, slots=True)
class Generated:
    """get 的结果（repData 中有值的字段）。"""

    original_image_base64: str
    token: str
    secret_key: str
    jigsaw_image_base64: str | None = None
    word_list: tuple[str, ...] | None = None


class CaptchaError(RuntimeError):
    """Java 侧会落入 500 的情况（例如解密结果为空后 NPE、缓存格式不正确）。"""


def new_token() -> str:
    return uuid.uuid4().hex


def is_generated_token(token: str) -> bool:
    return _TOKEN_RE.fullmatch(token) is not None


class CaptchaEngine:
    """一次部署一种类型的验证码引擎。"""

    def __init__(self, captcha_type: CaptchaType, water_mark: str, store: CaptchaStore) -> None:
        self.type = captcha_type
        self.water_mark = water_mark
        self._store = store
        self._images = draw.load_images()
        self._cjk = draw.FontCache(draw.font_bytes("NotoSansSC-Bold-captcha.ttf"))
        self._latin = draw.FontCache(draw.font_bytes("NotoSans-Bold-captcha.ttf"))
        # FreeType 字体对象不保证线程安全，出图串行执行
        self._draw_lock = threading.Lock()

    async def get(self) -> Generated | RepError:
        """生成挑战并写入一级键。"""
        generated, value = await asyncio.to_thread(self._generate)
        if isinstance(generated, RepError):
            return generated
        await self._store.set(KEY_PREFIX + generated.token, value, EXPIRES_SECONDS)
        return generated

    def _generate(self) -> tuple[Generated | RepError, str]:
        with self._draw_lock:
            if self.type is CaptchaType.BLOCK_PUZZLE:
                return self._block_puzzle()
            if self.type is CaptchaType.CLICK_WORD:
                return self._click_word()
            return self._picture_word()

    def _block_puzzle(self) -> tuple[Generated | RepError, str]:
        """滑块拼图：x ∈ [200, W-w)，y 固定 5（模板与底图同高）。干扰项 interference-options 基线为 0，不绘制。"""
        original = draw.pick(self._images.originals)
        draw.draw_water_mark(original, self._cjk.size(HAN_ZI_SIZE_HALF), self.water_mark, HAN_ZI_SIZE_HALF)
        template = self._images.blocks[random_int(len(self._images.blocks))]
        width, height = original.size
        block_width, block_height = template.size
        x = 5
        if width - block_width > 0:
            span = width - block_width - 200
            if span <= 0:
                return REP_FAILED, ""
            x = random_int(span) + 200
        y = 5
        if height - block_height > 0:
            y = random_int(height - block_height) + 5
        jigsaw = draw.cut_by_template(original, template, x)
        secret_key = generate_key()
        generated = Generated(
            original_image_base64=draw.jpg_base64(original),
            token=new_token(),
            secret_key=secret_key,
            jigsaw_image_base64=draw.png_base64(jigsaw),
        )
        return generated, Point(secret_key, x, y).to_json()

    def _click_word(self) -> tuple[Generated | RepError, str]:
        """文字点选：4 个字按列分布，随机去掉前 3 个中的一个，其余 3 个按从左到右的顺序作为答案。"""
        canvas = draw.pick(self._images.pic_clicks)
        width, height = canvas.size
        skip = random_range(1, WORD_COUNT) - 1
        picked: list[str] = []
        while len(picked) < WORD_COUNT:
            ch = HAN_ZI[random_int(len(HAN_ZI))]
            if ch not in picked:
                picked.append(ch)
        secret_key = generate_key()
        average = width // (WORD_COUNT + 1)
        words: list[str] = []
        points: list[str] = []
        font = self._cjk.size(HAN_ZI_SIZE)
        for index, word in enumerate(picked):
            if index == 0:
                x = random_range(HAN_ZI_SIZE_HALF + 1, average - HAN_ZI_SIZE_HALF)
            else:
                x = random_range(average * index + HAN_ZI_SIZE_HALF, average * index + average - HAN_ZI_SIZE_HALF)
            y = random_range(HAN_ZI_SIZE, height - HAN_ZI_SIZE)
            rgb = (random_range(1, 255), random_range(1, 255), random_range(1, 255))
            draw.draw_text(canvas, font, word, x, y, random_range(-45, 45), rgb)
            if index != skip:
                words.append(word)
                points.append(Point(secret_key, x, y).to_json())
        draw.draw_water_mark(canvas, self._cjk.size(HAN_ZI_SIZE_HALF), self.water_mark, HAN_ZI_SIZE_HALF)
        generated = Generated(
            original_image_base64=draw.png_base64(canvas),
            token=new_token(),
            secret_key=secret_key,
            word_list=tuple(words),
        )
        return generated, "[" + ",".join(points) + "]"

    def _picture_word(self) -> tuple[Generated | RepError, str]:
        """图片文字：4 位大写字母数字，120×40，干扰线与噪点（yudao PictureWordCaptchaServiceImpl）。"""
        text = "".join(PICTURE_CHARS[random_int(len(PICTURE_CHARS))] for _ in range(4))
        width, height = 120, 40

        def random_color(low: int, high: int) -> tuple[int, int, int]:
            return random_range(low, high), random_range(low, high), random_range(low, high)

        canvas = Image.new("RGB", (width, height), random_color(200, 250))
        for _ in range(10):
            draw.draw_line(
                canvas,
                random_int(width),
                random_int(height),
                random_int(width),
                random_int(height),
                random_color(100, 200),
            )
        font = self._latin.size(24)
        for index, ch in enumerate(text):
            draw.draw_text(
                canvas, font, ch, 20 + 20 * index, 24 + random_int(8), random_range(-45, 45), random_color(20, 130)
            )
        for _ in range(100):
            draw.set_rgb(canvas, random_int(width), random_int(height), random_color(0, 255))
        secret_key = generate_key()
        generated = Generated(original_image_base64=draw.png_base64(canvas), token=new_token(), secret_key=secret_key)
        return generated, text + "," + secret_key

    async def check(self, token: str, point_json: str | None) -> RepError | None:
        """一次校验：原子取出一级挑战并判定，通过后写入二级票据。返回 None 表示通过。"""
        if not is_generated_token(token):
            return REP_INVALID
        stored = await self._store.take(KEY_PREFIX + token)
        if stored is None:
            return REP_INVALID
        if self.type is CaptchaType.PICTURE_WORD:
            code, _, secret_key = stored.partition(",")
            if point_json is None or code.lower() != point_json.lower():
                return REP_COORDINATE
            plain = point_json
        else:
            expected = [parse_point(stored)] if self.type is CaptchaType.BLOCK_PUZZLE else parse_points(stored)
            first = expected[0] if expected else None
            if first is None:
                raise CaptchaError("验证码缓存格式不正确")
            secret_key = first.secret_key
            try:
                decrypted = decrypt(point_json or "", secret_key)
            except CaptchaCodecError as error:
                return RepError("0001", str(error))
            if decrypted is None:
                raise CaptchaError("验证码坐标为空")
            actual = [parse_point(decrypted)] if self.type is CaptchaType.BLOCK_PUZZLE else parse_points(decrypted)
            if len(actual) != len(expected):
                return REP_COORDINATE
            tolerance = SLIP_OFFSET if self.type is CaptchaType.BLOCK_PUZZLE else HAN_ZI_SIZE
            for want, got in zip(expected, actual, strict=True):
                if want is None:
                    raise CaptchaError("验证码缓存格式不正确")
                if got is None:
                    raise CaptchaError("验证码坐标格式不正确")
                if not self._matches(got, want, tolerance):
                    return REP_COORDINATE
            plain = decrypted
        try:
            value = encrypt(token + "---" + plain, secret_key)
        except CaptchaCodecError as error:
            return RepError("0001", str(error))
        await self._store.set(SECOND_KEY_PREFIX + value, token, SECOND_EXPIRES_SECONDS)
        return None

    def _matches(self, actual: Point, expected: Point, tolerance: int) -> bool:
        """坐标在图片范围内，且与挑战的差值不超过容差。"""
        if not (0 <= actual.x <= IMAGE_WIDTH and 0 <= actual.y <= IMAGE_HEIGHT):
            return False
        if self.type is CaptchaType.BLOCK_PUZZLE:
            return abs(actual.x - expected.x) <= tolerance and actual.y == expected.y
        return abs(actual.x - expected.x) <= tolerance and abs(actual.y - expected.y) <= tolerance

    async def verification(self, captcha_verification: str) -> str | None:
        """二次校验（AbstractCaptchaService#verification）：二级票据存在即删除并通过，返回 None；否则返回 repMsg。

        用删除结果判断，并发重放时只有一个请求能通过（Java 是 EXISTS + DEL 两步）。只有空串算未填写（AJ
        StringUtils#isEmpty）；纯空白照常查找，按已失效处理。
        """
        if not captcha_verification:
            return "captchaVerification不能为空"
        if not await self._store.delete(SECOND_KEY_PREFIX + captcha_verification):
            return CAPTCHA_INVALID
        return None
