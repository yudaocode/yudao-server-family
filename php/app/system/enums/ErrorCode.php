<?php

declare(strict_types=1);

namespace app\system\enums;

use app\framework\common\exception\ErrorCode as Code;

/**
 * System 模块错误码，数值和文案与 Java system ErrorCodeConstants 一致，只列出已用到的项。
 */
final class ErrorCode
{
    public static function authLoginBadCredentials(): Code
    {
        return new Code(1_002_000_000, '登录失败，账号密码不正确');
    }

    public static function authLoginUserDisabled(): Code
    {
        return new Code(1_002_000_001, '登录失败，账号被禁用');
    }

    public static function authLoginCaptchaCodeError(): Code
    {
        return new Code(1_002_000_004, '验证码不正确，原因：{}');
    }

    public static function authThirdLoginNotBind(): Code
    {
        return new Code(1_002_000_005, '未绑定账号，需要进行绑定');
    }

    public static function authMobileNotExists(): Code
    {
        return new Code(1_002_000_007, '手机号不存在');
    }

    public static function authRegisterCaptchaCodeError(): Code
    {
        return new Code(1_002_000_008, '验证码不正确，原因：{}');
    }

    public static function authQrcodeInvalid(): Code
    {
        return new Code(1_002_000_009, '二维码已失效或领取凭证不正确，请重新扫码');
    }

    public static function authQrcodeAlreadyConfirmed(): Code
    {
        return new Code(1_002_000_010, '二维码已被其他用户确认，请重新扫码');
    }

    public static function menuNameDuplicate(): Code
    {
        return new Code(1_002_001_000, '已经存在该名字的菜单');
    }

    public static function menuParentNotExists(): Code
    {
        return new Code(1_002_001_001, '父菜单不存在');
    }

    public static function menuParentError(): Code
    {
        return new Code(1_002_001_002, '不能设置自己为父菜单');
    }

    public static function menuNotExists(): Code
    {
        return new Code(1_002_001_003, '菜单不存在');
    }

    public static function menuExistsChildren(): Code
    {
        return new Code(1_002_001_004, '存在子菜单，无法删除');
    }

    public static function menuParentNotDirOrMenu(): Code
    {
        return new Code(1_002_001_005, '父菜单的类型必须是目录或者菜单');
    }

    public static function menuComponentNameDuplicate(): Code
    {
        return new Code(1_002_001_006, '已经存在该组件名的菜单');
    }

    public static function roleNotExists(): Code
    {
        return new Code(1_002_002_000, '角色不存在');
    }

    public static function roleNameDuplicate(): Code
    {
        return new Code(1_002_002_001, '已经存在名为【{}】的角色');
    }

    public static function roleCodeDuplicate(): Code
    {
        return new Code(1_002_002_002, '已经存在标识为【{}】的角色');
    }

    public static function roleCanNotUpdateSystemTypeRole(): Code
    {
        return new Code(1_002_002_003, '不能操作类型为系统内置的角色');
    }

    public static function roleIsDisable(): Code
    {
        return new Code(1_002_002_004, '名字为【{}】的角色已被禁用');
    }

    public static function roleAdminCodeError(): Code
    {
        return new Code(1_002_002_005, '标识【{}】不能使用');
    }

    public static function userUsernameExists(): Code
    {
        return new Code(1_002_003_000, '用户账号已经存在');
    }

    public static function userMobileExists(): Code
    {
        return new Code(1_002_003_001, '手机号已经存在');
    }

    public static function userEmailExists(): Code
    {
        return new Code(1_002_003_002, '邮箱已经存在');
    }

    public static function userNotExists(): Code
    {
        return new Code(1_002_003_003, '用户不存在');
    }

    public static function userPasswordFailed(): Code
    {
        return new Code(1_002_003_005, '用户密码校验失败');
    }

    public static function userIsDisable(): Code
    {
        return new Code(1_002_003_006, '名字为【{}】的用户已被禁用');
    }

    public static function userImportListIsEmpty(): Code
    {
        return new Code(1_002_003_004, '导入用户数据不能为空！');
    }

    public static function userImportInitPassword(): Code
    {
        return new Code(1_002_003_009, '初始密码不能为空');
    }

    public static function userCountMax(): Code
    {
        return new Code(1_002_003_008, '创建用户失败，原因：超过租户最大租户配额({})！');
    }

    public static function userMobileNotExists(): Code
    {
        return new Code(1_002_003_010, '该手机号尚未注册');
    }

    public static function userRegisterDisabled(): Code
    {
        return new Code(1_002_003_011, '注册功能已关闭');
    }

    public static function userAdminNotAllowDisable(): Code
    {
        return new Code(1_002_003_012, '超级管理员或租户管理员账号不能禁用');
    }

