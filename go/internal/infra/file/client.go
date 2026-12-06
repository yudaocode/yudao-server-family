package file

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strconv"

	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/exception"
	"yudao-server-family/go/internal/infra/enums"
	"yudao-server-family/go/internal/infra/model"
)

// fileClient 文件存储器，对应 Java FileClient。当前实现 DB 与 LOCAL；FTP、SFTP、S3 的配置可以增删改查，
// 但读写文件时按系统异常返回（errStorageNotSupported，见 go/AGENTS.md 第 13 节）。
type fileClient interface {
	// id 配置编号（FileClient#getId）。
	id() int64
	// upload 写入文件，返回访问 URL（FileClient#upload）。
	upload(ctx context.Context, content io.Reader, path, contentType string, operator *int64) (string, error)
	// delete 删除文件（FileClient#delete）。
	delete(ctx context.Context, path string) error
	// open 打开文件内容，不存在时返回 nil（FileClient#getStream）。
	open(ctx context.Context, path string) (io.ReadCloser, error)
}

// errStorageNotSupported FTP、SFTP、S3 存储器的读写尚未实现。
var errStorageNotSupported = errors.New("该文件存储器的读写尚未实现（只支持 DB、LOCAL）")

// errPresignNotSupported FileClient 预签名的默认实现：DB、LOCAL、FTP、SFTP 抛 UnsupportedOperationException("不支持的操作")。
var errPresignNotSupported = errors.New("不支持的操作")

func newFileClient(gdb *gorm.DB, configID int64, config ClientConfig) (fileClient, error) {
	switch config.Storage() {
	case enums.FileStorageDB:
		return dbClient{db: gdb, configID: configID, domain: config.str("domain")}, nil
	case enums.FileStorageLocal:
		return localClient{configID: configID, basePath: config.str("basePath"), domain: config.str("domain")}, nil
	}
	return nil, errStorageNotSupported
}

// formatFileURL AbstractFileClient#formatFileUrl：`{domain}/admin-api/infra/file/{配置编号}/get/{按段编码的 path}`，
// 由下载接口读取。
func formatFileURL(domain string, configID int64, path string) string {
	return domain + "/admin-api/infra/file/" + strconv.FormatInt(configID, 10) + "/get/" + encodeURLPath(path)
}

// dbClient DBFileClient：内容存 infra_file_content，同一路径可以有多行（不去重），读取取编号最大的一行。
type dbClient struct {
	db       *gorm.DB
	configID int64
	domain   string
}

func (c dbClient) id() int64 { return c.configID }

func (c dbClient) query(ctx context.Context, path string) *gorm.DB {
	return db.NotDeleted(c.db.WithContext(ctx).Table(model.TableFileContent), model.TableFileContent).
		Where("config_id = ? AND path = ?", c.configID, path)
}

// upload DBFileClient#upload：整体读入内存后插入一行。
func (c dbClient) upload(ctx context.Context, content io.Reader, path, _ string, operator *int64) (string, error) {
	data, err := io.ReadAll(content)
	if err != nil {
		return "", err
	}
	return c.insert(ctx, data, path, operator)
}

// insert 插入一行内容，返回访问 URL。
func (c dbClient) insert(ctx context.Context, data []byte, path string, operator *int64) (string, error) {
	row := &model.FileContent{ConfigID: c.configID, Path: path, Content: data}
	if err := db.InsertRow(c.db.WithContext(ctx), model.TableFileContent, row, operator); err != nil {
		return "", err
	}
	return formatFileURL(c.domain, c.configID, path), nil
}

// inTx 用事务读写 infra_file_content 的副本：内容与文件记录在同一个库，一起提交或回滚。
func (c dbClient) inTx(tx *gorm.DB) dbClient {
	c.db = tx
	return c
}

// delete FileContentMapper#deleteByConfigIdAndPath：逻辑删除该路径的所有行。
func (c dbClient) delete(ctx context.Context, path string) error {
	_, err := db.MarkDeleted(c.query(ctx, path), model.TableFileContent)
	return err
}

// open DBFileClient#getContent：按编号取最后一行的内容。
func (c dbClient) open(ctx context.Context, path string) (io.ReadCloser, error) {
	var rows []model.FileContent
	if err := c.query(ctx, path).Order("id DESC").Limit(1).Find(&rows).Error; err != nil || len(rows) == 0 {
		return nil, err
	}
	return io.NopCloser(bytes.NewReader(rows[0].Content)), nil
}

// localClient LocalFileClient：文件写在 basePath 下，同一路径直接覆盖。
type localClient struct {
	configID int64
	basePath string
	domain   string
}

func (c localClient) id() int64 { return c.configID }

// filePath LocalFileClient#getFilePath：校验路径后拼到 basePath（转绝对路径并规范化）下，结果不在 basePath 内时报
// 「文件路径不正确」。
func (c localClient) filePath(path string) (string, error) {
	if err := validatePath(path); err != nil {
		return "", err
	}
	base, err := filepath.Abs(c.basePath)
	if err != nil {
		return "", err
	}
	full := filepath.Join(base, path)
	if rel, err := filepath.Rel(base, full); err != nil || rel == ".." || filepath.IsAbs(rel) ||
		len(rel) >= 3 && rel[:3] == ".."+string(filepath.Separator) {
		return "", exception.New(enums.FilePathInvalid)
	}
	return full, nil
}

// upload LocalFileClient#upload：自动建父目录，覆盖同名文件。
func (c localClient) upload(_ context.Context, content io.Reader, path, _ string, _ *int64) (string, error) {
	full, err := c.filePath(path)
	if err != nil {
		return "", err
	}
	if err := os.MkdirAll(filepath.Dir(full), 0o755); err != nil {
		return "", fmt.Errorf("创建本地存储目录失败: %w", err)
	}
	file, err := os.Create(full)
	if err != nil {
		return "", fmt.Errorf("写入本地存储失败: %w", err)
	}
	_, err = io.Copy(file, content)
	if closeErr := file.Close(); err == nil {
		err = closeErr
	}
	if err != nil {
		return "", fmt.Errorf("写入本地存储失败: %w", err)
	}
	return formatFileURL(c.domain, c.configID, path), nil
}

// delete hutool FileUtil.del：文件或目录（递归）都删除，不存在时不报错。
func (c localClient) delete(_ context.Context, path string) error {
	full, err := c.filePath(path)
	if err != nil {
		return err
	}
	return os.RemoveAll(full)
}

// open LocalFileClient#getStream：不是普通文件（不存在或是目录）时返回 nil。
func (c localClient) open(_ context.Context, path string) (io.ReadCloser, error) {
	full, err := c.filePath(path)
	if err != nil {
		return nil, err
	}
	info, err := os.Stat(full)
	if err != nil || !info.Mode().IsRegular() {
		return nil, nil
	}
	return os.Open(full)
}
