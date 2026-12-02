import json
import os
import re
from pathlib import Path


def require(value, message):
    if not value:
        raise ValueError(message)


def selector(value):
    require(isinstance(value, dict) and set(value) <= {'name', 'role', 'path'}, 'Invalid UI selector')
    require(value.get('name') or value.get('path') is not None, 'A selector needs an exact name or path')
    if 'name' in value:
        require(isinstance(value['name'], str) and 0 < len(value['name']) <= 300, 'Invalid exact name')
    if 'role' in value:
        require(isinstance(value['role'], str) and 0 < len(value['role']) <= 60, 'Invalid role')
    if 'path' in value:
        require(isinstance(value['path'], list) and len(value['path']) <= 30 and
                all(type(i) is int and 0 <= i <= 2000 for i in value['path']), 'Invalid UI path')
    return dict(value)


def numeric(value):
    require(isinstance(value, str) and re.fullmatch(r'[1-9][0-9]{3,19}', value), 'QQ identifiers must be numeric strings')
    return value


def validate(raw):
    require(isinstance(raw, dict), 'Configuration must be an object')
    out = dict(raw)
    out.setdefault('backend', 'generic')
    require(out['backend'] in ('generic', 'qqnt_private', 'qqnt_group'), 'Unknown desktop backend')
    native = out['backend'] != 'generic'
    native_group = out['backend'] == 'qqnt_group'
    if native:
        q = dict(out.get('qqnt', {}))
        for key in ('main', 'self_avatar', 'profile'):
            q[key] = selector(q.get(key))
        require(set(q) == {'main', 'self_avatar', 'profile'}, 'Unknown QQNT calibration option')
        out['qqnt'] = q
    out.setdefault('host', '127.0.0.1'); out.setdefault('port', 3002)
    out.setdefault('enabled', False); out.setdefault('app_name', 'qq')
    out.setdefault('poll_seconds', 2); out.setdefault('send_interval_seconds', 2)
    require(type(out['enabled']) is bool, 'enabled must be boolean')
    require(out['host'] in ('127.0.0.1', '::1') or raw.get('allow_network_bind') is True, 'Non-loopback bind requires explicit configuration')
    require(type(out['port']) is int and 1024 <= out['port'] <= 65535, 'Invalid port')
    require(isinstance(out['app_name'], str) and 0 < len(out['app_name']) <= 100, 'Invalid application name')
    for key in ('poll_seconds', 'send_interval_seconds'):
        require(type(out[key]) in (int, float) and 1 <= out[key] <= 60, 'Polling/send intervals must be 1..60 seconds')
    require(isinstance(raw.get('bindings', []), list) and len(raw.get('bindings', [])) <= 32, 'At most 32 conversations')
    bindings = []
    for entry in raw.get('bindings', []):
        require(isinstance(entry, dict) and entry.get('kind') in ('private', 'group'), 'Invalid conversation binding')
        b = dict(entry); numeric(b['id'])
        if native:
            require(native_group or b['kind'] == 'private', 'QQNT private backend only accepts a private binding')
            require(set(b) <= {'kind', 'id', 'label', 'verified', 'notices', 'attachments'}, 'QQNT backend does not use generic selectors')
            b.setdefault('verified', False)
            require(type(b['verified']) is bool, 'verified must be boolean')
            if 'attachments' in b:
                media = b['attachments']
                kinds = media.get('kinds') if isinstance(media, dict) else None
                require(isinstance(media, dict) and set(media) <= {'verified', 'kinds', 'receive'}
                        and isinstance(kinds, list) and 1 <= len(kinds) <= 2
                        and all(k in ('image', 'file') for k in kinds) and len(set(kinds)) == len(kinds)
                        and type(media.get('verified', False)) is bool
                        and type(media.get('receive', False)) is bool, 'QQNT supports calibrated images and files')
                b['attachments'] = {**media, 'verified': media.get('verified', False)}
            if 'notices' in b:
                require(b['kind'] == 'private', 'QQNT group notices are not calibrated')
                require(isinstance(b['notices'], dict) and set(b['notices']) <= {'verified'}, 'Invalid QQNT notice configuration')
                require(type(b['notices'].get('verified', False)) is bool, 'Invalid notice verified flag')
            bindings.append(b)
            continue
        for key in ('contact', 'header', 'target_identity', 'history', 'editor', 'send', 'body', 'sender_id'):
            b[key] = selector(b.get(key))
        require(b.get('row_key', 'accessible_id') in ('accessible_id', 'description', 'name'), 'Invalid stable row key source')
        b.setdefault('row_key', 'accessible_id')
        b.setdefault('verified', False)
        require(type(b['verified']) is bool, 'verified must be boolean')
        if 'attachments' in b:
            m=b['attachments'];require(isinstance(m,dict),'Invalid attachment calibration')
            for key in ('button','dialog','path','accept','row_name','row_kind'):
                m[key]=selector(m.get(key))
            for key in ('final_send','row_path'):
                if key in m:m[key]=selector(m[key])
            require(type(m.get('verified',False)) is bool,'Invalid attachment verified flag')
            m.setdefault('verified',False)
            kinds=m.get('kinds',[])
            require(isinstance(kinds,list) and kinds and all(isinstance(k,str) for k in kinds) and set(kinds)<= {'image','file','video'} and len(set(kinds))==len(kinds),'Attachment kinds must be image/file/video')
        if 'notices' in b:
            n=b['notices'];require(isinstance(n,dict),'Invalid notice calibration')
            for key in ('row_type','actor_id','target_id'):n[key]=selector(n.get(key))
            require(type(n.get('verified',False)) is bool,'Invalid notice verified flag')
            n.setdefault('verified',False)
            require(all(n[k]!=b['body'] for k in ('row_type','actor_id','target_id')) and
                    len({json.dumps(n[k],sort_keys=True) for k in ('row_type','actor_id','target_id')})==3,
                    'Notice kind and numeric identities must use distinct genuine fields, never the message body')
        bindings.append(b)
    require(len({(b['kind'], b['id']) for b in bindings}) == len(bindings), 'Duplicate conversation bindings')
    out['bindings'] = bindings
    if native:
        require(len({b['kind'] for b in bindings}) == len(bindings),
                'QQNT accepts at most one private binding and one detached group binding')
        if out.get('self_id'):
            numeric(out['self_id'])
            require(all(b['id'] != out['self_id'] for b in bindings if b['kind'] == 'private'),
                    'QQNT peer must differ from self')
    out.setdefault('heartbeat_seconds',15)
    require(type(out['heartbeat_seconds']) is int and 5<=out['heartbeat_seconds']<=60,'Heartbeat interval must be 5..60 seconds')
    out.setdefault('blocked_labels', ['二维码登录', '安全验证', '账号安全限制'])
    require(isinstance(out['blocked_labels'], list) and len(out['blocked_labels']) <= 30 and
            all(isinstance(s, str) and 0 < len(s) <= 200 for s in out['blocked_labels']), 'Invalid blocked labels')
    if out['enabled']:
        numeric(out.get('self_id'))
        if not native:
            out['identity'] = selector(out.get('identity'))
        require(out['bindings'] and all(b['verified'] for b in out['bindings']), 'Calibrate and verify all enabled bindings first')
    return out


def load(path):
    path = Path(path)
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= 131072, 'Configuration is not an ordinary small file')
    return validate(json.loads(path.read_text(encoding='utf-8-sig')))


def token_from_environment():
    token = os.environ.get('QQ_DESKTOP_TOKEN', '')
    require(len(token) >= 32 and len(token) <= 256 and not any(c.isspace() for c in token), 'QQ_DESKTOP_TOKEN needs 32..256 non-whitespace characters')
    return token
