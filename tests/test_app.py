import io
import json
import zipfile

import pytest
import requests

from minman import __version__, openapi
from minman.app import app
from minman.storage import configure


@pytest.fixture
def client(tmp_path):
    configure(tmp_path)
    return app.test_client()


class FakeResponse:
    status_code, reason, content, text = 200, "OK", b'{"ok": true}', '{"ok": true}'
    headers = {"Content-Type": "application/json"}

    def json(self):
        return {"ok": True}

    def iter_content(self, chunk_size):
        yield self.content

    def close(self):
        pass


@pytest.fixture
def sent(monkeypatch):
    calls = []

    def fake_request(method, url, **kwargs):
        calls.append({"method": method, "url": url, **kwargs})
        return FakeResponse()

    monkeypatch.setattr(requests, "request", fake_request)
    return calls


def test_rejects_foreign_host(client):
    assert client.get("/api/tree", headers={"Host": "evil.example"}).status_code == 403


def test_rejects_foreign_origin(client, sent):
    response = client.post("/api/send", json={"url": "https://example.com"}, headers={"Origin": "https://evil.example"})
    assert response.status_code == 403
    assert client.delete("/api/folders/x", headers={"Origin": "http://localhost:3326"}).status_code == 403
    assert not sent


def test_allows_same_origin(client, sent):
    origin = "http://localhost"
    response = client.post("/api/send", json={"url": "https://example.com"}, headers={"Origin": origin})
    assert response.status_code == 200


def test_rejects_large_request(client):
    response = client.post("/api/send", data=b"x" * (50 * 1024 * 1024 + 1), content_type="application/json")
    assert response.status_code == 413
    assert "too large" in response.get_json()["error"]


def test_rejects_large_response(client, monkeypatch):
    from minman import http_client
    monkeypatch.setattr(http_client, "MAX_RESPONSE_BYTES", 5)
    monkeypatch.setattr(requests, "request", lambda *args, **kwargs: FakeResponse())
    response = client.post("/api/send", json={"url": "https://example.com"})
    assert response.status_code == 400
    assert "larger than" in response.get_json()["error"]


def test_serves_ui(client):
    response = client.get("/")
    assert response.status_code == 200
    assert b"<html" in response.data.lower()
    response.close()


def test_about(client):
    assert client.get("/api/about").get_json() == {"version": __version__}


def test_rejects_unsafe_names(client):
    assert client.post("/api/folders", json={"name": ".."}).status_code == 400
    assert client.get("/api/requests/../secret").status_code == 400


def test_request_lifecycle(client):
    assert client.post("/api/folders", json={"name": "Users"}).status_code == 201
    assert client.post("/api/folders", json={"name": "Admin", "parent": "Users"}).status_code == 201
    saved = client.put("/api/requests/Users/List", json={
        "method": "GET", "url": "{{base_url}}/users",
        "form": [{"key": "f", "type": "file", "filename": "a.txt", "content": "c2VjcmV0"}],
    }).get_json()
    assert saved["name"] == "List"
    assert saved["form"] == [{"key": "f", "type": "file", "filename": "a.txt"}]
    assert client.get("/api/tree").get_json() == {
        "Users": [{"name": "List", "method": "GET"}], "Users/Admin": [],
    }

    assert client.post("/api/responses/Users/List", json={"status": 200, "body": "x"}).get_json()["version"] == 1
    assert client.post("/api/responses/Users/List", json={"status": 201}).get_json()["version"] == 2
    assert client.get("/api/responses/Users/List?version=2").get_json()["response"]["status"] == 201
    assert client.post("/api/responses/Users/List", json={"status": 202}).get_json()["version"] == 3
    assert client.post("/api/responses/Users/List", json={"status": 203}).get_json()["version"] == 4
    assert client.delete("/api/responses/Users/List?version=3&version=4").get_json() == {"deleted": [3, 4]}
    assert client.delete("/api/responses/Users/List?version=3").status_code == 404
    assert client.delete("/api/responses/Users/List?version=1&version=9").status_code == 404
    assert client.delete("/api/responses/Users/List").status_code == 404
    assert [item["version"] for item in client.get("/api/responses/Users/List").get_json()] == [1, 2]

    assert client.post("/api/rename", json={"kind": "request", "folder": "Users", "name": "List", "new_name": "All"}).get_json() == {"folder": "Users", "name": "All"}
    assert [item["version"] for item in client.get("/api/responses/Users/All").get_json()] == [1, 2]
    assert client.post("/api/duplicate", json={"kind": "request", "folder": "Users", "name": "All"}).get_json()["name"] == "All copy"
    assert client.post("/api/move", json={"folder": "Users", "name": "All", "target": "Users/Admin"}).status_code == 200
    assert len(client.get("/api/responses/Users/Admin/All").get_json()) == 2

    assert client.post("/api/rename", json={"kind": "folder", "folder": "Users", "new_name": "People"}).get_json() == {"folder": "People"}
    assert client.delete("/api/requests/People/Admin/All").status_code == 200
    assert client.get("/api/responses/People/Admin/All").get_json() == []
    assert client.delete("/api/folders/People").status_code == 200
    assert client.get("/api/tree").get_json() == {}


