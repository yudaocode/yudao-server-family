<?php

declare(strict_types=1);

namespace app\framework\captcha;

/**
 * 图片验证码引擎，按 AJ-Captcha 2.0.0 的 BlockPuzzleCaptchaServiceImpl、ClickWordCaptchaServiceImpl 与 yudao 的
 * PictureWordCaptchaServiceImpl 自实现：挑战生成、距离或坐标判定、过期与原子消费、登录票据。
 *
 * 与 AJ 不同的防御性处理（响应格式不变）：一级挑战与二级票据都用 GETDEL 原子取出，并发请求只有一个能通过；
 * token 必须是本引擎生成的 32 位小写十六进制，一级与二级键不会互相顶替；坐标限制在 310×155 的图片内；
 * 文字点选的点数必须与挑战一致。未实现 AJ 的请求频率限制（Java 基线 req-frequency-limit-enable: false）。
 *
 * 来源与许可：汉字表 HAN_ZI、滑块抠图与干扰块的步骤、坐标容差与 AES 票据格式参照 AJ-Captcha 2.0.0
 * （com.anji-plus:captcha，Apache License 2.0，http://www.apache.org/licenses/LICENSE-2.0）的
 * BlockPuzzleCaptchaServiceImpl、ClickWordCaptchaServiceImpl 与 ImageUtils，用 PHP GD 重写，未复制 Java 源文件；
 * 文字选图参照 yudao-boot-mini 9be291b8（MIT）的 PictureWordCaptchaServiceImpl。图片与字体的许可见 assets/。
 */
final class CaptchaEngine
{
    public const string BLOCK_PUZZLE = 'blockPuzzle';
    public const string CLICK_WORD = 'clickWord';
    public const string PICTURE_WORD = 'pictureWord';

    public const string CAPTCHA_INVALID = '验证码已失效，请重新获取';

    /** slip-offset 默认 5。 */
    private const int SLIP_OFFSET = 5;
    /** font-size 默认 25，水印字号为其一半。 */
    private const int HAN_ZI_SIZE = 25;
    private const int HAN_ZI_SIZE_HALF = 12;
    private const int IMAGE_WIDTH = 310;
    private const int IMAGE_HEIGHT = 155;
    private const int WORD_COUNT = 4;
    private const string PICTURE_CHARS = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789';

    /** AJ ClickWordCaptchaServiceImpl.HAN_ZI。 */
    private const string HAN_ZI = '的一了是我不在人们有来他这上着个地到大里说就去子得也和那要下看天时过出小么起你都把好还多没为又可家学只以主会样年想生同老中十从自面前头道它后然走很像见两用她国动进成回什边作对开而己些现山民候经发工向事命给长水几义三声于高手知理眼志点心战二问但身方实吃做叫当住听革打呢真全才四已所敌之最光产情路分总条白话东席次亲如被花口放儿常气五第使写军吧文运再果怎定许快明行因别飞外树物活部门无往船望新带队先力完却站代员机更九您每风级跟笑啊孩万少直意夜比阶连车重便斗马哪化太指变社似士者干石满日决百原拿群究各六本思解立河村八难早论吗根共让相研今其书坐接应关信觉步反处记将千找争领或师结块跑谁草越字加脚紧爱等习阵怕月青半火法题建赶位唱海七女任件感准张团屋离色脸片科倒睛利世刚且由送切星导晚表够整认响雪流未场该并底深刻平伟忙提确近亮轻讲农古黑告界拉名呀土清阳照办史改历转画造嘴此治北必服雨穿内识验传业菜爬睡兴形量咱观苦体众通冲合破友度术饭公旁房极南枪读沙岁线野坚空收算至政城劳落钱特围弟胜教热展包歌类渐强数乡呼性音答哥际旧神座章帮啦受系令跳非何牛取入岸敢掉忽种装顶急林停息句区衣般报叶压慢叔背细';

    public function __construct(
        private readonly string $type,
        private readonly string $waterMark,
        private readonly CaptchaStore $store,
    ) {}

    public function type(): string
    {
        return $this->type;
    }

    /**
     * 生成挑战并写入一级键，返回 repData 中有值的字段。
     *
     * @return array{originalImageBase64: string, jigsawImageBase64: ?string, wordList: ?list<string>, token: string, secretKey: string}
     */
    public function get(): array
    {
        [$generated, $value] = match ($this->type) {
            self::BLOCK_PUZZLE => $this->blockPuzzle(),
            self::CLICK_WORD => $this->clickWord(),
            self::PICTURE_WORD => $this->pictureWord(),
            default => throw new \LogicException('未知的验证码类型'),
        };
        $this->store->saveChallenge($generated['token'], $value);

        return $generated;
    }

