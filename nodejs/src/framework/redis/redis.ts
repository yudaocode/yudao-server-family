/**
 * Redis 客户端（node-redis，官方客户端）。键名、TTL 与租户后缀照 Java；一次性消费用 GETDEL。
 */
import { createClient } from 'redis';

function newClient(url: string) {
  return createClient({ url });
}

export type RedisClient = ReturnType<typeof newClient>;

export const REDIS_CLIENT = Symbol('REDIS_CLIENT');

/** 连接 Redis；连接失败时启动失败。之后的断线由客户端自动重连，错误只记日志。 */
export async function connectRedis(url: string, onError: (error: unknown) => void): Promise<RedisClient> {
  const client = newClient(url);
  client.on('error', onError);
  await client.connect();
  return client;
}
