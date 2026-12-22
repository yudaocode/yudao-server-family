import 'reflect-metadata';

import { describe, expect, it } from 'vitest';

import { DEFAULT_ENCRYPTOR_PASSWORD, Encryptor } from '../../framework/db/encryptor.js';
import type { ServiceException } from '../../framework/common/exception/service-exception.js';
import { validateDto } from '../../framework/web/binding/dto.js';
import { registeredRoutes } from '../../framework/web/route.js';
import { DataSourceConfigSaveReqVO } from './data-source-config.dto.js';
import { isConnectionOk, masterDataSource, mysqlTls, parseJdbcUrl, searchPathOption } from './jdbc.js';

import './data-source-config.controller.js';

describe('EncryptTypeHandler（hutool AES）', () => {
  // 期望值来自 hutool 5.8.48（JDK 17.0.17）以默认密钥实跑，同 Go encrypt_test.go
  const encryptor = new Encryptor(DEFAULT_ENCRYPTOR_PASSWORD);

  it('加密与解密', () => {
    const encrypted: Record<string, string> = {
      '': 'AOY0PxDQpIocg5/NKCUmKA==',
      secret: '6SAQOExK582dHFVSfjvmMg==',
      '密码 p@ss': 'vJR7JSXbnYzu31rJDjYZpA==',
      '0123456789abcdef': 'hBn+JwlGHvIIL9yceb3KRADmND8Q0KSKHIOfzSglJig=',
      xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx: 'SM7Oc/Aogw1gYhUCYNoDPkjOznPwKIMNYGIVAmDaAz4MzuubJVil4CoHaFqsR1Q4',
    };
    for (const [plain, cipher] of Object.entries(encrypted)) {
      expect(encryptor.encryptBase64(plain), plain).toBe(cipher);
      expect(encryptor.decryptStr(cipher), cipher).toBe(plain);
    }
  });

  it('解密：十六进制、宽松 Base64 与 URL 安全字母表', () => {
    const decrypted: Record<string, string> = {
      '': '',
      '6SAQOExK582dHFVSfjvmMg==': 'secret',
      '6SAQOExK582dHFVSfjvmMg': 'secret',
      ' 6SAQOExK582dHFVSfjvmMg==\n': 'secret',
      e92010384c4ae7cd9d1c55527e3be632: 'secret',
      E92010384C4AE7CD9D1C55527E3BE632: 'secret',
      'hBn-JwlGHvIIL9yceb3KRADmND8Q0KSKHIOfzSglJig=': '0123456789abcdef',
    };
    for (const [input, plain] of Object.entries(decrypted)) {
      expect(encryptor.decryptStr(input), JSON.stringify(input)).toBe(plain);
    }
    for (const input of ['6SAQOExK582dHFVSfjvmMg=={', 'zz6SAQOExK582dHFVSfjvmMg==', '92010384c4ae7cd9d1c55527e3be632', 'abc', 'AAAA', '6SAQOExK582dHFVSfjvm']) {
      expect(() => encryptor.decryptStr(input), input).toThrow();
    }
  });

  it('密钥只能是 16、24、32 字节', () => {
    expect(() => new Encryptor('short')).toThrow();
    expect(() => new Encryptor('x'.repeat(24))).not.toThrow();
    expect(() => new Encryptor('x'.repeat(32))).not.toThrow();
  });
});

