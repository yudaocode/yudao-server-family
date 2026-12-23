-- 抢处理器的执行锁；自动触发先判断是否到点、是否已经执行过。
-- 这里不写水位：忙时到点的留到上次执行结束后再认领，水位由持锁者复核任务后记下。
if ARGV[1] == 'manual' then
    if redis.call('SET', KEYS[2], ARGV[2], 'NX', 'PX', ARGV[3]) then return 'ok' end
    return 'busy'
end
local time = redis.call('TIME')
local now = tonumber(time[1])
local fire = tonumber(ARGV[1])
-- 尚早时返回还差的毫秒数，不抢锁，由调用方等到点再认领。
if fire > now then
    return string.format('early:%d', (fire - now) * 1000 - math.floor(tonumber(time[2]) / 1000))
end
local last = tonumber(redis.call('GET', KEYS[1]) or '-1')
if last >= fire then return string.format('duplicate:%d', last) end
if not redis.call('SET', KEYS[2], ARGV[2], 'NX', 'PX', ARGV[3]) then return 'busy' end
-- 错过的视为现在触发，其间的各次随之合并。
if now - fire >= tonumber(ARGV[4]) then fire = now end
return string.format('ok:%d', fire)
