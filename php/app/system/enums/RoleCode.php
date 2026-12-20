<?php

declare(strict_types=1);

namespace app\system\enums;

/**
 * 角色标识（RoleCodeEnum）。
 */
final class RoleCode
{
    /** 超级管理员。 */
    public const string SUPER_ADMIN = 'super_admin';
    /** 租户管理员。 */
    public const string TENANT_ADMIN = 'tenant_admin';
    /** CRM 管理员。 */
    public const string CRM_ADMIN = 'crm_admin';
}
