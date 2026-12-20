// Package config 参数配置，对应 Java ConfigController、ConfigServiceImpl、ConfigMapper。
//
// infra_config 的 ConfigDO 标注 @TenantIgnore，表没有 tenant_id，所有租户共用同一份配置。
package config

import (
	"context"
	"fmt"

	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/infra/enums"
	"yudao-server-family/go/internal/infra/model"
)

// Service 参数配置服务。
type Service struct {
	db *gorm.DB
}

// NewService 构造参数配置服务。
func NewService(gdb *gorm.DB) *Service {
	return &Service{db: gdb}
}

func query(ctx context.Context, gdb *gorm.DB) *gorm.DB {
	return db.NotDeleted(gdb.WithContext(ctx).Table(model.TableConfig), model.TableConfig)
}

// firstOf 对应 Java 的 selectById 与按非主键条件的 selectOne：多于一行时返回 db.ErrTooManyResults（按系统异常）。
func firstOf(q *gorm.DB) (*model.Config, error) {
	return db.SelectOne[model.Config](q)
}

// CreateConfig ConfigServiceImpl#createConfig：新建的配置固定为自定义类型。请求里带 id 时照写（ConfigConvert 同名映射，
// MyBatis-Plus 自增主键非 null 时写入该列；主键冲突按系统异常），不带或为 0 时自增。
func (s *Service) CreateConfig(ctx context.Context, operator *int64, req *ConfigSaveReqVO) (int64, error) {
	if err := s.validateConfigKeyUnique(ctx, nil, *req.Key); err != nil {
		return 0, err
	}
	row := &model.Config{
		ID: explicitID(req.ID), Category: *req.Category, Type: enums.ConfigTypeCustom, Name: *req.Name, ConfigKey: *req.Key,
		Value: *req.Value, Visible: db.Bit(*req.Visible), Remark: req.Remark,
	}
	if err := db.InsertRow(s.db.WithContext(ctx), model.TableConfig, row, operator); err != nil {
		return 0, err
	}
	return row.ID, nil
}

// UpdateConfig ConfigServiceImpl#updateConfig：id 为 null 时跳过存在校验，updateById 也不更新任何行；
// 类型不随请求修改，remark 为 null 时不写。
func (s *Service) UpdateConfig(ctx context.Context, operator *int64, req *ConfigSaveReqVO) error {
	if _, err := s.validateConfigExists(ctx, req.ID); err != nil {
		return err
	}
	if err := s.validateConfigKeyUnique(ctx, req.ID, *req.Key); err != nil {
		return err
	}
	if req.ID == nil {
		return nil
	}
	values := map[string]any{
		"category": *req.Category, "name": *req.Name, "config_key": *req.Key, "value": *req.Value,
		"visible": db.Bit(*req.Visible),
	}
	db.SetIfNotNil(values, "remark", req.Remark)
	_, err := db.Updates(query(ctx, s.db).Where("id = ?", *req.ID), values, operator)
	return err
}

// DeleteConfig ConfigServiceImpl#deleteConfig：系统内置的配置不允许删除。
func (s *Service) DeleteConfig(ctx context.Context, id int64, operator *int64) error {
	found, err := s.validateConfigExists(ctx, &id)
	if err != nil {
		return err
	}
	if found.Type == enums.ConfigTypeSystem {
		return exception.New(enums.ConfigCanNotDeleteSystemType)
	}
	_, err = db.MarkDeletedBy(query(ctx, s.db).Where("id = ?", id), model.TableConfig, operator)
	return err
}

// DeleteConfigList ConfigServiceImpl#deleteConfigList：任一为系统内置时整体拒绝；不存在的编号忽略。
func (s *Service) DeleteConfigList(ctx context.Context, ids []int64, operator *int64) error {
	var rows []model.Config
	if err := query(ctx, s.db).Where("id IN ?", ids).Order("id").Find(&rows).Error; err != nil {
		return err
	}
	for _, row := range rows {
		if row.Type == enums.ConfigTypeSystem {
			return exception.New(enums.ConfigCanNotDeleteSystemType)
		}
	}
	_, err := db.MarkDeletedBy(query(ctx, s.db).Where("id IN ?", ids), model.TableConfig, operator)
	return err
}

// GetConfig ConfigServiceImpl#getConfig。
func (s *Service) GetConfig(ctx context.Context, id int64) (*model.Config, error) {
	return firstOf(query(ctx, s.db).Where("id = ?", id))
}

// GetConfigByKey ConfigMapper#selectByKey（MyBatis-Plus selectOne）：多于一行未删除的同 key 配置时
// 返回错误（Java TooManyResultsException，按系统异常处理）。
func (s *Service) GetConfigByKey(ctx context.Context, key string) (*model.Config, error) {
	var rows []model.Config
	if err := query(ctx, s.db).Where("config_key = ?", key).Order("id").Limit(2).Find(&rows).Error; err != nil {
		return nil, err
	}
	switch len(rows) {
	case 0:
		return nil, nil
	case 1:
		return &rows[0], nil
	default:
		return nil, fmt.Errorf("有多个未删除的参数配置 key %q", key)
	}
}

// GetConfigPage ConfigMapper#selectPage。
func (s *Service) GetConfigPage(ctx context.Context, req *ConfigPageReqVO) (web.PageResult[ConfigRespVO], error) {
	var rows []model.Config
	total, err := web.Paginate(func() *gorm.DB {
		q := db.LikeIfPresent(query(ctx, s.db), "name", req.Name)
		q = db.LikeIfPresent(q, "config_key", req.Key)
		q = db.EqIfPresent(q, "type", req.Type)
		return db.BetweenIfPresent(q, "create_time", req.CreateTime[0], req.CreateTime[1])
	}, "id DESC", req.Page, &rows)
	if err != nil {
		return web.PageResult[ConfigRespVO]{}, err
	}
	return web.MapPage(total, rows, RespOf), nil
}

func (s *Service) validateConfigExists(ctx context.Context, id *int64) (*model.Config, error) {
	if id == nil {
		return nil, nil
	}
	found, err := s.GetConfig(ctx, *id)
	if err != nil {
		return nil, err
	}
	if found == nil {
		return nil, exception.New(enums.ConfigNotExists)
	}
	return found, nil
}

// validateConfigKeyUnique ConfigServiceImpl#validateConfigKeyUnique：selectByKey 是 selectOne，同 key 多行按系统异常。
func (s *Service) validateConfigKeyUnique(ctx context.Context, id *int64, key string) error {
	found, err := firstOf(query(ctx, s.db).Where("config_key = ?", key))
	if err != nil || found == nil {
		return err
	}
	if id == nil || found.ID != *id {
		return exception.New(enums.ConfigKeyDuplicate)
	}
	return nil
}

// explicitID 请求里的 id：null 时为 0，由数据库自增（MySQL 对 0 同样自增）。
func explicitID(id *int64) int64 {
	if id == nil {
		return 0
	}
	return *id
}
