<?php

declare(strict_types=1);

namespace tests\Unit\system\user;

use app\framework\dict\DictLookup;
use app\framework\excel\ExcelReader;
use app\system\user\UserImportExcelVO;
use app\system\user\UserImportRespVO;
use app\system\user\UserImportService;
use PHPUnit\Framework\TestCase;
use tests\Unit\framework\excel\XlsxFixture;

final class UserImportTest extends TestCase
{
    private static function dicts(): DictLookup
    {
        return new class implements DictLookup {
            private const array DATA = [
                'system_user_sex' => ['1' => '男', '2' => '女', '3' => '未知'],
                'common_status' => ['0' => '开启', '1' => '关闭'],
            ];

            public function label(string $dictType, string $value): ?string
            {
                return self::DATA[$dictType][$value] ?? null;
            }

            public function value(string $dictType, string $label): ?string
            {
                $found = array_search($label, self::DATA[$dictType] ?? [], true);

                return $found === false ? null : (string) $found;
            }
        };
    }

    private static function text(string $ref, string $value): string
    {
        return '<c r="' . $ref . '" t="inlineStr"><is><t>' . $value . '</t></is></c>';
    }

    public function testRowConversion(): void
    {
        $headers = '<row r="1">' . implode('', array_map(
            static fn(string $h, int $i): string => self::text(chr(65 + $i) . '1', $h),
            UserImportExcelVO::HEADERS,
            array_keys(UserImportExcelVO::HEADERS),
        )) . '</row>';
        $full = '<row r="2">' . self::text('A2', ' yunai ') . self::text('B2', '芋道') . '<c r="C2"><v>1.0E0</v></c>'
            . self::text('D2', 'yunai@iocoder.cn') . '<c r="E2"><v>15601691300</v></c>' . self::text('F2', '男') . self::text('G2', '关闭') . '</row>';
        // 性别是数值单元格：字典只认文本，得到 null；部门编号、昵称为空
        $partial = '<row r="3">' . self::text('A3', 'yuanma') . '<c r="F3"><v>2</v></c>' . self::text('G3', '不存在') . '</row>';

        $rows = ExcelReader::read(XlsxFixture::build([], $headers . $full . $partial));
        $dicts = self::dicts();
        $first = UserImportExcelVO::fromRow($rows[0], $dicts);
        self::assertEquals(new UserImportExcelVO('yunai', '芋道', 1, 'yunai@iocoder.cn', '15601691300', 1, 1), $first);
        $second = UserImportExcelVO::fromRow($rows[1], $dicts);
        self::assertEquals(new UserImportExcelVO('yuanma', null, null, null, null, null, null), $second);
    }

    public function testCsvRowConversion(): void
    {
        $csv = "\u{FEFF}" . implode(',', UserImportExcelVO::HEADERS) . "\r\n"
            . "yunai,\"芋道,\"\"源码\"\"\r\n\",1.9,yunai@iocoder.cn,15601691300,男,关闭\r\n"
            . "yuanma,,,,,2,不存在\r\n";
        $rows = ExcelReader::read($csv);
        $dicts = self::dicts();

        self::assertCount(2, $rows);
        self::assertEquals(
            new UserImportExcelVO('yunai', '芋道,"源码"', 1, 'yunai@iocoder.cn', '15601691300', 1, 1),
            UserImportExcelVO::fromRow($rows[0], $dicts),
        );
        self::assertEquals(new UserImportExcelVO('yuanma', null, null, null, null, null, null), UserImportExcelVO::fromRow($rows[1], $dicts));
    }

    public function testViolationsFollowDeclarationOrder(): void
    {
        $row = new UserImportExcelVO('a!', null, null, 'bad', '123', null, null);

        self::assertSame(
            'username: 用户账号由 数字、字母 组成, username: 用户账号长度为 4-30 个字符, email: 邮箱格式不正确, mobile: 手机号格式不正确',
            UserImportService::violations($row, '123456'),
        );
    }

    public function testViolationsListEveryRule(): void
    {
        self::assertSame(
            'username: 用户账号不能为空, username: 用户账号由 数字、字母 组成, username: 用户账号长度为 4-30 个字符, password: 密码长度为 4-16 位',
            UserImportService::violations(new UserImportExcelVO(' ', null, null, null, null, null, null), '123'),
        );
        // null 只触发 NotBlank，Pattern、Length 对 null 通过
        self::assertSame(
            'username: 用户账号不能为空',
            UserImportService::violations(new UserImportExcelVO(null, null, null, null, null, null, null), '123456'),
        );
        self::assertSame('', UserImportService::violations(new UserImportExcelVO('yunai', '芋道', null, null, null, null, null), '123456'));
    }

    public function testFailureMapKeepsFirstPosition(): void
    {
        $resp = new UserImportRespVO();
        $resp->putFailure('a', '1');
        $resp->putFailure('b<', '2');
        $resp->putFailure('a', '3');
        $resp->putFailure('1234', '4');

        self::assertSame(
            '{"createUsernames":[],"updateUsernames":[],"failureUsernames":{"a":"3","b<":"2","1234":"4"}}',
            $resp->toJson()->json,
        );
        self::assertSame('{"createUsernames":[],"updateUsernames":[],"failureUsernames":{}}', (new UserImportRespVO())->toJson()->json);
    }
}
