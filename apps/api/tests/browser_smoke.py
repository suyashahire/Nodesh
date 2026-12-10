"""Exercise the local release images in Chromium and WebKit."""

from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from playwright.sync_api import expect, sync_playwright

API = "http://127.0.0.1:8000"
WEB = "http://127.0.0.1:3000"


def ocr_fixtures():
    image = Image.new("RGB", (1000, 250), "white")
    font = ImageFont.truetype("DejaVuSans.ttf", 54)
    ImageDraw.Draw(image).text((50, 75), "Falcon uses Harbor.", font=font, fill="black")
    for filename, media_type, file_format in (
        ("scan.png", "image/png", "PNG"),
        ("scan.pdf", "application/pdf", "PDF"),
    ):
        output = BytesIO()
        image.save(output, format=file_format)
        yield {"name": filename, "mimeType": media_type, "buffer": output.getvalue()}


def smoke(browser):
    context = browser.new_context(accept_downloads=True)
    try:
        page = context.new_page()
        page.goto(WEB)
        expect(page.get_by_text("Try a sample workspace")).to_be_visible()
        file_input = page.locator("#document-upload")
        file_input.set_input_files({"name": "notes.txt", "mimeType": "text/plain",
                                   "buffer": b"Falcon uses Harbor. Falcon relies on Harbor to serve traffic."})
        expect(page.locator("svg .graph-edge").first).to_be_visible(timeout=20000)
        png_button = page.get_by_role("button", name="PNG", exact=True)
        if not png_button.is_visible():
            page.get_by_role("button", name="Controls", exact=True).click()
        with page.expect_download() as exported:
            png_button.click()
        png = Image.open(exported.value.path()).convert("RGB")
        assert png.width > 0 and png.height > 0 and len(png.getcolors(2_000_000)) > 10

        page.get_by_role("button", name="Workspace files").click()
        page.get_by_role("button", name="Download archive").click()
        with page.expect_download() as exported:
            page.get_by_role("button", name="Download workspace archive").click()
        archive = Path(exported.value.path()).read_bytes()
        page.get_by_role("button", name="Open archive", exact=True).click()
        with context.expect_page() as opened:
            page.get_by_role("link", name="Open archive in a new tab").click()
        imported = opened.value
        imported.locator("input[type=file]").set_input_files({
            "name": "workspace.nodesh.json", "mimeType": "application/json", "buffer": archive,
        })
        imported.get_by_role("button", name="Open archive", exact=True).click()
        expect(imported.locator("svg .graph-edge").first).to_be_visible(timeout=20000)
        original_id = page.evaluate("sessionStorage.getItem('nodesh.workspace-id')")
        imported_id = imported.evaluate("sessionStorage.getItem('nodesh.workspace-id')")
        assert original_id and imported_id and original_id != imported_id

        source_api = f"{API}/api/v1/workspaces/{original_id}/documents"
        for fixture in ocr_fixtures():
            response = context.request.post(source_api, multipart={"file": fixture})
            assert response.ok, response.text()
            assert response.json()["ocr_coverage"]["readable"] == 1
        page.goto(f"{API}/docs")
        expect(page.locator(".opblock").first).to_be_visible(timeout=20000)
    finally:
        context.close()


if __name__ == "__main__":
    with sync_playwright() as playwright:
        for engine in (playwright.chromium, playwright.webkit):
            with engine.launch() as browser:
                smoke(browser)
                print(f"{engine.name} smoke passed")
