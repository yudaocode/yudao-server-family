-- 返回 {状态, 等待毫秒}。未到点为 early 和还差的毫秒，由调用方在宽限内等待，超过宽限为 expired。
-- 自动触发即使遇到忙锁，也要记下计划时刻，避免迟到的实例补跑。
if ARGV[1] ~= 'manual' then
    local time = redis.call('TIME')
    local now = tonumber(time[1])
    local fire = tonumber(ARGV[1])
    if fire > now then return {'early', (fire - now) * 1000 - math.floor(tonumber(time[2]) / 1000)} end
    if fire < now - tonumber(ARGV[4]) then return {'expired', 0} end
    if tonumber(redis.call('GET', KEYS[1]) or '-1') >= fire then return {'duplicate', 0} end
    redis.call('SET', KEYS[1], ARGV[1])
end
if redis.call('SET', KEYS[2], ARGV[2], 'NX', 'PX', ARGV[3]) then return {'ok', 0} end
return {'busy', 0}
