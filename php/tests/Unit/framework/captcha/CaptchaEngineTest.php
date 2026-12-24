<?php

declare(strict_types=1);

namespace tests\Unit\framework\captcha;

use app\framework\captcha\CaptchaCodec;
use app\framework\captcha\CaptchaEngine;
use app\framework\captcha\CaptchaFailure;
use app\framework\captcha\CaptchaStore;
use app\framework\redis\RedisConnection;
use PHPUnit\Framework\TestCase;

/**
 * 三种模式的出图与判定（内存 Redis，只验证引擎逻辑；真实 Redis 的过期与原子消费由 E2E 覆盖）。
 */
final class CaptchaEngineTest extends TestCase
{
    private MemoryRedis $redis;

    protected function setUp(): void
    {
        $this->redis = new MemoryRedis();
    }

    private function engine(string $type): CaptchaEngine
    {
        return new CaptchaEngine($type, '芋道源码', new CaptchaStore(RedisConnection::of($this->redis)));
    }

    public function testBlockPuzzleImagesAndTolerance(): void
    {
        $engine = $this->engine(CaptchaEngine::BLOCK_PUZZLE);
        $got = $engine->get();

        self::assertTrue(CaptchaCodec::isGeneratedToken($got['token']));
        self::assertNull($got['wordList']);
        self::assertNotNull($got['jigsawImageBase64']);
        $original = getimagesizefromstring((string) base64_decode($got['originalImageBase64'], true));
        self::assertNotFalse($original);
        self::assertSame([310, 155, IMAGETYPE_JPEG], [$original[0], $original[1], $original[2]]);
        $jigsaw = getimagesizefromstring((string) base64_decode($got['jigsawImageBase64'], true));
        self::assertNotFalse($jigsaw);
        self::assertSame(IMAGETYPE_PNG, $jigsaw[2]);
        self::assertSame(155, $jigsaw[1]);

        [$stored, $ttl] = $this->redis->data[CaptchaStore::PREFIX . $got['token']];
        self::assertSame(CaptchaStore::CHALLENGE_TTL, $ttl);
        $point = CaptchaCodec::parsePoint($stored);
        self::assertNotNull($point);
        self::assertSame($got['secretKey'], $point['secretKey']);
        self::assertGreaterThanOrEqual(200, $point['x']);
        self::assertSame(5, $point['y']);

        // x 偏差 5 以内通过，写入二级票据
        $plain = sprintf('{"x":%d,"y":5}', $point['x'] + 5);
        $engine->check($got['token'], CaptchaCodec::encrypt($plain, $got['secretKey']));
        $verification = CaptchaCodec::encrypt($got['token'] . '---' . $plain, $got['secretKey']);
        self::assertSame([$got['token'], CaptchaStore::TICKET_TTL], $this->redis->data[CaptchaStore::SECOND_PREFIX . $verification]);
        self::assertArrayNotHasKey(CaptchaStore::PREFIX . $got['token'], $this->redis->data);

        // 二级票据只能用一次
        self::assertNull($engine->verification($verification));
        self::assertSame(CaptchaEngine::CAPTCHA_INVALID, $engine->verification($verification));
        self::assertSame('captchaVerification不能为空', $engine->verification(''));

        // 一级挑战已消费，重复提交失效
        $this->assertFailure('6110', fn() => $engine->check($got['token'], CaptchaCodec::encrypt($plain, $got['secretKey'])));
    }

    public function testBlockPuzzleRejectsOffsetAndY(): void
    {
        $engine = $this->engine(CaptchaEngine::BLOCK_PUZZLE);
        foreach ([[6, 5], [0, 6]] as [$dx, $y]) {
            $got = $engine->get();
            $point = CaptchaCodec::parsePoint($this->redis->data[CaptchaStore::PREFIX . $got['token']][0]);
            self::assertNotNull($point);
            $cipher = CaptchaCodec::encrypt(sprintf('{"x":%d,"y":%d}', $point['x'] + $dx, $y), $got['secretKey']);
            $this->assertFailure('6111', fn() => $engine->check($got['token'], $cipher));
            // 失败也消费了挑战
            $this->assertFailure('6110', fn() => $engine->check($got['token'], $cipher));
        }
    }

    public function testUnknownTokenAndBadCipher(): void
    {
        $engine = $this->engine(CaptchaEngine::BLOCK_PUZZLE);
        $this->assertFailure('6110', fn() => $engine->check('null', 'x'));
        $this->assertFailure('6110', fn() => $engine->check(CaptchaCodec::newToken(), 'x'));
        $got = $engine->get();
        $this->assertFailure('0001', fn() => $engine->check($got['token'], '%%%'));
    }

    public function testClickWord(): void
    {
        $engine = $this->engine(CaptchaEngine::CLICK_WORD);
        $got = $engine->get();

        self::assertNull($got['jigsawImageBase64']);
        self::assertIsArray($got['wordList']);
        self::assertCount(3, $got['wordList']);
        $image = getimagesizefromstring((string) base64_decode($got['originalImageBase64'], true));
        self::assertNotFalse($image);
        self::assertSame([310, 155, IMAGETYPE_PNG], [$image[0], $image[1], $image[2]]);

        $points = CaptchaCodec::parsePoints($this->redis->data[CaptchaStore::PREFIX . $got['token']][0]);
        self::assertCount(3, $points);
        $answer = '[' . implode(',', array_map(static function (?array $p): string {
            self::assertNotNull($p);

            // 偏差 25 以内通过
            return sprintf('{"x":%d,"y":%d}', $p['x'] - 25, $p['y'] - 25);
        }, $points)) . ']';
        $engine->check($got['token'], CaptchaCodec::encrypt($answer, $got['secretKey']));
    }

