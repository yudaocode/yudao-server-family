<?php

declare(strict_types=1);

namespace tests\Unit\framework\captcha;

use app\framework\captcha\CaptchaCodec;
use app\framework\captcha\CaptchaFailure;
use PHPUnit\Framework\TestCase;

final class CaptchaCodecTest extends TestCase
{
    public function testKeyAndToken(): void
    {
        self::assertMatchesRegularExpression('/^[a-zA-Z0-9]{16}\z/', CaptchaCodec::generateKey());
        $token = CaptchaCodec::newToken();
        self::assertTrue(CaptchaCodec::isGeneratedToken($token));
        self::assertFalse(CaptchaCodec::isGeneratedToken($token . "\n"));
        self::assertFalse(CaptchaCodec::isGeneratedToken('second-' . $token));
        self::assertFalse(CaptchaCodec::isGeneratedToken(strtoupper($token)));
    }

    public function testAesMatchesJava(): void
    {
        // Java AESUtil.aesEncrypt("{\"x\":1}", "1234567890abcdef")：AES/ECB/PKCS5Padding + Base64
        $cipher = CaptchaCodec::encrypt('{"x":1}', '1234567890abcdef');

        self::assertSame(base64_encode((string) openssl_encrypt('{"x":1}', 'aes-128-ecb', '1234567890abcdef', OPENSSL_RAW_DATA)), $cipher);
        self::assertSame('{"x":1}', CaptchaCodec::decrypt($cipher, '1234567890abcdef'));
        self::assertSame('plain', CaptchaCodec::encrypt('plain', ' '));
        self::assertNull(CaptchaCodec::decrypt('', '1234567890abcdef'));
    }

    public function testDecryptFailures(): void
    {
        foreach (['%%%', base64_encode('short'), base64_encode(str_repeat('a', 16))] as $bad) {
            try {
                CaptchaCodec::decrypt($bad, '1234567890abcdef');
                self::fail('应当失败：' . $bad);
            } catch (CaptchaFailure $e) {
                self::assertSame('0001', $e->repCode);
            }
        }
    }

    public function testParsePoint(): void
    {
        self::assertSame(['secretKey' => 'k', 'x' => 12, 'y' => 5], CaptchaCodec::parsePoint(CaptchaCodec::pointJson('k', 12, 5)));
        self::assertSame(['secretKey' => '', 'x' => 120, 'y' => -3], CaptchaCodec::parsePoint('{"x":120.9,"y":-3.2}'));
        self::assertSame(['secretKey' => '', 'x' => 7, 'y' => 0], CaptchaCodec::parsePoint('{"x":" 7d "}'));
        self::assertNull(CaptchaCodec::parsePoint('{"x":"abc","y":5}'));
        self::assertNull(CaptchaCodec::parsePoint('{"x"}'));
        self::assertSame(2147483647, CaptchaCodec::javaDoubleInt('1e20'));
        self::assertSame(0, CaptchaCodec::javaDoubleInt('NaN'));
    }

    public function testParsePoints(): void
    {
        $points = CaptchaCodec::parsePoints('[{"x":1,"y":2},{"x":3,"y":4},{"x":5,"y":6}]');

        self::assertSame([
            ['secretKey' => '', 'x' => 1, 'y' => 2],
            ['secretKey' => '', 'x' => 3, 'y' => 4],
            ['secretKey' => '', 'x' => 5, 'y' => 6],
        ], $points);
        // Java "".split("}") 得到 [""]，解析失败的元素为 null
        self::assertSame([null], CaptchaCodec::parsePoints('[]'));
    }

    public function testJavaSplit(): void
    {
        self::assertSame(['a', '', 'b'], CaptchaCodec::javaSplit('a,,b,,', ','));
        self::assertSame([''], CaptchaCodec::javaSplit('', ','));
        self::assertSame([], CaptchaCodec::javaSplit(',,', ','));
    }
}
