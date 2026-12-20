import { Controller, Inject } from '@nestjs/common';

import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { JsonBody } from '../../framework/web/binding/request-body.js';
import { AUTHENTICATED, requirePermission, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { type CommonResult, success } from '../../framework/common/pojo/common-result.js';
import { postResp, type PostRespVO, PostSaveReqVO, postSimple, type PostSimpleRespVO } from './post.dto.js';
import { PostService } from './post.service.js';

/** 导出 Excel 在 Excel 阶段实现。 */
@Controller()
export class PostController {
  constructor(@Inject(PostService) private readonly posts: PostService) {}

  @Route('POST', '/system/post/create', requirePermission('system:post:create'))
  async createPost(@Ctx() ctx: WebContext, @JsonBody(PostSaveReqVO) req: PostSaveReqVO): Promise<CommonResult<bigint>> {
    const ts = await ctx.tenantScope();
    return success(await this.posts.createPost(ts, ctx.client().operator, req));
  }

  @Route('PUT', '/system/post/update', requirePermission('system:post:update'))
  async updatePost(@Ctx() ctx: WebContext, @JsonBody(PostSaveReqVO) req: PostSaveReqVO): Promise<CommonResult<boolean>> {
    const ts = await ctx.tenantScope();
    await this.posts.updatePost(ts, ctx.client().operator, req);
    return success(true);
  }

  @Route('DELETE', '/system/post/delete', requirePermission('system:post:delete'))
  async deletePost(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    await this.posts.deletePost(ts, ctx.client().operator, id);
    return success(true);
  }

  @Route('DELETE', '/system/post/delete-list', requirePermission('system:post:delete'))
  async deletePostList(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const ids = ctx.requiredLongList('ids');
    const ts = await ctx.tenantScope();
    await this.posts.deletePostList(ts, ctx.client().operator, ids.values);
    return success(true);
  }

  @Route('GET', '/system/post/get', requirePermission('system:post:query'))
  async getPost(@Ctx() ctx: WebContext): Promise<CommonResult<PostRespVO | null>> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    const post = await this.posts.getPost(ts, id);
    return success(post === null ? null : postResp(post));
  }

  @Route('GET', '/system/post/list-all-simple', AUTHENTICATED)
  getSimplePostListAll(@Ctx() ctx: WebContext): Promise<CommonResult<PostSimpleRespVO[]>> {
    return this.simpleList(ctx);
  }

  @Route('GET', '/system/post/simple-list', AUTHENTICATED)
  getSimplePostList(@Ctx() ctx: WebContext): Promise<CommonResult<PostSimpleRespVO[]>> {
    return this.simpleList(ctx);
  }

  private async simpleList(ctx: WebContext): Promise<CommonResult<PostSimpleRespVO[]>> {
    const ts = await ctx.tenantScope();
    return success((await this.posts.getSimplePostList(ts)).map(postSimple));
  }

  /** PostPageReqVO（@Validated）。 */
  @Route('GET', '/system/post/page', requirePermission('system:post:query'))
  async getPostPage(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<PostRespVO>>> {
    const query = ctx.query();
    const page = query.page(true);
    const code = query.string('code');
    const name = query.string('name');
    const status = query.int('status');
    query.done();
    const ts = await ctx.tenantScope();
    const result = await this.posts.getPostPage(ts, { page, code, name, status });
    return success({ list: result.list.map(postResp), total: result.total });
  }
}
