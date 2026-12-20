<?php

declare(strict_types=1);

namespace app\framework\common\enums;

/**
 * 全局用户类型（UserTypeEnum）。
 */
final class UserType
{
    /** 会员，面向 C 端普通用户。 */
    public const int MEMBER = 1;
    /** 管理员，面向 B 端管理后台。 */
    public const int ADMIN = 2;

    /** @var list<int> 全部取值（@InEnum 校验用）。 */
    public const array ARRAYS = [self::MEMBER, self::ADMIN];
}
