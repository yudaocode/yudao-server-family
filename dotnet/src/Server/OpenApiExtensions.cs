using System.Reflection;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Text.Json.Serialization;
using Microsoft.AspNetCore.Mvc.Controllers;
using Microsoft.AspNetCore.OpenApi;
using Microsoft.OpenApi;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Validation;
using Yudao.Framework.Security;
using Yudao.Framework.Tenant;
using Yudao.Framework.Web.Binding;
using Yudao.Module.Infra.File;
using Yudao.Module.System.Auth;
using Yudao.Module.System.OAuth2;
using Yudao.Module.System.Sms;
using Yudao.Module.System.User;

namespace Yudao.Server;

/// <summary>由 MVC 的 ApiExplorer 生成文档，补充框架的自定义参数绑定与访问控制。</summary>
internal static class OpenApiExtensions
{
    public static void MapYudaoOpenApi(this WebApplication app) =>
        app.MapOpenApi("/v3/api-docs").WithMetadata(new PermitAllAttribute(), new NonApiEndpointAttribute(false));

    public static void AddYudaoOpenApi(this IServiceCollection services)
    {
        services.AddOpenApi(options =>
        {
            options.ShouldInclude = api => api.HttpMethod is not null and not "HEAD";
            options.AddDocumentTransformer((document, _, _) =>
            {
                document.Components ??= new();
                document.Components.SecuritySchemes = new Dictionary<string, IOpenApiSecurityScheme>
                {
                    ["Authorization"] = new OpenApiSecurityScheme { Type = SecuritySchemeType.Http, Scheme = "bearer" },
                    ["OAuth2Client"] = new OpenApiSecurityScheme { Type = SecuritySchemeType.Http, Scheme = "basic" }
                };
                return Task.CompletedTask;
            });
            options.AddOperationTransformer(DescribeOperationAsync);
            options.AddSchemaTransformer((schema, context, _) =>
            {
                if (schema.Properties is not null)
                {
                    foreach (var property in context.JsonTypeInfo.Properties)
                    {
                        if (property.AttributeProvider is not PropertyInfo info ||
                            !schema.Properties.TryGetValue(property.Name, out var item))
                        {
                            continue;
                        }
                        if (IsRequired(info))
                        {
                            (schema.Required ??= new HashSet<string>()).Add(property.Name);
                            if (item is OpenApiSchema value)
                            {
                                value.Type &= ~JsonSchemaType.Null;
                            }
                        }
                        if (item is OpenApiSchema text && info.GetCustomAttribute<LengthAttribute>() is { } length)
                        {
                            text.MinLength = length.Min;
                            text.MaxLength = length.Max;
                        }
                    }
                }
                if ((Nullable.GetUnderlyingType(context.JsonTypeInfo.Type) ?? context.JsonTypeInfo.Type) == typeof(DateTime))
                {
                    schema.Type = JsonSchemaType.Integer;
                    schema.Format = "int64";
                }
                return Task.CompletedTask;
            });
        });
    }

    private static bool IsRequired(PropertyInfo property) =>
        property.IsDefined(typeof(NotNullAttribute)) || property.IsDefined(typeof(NotEmptyAttribute)) || property.IsDefined(typeof(NotBlankAttribute));

    private static async Task DescribeOperationAsync(OpenApiOperation operation, OpenApiOperationTransformerContext context, CancellationToken cancellationToken)
    {
        if (context.Description.ActionDescriptor is not ControllerActionDescriptor action)
        {
            return;
        }
        // ApiExplorer 会把自定义 Binder 参数（含整个分页 VO）按一个可选查询参数导出，替换成实际绑定的字段。
        var customNames = action.MethodInfo.GetParameters()
            .Where(parameter => parameter.IsDefined(typeof(RequestParamAttribute)) || parameter.IsDefined(typeof(FromQueryObjectAttribute)))
            .Select(parameter => parameter.GetCustomAttribute<RequestParamAttribute>()?.Name ?? parameter.Name)
            .ToHashSet(StringComparer.OrdinalIgnoreCase);
        operation.Parameters = operation.Parameters?.Where(item => item.In != ParameterLocation.Query || !customNames.Contains(item.Name)).ToList();
        DescribeAccess(operation, context, action);
        await DescribeParametersAsync(operation, context, action, cancellationToken);
        DescribeStreamBody(operation, action);
    }

