/** API 日志的异步写入器（framework/apilog 的 ApiLogDispatcher）按 ApiLogService 构造，main.ts 取出后交给 web 层的中间件。 */
import type { FactoryProvider } from '@nestjs/common';

import { ApiLogDispatcher } from '../../framework/apilog/dispatcher.js';
import { ApiLogService } from './api-log.service.js';

export const apiLogDispatcherProvider: FactoryProvider<ApiLogDispatcher> = {
  provide: ApiLogDispatcher,
  useFactory: (service: ApiLogService) => new ApiLogDispatcher(service),
  inject: [ApiLogService],
};
