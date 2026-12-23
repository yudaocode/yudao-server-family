-- 返回 {状态, 毫秒数}，时刻以 Redis 时钟为准。毫秒数：early 为距计划时刻多久；ok、duplicate 为计算下一次触发的起点比计划
-- 时刻晚多久，落后超过 ARGV[4] 秒时只补这一次，起点是当前时刻，否则为 0。
-- 令牌每次触发不同：锁已在自己手里，说明上次认领的应答丢失，仍算取得。KEYS[3] 记下最近一次计划由谁认领，等应答期间
-- 锁过期了也能认出是自己
local mine = redis.call('GET', KEYS[2]) == ARGV[2]
local base
if ARGV[1] ~= 'manual' then
    local time = redis.call('TIME')
    local now = tonumber(time[1])
    local fire = tonumber(ARGV[1])
    if fire > now then return {'early', (fire - now) * 1000 - math.floor(tonumber(time[2]) / 1000)} end
    local last = tonumber(redis.call('GET', KEYS[1]) or '-1')
    if last >= fire and not mine and redis.call('GET', KEYS[3]) ~= ARGV[2] then return {'duplicate', (last - fire) * 1000} end
    base = fire
    if now - fire > tonumber(ARGV[4]) then base = now end
end
if mine then
    redis.call('PEXPIRE', KEYS[2], ARGV[3])
elseif not redis.call('SET', KEYS[2], ARGV[2], 'NX', 'PX', ARGV[3]) then
    return {'busy', 0}
end
if not base then return {'ok', 0} end
-- 取得锁才记下，忙时留给之后补。用来去重，保留一天后过期，删除任务不留永久键
redis.call('SET', KEYS[1], string.format('%d', base), 'EX', 86400)
redis.call('SET', KEYS[3], ARGV[2], 'EX', 86400)
return {'ok', (base - tonumber(ARGV[1])) * 1000}
