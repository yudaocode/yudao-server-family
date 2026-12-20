/** FileStorageEnum：文件存储器。 */
export const FileStorage = {
  /** 数据库。 */
  DB: 1,
  /** 本地磁盘。 */
  LOCAL: 10,
  /** FTP 服务器。 */
  FTP: 11,
  /** SFTP 服务器。 */
  SFTP: 12,
  /** S3 协议的对象存储。 */
  S3: 20,
} as const;
