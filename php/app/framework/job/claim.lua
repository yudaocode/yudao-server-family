-- 自动触发即使遇到忙锁，也要记下计划时刻，避免迟到的实例补跑。
if ARGV[1] ~= 'manual' then
    local now = tonumber(redis.call('TIME')[1])
    local fire = tonumber(ARGV[1])
    -- 尚早（本机时钟比 Redis 快）可以稍后再认领，过期的不补跑。
    if fire > now then return 'early' end
    if fire < now - tonumber(ARGV[4]) then return 'expired' end
    if tonumber(redis.call('GET', KEYS[1]) or '-1') >= fire then return 'duplicate' end
    redis.call('SET', KEYS[1], ARGV[1])
end
if redis.call('SET', KEYS[2], ARGV[2], 'NX', 'PX', ARGV[3]) then return 'ok' end
return 'busy'
