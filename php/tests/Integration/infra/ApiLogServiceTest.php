<?php

declare(strict_types=1);

namespace tests\Integration\infra;

use app\framework\apilog\ApiAccessLogRecord;
use app\framework\apilog\ApiErrorLogRecord;
use app\framework\apilog\ApiException;
use app\framework\common\exception\ServiceException;
use app\framework\db\Db;
use app\framework\tenant\TenantScope;
use app\framework\web\PageParam;
use app\infra\enums\ErrorCode;
use app\infra\logger\ApiLogService;
use tests\Integration\IntegrationTestCase;

/**
 * API 访问日志与错误日志的真库写入、按租户查询与处理状态（ApiAccessLogServiceImpl、ApiErrorLogServiceImpl）。
 */
final class ApiLogServiceTest extends IntegrationTestCase
{
    public function testAccessLogTruncationRoundingAndTenant(): void
    {
        $suffix = self::suffix();
        $tenant = self::createTenant('it-apilog-' . $suffix);
        $other = self::createTenant('it-apilog-other-' . $suffix);
        $service = self::make(ApiLogService::class);
        $agent = 'it-apilog-' . $suffix;
        $begin = new \DateTimeImmutable('2026-01-02 03:04:05.600', new \DateTimeZone('Asia/Shanghai'));
        $service->createApiAccessLog($this->access($agent, $tenant, str_repeat('中', 9000), str_repeat('m', 600), '127.0.0.1', $begin));

        $row = Db::table(self::conn(), ApiLogService::ACCESS_TABLE)->where('user_agent', '=', $agent)->find();
        self::assertIsArray($row);
        // request_params 截到 8000、result_msg 截到 512 个 UTF-16 码元，以 ... 结尾
        self::assertSame(str_repeat('中', 7997) . '...', $row['request_params']);
        self::assertSame(str_repeat('m', 509) . '...', $row['result_msg']);
        // 带小数秒写入，MySQL 按 datetime(0) 四舍五入；PostgreSQL timestamp、SQL Server datetime2 保留小数（与 Java 写入一致）
        self::assertSame(match (true) {
            self::isPostgres() => '2026-01-02 03:04:05.6',
            self::isSqlServer() => '2026-01-02 03:04:05.6000000',
            default => '2026-01-02 03:04:06',
        }, $row['begin_time']);
        self::assertSame('', $row['trace_id']);
        self::assertSame('yudao-server', $row['application_name']);
        // 访问日志在 Spring Security 之外写入、没有登录用户，creator 照 DefaultDBFieldHandler 为 SQL NULL
        // （Java 9be291b8 实跑同为 NULL：output/shared-e2e/full/jrun.x142vT/result:364-366）
        self::assertNull($row['creator']);

        $id = (int) $row['id'];
        self::assertSame($id, $service->getApiAccessLog(TenantScope::of($tenant), $id)['id'] ?? null);
        self::assertNull($service->getApiAccessLog(TenantScope::of($other), $id));
        [$total] = $service->getApiAccessLogPage(TenantScope::of($other), new PageParam(1, 10), null, null, null, 'it-apilog', [null, null], null, null);
        self::assertSame(0, $total);
        [$total, $list] = $service->getApiAccessLogPage(TenantScope::of($tenant), new PageParam(1, 10), 7, 2, 'yudao-server', '/admin-api/it', [null, null], 0, 0);
        self::assertSame(1, $total);
        self::assertSame($id, $list[0]['id']);
        self::assertNull($list[0]['responseBody']);

        // 其它列不截断：user_ip 超出列宽（varchar(50)，SQL Server 是 nvarchar(100)）时数据库拒绝写入
        $overlong = $agent . '-ip';
        try {
            $service->createApiAccessLog($this->access($overlong, $tenant, '{}', '', str_repeat('1', 101), $begin));
            self::fail('超出列宽应写库失败');
        } catch (\Throwable $e) {
            self::assertNotInstanceOf(ServiceException::class, $e);
        }
        self::assertSame(0, Db::table(self::conn(), ApiLogService::ACCESS_TABLE)->where('user_agent', '=', $overlong)->count());
    }

    public function testErrorLogProcessStatusByTenant(): void
    {
        $suffix = self::suffix();
        $tenant = self::createTenant('it-apierr-' . $suffix);
        $other = self::createTenant('it-apierr-other-' . $suffix);
        $service = self::make(ApiLogService::class);
        $agent = 'it-apierr-' . $suffix;
        $service->createApiErrorLog(new ApiErrorLogRecord(
            7,
            2,
            'DELETE',
            '/admin-api/it/error',
            '{"query":{},"body":null}',
            '127.0.0.1',
            $agent,
            new \DateTimeImmutable('now', new \DateTimeZone('Asia/Shanghai')),
            ApiException::of(new \RuntimeException('boom')),
            7,
            $tenant,
        ));
        $row = Db::table(self::conn(), ApiLogService::ERROR_TABLE)->where('user_agent', '=', $agent)->find();
        self::assertIsArray($row);
        self::assertSame(['7', '0', '0', 'RuntimeException', 'RuntimeException: boom'], [
            (string) $row['creator'], (string) $row['process_status'], (string) $row['process_user_id'],
            $row['exception_name'], $row['exception_message'],
        ]);
        $id = (int) $row['id'];

        self::assertNull($service->getApiErrorLog(TenantScope::of($other), $id));
        $this->assertCode(ErrorCode::apiErrorLogNotFound()->code, fn() => $service->updateApiErrorLogProcess(TenantScope::of($other), $id, 1, 9));
        [$total, $list] = $service->getApiErrorLogPage(TenantScope::of($tenant), new PageParam(1, 10), 7, 2, null, '/it/error', [null, null], 0);
        self::assertSame([1, $id], [$total, $list[0]['id']]);

        // 处理状态的取值不校验；只有未处理的能标记
        $service->updateApiErrorLogProcess(TenantScope::of($tenant), $id, 99, 9);
        $got = $service->getApiErrorLog(TenantScope::of($tenant), $id);
        self::assertNotNull($got);
        self::assertSame([99, 9], [$got['processStatus'], $got['processUserId']]);
        self::assertInstanceOf(\DateTimeImmutable::class, $got['processTime']);
        $this->assertCode(ErrorCode::apiErrorLogProcessed()->code, fn() => $service->updateApiErrorLogProcess(TenantScope::of($tenant), $id, 1, 9));
    }

    private function access(string $agent, int $tenant, string $params, string $resultMsg, string $ip, \DateTimeImmutable $begin): ApiAccessLogRecord
    {
        return new ApiAccessLogRecord(
            7,
            2,
            'GET',
            '/admin-api/it/access',
            $params,
            $ip,
            $agent,
            '模块',
            '操作',
            1,
            $begin,
            $begin->modify('+1 second'),
            1000,
            0,
            $resultMsg,
            $tenant,
        );
    }

    private function assertCode(int $code, \Closure $call): void
    {
        try {
            $call();
            self::fail('应抛出业务异常 ' . $code);
        } catch (ServiceException $e) {
            self::assertSame($code, $e->errorCode);
        }
    }
}
