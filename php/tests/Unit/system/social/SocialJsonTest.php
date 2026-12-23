<?php

declare(strict_types=1);

namespace tests\Unit\system\social;

use app\system\social\provider\AuthToken;
use app\system\social\provider\JsonObject;
use app\system\social\provider\SocialJson;
use app\system\social\provider\SocialSanitize;
use app\system\social\SocialClientDO;
use PHPUnit\Framework\TestCase;

/**
 * 社交平台响应的 JSON 读写、fastjson 取值与脱敏（同 Go social/provider 的 sanitize_test、TestGetters）。
 */
final class SocialJsonTest extends TestCase
{
    public function testDecodeKeepsNumberTextAndEncodeSortsKeys(): void
    {
        $value = SocialJson::decode(' {"b":1.50,"a":"<x>&/","big":12345678901234567890,"e":1E+2,"neg":-0,"l":[true,false,null,{}],"o":{},"1":"num","":"empty"} ');
        self::assertInstanceOf(JsonObject::class, $value);
        self::assertSame('{"":"empty","1":"num","a":"<x>&/","b":1.50,"big":12345678901234567890,"e":1E+2,"l":[true,false,null,{}],"neg":-0,"o":{}}', SocialJson::encode($value));
        // U+2028 与控制字符转义，其它非 ASCII 原样（同 Go encoding/json）
        self::assertSame('"\u2028\n\u0001中"', SocialJson::encode("\u{2028}\n\u{1}中"));
        self::assertSame('[]', SocialJson::encode(SocialJson::decode('[ ]')));
        // 重复键取最后一个（同 Go）
        self::assertSame('{"a":2}', SocialJson::encode(SocialJson::decode('{"a":1,"a":2}')));
    }

    public function testDecodeRejectsInvalidJson(): void
    {
        $bad = ['', ' ', '{', '{"a":1,}', '[1,]', '{} x', '01', '1.', '.5', '+1', 'tru', 'nul', "\"\x01\"", '"\ud800"', "\"\xff\"", "'a'", '{a:1}',
            '"\x"', str_repeat('[', 600) . str_repeat(']', 600)];
        foreach ($bad as $text) {
            try {
                SocialJson::decode($text);
                self::fail('应不合法：' . $text);
            } catch (\UnexpectedValueException) {
                self::addToAssertionCount(1);
            }
        }
        self::assertIsArray(SocialJson::decode(str_repeat('[', 500) . str_repeat(']', 500)));
    }

    public function testGetters(): void
    {
        $object = SocialJson::decode('{"a":1,"b":"2","c":3.9,"d":null,"e":true,"f":"x","g":{"k":"<v>"},"h":99999999999,"i":" -07 ","j":"2147483648","k":-3.9,"l":1e30,"m":"　 5"}');
        self::assertInstanceOf(JsonObject::class, $object);
        self::assertSame(['1', null, null, 'true', '{"k":"<v>"}', '3.9'], [
            SocialJson::getString($object, 'a'), SocialJson::getString($object, 'd'), SocialJson::getString($object, 'missing'),
            SocialJson::getString($object, 'e'), SocialJson::getString($object, 'g'), SocialJson::getString($object, 'c'),
        ]);
        // fastjson getIntValue（同 Go getInt）：int64 截成 int32，小数取整数部分，文本按 int32 解析
        self::assertSame([2, 3, 0, 0, 1, 1215752191, -7, 0, -3, -1, 5], [
            SocialJson::getInt($object, 'b'), SocialJson::getInt($object, 'c'), SocialJson::getInt($object, 'missing'),
            SocialJson::getInt($object, 'f'), SocialJson::getInt($object, 'a'), SocialJson::getInt($object, 'h'),
            SocialJson::getInt($object, 'i'), SocialJson::getInt($object, 'j'), SocialJson::getInt($object, 'k'),
            SocialJson::getInt($object, 'l'), SocialJson::getInt($object, 'm'),
        ]);
    }

