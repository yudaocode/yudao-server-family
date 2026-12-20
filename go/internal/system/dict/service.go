// Package dict 字典类型与字典数据，对应 Java DictTypeController、DictDataController、DictTypeServiceImpl、
// DictDataServiceImpl。
//
// system_dict_type、system_dict_data 是 @TenantIgnore 的表，不按租户过滤。
// 与 Java 的差异：Java 的 DictFrameworkUtils 把字典数据在本进程缓存 1 分钟（@InDict 校验、字典标签解析用），
// 这里每次查库，字典变更立即生效。
package dict

import (
	"context"
	"fmt"
	"sort"
	"strings"
	"time"

	"gorm.io/gorm"

	commonenums "yudao-server-family/go/internal/framework/common/enums"
	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/enums"
	"yudao-server-family/go/internal/system/model"
)

// Service 字典服务。
type Service struct {
	db *gorm.DB
}

// NewService 构造字典服务。
func NewService(gdb *gorm.DB) *Service {
	return &Service{db: gdb}
}

func typeQuery(ctx context.Context, gdb *gorm.DB) *gorm.DB {
	return db.NotDeleted(gdb.WithContext(ctx).Table(model.TableDictType), model.TableDictType)
}

func dataQuery(ctx context.Context, gdb *gorm.DB) *gorm.DB {
	return db.NotDeleted(gdb.WithContext(ctx).Table(model.TableDictData), model.TableDictData)
}

// firstType 对应 Java 的 selectById 与按非主键条件的 selectOne：多于一行时返回 db.ErrTooManyResults（按系统异常）。
func firstType(q *gorm.DB) (*model.DictType, error) {
	return db.SelectOne[model.DictType](q)
}

// firstData 对应 Java 的 selectById 与按非主键条件的 selectOne：多于一行时返回 db.ErrTooManyResults（按系统异常）。
func firstData(q *gorm.DB) (*model.DictData, error) {
	return db.SelectOne[model.DictData](q)
}

// ---------- 字典类型 ----------

// GetDictTypePage DictTypeMapper#selectPage。
func (s *Service) GetDictTypePage(ctx context.Context, req *DictTypePageReqVO) (web.PageResult[DictTypeRespVO], error) {
	var rows []model.DictType
	total, err := web.Paginate(func() *gorm.DB {
		q := db.LikeIfPresent(typeQuery(ctx, s.db), "name", req.Name)
		q = db.LikeIfPresent(q, "type", req.Type)
		q = db.EqIfPresent(q, "status", req.Status)
		return db.BetweenIfPresent(q, "create_time", req.CreateTime[0], req.CreateTime[1])
	}, "id DESC", req.Page, &rows)
	if err != nil {
		return web.PageResult[DictTypeRespVO]{}, err
	}
	return web.MapPage(total, rows, typeRespOf), nil
}

// GetDictType DictTypeServiceImpl#getDictType(id)。
func (s *Service) GetDictType(ctx context.Context, id int64) (*model.DictType, error) {
	return firstType(typeQuery(ctx, s.db).Where("id = ?", id))
}

// GetDictTypeByType DictTypeServiceImpl#getDictType(type)。
func (s *Service) GetDictTypeByType(ctx context.Context, dictType string) (*model.DictType, error) {
	return firstType(typeQuery(ctx, s.db).Where("type = ?", dictType))
}

// GetDictTypeList DictTypeServiceImpl#getDictTypeList：全部字典类型（不看状态）。
func (s *Service) GetDictTypeList(ctx context.Context) ([]model.DictType, error) {
	var rows []model.DictType
	err := typeQuery(ctx, s.db).Order("id").Find(&rows).Error
	return rows, err
}

// emptyTime LocalDateTimeUtils.EMPTY：1970-01-01 00:00:00（服务端时区）。
func emptyTime() time.Time {
	return time.Date(1970, 1, 1, 0, 0, 0, 0, web.TimeZone())
}

