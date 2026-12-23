<?php

declare(strict_types=1);

namespace app\infra\codegen;

use app\framework\common\exception\GlobalErrorCode;
use app\framework\common\exception\ServiceException;
use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\db\Transactions;
use app\framework\web\binding\LongList;
use app\framework\web\PageParam;
use app\infra\codegen\engine\CodegenEngine;
use app\infra\codegen\engine\UnsupportedTemplateException;
use app\infra\codegen\meta\CodegenNaming;
use app\infra\codegen\meta\DatabaseTableReader;
use app\infra\codegen\meta\DbField;
use app\infra\codegen\meta\DbTableInfo;
use app\infra\datasource\DataSourceConfigDO;
use app\infra\datasource\DataSourceConfigService;
use app\infra\datasource\JdbcConnection;
use app\infra\enums\CodegenFrontType;
use app\infra\enums\CodegenScene;
use app\infra\enums\CodegenTemplateType;
use app\infra\enums\ErrorCode;
use think\db\BaseQuery;
use think\db\ConnectionInterface;
use think\db\PDOConnection;

/**
 * 代码生成（Java CodegenServiceImpl、DatabaseTableServiceImpl；同 Go `infra/codegen/service.go`）。
 *
 * infra_codegen_table、infra_codegen_column 标注 @TenantIgnore，所有租户共用。数据库表结构经数据源配置读取：编号 0 是
 * 本服务的主库（用本服务的连接），其它数据源每次请求按 JDBC 地址新建 PDO 连接。生成的代码见 engine/CodegenEngine。
 */
