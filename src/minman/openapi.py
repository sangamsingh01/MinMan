import json
import re
from urllib.parse import quote, urljoin, urlsplit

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
    if isinstance(schema.get("examples"), list) and schema["examples"]:
        return schema["examples"][0]
    if schema.get("enum"):
        return schema["enum"][0]
    if schema.get("allOf"):
        merged = {}
        for part in schema["allOf"]:
            value = example(part, spec, depth + 1)
            if isinstance(value, dict):
                merged.update(value)
        # Properties declared next to allOf belong to the same object.
        for name, prop in schema.get("properties", {}).items():
            merged[name] = example(prop, spec, depth + 1)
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


def media_example(media, spec):
    """Example for a parameter or a requestBody media type: example, then examples, then the schema."""
    media = resolve(media, spec)
    if not isinstance(media, dict):
        return None
    if "example" in media:
        return media["example"]
    samples = media.get("examples")
    for sample in (samples.values() if isinstance(samples, dict) else samples if isinstance(samples, list) else []):
        sample = resolve(sample, spec)
        if isinstance(sample, dict) and "value" in sample:
            return sample["value"]
        if not isinstance(sample, dict):
            return sample
    if "schema" in media:
        return example(media["schema"], spec)
    content = media.get("content")
    if isinstance(content, dict) and content:
        return media_example(next(iter(content.values())), spec)
    return example(media, spec)  # Swagger 2 parameters keep type/items/default on the parameter itself.


def text(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, (dict, list)):
        return json.dumps(value)
    return str(value)


def operation_parameters(path_item, operation, spec):
    """Path-level parameters overridden by operation-level ones with the same name and location."""
    merged = {}
    for param in (*path_item.get("parameters", []), *operation.get("parameters", [])):
        param = resolve(param, spec)
        if isinstance(param, dict) and param.get("name"):
            merged[(param["name"], param.get("in"))] = param
    return list(merged.values())


def preferred_type(types):
    types = list(types or [])
    return next((kind for kind in types if "json" in kind), types[0] if types else None)


def response_type(operation, spec):
    if "swagger" in spec:
        return preferred_type(operation.get("produces", spec.get("produces")))
    responses = operation.get("responses") if isinstance(operation.get("responses"), dict) else {}
    for code in sorted(responses, key=lambda code: (not str(code).startswith("2"), str(code))):
        response = resolve(responses[code], spec)
        content = response.get("content") if isinstance(response, dict) else None
        if isinstance(content, dict) and content:
            return preferred_type(content)
    return None


def api_key_headers(operation, spec):
    schemes = spec.get("securityDefinitions") or spec.get("components", {}).get("securitySchemes", {})
    names = []
    for requirement in operation.get("security", spec.get("security", [])) or []:
        for scheme in (requirement if isinstance(requirement, dict) else {}):
            scheme = resolve(schemes.get(scheme), spec)
            if isinstance(scheme, dict) and scheme.get("type") == "apiKey" and scheme.get("in") == "header" and scheme.get("name"):
                names.append(scheme["name"])
    return names