    /**
     * 一次校验：原子取出一级挑战并判定，通过后写入二级票据。失败抛 CaptchaFailure；Java 侧会落入 500 的情况
     * （解密结果为空后 NPE、缓存格式不对）抛其它异常。
     */
    public function check(string $token, ?string $pointJson): void
    {
        if (!CaptchaCodec::isGeneratedToken($token)) {
            throw CaptchaFailure::invalid();
        }
        $stored = $this->store->takeChallenge($token);
        if ($stored === null) {
            throw CaptchaFailure::invalid();
        }
        if ($this->type === self::PICTURE_WORD) {
            [$code, $secretKey] = array_pad(explode(',', $stored, 2), 2, '');
            if ($pointJson === null || strcasecmp($code, $pointJson) !== 0) {
                throw CaptchaFailure::coordinate();
            }
            $plain = $pointJson;
        } else {
            $expected = $this->type === self::BLOCK_PUZZLE ? [CaptchaCodec::parsePoint($stored)] : CaptchaCodec::parsePoints($stored);
            if ($expected === [] || $expected[0] === null) {
                throw new \RuntimeException('验证码缓存格式不正确');
            }
            $secretKey = $expected[0]['secretKey'];
            $decrypted = CaptchaCodec::decrypt($pointJson ?? '', $secretKey);
            if ($decrypted === null) {
                throw new \RuntimeException('验证码坐标为空');
            }
            $actual = $this->type === self::BLOCK_PUZZLE ? [CaptchaCodec::parsePoint($decrypted)] : CaptchaCodec::parsePoints($decrypted);
            if (count($actual) !== count($expected)) {
                throw CaptchaFailure::coordinate();
            }
            $tolerance = $this->type === self::BLOCK_PUZZLE ? self::SLIP_OFFSET : self::HAN_ZI_SIZE;
            foreach ($expected as $index => $point) {
                if ($point === null) {
                    throw new \RuntimeException('验证码缓存格式不正确');
                }
                if ($actual[$index] === null) {
                    throw new \RuntimeException('验证码坐标格式不正确');
                }
                if (!$this->pointMatches($actual[$index], $point, $tolerance)) {
                    throw CaptchaFailure::coordinate();
                }
            }
            $plain = $decrypted;
        }
        $this->store->saveTicket(CaptchaCodec::encrypt($token . '---' . $plain, $secretKey), $token);
    }

    /**
     * 二次校验（AbstractCaptchaService#verification）：二级票据存在即原子取出并通过；不通过时返回 repMsg。
     */
    public function verification(string $captchaVerification): ?string
    {
        if ($captchaVerification === '') {
            return 'captchaVerification不能为空';
        }

        return $this->store->takeTicket($captchaVerification) === null ? self::CAPTCHA_INVALID : null;
    }

    /**
     * @param array{secretKey: string, x: int, y: int} $actual
     * @param array{secretKey: string, x: int, y: int} $expected
     */
    private function pointMatches(array $actual, array $expected, int $tolerance): bool
    {
        if ($actual['x'] < 0 || $actual['x'] > self::IMAGE_WIDTH || $actual['y'] < 0 || $actual['y'] > self::IMAGE_HEIGHT) {
            return false;
        }
        if ($this->type === self::BLOCK_PUZZLE) {
            return abs($actual['x'] - $expected['x']) <= $tolerance && $actual['y'] === $expected['y'];
        }

        return abs($actual['x'] - $expected['x']) <= $tolerance && abs($actual['y'] - $expected['y']) <= $tolerance;
    }