final class CodegenService
{
    /** yudao.codegen.front-type：新导入表的前端类型（20 Vue3 Element Plus）。 */
    private const int FRONT_TYPE_DEFAULT = CodegenFrontType::VUE3_ELEMENT_PLUS;

    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly YudaoConfig $config,
        private readonly DataSourceConfigService $dataSources,
    ) {}

    private static function tables(ConnectionInterface $conn): BaseQuery
    {
        return Db::notDeleted(Db::table($conn, CodegenTableDO::TABLE), CodegenTableDO::TABLE);
    }

    private static function columns(ConnectionInterface $conn): BaseQuery
    {
        return Db::notDeleted(Db::table($conn, CodegenColumnDO::TABLE), CodegenColumnDO::TABLE);
    }

    /**
     * CodegenTableMapper#selectById：不存在（含 id 为 null）时为 null。
     */
    private function selectTable(ConnectionInterface $conn, ?int $id): ?CodegenTableDO
    {
        if ($id === null) {
            return null;
        }
        $row = self::tables($conn)->where('id', '=', $id)->limit(1)->find();

        return $row === null ? null : CodegenTableDO::fromRow($row, $this->config->zone());
    }

    /**
     * CodegenColumnMapper#selectListByTableId：按 ordinal_position 升序。
     *
     * @return list<CodegenColumnDO>
     */
    private function selectColumns(ConnectionInterface $conn, int $tableId): array
    {
        $zone = $this->config->zone();

        return array_values(array_map(
            static fn(array $row): CodegenColumnDO => CodegenColumnDO::fromRow($row, $zone),
            self::columns($conn)->where('table_id', '=', $tableId)->order('ordinal_position')->select()->toArray(),
        ));
    }

    /**
     * 打开数据源读取表结构。数据源不存在、不是 MySQL、PostgreSQL 或 SQL Server、连不上都按系统异常（Java 分别是 Assert.notNull 的
     * IllegalArgumentException 与 Generator 建连失败）。
     */
    private function reader(int $dataSourceConfigId): DatabaseTableReader
    {
        if ($dataSourceConfigId === DataSourceConfigDO::ID_MASTER) {
            $conn = $this->conn;
            if (!$conn instanceof PDOConnection) {
                throw new \LogicException('主库连接不是 PDO 连接');
            }

            return new DatabaseTableReader(
                static fn(string $sql, array $binds): array => array_values($conn->query($sql, $binds)),
                $this->config->database['scheme'],
            );
        }
        $config = $this->dataSources->getDataSourceConfig($dataSourceConfigId)
            ?? throw new \RuntimeException('数据源配置(' . $dataSourceConfigId . ')不存在');
        $pdo = JdbcConnection::open($config->url, $config->username, $config->password ?? '');

        return new DatabaseTableReader(static function (string $sql, array $binds) use ($pdo): array {
            $statement = $pdo->prepare($sql);
            $statement->execute($binds);

            return array_values($statement->fetchAll(\PDO::FETCH_ASSOC));
        }, (string) $pdo->getAttribute(\PDO::ATTR_DRIVER_NAME));
    }

    /**
     * CodegenServiceImpl#getDatabaseTableList：表名、注释按 String#contains（区分大小写）过滤，再去掉该数据源已导入
     * （未删除）的表，表名精确相等才算。
     *
     * @return list<DbTableInfo>
     */
    public function getDatabaseTableList(int $dataSourceConfigId, ?string $name, ?string $comment): array
    {
        $all = $this->reader($dataSourceConfigId)->listTables();
        $imported = [];
        foreach ($this->getCodegenTableList($dataSourceConfigId) as $table) {
            $imported[$table->tableName] = true;
        }

        return array_values(array_filter($all, static fn(DbTableInfo $table): bool => ($name === null || $name === '' || str_contains($table->name, $name))
            && ($comment === null || $comment === '' || str_contains($table->comment, $comment))
            && !isset($imported[$table->name])));
    }

    /**
     * CodegenServiceImpl#createCodegenList：整个请求一个事务，逐张导入，任一张失败全部回滚。表结构先在事务外读完，
     * 读取失败（系统异常）在处理到该表时抛出，之后的表不再读取。
     *
     * @return list<int>
     */
    public function createCodegenList(?int $operator, ?string $author, CodegenCreateListReqVO $req): array
    {
        $reads = [];
        if ($req->tableNames !== []) {
            $reader = $this->reader($req->dataSourceConfigId);
            foreach ($req->tableNames as $tableName) {
                try {
                    if ($tableName === null) {
                        throw new \RuntimeException('导入的表名为 null（tableNameMatches 空指针）');
                    }
                    $reads[] = [$reader->getTable($tableName), null];
                } catch (\Throwable $e) {
                    $reads[] = [null, $e];
                    break;
                }
            }
        }

        return Transactions::run($this->conn, function (ConnectionInterface $conn) use ($reads, $operator, $author, $req): array {
            $ids = [];
            foreach ($reads as [$info, $error]) {
                if ($error !== null) {
                    throw $error;
                }
                $ids[] = $this->createCodegen($conn, $operator, $author, $req->dataSourceConfigId, $info);
            }

            return $ids;
        });
    }

    /**
     * CodegenServiceImpl#createCodegen0：校验、查重后插入表与字段；表没有主键时把第一列设为主键（该列的增删改查默认值
     * 仍按非主键计算）。
     */
    private function createCodegen(ConnectionInterface $conn, ?int $operator, ?string $author, int $dataSourceConfigId, ?DbTableInfo $info): int
    {
        $info = self::validateTableInfo($info);
        $existing = self::tables($conn)->where('table_name', '=', $info->name)
            ->where('data_source_config_id', '=', $dataSourceConfigId)->limit(2)->select()->toArray();
        if (count($existing) > 1) {
            // BaseMapperX#selectOne 查到多行时 MyBatis 抛 TooManyResultsException
            throw new \RuntimeException('表定义在同一数据源下有多行（selectOne 期望一行）');
        }
        if ($existing !== []) {
            throw ServiceException::of(ErrorCode::codegenTableExists());
        }
        $now = $this->config->now();
        $row = CodegenBuilder::buildTable($info) + [
            'data_source_config_id' => $dataSourceConfigId,
            'scene' => CodegenScene::ADMIN,
            'front_type' => self::FRONT_TYPE_DEFAULT,
            'author' => $author,
        ];
        $tableId = Db::insertRow($conn, CodegenTableDO::TABLE, $row, $operator, $now);
        $columns = CodegenBuilder::buildColumns($tableId, $info->fields);
        if (!$info->havePrimaryKey) {
            $columns[0]['primary_key'] = true;
        }
        self::insertColumns($conn, $operator, $now, $columns);

        return $tableId;
    }

    /**
     * @param list<array<string, mixed>> $columns
     */
    private static function insertColumns(ConnectionInterface $conn, ?int $operator, \DateTimeInterface $now, array $columns): void
    {
        foreach ($columns as $column) {
            Db::insertRow($conn, CodegenColumnDO::TABLE, array_map(
                static fn(mixed $value): mixed => is_bool($value) ? (int) $value : $value,
                $column,
            ), $operator, $now);
        }
    }

    /**
     * CodegenServiceImpl#validateTableInfo：表不存在、表注释为空、没有字段、第一个注释为空的字段。
     */
    private static function validateTableInfo(?DbTableInfo $info): DbTableInfo
    {
        if ($info === null) {
            throw ServiceException::of(ErrorCode::codegenImportTableNull());
        }
        if ($info->comment === '') {
            throw ServiceException::of(ErrorCode::codegenTableInfoTableCommentIsNull());
        }
        if ($info->fields === []) {
            throw ServiceException::of(ErrorCode::codegenImportColumnsNull());
        }
        foreach ($info->fields as $field) {
            if ($field->comment === '') {
                throw ServiceException::of(ErrorCode::codegenTableInfoColumnCommentIsNull(), $field->name);
            }
        }

        return $info;
    }

    /**
     * CodegenServiceImpl#updateCodegen：表不存在报错；子表模板时校验主表与关联字段；再按 updateById（null 字段不更新）
     * 更新表与各字段。字段不校验是否属于该表，编号为 null 的字段不更新。columns 的 null 成员：子表校验按 CollUtil.findOne
     * 的顺序，在命中关联字段之前遇到 null 时 NPE（系统异常）；更新时 BeanUtils.toBean 经 CollectionUtils#convertList
     * 先滤掉 null。
     */
    public function updateCodegen(?int $operator, CodegenUpdateReqVO $req): void
    {
        Transactions::run($this->conn, function (ConnectionInterface $conn) use ($operator, $req): void {
            $table = $req->table;
            $tableId = $table->long('id');
            if ($tableId === null || $this->selectTable($conn, $tableId) === null) {
                throw ServiceException::of(ErrorCode::codegenTableNotExists());
            }
            if ($table->data['templateType'] === CodegenTemplateType::SUB) {
                $masterTableId = $table->long('masterTableId');
                if ($this->selectTable($conn, $masterTableId) === null) {
                    throw ServiceException::of(ErrorCode::codegenMasterTableNotExists(), $masterTableId ?? 'null');
                }
                $subJoinColumnId = $table->long('subJoinColumnId');
                $matched = false;
                foreach ($req->columns as $column) {
                    if ($column === null || $column->id() === null) {
                        // column.getId().equals(...) 遇到 null 成员或 null 编号时 NPE
                        throw new \RuntimeException('子表关联字段校验时字段或其编号为 null');
                    }
                    if ($column->id() === $subJoinColumnId) {
                        $matched = true;
                        break;
                    }
                }
                if (!$matched) {
                    throw ServiceException::of(ErrorCode::codegenSubColumnNotExists(), $subJoinColumnId ?? 'null');
                }
            }
            $now = $this->config->now();
            Db::updateRow(self::tables($conn)->where('id', '=', $tableId), $table->values(), $operator, $now);
            foreach ($req->columns as $column) {
                $columnId = $column?->id();
                if ($column !== null && $columnId !== null) {
                    Db::updateRow(self::columns($conn)->where('id', '=', $columnId), $column->values(), $operator, $now);
                }
            }
        });
    }

    /**
     * CodegenServiceImpl#syncCodegenFromDB：按库里的字段重建发生变化的字段。比较排序时库字段从 0 起、已导入字段从 1 起，
     * 所以已有字段每次都判为修改（全部删除后按库重建），与 Java 相同。
     */
    public function syncCodegenFromDB(?int $operator, int $tableId): void
    {
        $table = $this->selectTable($this->conn, $tableId) ?? throw ServiceException::of(ErrorCode::codegenTableNotExists());
        $info = self::validateTableInfo($this->reader($table->dataSourceConfigId)->getTable($table->tableName));
        Transactions::run($this->conn, function (ConnectionInterface $conn) use ($operator, $tableId, $info): void {
            $existing = $this->selectColumns($conn, $tableId);
            $byName = [];
            foreach ($existing as $column) {
                $byName[$column->columnName] ??= $column; // convertMap 重复键保留第一个
            }
            $modified = [];
            $dbNames = [];
            foreach ($info->fields as $index => $field) {
                $dbNames[$field->name] = true;
                $column = $byName[$field->name] ?? null;
                if ($column === null) {
                    continue;
                }
                $same = $field->jdbcType === $column->dataType && $field->nullable === $column->nullable
                    && $field->keyFlag === $column->primaryKey && $field->comment === $column->columnComment;
                if (!$same || $column->ordinalPosition !== $index) {
                    $modified[$field->name] = true;
                }
            }
            $deleteIds = [];
            foreach ($existing as $column) {
                if (!isset($dbNames[$column->columnName]) || isset($modified[$column->columnName])) {
                    $deleteIds[] = $column->id;
                }
            }
            $added = array_values(array_filter(
                $info->fields,
                static fn(DbField $field): bool => !isset($byName[$field->name]) || isset($modified[$field->name]),
            ));
            if ($added === [] && $deleteIds === []) {
                throw ServiceException::of(ErrorCode::codegenSyncNoneChange());
            }
            $now = $this->config->now();
            self::insertColumns($conn, $operator, $now, CodegenBuilder::buildColumns($tableId, $added));
            if ($deleteIds !== []) {
                Db::markDeletedBy(self::columns($conn)->whereIn('id', $deleteIds), CodegenColumnDO::TABLE, $operator, $now);
            }
        });
    }

    /**
     * CodegenServiceImpl#deleteCodegen：表定义 deleteById（写 updater、update_time），字段按 table_id 条件删除
     * （MyBatis Plus delete(wrapper) 的逻辑删除只改 deleted）。
     */
    public function deleteCodegen(?int $operator, int $tableId): void
    {
        Transactions::run($this->conn, function (ConnectionInterface $conn) use ($operator, $tableId): void {
            if ($this->selectTable($conn, $tableId) === null) {
                throw ServiceException::of(ErrorCode::codegenTableNotExists());
            }
            Db::markDeletedBy(self::tables($conn)->where('id', '=', $tableId), CodegenTableDO::TABLE, $operator, $this->config->now());
            Db::markDeleted(self::columns($conn)->where('table_id', '=', $tableId), CodegenColumnDO::TABLE);
        });
    }

    /**
     * CodegenServiceImpl#deleteCodegenList：不校验是否存在；表定义 deleteByIds，字段按 table_id IN 删除。null 成员
     * 匹配不到行；空集合（`tableIds=`）时 deleteByIds 不执行，随后删除字段的 `IN ()` 语法错误，按系统异常。
     */
    public function deleteCodegenList(?int $operator, LongList $ids): void
    {
        if ($ids->values === [] && !$ids->hasNull()) {
            throw new \RuntimeException('代码生成批量删除的编号集合为空，删除字段时生成的 IN () 语法错误');
        }
        if ($ids->values === []) {
            return; // 只有 null 成员：两条 SQL 都匹配不到行
        }
        Transactions::run($this->conn, function (ConnectionInterface $conn) use ($operator, $ids): void {
            Db::markDeletedBy(self::tables($conn)->whereIn('id', $ids->values), CodegenTableDO::TABLE, $operator, $this->config->now());
            Db::markDeleted(self::columns($conn)->whereIn('table_id', $ids->values), CodegenColumnDO::TABLE);
        });
    }

    /**
     * CodegenTableMapper#selectListByDataSourceConfigId（没有排序条件）。
     *
     * @return list<CodegenTableDO>
     */
    public function getCodegenTableList(int $dataSourceConfigId): array
    {
        $zone = $this->config->zone();

        return array_values(array_map(
            static fn(array $row): CodegenTableDO => CodegenTableDO::fromRow($row, $zone),
            self::tables($this->conn)->where('data_source_config_id', '=', $dataSourceConfigId)->select()->toArray(),
        ));
    }

    /**
     * CodegenTableMapper#selectPage：表名、表描述、类名模糊匹配，创建时间区间，按更新时间倒序。
     *
     * @param array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable} $createTime
     * @return array{0: int, 1: list<CodegenTableDO>}
     */
    public function getCodegenTablePage(PageParam $page, ?string $tableName, ?string $tableComment, ?string $className, array $createTime): array
    {
        [$total, $rows] = $page->paginate(function () use ($tableName, $tableComment, $className, $createTime): BaseQuery {
            $query = Db::likeIfPresent(self::tables($this->conn), 'table_name', $tableName);
            $query = Db::likeIfPresent($query, 'table_comment', $tableComment);
            $query = Db::likeIfPresent($query, 'class_name', $className);

            return Db::betweenIfPresent($query, 'create_time', $createTime[0], $createTime[1]);
        }, ['update_time' => 'desc']);
        $zone = $this->config->zone();

        return [$total, array_map(static fn(array $row): CodegenTableDO => CodegenTableDO::fromRow($row, $zone), $rows)];
    }

    public function getCodegenTable(int $id): ?CodegenTableDO
    {
        return $this->selectTable($this->conn, $id);
    }

    /**
     * @return list<CodegenColumnDO>
     */
    public function getCodegenColumnList(int $tableId): array
    {
        return $this->selectColumns($this->conn, $tableId);
    }

    /**
     * CodegenServiceImpl#generationCodes：校验表与字段存在、主表的子表与关联字段，取数据源的数据库类型，再生成代码。
     * 数据源不存在时 Java 取 getUrl 空指针，按系统异常。不支持的前端与模板类型（树表、Vue3 Element Plus 以外的前端）在
     * 这些校验之后返回「功能未实现」。
     *
     * @return list<array{0: string, 1: string}> 路径与内容
     */
    public function generationCodes(int $tableId): array
    {
        $table = $this->selectTable($this->conn, $tableId) ?? throw ServiceException::of(ErrorCode::codegenTableNotExists());
        $columns = $this->selectColumns($this->conn, $tableId);
        if ($columns === []) {
            throw ServiceException::of(ErrorCode::codegenColumnNotExists());
        }
        $subTables = [];
        $subColumnsList = [];
        if ($table->isMasterTemplate()) {
            $zone = $this->config->zone();
            $subTables = array_values(array_map(
                static fn(array $row): CodegenTableDO => CodegenTableDO::fromRow($row, $zone),
                self::tables($this->conn)->where('template_type', '=', CodegenTemplateType::SUB)
                    ->where('master_table_id', '=', $tableId)->order('id')->select()->toArray(),
            ));
            if ($subTables === []) {
                throw ServiceException::of(ErrorCode::codegenMasterGenerationFailNoSubTable());
            }
            foreach ($subTables as $sub) {
                $found = false;
                $subColumns = $this->selectColumns($this->conn, $sub->id);
                foreach ($subColumns as $column) {
                    $found = $found || ($sub->subJoinColumnId !== null && $column->id === $sub->subJoinColumnId);
                }
                if (!$found) {
                    throw ServiceException::of(ErrorCode::codegenSubColumnNotExists(), $sub->id);
                }
                $subColumnsList[] = $subColumns;
            }
        }
        $config = $this->dataSources->getDataSourceConfig($table->dataSourceConfigId)
            ?? throw new \RuntimeException('数据源(' . $table->dataSourceConfigId . ')不存在，无法取数据库类型');
        if ($subTables !== []) {
            self::validateMasterSymbols($table, $columns, $subTables);
        }
        try {
            return CodegenEngine::execute(DatabaseTableReader::dbTypeOfUrl($config->url), $table, $columns, $subTables, $subColumnsList);
        } catch (UnsupportedTemplateException) {
            throw ServiceException::of(GlobalErrorCode::notImplemented());
        }
    }

    /**
     * CodegenEngine#initBindingMap 对主子表的命名检查：子表规范化类名与主表、其它子表重复（013）；MASTER_NORMAL、
     * MASTER_INNER 时子表属性名与主表字段重复（014）。
     *
     * @param list<CodegenColumnDO> $columns
     * @param list<CodegenTableDO> $subTables
     */
    private static function validateMasterSymbols(CodegenTableDO $table, array $columns, array $subTables): void
    {
        $simpleClassName = CodegenNaming::equalsIgnoreCase($table->className, $table->moduleName)
            ? $table->className
            : CodegenNaming::removePrefix($table->className, CodegenNaming::upperFirst($table->moduleName));
        $symbols = [$simpleClassName => true];
        $merge = in_array($table->templateType, [CodegenTemplateType::MASTER_NORMAL, CodegenTemplateType::MASTER_INNER], true);
        $fields = [];
        if ($merge) {
            foreach ($columns as $column) {
                $fields[$column->javaField] = true;
            }
        }
        foreach ($subTables as $sub) {
            $name = CodegenNaming::removePrefix($sub->className, CodegenNaming::upperFirst($sub->moduleName));
            if (isset($symbols[$name])) {
                throw ServiceException::of(ErrorCode::codegenMasterTableNameDuplicate(), $name);
            }
            $symbols[$name] = true;
            $field = CodegenNaming::lowerFirst($name) . ($sub->subJoinMany === true ? 's' : '');
            if ($merge) {
                if (isset($fields[$field])) {
                    throw ServiceException::of(ErrorCode::codegenMasterTableFieldDuplicate(), $field);
                }
                $fields[$field] = true;
            }
        }
    }
}
