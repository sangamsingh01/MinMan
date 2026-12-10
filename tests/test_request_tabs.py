from threading import Thread

import pytest
from werkzeug.serving import make_server

from minman.app import app
from minman.storage import configure

playwright = pytest.importorskip("playwright.sync_api")


@pytest.fixture
def page(tmp_path):
    configure(tmp_path)
    server = make_server("127.0.0.1", 0, app, threaded=True)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with playwright.sync_playwright() as runtime:
            try:
                browser = runtime.chromium.launch(channel="msedge", headless=True)
            except playwright.Error:
                try:
                    browser = runtime.chromium.launch(headless=True)
                except playwright.Error:
                    pytest.skip("Install a Playwright Chromium browser or Microsoft Edge")
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{server.server_port}/")
            yield page
            browser.close()
    finally:
        server.shutdown()
        thread.join()


def test_draft_tabs_close_and_refresh(page):
    page.locator("#url").fill("https://example.com/first")
    page.locator("#newRequest").click()
    page.locator("#url").fill("https://example.com/second")
    page.locator(".open-request-label").first.click()
    assert page.locator("#url").input_value() == "https://example.com/first"

    page.locator(".open-request .icon-btn").first.click()
    assert page.locator("#closeRequestDialog").is_visible()
    page.locator("#cancelCloseRequest").click()
    assert page.locator(".open-request").count() == 2
    page.locator(".open-request .icon-btn").first.click()
    page.locator("#discardRequest").click()
    assert page.locator("#url").input_value() == "https://example.com/second"

    page.once("dialog", lambda dialog: dialog.accept())
    page.reload()
    assert page.locator(".open-request").count() == 1
    assert page.locator("#url").input_value() == ""


def test_new_tabs_are_clean_until_edited(page):
    assert page.locator(".open-request.active .open-request-dot").is_hidden()
    page.locator("#newRequest").click()
    assert page.locator(".open-request.active .open-request-dot").is_hidden()
    page.locator("#url").fill("https://example.com/draft")
    assert page.locator(".open-request.active .open-request-dot").is_visible()
    page.locator("#url").fill("")
    assert page.locator(".open-request.active .open-request-dot").is_hidden()
    page.reload()
    assert page.locator(".open-request").count() == 1


def test_browser_close_warns_for_background_edits(page):
    page.locator("#url").fill("https://example.com/draft")
    page.locator("#newRequest").click()
    dialogs = []
    page.once("dialog", lambda dialog: (dialogs.append(dialog.type), dialog.dismiss()))
    page.evaluate("location.reload()")
    assert page.locator("#url").input_value() == ""
    assert dialogs == ["beforeunload"]
    assert not page.is_closed()


def test_unsaved_response_warns_before_closing(page):
    base_url = page.url.rstrip("/")
    assert page.request.post(f"{base_url}/api/folders", data={"name": "Collection"}).ok
    assert page.request.put(f"{base_url}/api/requests/Collection/Saved", data={"method": "GET", "url": "https://example.com/saved"}).ok
    page.reload()
    page.get_by_role("button", name="GET Saved").click()
    playwright.expect(page.locator("#url")).to_have_value("https://example.com/saved")
    page.evaluate("""() => {
        const originalFetch = window.fetch;
        window.fetch = (url, options) => url === '/api/send'
            ? Promise.resolve(new Response(JSON.stringify({status: 200, reason: 'OK', body: 'result', headers: {}}), {headers: {'Content-Type': 'application/json'}}))
            : originalFetch(url, options);
    }""")
    page.locator("#sendButton").click()
    playwright.expect(page.locator("#responseOutput")).to_contain_text("result")
    page.locator(".open-request.active .icon-btn").click()
    assert page.locator("#closeResponseDialog").is_visible()
    page.locator("#keepResponseTab").click()
    assert page.locator("#responseOutput").inner_text() == "result"
    dialogs = []
    page.once("dialog", lambda dialog: (dialogs.append(dialog.type), dialog.dismiss()))
    page.evaluate("location.reload()")
    assert page.locator("#responseOutput").inner_text() == "result"
    assert dialogs == ["beforeunload"]
    assert not page.is_closed()
    page.locator(".open-request.active .icon-btn").click()
    page.locator("#closeResponseTab").click()
    assert page.locator("#url").input_value() == ""
    page.get_by_role("button", name="GET Saved").click()
    playwright.expect(page.locator("#url")).to_have_value("https://example.com/saved")
    page.locator("#sendButton").click()
    playwright.expect(page.locator("#responseOutput")).to_contain_text("result")
    page.locator("#saveResponseButton").click()
    playwright.expect(page.locator("#notice")).to_contain_text("Response saved")
    dialogs.clear()
    page.once("dialog", lambda dialog: (dialogs.append(dialog.type), dialog.dismiss()))
    page.reload()
    assert not dialogs