describe('JDBC 地址', () => {
  it('解析', () => {
    const cases: Array<[string, string, Array<{ host: string; port: number }>, string]> = [
      ['jdbc:mysql://127.0.0.1:3306/ruoyi-vue-pro?useSSL=false&serverTimezone=Asia/Shanghai', 'mysql', [{ host: '127.0.0.1', port: 3306 }], 'ruoyi-vue-pro'],
      ['jdbc:mysql://db.example/yudao', 'mysql', [{ host: 'db.example', port: 3306 }], 'yudao'],
      ['jdbc:mysql://', 'mysql', [{ host: 'localhost', port: 3306 }], ''],
      ['jdbc:mysql://h1:3307,h2/x', 'mysql', [{ host: 'h1', port: 3307 }, { host: 'h2', port: 3306 }], 'x'],
      ['jdbc:mysql://[::1]:3310/x%20y', 'mysql', [{ host: '::1', port: 3310 }], 'x y'],
      ['jdbc:postgresql://127.0.0.1/yudao?sslmode=disable&currentSchema=s1', 'postgresql', [{ host: '127.0.0.1', port: 5432 }], 'yudao'],
      ['jdbc:postgresql://[::1]/', 'postgresql', [{ host: '::1', port: 5432 }], ''],
      ['jdbc:sqlserver://h;databaseName=x', 'sqlserver', [{ host: 'h', port: 1433 }], 'x'],
      ['jdbc:sqlserver://h:1444;encrypt=true;DATABASE={a;}}b};', 'sqlserver', [{ host: 'h', port: 1444 }], 'a;}b'],
      ['jdbc:sqlserver://', 'sqlserver', [{ host: 'localhost', port: 1433 }], ''],
    ];
    for (const [raw, kind, hosts, database] of cases) {
      expect(parseJdbcUrl(raw), raw).toMatchObject({ kind, hosts, database });
    }
    for (const raw of [
      '',
      ' jdbc:mysql://h/x',
      'JDBC:MYSQL://h/x',
      'jdbc:oracle:thin:@127.0.0.1:1521:xe',
      'jdbc:sqlserver://h\\inst;databaseName=x',
      'jdbc:sqlserver://h;databaseName',
      'jdbc:sqlserver://h;databaseName={x',
      'jdbc:mysql://user:pw@h/x',
      'jdbc:mysql://address=(host=h)(port=3306)/x',
      'jdbc:mysql://h:0/x',
      'jdbc:mysql://h:70000/x',
      'jdbc:mysql://h:abc/x',
      'jdbc:mysql://[::1/x',
      'jdbc:mysql://h/x?a=%zz',
      'jdbc:mysql://h/x?a=1;b=2',
    ]) {
      expect(parseJdbcUrl(raw), raw).toBeNull();
    }
  });

  it('Connector/J 的 sslMode 与 useSSL', () => {
    const cases: Record<string, string> = {
      '': 'preferred',
      'useSSL=false': 'disabled',
      'useSSL=true': 'required',
      'sslMode=DISABLED&useSSL=true': 'disabled',
      'sslMode=required': 'required',
      'sslMode=VERIFY_CA': 'verify',
      'sslMode=VERIFY_IDENTITY': 'verify',
      'sslMode=PREFERRED&useSSL=false': 'preferred',
    };
    for (const [query, expected] of Object.entries(cases)) {
      expect(mysqlTls(parseJdbcUrl(`jdbc:mysql://h/x?${query}`)!.params), query).toBe(expected);
    }
  });

  it('主库展示：JDBC 地址只保留白名单参数，不含密码', () => {
    expect(masterDataSource('mysql://ro%20ot:secret-pw@127.0.0.1:3306/yudao?charset=utf8mb4&tls=custom&password=leak&timezone=Asia%2FShanghai')).toEqual({
      url: 'jdbc:mysql://127.0.0.1:3306/yudao?charset=utf8mb4&timezone=Asia%2FShanghai',
      username: 'ro ot',
    });
    expect(masterDataSource('mariadb://u:p@h/db')).toEqual({ url: 'jdbc:mysql://h/db', username: 'u' });
    expect(masterDataSource('postgresql://u:p@h/db?sslmode=require&password=leak')).toEqual({ url: 'jdbc:postgresql://h/db?sslmode=require', username: 'u' });
    expect(masterDataSource('postgres://u%40x:p@h:5433/db')).toEqual({ url: 'jdbc:postgresql://h:5433/db', username: 'u@x' });
    expect(masterDataSource('sqlserver://u:p@h:1433/db?encrypt=true&trustServerCertificate=true')).toEqual({
      url: 'jdbc:sqlserver://h:1433;databaseName=db;encrypt=true;trustServerCertificate=true',
      username: 'u',
    });
    for (const raw of ['', 'redis://u:p@h/0', 'mysql:///db', 'postgres:///db', '::']) {
      expect(masterDataSource(raw), raw).toBeNull();
    }
  });

  it('不支持的地址与连不上的端口在超时之内失败', async () => {
    const start = Date.now();
    for (const raw of ['jdbc:oracle:thin:@127.0.0.1:1521:xe', 'jdbc:mysql://127.0.0.1:1/x', 'jdbc:postgresql://127.0.0.1:1/x', 'not a url']) {
      expect(await isConnectionOk(raw, 'u', 'p'), raw).toBe(false);
    }
    expect(Date.now() - start).toBeLessThan(10_000);
  }, 20_000);
});

describe('currentSchema 的启动参数（pg_split_opts 按 isspace 切分、反斜杠转义）', () => {
  it('反斜杠与各种空白都转义，整个值是一个 -c 参数', () => {
    expect(searchPathOption('s1')).toBe('-c search_path=s1');
    expect(searchPathOption('public, "销售 数据"')).toBe('-c search_path=public,\\ "销售\\ 数据"');
    expect(searchPathOption('"a\tb"')).toBe('-c search_path="a\\\tb"');
    expect(searchPathOption('"x\\y"\n\v\f\r')).toBe('-c search_path="x\\\\y"\\\n\\\v\\\f\\\r');
    // 解析得到的值与 currentSchema 原文一致：%09 解码成制表符
    expect(parseJdbcUrl('jdbc:postgresql://h/d?currentSchema=%22a%09b%22')?.params.get('currentSchema')).toBe('"a\tb"');
  });
});

describe('数据源配置路由与校验', () => {
  it('方法、路径与权限码', () => {
    const routes = registeredRoutes()
      .filter((route) => route.path.startsWith('/admin-api/infra/data-source-config/'))
      .map((route) => `${route.method} ${route.path.replace('/admin-api', '')} ${(route.access.permissions ?? []).join(',')}`)
      .sort();
    expect(routes).toEqual(
      [
        'POST /infra/data-source-config/create infra:data-source-config:create',
        'PUT /infra/data-source-config/update infra:data-source-config:update',
        'DELETE /infra/data-source-config/delete infra:data-source-config:delete',
        'DELETE /infra/data-source-config/delete-list infra:data-source-config:delete',
        'GET /infra/data-source-config/get infra:data-source-config:query',
        'GET /infra/data-source-config/list infra:data-source-config:query',
      ].sort(),
    );
  });

  it('四个字段 @NotNull', () => {
    const body = { id: null, name: 'n', url: 'u', username: 'u', password: '' };
    const message = (overrides: Record<string, unknown>): string => {
      try {
        validateDto(Object.assign(new DataSourceConfigSaveReqVO(), body, overrides));
      } catch (error) {
        return (error as ServiceException).message;
      }
      return 'ok';
    };
    expect(message({})).toBe('ok');
    expect(message({ name: null })).toBe('请求参数不正确:数据源名称不能为空');
    expect(message({ url: null })).toBe('请求参数不正确:数据源连接不能为空');
    expect(message({ username: null })).toBe('请求参数不正确:用户名不能为空');
    expect(message({ password: null })).toBe('请求参数不正确:密码不能为空');
  });
});