def test_export_and_import_folder(client):
    client.post("/api/folders", json={"name": "Users"})
    client.put("/api/requests/Users/List", json={"method": "POST"})
    exported = client.get("/api/export/Users")
    assert exported.status_code == 200
    with zipfile.ZipFile(io.BytesIO(exported.data)) as archive:
        assert archive.namelist() == ["Users/List.json"]

    files = [{"path": "Users/Sub/Get.json", "content": '{"method": "GET"}'}]
    assert client.post("/api/import", json={"files": files}).get_json() == {"folder": "Users copy"}
    assert client.get("/api/tree").get_json()["Users copy/Sub"] == [{"name": "Get", "method": "GET"}]
    assert client.post("/api/import", json={"files": [{"path": "../x.json", "content": "{}"}]}).status_code == 400


OPENAPI = {
    "openapi": "3.0.0", "info": {"title": "Pet Store"},
    "paths": {"/pets/{id}": {
        "parameters": [{"name": "id", "in": "path", "required": True}],
        "get": {"tags": ["pets"], "summary": "Get pet", "parameters": [{"name": "full", "in": "query", "schema": {"type": "boolean"}}]},
        "put": {"tags": ["pets"], "operationId": "updatePet", "requestBody": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/Pet"}}}}},
    }},
    "components": {"schemas": {"Pet": {"type": "object", "properties": {"name": {"type": "string"}, "tags": {"type": "array", "items": {"type": "integer"}}}}}},
}
SWAGGER = {"swagger": "2.0", "host": "old.test", "basePath": "/v1", "paths": {"/ping": {"post": {"parameters": [{"in": "body", "name": "b", "schema": {"type": "object", "properties": {"ok": {"type": "boolean"}}}}]}}}}


def test_import_openapi(client, monkeypatch):
    pages = {"https://api.test/docs": "<script>SwaggerUIBundle({url: '/openapi.json'})</script>", "https://api.test/openapi.json": OPENAPI, "https://old.test/spec": SWAGGER}

    class Page:
        def __init__(self, url):
            self.body, self.ok = pages.get(url), url in pages
            self.text = self.body if isinstance(self.body, str) else ""

        def raise_for_status(self):
            pass

        def json(self):
            if not isinstance(self.body, dict):
                raise ValueError("not json")
            return self.body

    monkeypatch.setattr(requests, "get", lambda url, **kwargs: Page(url))
    result = client.post("/api/import-openapi", json={"url": "https://api.test/docs"}).get_json()
    assert result == {"folder": "Pet Store", "count": 2, "base_url": "https://api.test"}
    assert client.get("/api/tree").get_json()["Pet Store/pets"] == [{"name": "Get pet", "method": "GET"}, {"name": "updatePet", "method": "PUT"}]
    get_pet = client.get("/api/requests/Pet Store/pets/Get pet").get_json()
    assert get_pet["url"] == "{{base_url}}/pets/{{id}}"
    assert get_pet["params"] == [{"key": "full", "value": "false", "enabled": False}]
    assert client.get("/api/requests/Pet Store/pets/updatePet").get_json()["body"] == '{\n  "name": "string",\n  "tags": [\n    0\n  ]\n}'

    assert client.post("/api/import-openapi", json={"url": "https://api.test/openapi.json"}).get_json()["folder"] == "Pet Store_copy"
    swagger = client.post("/api/import-openapi", json={"url": "https://old.test/spec"}).get_json()
    assert swagger == {"folder": "API", "count": 1, "base_url": "https://api.test"}
    assert client.get("/api/requests/API/default/post ping").get_json()["body"] == '{\n  "ok": false\n}'
    assert client.post("/api/import-openapi", json={"url": "https://none.test"}).status_code == 400


def test_openapi_keeps_every_parameter():
    spec = {
        "openapi": "3.0.0",
        "paths": {"/users/{id}/{slot}": {
            "parameters": [{"$ref": "#/components/parameters/Id"}, {"name": "slot", "in": "path", "required": True, "schema": {"type": "string"}},
                           {"name": "page", "in": "query", "schema": {"type": "integer"}}],
            "get": {"summary": "Get", "parameters": [
                {"name": "page", "in": "query", "required": True, "schema": {"type": "integer", "default": 2}},
                {"name": "tags", "in": "query", "schema": {"type": "array", "items": {"type": "string"}}, "examples": {"a": {"value": ["x", "y"]}}},
                {"name": "X-Trace", "in": "header", "example": "t1"},
                {"name": "session", "in": "cookie", "schema": {"type": "string", "example": "abc"}},
            ]},
            "post": {"summary": "Upload", "requestBody": {"content": {"multipart/form-data": {"schema": {
                "type": "object", "required": ["file"], "properties": {"file": {"type": "string", "format": "binary"}, "note": {"type": "string"}}}}}}},
            "put": {"summary": "Put", "requestBody": {"content": {"application/json": {"schema": {
                "allOf": [{"$ref": "#/components/schemas/Base"}], "properties": {"extra": {"type": "integer"}}}}}}},
        }},
        "components": {"parameters": {"Id": {"name": "id", "in": "path", "required": True, "schema": {"type": "integer", "example": 7}}},
                       "schemas": {"Base": {"type": "object", "properties": {"name": {"type": "string"}}}}},
    }
    _, _, items = openapi.convert(spec, "https://api.test/openapi.json")
    saved = {name: data for _, name, data in items}
    get = saved["Get"]
    assert get["url"] == "{{base_url}}/users/7/{{slot}}"
    assert get["params"] == [{"key": "page", "value": "2", "enabled": True}, {"key": "tags", "value": '["x", "y"]', "enabled": False}]
    assert get["headers"] == [{"key": "X-Trace", "value": "t1", "enabled": False}, {"key": "Cookie", "value": "session=abc", "enabled": True}]
    assert saved["Upload"]["body_type"] == "formdata"
    assert saved["Upload"]["form"] == [{"key": "file", "value": "", "enabled": True, "type": "file"}, {"key": "note", "value": "string", "enabled": False, "type": "text"}]
    assert json.loads(saved["Put"]["body"]) == {"name": "string", "extra": 0}

    odd = {"openapi": "3.1.0", "paths": {"/files/{path}": {"get": {"parameters": [
        {"name": "path", "in": "path", "required": True, "example": "a b/c"}, {"name": "q", "in": "query", "examples": ["first", "second"]}]}}}}
    files = openapi.convert(odd, "https://api.test/openapi.json")[2][0][2]
    assert files["url"] == "{{base_url}}/files/a%20b%2Fc"
    assert files["params"] == [{"key": "q", "value": "first", "enabled": False}]

    swagger = {"swagger": "2.0", "paths": {"/login": {"post": {"consumes": ["application/x-www-form-urlencoded"], "parameters": [
        {"name": "user", "in": "formData", "type": "string", "required": True}, {"name": "remember", "in": "formData", "type": "boolean", "default": True}]}}}}
    login = openapi.convert(swagger, "https://old.test/spec")[2][0][2]
    assert login["body_type"] == "urlencoded"
    assert login["form"] == [{"key": "user", "value": "string", "enabled": True, "type": "text"}, {"key": "remember", "value": "true", "enabled": False, "type": "text"}]


def test_openapi_imports_headers():
    spec = {
        "openapi": "3.0.0", "security": [{"key": []}],
        "components": {"securitySchemes": {"key": {"type": "apiKey", "in": "header", "name": "X-API-Key"}, "jwt": {"type": "http", "scheme": "bearer"}}},
        "paths": {"/items": {
            "post": {"summary": "Create", "parameters": [{"name": "Accept", "in": "header", "example": "application/xml"}],
                     "requestBody": {"content": {"application/vnd.api+json": {"schema": {"type": "object"}}}},
                     "responses": {"201": {"content": {"application/json": {}}}}},
            "put": {"summary": "Upload", "security": [{"jwt": []}],
                    "requestBody": {"content": {"multipart/form-data": {"schema": {"type": "object", "properties": {"f": {"type": "string", "format": "binary"}}}}}}},
        }},
    }
    saved = {name: data for _, name, data in openapi.convert(spec, "https://api.test/openapi.json")[2]}
    assert saved["Create"]["headers"] == [
        {"key": "Accept", "value": "application/xml", "enabled": False},
        {"key": "Content-Type", "value": "application/vnd.api+json", "enabled": True},
        {"key": "X-API-Key", "value": "", "enabled": False},
    ]
    assert saved["Upload"]["headers"] == []

    swagger = {"swagger": "2.0", "produces": ["application/xml", "application/json"], "securityDefinitions": {"k": {"type": "apiKey", "in": "header", "name": "X-Key"}},
               "paths": {"/ping": {"post": {"security": [{"k": []}], "consumes": ["application/xml"],
                                            "parameters": [{"in": "body", "name": "b", "schema": {"type": "string", "example": "<a/>"}}]}}}}
    assert openapi.convert(swagger, "https://old.test/spec")[2][0][2]["headers"] == [
        {"key": "Content-Type", "value": "application/xml", "enabled": True},
        {"key": "Accept", "value": "application/json", "enabled": True},
        {"key": "X-Key", "value": "", "enabled": False},
    ]


def test_variables(client, tmp_path):
    assert client.get("/api/variables").get_json() == {"active": "Default", "environments": {"Default": {}}}
    saved = client.put("/api/variables", json={"active": "Dev", "environments": {"Dev": {"{{base_url}}": "http://dev"}}}).get_json()
    assert saved == {"active": "Dev", "environments": {"Dev": {"base_url": "http://dev"}}}
    assert client.put("/api/variables", json={"active": "Missing", "environments": {"Dev": {}}}).status_code == 400

    (tmp_path / "variables.json").write_text('{"base_url": "http://old"}', encoding="utf-8")
    assert client.get("/api/variables").get_json() == {"active": "Default", "environments": {"Default": {"base_url": "http://old"}}}


def test_parse_curl(client):
    data = client.post("/api/parse-curl", json={
        "curl": "curl -X put https://api.example.com/x -H 'Authorization_token: abc' -H 'Accept: application/json' -d '{\"a\": 1}'",
    }).get_json()
    assert data == {
        "method": "PUT", "url": "https://api.example.com/x",
        "headers": [{"key": "Accept", "value": "application/json"}], "params": [],
        "body": '{"a": 1}', "body_type": "json", "token": "abc",
    }
    assert client.post("/api/parse-curl", json={"curl": "curl -H 'A: b'"}).status_code == 400


def test_send(client, sent):
    client.put("/api/variables", json={"active": "Dev", "environments": {"Dev": {"base_url": "https://api.example.com", "id": 7}}})
    response = client.post("/api/send", json={
        "method": "post", "url": "{{base_url}}/items",
        "params": [{"key": "id", "value": "{{id}}"}, {"key": "off", "value": "1", "enabled": False}],
        "headers": [{"key": "Authorization", "value": "old"}],
        "auth": {"type": "bearer", "token": "Bearer secret"},
        "body_type": "json", "body": '{"name": "x"}',
    })
    assert response.status_code == 200
    assert response.get_json()["body"] == '{\n  "ok": true\n}'
    call = sent[0]
    assert (call["method"], call["url"], call["params"]) == ("POST", "https://api.example.com/items", [("id", "7")])
    assert call["headers"] == {"Authorization": "Bearer secret", "Content-Type": "application/json"}
    assert call["data"] == b'{"name": "x"}'


def test_send_auth_and_forms(client, sent):
    client.post("/api/send", json={"url": "https://a.test", "token": "Bearer jwt"})
    assert sent[-1]["headers"] == {"Authorization_token": "jwt"}
    client.post("/api/send", json={"url": "https://a.test", "token": "j w\nt", "token_header": "Authorization"})
    assert sent[-1]["headers"] == {"Authorization": "Bearer jwt"}
    client.post("/api/send", json={"url": "https://a.test", "token": "jwt", "headers": [{"key": "X-T", "value": "{{Authorization_token}}"}], "auth": {"type": "none"}})
    assert sent[-1]["headers"] == {"X-T": "jwt"}
    client.post("/api/send", json={"url": "https://a.test", "auth": {"type": "basic", "username": "u", "password": "p"}})
    assert sent[-1]["headers"] == {"Authorization": "Basic dTpw"}
    client.post("/api/send", json={"url": "https://a.test", "auth": {"type": "apikey", "key": "k", "value": "v", "in": "query"}})
    assert sent[-1]["params"] == [("k", "v")]
    client.post("/api/send", json={"method": "POST", "url": "https://a.test", "body_type": "formdata", "form": [
        {"key": "a", "value": "1"}, {"key": "f", "type": "file", "filename": "x.txt", "content": "aGk="},
    ]})
    assert sent[-1]["data"] == [("a", "1")]
    assert sent[-1]["files"] == [("f", ("x.txt", b"hi"))]


@pytest.mark.parametrize("payload, message", [
    ({"method": "TRACE", "url": "https://a.test"}, "Unsupported method."),
    ({"url": "{{missing}}/x"}, "The URL contains an unknown variable: missing. Add it in Environment variables."),
    ({"url": "ftp://a.test"}, "Enter a valid http or https URL."),
    ({"url": "https://a.test", "headers": [{"key": "X", "value": "{{nope}}"}]},
     "Unknown variable in headers, params or auth: nope. Add it in Environment variables or untick that row."),
    ({"url": "https://a.test", "body_type": "formdata", "form": [{"key": "f", "type": "file"}]},
     'Choose the file again for form field "f".'),
])
def test_send_validation(client, sent, payload, message):
    response = client.post("/api/send", json=payload)
    assert (response.status_code, response.get_json()) == (400, {"error": message})
    assert sent == []


def test_send_invalid_file_content(client, sent):
    response = client.post("/api/send", json={"url": "https://a.test", "body_type": "formdata", "form": [
        {"key": "f", "type": "file", "content": "a"},
    ]})
    assert response.status_code == 400
    assert response.get_json()["error"].startswith("Invalid request data:")


def test_send_network_errors(client, monkeypatch):
    def fail(*args, **kwargs):
        raise requests.exceptions.SSLError("bad cert")

    monkeypatch.setattr(requests, "request", fail)
    response = client.post("/api/send", json={"url": "https://a.test"})
    assert response.status_code == 502
    assert response.get_json()["error"].startswith("SSL error:")