    /**
     * 滑块拼图：x ∈ [200, W-w)，y 固定 5（模板与底图同高）。干扰项 interference-options 基线为 0，不绘制。
     *
     * @return array{0: array{originalImageBase64: string, jigsawImageBase64: ?string, wordList: ?list<string>, token: string, secretKey: string}, 1: string}
     */
    private function blockPuzzle(): array
    {
        $original = CaptchaImages::pick('jigsaw/original');
        CaptchaImages::drawWaterMark($original, self::cjkFont(), $this->waterMark, self::HAN_ZI_SIZE_HALF);
        $template = CaptchaImages::pick('jigsaw/slidingBlock');
        $width = imagesx($original);
        $height = imagesy($original);
        $blockWidth = imagesx($template);
        $blockHeight = imagesy($template);
        $x = 5;
        if ($width - $blockWidth > 0) {
            $span = $width - $blockWidth - 200;
            if ($span <= 0) {
                throw CaptchaFailure::generateFailed();
            }
            $x = random_int(0, $span - 1) + 200;
        }
        $y = $height - $blockHeight > 0 ? random_int(0, $height - $blockHeight - 1) + 5 : 5;
        $jigsaw = CaptchaImages::canvas($blockWidth, $blockHeight);
        self::cutByTemplate($original, $template, $jigsaw, $x);
        $secretKey = CaptchaCodec::generateKey();

        return [[
            'originalImageBase64' => CaptchaImages::jpgBase64($original),
            'jigsawImageBase64' => CaptchaImages::pngBase64($jigsaw),
            'wordList' => null,
            'token' => CaptchaCodec::newToken(),
            'secretKey' => $secretKey,
        ], CaptchaCodec::pointJson($secretKey, $x, $y)];
    }

    /**
     * AJ cutByTemplate：模板不透明处抠出滑块并在底图留下凹槽，半透明边缘与白色混合。
     */
    private static function cutByTemplate(\GdImage $original, \GdImage $template, \GdImage $jigsaw, int $x): void
    {
        $ow = imagesx($original);
        $oh = imagesy($original);
        for ($i = 0; $i < imagesx($template); ++$i) {
            for ($j = 0; $j < imagesy($template); ++$j) {
                $ox = $x + $i;
                if ($ox < 0 || $ox >= $ow || $j >= $oh) {
                    continue;
                }
                $alpha = CaptchaImages::rgba($template, $i, $j)[3];
                [$r, $g, $b] = CaptchaImages::rgba($original, $ox, $j);
                if ($alpha > 200) {
                    imagesetpixel($jigsaw, $i, $j, CaptchaImages::color($jigsaw, $r, $g, $b, $alpha));
                    [$gr, $gg, $gb] = self::grooveColor($original, $ox, $j);
                    imagesetpixel($original, $ox, $j, CaptchaImages::color($original, $gr, $gg, $gb));
                } elseif ($alpha > 0) {
                    $ratio = $alpha / 255;
                    $blend = static fn(int $c): int => (int) ($c * (1 - $ratio) + 255 * $ratio);
                    imagesetpixel($original, $ox, $j, CaptchaImages::color($original, $blend($r), $blend($g), $blend($b)));
                    imagesetpixel($jigsaw, $i, $j, CaptchaImages::color($jigsaw, 255, 255, 255, $alpha));
                }
            }
        }
    }

    /**
     * 凹槽色：3×3 邻域按列读取，跳过每列中间一行，6 个像素求和后除以 8。
     *
     * @return array{0: int, 1: int, 2: int}
     */
    private static function grooveColor(\GdImage $source, int $x, int $y): array
    {
        $width = imagesx($source);
        $height = imagesy($source);
        $r = $g = $b = 0;
        for ($tx = $x - 1; $tx <= $x + 1; ++$tx) {
            for ($row = 0, $ty = $y - 1; $ty <= $y + 1; ++$row, ++$ty) {
                if ($row === 1) {
                    continue;
                }
                $px = $tx < 0 ? -$tx : ($tx >= $width ? $x : $tx);
                $py = $ty < 0 ? -$ty : ($ty >= $height ? $y : $ty);
                [$pr, $pg, $pb] = CaptchaImages::rgba($source, $px, $py);
                $r += $pr;
                $g += $pg;
                $b += $pb;
            }
        }

        return [intdiv($r, 8), intdiv($g, 8), intdiv($b, 8)];
    }

