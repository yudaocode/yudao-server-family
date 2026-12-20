/**
 * 租户服务（TenantServiceImpl）里登录前查询与框架校验用到的部分。
 *
 * 与 Java 的差异：Java 的 TenantFrameworkServiceImpl 缓存租户校验结果 1 分钟，这里每次查库，状态变更立即生效。
 */
import { Inject, Injectable } from '@nestjs/common';
import { DataSource } from 'typeorm';

import { exception, SystemError } from '../../framework/common/exception/service-exception.js';
import type { Tenant } from '../entity/tables.js';
import { CommonStatus } from '../../framework/common/enums/common-status.js';
import { ErrorCodes } from '../enums/error-code.js';
import { TenantRepository } from './tenant.repository.js';

@Injectable()
export class TenantService {
  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(TenantRepository) private readonly tenants: TenantRepository,
  ) {}

  /** TenantServiceImpl#getTenantByName：只看未删除的租户，不看状态与过期时间；多条命中按系统异常（selectOne）。 */
  async getTenantByName(name: string): Promise<Tenant | null> {
    const rows = await this.tenants.selectByName(this.dataSource.manager, name);
    if (rows.length > 1) {
      throw new SystemError('租户名对应多条记录');
    }
    return rows[0] ?? null;
  }

  /** TenantServiceImpl#getTenantListByStatus。 */
  getTenantListByStatus(status: number): Promise<Tenant[]> {
    return this.tenants.selectListByStatus(this.dataSource.manager, status);
  }

  /** TenantServiceImpl#getTenantByWebsite：取第一个匹配的租户。 */
  async getTenantByWebsite(website: string): Promise<Tenant | null> {
    return (await this.tenants.selectListByWebsite(this.dataSource.manager, website))[0] ?? null;
  }

  /** TenantServiceImpl#validTenant：存在、未禁用、未过期。 */
  async validTenant(id: bigint): Promise<void> {
    const tenant = await this.tenants.selectById(this.dataSource.manager, id);
    if (tenant === null) {
      throw exception(ErrorCodes.TENANT_NOT_EXISTS);
    }
    if (tenant.status === CommonStatus.DISABLE) {
      throw exception(ErrorCodes.TENANT_DISABLE, tenant.name);
    }
    if (Date.now() > tenant.expireTime.getTime()) {
      throw exception(ErrorCodes.TENANT_EXPIRE, tenant.name);
    }
  }
}