// CreateDictType DictTypeServiceImpl#createDictType：deleted_time 写 1970-01-01（唯一索引含 deleted_time）。
func (s *Service) CreateDictType(ctx context.Context, operator *int64, req *DictTypeSaveReqVO) (int64, error) {
	if err := s.validateDictTypeNameUnique(ctx, nil, *req.Name); err != nil {
		return 0, err
	}
	if err := s.validateDictTypeUnique(ctx, nil, *req.Type); err != nil {
		return 0, err
	}
	empty := emptyTime()
	row := &model.DictType{ID: db.AutoID(req.ID), Name: *req.Name, Type: *req.Type, Status: int(*req.Status), Remark: req.Remark, DeletedTime: &empty}
	if err := db.InsertRow(s.db.WithContext(ctx), model.TableDictType, row, operator); err != nil {
		return 0, err
	}
	if err := db.CheckGeneratedKey(row.ID); err != nil {
		return 0, err
	}
	return row.ID, nil
}

// UpdateDictType DictTypeServiceImpl#updateDictType。
func (s *Service) UpdateDictType(ctx context.Context, operator *int64, req *DictTypeSaveReqVO) error {
	if req.ID != nil {
		found, err := s.GetDictType(ctx, *req.ID)
		if err != nil {
			return err
		}
		if found == nil {
			return exception.New(enums.DictTypeNotExists)
		}
	}
	if err := s.validateDictTypeNameUnique(ctx, req.ID, *req.Name); err != nil {
		return err
	}
	if err := s.validateDictTypeUnique(ctx, req.ID, *req.Type); err != nil {
		return err
	}
	if req.ID == nil {
		return nil
	}
	values := map[string]any{"name": *req.Name, "type": *req.Type, "status": *req.Status}
	db.SetIfNotNil(values, "remark", req.Remark)
	_, err := db.Updates(typeQuery(ctx, s.db).Where("id = ?", *req.ID), values, operator)
	return err
}

// updateToDelete DictTypeMapper#updateToDelete 的原生 SQL：不带逻辑删除条件，也不填 updater。
func (s *Service) updateToDelete(ctx context.Context, id int64, now time.Time) error {
	return s.db.WithContext(ctx).Exec("UPDATE "+model.TableDictType+" SET deleted = 1, deleted_time = ? WHERE id = ?", now, id).Error
}

// DeleteDictType DictTypeServiceImpl#deleteDictType。
func (s *Service) DeleteDictType(ctx context.Context, id int64) error {
	found, err := s.GetDictType(ctx, id)
	if err != nil {
		return err
	}
	if found == nil {
		return exception.New(enums.DictTypeNotExists)
	}
	count, err := s.countDictDataByType(ctx, found.Type)
	if err != nil {
		return err
	}
	if count > 0 {
		return exception.New(enums.DictTypeHasChildren)
	}
	return s.updateToDelete(ctx, id, time.Now())
}

// DeleteDictTypeList DictTypeServiceImpl#deleteDictTypeList：存在的类型有字典数据时拒绝；之后对每个编号执行原生删除。
func (s *Service) DeleteDictTypeList(ctx context.Context, ids []int64) error {
	var types []model.DictType
	if err := typeQuery(ctx, s.db).Where("id IN ?", ids).Order("id").Find(&types).Error; err != nil {
		return err
	}
	for _, item := range types {
		count, err := s.countDictDataByType(ctx, item.Type)
		if err != nil {
			return err
		}
		if count > 0 {
			return exception.New(enums.DictTypeHasChildren)
		}
	}
	now := time.Now()
	for _, id := range ids {
		if err := s.updateToDelete(ctx, id, now); err != nil {
			return err
		}
	}
	return nil
}

func (s *Service) validateDictTypeNameUnique(ctx context.Context, id *int64, name string) error {
	found, err := firstType(typeQuery(ctx, s.db).Where("name = ?", name))
	if err != nil || found == nil {
		return err
	}
	if id == nil || found.ID != *id {
		return exception.New(enums.DictTypeNameDuplicate)
	}
	return nil
}

func (s *Service) validateDictTypeUnique(ctx context.Context, id *int64, dictType string) error {
	if dictType == "" {
		return nil
	}
	found, err := s.GetDictTypeByType(ctx, dictType)
	if err != nil || found == nil {
		return err
	}
	if id == nil || found.ID != *id {
		return exception.New(enums.DictTypeTypeDuplicate)
	}
	return nil
}

