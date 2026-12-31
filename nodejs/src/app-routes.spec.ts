import 'reflect-metadata';

import { describe, expect, it } from 'vitest';

import { AppModule } from './app.module.js';
import { hasRouteMeta } from './framework/apilog/routes.js';
import { registeredRoutes } from './framework/web/route.js';

describe('API 访问日志的路由元数据', () => {
  it('每条登记的 /admin-api、/app-api 路由都在从 Java 生成的路由表里', () => {
    // 导入 AppModule 会加载全部控制器，@Route 在装饰时登记路由
    expect(AppModule).toBeDefined();
    const api = registeredRoutes().filter((route) => route.path.startsWith('/admin-api') || route.path.startsWith('/app-api'));
    expect(api.length).toBeGreaterThan(50);
    const missing = api.filter((route) => !hasRouteMeta(route.method, route.path)).map((route) => `${route.method} ${route.path}`);
    // 漏登记时访问日志没有模块、操作名，@ApiAccessLog 的配置与有意多删的键也会失效
    expect(missing).toEqual([]);
    expect(hasRouteMeta('GET', '/admin-api/infra/job/get-next-times')).toBe(true);
    expect(hasRouteMeta('GET', '/admin-api/infra/job/get_next_times')).toBe(false);
  });
});
