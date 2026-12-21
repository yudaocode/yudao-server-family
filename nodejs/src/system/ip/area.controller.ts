import { ApiQuery } from '@nestjs/swagger';
import { Controller } from '@nestjs/common';

import { SystemError } from '../../framework/common/exception/service-exception.js';
import { type Area, formatArea, getArea, getAreaId, ID_CHINA } from '../../framework/ip/ip.js';
import { AUTHENTICATED, PERMIT_ALL, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { type CommonResult, success } from '../../framework/common/pojo/common-result.js';

/** IP 查到的地区编号不在 area.csv 里时的返回值。 */
const UNKNOWN_AREA = '未知';

/** AreaNodeRespVO：叶子节点的 children 是空数组。 */
export interface AreaNodeRespVO {
  id: number;
  name: string;
  children: AreaNodeRespVO[];
}

function toNodes(areas: readonly Area[]): AreaNodeRespVO[] {
  return areas.map((area) => ({ id: area.id, name: area.name, children: toNodes(area.children) }));
}

/** 中国的下级地区树。 */
function chinaTree(): AreaNodeRespVO[] {
  const china = getArea(ID_CHINA);
  if (china === null) {
    throw new SystemError('获取不到中国');
  }
  return toNodes(china.children);
}

@Controller()
export class AreaController {
  /** AreaController#getAreaTree。 */
  @Route('GET', '/system/area/tree', AUTHENTICATED)
  getAreaTree(): CommonResult<AreaNodeRespVO[]> {
    return success(chinaTree());
  }

  /**
   * AppAreaController#getAreaTree：@PermitAll，仍校验租户（TenantSecurityWebFilter 不因 @PermitAll 跳过，缺 tenant-id 为 400）；
   * 管理员令牌访问 /app-api 时用户类型不符，403。AppAreaNodeRespVO 与 AreaNodeRespVO 字段相同。
   */
  @Route('GET', '/app-api/system/area/tree', PERMIT_ALL, { api: false })
  getAppAreaTree(): CommonResult<AreaNodeRespVO[]> {
    return success(chinaTree());
  }

  /** IP 对应的地区名。IP 不合法时 Java 由 ip2region 抛异常，落入系统异常。 */
  @ApiQuery({ name: 'ip', type: 'string' })
  @Route('GET', '/system/area/get-by-ip', AUTHENTICATED)
  getAreaByIp(@Ctx() ctx: WebContext): CommonResult<string> {
    const ip = ctx.requiredString('ip');
    return success(formatArea(getAreaId(ip)) ?? UNKNOWN_AREA);
  }
}