// ---------- 字典数据 ----------

func (s *Service) countDictDataByType(ctx context.Context, dictType string) (int64, error) {
	var count int64
	err := dataQuery(ctx, s.db).Where("dict_type = ?", dictType).Count(&count).Error
	return count, err
}

// GetDictDataList DictDataServiceImpl#getDictDataList(status, dictType)：按字典类型、sort 排序。
func (s *Service) GetDictDataList(ctx context.Context, status *int, dictType *string) ([]model.DictData, error) {
	var rows []model.DictData
	q := db.EqIfPresent(dataQuery(ctx, s.db), "status", status)
	q = db.EqIfPresent(q, "dict_type", dictType)
	if err := q.Order("id").Find(&rows).Error; err != nil {
		return nil, err
	}
	sort.SliceStable(rows, func(i, j int) bool {
		if rows[i].DictType != rows[j].DictType {
			return rows[i].DictType < rows[j].DictType
		}
		return rows[i].Sort < rows[j].Sort
	})
	return rows, nil
}

// GetDictDataListByDictType DictDataServiceImpl#getDictDataListByDictType：该类型全部状态的数据，按 sort 排序。
func (s *Service) GetDictDataListByDictType(ctx context.Context, dictType string) ([]model.DictData, error) {
	return dictDataListByDictType(ctx, s.db, dictType)
}

func dictDataListByDictType(ctx context.Context, gdb *gorm.DB, dictType string) ([]model.DictData, error) {
	var rows []model.DictData
	if err := dataQuery(ctx, gdb).Where("dict_type = ?", dictType).Order("id").Find(&rows).Error; err != nil {
		return nil, err
	}
	sort.SliceStable(rows, func(i, j int) bool { return rows[i].Sort < rows[j].Sort })
	return rows, nil
}

// GetDictDataPage DictDataMapper#selectPage：按 dict_type、sort 倒序。
func (s *Service) GetDictDataPage(ctx context.Context, req *DictDataPageReqVO) (web.PageResult[DictDataRespVO], error) {
	var rows []model.DictData
	total, err := web.Paginate(func() *gorm.DB {
		q := db.LikeIfPresent(dataQuery(ctx, s.db), "label", req.Label)
		q = db.EqIfPresent(q, "dict_type", req.DictType)
		return db.EqIfPresent(q, "status", req.Status)
	}, "dict_type DESC, sort DESC", req.Page, &rows)
	if err != nil {
		return web.PageResult[DictDataRespVO]{}, err
	}
	return web.MapPage(total, rows, dataRespOf), nil
}

// GetDictData DictDataServiceImpl#getDictData(id)。
func (s *Service) GetDictData(ctx context.Context, id int64) (*model.DictData, error) {
	return firstData(dataQuery(ctx, s.db).Where("id = ?", id))
}

// CreateDictData DictDataServiceImpl#createDictData。
func (s *Service) CreateDictData(ctx context.Context, operator *int64, req *DictDataSaveReqVO) (int64, error) {
	if err := s.validateDictTypeExists(ctx, *req.DictType); err != nil {
		return 0, err
	}
	if err := s.validateDictDataValueUnique(ctx, nil, *req.DictType, *req.Value); err != nil {
		return 0, err
	}
	row := &model.DictData{
		ID: db.AutoID(req.ID), Sort: int(*req.Sort), Label: *req.Label, Value: *req.Value, DictType: *req.DictType, Status: int(*req.Status),
		ColorType: req.ColorType, CSSClass: req.CSSClass, Remark: req.Remark,
	}
	if err := db.InsertRow(s.db.WithContext(ctx), model.TableDictData, row, operator); err != nil {
		return 0, err
	}
	if err := db.CheckGeneratedKey(row.ID); err != nil {
		return 0, err
	}
	return row.ID, nil
}

