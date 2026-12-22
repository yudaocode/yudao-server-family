// Package datasource 数据源配置，对应 Java DataSourceConfigController、DataSourceConfigServiceImpl、DataSourceConfigMapper。
//
// infra_data_source_config 的 DataSourceConfigDO 标注 @TenantIgnore，表没有 tenant_id。密码按 EncryptTypeHandler
// 加密存储（framework/db.Encryptor），读取时解密，响应不含密码。编号 0 是本服务连接的主库，不落库。保存的配置只用于
// 展示与代码生成选择，本服务不会切换到这些数据源。
package datasource

import (
	"context"
	"database/sql"
	"fmt"
	"net/url"
	"strconv"
	"strings"

	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/common/exception"
	fwdb "yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/infra/enums"
	"yudao-server-family/go/internal/infra/model"
)

// IDMaster 主库的编号（DataSourceConfigDO.ID_MASTER）。
const IDMaster int64 = 0

// masterName 主库名（spring.datasource.dynamic.primary 的默认值）。
const masterName = "master"

// DataSourceConfig 解密后的数据源配置。主库没有密码与创建时间（Password 为空串、Row 为 nil）。
type DataSourceConfig struct {
	Row      *model.DataSourceConfig
	ID       int64
	Name     string
	URL      string
	Username string
	Password *string
}

// Service 数据源配置服务。
type Service struct {
	db        *gorm.DB
	encryptor *fwdb.Encryptor
	master    *DataSourceConfig
}

// NewService 构造数据源配置服务。masterURL 是本服务的 YUDAO_DATABASE_URL，转成 JDBC 形式作为编号 0 的主库展示；
// 不是 mysql://、postgres://（postgresql://）、sqlserver:// 或解析失败时主库为 nil（列表不含主库）。
func NewService(gdb *gorm.DB, encryptor *fwdb.Encryptor, masterURL string) *Service {
	return &Service{db: gdb, encryptor: encryptor, master: masterConfig(masterURL)}
}

// masterParams 主库展示时保留的连接参数（不含证书、密钥路径等），其余参数与密码不展示。
var masterParams = []string{"ssl-mode", "sslmode", "charset", "collation", "timezone", "application_name", "encrypt"}

// masterConfig 本服务的 `mysql://用户:密码@主机:端口/库名?参数` 转成 `jdbc:mysql://主机:端口/库名[?白名单参数]` 与用户名，
// `postgres://` 同样转成 `jdbc:postgresql://…`，`sqlserver://` 转成 `jdbc:sqlserver://主机:端口;databaseName=库名[;参数]`。
// Java 展示 spring.datasource.dynamic 主库的原始 JDBC 地址与用户名。
func masterConfig(raw string) *DataSourceConfig {
	parsed, err := url.Parse(raw)
	if err != nil || parsed.Host == "" {
		return nil
	}
	var jdbc string
	first, separator := "?", "&"
	switch parsed.Scheme {
	case "mysql":
		jdbc = "jdbc:mysql://" + parsed.Host + parsed.EscapedPath()
	case "postgres", "postgresql":
		jdbc = "jdbc:postgresql://" + parsed.Host + parsed.EscapedPath()
	case "sqlserver":
		jdbc = "jdbc:sqlserver://" + parsed.Host + ";databaseName=" + strings.TrimPrefix(parsed.Path, "/")
		first, separator = ";", ";"
	default:
		return nil
	}
	query := parsed.Query()
	var kept []string
	for _, key := range masterParams {
		for _, value := range query[key] {
			kept = append(kept, key+"="+url.QueryEscape(value))
		}
	}
	if len(kept) > 0 {
		jdbc += first + strings.Join(kept, separator)
	}
	return &DataSourceConfig{ID: IDMaster, Name: masterName, URL: jdbc, Username: parsed.User.Username()}
}

func query(ctx context.Context, gdb *gorm.DB) *gorm.DB {
	return fwdb.NotDeleted(gdb.WithContext(ctx).Table(model.TableDataSourceConfig), model.TableDataSourceConfig)
}

// decrypt EncryptTypeHandler#getNullableResult：读到的密码解密，NULL 仍为 null；密文不合法时报错（系统异常）。
func (s *Service) decrypt(row model.DataSourceConfig) (*DataSourceConfig, error) {
	config := &DataSourceConfig{Row: &row, ID: row.ID, Name: row.Name, URL: row.URL, Username: row.Username}
	if row.Password != nil {
		plain, err := s.encryptor.DecryptStr(*row.Password)
		if err != nil {
			return nil, err
		}
		config.Password = &plain
	}
	return config, nil
}

func (s *Service) selectByID(ctx context.Context, id int64) (*DataSourceConfig, error) {
	var rows []model.DataSourceConfig
	if err := query(ctx, s.db).Where("id = ?", id).Limit(1).Find(&rows).Error; err != nil || len(rows) == 0 {
		return nil, err
	}
	return s.decrypt(rows[0])
}

// CreateDataSourceConfig DataSourceConfigServiceImpl#createDataSourceConfig：先校验能连上再插入。请求里带 id 时照写
// （BeanUtils.toBean 同名映射，自增主键非 null 时写入该列），为 null 或 0 时自增。
func (s *Service) CreateDataSourceConfig(ctx context.Context, operator *int64, req *DataSourceConfigSaveReqVO) (int64, error) {
	if err := validateConnectionOK(ctx, req); err != nil {
		return 0, err
	}
	password := s.encryptor.EncryptBase64(*req.Password)
	row := &model.DataSourceConfig{
		ID: explicitID(req.ID), Name: *req.Name, URL: *req.URL, Username: *req.Username, Password: &password,
	}
	if err := fwdb.InsertRow(s.db.WithContext(ctx), model.TableDataSourceConfig, row, operator); err != nil {
		return 0, err
	}
	return row.ID, nil
}

