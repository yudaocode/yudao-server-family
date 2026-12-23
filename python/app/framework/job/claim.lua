-- 返回 {状态, 距计划时刻的毫秒数}，时刻以 Redis 时钟为准。
-- 自动触发即使遇到忙锁，也要记下计划时刻，避免迟到的实例补跑。
if ARGV[1] ~= 'manual' then
    local time = redis.call('TIME')
    local now = tonumber(time[1])
    local fire = tonumber(ARGV[1])
    if fire > now then return {'early', (fire - now) * 1000 - math.floor(tonumber(time[2]) / 1000)} end
    if fire < now - tonumber(ARGV[4]) then return {'late', 0} end
    if tonumber(redis.call('GET', KEYS[1]) or '-1') >= fire then return {'duplicate', 0} end
    -- 只在迟到窗口内用来去重，保留一天后过期，删除任务不留永久键
    redis.call('SET', KEYS[1], ARGV[1], 'EX', 86400)
end
if redis.call('SET', KEYS[2], ARGV[2], 'NX', 'PX', ARGV[3]) then return {'ok', 0} end
return {'busy', 0}