// UpdateDictData DictDataServiceImpl#updateDictData：css_class 是 FieldStrategy.ALWAYS，为 null 时也写入。
func (s *Service) UpdateDictData(ctx context.Context, operator *int64, req *DictDataSaveReqVO) error {
	if req.ID != nil {
		found, err := s.GetDictData(ctx, *req.ID)
		if err != nil {
			return err
		}
		if found == nil {
			return exception.New(enums.DictDataNotExists)
		}
	}
	if err := s.validateDictTypeExists(ctx, *req.DictType); err != nil {
		return err
	}
	if err := s.validateDictDataValueUnique(ctx, req.ID, *req.DictType, *req.Value); err != nil {
		return err
	}
	if req.ID == nil {
		return nil
	}
	values := map[string]any{
		"sort": *req.Sort, "label": *req.Label, "value": *req.Value, "dict_type": *req.DictType,
		"status": *req.Status, "css_class": req.CSSClass,
	}
	db.SetIfNotNil(values, "color_type", req.ColorType)
	db.SetIfNotNil(values, "remark", req.Remark)
	_, err := db.Updates(dataQuery(ctx, s.db).Where("id = ?", *req.ID), values, operator)
	return err
}

// DeleteDictData DictDataServiceImpl#deleteDictData。
func (s *Service) DeleteDictData(ctx context.Context, id int64, operator *int64) error {
	found, err := s.GetDictData(ctx, id)
	if err != nil {
		return err
	}
	if found == nil {
		return exception.New(enums.DictDataNotExists)
	}
	_, err = db.MarkDeletedBy(dataQuery(ctx, s.db).Where("id = ?", id), model.TableDictData, operator)
	return err
}

// DeleteDictDataList DictDataServiceImpl#deleteDictDataList：不校验是否存在。
func (s *Service) DeleteDictDataList(ctx context.Context, ids []int64, operator *int64) error {
	_, err := db.MarkDeletedBy(dataQuery(ctx, s.db).Where("id IN ?", ids), model.TableDictData, operator)
	return err
}

func (s *Service) validateDictDataValueUnique(ctx context.Context, id *int64, dictType, value string) error {
	found, err := firstData(dataQuery(ctx, s.db).Where("dict_type = ? AND value = ?", dictType, value))
	if err != nil || found == nil {
		return err
	}
	if id == nil || found.ID != *id {
		return exception.New(enums.DictDataValueDuplicate)
	}
	return nil
}

func (s *Service) validateDictTypeExists(ctx context.Context, dictType string) error {
	found, err := s.GetDictTypeByType(ctx, dictType)
	if err != nil {
		return err
	}
	if found == nil {
		return exception.New(enums.DictTypeNotExists)
	}
	if found.Status != commonenums.StatusEnable {
		return exception.New(enums.DictTypeNotEnable)
	}
	return nil
}

// ---------- 供其它模块使用（DictFrameworkUtils，不缓存） ----------

// ValidateInDict `@InDict(type)` 校验：值为 nil 时通过；与该类型任一字典值忽略大小写相等时通过；否则返回
// 「请求参数不正确:必须在指定范围 [v1, v2]」（message 可覆盖默认文案，其中的 {value} 换成值列表）。
func (s *Service) ValidateInDict(ctx context.Context, dictType string, value *int32, message string) error {
	if value == nil {
		return nil
	}
	rows, err := s.GetDictDataListByDictType(ctx, dictType)
	if err != nil {
		return err
	}
	values := make([]string, 0, len(rows))
	text := fmt.Sprint(*value)
	for _, row := range rows {
		if strings.EqualFold(row.Value, text) {
			return nil
		}
		values = append(values, row.Value)
	}
	if message == "" {
		message = "必须在指定范围 {value}"
	}
	return exception.InvalidParam(strings.ReplaceAll(message, "{value}", "["+strings.Join(values, ", ")+"]"))
}

// ParseDictDataLabel DictFrameworkUtils#parseDictDataLabel：找不到时 ok 为 false（Java 返回 null）。gdb 是调用方
// 正在使用的连接（事务里传 tx，避免事务占着连接时再从池里取第二个连接）。
func (s *Service) ParseDictDataLabel(ctx context.Context, gdb *gorm.DB, dictType, value string) (label string, ok bool, err error) {
	rows, err := dictDataListByDictType(ctx, gdb, dictType)
	if err != nil {
		return "", false, err
	}
	for _, row := range rows {
		if row.Value == value {
			return row.Label, true, nil
		}
	}
	return "", false, nil
}
