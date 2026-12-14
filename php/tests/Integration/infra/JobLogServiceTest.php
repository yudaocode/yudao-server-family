<?php

declare(strict_types=1);

namespace tests\Integration\infra;

use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\web\PageParam;
use app\infra\job\AccessLogCleanJob;
use app\infra\job\ErrorLogCleanJob;
use app\infra\job\JobLogCleanJob;
use app\infra\job\JobLogDO;
use app\infra\job\JobLogRepository;
use app\infra\job\JobLogService;
use app\infra\logger\ApiLogService;
use tests\Integration\IntegrationTestCase;

/**
 * 执行日志的写入、分页与三个清理处理器（JobLogServiceImpl、JobLogCleanJob、AccessLogCleanJob、ErrorLogCleanJob）。
 * 清理处理器删除全库「14 天前」的行，用例只断言自己插入的行（早于截止 30 秒的删除，晚于截止 2 分钟的保留）。
 */
final class JobLogServiceTest extends IntegrationTestCase
{
    /** @var array<string, list<int>> */
    private array $inserted = [];

    protected function tearDown(): void
    {
        foreach ($this->inserted as $table => $ids) {
            Db::table(self::conn(), $table)->whereIn('id', $ids)->delete();
        }
        $this->inserted = [];
    }

    public function testCreateUpdateAndPage(): void
    {
        $service = self::make(JobLogService::class);
        $config = self::make(YudaoConfig::class);
        $jobId = 920_000_000 + random_int(0, 9_999_999);
        $begin = $config->now();
        $id = $service->createJobLog($jobId, $begin, 'it-handler', 'p', 1);
        $this->inserted[JobLogRepository::TABLE][] = $id;
        $log = $service->getJobLog($id);
        self::assertNotNull($log);
        self::assertSame([JobLogDO::STATUS_RUNNING, 1, null, null, 'p'], [$log->status, $log->executeIndex, $log->endTime, $log->duration, $log->handlerParam]);

        // result 为 null 时不写：保留列默认空串
        $service->updateJobLogResult($id, $begin->modify('+2 seconds'), 2000, false, null);
        $log = $service->getJobLog($id);
        self::assertNotNull($log);
        self::assertSame([JobLogDO::STATUS_FAILURE, 2000, ''], [$log->status, $log->duration, $log->result]);
        $service->updateJobLogResult($id, $begin->modify('+2 seconds'), 2000, true, '完成');
        $log = $service->getJobLog($id);
        self::assertNotNull($log);
        self::assertSame([JobLogDO::STATUS_SUCCESS, '完成'], [$log->status, $log->result]);

        [$total, $rows] = $service->getJobLogPage(new PageParam(1, 10), $jobId, 'it-hand', null, null, JobLogDO::STATUS_SUCCESS);
        self::assertSame([1, [$id]], [$total, array_map(static fn(JobLogDO $row): int => $row->id, $rows)]);
        [$total] = $service->getJobLogPage(new PageParam(1, 10), $jobId, null, $begin->modify('+1 day'), null, null);
        self::assertSame(0, $total);
    }

    public function testCleanJobsDeleteOnlyOldRows(): void
    {
        $config = self::make(YudaoConfig::class);
        // 截止值：当前墙上时间减 14 天；截止前 30 秒的删除、截止后 2 分钟的保留
        $wall = new \DateTimeImmutable($config->now()->format('Y-m-d H:i:s'), new \DateTimeZone('UTC'));
        $old = $wall->sub(new \DateInterval('P14D'))->modify('-30 seconds')->format('Y-m-d H:i:s');
        $fresh = $wall->sub(new \DateInterval('P14D'))->modify('+2 minutes')->format('Y-m-d H:i:s');
        $mark = 'it-clean-' . self::suffix();
        $rows = [
            JobLogRepository::TABLE => static fn(string $t): array => [
                'job_id' => 0, 'handler_name' => $mark, 'execute_index' => 1, 'begin_time' => $t, 'status' => 1, 'create_time' => $t,
            ],
            ApiLogService::ACCESS_TABLE => static fn(string $t): array => [
                'application_name' => $mark, 'user_ip' => '', 'user_agent' => '', 'begin_time' => $t, 'end_time' => $t, 'duration' => 0, 'create_time' => $t,
            ],
            ApiLogService::ERROR_TABLE => static fn(string $t): array => [
                'trace_id' => '', 'application_name' => $mark, 'request_method' => '', 'request_url' => '', 'request_params' => '',
                'user_ip' => '', 'user_agent' => '', 'exception_time' => $t, 'exception_message' => '', 'exception_root_cause_message' => '',
                'exception_stack_trace' => '', 'exception_class_name' => '', 'exception_file_name' => '', 'exception_method_name' => '',
                'exception_line_number' => 0, 'process_status' => 0, 'create_time' => $t,
            ],
        ];
        $ids = [];
        foreach ($rows as $table => $row) {
            $olds = [];
            for ($i = 0; $i < 3; $i++) {
                $olds[] = (int) Db::table(self::conn(), $table)->insertGetId($row($old));
            }
            $keep = (int) Db::table(self::conn(), $table)->insertGetId($row($fresh));
            $this->inserted[$table] = [...$olds, $keep];
            $ids[$table] = [$olds, $keep];
        }

        self::assertMatchesRegularExpression('/^定时执行清理定时任务日志数量 \d+ 个$/u', self::make(JobLogCleanJob::class)->execute(null));
        self::assertMatchesRegularExpression('/^定时执行清理访问日志数量 \d+ 个$/u', self::make(AccessLogCleanJob::class)->execute(null));
        self::assertMatchesRegularExpression('/^定时执行清理错误日志数量 \d+ 个$/u', self::make(ErrorLogCleanJob::class)->execute(null));
        foreach ($ids as $table => [$olds, $keep]) {
            $left = array_map(static fn(array $row): int => (int) $row['id'], array_values(
                Db::table(self::conn(), $table)->whereIn('id', [...$olds, $keep])->select()->toArray(),
            ));
            self::assertSame([$keep], $left, $table);
        }
    }

    public function testCleanBeforeBatches(): void
    {
        $config = self::make(YudaoConfig::class);
        $conn = self::conn();
        $mark = 'it-batch-' . self::suffix();
        $old = '2000-01-01 00:00:00';
        for ($i = 0; $i < 7; $i++) {
            $this->inserted[JobLogRepository::TABLE][] = (int) Db::table($conn, JobLogRepository::TABLE)->insertGetId([
                'job_id' => 0, 'handler_name' => $mark, 'execute_index' => 1, 'begin_time' => $old, 'status' => 1, 'create_time' => $old,
            ]);
        }
        // 每批 3 条：7 条加库里可能已有的更早的行，至少要三批；返回总数不少于 7，之后没有 2000 年的行
        $count = Db::cleanBefore($conn, JobLogRepository::TABLE, 'create_time', $config->now(), 14, 3);
        self::assertGreaterThanOrEqual(7, $count);
        self::assertSame(0, (int) Db::table($conn, JobLogRepository::TABLE)->where('handler_name', '=', $mark)->count());
    }
}