    /** ClickWordCaptchaServiceImpl#check 按答案的点数遍历：多出的点忽略；少点时前面都对才按系统异常，先遇到不对的点是 6111。 */
    public function testClickWordPointCount(): void
    {
        $engine = $this->engine(CaptchaEngine::CLICK_WORD);
        $key = CaptchaCodec::generateKey();
        $challenge = '[' . implode(',', [CaptchaCodec::pointJson($key, 20, 30), CaptchaCodec::pointJson($key, 80, 40), CaptchaCodec::pointJson($key, 150, 60)]) . ']';
        $right = '{"x":20,"y":30},{"x":80,"y":40},{"x":150,"y":60}';
        foreach ([
            '多出的点在后面' => ["[$right,{\"x\":1,\"y\":1}]", 'pass'],
            '多出很多点' => ['[' . $right . str_repeat(',{"x":1,"y":1}', 100) . ']', 'pass'],
            '多出的点在前面' => ["[{\"x\":1,\"y\":100},$right]", '6111'],
            '少一个点' => ['[{"x":20,"y":30},{"x":80,"y":40}]', 'error'],
            '少两个点' => ['[{"x":20,"y":30}]', 'error'],
            '空数组' => ['[]', 'error'],
            '少点但先遇到不对的点' => ['[{"x":120,"y":30},{"x":80,"y":40}]', '6111'],
        ] as $name => [$plain, $expected]) {
            $token = CaptchaCodec::newToken();
            $this->redis->data[CaptchaStore::PREFIX . $token] = [$challenge, CaptchaStore::CHALLENGE_TTL];
            $cipher = CaptchaCodec::encrypt($plain, $key);
            $result = 'pass';
            try {
                $engine->check($token, $cipher);
            } catch (CaptchaFailure $e) {
                $result = $e->repCode;
            } catch (\RuntimeException) {
                $result = 'error';
            }
            self::assertSame($expected, $result, $name);
            // 票据随提交内容变长，再长也要能用一次；没有通过的换不到票据
            $verification = CaptchaCodec::encrypt($token . '---' . $plain, $key);
            self::assertSame($expected === 'pass' ? null : CaptchaEngine::CAPTCHA_INVALID, $engine->verification($verification), $name . '：只有通过才签发票据');
            self::assertSame(CaptchaEngine::CAPTCHA_INVALID, $engine->verification($verification), $name . '：票据只能用一次');
            // 不论结果，挑战都已消费
            $this->assertFailure('6110', fn() => $engine->check($token, CaptchaCodec::encrypt("[$right]", $key)));
        }
    }

    /** AJ 只比较与答案的差值：答案靠近边缘时，图片外、偏差 25 以内的点也通过。 */
    public function testClickWordAcceptsPointsOutsideTheImageWithinTolerance(): void
    {
        $engine = $this->engine(CaptchaEngine::CLICK_WORD);
        $key = CaptchaCodec::generateKey();
        $challenge = '[' . CaptchaCodec::pointJson($key, 13, 30) . ',' . CaptchaCodec::pointJson($key, 290, 130) . ']';
        foreach ([[-12, 315, true], [-13, 315, false], [-12, 316, false]] as [$left, $right, $passes]) {
            $token = CaptchaCodec::newToken();
            $this->redis->data[CaptchaStore::PREFIX . $token] = [$challenge, CaptchaStore::CHALLENGE_TTL];
            $plain = sprintf('[{"x":%d,"y":30},{"x":%d,"y":130}]', $left, $right);
            $cipher = CaptchaCodec::encrypt($plain, $key);
            if ($passes) {
                $engine->check($token, $cipher);
                self::assertArrayHasKey(CaptchaStore::SECOND_PREFIX . CaptchaCodec::encrypt($token . '---' . $plain, $key), $this->redis->data);
            } else {
                $this->assertFailure('6111', fn() => $engine->check($token, $cipher));
            }
        }
    }

    public function testPictureWord(): void
    {
        $engine = $this->engine(CaptchaEngine::PICTURE_WORD);
        $got = $engine->get();

        $image = getimagesizefromstring((string) base64_decode($got['originalImageBase64'], true));
        self::assertNotFalse($image);
        self::assertSame([120, 40, IMAGETYPE_PNG], [$image[0], $image[1], $image[2]]);
        [$code, $key] = explode(',', $this->redis->data[CaptchaStore::PREFIX . $got['token']][0]);
        self::assertMatchesRegularExpression('/^[A-HJ-NP-Z2-9]{4}\z/', $code);
        self::assertSame($got['secretKey'], $key);

        $engine->check($got['token'], strtolower($code));
        $verification = CaptchaCodec::encrypt($got['token'] . '---' . strtolower($code), $got['secretKey']);
        self::assertArrayHasKey(CaptchaStore::SECOND_PREFIX . $verification, $this->redis->data);

        $got = $engine->get();
        $this->assertFailure('6111', fn() => $engine->check($got['token'], 'zzzz'));
        $got = $engine->get();
        $this->assertFailure('6111', fn() => $engine->check($got['token'], null));
    }

    private function assertFailure(string $repCode, \Closure $action): void
    {
        try {
            $action();
            self::fail('应当失败：' . $repCode);
        } catch (CaptchaFailure $e) {
            self::assertSame($repCode, $e->repCode);
        }
    }
}
