<?php

declare(strict_types=1);

namespace app\system\auth;

use app\framework\common\pojo\PageResult;
use app\framework\config\YudaoConfig;
use app\framework\web\binding\QueryBinder;
use app\framework\web\ClientInfo;
use app\framework\web\HttpRequest;
use app\framework\web\Responses;
use app\framework\web\ResponseVO;
use app\framework\web\WebSecurity;
use app\system\enums\LoginLogType;
use app\system\oauth2\OAuth2TokenService;
use OpenApi\Attributes as OA;
use think\Response;

final class OAuth2TokenController
{
    public function __construct(
        private readonly OAuth2TokenService $tokens,
        private readonly AuthService $auth,
        private readonly YudaoConfig $config,
    ) {}

    /**
     * OAuth2AccessTokenPageReqVO（@Valid）：userId、userType、clientId 与分页参数。
     */
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'userId', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'userType', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'clientId', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[ResponseVO(OAuth2TokenService::class, 'toRespVO', page: true)]
    public function getAccessTokenPage(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $page = $binder->page(true);
        $userId = $binder->long('userId');
        $userType = $binder->int('userType');
        $clientId = $binder->string('clientId');
        $binder->check();
        $scope = WebSecurity::tenantScope($request);
        [$total, $rows] = $this->tokens->getAccessTokenPage($scope, $page, $userId, $userType, $clientId);

        return Responses::success(PageResult::of($total, $rows, static fn(array $row): array => $row));
    }

    #[OA\Parameter(name: 'accessToken', in: 'query', required: true, schema: new OA\Schema(type: 'string'))]
    #[ResponseVO('bool')]
    public function deleteAccessToken(HttpRequest $request): Response
    {
        $accessToken = $request->parameters()->requiredString('accessToken');

        return $this->logout($request, [$accessToken]);
    }

    #[OA\Parameter(name: 'accessTokens', in: 'query', required: true, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'string')))]
    #[ResponseVO('bool')]
    public function deleteAccessTokenList(HttpRequest $request): Response
    {
        $accessTokens = $request->parameters()->requiredStringList('accessTokens');

        return $this->logout($request, $accessTokens);
    }

    /**
     * 逐个按 AdminAuthService#logout(accessToken, LOGOUT_DELETE) 删除，前面的删除不因后面的失败回滚（同 Java，没有事务）。
     * 令牌不存在或不属于请求租户时什么都不做。
     *
     * @param list<string> $accessTokens
     */
    private function logout(HttpRequest $request, array $accessTokens): Response
    {
        $scope = WebSecurity::tenantScope($request);
        $client = new LoginClient(ClientInfo::ip($request), ClientInfo::userAgent($request), WebSecurity::loginUser($request)?->id);
        foreach ($accessTokens as $accessToken) {
            $this->auth->logout($scope, $client, $accessToken, LoginLogType::LOGOUT_DELETE);
        }

        return Responses::success(true);
    }
}
