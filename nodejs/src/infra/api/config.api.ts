/**
 * 供 system 调用的参数配置读取（Java ConfigApi / ConfigApiImpl）。
 */
import { Inject, Injectable } from '@nestjs/common';

import { ConfigService } from '../config/config.service.js';

@Injectable()
export class ConfigApi {
  constructor(@Inject(ConfigService) private readonly configs: ConfigService) {}

  /**
   * ConfigApiImpl#getConfigValueByKey：按 key 取参数值，不存在时为 null；不看 visible（同 Java）。同 key 有多行未删除的
   * 配置时按系统异常（ConfigService#getConfigByKey）。
   */
  async getConfigValueByKey(key: string): Promise<string | null> {
    const config = await this.configs.getConfigByKey(key);
    return config === null ? null : config.value;
  }
}
