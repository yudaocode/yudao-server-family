import { defineConfig } from 'vitest/config';

// 真库集成测试：连接 scripts/integration.sh 本轮新建的 MySQL 与 Redis（YUDAO_TEST_DATABASE_URL、YUDAO_TEST_REDIS_URL）。
// 用例共用同一份库，串行执行，避免互相看到对方的中间状态。
export default defineConfig({
  test: {
    include: ['test/integration/**/*.it.ts'],
    environment: 'node',
    fileParallelism: false,
    testTimeout: 30_000,
    hookTimeout: 60_000,
  },
});