def test_save_before_close_and_cancel_save(page):
    assert page.locator(".open-request.active .open-request-dot").is_hidden()
    page.locator("#url").fill("https://example.com/saved")
    page.locator(".open-request .icon-btn").first.click()
    page.locator("#saveAndCloseRequest").click()
    page.locator("#saveDialog button[value=cancel]").last.click()
    assert page.locator("#url").input_value() == "https://example.com/saved"

    page.locator(".open-request .icon-btn").first.click()
    page.locator("#saveAndCloseRequest").click()
    page.locator("#saveName").fill("Saved")
    page.locator("#confirmSave").click()
    page.wait_for_selector("#saveDialog", state="hidden")
    assert page.locator("#url").input_value() == ""
    page.get_by_role("button", name="GET Saved").click()
    playwright.expect(page.locator("#url")).to_have_value("https://example.com/saved")
    assert page.locator(".open-request.active .open-request-dot").is_hidden()
    page.locator('#requestContent input[aria-label="Value"]').fill("unfinished")
    assert page.locator(".open-request.active .open-request-dot").is_visible()
    page.locator(".open-request.active .icon-btn").click()
    assert page.locator("#closeRequestDialog").is_visible()
    page.locator("#saveAndCloseRequest").click()
    playwright.expect(page.locator("#closeRequestError")).to_contain_text("incomplete row")


def test_rename_and_delete_background_request(page):
    base_url = page.url.rstrip("/")
    assert page.request.post(f"{base_url}/api/folders", data={"name": "Collection"}).ok
    assert page.request.put(f"{base_url}/api/requests/Collection/Original", data={"method": "GET", "url": "https://example.com/original"}).ok
    page.reload()
    page.get_by_role("button", name="GET Original").click()
    playwright.expect(page.locator("#url")).to_have_value("https://example.com/original")
    page.locator("#url").fill("https://example.com/edited")
    page.locator("#newRequest").click()

    row = page.locator(".request-row").filter(has_text="Original")
    row.hover()
    row.get_by_role("button", name="Request actions").click()
    page.get_by_role("button", name="Rename", exact=False).click()
    page.locator("#renameInput").fill("Renamed")
    page.locator("#confirmRename").click()
    playwright.expect(page.locator(".open-request-label").filter(has_text="Renamed")).to_be_visible()

    row = page.locator(".request-row").filter(has_text="Renamed")
    row.hover()
    row.get_by_role("button", name="Request actions").click()
    page.once("dialog", lambda dialog: dialog.accept())
    page.get_by_role("button", name="Delete", exact=False).last.click()
    playwright.expect(page.locator(".request-row")).to_have_count(0)
    page.locator(".open-request-label").first.click()
    assert page.locator("#url").input_value() == "https://example.com/edited"
    page.locator(".open-request.active .icon-btn").click()
    assert page.locator("#closeRequestDialog").is_visible()


def test_response_arrives_in_background_draft(page):
        page.evaluate("""() => {
            const originalFetch = window.fetch;
            window.fetch = (url, options) => url === '/api/send'
                ? new Promise((resolve) => { window.completeSend = () => resolve(new Response(JSON.stringify({status: 200, reason: 'OK', body: 'background response', headers: {}}), {headers: {'Content-Type': 'application/json'}})); })
                : originalFetch(url, options);
        }""")
        page.locator("#url").fill("https://example.com/first")
        page.locator("#sendButton").click()
        page.locator("#newRequest").click()
        page.locator("#url").fill("https://example.com/second")
        page.evaluate("window.completeSend()")
        page.locator(".open-request-label").first.click()
        playwright.expect(page.locator("#responseOutput")).to_contain_text("background response")


