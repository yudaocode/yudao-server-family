package file

import (
	"bytes"
	"context"
	"crypto/rand"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"os"
	"path/filepath"
	"strconv"
	"syscall"

	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/infra/enums"
	"yudao-server-family/go/internal/infra/model"
)

// fileClient 文件存储器，对应 Java FileClient，有 DB、LOCAL、FTP、SFTP、S3 五种实现。FTP、SFTP、S3 的客户端分别在
// ftp.go、sftp.go、s3.go。
type fileClient interface {
	// id 配置编号（FileClient#getId）。
	id() int64
	// upload 写入文件，返回访问 URL（FileClient#upload）。
	upload(ctx context.Context, content io.Reader, path, contentType string, operator *int64) (string, error)
	// delete 删除文件（FileClient#delete）。
	delete(ctx context.Context, path string) error
	// open 打开文件内容，不存在时返回 nil（FileClient#getStream）。不存在时是否返回 nil 因存储器而异，照 Java：
	// DB、LOCAL、FTP（550）返回 nil，S3、SFTP 返回错误。
	open(ctx context.Context, path string) (io.ReadCloser, error)
	// presignPut 预签名上传地址（FileClient#presignPutUrl），只有 S3 支持。
	presignPut(ctx context.Context, path string) (string, error)
	// presignGet 预签名读取地址（FileClient#presignGetUrl），只有 S3 支持；rawURL 可以是完整地址或对象名，
	// expirationSeconds 为 nil 时取默认 24 小时。
	presignGet(ctx context.Context, rawURL string, expirationSeconds *int64) (string, error)
}

// errPresignNotSupported FileClient 预签名的默认实现：DB、LOCAL、FTP、SFTP 抛 UnsupportedOperationException("不支持的操作")。
var errPresignNotSupported = errors.New("不支持的操作")

// noPresign FileClient 预签名两个方法的默认实现，除 S3 外的存储器内嵌它。
type noPresign struct{}

func (noPresign) presignPut(context.Context, string) (string, error) {
	return "", errPresignNotSupported
}

func (noPresign) presignGet(context.Context, string, *int64) (string, error) {
	return "", errPresignNotSupported
}

func newFileClient(gdb *gorm.DB, configID int64, config ClientConfig) (fileClient, error) {
	switch config.Storage() {
	case enums.FileStorageDB:
		return dbClient{db: gdb, configID: configID, domain: config.str("domain")}, nil
	case enums.FileStorageLocal:
		return localClient{configID: configID, basePath: config.str("basePath"), domain: config.str("domain")}, nil
	case enums.FileStorageFTP:
		return newFTPClient(configID, config)
	case enums.FileStorageSFTP:
		return newSFTPClient(configID, config), nil
	case enums.FileStorageS3:
		return newS3Client(configID, config)
	}
	return nil, errUnknownStorage
}

// formatFileURL AbstractFileClient#formatFileUrl：`{domain}/admin-api/infra/file/{配置编号}/get/{按段编码的 path}`，
// 由下载接口读取。
func formatFileURL(domain string, configID int64, path string) string {
	return domain + "/admin-api/infra/file/" + strconv.FormatInt(configID, 10) + "/get/" + encodeURLPath(path)
}