    /**
     * 文字点选：4 个字按列分布，随机去掉前 3 个中的一个，其余 3 个按从左到右的顺序作为答案。
     *
     * @return array{0: array{originalImageBase64: string, jigsawImageBase64: ?string, wordList: ?list<string>, token: string, secretKey: string}, 1: string}
     */
    private function clickWord(): array
    {
        $canvas = CaptchaImages::pick('pic-click');
        $width = imagesx($canvas);
        $height = imagesy($canvas);
        $skip = self::randomRange(1, self::WORD_COUNT) - 1;
        $chars = mb_str_split(self::HAN_ZI);
        $picked = [];
        while (count($picked) < self::WORD_COUNT) {
            $char = $chars[random_int(0, count($chars) - 1)];
            if (!in_array($char, $picked, true)) {
                $picked[] = $char;
            }
        }
        $secretKey = CaptchaCodec::generateKey();
        $average = intdiv($width, self::WORD_COUNT + 1);
        $words = [];
        $points = [];
        foreach ($picked as $i => $word) {
            $x = $i === 0
                ? self::randomRange(self::HAN_ZI_SIZE_HALF + 1, $average - self::HAN_ZI_SIZE_HALF)
                : self::randomRange($average * $i + self::HAN_ZI_SIZE_HALF, $average * $i + $average - self::HAN_ZI_SIZE_HALF);
            $y = self::randomRange(self::HAN_ZI_SIZE, $height - self::HAN_ZI_SIZE);
            $rgb = [self::randomRange(1, 255), self::randomRange(1, 255), self::randomRange(1, 255)];
            CaptchaImages::drawText($canvas, self::cjkFont(), self::HAN_ZI_SIZE, $word, $x, $y, self::randomRange(-45, 45), $rgb);
            if ($i !== $skip) {
                $words[] = $word;
                $points[] = CaptchaCodec::pointJson($secretKey, $x, $y);
            }
        }
        CaptchaImages::drawWaterMark($canvas, self::cjkFont(), $this->waterMark, self::HAN_ZI_SIZE_HALF);

        return [[
            'originalImageBase64' => CaptchaImages::pngBase64($canvas),
            'jigsawImageBase64' => null,
            'wordList' => $words,
            'token' => CaptchaCodec::newToken(),
            'secretKey' => $secretKey,
        ], '[' . implode(',', $points) . ']'];
    }

    /**
     * 图片文字：4 位大写字母数字，120×40，干扰线与噪点（yudao PictureWordCaptchaServiceImpl）。
     *
     * @return array{0: array{originalImageBase64: string, jigsawImageBase64: ?string, wordList: ?list<string>, token: string, secretKey: string}, 1: string}
     */
    private function pictureWord(): array
    {
        $text = '';
        for ($i = 0; $i < 4; ++$i) {
            $text .= self::PICTURE_CHARS[random_int(0, strlen(self::PICTURE_CHARS) - 1)];
        }
        $width = 120;
        $height = 40;
        $randomColor = static fn(int $min, int $max): array => [self::randomRange($min, $max), self::randomRange($min, $max), self::randomRange($min, $max)];
        $canvas = CaptchaImages::canvas($width, $height);
        [$r, $g, $b] = $randomColor(200, 250);
        imagefilledrectangle($canvas, 0, 0, $width - 1, $height - 1, CaptchaImages::color($canvas, $r, $g, $b));
        for ($i = 0; $i < 10; ++$i) {
            [$r, $g, $b] = $randomColor(100, 200);
            imageline($canvas, random_int(0, $width - 1), random_int(0, $height - 1), random_int(0, $width - 1), random_int(0, $height - 1), CaptchaImages::color($canvas, $r, $g, $b));
        }
        foreach (str_split($text) as $i => $char) {
            CaptchaImages::drawText($canvas, self::latinFont(), 24, $char, 20 + 20 * $i, 24 + random_int(0, 7), self::randomRange(-45, 45), $randomColor(20, 130));
        }
        for ($i = 0; $i < 100; ++$i) {
            [$r, $g, $b] = $randomColor(0, 255);
            imagesetpixel($canvas, random_int(0, $width - 1), random_int(0, $height - 1), CaptchaImages::color($canvas, $r, $g, $b));
        }
        $secretKey = CaptchaCodec::generateKey();

        return [[
            'originalImageBase64' => CaptchaImages::pngBase64($canvas),
            'jigsawImageBase64' => null,
            'wordList' => null,
            'token' => CaptchaCodec::newToken(),
            'secretKey' => $secretKey,
        ], $text . ',' . $secretKey];
    }

    /**
     * [min, max) 的随机整数；max <= min 时返回 min。
     */
    private static function randomRange(int $min, int $max): int
    {
        return $max <= $min ? $min : random_int($min, $max - 1);
    }

    private static function cjkFont(): string
    {
        return CaptchaImages::assetPath('fonts/NotoSansSC-Bold-captcha.ttf');
    }

    private static function latinFont(): string
    {
        return CaptchaImages::assetPath('fonts/NotoSans-Bold-captcha.ttf');
    }
}