    private static void DescribeAccess(OpenApiOperation operation, OpenApiOperationTransformerContext context, ControllerActionDescriptor action)
    {
        var metadata = action.EndpointMetadata;
        var permitAll = metadata.Any(item => item is PermitAllAttribute or PathPermitAllAttribute);
        if (permitAll)
        {
            operation.AddExtension("x-permit-all", new JsonNodeExtension(true));
        }
        if (!permitAll || action.MethodInfo.Name == nameof(AuthController.LogoutAsync))
        {
            operation.Security = [new OpenApiSecurityRequirement { [new OpenApiSecuritySchemeReference("Authorization", context.Document)] = [] }];
            if (permitAll)
            {
                operation.Security.Add(new OpenApiSecurityRequirement());
                AddQuery(operation, "token", new OpenApiSchema { Type = JsonSchemaType.String }, false);
            }
        }
        if (permitAll && action.ControllerTypeInfo.AsType() == typeof(OAuth2OpenController))
        {
            // 客户端凭据放 Basic 请求头，或这两个参数
            operation.Security = [new OpenApiSecurityRequirement { [new OpenApiSecuritySchemeReference("OAuth2Client", context.Document)] = [] },
                new OpenApiSecurityRequirement()];
            AddQuery(operation, "client_id", new OpenApiSchema { Type = JsonSchemaType.String }, false);
            AddQuery(operation, "client_secret", new OpenApiSchema { Type = JsonSchemaType.String }, false);
        }
        if (metadata.OfType<PreAuthorizeScopeAttribute>().FirstOrDefault() is { } scope)
        {
            operation.AddExtension("x-scopes", new JsonNodeExtension(JsonSerializer.SerializeToNode(new[] { scope.Scope })!));
        }
        if (metadata.OfType<PreAuthorizeAttribute>().FirstOrDefault() is { } permission)
        {
            operation.AddExtension("x-permissions", new JsonNodeExtension(JsonSerializer.SerializeToNode(permission.Permissions)!));
        }
        if (metadata.Any(item => item is TenantIgnoreAttribute or NonApiEndpointAttribute))
        {
            operation.AddExtension("x-tenant-ignore", new JsonNodeExtension(true));
        }
        else
        {
            (operation.Parameters ??= []).Add(new OpenApiParameter
            {
                In = ParameterLocation.Header,
                Name = "tenant-id",
                Required = permitAll,
                Description = "匿名访问必填，已登录时默认取用户租户",
                Schema = new OpenApiSchema { Type = JsonSchemaType.Integer, Format = "int64" }
            });
        }
    }

    private static async Task DescribeParametersAsync(OpenApiOperation operation, OpenApiOperationTransformerContext context,
        ControllerActionDescriptor action, CancellationToken cancellationToken)
    {
        foreach (var parameter in action.MethodInfo.GetParameters())
        {
            if (parameter.GetCustomAttribute<RequestParamAttribute>() is { } request)
            {
                var type = parameter.ParameterType == typeof(LongList) ? typeof(long[]) : parameter.ParameterType;
                AddQuery(operation, request.Name!, await context.GetOrCreateSchemaAsync(type, cancellationToken: cancellationToken),
                    request.Required && request.DefaultValue is null);
            }
            if (parameter.GetCustomAttribute<FromQueryObjectAttribute>() is { } query)
            {
                foreach (var property in parameter.ParameterType.GetProperties().Where(item => item.CanWrite))
                {
                    var name = property.GetCustomAttribute<JsonPropertyNameAttribute>()?.Name ?? JsonNamingPolicy.CamelCase.ConvertName(property.Name);
                    var type = property.PropertyType;
                    // 查询使用格式化日期，响应的 DateTime 才使用毫秒时间戳。
                    var schema = type == typeof(DateTime?[]) ? new OpenApiSchema { Type = JsonSchemaType.Array, Items = new OpenApiSchema { Type = JsonSchemaType.String } }
                        : type == typeof(DateTime?) ? new OpenApiSchema { Type = JsonSchemaType.String }
                        : await context.GetOrCreateSchemaAsync(type, cancellationToken: cancellationToken);
                    AddQuery(operation, name, schema, query.Validate && property.DeclaringType != typeof(PageParam) && IsRequired(property));
                }
            }
        }
    }

    private static void DescribeStreamBody(OpenApiOperation operation, ControllerActionDescriptor action)
    {
        // 直接从 Servlet 请求流读取的文件和短信回调没有 MVC 参数。
        if (action.MethodInfo.Name is nameof(FileController.UploadFileAsync) or nameof(UserController.ImportExcelAsync))
        {
            var form = new OpenApiSchema
            {
                Type = JsonSchemaType.Object,
                Required = new HashSet<string> { "file" },
                Properties = new Dictionary<string, IOpenApiSchema> { ["file"] = new OpenApiSchema { Type = JsonSchemaType.String, Format = "binary" } }
            };
            if (action.MethodInfo.Name == nameof(FileController.UploadFileAsync))
            {
                AddQuery(operation, "directory", new OpenApiSchema { Type = JsonSchemaType.String }, false);
                form.Properties["directory"] = new OpenApiSchema { Type = JsonSchemaType.String };
            }
            operation.RequestBody = Body("multipart/form-data", form, true);
        }
        if (action.ControllerTypeInfo.AsType() == typeof(SmsCallbackController))
        {
            var required = action.MethodInfo.Name is nameof(SmsCallbackController.ReceiveHuaweiSmsStatusAsync) or nameof(SmsCallbackController.ReceiveQiniuSmsStatusAsync);
            operation.RequestBody = Body("*/*", new OpenApiSchema { Type = JsonSchemaType.String }, required);
        }
    }

    private static void AddQuery(OpenApiOperation operation, string name, IOpenApiSchema schema, bool required) =>
        (operation.Parameters ??= []).Add(new OpenApiParameter { Name = name, In = ParameterLocation.Query, Required = required, Schema = schema });

    private static OpenApiRequestBody Body(string mediaType, IOpenApiSchema schema, bool required) =>
        new() { Required = required, Content = new Dictionary<string, OpenApiMediaType> { [mediaType] = new() { Schema = schema } } };
}
