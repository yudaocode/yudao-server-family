import { Field, inEnum, length, notEmpty, pattern, type SelfChecking } from '../../framework/web/dto.js';
import { SOCIAL_TYPES } from '../enums.js';
import { checkAuthParamLen } from '../social/social.dto.js';

/**
 * 校验注解与文案取自 Java AuthLoginReqVO（含父类 CaptchaVerificationReqVO；captchaVerification 只在开启验证码时
 * 按 CodeEnableGroup 校验，见 AuthService#validateCaptcha）。
 */
export class AuthLoginReqVO implements SelfChecking {
  @Field('string')
  captchaVerification!: string | null;

  @Field(
    'string',
    notEmpty('登录账号不能为空'),
    length(4, 30, '账号长度为 4-30 位'),
    pattern(/[a-zA-Z0-9]{4,30}/, '账号格式为数字以及字母'),
  )
  username!: string | null;

  @Field('string', notEmpty('密码不能为空'), length(4, 16, '密码长度为 4-16 位'))
  password!: string | null;

  @Field('integer', inEnum(SOCIAL_TYPES))
  socialType!: number | null;

  @Field('string')
  socialCode!: string | null;

  @Field('string')
  socialState!: string | null;

  /** Java @AssertTrue isSocialCodeValid、isSocialState，再加授权码与 state 的长度限制（同 Go）。 */
  check(): string | null {
    if (this.socialType !== null && (this.socialCode === null || this.socialCode === '')) {
      return '授权码不能为空';
    }
    if (this.socialType !== null && (this.socialState === null || this.socialState === '')) {
      return '授权 state 不能为空';
    }
    return checkAuthParamLen(this.socialCode, this.socialState);
  }
}

export interface AuthLoginRespVO {
  userId: bigint;
  accessToken: string;
  refreshToken: string;
  expiresTime: Date;
}

export interface UserVO {
  id: bigint;
  nickname: string;
  avatar: string | null;
  deptId: bigint | null;
  username: string;
  email: string | null;
}

/** 没有子菜单时 children 为 null。 */
export interface MenuVO {
  id: bigint;
  parentId: bigint;
  name: string;
  path: string | null;
  component: string | null;
  componentName: string | null;
  icon: string | null;
  visible: boolean;
  keepAlive: boolean;
  alwaysShow: boolean;
  children: MenuVO[] | null;
}

export interface AuthPermissionInfoRespVO {
  user: UserVO;
  roles: string[];
  permissions: string[];
  menus: MenuVO[];
}
