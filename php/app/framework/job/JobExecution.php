<?php

declare(strict_types=1);

namespace app\framework\job;

use app\framework\job\enums\JobDataKey;

/**
 * 一次要交给执行进程的执行：Cron 触发带任务的重试参数，手动触发不重试（Java SchedulerManager#triggerJob 的 JobDataMap
 * 不带 retryCount、retryInterval，JobHandlerInvoker 读不到时按 0 处理）。调度进程经执行进程的标准输入以 JSON 传递。
 */
final readonly class JobExecution
{
    public function __construct(
        public int $jobId,
        public string $handlerName,
        public ?string $handlerParam,
        public int $retryCount,
        public int $retryInterval,
        public bool $manual,
        public ?string $leaseToken = null,
    ) {}

    public static function cron(JobDefinition $definition): self
    {
        return new self(
            $definition->id,
            $definition->handlerName,
            $definition->handlerParam,
            max(0, $definition->retryCount),
            max(0, $definition->retryInterval),
            false,
        );
    }

    public static function manual(JobDefinition $definition): self
    {
        return new self($definition->id, $definition->handlerName, $definition->handlerParam, 0, 0, true);
    }

    public function toJson(?string $token = null): string
    {
        return json_encode([
            JobDataKey::JOB_ID => $this->jobId,
            JobDataKey::JOB_HANDLER_NAME => $this->handlerName,
            JobDataKey::JOB_HANDLER_PARAM => $this->handlerParam,
            JobDataKey::JOB_RETRY_COUNT => $this->retryCount,
            JobDataKey::JOB_RETRY_INTERVAL => $this->retryInterval,
            'manual' => $this->manual,
            'leaseToken' => $token ?? $this->leaseToken,
        ], JSON_THROW_ON_ERROR | JSON_UNESCAPED_UNICODE);
    }

    /**
     * @throws \InvalidArgumentException 内容不是 toJson 写出的形状
     */
    public static function fromJson(string $json): self
    {
        try {
            $data = json_decode($json, true, 8, JSON_THROW_ON_ERROR);
        } catch (\JsonException $e) {
            throw new \InvalidArgumentException('执行描述不是合法的 JSON', 0, $e);
        }
        if (!is_array($data)
            || !isset($data[JobDataKey::JOB_ID], $data[JobDataKey::JOB_RETRY_COUNT], $data[JobDataKey::JOB_RETRY_INTERVAL])
            || !is_int($data[JobDataKey::JOB_ID]) || !is_int($data[JobDataKey::JOB_RETRY_COUNT]) || !is_int($data[JobDataKey::JOB_RETRY_INTERVAL])
            || !isset($data[JobDataKey::JOB_HANDLER_NAME]) || !is_string($data[JobDataKey::JOB_HANDLER_NAME])
            || !array_key_exists(JobDataKey::JOB_HANDLER_PARAM, $data)
            || !($data[JobDataKey::JOB_HANDLER_PARAM] === null || is_string($data[JobDataKey::JOB_HANDLER_PARAM]))
            || (isset($data['leaseToken']) && !is_string($data['leaseToken']))
            || !array_key_exists('manual', $data) || !is_bool($data['manual'])) {
            throw new \InvalidArgumentException('执行描述缺少字段或类型不对');
        }

        return new self(
            $data[JobDataKey::JOB_ID],
            $data[JobDataKey::JOB_HANDLER_NAME],
            $data[JobDataKey::JOB_HANDLER_PARAM],
            max(0, $data[JobDataKey::JOB_RETRY_COUNT]),
            max(0, $data[JobDataKey::JOB_RETRY_INTERVAL]),
            $data['manual'],
            $data['leaseToken'] ?? null,
        );
    }
}
