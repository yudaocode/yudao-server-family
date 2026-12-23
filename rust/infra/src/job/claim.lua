-- 自动触发即使遇到忙锁，也要记下计划时刻，避免迟到的实例补跑。
if ARGV[1] ~= 'manual' then
    local time = redis.call('TIME')
    local now = tonumber(time[1])
    local fire = tonumber(ARGV[1])
    -- 尚早时返回还差的毫秒数，不记水位、不抢锁，由调用方等到点再认领。
    if fire > now then
        return string.format('early:%d', (fire - now) * 1000 - math.floor(tonumber(time[2]) / 1000))
    end
    if fire < now - tonumber(ARGV[4]) then return 'expired' end
    if tonumber(redis.call('GET', KEYS[1]) or '-1') >= fire then return 'duplicate' end
    redis.call('SET', KEYS[1], ARGV[1])
end
if redis.call('SET', KEYS[2], ARGV[2], 'NX', 'PX', ARGV[3]) then return 'ok' end
return 'busy'
