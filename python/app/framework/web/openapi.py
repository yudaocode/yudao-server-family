"""补充自定义 Servlet 参数绑定的 OpenAPI 元数据，不改变 FastAPI 的请求解析与校验顺序。"""

from __future__ import annotations

from typing import Any, get_args

from fastapi import FastAPI
from pydantic import BaseModel, TypeAdapter

from app.framework.web.validation import Length, NotBlank, NotEmpty, NotNull, Pattern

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


def common_result(data: Schema) -> Schema:
    properties = {"code": {"type": "integer"}, "msg": {"type": "string"}, "data": {"anyOf": [data, {"type": "null"}]}}
    schema = {"type": "object", "properties": properties}
    return {"200": {"description": "通用返回结果", "content": {"application/json": {"schema": schema}}}}


def model_schema(model: type[BaseModel], schemas: Schema) -> None:
    schema = model.model_json_schema(ref_template="#/components/schemas/{model}")
    for name, nested in schema.pop("$defs", {}).items():
        schemas.setdefault(name, nested)
    schemas[model.__name__] = schema
    required = set(schema.get("required", []))
    for key, field in model.model_fields.items():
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
            if isinstance(rule, Length):
                prop.update(minLength=rule.min, maxLength=rule.max)
            if isinstance(rule, Pattern):
                prop["pattern"] = rule.regexp
        if prop.get("format") == "date-time":
            prop.update(type="integer", format="int64")
    if required:
        schema["required"] = sorted(required)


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
        return document