    public static function userAdminNotAllowDelete(): Code
    {
        return new Code(1_002_003_013, '超级管理员或租户管理员账号不能删除');
    }

    public static function deptNameDuplicate(): Code
    {
        return new Code(1_002_004_000, '已经存在该名字的部门');
    }

    public static function deptParentNotExits(): Code
    {
        return new Code(1_002_004_001, '父级部门不存在');
    }

    public static function deptNotFound(): Code
    {
        return new Code(1_002_004_002, '当前部门不存在');
    }

    public static function deptExitsChildren(): Code
    {
        return new Code(1_002_004_003, '存在子部门，无法删除');
    }

    public static function deptParentError(): Code
    {
        return new Code(1_002_004_004, '不能设置自己为父部门');
    }

    public static function deptNotEnable(): Code
    {
        return new Code(1_002_004_006, '部门({})不处于开启状态，不允许选择');
    }

    public static function deptParentIsChild(): Code
    {
        return new Code(1_002_004_007, '不能设置自己的子部门为父部门');
    }

    public static function deptNotInScope(): Code
    {
        return new Code(1_002_004_008, '部门({})不在数据权限范围内，禁止操作');
    }

    public static function postNotFound(): Code
    {
        return new Code(1_002_005_000, '当前岗位不存在');
    }

    public static function postNotEnable(): Code
    {
        return new Code(1_002_005_001, '岗位({}) 不处于开启状态，不允许选择');
    }

    public static function postNameDuplicate(): Code
    {
        return new Code(1_002_005_002, '已经存在该名字的岗位');
    }

    public static function postCodeDuplicate(): Code
    {
        return new Code(1_002_005_003, '已经存在该标识的岗位');
    }

    public static function dictTypeNotExists(): Code
    {
        return new Code(1_002_006_001, '当前字典类型不存在');
    }

    public static function dictTypeNotEnable(): Code
    {
        return new Code(1_002_006_002, '字典类型不处于开启状态，不允许选择');
    }

    public static function dictTypeNameDuplicate(): Code
    {
        return new Code(1_002_006_003, '已经存在该名字的字典类型');
    }

    public static function dictTypeTypeDuplicate(): Code
    {
        return new Code(1_002_006_004, '已经存在该类型的字典类型');
    }

    public static function dictTypeHasChildren(): Code
    {
        return new Code(1_002_006_005, '无法删除，该字典类型还有字典数据');
    }

    public static function dictDataNotExists(): Code
    {
        return new Code(1_002_007_001, '当前字典数据不存在');
    }

    public static function dictDataNotEnable(): Code
    {
        return new Code(1_002_007_002, '字典数据({})不处于开启状态，不允许选择');
    }

    public static function dictDataValueDuplicate(): Code
    {
        return new Code(1_002_007_003, '已经存在该值的字典数据');
    }

    public static function tenantNotExists(): Code
    {
        return new Code(1_002_015_000, '租户不存在');
    }

    public static function tenantDisable(): Code
    {
        return new Code(1_002_015_001, '名字为【{}】的租户已被禁用');
    }

    public static function tenantExpire(): Code
    {
        return new Code(1_002_015_002, '名字为【{}】的租户已过期');
    }

    public static function tenantCanNotUpdateSystem(): Code
    {
        return new Code(1_002_015_003, '系统租户不能进行修改、删除等操作！');
    }

    public static function tenantNameDuplicate(): Code
    {
        return new Code(1_002_015_004, '名字为【{}】的租户已存在');
    }

    public static function tenantWebsiteDuplicate(): Code
    {
        return new Code(1_002_015_005, '域名为【{}】的租户已存在');
    }

    public static function tenantPackageNotExists(): Code
    {
        return new Code(1_002_016_000, '租户套餐不存在');
    }

    public static function tenantPackageUsed(): Code
    {
        return new Code(1_002_016_001, '租户正在使用该套餐，请给租户重新设置套餐后再尝试删除');
    }

    public static function tenantPackageDisable(): Code
    {
        return new Code(1_002_016_002, '名字为【{}】的租户套餐已被禁用');
    }

    public static function tenantPackageNameDuplicate(): Code
    {
        return new Code(1_002_016_003, '已经存在该名字的租户套餐');
    }

    public static function noticeNotFound(): Code
    {
        return new Code(1_002_008_001, '当前通知公告不存在');
    }

    public static function socialUserAuthFailure(): Code
    {
        return new Code(1_002_018_000, '社交授权失败，原因是：{}');
    }

    public static function socialUserNotFound(): Code
    {
        return new Code(1_002_018_001, '社交授权失败，找不到对应的用户');
    }

    public static function socialClientNotExists(): Code
    {
        return new Code(1_002_018_210, '社交客户端不存在');
    }

