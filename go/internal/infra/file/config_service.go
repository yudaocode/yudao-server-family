// Package file 文件配置与文件，对应 Java FileConfigController、FileController、FileConfigServiceImpl、FileServiceImpl
// 与 framework/file。
//
// infra_file_config、infra_file、infra_file_content 的 DO 标注 @TenantIgnore，三张表没有 tenant_id，所有租户共用。
// 文件类型按内容与文件名识别，见子包 filetype（Tika 3.3.1 的移植）。
package file

import (
	"bytes"
	"context"
	_ "embed"
	"fmt"
	"sort"
	"strings"
	"sync"

	"github.com/google/uuid"
	"gorm.io/gorm"
	"gorm.io/gorm/clause"

	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/infra/enums"
	"yudao-server-family/go/internal/infra/model"
)

// testImage FileConfigServiceImpl#testFileConfig 上传的测试图片，取自 Java
// yudao-module-infra/src/main/resources/file/erweima.jpg（9be291b8，MIT）。
//
//go:embed assets/erweima.jpg
var testImage []byte

// ConfigService 文件配置服务。
//
// 配置每次查库，没有 Java Guava 缓存（10 秒刷新）的延迟（go/AGENTS.md 第 13 节）。clients 对应 FileClientFactoryImpl
// 的客户端 Map：本进程建过的客户端不移除，类型以首次创建时为准。
type ConfigService struct {
	db *gorm.DB

	mu      sync.Mutex
	clients map[int64]builtClient
}

// builtClient 建过的客户端：创建时的存储器，与最近一次读到的配置。
type builtClient struct {
	storage int
	config  ClientConfig
}

// NewConfigService 构造文件配置服务。
func NewConfigService(gdb *gorm.DB) *ConfigService {
	return &ConfigService{db: gdb, clients: map[int64]builtClient{}}
}

func configQuery(ctx context.Context, gdb *gorm.DB) *gorm.DB {
	return db.NotDeleted(gdb.WithContext(ctx).Table(model.TableFileConfig), model.TableFileConfig)
}

// CreateFileConfig FileConfigServiceImpl#createFileConfig：config 按 storage 的配置类解析并校验，新建的不是主配置。
// 请求里带 id 时照写（FileConfigConvert 同名映射；主键冲突按系统异常），不带或为 0 时自增。
func (s *ConfigService) CreateFileConfig(ctx context.Context, operator *int64, req *FileConfigSaveReqVO) (int64, error) {
	config, err := parseClientConfig(int(*req.Storage), req.Config)
	if err != nil {
		return 0, err
	}
	text, err := web.Marshal(config)
	if err != nil {
		return 0, err
	}
	var id int64
	if req.ID != nil {
		id = *req.ID
	}
	row := &model.FileConfig{ID: id, Name: *req.Name, Storage: int(*req.Storage), Remark: req.Remark, Master: false, Config: string(text)}
	if err := db.InsertRow(s.db.WithContext(ctx), model.TableFileConfig, row, operator); err != nil {
		return 0, err
	}
	return row.ID, nil
}

// UpdateFileConfig FileConfigServiceImpl#updateFileConfig：config 按库里原有的 storage 解析，但请求里的 storage 照样
// 写入（与 Java 一致）；master 不改，remark 为 null 时不写。
func (s *ConfigService) UpdateFileConfig(ctx context.Context, operator *int64, req *FileConfigSaveReqVO) error {
	found, err := s.validateFileConfigExists(ctx, req.ID)
	if err != nil {
		return err
	}
	config, err := parseClientConfig(found.Storage, req.Config)
	if err != nil {
		return err
	}
	text, err := web.Marshal(config)
	if err != nil {
		return err
	}
	values := map[string]any{"name": *req.Name, "storage": *req.Storage, "config": string(text)}
	db.SetIfNotNil(values, "remark", req.Remark)
	_, err = db.Updates(configQuery(ctx, s.db).Where("id = ?", found.ID), values, operator)
	return err
}

// lockConfigs 主配置的切换与删除共用的守卫：在事务里按编号顺序锁住全部未删除的配置行（SELECT … FOR UPDATE），
// 返回编号到行的映射。三个入口都先拿同一组锁，再在锁内判断目标是否存在、是否主配置，彼此串行，始终恰好留一条主配置。
// Java 在事务外判断（切换主配置时目标被并发删除会让所有配置都不是主配置，删除时目标被并发设为主配置会删掉主配置），
// 这里收紧（go/AGENTS.md 第 13 节）；校验的顺序与错误码不变。锁内只用 tx，单连接池下不会再等第二个连接。
func lockConfigs(ctx context.Context, tx *gorm.DB) (map[int64]model.FileConfig, error) {
	var rows []model.FileConfig
	if err := configQuery(ctx, tx).Select("id", "master", "config").Order("id").Clauses(clause.Locking{Strength: "UPDATE"}).
		Find(&rows).Error; err != nil {
		return nil, err
	}
	locked := make(map[int64]model.FileConfig, len(rows))
	for _, row := range rows {
		locked[row.ID] = row
	}
	return locked, nil
}

