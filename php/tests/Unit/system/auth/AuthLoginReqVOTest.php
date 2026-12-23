<?php

declare(strict_types=1);

namespace tests\Unit\system\auth;

use app\framework\common\exception\ServiceException;
use app\framework\web\Validation;
use app\system\auth\AuthLoginReqVO;
use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\TestCase;

/**
 * 登录请求的校验顺序与文案（Java AuthLoginReqVO 注解），同时覆盖 Validation 的各个约束。
 */
final class AuthLoginReqVOTest extends TestCase
{
    /**
     * @return iterable<string, array{string, ?string}>
     */
    public static function cases(): iterable
    {
        yield '合法' => ['{"username":"admin","password":"admin123"}', null];
        yield '缺账号' => ['{"password":"admin123"}', '请求参数不正确:登录账号不能为空'];
        yield '空账号' => ['{"username":"","password":"admin123"}', '请求参数不正确:登录账号不能为空'];
        yield '账号过短' => ['{"username":"ab","password":"admin123"}', '请求参数不正确:账号长度为 4-30 位'];
        yield '账号格式' => ['{"username":"ad_min","password":"admin123"}', '请求参数不正确:账号格式为数字以及字母'];
        yield '账号结尾换行' => ['{"username":"admin\n","password":"admin123"}', '请求参数不正确:账号格式为数字以及字母'];
        yield '账号为数字' => ['{"username":12345,"password":"admin123"}', null];
        yield '缺密码' => ['{"username":"admin"}', '请求参数不正确:密码不能为空'];
        yield '密码过长' => ['{"username":"admin","password":"12345678901234567"}', '请求参数不正确:密码长度为 4-16 位'];
        yield '社交类型越界' => ['{"username":"admin","password":"admin123","socialType":11}', '请求参数不正确:必须在指定范围 [10, 20, 30, 31, 32, 34, 40, 50, 60]'];
        yield '缺授权码' => ['{"username":"admin","password":"admin123","socialType":10,"socialState":"s"}', '请求参数不正确:授权码不能为空'];
        yield '缺 state' => ['{"username":"admin","password":"admin123","socialType":10,"socialCode":"c"}', '请求参数不正确:授权 state 不能为空'];
        // 授权码与 state 限 256 个字符（按字符数，Java 不限制，同 Go）；空值检查在长度之前
        yield '授权码 256 字' => ['{"username":"admin","password":"admin123","socialType":10,"socialCode":"' . str_repeat('码', 256) . '","socialState":"s"}', null];
        yield '授权码过长' => ['{"username":"admin","password":"admin123","socialType":10,"socialCode":"' . str_repeat('c', 257) . '","socialState":"s"}', '请求参数不正确:授权码长度不能超过 256 个字符'];
        yield '授权码过长且缺 state' => ['{"username":"admin","password":"admin123","socialType":10,"socialCode":"' . str_repeat('c', 257) . '"}', '请求参数不正确:授权 state 不能为空'];
        yield 'state 过长' => ['{"username":"admin","password":"admin123","socialType":10,"socialCode":"c","socialState":"' . str_repeat('s', 257) . '"}', '请求参数不正确:state 长度不能超过 256 个字符'];
        yield '社交类型字符串' => ['{"username":"admin","password":"admin123","socialType":"x"}', '请求参数类型错误:x'];
    }

    #[DataProvider('cases')]
    public function testValidation(string $json, ?string $message): void
    {
        $body = json_decode($json, false, 512, JSON_THROW_ON_ERROR);
        self::assertInstanceOf(\stdClass::class, $body);
        try {
            $req = AuthLoginReqVO::fromJson($body);
            self::assertNull($message, '应当失败：' . $message);
            self::assertNotSame('', $req->username);
        } catch (ServiceException $e) {
            self::assertSame(400, $e->errorCode);
            self::assertSame($message, $e->errorMsg);
        }
    }

    public function testUtf16Length(): void
    {
        self::assertSame(0, Validation::utf16Length(''));
        self::assertSame(2, Validation::utf16Length('芋道'));
        self::assertSame(3, Validation::utf16Length('a😀'));
    }

    public function testNotBlank(): void
    {
        $rule = Validation::notBlank('不能为空');

        self::assertSame('不能为空', $rule(null));
        self::assertSame('不能为空', $rule(" \t\n"));
        self::assertTrue($rule(' a '));
        // Hibernate Validator 用 String#trim：只去掉 U+0020 及以下的字符
        self::assertSame('不能为空', $rule("\x00\x01\x1f "));
        foreach (["\u{a0}", "\u{3000}", "\u{2003}", "\u{85}"] as $value) {
            self::assertTrue($rule($value), bin2hex($value));
        }
    }
}