// dbClient DBFileClient：内容存 infra_file_content，同一路径可以有多行（不去重），读取取编号最大的一行。
type dbClient struct {
	noPresign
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

// localClient LocalFileClient：文件写在 basePath 下，同一路径直接覆盖。所有读写经 os.Root 限定在 basePath 之内
// （路径本身已由 validatePath 限定为不含 `.`、`..` 的相对路径；os.Root 另外拒绝经符号链接走出 basePath）。
type localClient struct {
	noPresign
	configID int64
	basePath string
	domain   string
}

func (c localClient) id() int64 { return c.configID }

// relPath LocalFileClient#getFilePath：路径不合法时报「文件路径不正确」。合法路径是不含空段、`.`、`..` 的相对路径，
// 拼到 basePath 下规范化后不变，直接作为 os.Root 内的相对名。
func relPath(path string) (string, error) {
	if err := validatePath(path); err != nil {
		return "", err
	}
	return filepath.FromSlash(path), nil
}

// openRoot 打开 basePath（相对路径按进程工作目录，与 Java toAbsolutePath 相同）；create 时先建好目录。
func (c localClient) openRoot(create bool) (*os.Root, error) {
	base, err := filepath.Abs(c.basePath)
	if err != nil {
		return nil, err
	}
	if create {
		if err := os.MkdirAll(base, 0o755); err != nil {
			return nil, fmt.Errorf("创建本地存储目录失败: %w", err)
		}
	}
	return os.OpenRoot(base)
}

// notFound 路径不存在或某一级不是目录：按文件不存在处理。其它错误（权限、I/O、越出 basePath）照常返回。
func notFound(err error) bool {
	return errors.Is(err, fs.ErrNotExist) || errors.Is(err, syscall.ENOTDIR)
}

// upload LocalFileClient#upload：自动建父目录，覆盖同名文件。内容先写到同目录的临时文件，写完再改名替换，
// 写入失败时不留半截文件、原有内容不变（Java 直接截断原文件再写）。
func (c localClient) upload(_ context.Context, content io.Reader, path, _ string, _ *int64) (string, error) {
	rel, err := relPath(path)
	if err != nil {
		return "", err
	}
	root, err := c.openRoot(true)
	if err != nil {
		return "", err
	}
	defer root.Close()
	if dir := filepath.Dir(rel); dir != "." {
		if err := root.MkdirAll(dir, 0o755); err != nil {
			return "", fmt.Errorf("创建本地存储目录失败: %w", err)
		}
	}
	temp, file, err := createTemp(root, rel)
	if err != nil {
		return "", fmt.Errorf("写入本地存储失败: %w", err)
	}
	_, err = io.Copy(file, content)
	if closeErr := file.Close(); err == nil {
		err = closeErr
	}
	if err == nil {
		err = root.Rename(temp, rel)
	}
	if err != nil {
		_ = root.Remove(temp)
		return "", fmt.Errorf("写入本地存储失败: %w", err)
	}
	return formatFileURL(c.domain, c.configID, path), nil
}

// createTemp 在目标文件的目录里独占创建临时文件 `.upload.{随机}.tmp`，与目标同一文件系统，改名是原子替换。临时名
// 长度固定（28 字节），不随目标文件名变长，目标名本身能建的（常见上限 255 字节）临时名一定能建。
func createTemp(root *os.Root, rel string) (string, *os.File, error) {
	for range 10 {
		var random [8]byte
		if _, err := rand.Read(random[:]); err != nil {
			return "", nil, err
		}
		name := filepath.Join(filepath.Dir(rel), ".upload."+hex.EncodeToString(random[:])+".tmp")
		file, err := root.OpenFile(name, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0o644)
		if errors.Is(err, fs.ErrExist) {
			continue
		}
		return name, file, err
	}
	return "", nil, errors.New("无法创建临时文件")
}

// delete hutool FileUtil.del：文件或目录（递归）都删除，不存在时不报错。
func (c localClient) delete(_ context.Context, path string) error {
	rel, err := relPath(path)
	if err != nil {
		return err
	}
	root, err := c.openRoot(false)
	if err != nil {
		if notFound(err) {
			return nil
		}
		return err
	}
	defer root.Close()
	return root.RemoveAll(rel)
}

// open LocalFileClient#getStream：不存在、某一级不是目录或不是普通文件（如目录）时返回 nil。是否普通文件按打开后的
// 句柄判断，判断与读取是同一个文件；其它错误（如没有权限）照常返回，Java 的 File#isFile 把这些都当作不存在。
func (c localClient) open(_ context.Context, path string) (io.ReadCloser, error) {
	rel, err := relPath(path)
	if err != nil {
		return nil, err
	}
	root, err := c.openRoot(false)
	if err != nil {
		if notFound(err) {
			return nil, nil
		}
		return nil, err
	}
	defer root.Close()
	// O_NONBLOCK：命名管道等特殊文件打开时不阻塞，随后按不是普通文件返回 nil；对普通文件的读取没有影响
	file, err := root.OpenFile(rel, os.O_RDONLY|syscall.O_NONBLOCK, 0)
	if err != nil {
		if notFound(err) {
			return nil, nil
		}
		return nil, err
	}
	info, err := file.Stat()
	if err != nil {
		_ = file.Close()
		return nil, err
	}
	if !info.Mode().IsRegular() {
		_ = file.Close()
		return nil, nil
	}
	return file, nil
}
