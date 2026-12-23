// Package codegen 代码生成，对应 Java CodegenController、CodegenServiceImpl、DatabaseTableServiceImpl、CodegenBuilder 与
// CodegenEngine。
//
// infra_codegen_table、infra_codegen_column 标注 @TenantIgnore，所有租户共用。数据库表结构经数据源配置（infra/db）读取：
// 编号 0 是本服务的主库，其它数据源每次请求新建连接。生成的代码见 engine.go。
package codegen

import (
	"context"
	"errors"
	"fmt"
	"strings"

	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/common/util/str"
	fwdb "yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/infra/datasource"
	"yudao-server-family/go/internal/infra/enums"
	"yudao-server-family/go/internal/infra/model"
)

// frontTypeDefault yudao.codegen.front-type：新导入表的前端类型（20 Vue3 Element Plus）。
const frontTypeDefault = 20

// Service 代码生成服务。
type Service struct {
	db          *gorm.DB
	dataSources *datasource.Service
}

// NewService 构造代码生成服务。
func NewService(gdb *gorm.DB, dataSources *datasource.Service) *Service {
	return &Service{db: gdb, dataSources: dataSources}
}

func tables(ctx context.Context, gdb *gorm.DB) *gorm.DB {
	return fwdb.NotDeleted(gdb.WithContext(ctx).Table(model.TableCodegenTable), model.TableCodegenTable)
}

func columns(ctx context.Context, gdb *gorm.DB) *gorm.DB {
	return fwdb.NotDeleted(gdb.WithContext(ctx).Table(model.TableCodegenColumn), model.TableCodegenColumn)
}

// selectTable CodegenTableMapper#selectById：不存在（含 id 为 null）时为 nil。
func selectTable(ctx context.Context, gdb *gorm.DB, id *int64) (*model.CodegenTable, error) {
	if id == nil {
		return nil, nil
	}
	var rows []model.CodegenTable
	if err := tables(ctx, gdb).Where("id = ?", *id).Limit(1).Find(&rows).Error; err != nil || len(rows) == 0 {
		return nil, err
	}
	return &rows[0], nil
}

// selectColumns CodegenColumnMapper#selectListByTableId：按 ordinal_position 升序。
func selectColumns(ctx context.Context, gdb *gorm.DB, tableID int64) ([]model.CodegenColumn, error) {
	var rows []model.CodegenColumn
	err := columns(ctx, gdb).Where("table_id = ?", tableID).Order("ordinal_position").Find(&rows).Error
	return rows, err
}

// withReader 打开数据源连接读取表结构。数据源不存在、不是 MySQL 或连不上都按系统异常（Java 分别是 Assert.notNull
// 的 IllegalArgumentException 与 Generator 建连失败）。
func (s *Service) withReader(ctx context.Context, dataSourceConfigID int64, read func(metaReader) error) error {
	conn, dialect, closeFn, err := s.dataSources.OpenDataSource(ctx, dataSourceConfigID)
	if err != nil {
		return err
	}
	defer closeFn()
	return read(metaReader{conn: conn, dialect: dialect})
}

// GetDatabaseTableList CodegenServiceImpl#getDatabaseTableList：表名、注释按 String#contains（区分大小写）过滤，
// 再去掉该数据源已导入（未删除）的表，表名精确相等才算。
func (s *Service) GetDatabaseTableList(ctx context.Context, dataSourceConfigID int64, name, comment *string) ([]dbTable, error) {
	var all []dbTable
	if err := s.withReader(ctx, dataSourceConfigID, func(reader metaReader) (err error) {
		all, err = reader.listTables(ctx)
		return err
	}); err != nil {
		return nil, err
	}
	imported, err := s.GetCodegenTableList(ctx, dataSourceConfigID)
	if err != nil {
		return nil, err
	}
	exists := map[string]bool{}
	for _, table := range imported {
		exists[table.TableName] = true
	}
	result := []dbTable{}
	for _, table := range all {
		if name != nil && *name != "" && !strings.Contains(table.Name, *name) {
			continue
		}
		if comment != nil && *comment != "" && !strings.Contains(table.Comment, *comment) {
			continue
		}
		if !exists[table.Name] {
			result = append(result, table)
		}
	}
	return result, nil
}

