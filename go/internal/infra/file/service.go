package file

import (
	"bufio"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"io"
	"os"
	"strings"
	"time"

	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/infra/enums"
	"yudao-server-family/go/internal/infra/file/filetype"
	"yudao-server-family/go/internal/infra/model"
)

// allowedFileTypes FileServiceImpl.ALLOWED_FILE_TYPES：允许上传的文件类型（按内容与文件名识别的结果精确匹配）。
var allowedFileTypes = map[string]bool{
	// 图片
	"image/jpeg": true, "image/png": true, "image/gif": true, "image/webp": true, "image/bmp": true,
	"image/vnd.microsoft.icon": true, "image/tiff": true, "image/avif": true, "image/heic": true, "image/heif": true,
	"image/svg+xml": true,
	// 文档
	"application/pdf": true, "text/plain": true, "text/csv": true, "text/markdown": true, "text/html": true,
	"application/xhtml+xml": true, "application/xml": true, "application/json": true, "application/epub+zip": true,
	"message/rfc822": true, "application/vnd.ms-outlook": true, "application/msword": true,
	"application/vnd.ms-excel": true, "application/vnd.ms-powerpoint": true,
	"application/vnd.openxmlformats-officedocument.wordprocessingml.document":   true,
	"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet":         true,
	"application/vnd.openxmlformats-officedocument.presentationml.presentation": true,
	// 压缩包
	"application/zip": true, "application/x-rar-compressed": true, "application/x-7z-compressed": true,
	"application/gzip": true,
	// 音视频
	"audio/mpeg": true, "audio/vnd.wave": true, "audio/vorbis": true, "audio/ogg": true, "audio/opus": true,
	"audio/mp4": true, "audio/webm": true, "audio/x-aac": true, "audio/x-flac": true, "audio/amr": true,
	"audio/x-ms-wma": true, "video/mp4": true, "video/quicktime": true, "video/x-msvideo": true, "video/webm": true,
	"video/x-ms-wmv": true, "video/x-flv": true, "application/x-matroska": true, "video/x-matroska": true,
}

// allowedBinaryExtensions FileServiceImpl.ALLOWED_BINARY_EXTENSIONS：识别为 application/octet-stream 时仍允许的扩展名。
var allowedBinaryExtensions = map[string]bool{"bin": true}

// Service 文件服务（FileServiceImpl）。DB 存储器的内容与文件记录在同一事务里写入、删除（Java 没有事务）；LOCAL 的
// 磁盘内容与记录跨资源，没有原子性（saveFile、deleteFiles）。
type Service struct {
	db      *gorm.DB
	configs *ConfigService
}

// NewService 构造文件服务。
func NewService(gdb *gorm.DB, configs *ConfigService) *Service {
	return &Service{db: gdb, configs: configs}
}

func fileQuery(ctx context.Context, gdb *gorm.DB) *gorm.DB {
	return db.NotDeleted(gdb.WithContext(ctx).Table(model.TableFile), model.TableFile)
}

// Upload 上传的文件：Name 是原文件名（可为空串），Size 是 multipart 部分的字节数。
type Upload struct {
	Name    string
	Size    int64
	Content io.Reader
}

// CreateFile FileServiceImpl#createFile(InputStream, ...)：不信任客户端的类型，按内容头部与文件名识别，校验后写入
// 主配置的存储器并登记 infra_file，返回访问 URL。原文件名为空时按内容的 SHA-256 命名。
func (s *Service) CreateFile(ctx context.Context, operator *int64, upload Upload, directory string) (string, error) {
	name := upload.Name
	if err := validateFileName(name); err != nil {
		return "", err
	}
	if upload.Size <= 0 {
		return "", exception.New(enums.FileIsEmpty)
	}
	content, size := upload.Content, upload.Size
	if name == "" {
		// 边读边写到临时文件计算摘要，再从临时文件上传
		temp, err := os.CreateTemp("", "yudao-file-*")
		if err != nil {
			return "", err
		}
		defer func() {
			_ = temp.Close()
			_ = os.Remove(temp.Name())
		}()
		hash := sha256.New()
		if size, err = io.Copy(io.MultiWriter(temp, hash), content); err != nil {
			return "", err
		}
		if _, err := temp.Seek(0, io.SeekStart); err != nil {
			return "", err
		}
		name, content = hex.EncodeToString(hash.Sum(nil)), temp
	}
	return s.doCreateFile(ctx, operator, bufio.NewReader(content), size, name, directory)
}

