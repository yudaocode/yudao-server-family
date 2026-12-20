<?php

declare(strict_types=1);

namespace app\system\user;

use app\framework\excel\DictConvert;
use app\framework\excel\DictLookup;
use app\framework\excel\Row;
use app\system\enums\DictTypes;

final readonly class UserImportExcelVO
{
    public const string HEADER_USERNAME = '登录名称';
    public const string HEADER_NICKNAME = '用户名称';
    public const string HEADER_DEPT_ID = '部门编号';
    public const string HEADER_EMAIL = '用户邮箱';
    public const string HEADER_MOBILE = '手机号码';
    public const string HEADER_SEX = '用户性别';
    public const string HEADER_STATUS = '账号状态';

    /** @var list<string> 表头，按字段声明顺序；导入模板用同一表头。 */
    public const array HEADERS = [
        self::HEADER_USERNAME,
        self::HEADER_NICKNAME,
        self::HEADER_DEPT_ID,
        self::HEADER_EMAIL,
        self::HEADER_MOBILE,
        self::HEADER_SEX,
        self::HEADER_STATUS,
    ];

    public function __construct(
        public ?string $username,
        public ?string $nickname,
        public ?int $deptId,
        public ?string $email,
        public ?string $mobile,
        public ?int $sex,
        public ?int $status,
    ) {}

    /**
     * 一行 Excel 转成导入对象：部门编号按 Long，性别、状态按字典标签反查值（只认文本单元格），其余按 String。
     */
    public static function fromRow(Row $row, DictLookup $dicts): self
    {
        return new self(
            $row->string(self::HEADER_USERNAME),
            $row->string(self::HEADER_NICKNAME),
            $row->long(self::HEADER_DEPT_ID),
            $row->string(self::HEADER_EMAIL),
            $row->string(self::HEADER_MOBILE),
            DictConvert::toInt($dicts, DictTypes::USER_SEX, $row->text(self::HEADER_SEX)),
            DictConvert::toInt($dicts, DictTypes::COMMON_STATUS, $row->text(self::HEADER_STATUS)),
        );
    }
}