// UpdateFileConfigMaster FileConfigServiceImpl#updateFileConfigMaster（事务）：先把所有未删除的配置置为非主配置，
// 再把该配置置为主配置。目标在锁内判断存在（lockConfigs），不存在时整体回滚。
func (s *ConfigService) UpdateFileConfigMaster(ctx context.Context, operator *int64, id int64) error {
	if _, err := s.validateFileConfigExists(ctx, &id); err != nil {
		return err
	}
	return s.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		locked, err := lockConfigs(ctx, tx)
		if err != nil {
			return err
		}
		if _, ok := locked[id]; !ok {
			return exception.New(enums.FileConfigNotExists)
		}
		if _, err := db.Updates(configQuery(ctx, tx), map[string]any{"master": db.Bit(false)}, operator); err != nil {
			return err
		}
		_, err = db.Updates(configQuery(ctx, tx).Where("id = ?", id), map[string]any{"master": db.Bit(true)}, operator)
		return err
	}, db.ReadCommitted)
}

// DeleteFileConfig FileConfigServiceImpl#deleteFileConfig：主配置不允许删除。是否存在、是否主配置在锁内判断（lockConfigs）。
func (s *ConfigService) DeleteFileConfig(ctx context.Context, id int64, operator *int64) error {
	if _, err := s.validateFileConfigExists(ctx, &id); err != nil {
		return err
	}
	return s.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		locked, err := lockConfigs(ctx, tx)
		if err != nil {
			return err
		}
		found, ok := locked[id]
		if !ok {
			return exception.New(enums.FileConfigNotExists)
		}
		if found.Master {
			return exception.New(enums.FileConfigDeleteFailMaster)
		}
		_, err = db.MarkDeletedBy(configQuery(ctx, tx).Where("id = ?", id), model.TableFileConfig, operator)
		return err
	}, db.ReadCommitted)
}

// DeleteFileConfigList FileConfigServiceImpl#deleteFileConfigList：任一为主配置时整体拒绝；不存在的编号忽略。
// Java 读出这些行时逐行解析 config（解析失败按系统异常），这里同样在锁内检查。
func (s *ConfigService) DeleteFileConfigList(ctx context.Context, ids []int64, operator *int64) error {
	return s.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		locked, err := lockConfigs(ctx, tx)
		if err != nil {
			return err
		}
		var rows []model.FileConfig
		for _, id := range ids {
			if row, ok := locked[id]; ok {
				rows = append(rows, row)
				delete(locked, id)
			}
		}
		sort.Slice(rows, func(i, j int) bool { return rows[i].ID < rows[j].ID })
		for _, row := range rows {
			if _, err := readStoredConfig(row.Config); err != nil {
				return fmt.Errorf("文件配置 %d: %w", row.ID, err)
			}
		}
		for _, row := range rows {
			if row.Master {
				return exception.New(enums.FileConfigDeleteFailMaster)
			}
		}
		_, err = db.MarkDeletedBy(configQuery(ctx, tx).Where("id IN ?", ids), model.TableFileConfig, operator)
		return err
	}, db.ReadCommitted)
}

// GetFileConfig FileConfigMapper#selectById，不存在返回 nil。
func (s *ConfigService) GetFileConfig(ctx context.Context, id int64) (*model.FileConfig, error) {
	var rows []model.FileConfig
	if err := findConfigs(configQuery(ctx, s.db).Where("id = ?", id).Limit(1), &rows); err != nil || len(rows) == 0 {
		return nil, err
	}
	return &rows[0], nil
}

// findConfigs 查询文件配置：Java 读出每一行时由 FileClientConfigTypeHandler 解析 config，解析失败时整个查询报错
// （按系统异常），这里同样逐行检查；空白文本读成 null，不报错。
func findConfigs(query *gorm.DB, rows *[]model.FileConfig) error {
	if err := query.Find(rows).Error; err != nil {
		return err
	}
	for _, row := range *rows {
		if _, err := readStoredConfig(row.Config); err != nil {
			return fmt.Errorf("文件配置 %d: %w", row.ID, err)
		}
	}
	return nil
}

// GetFileConfigPage FileConfigMapper#selectPage：名称模糊、存储器精确、创建时间区间，编号倒序。
func (s *ConfigService) GetFileConfigPage(ctx context.Context, req *FileConfigPageReqVO) (web.PageResult[FileConfigRespVO], error) {
	var rows []model.FileConfig
	total, err := web.Paginate(func() *gorm.DB {
		q := db.LikeIfPresent(configQuery(ctx, s.db), "name", req.Name)
		q = db.EqIfPresent(q, "storage", req.Storage)
		return db.BetweenIfPresent(q, "create_time", req.CreateTime[0], req.CreateTime[1])
	}, "id DESC", req.Page, &rows)
	if err != nil {
		return web.PageResult[FileConfigRespVO]{}, err
	}
	list := make([]FileConfigRespVO, 0, len(rows))
	for _, row := range rows {
		resp, err := configRespOf(row)
		if err != nil {
			return web.PageResult[FileConfigRespVO]{}, err
		}
		list = append(list, resp)
	}
	return web.PageResult[FileConfigRespVO]{List: list, Total: web.Long(total)}, nil
}