func (s *Service) doCreateFile(ctx context.Context, operator *int64, content *bufio.Reader, size int64, name, directory string) (string, error) {
	if _, err := content.Peek(1); err != nil {
		if err == io.EOF {
			return "", exception.New(enums.FileIsEmpty)
		}
		return "", err
	}
	fileType, reader, err := filetype.DetectReader(content, &name)
	if err != nil {
		return "", err
	}
	if err := validateContentType(fileType, name); err != nil {
		return "", err
	}
	name = appendExtension(name, fileType)
	path, err := generateUploadPath(name, directory)
	if err != nil {
		return "", err
	}
	client, err := s.configs.GetMasterFileClient(ctx)
	if err != nil {
		return "", err
	}
	configID := client.id()
	row := &model.File{ConfigID: &configID, Name: &name, Path: path, Type: &fileType, Size: &size}
	if err := s.saveFile(ctx, client, reader, row, operator); err != nil {
		return "", err
	}
	return row.URL, nil
}

// saveFile 写入内容并登记文件记录（row.URL 取存储器返回的访问 URL）。
//   - DB 存储器：先在事务外读完内容，再在同一事务里插入内容与记录，任一失败都不留下内容行（Java 分两次提交，登记失败时
//     内容行留在库里）；
//   - LOCAL：先把内容发布到存储目录，再登记记录。两者跨资源，没有原子性：登记失败时新内容留在磁盘上（同路径覆盖时旧内容
//     已被替换），与 Java 相同。
func (s *Service) saveFile(ctx context.Context, client fileClient, content io.Reader, row *model.File, operator *int64) error {
	if store, ok := client.(dbClient); ok {
		data, err := io.ReadAll(content)
		if err != nil {
			return err
		}
		return s.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
			url, err := store.inTx(tx).insert(ctx, data, row.Path, operator)
			if err != nil {
				return err
			}
			row.URL = url
			return db.InsertRow(tx, model.TableFile, row, operator)
		})
	}
	url, err := client.upload(ctx, content, row.Path, *row.Type, operator)
	if err != nil {
		return err
	}
	row.URL = url
	return db.InsertRow(s.db.WithContext(ctx), model.TableFile, row, operator)
}

// validateContentType FileServiceImpl#validateContentType：识别出的类型必须允许上传；文件名带扩展名时按扩展名识别的
// 类型也必须允许上传，且图片与 .bin 的扩展名类型必须与内容类型一致。
func validateContentType(fileType, name string) error {
	nameType := ""
	if extName(name) != "" {
		var err error
		if nameType, err = validateFileType(name); err != nil {
			return err
		}
	}
	if !isAllowedFileType(fileType, name) ||
		((filetype.IsImage(nameType) || isAllowedBinaryFile(nameType, name)) && fileType != nameType) {
		return exception.New(enums.FileTypeNotAllowed)
	}
	return nil
}

// validateFileType FileServiceImpl#validateFileType：只按文件名识别类型，必须允许上传。
func validateFileType(name string) (string, error) {
	fileType := filetype.DetectByName(name)
	if !isAllowedFileType(fileType, name) {
		return "", exception.New(enums.FileTypeNotAllowed)
	}
	return fileType, nil
}

func isAllowedFileType(fileType, name string) bool {
	return allowedFileTypes[fileType] || isAllowedBinaryFile(fileType, name)
}

func isAllowedBinaryFile(fileType, name string) bool {
	if fileType != filetype.OctetStream {
		return false
	}
	extension := extName(name)
	return extension != "" && allowedBinaryExtensions[strings.ToLower(extension)]
}

// appendExtension 文件名没有扩展名时，按类型补上 Tika 登记的第一个扩展名（取不到时不补）。
func appendExtension(name, fileType string) string {
	if extName(name) != "" {
		return name
	}
	return name + filetype.Extension(fileType)
}

