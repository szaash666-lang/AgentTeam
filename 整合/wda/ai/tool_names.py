import copy
import hashlib
import re


def encode_tool_names(messages, tools):
    names = {str((tool.get('function') or {}).get('name') or '') for tool in tools or []}
    for message in messages:
        for call in message.get('tool_calls') or []:
            names.add(str((call.get('function') or {}).get('name') or ''))
    reserved = {name for name in names if re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', name)}
    mapping = {}
    for name in sorted(names - reserved):
        alias = 'tool_' + hashlib.sha256(name.encode()).hexdigest()[:40]
        while alias in reserved:
            alias = 'tool_' + hashlib.sha256(alias.encode()).hexdigest()[:40]
        mapping[name] = alias
        reserved.add(alias)
    if not mapping:
        return messages, tools, {}
    encoded_tools = copy.deepcopy(tools)
    for tool in encoded_tools or []:
        function = tool.get('function') or {}
        name = function.get('name')
        if name in mapping:
            function['name'] = mapping[name]
            function['description'] = f"[{name}] " + str(function.get('description') or '')
    encoded_messages = copy.deepcopy(messages)
    for message in encoded_messages:
        for call in message.get('tool_calls') or []:
            function = call.get('function') or {}
            function['name'] = mapping.get(function.get('name'), function.get('name'))
        if message.get('role') == 'tool' and message.get('name') in mapping:
            message['name'] = mapping[message['name']]
    return encoded_messages, encoded_tools, {alias: name for name, alias in mapping.items()}
