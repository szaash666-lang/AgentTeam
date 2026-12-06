import asyncio
import copy
from types import SimpleNamespace

import pytest

from wda.overseas.drafting import prepare, validate_review, validate_adapted
from wda.overseas.pipeline import Pipeline
from wda.overseas.production import render


SOURCE = "今天介绍我们的收纳盒。"
LOCALIZED = {"rows": [{"original": SOURCE, "rewritten": "Meet our storage box.", "changed": ["语言"]}]}
ADAPTED = {"cards": [{"point": "Storage box", "prompt": "A tidy desk", "on_image": "Keep it tidy", "alt": "Box on a desk"}], "story": {"hook": "Keep it tidy", "script": "Meet our storage box.", "shots": [{"prompt": "A box on a desk", "line": "Keep it tidy", "duration": 5}]}, "x_text": "Meet our storage box."}
CLEAR = {"hard": False, "hits": []}


class FakeAI:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = 0

    async def chat_json(self, *args, **kwargs):
        self.calls += 1
        return copy.deepcopy(next(self.responses))


@pytest.fixture
def pipeline(tmp_path):
    return Pipeline(settings={"asset_dir": tmp_path, "glossary_dir": tmp_path / "terms", "markets": ["en"], "brand_bans": [], "image_endpoint": "", "video_endpoint": "", "api_key_env": "TEST_ONLY", "video_timeout_sec": 900, "text_limit": 280})


def test_real_drafting_stops_before_paid_generation(pipeline):
    ai = FakeAI([CLEAR, LOCALIZED, CLEAR, ADAPTED])
    piece = asyncio.run(prepare(SOURCE, ai=ai, pipeline=pipeline))
    assert ai.calls == 4
    assert piece['source_review_passed'] is True
    assert {cut['state'] for cut in piece['cuts'].values()} == {'待生成'}
    assert piece['cuts']['en:image']['localization_rows'] == LOCALIZED['rows']
    assert pipeline.load(piece['id']) == piece


def test_source_hard_stop_never_localizes(pipeline):
    blocked = {"hard": True, "hits": [{"sentence": SOURCE, "risk": "品牌禁区", "level": "硬拦截", "reason": "测试限制"}]}
    ai = FakeAI([blocked])
    piece = asyncio.run(prepare(SOURCE, ai=ai, pipeline=pipeline))
    assert ai.calls == 1
    assert piece['state'] == '整篇停止'
    assert piece['cuts'] == {}


def test_local_hard_stop_freezes_only_one_market(pipeline):
    blocked = {"hard": True, "hits": [{"sentence": "Meet our storage box.", "risk": "当地规则", "level": "硬拦截", "reason": "测试限制"}]}
    ai = FakeAI([CLEAR, LOCALIZED, blocked, LOCALIZED, CLEAR, ADAPTED])
    piece = asyncio.run(prepare(SOURCE, ['en', 'es'], ai=ai, pipeline=pipeline))
    assert piece['cuts']['en:image']['state'] == '已冻结'
    assert piece['cuts']['es:image']['state'] == '待生成'


def test_untranslated_source_stays_at_localization(pipeline):
    ai = FakeAI([CLEAR, {"rows": [{"original": SOURCE, "rewritten": SOURCE, "changed": []}]}])
    piece = asyncio.run(prepare(SOURCE, ai=ai, pipeline=pipeline))
    assert ai.calls == 2
    assert piece['cuts']['en:image']['state'] == '本土化'
    assert not piece['cuts']['en:image'].get('local_review_passed')


def test_review_cannot_reference_invented_sentence():
    with pytest.raises(ValueError, match='原文'):
        validate_review({"hard": True, "hits": [{"sentence": "不存在的原句", "level": "硬拦截", "reason": "测试"}]}, SOURCE)


def test_empty_story_and_long_x_copy_are_not_ready():
    raw = copy.deepcopy(ADAPTED)
    raw['story']['shots'] = []
    raw['x_text'] = 'x' * 281
    result = validate_adapted(raw, 'rtl', 280)
    assert result['x_over_limit'] is True
    assert result['story_ready'] is False
    assert result['cards'][0]['rtl'] is True


def test_render_enforces_review_and_uses_stable_request_ids(pipeline):
    piece = asyncio.run(prepare(SOURCE, ai=FakeAI([CLEAR, LOCALIZED, CLEAR, ADAPTED]), pipeline=pipeline))
    submissions = []
    def download(url, target):
        target.write_bytes(b'test-image')
        return True
    pipeline.renderer = SimpleNamespace(ready=lambda kind: True, _download=download)
    def submit(kind, owner, request_id, prompt):
        submissions.append(request_id)
        return 200, {"status": "succeeded", "url": "https://example.invalid/image"}
    service = SimpleNamespace(_submit=submit)
    piece['source_review_passed'] = False
    with pytest.raises(ValueError, match='审核'):
        render(piece, 'en', 'image', pipeline, service)
    assert not submissions
    piece['source_review_passed'] = True
    first = render(piece, 'en', 'image', pipeline, service)
    assert first['state'] == '待确认'
    assert [row['status'] for row in first['deliveries']] == ['此容器不发布', '此容器不发布', '待发', '待发']
    render(piece, 'en', 'image', pipeline, service)
    assert len(submissions) == 1


