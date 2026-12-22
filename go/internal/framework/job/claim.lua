-- 返回 {状态, 等待毫秒}。未到点为 early 和还差的毫秒，由调用方在宽限内等待，超过宽限为 expired，宽限为负时不判断迟到。
-- 取得锁才记下计划时刻。忙时不记，调用方等锁释放后再认领，各实例里只有一个成功，其余得到 duplicate。
if ARGV[1] ~= 'manual' then
    local time = redis.call('TIME')
    local now = tonumber(time[1])
    local fire = tonumber(ARGV[1])
    local late = tonumber(ARGV[4])
    if fire > now then return {'early', (fire - now) * 1000 - math.floor(tonumber(time[2]) / 1000)} end
    if late >= 0 and fire < now - late then return {'expired', 0} end
    if tonumber(redis.call('GET', KEYS[1]) or '-1') >= fire then return {'duplicate', 0} end
end
if not redis.call('SET', KEYS[2], ARGV[2], 'NX', 'PX', ARGV[3]) then return {'busy', 0} end
if ARGV[1] ~= 'manual' then redis.call('SET', KEYS[1], ARGV[1]) end
return {'ok', 0}
