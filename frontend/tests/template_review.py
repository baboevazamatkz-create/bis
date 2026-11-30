from playwright.sync_api import sync_playwright
from docx import Document
import io, os, tempfile
from pathlib import Path
buffer=io.BytesIO(); d=Document(); d.add_paragraph('Акт №1'); d.add_paragraph('01.05.2026'); d.save(buffer)
calls=[]
def route(r):
 p=r.request.url.split('/api')[-1]; calls.append((p,r.request.post_data))
 if p.endswith('/file'): r.fulfill(body=buffer.getvalue(),content_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document')
 elif p.endswith('/preview'): r.fulfill(body=buffer.getvalue(),headers={'X-BIS-Form-Preview':'test-token'})
 elif p.endswith('/resolve'): r.fulfill(json={'fields':{'0:5:6':{'field':'number','state':'resolved','value':'42','sources':[]}}})
 else:r.fulfill(json={})
with sync_playwright() as p:
 browser=p.chromium.launch(headless=True,executable_path=os.environ.get('BIS_TEST_CHROMIUM', '/usr/bin/chromium'),args=['--no-sandbox'])
 page=browser.new_page(viewport={'width':1440,'height':1000},accept_downloads=True)
 errors=[]; page.on('pageerror',lambda e: errors.append(str(e)))
 page.route('**/api/**',route)
 page.goto('http://127.0.0.1:5177/tests/template-review.html'); page.get_by_role('button',name='Открыть настройку').click()
 dialog=page.get_by_role('dialog'); dialog.wait_for()
 page.locator('.doc-form-word-pages .docx').wait_for()
 assert page.locator('.doc-form-canvas').bounding_box()['width']>980
 assert page.locator('.doc-form-canvas').bounding_box()['height']>=600
 assert page.get_by_role('button',name='Найти данные',exact=True).count()==0
 page.get_by_label('Масштаб документа').select_option('65')
 page.get_by_role('button',name='Схема полей',exact=True).click()
 page.get_by_role('button',name='Далее: проверить шаблон').click()
 save=page.get_by_role('button',name='Проверено — сохранить шаблон'); assert save.is_disabled()
 with page.expect_download():page.get_by_role('button',name='Скачать пробное заполнение').click()
 assert save.is_enabled()
 page.get_by_role('button',name='Назад к полям').click()
 page.get_by_label('Что подставлять в это место').select_option('date_text')
 page.get_by_role('button',name='2. Проверить и сохранить').click(); assert save.is_disabled()
 page.get_by_role('button',name='Назад к полям').click(); page.get_by_label('Что подставлять в это место').select_option('number')
 page.get_by_role('button',name='Далее: проверить шаблон').click()
 with page.expect_download():page.get_by_role('button',name='Скачать пробное заполнение').click()
 save.click(); page.get_by_role('button',name='Найти данные',exact=True).wait_for()
 assert not any(x[0].endswith('/resolve') for x in calls)
 page.get_by_role('button',name='Найти данные',exact=True).click(); page.locator('.doc-form-value').filter(has_text='42').wait_for()
 with page.expect_download():page.get_by_role('button',name='Сформировать DOCX').click()
 page.screenshot(path=str(Path(tempfile.gettempdir()) / 'aosr-template-desktop.png'),full_page=True)
 page.set_viewport_size({'width':390,'height':844})
 assert page.locator('.doc-form-canvas').bounding_box()['width']<=390
 page.screenshot(path=str(Path(tempfile.gettempdir()) / 'aosr-template-mobile.png'),full_page=True)
 page.get_by_role('button',name='Закрыть',exact=True).wait_for(state='visible'); page.wait_for_function("!Array.from(document.querySelectorAll('button')).find(e=>e.textContent==='Закрыть').disabled"); page.keyboard.press('Escape'); dialog.wait_for(state='detached')
 assert page.get_by_role('button',name='Открыть настройку').evaluate('(e)=>e===document.activeElement')
 assert not errors,errors
 print('PASS: desktop/mobile layout, DOCX rendering, zoom, preview token invalidation, approval, explicit resolve, generation, Escape/focus restore. API calls:',len(calls))
 browser.close()
