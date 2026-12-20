/**
 * 站内信发送（NotifySendServiceImpl、NotifyMessageServiceImpl#createNotifyMessage）。
 */
import { Inject, Injectable } from '@nestjs/common';
import { DataSource, type EntityManager } from 'typeorm';

import { insertAudit } from '../../framework/db/columns.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { exception, SystemError } from '../../framework/common/exception/service-exception.js';
import { JavaValue } from '../../framework/common/util/json/json-value.js';
import { UserType } from '../../framework/common/enums/user-type.js';
import type { TenantScope } from '../../framework/tenant/tenant-scope.js';
import { CommonStatus } from '../../framework/common/enums/common-status.js';
import { ErrorCodes } from '../enums/error-code.js';
import { NotifyMessageRepository } from './notify-message.repository.js';
import { decodeParams, formatNotifyTemplateContent } from './notify-params.js';
import { NotifyTemplateService } from './notify-template.service.js';

@Injectable()
export class NotifySendService {
  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(NotifyTemplateService) private readonly templates: NotifyTemplateService,
    @Inject(NotifyMessageRepository) private readonly messages: NotifyMessageRepository,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  private get manager(): EntityManager {
    return this.dataSource.manager;
  }

  /**
   * NotifyTemplateController#sendNotify：只有会员（1）按会员发送，其它用户类型都按管理员。
   */
  static sendUserType(userType: number): number {
    return userType === UserType.MEMBER ? UserType.MEMBER : UserType.ADMIN;
  }

  /**
   * NotifySendServiceImpl#sendSingleNotify：模板关闭时不发送、返回 null；参数按模板内容里的参数名逐个校验不为 null；
   * 内容按 StrUtil.format 格式化。templateParams 为 null 而模板有参数时 Java 空指针，没有参数时写库违反 template_params
   * 的 NOT NULL，都按系统异常。
   */
  async sendSingleNotify(
    ts: TenantScope,
    operator: bigint | null,
    userId: bigint,
    userType: number,
    templateCode: string,
    templateParams: JavaValue,
  ): Promise<bigint | null> {
    const template = await this.templates.getNotifyTemplateByCode(templateCode);
    if (template === null) {
      throw exception(ErrorCodes.NOTIFY_TEMPLATE_NOT_EXISTS);
    }
    if (template.status === CommonStatus.DISABLE) {
      return null;
    }
    const params = decodeParams(template.params);
    if (params === null) {
      throw new SystemError(`站内信模板 ${template.id} 的 params 为 null`);
    }
    for (const key of params) {
      if (templateParams.isNull) {
        throw new SystemError(`站内信模板 ${templateCode} 有参数，templateParams 为 null`);
      }
      // 历史数据里的 null 参数名：Map#get(null) 为 null，报「模板参数(null)缺失」
      if (key === null) {
        throw exception(ErrorCodes.NOTIFY_SEND_TEMPLATE_PARAM_MISS, 'null');
      }
      if (templateParams.get(key).isNull) {
        throw exception(ErrorCodes.NOTIFY_SEND_TEMPLATE_PARAM_MISS, key);
      }
    }
    const content = formatNotifyTemplateContent(template.content, templateParams);
    if (templateParams.isNull) {
      // NOT_NULL 字段策略下不写该列，由数据库报 template_params 没有默认值
      throw new SystemError('system_notify_message.template_params 不能为 null');
    }
    return this.messages.insert(this.manager, ts, {
      user_id: userId,
      user_type: userType,
      template_id: template.id,
      template_code: template.code,
      template_type: template.type,
      template_nickname: template.nickname,
      template_content: content,
      template_params: templateParams.toJson(),
      read_status: 0,
      ...insertAudit(this.clock.format(new Date()), operator),
    });
  }
}
