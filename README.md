# MinMan

A tiny API client that runs locally in your browser. Build and send HTTP requests, organise them in folders, and keep everything as plain JSON files on your own computer. No account, no cloud.

## Install

```
pip install minman
```

Requires Python 3.10+.

## Run

```
minman
```

If `minman` is not found (Python's Scripts folder is not on PATH), run:

```
python -m minman
```

Your browser opens http://127.0.0.1:3326. Stop it with `Ctrl+C`.

Options:
- `--port 5050`: use another port
- `--no-browser`: don't open the browser
- `--logs` / `--no-logs`: show or hide request logs in the terminal (off by default)
- `--data-dir <path>`: where your data is kept (default `~/.minman`, or set `MINMAN_HOME`)
- `--version`: show the version

Example:

```
minman --port 5050 --no-browser
```

## Features

- **Requests**: GET, POST, PUT, PATCH, DELETE with Params, Headers, Auth and Body tabs. Untick a row to keep it but not send it. Params and Headers also have a Raw mode.
- **Request tabs**: open and switch between requests without losing edits or responses. Closing a modified tab offers Save, Discard or Cancel; closing an unsaved response asks for confirmation. The browser warns before leaving with unsaved work. Open tabs clear on refresh; saved requests remain in collections.
- **Collections**: nested folders in the sidebar. Hover an item and click ⋮ to rename, duplicate, move, download (zip) or delete it. Use the search box to filter.
- **Import** (top bar): **Folder** copies a shared folder into MinMan (unzip a shared `.zip` first); **cURL** fills a request from a command; **OpenAPI / Swagger URL** (e.g. `.../docs` or `.../openapi.json`) creates a folder with one subfolder per tag, example JSON bodies, headers (declared headers, `Content-Type`, `Accept` and API-key headers), and `base_url` in the active environment. Importing the same API again creates `<name>_copy`.
- **Auth**: Token box (default), Bearer, Basic or API key (header or query).
- **Body**: None, JSON, Text, URL-encoded or Form-data with file upload.
- **Environments**: reusable `{{name}}` variables (e.g. `{{base_url}}`) in several environments such as Dev and Prod. Switch between them in the top bar. Type `{{` in a value field (URL, values, body, auth) to pick a variable from a list; `{{Authorization_token}}` is the token box value.
- **Token box**: one token and header name per environment (default header `Authorization_token`; set `Authorization` to send `Bearer <token>`). The Headers tab shows the header it adds, and Send warns if the JWT has expired. The eye button shows or hides it. Tokens are remembered in your browser's local storage (not in `~/.minman`); clear the box to forget it.
- **cURL**: **Export cURL** gives a command to copy or download.
- **Responses**: status, time and size. **Pretty** shows JSON as a collapsible tree, **Raw** shows plain text, **Preview** renders HTML or images, and search highlights matches. Download the body (⤓) as JSON or text.
- **Saved versions**: **Save** in the response bar stores numbered versions (`_v1`, `_v2`, ...) that you can reopen later.
- **Shortcuts**: `Ctrl+Enter` sends, `Ctrl+S` saves, `Esc` cancels. A ● marks unsaved changes.
- Dark and light themes, resizable panes.
- **About** (ⓘ in the top bar): version, license and contact.

## License

MIT. See [LICENSE](LICENSE).
