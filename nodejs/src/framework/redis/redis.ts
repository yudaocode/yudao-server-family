/**
 * Redis 客户端（node-redis，官方客户端）。键名、TTL 与租户后缀照 Java；一次性消费用 GETDEL。
 *
 * 等待有上限：断线期间不排队，命令立即失败；已发出的命令超过 {@link REDIS_COMMAND_TIMEOUT_MS} 没有回复也失败。
 * 访问令牌缓存在数据库事务提交后尽力写入与删除，Redis 故障时登录、刷新、登出最多多等这一个上限。
 */
import { createClient } from 'redis';

/** 单条命令等待回复的上限（毫秒），包括已经写到连接上的命令。 */
export const REDIS_COMMAND_TIMEOUT_MS = 1000;

/** 建立 TCP 连接的上限（毫秒）。 */
export const REDIS_CONNECT_TIMEOUT_MS = 2000;

function newClient(url: string) {
  return createClient({
    url,
    // 默认断线时命令进离线队列等重连，最长等到命令超时（默认 5 秒）；关掉后断线期间立即报 ClientOfflineError
    disableOfflineQueue: true,
    // 默认超时只管还在队列里的命令；rejectInFlight 让已发出但连接已失效的命令同样按时失败
    commandOptions: { timeout: REDIS_COMMAND_TIMEOUT_MS, rejectInFlight: true },
    socket: { connectTimeout: REDIS_CONNECT_TIMEOUT_MS },
  });
}

export type RedisClient = ReturnType<typeof newClient>;

export const REDIS_CLIENT = Symbol('REDIS_CLIENT');

/** 连接 Redis。之后的断线由客户端自动重连，错误只记日志。 */
export async function connectRedis(url: string, onError: (error: unknown) => void): Promise<RedisClient> {
  const client = newClient(url);
  client.on('error', onError);
  await client.connect();
  return client;
}