def test_save_completion_stays_with_original_tab(page):
    base_url = page.url.rstrip("/")
    assert page.request.post(f"{base_url}/api/folders", data={"name": "Collection"}).ok
    assert page.request.put(f"{base_url}/api/requests/Collection/Original", data={"method": "GET", "url": "https://example.com/original"}).ok
    page.reload()
    page.get_by_role("button", name="GET Original").click()
    playwright.expect(page.locator("#url")).to_have_value("https://example.com/original")
    page.evaluate("""() => {
        const originalFetch = window.fetch;
        window.fetch = (url, options) => url === '/api/requests/Collection/Original' && options?.method === 'PUT'
            ? new Promise((resolve) => { window.completeSave = () => resolve(new Response('{}', {headers: {'Content-Type': 'application/json'}})); })
            : originalFetch(url, options);
        window.saving = quickSave();
    }""")
    page.locator("#url").fill("https://example.com/edited-after-save")
    page.locator("#newRequest").click()
    page.locator("#url").fill("https://example.com/other")
    page.evaluate("async () => { window.completeSave(); await window.saving; }")
    assert page.locator("#url").input_value() == "https://example.com/other"
    assert page.locator(".open-request.active .open-request-label").inner_text() == "New request"
    page.locator(".open-request-label").filter(has_text="Original").click()
    assert page.locator("#url").input_value() == "https://example.com/edited-after-save"
    assert page.locator(".open-request.active .open-request-dot").is_visible()


@pytest.mark.parametrize("edit_initial", [False, True])
def test_open_saved_request_reuses_only_untouched_initial_tab(page, edit_initial):
    base_url = page.url.rstrip("/")
    assert page.request.post(f"{base_url}/api/folders", data={"name": "Collection"}).ok
    assert page.request.put(f"{base_url}/api/requests/Collection/Saved", data={"method": "GET", "url": "https://example.com/saved"}).ok
    page.reload()
    if edit_initial:
        page.locator("#url").fill("https://example.com/draft")
    page.get_by_role("button", name="GET Saved").click()
    playwright.expect(page.locator("#url")).to_have_value("https://example.com/saved")
    assert page.locator(".open-request").count() == (2 if edit_initial else 1)
    assert page.locator("#newRequest").inner_text() == "+"
    assert page.locator("#openRequests > #newRequest").count() == 1
    if edit_initial:
        page.locator(".open-request-label").first.click()
        assert page.locator("#url").input_value() == "https://example.com/draft"


@pytest.mark.parametrize("section", ["params", "headers", "body"])
def test_partial_rows_survive_section_switches(page, section):
    page.locator(f'#requestTabs [data-tab="{section}"]').click()
    if section == "body":
        page.locator("#bodyType").select_option("urlencoded")
    page.locator('#requestContent input[aria-label="Value"]').fill("unfinished")
    page.locator('#requestTabs [data-tab="auth"]').click()
    page.locator('#requestTabs [data-tab="%s"]' % section).click()
    assert page.locator('#requestContent input[aria-label="Value"]').input_value() == "unfinished"
    page.locator('#requestTabs [data-tab="auth"]').click()
    page.locator(".open-request.active .icon-btn").click()
    assert page.locator("#closeRequestDialog").is_visible()
    page.locator("#saveAndCloseRequest").click()
    page.locator("#saveName").fill("Incomplete")
    page.locator("#confirmSave").click()
    playwright.expect(page.locator("#saveError")).to_contain_text("incomplete row")


def test_file_dirty_check_avoids_serializing_contents(page):
    page.locator('#requestTabs [data-tab="body"]').click()
    page.locator("#bodyType").select_option("formdata")
    page.locator('#requestContent input[aria-label="Key"]').fill("upload")
    page.locator(".form-type").select_option("file")
    upload = {"name": "large.txt", "mimeType": "text/plain", "buffer": b"x" * 2_000_000}
    page.locator('.file-pick input[type="file"]').set_input_files(upload)
    page.wait_for_function("document.querySelector('.kv-row').file?.content")
    assert page.evaluate("snapshot().length") < 1000
    page.evaluate("markSaved()")
    assert not page.evaluate("isRequestDirty()")
    page.locator('.file-pick input[type="file"]').set_input_files(upload)
    page.wait_for_function("isRequestDirty()")