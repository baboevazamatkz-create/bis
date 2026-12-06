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
                page.get_by_role('heading', name='Участники объекта').wait_for()
                assert page.locator('.brand').evaluate("el => getComputedStyle(el).color") == 'rgb(33, 91, 214)'
                assert page.locator('body').evaluate("el => getComputedStyle(el).backgroundColor") == 'rgb(243, 245, 248)'
                assert page.locator('header').evaluate("el => getComputedStyle(el).minHeight") == '64px'
                assert page.locator('#build').inner_text() not in ('…', 'неизвестна')
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                geometry = page.locator('#scheme').evaluate("""board => {
                    const cards = [...board.querySelectorAll('.node-wrap')];
                    const controls = cards.map(card => {
                        const bounds = card.getBoundingClientRect();
                        const plus = card.querySelector('.node-add').getBoundingClientRect();
                        return [plus.top - bounds.top, bounds.right - plus.right];
                    });
                    const leaves = [...board.querySelector('[data-edit="contractor"]')
                        .closest('li').querySelectorAll('ul > li')];
                    const stems = leaves.map(leaf => getComputedStyle(leaf, '::after').width);
                    const rail = leaves.map(leaf => getComputedStyle(leaf, '::before'));
                    return { controls, stems, endCaps: [rail[0].left, rail.at(-1).right],
                        width: board.scrollWidth, available: board.clientWidth,
                        colors: new Set(cards.map(card => getComputedStyle(card.querySelector('.scheme-node')).backgroundColor)).size };
                }""")
                assert all(position == [8, 8] for position in geometry['controls']), geometry
                assert geometry['stems'] == ['2px', '2px'], geometry
                assert all(float(cap.removesuffix('px')) > 0 for cap in geometry['endCaps']), geometry
                assert geometry['width'] <= geometry['available'] + 1, geometry
                assert geometry['colors'] == 5, geometry
                page.locator('[data-edit="object"]').click()
                page.get_by_label('Название объекта', exact=True).fill('Учебный объект <тест>')
                page.get_by_label('Адрес объекта', exact=True).fill('Тестовый адрес')
                page.get_by_role('button', name='Сохранить', exact=True).click()
                assert 'Учебный объект <тест>' in page.locator('[data-edit="object"]').inner_text()
                page.reload()
                assert 'Учебный объект <тест>' in page.locator('[data-edit="object"]').inner_text()
                page.locator('[data-edit="customer"]').click()
                role_choices = page.locator('[name="role"] option').all_text_contents()
                assert 'Застройщик (Заказчик)' in role_choices
                assert 'Заказчик' not in role_choices and 'Застройщик' not in role_choices
                page.get_by_label('Название организации', exact=True).fill('Не сохранять')
                page.keyboard.press('Escape')
                assert 'Не заполнено' in page.locator('[data-edit="customer"]').inner_text()
                page.locator('[data-add="contractor"]').click()
                page.get_by_label('Название организации', exact=True).fill('Учебный субподрядчик')
                page.get_by_label('ИНН', exact=True).fill('123')
                page.get_by_role('button', name='Сохранить', exact=True).click()
                assert page.locator('#block-dialog').evaluate('el => el.open')
                page.get_by_label('ИНН', exact=True).fill('7701234567')
                page.get_by_label('ФИО представителя', exact=True).fill('Учебный представитель')
                page.get_by_label('Должность представителя', exact=True).fill('Начальник участка')
                page.get_by_role('button', name='Сохранить', exact=True).click()
                assert page.locator('.scheme-node').count() == 7
                page.reload()
                page.get_by_role('button', name='Субподрядчик: Учебный субподрядчик', exact=True).click()
                assert page.get_by_label('ИНН', exact=True).input_value() == '7701234567'
                assert page.get_by_label('ФИО представителя', exact=True).input_value() == 'Учебный представитель'
                assert page.get_by_label('Должность представителя', exact=True).input_value() == 'Начальник участка'
                page.get_by_role('button', name='Отмена', exact=True).click()
                page.locator('[data-edit="contractor"]').click()
                page.get_by_role('button', name='Удалить блок', exact=True).click()
                stored = page.evaluate("JSON.parse(localStorage.getItem('bis:project-structure:v1'))")
                assert all(row['parent'] == 'general' for row in stored if row['role'] == 'Субподрядчик')
                assert page.get_by_role('button', name='Субподрядчик: Учебный субподрядчик', exact=True).count() == 1
                page.get_by_role('button', name='Добавить блок', exact=True).click()
                page.get_by_label('Участник', exact=True).select_option('Другое')
                page.get_by_label('Название участника', exact=True).fill('Поставщик')
                page.get_by_label('Название организации', exact=True).fill('Учебный поставщик')
                page.get_by_role('button', name='Сохранить', exact=True).click()
                assert page.get_by_role('button', name='Поставщик: Учебный поставщик', exact=True).count() == 1
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')

                assert not api_requests, api_requests
                assert not errors, errors
                page.close()
            # Emulate the GitHub Pages repository subpath too.
            page = browser.new_page()
            page.route('**/bis/**', lambda route: route.fulfill(
                path=str(root / route.request.url.split('/bis/', 1)[1].split('?', 1)[0])
            ))
            page.goto('http://preview.test/bis/new-block.html')
            page.get_by_role('heading', name='Участники объекта').wait_for()
            browser.close()
        print(json.dumps({'desktop': 'passed', 'mobile_390': 'passed', 'subpath': 'passed', 'api_requests': 0}))
    finally:
        server.shutdown()


if __name__ == '__main__':
    main()
