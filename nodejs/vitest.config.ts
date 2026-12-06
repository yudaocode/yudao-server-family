import { defineConfig } from 'vitest/config';

// 默认测试：只跑与源码放在一起的单测（*.spec.ts），不连数据库与 Redis。
export default defineConfig({
  test: {
    include: ['src/**/*.spec.ts'],
    environment: 'node',
  },
});
