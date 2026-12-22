import { defineConfig } from 'vitest/config';

// 消息服务器故障恢复：连接 scripts/mq.sh 本轮新建的 RabbitMQ 与 Kafka，故障注入作用于整个服务器，串行执行。
export default defineConfig({
  test: {
    include: ['test/mq/**/*.mq.ts'],
    environment: 'node',
    fileParallelism: false,
    testTimeout: 180_000,
    hookTimeout: 60_000,
  },
});
