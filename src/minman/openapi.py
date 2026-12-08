import json
import re
from urllib.parse import urljoin, urlsplit

import requests

METHODS = ("get", "post", "put", "patch", "delete")
SPEC_PATHS = ("openapi.json", "swagger.json", "v3/api-docs", "swagger/v1/swagger.json", "/openapi.json", "/swagger.json", "/v3/api-docs")


def safe(text, fallback, limit=60):
    text = re.sub(r"[^A-Za-z0-9 _.-]+", " ", str(text or "")).replace("..", ".")
    return re.sub(r"\s+", " ", text).strip(" .")[:limit].strip() or fallback


def is_spec(data):
    return isinstance(data, dict) and isinstance(data.get("paths"), dict) and ("openapi" in data or "swagger" in data)


def fetch_spec(url, headers):
    if urlsplit(url).scheme not in ("http", "https"):
        raise ValueError("Enter an http or https URL.")
    response = requests.get(url, headers=headers, timeout=30)
    response.raise_for_status()
    try:
        if is_spec(response.json()):
            return response.json(), url
    except ValueError:
        pass
    # A docs page (Swagger UI / ReDoc): look for the spec link inside it, then common locations.
    linked = re.findall(r"""["']([^"'\s]*(?:openapi|swagger|api-docs)[^"'\s]*\.json)["']""", response.text)
    for candidate in dict.fromkeys(urljoin(url, path) for path in (*linked, *SPEC_PATHS)):
        try:
            found = requests.get(candidate, headers=headers, timeout=30)
            if found.ok and is_spec(found.json()):
                return found.json(), candidate
        except (requests.RequestException, ValueError):
            continue
    raise ValueError("No OpenAPI/Swagger JSON found at that URL. Try the direct link to openapi.json.")


def resolve(node, spec):
    for _ in range(20):
        if not (isinstance(node, dict) and isinstance(node.get("$ref"), str)):
            break
        target = spec
        for part in node["$ref"].lstrip("#/").split("/"):
            target = target.get(part.replace("~1", "/").replace("~0", "~"), {}) if isinstance(target, dict) else {}
        node = target
    return node


def example(schema, spec, depth=0):
    schema = resolve(schema, spec)
    if depth > 6 or not isinstance(schema, dict):
        return None
    for key in ("example", "default"):
        if key in schema:
            return schema[key]
    if schema.get("enum"):
        return schema["enum"][0]
    if schema.get("allOf"):
        merged = {}
        for part in schema["allOf"]:
            value = example(part, spec, depth + 1)
            if isinstance(value, dict):
                merged.update(value)
        return merged
    for key in ("oneOf", "anyOf"):
        if schema.get(key):
            return example(schema[key][0], spec, depth + 1)
    kind = schema.get("type")
    kind = kind[0] if isinstance(kind, list) else kind
    if kind == "object" or "properties" in schema:
        return {name: example(prop, spec, depth + 1) for name, prop in schema.get("properties", {}).items()}
    if kind == "array":
        return [example(schema.get("items", {}), spec, depth + 1)]
    return {"string": "string", "integer": 0, "number": 0, "boolean": False}.get(kind)


def base_url(spec, spec_url):
    if "swagger" in spec:
        base = f"{(spec.get('schemes') or ['https'])[0]}://{spec['host']}" if spec.get("host") else ""
        base += spec.get("basePath", "")
    else:
        base = ((spec.get("servers") or [{}])[0].get("url") or "")
    return urljoin(spec_url, base or "/").rstrip("/")


def convert(spec, spec_url):
    items, used = [], {}
    for path, path_item in spec["paths"].items():
        path_item = resolve(path_item, spec)
        if not isinstance(path_item, dict):
            continue
        for method in METHODS:
            operation = path_item.get(method)
            if not isinstance(operation, dict):
                continue
            parameters = [resolve(p, spec) for p in (*path_item.get("parameters", []), *operation.get("parameters", []))]
            rows = {"query": [], "header": []}
            body = None
            for param in (p for p in parameters if isinstance(p, dict)):
                where = param.get("in")
                if where in rows:
                    value = param.get("example", example(param.get("schema", param), spec))
                    rows[where].append({"key": param.get("name", ""), "value": "" if value is None else str(value), "enabled": bool(param.get("required"))})
                elif where == "body":
                    body = example(param.get("schema"), spec)
            content = resolve(operation.get("requestBody"), spec).get("content", {}) if operation.get("requestBody") else {}
            json_type = next((kind for kind in content if "json" in kind), None)
            if json_type:
                media = content[json_type]
                body = media.get("example", example(media.get("schema"), spec))
            tag = safe((operation.get("tags") or ["default"])[0], "default")
            name = safe(operation.get("summary") or operation.get("operationId") or f"{method} {path}", method.upper())
            taken = used.setdefault(tag.lower(), set())
            unique, number = name, 2
            while unique.lower() in taken:
                unique, number = f"{name[:55]} {number}", number + 1
            taken.add(unique.lower())
            items.append((tag, unique, {
                "name": unique, "method": method.upper(),
                "url": "{{base_url}}" + re.sub(r"\{([^}]+)\}", r"{{\1}}", path),
                "params": rows["query"], "headers": rows["header"], "auth": {"type": "tokenbox"},
                "body_type": "json" if body is not None else "none",
                "body": json.dumps(body, indent=2) if body is not None else "", "form": [],
            }))
    return safe(spec.get("info", {}).get("title"), "API", 50), base_url(spec, spec_url), items
