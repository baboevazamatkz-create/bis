"""Real two-origin popup handshake; personal fields never enter the URL."""
import http.server
import json
import os
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

MODULES = Path(__file__).resolve().parents[1] / 'src/modules/new-block'


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.split('?')[0] in ('/project-data.js', '/project-transfer.js', '/project-rules.js'):
            data = (MODULES / self.path.lstrip('/')).read_bytes()
            mime = 'text/javascript'
        else:
            script = """
              import {listenForProject,createActsLink} from '/project-transfer.js';
              const params=new URL(location.href).searchParams;
              if(params.has('sender')) {
                window.rows=[{id:'object',parent:null,role:'Объект',name:'Тестовый объект'}];
                window.link=createActsLink({actsOrigin:params.get('sender'),getBlocks:()=>window.rows,onStatus:value=>document.body.dataset.status=value});
                document.querySelector('button').onclick=()=>window.link.open();
              } else {
                listenForProject({allowedOrigin:'http://127.0.0.1:SENDER_PORT',onUpdate:blocks=>{document.body.dataset.name=blocks[0].name;}});
              }
            """.replace('SENDER_PORT', str(self.server.sender_port))
            data = ('<!doctype html><button>Открыть акты</button><script type="module">' + script + '</script>').encode()
            mime = 'text/html; charset=utf-8'
        self.send_response(200)
        self.send_header('Content-Type', mime)
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_args):
        pass


def main():
    sender = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    receiver = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    for server in (sender, receiver):
        server.sender_port = sender.server_port
        threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=os.environ.get('BIS_TEST_CHROMIUM'))
            page = browser.new_page()
            page.goto(f'http://127.0.0.1:{sender.server_port}/?sender=http://127.0.0.1:{receiver.server_port}')
            with page.expect_popup() as popup:
                page.get_by_role('button', name='Открыть акты').click()
            acts = popup.value
            acts.wait_for_function("document.body.dataset.name === 'Тестовый объект'")
            assert 'Тестовый' not in acts.url
            assert acts.evaluate("JSON.parse(localStorage.getItem('bis:project-structure:v1'))[0].name") == 'Тестовый объект'
            page.wait_for_function("document.body.dataset.status === 'Данные переданы в блок ИД'")
            page.evaluate("window.rows[0].name='Новая версия';window.link.update()")
            acts.wait_for_function("document.body.dataset.name === 'Новая версия'")
            browser.close()
        print(json.dumps({'cross_origin_popup': 'passed', 'live_update': 'passed', 'data_in_url': False}))
    finally:
        sender.shutdown()
        receiver.shutdown()


if __name__ == '__main__':
    main()