// UpdateDataSourceConfig DataSourceConfigServiceImpl#updateDataSourceConfig：先校验存在（id 为 null 时同样不存在），
// 再校验能连上，四个字段都非 null，全部写入。
func (s *Service) UpdateDataSourceConfig(ctx context.Context, operator *int64, req *DataSourceConfigSaveReqVO) error {
	if err := s.validateDataSourceConfigExists(ctx, req.ID); err != nil {
		return err
	}
	if err := validateConnectionOK(ctx, req); err != nil {
		return err
	}
	values := map[string]any{
		"name": *req.Name, "url": *req.URL, "username": *req.Username, "password": s.encryptor.EncryptBase64(*req.Password),
	}
	_, err := fwdb.Updates(query(ctx, s.db).Where("id = ?", *req.ID), values, operator)
	return err
}

// DeleteDataSourceConfig DataSourceConfigServiceImpl#deleteDataSourceConfig（deleteById 同时写 updater、update_time）。
func (s *Service) DeleteDataSourceConfig(ctx context.Context, operator *int64, id int64) error {
	if err := s.validateDataSourceConfigExists(ctx, &id); err != nil {
		return err
	}
	_, err := fwdb.MarkDeletedBy(query(ctx, s.db).Where("id = ?", id), model.TableDataSourceConfig, operator)
	return err
}

// DeleteDataSourceConfigList DataSourceConfigServiceImpl#deleteDataSourceConfigList：直接 deleteByIds，不存在的编号与
// null 成员匹配不到行，空集合不执行。
func (s *Service) DeleteDataSourceConfigList(ctx context.Context, operator *int64, ids []int64) error {
	if len(ids) == 0 {
		return nil
	}
	_, err := fwdb.MarkDeletedBy(query(ctx, s.db).Where("id IN ?", ids), model.TableDataSourceConfig, operator)
	return err
}

// GetDataSourceConfig DataSourceConfigServiceImpl#getDataSourceConfig：编号 0 为主库，其余从库里读（不存在为 nil）。
func (s *Service) GetDataSourceConfig(ctx context.Context, id int64) (*DataSourceConfig, error) {
	if id == IDMaster {
		return s.master, nil
	}
	return s.selectByID(ctx, id)
}

// GetDataSourceConfigList DataSourceConfigServiceImpl#getDataSourceConfigList：主库在前，其余按编号顺序。
func (s *Service) GetDataSourceConfigList(ctx context.Context) ([]*DataSourceConfig, error) {
	var rows []model.DataSourceConfig
	if err := query(ctx, s.db).Order("id").Find(&rows).Error; err != nil {
		return nil, err
	}
	var result []*DataSourceConfig
	if s.master != nil {
		result = append(result, s.master)
	}
	for _, row := range rows {
		config, err := s.decrypt(row)
		if err != nil {
			return nil, err
		}
		result = append(result, config)
	}
	return result, nil
}

// OpenDataSource 打开数据源的连接，供代码生成读取表结构（Java DatabaseTableServiceImpl 每次新建 JDBC 连接）。
// 配置不存在时按系统异常（hutool Assert.notNull 的 IllegalArgumentException）。主库复用本服务的连接池，返回的
// closeFn 不关闭它；其它数据源新建连接，用完由调用方 closeFn 关闭。
func (s *Service) OpenDataSource(ctx context.Context, id int64) (conn *sql.DB, dbType fwdb.DbType, closeFn func(), err error) {
	config, err := s.GetDataSourceConfig(ctx, id)
	if err != nil {
		return nil, "", nil, err
	}
	if config == nil {
		return nil, "", nil, fmt.Errorf("数据源(%d) 不存在！", id)
	}
	if id == IDMaster {
		conn, err = s.db.DB()
		if err != nil {
			return nil, "", nil, err
		}
		dbType = fwdb.DbTypeMySQL
		if fwdb.IsPostgres(s.db) {
			dbType = fwdb.DbTypePostgreSQL
		} else if fwdb.IsSQLServer(s.db) {
			dbType = fwdb.DbTypeSQLServer
		}
		return conn, dbType, func() {}, nil
	}
	password := ""
	if config.Password != nil {
		password = *config.Password
	}
	conn, dbType, err = OpenJDBC(ctx, config.URL, config.Username, password)
	if err != nil {
		return nil, "", nil, err
	}
	return conn, dbType, func() { _ = conn.Close() }, nil
}

func (s *Service) validateDataSourceConfigExists(ctx context.Context, id *int64) error {
	if id == nil {
		return exception.New(enums.DataSourceConfigNotExists)
	}
	found, err := s.selectByID(ctx, *id)
	if err != nil {
		return err
	}
	if found == nil {
		return exception.New(enums.DataSourceConfigNotExists)
	}
	return nil
}

func validateConnectionOK(ctx context.Context, req *DataSourceConfigSaveReqVO) error {
	if !isConnectionOK(ctx, *req.URL, *req.Username, *req.Password) {
		return exception.New(enums.DataSourceConfigNotOK)
	}
	return nil
}

func explicitID(id *int64) int64 {
	if id == nil {
		return 0
	}
	return *id
}

// String 便于日志：不含密码。
func (c *DataSourceConfig) String() string {
	return "DataSourceConfig{id=" + strconv.FormatInt(c.ID, 10) + ", name=" + c.Name + "}"
}