// generateUploadPath FileServiceImpl#generateUploadPath：`[目录/]yyyyMMdd/文件名`（日期按服务时区；基线不加时间戳后缀），
// 同一天同名上传得到同一路径。
func generateUploadPath(name, directory string) (string, error) {
	if err := validateFileName(name); err != nil {
		return "", err
	}
	if err := validatePath(name); err != nil {
		return "", err
	}
	if !isDirectoryValid(directory) {
		return "", exception.New(enums.FilePathInvalid)
	}
	name = time.Now().In(web.TimeZone()).Format("20060102") + "/" + name
	if directory != "" {
		name = directory + "/" + name
	}
	return name, nil
}

// PresignPutURL FileServiceImpl#presignPutUrl：校验路径与文件名类型后取主配置的预签名上传地址与访问地址。DB、LOCAL、
// FTP、SFTP 不支持预签名，按系统异常返回；S3 返回 24 小时有效的上传地址，访问地址按公开、私有配置生成。
func (s *Service) PresignPutURL(ctx context.Context, name, directory string) (*FilePresignedURLRespVO, error) {
	path, err := generateUploadPath(name, directory)
	if err != nil {
		return nil, err
	}
	if _, err := validateFileType(name); err != nil {
		return nil, err
	}
	client, err := s.configs.GetMasterFileClient(ctx)
	if err != nil {
		return nil, err
	}
	uploadURL, err := client.presignPut(ctx, path)
	if err != nil {
		return nil, err
	}
	visitURL, err := client.presignGet(ctx, path, nil)
	if err != nil {
		return nil, err
	}
	return &FilePresignedURLRespVO{ConfigID: web.Long(client.id()), UploadURL: uploadURL, URL: visitURL, Path: path}, nil
}

// CreateFileRecord FileServiceImpl#createFile(FileCreateReqVO)：前端直传后登记文件。路径与原文件名的类型必须一致且允许
// 上传，类型以服务端识别的为准；URL 去掉查询串与片段。不校验配置编号与大小。
func (s *Service) CreateFileRecord(ctx context.Context, operator *int64, req *FileCreateReqVO) (int64, error) {
	if err := validatePath(*req.Path); err != nil {
		return 0, err
	}
	if err := validateFileName(*req.Name); err != nil {
		return 0, err
	}
	fileType, err := validateFileType(*req.Name)
	if err != nil {
		return 0, err
	}
	pathType, err := validateFileType(getName(*req.Path))
	if err != nil {
		return 0, err
	}
	if fileType != pathType {
		return 0, exception.New(enums.FileTypeNotAllowed)
	}
	url, err := removeURLQuery(*req.URL)
	if err != nil {
		return 0, err
	}
	row := &model.File{ConfigID: req.ConfigID, Name: req.Name, Path: *req.Path, URL: url, Type: &fileType, Size: req.Size}
	if err := db.InsertRow(s.db.WithContext(ctx), model.TableFile, row, operator); err != nil {
		return 0, err
	}
	return row.ID, nil
}

// GetFile FileServiceImpl#getFile：不存在时报「文件不存在」。
func (s *Service) GetFile(ctx context.Context, id int64) (*model.File, error) {
	return s.validateFileExists(ctx, id)
}

// GetFilePage FileMapper#selectPage：路径、类型模糊，创建时间区间，编号倒序。
func (s *Service) GetFilePage(ctx context.Context, req *FilePageReqVO) (web.PageResult[FileRespVO], error) {
	var rows []model.File
	total, err := web.Paginate(func() *gorm.DB {
		q := db.LikeIfPresent(fileQuery(ctx, s.db), "path", req.Path)
		q = db.LikeIfPresent(q, "type", req.Type)
		return db.BetweenIfPresent(q, "create_time", req.CreateTime[0], req.CreateTime[1])
	}, "id DESC", req.Page, &rows)
	if err != nil {
		return web.PageResult[FileRespVO]{}, err
	}
	return web.MapPage(total, rows, fileRespOf), nil
}

// DeleteFile FileServiceImpl#deleteFile：删除存储器里的文件与记录；路径不合法时拒绝，避免误删。
func (s *Service) DeleteFile(ctx context.Context, id int64, operator *int64) error {
	file, err := s.validateFileExists(ctx, id)
	if err != nil {
		return err
	}
	clients, err := s.contentClients(ctx, []model.File{*file})
	if err != nil {
		return err
	}
	return s.deleteFiles(ctx, []model.File{*file}, clients, []int64{id}, operator)
}