// tableRead 一张待导入表的读取结果：Java 在事务里逐张读取、校验、插入，读取失败（系统异常）发生在该表的位置。
type tableRead struct {
	info *dbTableInfo
	err  error
}

// CreateCodegenList CodegenServiceImpl#createCodegenList：整个请求一个事务，逐张导入，任一张失败全部回滚。
// 表结构先在事务外读完（主库与本服务共用连接池，单连接时事务内再取连接会互相等待），按原顺序处理时再报读取错误。
func (s *Service) CreateCodegenList(ctx context.Context, operator *int64, author *string, req *CodegenCreateListReqVO) ([]int64, error) {
	dataSourceConfigID := *req.DataSourceConfigID
	reads := make([]tableRead, len(req.TableNames))
	if len(req.TableNames) > 0 {
		err := s.withReader(ctx, dataSourceConfigID, func(reader metaReader) error {
			for i, tableName := range req.TableNames {
				reads[i].info, reads[i].err = reader.getTable(ctx, str.Value(tableName)) // null 与空串同样不按名字过滤
				if reads[i].err != nil {
					break // 之后的表不会被处理到
				}
			}
			return nil
		})
		if err != nil {
			return nil, err
		}
	}
	ids := make([]int64, 0, len(req.TableNames))
	err := s.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		for _, read := range reads {
			if read.err != nil {
				return read.err
			}
			id, err := createCodegen(ctx, tx, operator, author, dataSourceConfigID, read.info)
			if err != nil {
				return err
			}
			ids = append(ids, id)
		}
		return nil
	})
	if err != nil {
		return nil, err
	}
	return ids, nil
}

// createCodegen CodegenServiceImpl#createCodegen0：校验、查重后插入表与字段；表没有主键时把第一列设为主键
// （该列的增删改查默认值仍按非主键计算）。
func createCodegen(ctx context.Context, tx *gorm.DB, operator *int64, author *string, dataSourceConfigID int64,
	info *dbTableInfo) (int64, error) {
	if err := validateTableInfo(info); err != nil {
		return 0, err
	}
	var existing []model.CodegenTable
	if err := tables(ctx, tx).Where("table_name = ? AND data_source_config_id = ?", info.Name, dataSourceConfigID).
		Limit(2).Find(&existing).Error; err != nil {
		return 0, err
	}
	if len(existing) > 1 {
		// BaseMapperX#selectOne 查到多行时 MyBatis 抛 TooManyResultsException
		return 0, fmt.Errorf("表定义 %s 在数据源 %d 下有多行（selectOne 期望一行）", info.Name, dataSourceConfigID)
	}
	if len(existing) == 1 {
		return 0, exception.New(enums.CodegenTableExists)
	}
	table := buildTable(info)
	table.DataSourceConfigID = dataSourceConfigID
	table.Scene = enums.CodegenSceneAdmin
	table.FrontType = frontTypeDefault
	table.Author = author
	if err := fwdb.InsertRow(tx.WithContext(ctx), model.TableCodegenTable, table, operator); err != nil {
		return 0, err
	}
	built := buildColumns(table.ID, info.Fields)
	if !info.HavePrimaryKey {
		built[0].PrimaryKey = true
	}
	if err := insertColumns(ctx, tx, operator, built); err != nil {
		return 0, err
	}
	return table.ID, nil
}

func insertColumns(ctx context.Context, tx *gorm.DB, operator *int64, built []*model.CodegenColumn) error {
	for _, column := range built {
		if err := fwdb.InsertRow(tx.WithContext(ctx), model.TableCodegenColumn, column, operator); err != nil {
			return err
		}
	}
	return nil
}

// validateTableInfo CodegenServiceImpl#validateTableInfo：表不存在、表注释为空、没有字段、第一个注释为空的字段。
func validateTableInfo(info *dbTableInfo) error {
	if info == nil {
		return exception.New(enums.CodegenImportTableNull)
	}
	if info.Comment == "" {
		return exception.New(enums.CodegenTableInfoTableCommentIsNull)
	}
	if len(info.Fields) == 0 {
		return exception.New(enums.CodegenImportColumnsNull)
	}
	for _, field := range info.Fields {
		if field.Comment == "" {
			return exception.New(enums.CodegenTableInfoColumnCommentIsNull, field.Name)
		}
	}
	return nil
}

