import copy
import re

from wda.ai.tool_names import encode_tool_names


def test_tool_names_round_trip_and_history_without_mutating_inputs():
    tools = [{'type': 'function', 'function': {'name': name, 'description': 'test', 'parameters': {'type': 'object', 'properties': {}}}} for name in ('overseas.readers', 'overseas_readers', 'mcp.server.tool')]
    messages = [{'role': 'assistant', 'content': None, 'tool_calls': [{'id': 'call-1', 'type': 'function', 'function': {'name': 'overseas.readers', 'arguments': '{}'}}]}, {'role': 'tool', 'tool_call_id': 'call-1', 'name': 'overseas.readers', 'content': 'result'}]
    before = copy.deepcopy((messages, tools))
    encoded_messages, encoded_tools, originals = encode_tool_names(messages, tools)
    names = [tool['function']['name'] for tool in encoded_tools]
    assert all(re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', name) for name in names)
    assert len(set(names)) == 3
    assert names[1] == 'overseas_readers'
    assert originals[names[0]] == 'overseas.readers'
    assert encoded_messages[0]['tool_calls'][0]['function']['name'] == names[0]
    assert encoded_messages[1]['name'] == names[0]
    assert (messages, tools) == before
    assert encode_tool_names(messages, tools)[2] == originals


def test_tool_history_stays_valid_when_next_request_has_no_tools():
    messages = [{'role': 'assistant', 'tool_calls': [{'function': {'name': 'overseas.readers', 'arguments': '{}'}}]}]
    encoded, tools, originals = encode_tool_names(messages, None)
    assert tools is None
    assert originals[encoded[0]['tool_calls'][0]['function']['name']] == 'overseas.readers'