// DeleteFileList FileServiceImpl#deleteFileList：删除存储器里的文件，再批量逻辑删除；不存在的编号忽略。先校验全部文件的
// 路径与存储配置再删除，任一不通过时什么都不删（Java 逐个删到出错为止，已删的存储内容不恢复、记录全部保留）。
func (s *Service) DeleteFileList(ctx context.Context, ids []int64, operator *int64) error {
	var files []model.File
	if err := fileQuery(ctx, s.db).Where("id IN ?", ids).Order("id").Find(&files).Error; err != nil {
		return err
	}
	clients, err := s.contentClients(ctx, files)
	if err != nil {
		return err
	}
	return s.deleteFiles(ctx, files, clients, ids, operator)
}

// contentClients 按顺序校验每个文件的路径与配置编号，取各自配置的存储器（同一配置只取一次）；错误与 Java 逐个删除时
// 第一个出错的文件相同。
func (s *Service) contentClients(ctx context.Context, files []model.File) (map[int64]fileClient, error) {
	clients := map[int64]fileClient{}
	for _, file := range files {
		if err := validatePath(file.Path); err != nil {
			return nil, err
		}
		if file.ConfigID == nil {
			return nil, errNoConfigID
		}
		if _, ok := clients[*file.ConfigID]; ok {
			continue
		}
		client, err := s.configs.GetFileClient(ctx, *file.ConfigID)
		if err != nil {
			return nil, err
		}
		clients[*file.ConfigID] = client
	}
	return clients, nil
}

// deleteFiles 在一个事务里逻辑删除编号为 ids 的记录并删除 files 的存储内容：DB 存储器的内容行同在事务里，一起提交或
// 回滚；其它存储器（LOCAL）的内容在库里的部分都成功后、提交前逐个删除，删除失败时库里的改动回滚，已删的磁盘文件不恢复，
// 提交失败时磁盘文件已删而记录保留（跨资源，没有原子性）。事务里只用 tx，单连接池下不再等第二个连接。
// 记录按 deleteById、deleteByIds 删除，填充 update_time 与 updater（operator）。
func (s *Service) deleteFiles(ctx context.Context, files []model.File, clients map[int64]fileClient, ids []int64, operator *int64) error {
	return s.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		if _, err := db.MarkDeletedBy(fileQuery(ctx, tx).Where("id IN ?", ids), model.TableFile, operator); err != nil {
			return err
		}
		var external []model.File
		for _, file := range files {
			store, ok := clients[*file.ConfigID].(dbClient)
			if !ok {
				external = append(external, file)
				continue
			}
			if err := store.inTx(tx).delete(ctx, file.Path); err != nil {
				return err
			}
		}
		for _, file := range external {
			if err := clients[*file.ConfigID].delete(ctx, file.Path); err != nil {
				return err
			}
		}
		return nil
	})
}

// errNoConfigID 文件记录没有配置编号：Java 以 null 取缓存的客户端时 NPE，按系统异常。
var errNoConfigID = errors.New("文件记录没有配置编号")

// OpenFile FileServiceImpl#getFileStream：校验路径后打开该配置下的文件，不存在时返回 nil。
func (s *Service) OpenFile(ctx context.Context, configID int64, path string) (io.ReadCloser, error) {
	if err := validatePath(path); err != nil {
		return nil, err
	}
	client, err := s.configs.GetFileClient(ctx, configID)
	if err != nil {
		return nil, err
	}
	return client.open(ctx, path)
}

// GetFileByConfigIDAndPath FileMapper#selectByConfigIdAndPath：同一路径有多条记录时取编号最大的一条。
func (s *Service) GetFileByConfigIDAndPath(ctx context.Context, configID int64, path string) (*model.File, error) {
	var rows []model.File
	err := fileQuery(ctx, s.db).Where("config_id = ? AND path = ?", configID, path).Order("id DESC").Limit(1).Find(&rows).Error
	if err != nil || len(rows) == 0 {
		return nil, err
	}
	return &rows[0], nil
}

func (s *Service) validateFileExists(ctx context.Context, id int64) (*model.File, error) {
	var rows []model.File
	if err := fileQuery(ctx, s.db).Where("id = ?", id).Limit(1).Find(&rows).Error; err != nil {
		return nil, err
	}
	if len(rows) == 0 {
		return nil, exception.New(enums.FileNotExists)
	}
	return &rows[0], nil
}
