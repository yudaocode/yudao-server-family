import { Controller } from '@nestjs/common';

import { SystemError } from '../../framework/common/exception/service-exception.js';
import { type Area, formatArea, getArea, getAreaId, ID_CHINA } from '../../framework/ip/ip.js';
import { AUTHENTICATED, Route } from '../../framework/web/route.js';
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

/** 用户 App 的地区树（Java @PermitAll）首版不登记。 */
@Controller()
export class AreaController {
  /** 中国的下级地区树。 */
  @Route('GET', '/system/area/tree', AUTHENTICATED)
  getAreaTree(): CommonResult<AreaNodeRespVO[]> {
    const china = getArea(ID_CHINA);
    if (china === null) {
      throw new SystemError('获取不到中国');
    }
    return success(toNodes(china.children));
  }

  /** IP 对应的地区名。IP 不合法时 Java 由 ip2region 抛异常，落入系统异常。 */
  @Route('GET', '/system/area/get-by-ip', AUTHENTICATED)
  getAreaByIp(@Ctx() ctx: WebContext): CommonResult<string> {
    const ip = ctx.requiredString('ip');
    return success(formatArea(getAreaId(ip)) ?? UNKNOWN_AREA);
  }
}
