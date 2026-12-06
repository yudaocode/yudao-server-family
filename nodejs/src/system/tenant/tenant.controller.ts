import { Controller, Inject } from '@nestjs/common';

import { invalidParam } from '../../framework/exception/service-exception.js';
import { PERMIT_ALL_TENANT_IGNORE, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { type CommonResult, success } from '../../framework/web/wire.js';
import { CommonStatus } from '../enums.js';
import { TenantService } from './tenant.service.js';

/** TenantRespVO：登录前接口只填 id、name，其余字段输出 null（字段顺序同 Java）。 */
interface TenantRespVO {
  id: bigint;
  name: string;
  contactName: null;
  contactMobile: null;
  status: null;
  websites: null;
  packageId: null;
  expireTime: null;
  accountCount: null;
  createTime: null;
}

function simpleTenant(id: bigint, name: string): TenantRespVO {
  return {
    id,
    name,
    contactName: null,
    contactMobile: null,
    status: null,
    websites: null,
    packageId: null,
    expireTime: null,
    accountCount: null,
    createTime: null,
  };
}

const WEBSITE_PATTERN = /^[a-zA-Z0-9.-]+(:\d{1,5})?$/;

@Controller()
export class TenantController {
  constructor(@Inject(TenantService) private readonly tenants: TenantService) {}

  /** 使用租户名，获得租户编号。Java：TenantController#getTenantIdByName（@PermitAll + @TenantIgnore）。 */
  @Route('GET', '/system/tenant/get-id-by-name', PERMIT_ALL_TENANT_IGNORE)
  async getTenantIdByName(@Ctx() ctx: WebContext): Promise<CommonResult<bigint | null>> {
    const name = ctx.requiredString('name');
    const tenant = await this.tenants.getTenantByName(name);
    return success(tenant === null ? null : tenant.id);
  }

  /** 获取开启状态的租户精简列表。Java：TenantController#getTenantSimpleList。 */
  @Route('GET', '/system/tenant/simple-list', PERMIT_ALL_TENANT_IGNORE)
  async getTenantSimpleList(): Promise<CommonResult<TenantRespVO[]>> {
    const tenants = await this.tenants.getTenantListByStatus(CommonStatus.ENABLE);
    return success(tenants.map((tenant) => simpleTenant(tenant.id, tenant.name)));
  }

  /** 使用域名获得租户；不存在或已禁用时 data 为 null。Java：TenantController#getTenantByWebsite。 */
  @Route('GET', '/system/tenant/get-by-website', PERMIT_ALL_TENANT_IGNORE)
  async getTenantByWebsite(@Ctx() ctx: WebContext): Promise<CommonResult<TenantRespVO | null>> {
    const website = ctx.requiredString('website');
    if (!WEBSITE_PATTERN.test(website)) {
      throw invalidParam('网站域名格式不正确');
    }
    const tenant = await this.tenants.getTenantByWebsite(website);
    if (tenant === null || tenant.status === CommonStatus.DISABLE) {
      return success(null);
    }
    return success(simpleTenant(tenant.id, tenant.name));
  }
}
