import pytest
import asyncio


def test_overseas_roles_use_their_toolchain_instead_of_legacy_modes():
    from wda.router import route
    from wda.schemas import Mode
    for employee_id in ('overseas_source_review', 'overseas_image', 'overseas_analyst'):
        decision = asyncio.run(route('联调测试：审核广告并整理数据表格', [], employee_id=employee_id))
        assert decision.mode is Mode.CHAT
        assert decision.source == 'employee'
    command = asyncio.run(route('/状态', [], employee_id='overseas_source_review'))
    assert command.mode is Mode.COMMAND
    # 内置员工不受出海路由劫持
    builtin = asyncio.run(route('帮我整理这个表格', [], employee_id='spreadsheet_specialist'))
    assert builtin.source != 'employee'

from wda import groups, session
from wda.bot.errors import BotError
from wda.bot.handlers import _history_frames, earlier, room_chat
from wda.bot.message_api import delete_message
from wda.device_skills import DEFAULT_EMPLOYEES, _normalize_employee_state
from wda.overseas.metrics import next_brief, snapshot_from_pull
from wda.overseas.staff import ROSTER
from wda.preamble import employee_block


def test_group_send_persists_discussion_without_invoking_model(monkeypatch):
    from wda.bot import handlers
    async def unexpected_publish(*args, **kwargs):
        raise AssertionError('普通群讨论不应调用模型')
    monkeypatch.setattr(handlers, '_publish', unexpected_publish)
    room = groups.create_room('讨论测试')
    result = asyncio.run(handlers.send({'sessionId': room['id'], 'text': '先讨论原稿'}))
    assert result['dispatched'] is False
    assert room_chat({'roomId': room['id']})['items'][0]['text'] == '先讨论原稿'


def test_group_mention_binds_session_and_does_not_authorize_publish(monkeypatch):
    from wda.bot import handlers
    captured = {}
    async def capture_publish(text, **kwargs):
        captured.update(text=text, **kwargs)
        return 'test-turn'
    monkeypatch.setattr(handlers, '_publish', capture_publish)
    room = groups.create_room('分工测试')
    result = asyncio.run(handlers.send({'sessionId': room['id'], 'text': '@出海主管 看一下原稿'}))
    assert result['dispatched'] is True
    assert groups.get_room(room['id'])['session_key'] == captured['session_id']
    assert '不构成发布授权' in captured['text']
    assert captured['extra']['room_id'] == room['id']


def test_builtin_employees_and_overseas_roles_stay_separate():
    builtin_ids = {item['id'] for item in DEFAULT_EMPLOYEES}
    overseas_ids = {item['id'] for item in ROSTER.values()}
    # 6 个内置员工保持原样，不被改造成出海岗
    assert len(DEFAULT_EMPLOYEES) == 6
    assert builtin_ids == {
        'skill_specialist', 'spreadsheet_specialist', 'document_specialist',
        'code_engineer', 'desktop_operator', 'quick_commands',
    }
    # 11 个出海岗位各自独立，与内置员工不重叠
    assert len(overseas_ids) == 11
    assert overseas_ids.isdisjoint(builtin_ids)
    assert all(eid.startswith('overseas_') for eid in overseas_ids)


def test_builtin_employees_keep_bindings_and_overseas_roles_stay_enabled():
    migrated = _normalize_employee_state({'items': [
        {'id': 'skill_specialist', 'name': '信息核验专员', 'skill_ids': ['自定义技能'], 'mcp_tools': ['custom.tool']},
        {'id': 'overseas_image', 'name': '图文改编', 'enabled': True},
        {'id': 'custom-worker', 'name': '我的员工', 'tool_policy': 'office'},
    ]})['items']
    reviewer = next(item for item in migrated if item['id'] == 'skill_specialist')
    # 内置员工保留原名（不改成「内容审核员」）与用户绑定
    assert reviewer['name'] == '信息核验专员'
    assert reviewer['skill_ids'] == ['自定义技能']
    assert reviewer['mcp_tools'] == ['custom.tool']
    # 出海岗位不被强制停用
    assert next(item for item in migrated if item['id'] == 'overseas_image')['enabled'] is True
    assert next(item for item in migrated if item['id'] == 'custom-worker')['name'] == '我的员工'


