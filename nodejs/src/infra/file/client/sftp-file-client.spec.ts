import { createServer, connect, type AddressInfo, type Server, type Socket } from 'node:net';

import ssh2 from 'ssh2';
import { afterEach, describe, expect, it } from 'vitest';

import { parseStoredConfig } from './client-config.js';
import { SftpFileClient } from './sftp-file-client.js';

const closers: Array<() => void> = [];
afterEach(() => {
  closers.splice(0).forEach((close) => close());
});

function listen(server: Server | ssh2.Server): Promise<number> {
  return new Promise((resolve) => {
    server.listen(0, '127.0.0.1', () => resolve((server.address() as AddressInfo).port));
    closers.push(() => server.close());
  });
}

/** 本机 TCP 服务，用例结束时断开所有连接。 */
function tcp(accept: (socket: Socket) => void): Promise<number> {
  return listen(
    createServer((socket) => {
      closers.push(() => socket.destroy());
      socket.on('error', () => undefined);
      accept(socket);
    }),
  );
}

/** 接受任意密码的 SFTP 服务，所有文件都不存在。 */
function sftpServer(): Promise<number> {
  const server = new ssh2.Server({ hostKeys: [ssh2.utils.generateKeyPairSync('ed25519').private] }, (client) => {
    client.on('error', () => undefined);
    client.on('authentication', (context) => (context.method === 'password' ? context.accept() : context.reject(['password'])));
    client.on('session', (acceptSession) => {
      acceptSession().on('sftp', (acceptSftp) => {
        const sftp = acceptSftp();
        sftp.on('STAT', (id) => sftp.status(id, ssh2.utils.sftp.STATUS_CODE.NO_SUCH_FILE));
      });
    });
  });
  return listen(server);
}

function client(port: number): SftpFileClient {
  const config = {
    '@class': 'cn.iocoder.yudao.module.infra.framework.file.core.client.sftp.SftpFileClientConfig',
    basePath: '/upload', host: '127.0.0.1', port, username: 'u', password: 'p', domain: 'http://a',
  };
  return new SftpFileClient(1n, parseStoredConfig(JSON.stringify(config)));
}

describe('SFTP 连接时限（JSch connect(3000) 限每次等待）', () => {
  it('服务端每次应答都慢 0.9 秒：握手合计超过 3 秒，仍能登录', async () => {
    const target = await sftpServer();
    const port = await tcp((socket) => {
      const upstream = connect(target, '127.0.0.1');
      closers.push(() => upstream.destroy());
      upstream.on('error', () => undefined);
      upstream.on('data', (chunk) => setTimeout(() => socket.write(chunk), 900));
      socket.pipe(upstream);
    });
    const started = performance.now();
    await expect(client(port).read('a.txt')).rejects.toThrow('读取文件 (/upload/a.txt) 失败');
    expect(performance.now() - started).toBeGreaterThan(3_000);
  }, 60_000);

  it('建立 TCP 连接后一直没有应答：3 秒后按连接失败', async () => {
    const port = await tcp(() => undefined);
    const started = performance.now();
    await expect(client(port).read('a.txt')).rejects.toThrow('SSH 连接或认证失败');
    expect(performance.now() - started).toBeGreaterThan(2_900);
  }, 60_000);
});