// javaNullable 错误文案里 Long 参数为 null 时 Java 输出 null。
func javaNullable(id *int64) any {
	if id == nil {
		return "null"
	}
	return *id
}

// UpdateCodegen CodegenServiceImpl#updateCodegen：表不存在报错；子表模板时校验主表与关联字段；再按 updateById
// （null 字段不更新）更新表与各字段。字段不校验是否属于该表，编号为 null 的字段不更新。
func (s *Service) UpdateCodegen(ctx context.Context, operator *int64, req *CodegenUpdateReqVO) error {
	return s.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		table := req.Table
		found, err := selectTable(ctx, tx, table.ID)
		if err != nil {
			return err
		}
		if found == nil {
			return exception.New(enums.CodegenTableNotExists)
		}
		if *table.TemplateType == enums.CodegenTemplateTypeSub {
			master, err := selectTable(ctx, tx, table.MasterTableID)
			if err != nil {
				return err
			}
			if master == nil {
				return exception.New(enums.CodegenMasterTableNotExists, javaNullable(table.MasterTableID))
			}
			matched := false
			for _, column := range req.Columns {
				if column == nil || column.ID == nil {
					// anyMatch 用的是请求里的原列表：null 成员或 null 编号上 column.getId().equals(...) NPE
					return errors.New("子表关联字段校验时字段或其编号为 null")
				}
				if table.SubJoinColumnID != nil && *column.ID == *table.SubJoinColumnID {
					matched = true
					break
				}
			}
			if !matched {
				return exception.New(enums.CodegenSubColumnNotExists, javaNullable(table.SubJoinColumnID))
			}
		}
		if _, err := fwdb.Updates(tables(ctx, tx).Where("id = ?", *table.ID), table.values(), operator); err != nil {
			return err
		}
		for _, column := range req.Columns {
			// BeanUtils.toBean(List) 经 CollectionUtils.convertList 滤掉 null 成员
			if column == nil || column.ID == nil {
				continue
			}
			if _, err := fwdb.Updates(columns(ctx, tx).Where("id = ?", *column.ID), column.values(), operator); err != nil {
				return err
			}
		}
		return nil
	})
}

// SyncCodegenFromDB CodegenServiceImpl#syncCodegenFromDB：按库里的字段重建发生变化的字段。比较排序时库字段从 0 起、
// 已导入字段从 1 起，所以已有字段每次都判为修改（全部删除后按库重建），与 Java 相同。
func (s *Service) SyncCodegenFromDB(ctx context.Context, operator *int64, tableID int64) error {
	table, err := selectTable(ctx, s.db, &tableID)
	if err != nil {
		return err
	}
	if table == nil {
		return exception.New(enums.CodegenTableNotExists)
	}
	var info *dbTableInfo
	if err := s.withReader(ctx, table.DataSourceConfigID, func(reader metaReader) (err error) {
		info, err = reader.getTable(ctx, table.TableName)
		return err
	}); err != nil {
		return err
	}
	if err := validateTableInfo(info); err != nil {
		return err
	}
	return s.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		existing, err := selectColumns(ctx, tx, tableID)
		if err != nil {
			return err
		}
		byName := map[string]*model.CodegenColumn{}
		for i := range existing {
			if _, ok := byName[existing[i].ColumnName]; !ok { // convertMap 重复键保留第一个
				byName[existing[i].ColumnName] = &existing[i]
			}
		}
		modified := map[string]bool{}
		dbNames := map[string]bool{}
		for index, field := range info.Fields {
			dbNames[field.Name] = true
			column := byName[field.Name]
			if column == nil {
				continue
			}
			same := field.JDBCType == column.DataType && field.Nullable == bool(column.Nullable) &&
				field.KeyFlag == bool(column.PrimaryKey) && field.Comment == column.ColumnComment
			if !same || int(column.OrdinalPosition) != index {
				modified[field.Name] = true
			}
		}
		var deleteIDs []int64
		for _, column := range existing {
			if !dbNames[column.ColumnName] || modified[column.ColumnName] {
				deleteIDs = append(deleteIDs, column.ID)
			}
		}
		var added []dbField
		for _, field := range info.Fields {
			if _, ok := byName[field.Name]; ok && !modified[field.Name] {
				continue
			}
			added = append(added, field)
		}
		if len(added) == 0 && len(deleteIDs) == 0 {
			return exception.New(enums.CodegenSyncNoneChange)
		}
		if err := insertColumns(ctx, tx, operator, buildColumns(tableID, added)); err != nil {
			return err
		}
		if len(deleteIDs) > 0 {
			if _, err := fwdb.MarkDeletedBy(columns(ctx, tx).Where("id IN ?", deleteIDs), model.TableCodegenColumn, operator); err != nil {
				return err
			}
		}
		return nil
	})
}