def test_unknown_video_never_enters_confirmation(pipeline):
    piece = asyncio.run(prepare(SOURCE, ai=FakeAI([CLEAR, LOCALIZED, CLEAR, ADAPTED]), pipeline=pipeline))
    pipeline.renderer = SimpleNamespace(ready=lambda kind: True)
    service = SimpleNamespace(_submit=lambda *args: (409, {"status": "unknown", "detail": "结果未知"}))
    result = render(piece, 'en', 'video', pipeline, service)
    assert result['state'] == '成片失败'
    assert pipeline.request_confirm(piece, 'en', 'video', 'test')['ok'] is False


def ready_image(pipeline):
    from wda.overseas.pipeline import _deliveries, _digest
    piece = asyncio.run(prepare(SOURCE, ai=FakeAI([CLEAR, LOCALIZED, CLEAR, ADAPTED]), pipeline=pipeline))
    cut = piece['cuts']['en:image']
    asset = pipeline.asset_dir / 'ready.png'
    asset.write_bytes(b'image-version-1')
    cut.update(state='待确认', assets=[str(asset)], deliveries=_deliveries('en', 'image', cut['localized'], cut['card'], cut['adapted'], [str(asset)]))
    params = {'piece_id': piece['id'], 'market': 'en', 'container': 'image', 'revision': 1, 'asset_digest': _digest(cut['assets']), 'session_key': 'test-main'}
    pipeline.save(piece)
    return piece, params


def test_publish_requires_confirmation_and_retry_skips_success(pipeline):
    piece, params = ready_image(pipeline)
    calls = []
    def publish_instagram(pack):
        calls.append('instagram')
        return {'status': '已发出', 'external_id': 'ig-1', 'published_at': 1}
    def publish_x(pack):
        calls.append('x')
        return {'status': '失败', 'error': '缺凭据'} if calls.count('x') == 1 else {'status': '已发出', 'external_id': 'x-1', 'published_at': 2}
    pipeline.publishers = {'instagram': SimpleNamespace(publish=publish_instagram), 'x': SimpleNamespace(publish=publish_x)}
    assert not pipeline.execute(piece, params)['ok']
    assert calls == []
    pipeline.gate = SimpleNamespace(authorize_coding=lambda *args, **kwargs: None)
    assert pipeline.execute(piece, params)['ok']
    assert calls == ['instagram', 'x']
    pipeline.retry_failed(piece, 'en', 'image')
    assert calls == ['instagram', 'x', 'x']
    pipeline.retry_failed(piece, 'en', 'image')
    assert calls == ['instagram', 'x', 'x']


def test_changed_media_invalidates_old_approval(pipeline):
    piece, params = ready_image(pipeline)
    pipeline.gate = SimpleNamespace(authorize_coding=lambda *args, **kwargs: None)
    from pathlib import Path
    Path(piece['cuts']['en:image']['assets'][0]).write_bytes(b'changed')
    pipeline.publishers = {}
    assert pipeline.execute(piece, params)['error'] == '成片版本已变'


def test_unknown_publish_does_not_block_other_platform_or_retry(pipeline):
    piece, params = ready_image(pipeline)
    calls = []
    def unknown(pack):
        calls.append('instagram')
        raise TimeoutError('上游结果未知')
    def success(pack):
        calls.append('x')
        return {'status': '已发出', 'external_id': 'x-1', 'published_at': 1}
    pipeline.gate = SimpleNamespace(authorize_coding=lambda *args, **kwargs: None)
    pipeline.publishers = {'instagram': SimpleNamespace(publish=unknown), 'x': SimpleNamespace(publish=success)}
    result = pipeline.execute(piece, params)
    assert result['state'] == '发布结果未知'
    pipeline.retry_failed(piece, 'en', 'image')
    assert calls == ['instagram', 'x']


def test_rework_invalidates_confirmation_before_model_completes(pipeline, monkeypatch):
    from wda.overseas import drafting, workspace
    piece, params = ready_image(pipeline)
    monkeypatch.setattr(drafting, 'Pipeline', lambda: pipeline)
    monkeypatch.setattr(workspace, 'read_piece', pipeline.load)
    class VerifyAI:
        async def chat_json(self, *args, **kwargs):
            persisted = pipeline.load(piece['id'])['cuts']['en:image']
            assert persisted['revision'] == 2
            assert persisted['state'] == '改编'
            assert persisted['confirmations'] == []
            return copy.deepcopy(ADAPTED)
    result = asyncio.run(drafting.revise(piece['id'], 'en', 'image', '调整开头', ai=VerifyAI()))
    assert result['state'] == '待生成'
    pipeline.gate = SimpleNamespace(authorize_coding=lambda *args, **kwargs: None)
    assert pipeline.execute(pipeline.load(piece['id']), params)['ok'] is False


def test_publish_timeout_is_unknown_not_retryable_failure(monkeypatch):
    import httpx
    from wda.overseas.postiz import PostizClient, publish_result
    def timeout(*args, **kwargs):
        raise httpx.ReadTimeout('test')
    client = PostizClient(api_key='test-placeholder')
    monkeypatch.setattr(client, 'resolve_integration', lambda platform: {'id': 'test', 'identifier': 'x'})
    monkeypatch.setattr(client, '_upload_pack_media', lambda pack: [{'id': 'test', 'path': 'test'}])
    monkeypatch.setattr(client._http, 'request', timeout)
    assert publish_result(client, 'x', {'text': 'test'})['status'] == '发布结果未知'