    public function testRawUserInfoRemovesCredentialsRecursively(): void
    {
        $value = SocialJson::decode('{"accessToken":"a","refresh_token":"r","openId":"o","expireIn":7200,'
            . '"nested":[{"session_key":"s","nick":"n"}],"code":"c","corpId":"x","User_Ticket":"t","Secret":"z","mac_key":"m","idToken":"i"}');
        self::assertSame('{"corpId":"x","expireIn":7200,"nested":[{"nick":"n"}],"openId":"o"}', SocialSanitize::rawUserInfoJson($value));
        self::assertInstanceOf(JsonObject::class, $value);
        self::assertTrue($value->has('accessToken'), 'rawUserInfoJson 不应修改入参');
        self::assertSame('null', SocialSanitize::rawUserInfoJson(null));
        // 大小写按 Unicode 转小写比较（同 Go strings.ToLower）：开尔文符号 K 当作 k
        self::assertSame('{}', SocialSanitize::rawUserInfoJson(SocialJson::decode("{\"to\u{212A}en\":\"t\"}")));
    }

    public function testOversizedJsonIsReplaced(): void
    {
        self::assertSame('{"truncated":true}', SocialSanitize::rawUserInfoJson(new JsonObject(['nick' => str_repeat('x', 2000)])));
        // 恰好 1024 个字符保留：{"k":"…"} 共 8 个固定字符
        self::assertStringNotContainsString('truncated', SocialSanitize::rawUserInfoJson(new JsonObject(['k' => str_repeat('中', 1024 - 8)])));
        self::assertSame('{"truncated":true}', SocialSanitize::rawUserInfoJson(new JsonObject(['k' => str_repeat('中', 1024 - 7)])));
        self::assertSame('ab', SocialSanitize::fitColumn('ab'));
        // 编码出错照常抛出，不当成超长
        try {
            SocialSanitize::rawUserInfoJson(new JsonObject(['k' => 1.5]));
            self::fail('应当抛出');
        } catch (\InvalidArgumentException) {
        }
    }

    public function testScrubJson(): void
    {
        self::assertSame('{"unionId":"u"}', SocialSanitize::scrubJson('{"accessToken":"a","unionId":"u"}'));
        self::assertSame('null', SocialSanitize::scrubJson('null'));
        foreach (['{"accessToken":"a",', '', '{} x'] as $bad) {
            self::assertNull(SocialSanitize::scrubJson($bad), $bad);
        }
    }

    public function testRawTokenJsonNullsCredentials(): void
    {
        $token = new AuthToken();
        [$token->accessToken, $token->refreshToken, $token->idToken, $token->accessCode, $token->code] = ['a', 'r', 'i', 'ac', 'c'];
        [$token->oauthToken, $token->oauthTokenSecret, $token->macKey, $token->openId, $token->scope, $token->expireIn] = ['o', 'os', 'mk', 'oid', 'sc', 5];
        $got = $token->rawTokenJson();
        foreach (['"a"', '"r"', '"i"', '"ac"', '"c"', '"o"', '"os"', '"mk"'] as $leak) {
            self::assertStringNotContainsString($leak, $got);
        }
        self::assertStringStartsWith('{"accessToken":null,"expireIn":5,"refreshToken":null,', $got);
        self::assertStringContainsString('"openId":"oid"', $got);
        self::assertStringContainsString('"scope":"sc"', $got);
        self::assertStringEndsWith('"oauthCallbackConfirmed":null,"username":null,"corpId":null}', $got);
        $long = new AuthToken();
        $long->openId = str_repeat('x', 2000);
        self::assertSame('{"truncated":true}', $long->rawTokenJson());
    }

    public function testClientFingerprint(): void
    {
        $client = new SocialClientDO(7, 'n', 20, 2, 'cid', 'sec', null, null, 0, null);
        // 长度前缀（8 字节大端）后拼接：id、clientId、secret、agentId、publicKey
        $want = hash('sha256', pack('J', 1) . '7' . pack('J', 3) . 'cid' . pack('J', 3) . 'sec' . pack('J', 0) . pack('J', 0));
        self::assertSame($want, $client->fingerprint());
        self::assertSame($want, (new SocialClientDO(7, '改名', 20, 2, 'cid', 'sec', '', null, 1, null))->fingerprint());
        self::assertNotSame($want, (new SocialClientDO(7, 'n', 20, 2, 'cid', 'sec2', null, null, 0, null))->fingerprint());
        self::assertNotSame($want, (new SocialClientDO(7, 'n', 20, 2, 'cids', 'ec', null, null, 0, null))->fingerprint());
    }
}
