/**
 * Excel 字典列（framework/dict）的装配：把 system 的字典数据实现（SystemDictDataSource）以 DICT_DATA_SOURCE 令牌提供，
 * 全局导出 DictFrameworkUtils，供 system 与 infra 的导出、导入控制器注入（infra 不能引用 system，经 framework 的接口取数）。
 * 由 `app.module.ts` 导入。
 */
import { Global, Module } from '@nestjs/common';

import { DICT_DATA_SOURCE } from '../../framework/dict/dict-data-source.js';
import { DictFrameworkUtils } from '../../framework/dict/dict-framework-utils.js';
import { SystemDictDataSource } from './dict-data-source.js';
import { DictRepository } from './dict.repository.js';
import { DictService } from './dict.service.js';

@Global()
@Module({
  providers: [
    DictRepository,
    DictService,
    SystemDictDataSource,
    { provide: DICT_DATA_SOURCE, useExisting: SystemDictDataSource },
    DictFrameworkUtils,
  ],
  exports: [DICT_DATA_SOURCE, DictFrameworkUtils],
})
export class DictFrameworkModule {}
