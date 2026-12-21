/**
 * 示例接口（demo01、demo02、demo03）的错误码，数值与文案同 Java ErrorCodeConstants（yudao-module-infra，1-001-201-000 段）。
 * 并入 `infra/enums/error-code.ts` 前先放在这里。
 */
import type { ErrorCode } from '../../framework/common/exception/service-exception.js';

export const DemoErrorCodes = {
  DEMO01_CONTACT_NOT_EXISTS: { code: 1_001_201_000, msg: '示例联系人不存在' },
  DEMO02_CATEGORY_NOT_EXISTS: { code: 1_001_201_001, msg: '示例分类不存在' },
  DEMO02_CATEGORY_EXITS_CHILDREN: { code: 1_001_201_002, msg: '存在存在子示例分类，无法删除' },
  DEMO02_CATEGORY_PARENT_NOT_EXITS: { code: 1_001_201_003, msg: '父级示例分类不存在' },
  DEMO02_CATEGORY_PARENT_ERROR: { code: 1_001_201_004, msg: '不能设置自己为父示例分类' },
  DEMO02_CATEGORY_NAME_DUPLICATE: { code: 1_001_201_005, msg: '已经存在该名字的示例分类' },
  DEMO02_CATEGORY_PARENT_IS_CHILD: { code: 1_001_201_006, msg: '不能设置自己的子示例分类为父示例分类' },
  DEMO03_STUDENT_NOT_EXISTS: { code: 1_001_201_007, msg: '学生不存在' },
  DEMO03_COURSE_NOT_EXISTS: { code: 1_001_201_008, msg: '学生课程不存在' },
  DEMO03_GRADE_NOT_EXISTS: { code: 1_001_201_009, msg: '学生班级不存在' },
  DEMO03_GRADE_EXISTS: { code: 1_001_201_010, msg: '学生班级已存在' },
} as const satisfies Record<string, ErrorCode>;
