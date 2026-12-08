<?php

declare(strict_types=1);

namespace tests\Unit\framework\db;

use app\framework\db\Encryptor;
use PHPUnit\Framework\TestCase;

/**
 * 期望值来自 hutool 5.8.48（JDK 17.0.17）以默认密钥实跑（同 Go `TestEncryptorMatchesHutool`）。
 */
final class EncryptorTest extends TestCase
{
    public function testMatchesHutool(): void
    {
        $e = new Encryptor(Encryptor::DEFAULT_PASSWORD);
        $encrypted = [
            '' => 'AOY0PxDQpIocg5/NKCUmKA==',
            'secret' => '6SAQOExK582dHFVSfjvmMg==',
            '密码 p@ss' => 'vJR7JSXbnYzu31rJDjYZpA==',
            '0123456789abcdef' => 'hBn+JwlGHvIIL9yceb3KRADmND8Q0KSKHIOfzSglJig=',
            str_repeat('x', 40) => 'SM7Oc/Aogw1gYhUCYNoDPkjOznPwKIMNYGIVAmDaAz4MzuubJVil4CoHaFqsR1Q4',
        ];
        foreach ($encrypted as $plain => $want) {
            self::assertSame($want, $e->encryptBase64((string) $plain), (string) $plain);
            self::assertSame((string) $plain, $e->decryptStr($want), $want);
        }
        $decrypted = [
            '' => '',
            '6SAQOExK582dHFVSfjvmMg==' => 'secret',
            '6SAQOExK582dHFVSfjvmMg' => 'secret',
            " 6SAQOExK582dHFVSfjvmMg==\n" => 'secret',
            'e92010384c4ae7cd9d1c55527e3be632' => 'secret',
            'E92010384C4AE7CD9D1C55527E3BE632' => 'secret',
            // URL 安全字母表同样可解（hutool 解码表兼容两种字母表）
            'hBn-JwlGHvIIL9yceb3KRADmND8Q0KSKHIOfzSglJig=' => '0123456789abcdef',
        ];
        foreach ($decrypted as $input => $want) {
            self::assertSame($want, $e->decryptStr((string) $input), (string) $input);
        }
        foreach (['6SAQOExK582dHFVSfjvmMg=={', 'zz6SAQOExK582dHFVSfjvmMg==', '92010384c4ae7cd9d1c55527e3be632', 'abc', 'AAAA', '6SAQOExK582dHFVSfjvm'] as $input) {
            try {
                $got = $e->decryptStr($input);
                self::fail($input . ' 期望失败，得到 ' . $got);
            } catch (\UnexpectedValueException) {
                self::addToAssertionCount(1);
            }
        }
    }

    public function testKeyLength(): void
    {
        $this->expectException(\InvalidArgumentException::class);
        new Encryptor('short');
    }
}