def form_rows(schema, spec, required=()):
    schema = resolve(schema, spec)
    values = example(schema, spec)
    properties = dict(schema.get("properties", {})) if isinstance(schema, dict) else {}
    for part in (schema.get("allOf", []) if isinstance(schema, dict) else []):
        part = resolve(part, spec)
        if isinstance(part, dict):
            properties.update(part.get("properties", {}))
            required = (*required, *part.get("required", []))
    required = {*required, *(schema.get("required", []) if isinstance(schema, dict) else [])}
    rows = []
    for name, prop in properties.items():
        prop = resolve(prop, spec)
        is_file = isinstance(prop, dict) and (prop.get("format") == "binary" or prop.get("type") == "file")
        value = values.get(name) if isinstance(values, dict) else None
        rows.append({"key": name, "value": "" if is_file else text(value), "enabled": name in required or not required,
                     "type": "file" if is_file else "text"})
    return rows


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
            rows = {"query": [], "header": []}
            path_values, cookies, form, form_type = {}, [], [], None
            body, raw_text, body_media = None, False, None
            for param in operation_parameters(path_item, operation, spec):
                where, name = param.get("in"), param["name"]
                if where == "body":
                    body = example(param.get("schema"), spec)
                    body_media = preferred_type(operation.get("consumes", spec.get("consumes")))
                    continue
                value = media_example(param, spec)
                if where in rows:
                    rows[where].append({"key": name, "value": text(value), "enabled": bool(param.get("required"))})
                elif where == "path":
                    # Fill the URL with the documented example; otherwise leave a {{name}} placeholder to edit.
                    explicit = any(key in param or key in (resolve(param.get("schema"), spec) or {}) for key in ("example", "examples", "default", "enum"))
                    path_values[name] = quote(text(value), safe="") if explicit and value is not None else None
                elif where == "cookie":
                    cookies.append(f"{name}={text(value)}")
                elif where == "formData":
                    is_file = param.get("type") == "file"
                    form.append({"key": name, "value": "" if is_file else text(value), "enabled": bool(param.get("required")),
                                 "type": "file" if is_file else "text"})
                    if is_file or "multipart/form-data" in operation.get("consumes", spec.get("consumes", [])):
                        form_type = "formdata"
                    form_type = form_type or "urlencoded"
            if cookies:
                rows["header"].append({"key": "Cookie", "value": "; ".join(cookies), "enabled": True})
            request_body = resolve(operation.get("requestBody"), spec)
            content = request_body.get("content", {}) if isinstance(request_body, dict) else {}
            json_type = next((kind for kind in content if "json" in kind), None)
            if json_type:
                body, body_media = media_example(content[json_type], spec), json_type
            elif "application/x-www-form-urlencoded" in content or "multipart/form-data" in content:
                form_type = "urlencoded" if "application/x-www-form-urlencoded" in content else "formdata"
                media = resolve(content["application/x-www-form-urlencoded" if form_type == "urlencoded" else "multipart/form-data"], spec)
                form = form_rows(media.get("schema", {}), spec)
            elif content:
                body_media = next(iter(content))
                body, raw_text = media_example(content[body_media], spec), True
                if body is not None and not isinstance(body, str):
                    body = json.dumps(body, indent=2)
            declared = {row["key"].lower() for row in rows["header"]}
            # Form bodies are left out: the sender adds their Content-Type with the multipart boundary.
            extra = [("Content-Type", body_media if body is not None and not form_type else None, True),
                     ("Accept", response_type(operation, spec), True),
                     *((name, "", False) for name in api_key_headers(operation, spec))]
            for key, value, enabled in extra:
                if value is not None and key.lower() not in declared:
                    rows["header"].append({"key": key, "value": value, "enabled": enabled})
                    declared.add(key.lower())
            tag = safe((operation.get("tags") or ["default"])[0], "default")
            name = safe(operation.get("summary") or operation.get("operationId") or f"{method} {path}", method.upper())
            taken = used.setdefault(tag.lower(), set())
            unique, number = name, 2
            while unique.lower() in taken:
                unique, number = f"{name[:55]} {number}", number + 1
            taken.add(unique.lower())
            url = re.sub(r"\{([^}]+)\}", lambda match: path_values.get(match.group(1)) or "{{" + match.group(1) + "}}", path)
            if form_type:
                body_type, body_text = form_type, ""
            elif body is not None:
                body_type = "text" if raw_text else "json"
                body_text = body if isinstance(body, str) else json.dumps(body, indent=2)
            else:
                body_type, body_text = "none", ""
            items.append((tag, unique, {
                "name": unique, "method": method.upper(),
                "url": "{{base_url}}" + url,
                "params": rows["query"], "headers": rows["header"], "auth": {"type": "tokenbox"},
                "body_type": body_type, "body": body_text, "form": form,
            }))
    return safe(spec.get("info", {}).get("title"), "API", 50), base_url(spec, spec_url), items
