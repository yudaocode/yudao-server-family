/**
 * Infra 模块：控制器、服务与 repository 的装配。数据源、时钟等由 app.module 的核心模块全局提供。
 * API 日志的异步写入器（framework/apilog）由这里按 ApiLogService 构造，main.ts 取出后交给 web 层的中间件。
 */
import { Global, Module } from '@nestjs/common';

import { ApiLogDispatcher } from '../framework/apilog/dispatcher.js';
import { ConfigApi } from './api/config.api.js';
import { CodegenController } from './codegen/codegen.controller.js';
import { CodegenRepository } from './codegen/codegen.repository.js';
import { CodegenService } from './codegen/codegen.service.js';
import { ConfigController } from './config/config.controller.js';
import { ConfigRepository } from './config/config.repository.js';
import { ConfigService } from './config/config.service.js';
import { DataSourceConfigController } from './datasource/data-source-config.controller.js';
import { DataSourceConfigRepository } from './datasource/data-source-config.repository.js';
import { DataSourceConfigService } from './datasource/data-source-config.service.js';
import { DemoModule } from './demo/demo.module.js';
import { FileConfigController } from './file/file-config.controller.js';
import { FileConfigService } from './file/file-config.service.js';
import { FileController } from './file/file.controller.js';
import { FileConfigRepository, FileContentRepository, FileRepository } from './file/file.repository.js';
import { FileService } from './file/file.service.js';
import { ApiAccessLogController } from './logger/api-access-log.controller.js';
import { ApiErrorLogController } from './logger/api-error-log.controller.js';
import { apiLogDispatcherProvider } from './logger/api-log-dispatcher.provider.js';
import { ApiLogRepository } from './logger/api-log.repository.js';
import { ApiLogService } from './logger/api-log.service.js';
import { RedisController } from './redis/redis.controller.js';

/** 全局导出 infra/api 的入口（ConfigApi），system 不导入本模块（第 3 节）。 */
@Global()
@Module({
  imports: [DemoModule],
  controllers: [
    ConfigController,
    DataSourceConfigController,
    FileConfigController,
    FileController,
    ApiAccessLogController,
    ApiErrorLogController,
    RedisController,
    CodegenController,
  ],
  providers: [
    ConfigRepository,
    ConfigService,
    ConfigApi,
    DataSourceConfigRepository,
    DataSourceConfigService,
    FileConfigRepository,
    FileRepository,
    FileContentRepository,
    FileConfigService,
    FileService,
    ApiLogRepository,
    ApiLogService,
    CodegenRepository,
    CodegenService,
    apiLogDispatcherProvider,
  ],
  exports: [ConfigService, ConfigApi, ApiLogDispatcher],
})
export class InfraModule {}
