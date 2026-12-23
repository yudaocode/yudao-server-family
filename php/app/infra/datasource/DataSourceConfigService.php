<?php

declare(strict_types=1);

namespace app\infra\datasource;

use app\framework\common\exception\ServiceException;
use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\db\Encryptor;
use app\infra\enums\ErrorCode;
use think\db\BaseQuery;
use think\db\ConnectionInterface;

/**
 * 数据源配置（Java DataSourceConfigServiceImpl、DataSourceConfigMapper；同 Go `infra/db`）。密码按 EncryptTypeHandler
 * 加密存储（framework/db/Encryptor），读取时解密，响应不含密码。保存的配置只用于展示与代码生成选择，本服务不会切换到
 * 这些数据源。
 */
final class DataSourceConfigService
{
    private const string TABLE = 'infra_data_source_config';

    private readonly Encryptor $encryptor;

    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly YudaoConfig $config,
    ) {
        $this->encryptor = new Encryptor($config->encryptorPassword);
    }

    private function query(): BaseQuery
    {
        return Db::notDeleted(Db::table($this->conn, self::TABLE), self::TABLE);
    }

    /**
     * DataSourceConfigServiceImpl#createDataSourceConfig：先校验能连上再插入；请求里带 id 时照写（BeanUtils.toBean），
     * 为 null 或 0 时自增。
     */
    public function createDataSourceConfig(?int $operator, DataSourceConfigSaveReqVO $req): int
    {
        self::validateConnectionOK($req);

        return Db::insertRow($this->conn, self::TABLE, [
            'id' => $req->id, 'name' => $req->name, 'url' => $req->url, 'username' => $req->username,
            'password' => $this->encryptor->encryptBase64($req->password),
        ], $operator, $this->config->now());
    }

    /**
     * DataSourceConfigServiceImpl#updateDataSourceConfig：先校验存在（id 为 null 时同样不存在），再校验能连上，四个字段
     * 都非 null，全部写入。
     */
    public function updateDataSourceConfig(?int $operator, DataSourceConfigSaveReqVO $req): void
    {
        if ($req->id === null) {
            throw ServiceException::of(ErrorCode::dataSourceConfigNotExists());
        }
        $this->validateDataSourceConfigExists($req->id);
        self::validateConnectionOK($req);
        Db::updateRow($this->query()->where('id', '=', $req->id), [
            'name' => $req->name, 'url' => $req->url, 'username' => $req->username,
            'password' => $this->encryptor->encryptBase64($req->password),
        ], $operator, $this->config->now());
    }

    /**
     * DataSourceConfigServiceImpl#deleteDataSourceConfig（deleteById 同时写 updater、update_time）。
     */
    public function deleteDataSourceConfig(?int $operator, int $id): void
    {
        $this->validateDataSourceConfigExists($id);
        Db::markDeletedBy($this->query()->where('id', '=', $id), self::TABLE, $operator, $this->config->now());
    }

    /**
     * DataSourceConfigServiceImpl#deleteDataSourceConfigList：直接 deleteByIds，不存在的编号与 null 成员匹配不到行，
     * 空集合不执行。
     *
     * @param list<int> $ids
     */
    public function deleteDataSourceConfigList(?int $operator, array $ids): void
    {
        if ($ids !== []) {
            Db::markDeletedBy($this->query()->whereIn('id', $ids), self::TABLE, $operator, $this->config->now());
        }
    }

    /**
     * DataSourceConfigServiceImpl#getDataSourceConfig：编号 0 为主库，其余从库里读（不存在为 null）。
     */
    public function getDataSourceConfig(int $id): ?DataSourceConfigDO
    {
        if ($id === DataSourceConfigDO::ID_MASTER) {
            return DataSourceConfigDO::master($this->config->databaseUrl);
        }
        $row = $this->query()->where('id', '=', $id)->limit(1)->find();

        return $row === null ? null : $this->decrypt($row);
    }

    /**
     * DataSourceConfigServiceImpl#getDataSourceConfigList：主库在前，其余按编号顺序。
     *
     * @return list<DataSourceConfigDO>
     */
    public function getDataSourceConfigList(): array
    {
        $result = [];
        $master = DataSourceConfigDO::master($this->config->databaseUrl);
        if ($master !== null) {
            $result[] = $master;
        }
        foreach ($this->query()->order('id')->select()->toArray() as $row) {
            $result[] = $this->decrypt($row);
        }

        return $result;
    }

    /**
     * EncryptTypeHandler#getNullableResult：读到的密码解密，NULL 仍为 null；密文不合法时抛异常（系统异常）。
     *
     * @param array<string, mixed> $row
     */
    private function decrypt(array $row): DataSourceConfigDO
    {
        return new DataSourceConfigDO(
            (int) $row['id'],
            (string) $row['name'],
            (string) $row['url'],
            (string) $row['username'],
            $row['password'] === null ? null : $this->encryptor->decryptStr((string) $row['password']),
            Db::parseTime($row['create_time'] === null ? null : (string) $row['create_time'], $this->config->zone()),
        );
    }

    private function validateDataSourceConfigExists(int $id): void
    {
        $row = $this->query()->where('id', '=', $id)->limit(1)->find();
        if ($row === null) {
            throw ServiceException::of(ErrorCode::dataSourceConfigNotExists());
        }
        // Java selectById 读出整行时就解密密码，密文不合法按系统异常
        $this->decrypt($row);
    }

    private static function validateConnectionOK(DataSourceConfigSaveReqVO $req): void
    {
        if (!JdbcConnection::isConnectionOK($req->url, $req->username, $req->password)) {
            throw ServiceException::of(ErrorCode::dataSourceConfigNotOk());
        }
    }
}