// TestFileConfig FileConfigServiceImpl#testFileConfig：用该配置上传一张测试图片到 `public/{UUID}.jpg`，返回 URL；
// 不写 infra_file、不校验类型（DB 存储器会写一行 infra_file_content）。
func (s *ConfigService) TestFileConfig(ctx context.Context, operator *int64, id int64) (string, error) {
	if _, err := s.validateFileConfigExists(ctx, &id); err != nil {
		return "", err
	}
	client, err := s.GetFileClient(ctx, id)
	if err != nil {
		return "", err
	}
	path := "public/" + strings.ReplaceAll(uuid.NewString(), "-", "") + ".jpg"
	return client.upload(ctx, bytes.NewReader(testImage), path, "image/jpeg", operator)
}

// GetFileClient FileConfigServiceImpl#getFileClient：配置已删除时沿用本进程建过的客户端；没有建过时 Java 的缓存加载
// 得到 null（Guava 抛 InvalidCacheLoadException），按系统异常返回。
func (s *ConfigService) GetFileClient(ctx context.Context, id int64) (fileClient, error) {
	found, err := s.GetFileConfig(ctx, id)
	if err != nil {
		return nil, err
	}
	if found != nil {
		return s.clientOf(*found)
	}
	s.mu.Lock()
	built, ok := s.clients[id]
	s.mu.Unlock()
	if !ok {
		return nil, fmt.Errorf("文件配置 %d 不存在，无法取得客户端", id)
	}
	return s.newClient(id, built)
}

// GetMasterFileClient FileConfigServiceImpl#getMasterFileClient：FileConfigMapper#selectByMaster 是 selectOne，
// 没有主配置或有多个主配置时按系统异常返回。
func (s *ConfigService) GetMasterFileClient(ctx context.Context) (fileClient, error) {
	var rows []model.FileConfig
	if err := findConfigs(configQuery(ctx, s.db).Where("master = ?", db.Bit(true)).Order("id").Limit(2), &rows); err != nil {
		return nil, err
	}
	switch len(rows) {
	case 0:
		return nil, fmt.Errorf("没有主文件配置")
	case 1:
		return s.clientOf(rows[0])
	default:
		return nil, fmt.Errorf("有多个主文件配置")
	}
}

// clientOf FileClientFactoryImpl#createOrUpdateFileClient：首次按库里的 storage 创建，建成才记下；之后只换配置，
// 忽略 storage 的变化。
func (s *ConfigService) clientOf(row model.FileConfig) (fileClient, error) {
	stored, err := readStoredConfig(row.Config)
	if err != nil {
		return nil, fmt.Errorf("文件配置 %d: %w", row.ID, err)
	}
	if stored == nil {
		return nil, fmt.Errorf("文件配置 %d: %w", row.ID, errBlankStoredConfig)
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	built, exists := s.clients[row.ID]
	if !exists {
		if stored.Storage() != row.Storage {
			return nil, storageMismatch(row.ID, row.Storage)
		}
		built.storage = row.Storage
	}
	built.config = *stored
	client, err := s.newClient(row.ID, built)
	if exists || err == nil {
		s.clients[row.ID] = built
	}
	return client, err
}

// newClient 按记下的存储器与配置构造客户端。用过之后配置换成别的类型（由 @class 决定）时，Java 的客户端读配置就报错；
// DBFileClient 只在上传后拼地址时读配置，下载、删除照常。
func (s *ConfigService) newClient(id int64, built builtClient) (fileClient, error) {
	switch {
	case built.config.Storage() == built.storage:
		return newFileClient(s.db, id, built.config)
	case built.storage == enums.FileStorageDB:
		return dbClient{db: s.db, configID: id, mismatched: true}, nil
	default:
		return nil, storageMismatch(id, built.storage)
	}
}

func storageMismatch(id int64, storage int) error {
	return fmt.Errorf("文件配置 %d 的存储器 %d 与配置类型不一致", id, storage)
}

func (s *ConfigService) validateFileConfigExists(ctx context.Context, id *int64) (*model.FileConfig, error) {
	if id == nil {
		return nil, exception.New(enums.FileConfigNotExists)
	}
	found, err := s.GetFileConfig(ctx, *id)
	if err != nil {
		return nil, err
	}
	if found == nil {
		return nil, exception.New(enums.FileConfigNotExists)
	}
	return found, nil
}