// DeleteCodegen CodegenServiceImpl#deleteCodegen：表定义 deleteById（写 updater、update_time），字段按 table_id
// 条件删除（MyBatis Plus delete(wrapper) 的逻辑删除只改 deleted）。
func (s *Service) DeleteCodegen(ctx context.Context, operator *int64, tableID int64) error {
	return s.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		table, err := selectTable(ctx, tx, &tableID)
		if err != nil {
			return err
		}
		if table == nil {
			return exception.New(enums.CodegenTableNotExists)
		}
		if _, err := fwdb.MarkDeletedBy(tables(ctx, tx).Where("id = ?", tableID), model.TableCodegenTable, operator); err != nil {
			return err
		}
		_, err = fwdb.MarkDeleted(columns(ctx, tx).Where("table_id = ?", tableID), model.TableCodegenColumn)
		return err
	})
}

// errDeleteListEmpty 批量删除的编号集合为空：deleteByIds 不执行，随后按 table_id IN () 删除字段的 SQL 语法错误。
var errDeleteListEmpty = errors.New("代码生成批量删除的编号集合为空，删除字段时生成的 IN () 语法错误")

// DeleteCodegenList CodegenServiceImpl#deleteCodegenList：不校验是否存在；表定义 deleteByIds，字段按 table_id IN 删除。
// null 成员匹配不到行；空集合（`tableIds=`）按系统异常。
func (s *Service) DeleteCodegenList(ctx context.Context, operator *int64, ids web.LongList) error {
	if ids.Empty() {
		return errDeleteListEmpty
	}
	if len(ids.Values) == 0 {
		return nil // 只有 null 成员：两条 SQL 都匹配不到行
	}
	return s.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		if _, err := fwdb.MarkDeletedBy(tables(ctx, tx).Where("id IN ?", ids.Values), model.TableCodegenTable, operator); err != nil {
			return err
		}
		_, err := fwdb.MarkDeleted(columns(ctx, tx).Where("table_id IN ?", ids.Values), model.TableCodegenColumn)
		return err
	})
}

// GetCodegenTableList CodegenTableMapper#selectListByDataSourceConfigId（没有排序条件）。
func (s *Service) GetCodegenTableList(ctx context.Context, dataSourceConfigID int64) ([]model.CodegenTable, error) {
	var rows []model.CodegenTable
	err := tables(ctx, s.db).Where("data_source_config_id = ?", dataSourceConfigID).Find(&rows).Error
	return rows, err
}

// GetCodegenTablePage CodegenTableMapper#selectPage：表名、表描述、类名模糊匹配，创建时间区间，按更新时间倒序。
func (s *Service) GetCodegenTablePage(ctx context.Context, req *CodegenTablePageReqVO) (web.PageResult[CodegenTableRespVO], error) {
	var rows []model.CodegenTable
	total, err := web.Paginate(func() *gorm.DB {
		q := fwdb.LikeIfPresent(tables(ctx, s.db), "table_name", req.TableName)
		q = fwdb.LikeIfPresent(q, "table_comment", req.TableComment)
		q = fwdb.LikeIfPresent(q, "class_name", req.ClassName)
		return fwdb.BetweenIfPresent(q, "create_time", req.CreateTime[0], req.CreateTime[1])
	}, "update_time DESC", req.Page, &rows)
	if err != nil {
		return web.PageResult[CodegenTableRespVO]{}, err
	}
	return web.MapPage(total, rows, tableRespOf), nil
}

// GetCodegenTable CodegenTableMapper#selectById。
func (s *Service) GetCodegenTable(ctx context.Context, id int64) (*model.CodegenTable, error) {
	return selectTable(ctx, s.db, &id)
}

