"""补充自定义 Servlet 参数绑定的 OpenAPI 元数据，不改变 FastAPI 的请求解析与校验顺序。"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any, get_args, get_origin

from fastapi import FastAPI
from pydantic import BaseModel, TypeAdapter

from app.framework.apilog.routes import lookup_route
from app.framework.common.pojo import PageResult
from app.framework.web.request import ReqModel
from app.framework.web.validation import Length, NotBlank, NotEmpty, NotNull, Pattern, Size

Schema = dict[str, Any]


def query_parameters(query: dict[str, Any]) -> list[Schema]:
    parameters = []
    for name, annotation in query.items():
        optional = type(None) in get_args(annotation)
        schema = TypeAdapter(get_args(annotation)[0] if optional else annotation).json_schema()
        parameters.append({"name": name, "in": "query", "required": not optional, "schema": schema})
    return parameters


def request_body(media_type: str, schema: Schema, required: bool = True) -> Schema:
    return {"required": required, "content": {media_type: {"schema": schema}}}


def upload_body(directory: bool) -> Schema:
    properties = {"file": {"type": "string", "format": "binary"}}
    if directory:
        properties["directory"] = {"type": "string"}
    return request_body("multipart/form-data", {"type": "object", "required": ["file"], "properties": properties})


def json_response(description: str, schema: Schema) -> Schema:
    return {"200": {"description": description, "content": {"application/json": {"schema": schema}}}}


def common_result(data: Schema) -> Schema:
    properties = {"code": {"type": "integer"}, "msg": {"type": "string"}, "data": {"anyOf": [data, {"type": "null"}]}}
    return json_response("通用返回结果", {"type": "object", "properties": properties})


def nested_models(annotation: Any) -> Iterator[type[BaseModel]]:
    """注解里引用的模型：`X`、`X | None`、`list[X]`、`PageResult[X]` 等逐层展开。"""
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        yield annotation
    for argument in get_args(annotation):
        yield from nested_models(argument)


def result_schema(annotation: Any) -> Schema:
    """响应 data 的 schema，模型写成引用，分页写成 `{list, total}`。"""
    arguments = get_args(annotation)
    if get_origin(annotation) is PageResult:
        items = {"type": "array", "items": result_schema(arguments[0])}
        properties = {"list": items, "total": {"type": "integer", "format": "int64"}}
        return {"type": "object", "required": ["list", "total"], "properties": properties}
    if get_origin(annotation) is list:
        return {"type": "array", "items": result_schema(arguments[0])}
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return {"$ref": f"#/components/schemas/{annotation.__name__}"}
    return TypeAdapter(annotation).json_schema()


def _wire_times(node: Any, response: bool) -> None:
    """时间按线格式描述：日期时间是毫秒时间戳，响应里的日期、时间是整数数组（见 framework.web.encoding）。"""
    if isinstance(node, list):
        for item in node:
            _wire_times(item, response)
    elif isinstance(node, dict):
        kind = node.get("format")
        if kind == "date-time":
            node.update(type="integer", format="int64")
        elif response and kind in ("date", "time"):
            del node["format"]
            node.update(type="array", items={"type": "integer"})
        for value in node.values():
            _wire_times(value, response)


def model_schema(model: type[BaseModel], schemas: Schema) -> None:
    schema = model.model_json_schema(ref_template="#/components/schemas/{model}")
    definitions = schema.pop("$defs", {})
    if "$ref" in schema:
        schema = definitions.pop(model.__name__)  # 引用自身的模型（树）
    schemas[model.__name__] = schema
    _wire_times(schema["properties"], not issubclass(model, ReqModel))
    required = set(schema.get("required", []))
    for key, field in model.model_fields.items():
        for nested in nested_models(field.annotation):
            if nested.__name__ not in schemas:
                model_schema(nested, schemas)
        name = field.alias or key
        prop = schema["properties"][name]
        for rule in field.metadata:
            if isinstance(rule, (NotNull, NotEmpty, NotBlank)):
                required.add(name)
                prop.pop("default", None)
                if "anyOf" in prop:
                    choices = [choice for choice in prop["anyOf"] if choice.get("type") != "null"]
                    if len(choices) == 1:
                        prop.pop("anyOf")
                        prop.update(choices[0])
            if isinstance(rule, (Length, Size)):
                prop.update(minLength=rule.min, maxLength=rule.max)
            if isinstance(rule, Pattern):
                prop["pattern"] = rule.regexp
    if required:
        schema["required"] = sorted(required)
    for name, definition in definitions.items():
        schemas.setdefault(name, definition)  # 枚举等不是模型的定义


class YudaoFastAPI(FastAPI):
    """沿用 FastAPI 文档缓存。首次导出时合并请求和响应 VO 的 Pydantic schema。"""

    def openapi(self) -> Schema:
        if self.openapi_schema is not None:
            return self.openapi_schema
        document = super().openapi()
        components = document.setdefault("components", {})
        components["securitySchemes"] = {"Authorization": {"type": "http", "scheme": "bearer"}}
        schemas = components.setdefault("schemas", {})
        for model in self.state.route_group.models.values():
            model_schema(model, schemas)
        # 分组与说明取 Java 的 @Tag、@Operation，与 API 访问日志共用一张表；生成的代码经 register_routes 登记
        for path, operations in document["paths"].items():
            for method, operation in operations.items():
                if metadata := lookup_route(method.upper(), path):
                    operation.update(tags=[metadata.module], summary=metadata.name)
        return document
