/**
 * 示例接口（demo01 联系人、demo02 分类树、demo03 学生 normal、erp、inner 三种主子表写法）的装配。
 * 数据源、时钟、字典（DictFrameworkUtils）由核心模块与 DictFrameworkModule 全局提供；在 InfraModule 的 imports 里加入。
 */
import { Module } from '@nestjs/common';

import { Demo01ContactController } from './demo01/demo01-contact.controller.js';
import { Demo01ContactRepository } from './demo01/demo01-contact.repository.js';
import { Demo01ContactService } from './demo01/demo01-contact.service.js';
import { Demo02CategoryController } from './demo02/demo02-category.controller.js';
import { Demo02CategoryRepository } from './demo02/demo02-category.repository.js';
import { Demo02CategoryService } from './demo02/demo02-category.service.js';
import { Demo03StudentErpController } from './demo03/demo03-student-erp.controller.js';
import { Demo03StudentErpService } from './demo03/demo03-student-erp.service.js';
import { Demo03StudentInnerController } from './demo03/demo03-student-inner.controller.js';
import { Demo03StudentMasterSubService } from './demo03/demo03-student-master-sub.service.js';
import { Demo03StudentNormalController } from './demo03/demo03-student-normal.controller.js';
import { Demo03CourseRepository, Demo03GradeRepository, Demo03StudentRepository } from './demo03/demo03.repository.js';

@Module({
  controllers: [
    Demo01ContactController,
    Demo02CategoryController,
    Demo03StudentNormalController,
    Demo03StudentErpController,
    Demo03StudentInnerController,
  ],
  providers: [
    Demo01ContactRepository,
    Demo01ContactService,
    Demo02CategoryRepository,
    Demo02CategoryService,
    Demo03StudentRepository,
    Demo03CourseRepository,
    Demo03GradeRepository,
    Demo03StudentMasterSubService,
    Demo03StudentErpService,
  ],
})
export class DemoModule {}