// GetCodegenColumnList CodegenColumnMapper#selectListByTableId。
func (s *Service) GetCodegenColumnList(ctx context.Context, tableID int64) ([]model.CodegenColumn, error) {
	return selectColumns(ctx, s.db, tableID)
}

// GenerationCodes CodegenServiceImpl#generationCodes：校验表与字段存在、主表的子表与关联字段，取数据源的数据库类型，
// 再生成代码（engine.go）。数据源不存在时 Java 取 getUrl 空指针，按系统异常。首版不支持的前端与模板类型在这些
// 校验之后返回「功能未实现」。
func (s *Service) GenerationCodes(ctx context.Context, tableID int64) ([]genFile, error) {
	table, err := selectTable(ctx, s.db, &tableID)
	if err != nil {
		return nil, err
	}
	if table == nil {
		return nil, exception.New(enums.CodegenTableNotExists)
	}
	columnList, err := selectColumns(ctx, s.db, tableID)
	if err != nil {
		return nil, err
	}
	if len(columnList) == 0 {
		return nil, exception.New(enums.CodegenColumnNotExists)
	}
	var subTables []model.CodegenTable
	var subColumnsList [][]model.CodegenColumn
	if isMasterTemplate(table.TemplateType) {
		if err := tables(ctx, s.db).Where("template_type = ? AND master_table_id = ?", enums.CodegenTemplateTypeSub, tableID).
			Order("id").Find(&subTables).Error; err != nil {
			return nil, err
		}
		if len(subTables) == 0 {
			return nil, exception.New(enums.CodegenMasterGenerationFailNoSub)
		}
		for _, sub := range subTables {
			subColumns, err := selectColumns(ctx, s.db, sub.ID)
			if err != nil {
				return nil, err
			}
			found := false
			for _, column := range subColumns {
				found = found || (sub.SubJoinColumnID != nil && column.ID == *sub.SubJoinColumnID)
			}
			if !found {
				return nil, exception.New(enums.CodegenSubColumnNotExists, sub.ID)
			}
			subColumnsList = append(subColumnsList, subColumns)
		}
	}
	config, err := s.dataSources.GetDataSourceConfig(ctx, table.DataSourceConfigID)
	if err != nil {
		return nil, err
	}
	if config == nil {
		return nil, fmt.Errorf("数据源(%d) 不存在，无法取数据库类型", table.DataSourceConfigID)
	}
	if len(subTables) > 0 {
		if err := validateMasterSymbols(*table, columnList, subTables); err != nil {
			return nil, err
		}
	}
	files, err := executeWithSubs(dbTypeOfURL(config.URL), *table, columnList, subTables, subColumnsList)
	if errors.Is(err, errUnsupportedTemplate) {
		return nil, exception.New(exception.NotImplemented)
	}
	return files, err
}

// validateMasterSymbols CodegenEngine#initBindingMap 对主子表的命名检查：子表规范化类名与主表、其它子表重复（013）；
// MASTER_NORMAL、MASTER_INNER 时子表属性名与主表字段重复（014）。
func validateMasterSymbols(table model.CodegenTable, columnList []model.CodegenColumn, subTables []model.CodegenTable) error {
	simpleClassName := table.ClassName
	if !equalsIgnoreCase(table.ClassName, table.ModuleName) {
		simpleClassName = removePrefix(table.ClassName, upperFirst(table.ModuleName))
	}
	symbols := map[string]bool{simpleClassName: true}
	merge := table.TemplateType == enums.CodegenTemplateTypeMasterNormal || table.TemplateType == enums.CodegenTemplateTypeMasterInner
	fields := map[string]bool{}
	if merge {
		for _, column := range columnList {
			fields[column.JavaField] = true
		}
	}
	for _, sub := range subTables {
		name := removePrefix(sub.ClassName, upperFirst(sub.ModuleName))
		if symbols[name] {
			return exception.New(enums.CodegenMasterTableNameDuplicate, name)
		}
		symbols[name] = true
		field := lowerFirst(name)
		if sub.SubJoinMany != nil && bool(*sub.SubJoinMany) {
			field += "s"
		}
		if merge {
			if fields[field] {
				return exception.New(enums.CodegenMasterTableFieldDuplicate, field)
			}
			fields[field] = true
		}
	}
	return nil
}
