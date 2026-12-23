"""Concurrent reading must leave chat and connection checks usable."""
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack

import pytest

from bis import ocr, runtime
from bis.llm.check import check_providers
from bis.llm.gateway import LLMGateway, ProviderEntry, set_gateway
from bis.llm.providers.offline import OfflineProvider
from bis.llm.types import LLMResponse, Message, ModelAdmissionError


class Provider:
    model = 'fixture'

    def __init__(self):
        self.calls = []

    def complete(self, messages, **kwargs):
        msg = messages[0]
        self.calls.append(msg)
        content = msg.images[0]['data'] if msg.images else 'OK'
        return LLMResponse(Message('assistant', content), 'end', 'fixture', self.model)


def gateway_for(provider):
    gateway = LLMGateway({'fixture': ProviderEntry(provider, 'confidential', capabilities=('text', 'vision'))})
    set_gateway(gateway)
    return gateway


def wait_for_queue(pool):
    deadline = time.monotonic() + 3
    while pool.snapshot()['waiting'] == 0 and time.monotonic() < deadline:
        time.sleep(.01)
    assert pool.snapshot()['waiting'] > 0


def test_two_pdfs_leave_room_for_check_and_chat(client, auth, monkeypatch):
    release = threading.Event()
    checking = threading.Event()
    probe_done = threading.Event()

    class SlowVision(Provider):
        def complete(self, messages, **kwargs):
            if messages[0].images:
                assert release.wait(12)
            elif 'столица России' in messages[0].content:
                checking.set()
                assert probe_done.wait(12)
            return super().complete(messages, **kwargs)

    provider = SlowVision()
    gateway = gateway_for(provider)
    pages = [str(i) for i in range(4)]
    monkeypatch.setattr(ocr, '_anthropic_images', lambda *_: [{'data': i} for i in pages])
    endpoint = '/api/ai/models/check'
    with ThreadPoolExecutor(max_workers=3) as pool:
        reads = [pool.submit(ocr._anthropic_recognize_pages, b'sample', 'application/pdf') for _ in range(2)]
        try:
            wait_for_queue(runtime.background_model_requests)
            probe = pool.submit(client.post, endpoint, headers=auth)
            assert checking.wait(3)
            status = client.get('/api/workspace/reading-status', headers=auth).json()['model_load']
            assert status['active'] == 3 and status['limit'] == 4
            assert status['background_limit'] == 2 and status['waiting'] >= 1
            assert client.post(endpoint, headers=auth).status_code == 503
            assert gateway.complete([Message('user', 'Привет')], task='chat').message.content == 'OK'
            probe_done.set()
            assert probe.result(timeout=3).json()['providers'][0]['ok']
            assert len(provider.calls) == 2 and not any(r.done() for r in reads)
        finally:
            probe_done.set()
            release.set()
        assert [r.result(timeout=3) for r in reads] == [pages, pages]
    assert runtime.model_load()['active'] == runtime.model_load()['waiting'] == 0
    assert runtime.background_model_requests.snapshot()['active'] == 0


def test_local_timeout_preserves_last_success_and_recovers(monkeypatch):
    provider = Provider()
    gateway = gateway_for(provider)
    gateway.entries['second'] = ProviderEntry(provider, 'confidential')
    assert gateway.complete([Message('user', 'Привет')]).message.content == 'OK'
    health = gateway.health.copy()
    monkeypatch.setattr(runtime, 'INTERACTIVE_WAIT', .02)
    with ExitStack() as held:
        for _ in range(runtime.model_requests.limit):
            held.enter_context(runtime.model_slot())
        result = check_providers(gateway, task='chat', json_check=False)
        assert len(result) == 1 and result[0]['skipped'] == 'busy'
        with pytest.raises(ModelAdmissionError, match='Запрос не отправлен'):
            gateway.complete([Message('user', 'Привет')])
        gateway.entries['offline'] = ProviderEntry(OfflineProvider(), 'confidential')
        fallback = gateway.complete([Message('user', 'Привет')])
        assert fallback.model == 'offline' and 'Запрос не отправлен' in fallback.message.content
        assert 'модель настроена, но не ответила' not in fallback.message.content
        assert gateway.health == health and len(provider.calls) == 1
        assert runtime.model_load()['waiting'] == 0
    assert check_providers(gateway, task='chat', json_check=False)[0]['ok']


@pytest.mark.parametrize('outcome', ['released', 'changed', 'cancelled'])
def test_queued_request_checks_current_connection_and_cancellation(outcome):
    provider = Provider()
    gateway = gateway_for(provider)
    stop = threading.Event()

    def chat():
        with runtime.cancel_model_wait_when(stop.is_set):
            return gateway.complete([Message('user', 'Привет')])

    with ThreadPoolExecutor(max_workers=1) as pool, ExitStack() as held:
        for _ in range(runtime.model_requests.limit - 1):
            held.enter_context(runtime.model_slot())
        with runtime.model_slot():
            future = pool.submit(chat)
            wait_for_queue(runtime.model_requests)
            if outcome == 'changed':
                set_gateway(None)
            if outcome == 'cancelled':
                stop.set()
            if outcome != 'released':
                with pytest.raises(ModelAdmissionError) as exc:
                    future.result(timeout=2)
                assert exc.value.reason == outcome
                assert not provider.calls and not gateway.health
        if outcome == 'released':
            assert future.result(timeout=2).message.content == 'OK'
            assert len(provider.calls) == 1
    assert runtime.model_load()['active'] == runtime.model_load()['waiting'] == 0


def test_browser_upload_and_reread_use_background_capacity(client, auth, monkeypatch, tmp_path):
    from bis.config import get_settings
    from bis.services import library_sync, source_reread

    observed = []
    monkeypatch.setattr(get_settings(), 'library_roots', [tmp_path])
    monkeypatch.setattr(library_sync, 'scan', lambda *a, **kw: observed.append(runtime.is_background()))
    response = client.post('/api/libraries/upload', headers=auth, data={'level': 'organization'},
                           files={'files': ('fixture.txt', b'sample', 'text/plain')})
    assert response.status_code == 201, response.text
    monkeypatch.setattr(source_reread, 'process', lambda doc: observed.append(runtime.is_background()))
    source_reread.process_many(['one', 'two'])
    assert observed == [True, True, True]
    assert not runtime.is_background()
