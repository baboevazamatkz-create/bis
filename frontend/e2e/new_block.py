"""Exercise the real static entry on desktop/mobile without API interception or a DB."""
import functools
import http.server
import json
import os
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright


def main():
    root = Path(__file__).resolve().parents[1] / 'dist'
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(root))
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=os.environ.get('BIS_TEST_CHROMIUM'))
            for width in (1440, 390):
                page = browser.new_page(viewport={'width': width, 'height': 900})
                errors, api_requests = [], []
                page.on('pageerror', lambda error, errors=errors: errors.append(str(error)))
                page.on('request', lambda request, api_requests=api_requests: api_requests.append(request.url) if '/api/' in request.url else None)
                page.goto(f'http://127.0.0.1:{server.server_port}/new-block.html')
                page.get_by_role('heading', name='Основа подготовлена').wait_for()
                page.get_by_role('button', name='Тёмная тема').click()
                assert page.locator('html').get_attribute('data-theme') == 'dark'
                page.reload()
                page.get_by_role('button', name='Светлая тема').click()
                assert page.locator('html').get_attribute('data-theme') == 'light'
                page.locator('.version-details summary').click()
                assert 'Frontend SHA:' in page.locator('.version-panel').inner_text()
                assert 'Версия неизвестна' not in page.locator('.version-details summary').inner_text()
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                assert page.locator('.version-panel').bounding_box()['x'] >= 0
                assert not api_requests, api_requests
                assert not errors, errors
                page.close()
            # Emulate the GitHub Pages repository subpath too.
            page = browser.new_page()
            page.route('**/bis/**', lambda route: route.fulfill(
                path=str(root / route.request.url.split('/bis/', 1)[1].split('?', 1)[0])
            ))
            page.goto('http://preview.test/bis/new-block.html')
            page.get_by_role('heading', name='Основа подготовлена').wait_for()
            browser.close()
        print(json.dumps({'desktop': 'passed', 'mobile_390': 'passed', 'subpath': 'passed', 'api_requests': 0}))
    finally:
        server.shutdown()


if __name__ == '__main__':
    main()