def test_delete_is_persisted_and_keeps_other_message_ids():
    manager = session.get_sessions()
    selected = manager.create('me', title='delete-test')
    selected.add_user('重复')
    selected.add_assistant('回复')
    selected.add_user('重复')
    original_ids = [item['_seq'] for item in selected.history]
    manager.save(selected.key)
    delete_message({'sessionId': selected.key, 'seq': original_ids[0]})
    restored = session._load_persisted(selected.key)
    assert [item['_seq'] for item in restored.history] == original_ids[1:]
    assert restored.model_history() == [{'role': 'assistant', 'content': '回复'}, {'role': 'user', 'content': '重复'}]
    restored.add_assistant('新回复')
    assert restored.history[-1]['_seq'] > max(original_ids)
    with pytest.raises(BotError):
        delete_message({'sessionId': selected.key, 'seq': original_ids[0]})


def test_delete_last_message_gives_authoritative_empty_snapshot():
    selected = session.get_sessions().create('me', title='empty-test')
    selected.add_user('唯一消息')
    delete_message({'sessionId': selected.key, 'seq': selected.history[0]['_seq']})
    snapshot = earlier({'sessionId': selected.key})
    assert snapshot['authoritative'] is True
    assert snapshot['records'] == []


def test_message_ids_survive_bounded_history():
    selected = session.SessionState(key='sequence-test')
    for number in range(40):
        selected.add_user(str(number))
    snapshot = _history_frames(selected.key, list(selected.history), selected.created_at)
    assert snapshot['records'][0]['event']['seq'] == 16
    assert snapshot['cursor'] == 39


def test_delete_rejects_foreign_session_and_invalid_id():
    selected = session.get_sessions().create('another-user', title='private')
    selected.add_user('不可删除')
    with pytest.raises(BotError):
        delete_message({'sessionId': selected.key, 'seq': 0})
    assert len(selected.history) == 1
    own = session.get_sessions().create('me', title='invalid')
    own.add_user('保留')
    with pytest.raises(BotError):
        delete_message({'sessionId': own.key, 'seq': True})


def test_group_delete_preserves_other_messages_and_api_contract():
    room = groups.create_room('delete-test')
    groups.add_message(room['id'], role='user', who='me', text='原稿')
    groups.add_message(room['id'], role='assistant', who='Chief', text='已接收')
    before = room_chat({'roomId': room['id']})
    assert [item['kind'] for item in before['items']] == ['user', 'bot']
    delete_message({'roomId': room['id'], 'messageId': before['items'][0]['id']})
    after = room_chat({'roomId': room['id']})
    assert len(after['items']) == 1
    assert after['items'][0]['name'] == '出海主管'
    assert after['authoritative'] is True


def test_metrics_do_not_invent_completion_or_recommend_without_followers():
    for container, platform in [('image', 'instagram'), ('video', 'x')]:
        record = snapshot_from_pull({'market': 'en', 'container': container, 'platform': platform}, {'ok': True, 'views': 100, 'completion_rate': 90}, 1000)
        assert record['completion_rate'] is None
        assert '暂不作沿用判断' in next_brief([record], {})


def test_overseas_role_tools_have_separate_permissions():
    from wda.toolkit import _employee_tool_policy
    reviewer = _employee_tool_policy('overseas_source_review')[1] or set()
    analyst = _employee_tool_policy('overseas_analyst')[1] or set()
    operator = _employee_tool_policy('overseas_youtube')[1] or set()
    render = _employee_tool_policy('overseas_render')[1] or set()
    # 每个出海岗位都有只读的工作台入口
    for tools in (reviewer, analyst, operator, render):
        assert 'overseas.tasks' in tools
    # 能力按岗位分开，不能互相越权
    assert 'overseas.collect' not in reviewer
    assert 'overseas.collect' in analyst
    assert 'overseas.request_confirmation' in operator
    assert 'overseas.request_confirmation' not in analyst
    assert 'overseas.render' in render
    assert 'overseas.render' not in reviewer
