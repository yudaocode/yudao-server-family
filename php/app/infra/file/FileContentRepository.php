<?php

declare(strict_types=1);

namespace app\infra\file;

use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use think\db\BaseQuery;
use think\db\ConnectionInterface;

/**
 * infra_file_content 的查询与写入（FileContentMapper）。FileContentDO 是 @TenantIgnore 的实体，不按租户过滤。
 */
final class FileContentRepository
{
    public const string TABLE = 'infra_file_content';

    public function __construct(private readonly YudaoConfig $config) {}

    private function query(ConnectionInterface $conn, int $configId, string $path): BaseQuery
    {
        return Db::notDeleted(Db::table($conn, self::TABLE), self::TABLE)
            ->where('config_id', '=', $configId)
            ->where('path', '=', $path);
    }

    /**
     * BaseMapper#insert：按 DefaultDBFieldHandler 填审计字段。同一路径可以有多行（不去重）。content 在 MySQL 是 mediumblob、
     * 在 PostgreSQL 是 bytea（见 Db::binary）。
     */
    public function insert(ConnectionInterface $conn, int $configId, string $path, string $content, ?int $operator): int
    {
        return Db::insertRow($conn, self::TABLE, ['config_id' => $configId, 'path' => $path, 'content' => Db::binary($conn, $content)], $operator, $this->config->now());
    }

    /**
     * FileContentMapper#deleteByConfigIdAndPath：按条件逻辑删除该路径的所有行。MyBatis-Plus 的 delete(wrapper) 只写
     * `SET deleted=1`，不补 updater、update_time（同 Go MarkDeleted）。
     */
    public function deleteByConfigIdAndPath(ConnectionInterface $conn, int $configId, string $path): int
    {
        return Db::markDeleted($this->query($conn, $configId, $path), self::TABLE);
    }

    /**
     * DBFileClient#getContent：selectListByConfigIdAndPath 后按编号排序取最后一行（最后上传的），没有时为 null。
     */
    public function selectLatestContent(ConnectionInterface $conn, int $configId, string $path): ?string
    {
        return Db::readBinary($this->query($conn, $configId, $path)->order('id', 'desc')->limit(1)->value('content'));
    }
}