    public static function socialClientUnique(): Code
    {
        return new Code(1_002_018_211, '社交客户端已存在配置');
    }

    public static function notifyTemplateNotExists(): Code
    {
        return new Code(1_002_026_000, '站内信模版不存在');
    }

    public static function notifyTemplateCodeDuplicate(): Code
    {
        return new Code(1_002_026_001, '已经存在编码为【{}】的站内信模板');
    }

    public static function notifySendTemplateParamMiss(): Code
    {
        return new Code(1_002_028_000, '模板参数({})缺失');
    }

    public static function oauth2ClientNotExists(): Code
    {
        return new Code(1_002_020_000, 'OAuth2 客户端不存在');
    }

    public static function oauth2ClientExists(): Code
    {
        return new Code(1_002_020_001, 'OAuth2 客户端编号已存在');
    }

    public static function oauth2ClientDisable(): Code
    {
        return new Code(1_002_020_002, 'OAuth2 客户端已禁用');
    }

    public static function mailAccountNotExists(): Code
    {
        return new Code(1_002_023_000, '邮箱账号不存在');
    }

    public static function mailAccountRelateTemplateExists(): Code
    {
        return new Code(1_002_023_001, '无法删除，该邮箱账号还有邮件模板');
    }

    public static function mailTemplateNotExists(): Code
    {
        return new Code(1_002_024_000, '邮件模版不存在');
    }

    public static function mailTemplateCodeExists(): Code
    {
        return new Code(1_002_024_001, '邮件模版 code({}) 已存在');
    }

    public static function mailSendTemplateParamMiss(): Code
    {
        return new Code(1_002_025_000, '模板参数({})缺失');
    }

    public static function mailSendMailNotExists(): Code
    {
        return new Code(1_002_025_001, '邮箱不存在');
    }

    public static function smsChannelNotExists(): Code
    {
        return new Code(1_002_011_000, '短信渠道不存在');
    }

    public static function smsChannelDisable(): Code
    {
        return new Code(1_002_011_001, '短信渠道不处于开启状态，不允许选择');
    }

    public static function smsChannelHasChildren(): Code
    {
        return new Code(1_002_011_002, '无法删除，该短信渠道还有短信模板');
    }

    public static function smsTemplateNotExists(): Code
    {
        return new Code(1_002_012_000, '短信模板不存在');
    }

    public static function smsTemplateCodeDuplicate(): Code
    {
        return new Code(1_002_012_001, '已经存在编码为【{}】的短信模板');
    }

    public static function smsTemplateApiError(): Code
    {
        return new Code(1_002_012_002, '短信 API 模板调用失败，原因是：{}');
    }

    public static function smsTemplateApiAuditChecking(): Code
    {
        return new Code(1_002_012_003, '短信 API 模版无法使用，原因：审批中');
    }

    public static function smsTemplateApiAuditFail(): Code
    {
        return new Code(1_002_012_004, '短信 API 模版无法使用，原因：审批不通过，{}');
    }

    public static function smsTemplateApiNotFound(): Code
    {
        return new Code(1_002_012_005, '短信 API 模版无法使用，原因：模版不存在');
    }

    public static function smsSendMobileNotExists(): Code
    {
        return new Code(1_002_013_000, '手机号不存在');
    }

    public static function smsSendMobileTemplateParamMiss(): Code
    {
        return new Code(1_002_013_001, '模板参数({})缺失');
    }

    public static function smsSendTemplateNotExists(): Code
    {
        return new Code(1_002_013_002, '短信模板不存在');
    }

    public static function smsCodeNotFound(): Code
    {
        return new Code(1_002_014_000, '验证码不存在');
    }

    public static function smsCodeExpired(): Code
    {
        return new Code(1_002_014_001, '验证码已过期');
    }

    public static function smsCodeUsed(): Code
    {
        return new Code(1_002_014_002, '验证码已使用');
    }

    public static function smsCodeExceedSendMaximumQuantityPerDay(): Code
    {
        return new Code(1_002_014_004, '超过每日短信发送数量');
    }

    public static function smsCodeSendTooFast(): Code
    {
        return new Code(1_002_014_005, '短信发送过于频繁');
    }

    public static function smsCodeExceedValidateMaximumQuantity(): Code
    {
        return new Code(1_002_014_006, '验证码错误次数过多，请重新获取');
    }

    public static function smsCodeExceedSendMaximumQuantityPerIpDay(): Code
    {
        return new Code(1_002_014_007, '超过当前 IP 每日短信发送数量');
    }

    public static function smsCodeExceedSendMaximumQuantityPerIpHour(): Code
    {
        return new Code(1_002_014_008, '超过当前 IP 每小时短信发送数量');
    }
}
