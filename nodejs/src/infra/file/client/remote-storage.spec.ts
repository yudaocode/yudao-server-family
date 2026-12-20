import { describe, expect, it } from 'vitest';

import { SystemError } from '../../../framework/common/exception/service-exception.js';
import { remotePath } from './file-client.js';
import { splitDirs } from './ftp-file-client.js';
import { planS3, resolveS3Region } from './s3-file-client.js';

describe('S3 地址推导（S3FileClient#doInit）', () => {
  it('区域：配置优先，其次 AWS、阿里云、腾讯云 endpoint，其余默认 us-east-1', () => {
    expect(resolveS3Region('cn-north-1', 's3.eu-west-1.amazonaws.com')).toBe('cn-north-1');
    expect(resolveS3Region('', 's3.eu-west-1.amazonaws.com')).toBe('eu-west-1');
    expect(resolveS3Region('', 'https://s3.ap-east-1.amazonaws.com')).toBe('ap-east-1');
    expect(resolveS3Region('', 's3-accelerate.amazonaws.com')).toBe('us-east-1');
    expect(resolveS3Region('', 's3.accelerate.amazonaws.com')).toBe('us-east-1');
    expect(resolveS3Region('', 'oss-cn-hangzhou.aliyuncs.com')).toBe('cn-hangzhou');
    expect(resolveS3Region('', 'cos.ap-shanghai.myqcloud.com')).toBe('ap-shanghai');
    expect(resolveS3Region('', 'http://127.0.0.1:9000')).toBe('us-east-1');
    expect(resolveS3Region('', '')).toBe('us-east-1');
  });

  it('区域：起点在标记之后同 Java substring 抛错', () => {
    expect(() => resolveS3Region('', 's3.amazonaws.com')).toThrow(SystemError);
  });

  it('MinIO 路径风格：域名为 endpoint/bucket，签名地址去掉桶', () => {
    expect(planS3('http://127.0.0.1:9000', '', 'demo', '', true)).toEqual({
      domain: 'http://127.0.0.1:9000/demo',
      endpoint: 'http://127.0.0.1:9000',
      presignerEndpoint: 'http://127.0.0.1:9000',
      region: 'us-east-1',
    });
  });

  it('虚拟主机风格与阿里云自定义域名', () => {
    expect(planS3('s3.eu-west-1.amazonaws.com', '', 'demo', '', false)).toEqual({
      domain: 'https://demo.s3.eu-west-1.amazonaws.com',
      endpoint: 'https://s3.eu-west-1.amazonaws.com',
      presignerEndpoint: 'https://s3.eu-west-1.amazonaws.com',
      region: 'eu-west-1',
    });
    expect(planS3('oss-cn-hangzhou.aliyuncs.com', 'https://cdn.example.com', 'demo', '', false).presignerEndpoint).toBe(
      'https://oss-cn-hangzhou.aliyuncs.com',
    );
  });
});

describe('FTP、SFTP 路径', () => {
  it('splitDirs 同 StrUtil.trim(dir).split("[\\\\/]+")', () => {
    expect(splitDirs('/a//b\\c/')).toEqual(['', 'a', 'b', 'c']);
    expect(splitDirs('a/b')).toEqual(['a', 'b']);
    expect(splitDirs('plain')).toEqual(['plain']);
    expect(splitDirs('/')).toEqual([]);
  });

  it('remotePath 拼 basePath/path 并拆出目录与文件名', () => {
    expect(remotePath('/upload', '20260101/a.txt')).toEqual({
      filePath: '/upload/20260101/a.txt',
      dir: '/upload/20260101/',
      name: 'a.txt',
    });
  });
});
