#!/usr/bin/env python3
"""New API Dashboard - 砂糖酱版 ♡ (with auth)"""
import http.server
import json
import sqlite3
import os
import urllib.parse
import hashlib
import time
import secrets
import bcrypt
from datetime import datetime, timezone, timedelta

DB_PATH = os.environ.get("DASHBOARD_DB_PATH", "/root/new-api/data/one-api.db")
PORT = int(os.environ.get("DASHBOARD_PORT", "6650"))
API_BASE = os.environ.get("DASHBOARD_API_BASE", "http://localhost:6600")
CST = timezone(timedelta(hours=8))

# quota 单位: New API 默认 $1 = 500000
QUOTA_PER_UNIT = 500000

# Session 存储 (内存中，重启失效)
sessions = {}  # token -> {user_id, username, role, created_at}
SESSION_EXPIRE = 2592000  # 30天过期


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def verify_password(username, password):
    """验证用户名密码，返回用户信息或 None"""
    db = get_db()
    user = db.execute(
        "SELECT id, username, role, status, password FROM users WHERE username = ?",
        (username,)
    ).fetchone()
    db.close()
    
    if not user:
        return None
    if user['status'] != 1:  # 被禁用
        return None
    
    try:
        stored_hash = user['password']
        if bcrypt.checkpw(password.encode('utf-8'), stored_hash.encode('utf-8')):
            return {
                'user_id': user['id'],
                'username': user['username'],
                'role': user['role']
            }
    except Exception:
        pass
    return None


def create_session(user_info):
    """创建 session，返回 token"""
    token = secrets.token_hex(32)
    sessions[token] = {
        **user_info,
        'created_at': time.time()
    }
    return token


def check_session(token):
    """检查 session 是否有效"""
    if not token or token not in sessions:
        return None
    session = sessions[token]
    if time.time() - session['created_at'] > SESSION_EXPIRE:
        del sessions[token]
        return None
    return session


def cleanup_sessions():
    """清理过期 session"""
    now = time.time()
    expired = [t for t, s in sessions.items() if now - s['created_at'] > SESSION_EXPIRE]
    for t in expired:
        del sessions[t]


MAX_RANGE_SECONDS = 14 * 86400  # 看板仅保留最近两周数据


def clamp_range(start_time, end_time):
    """把查询时间范围夹紧到最近两周内（超出部分直接截断）"""
    now = int(time.time())
    floor = now - MAX_RANGE_SECONDS
    try:
        s = int(float(start_time)) if start_time else floor
        e = int(float(end_time)) if end_time else now
    except (TypeError, ValueError):
        s, e = floor, now
    if s < floor:
        s = floor
    if e > now:
        e = now
    if e <= s:
        e = now
    return s, e


def query_logs(model=None, username=None, token_name=None, channel=None, start_time=None, end_time=None, 
               page=1, per_page=50, current_user=None):
    """查询日志，支持筛选"""
    db = get_db()
    conditions = ["logs.type IN (2, 5)"]  # API 调用日志和错误日志
    params = []
    
    # 权限控制：非管理员只能看自己的数据
    if current_user and current_user.get('role') != 100:
        conditions.append("username = ?")
        params.append(current_user['username'])
    elif username:
        conditions.append("username = ?")
        params.append(username)
    
    if model:
        conditions.append("model_name = ?")
        params.append(model)
    if token_name:
        conditions.append("token_name = ?")
        params.append(token_name)
    # 渠道筛选仅管理员可用（渠道属内部信息）
    is_admin = bool(current_user) and current_user.get('role') == 100
    if channel and str(channel).isdigit() and (is_admin or not current_user):
        conditions.append("logs.channel_id = ?")
        params.append(int(channel))
    if username:
        conditions.append("username = ?")
        params.append(username)
    if start_time:
        conditions.append("created_at >= ?")
        params.append(int(start_time))
    if end_time:
        conditions.append("created_at <= ?")
        params.append(int(end_time))
    
    where = " AND ".join(conditions) if conditions else "1=1"
    
    # 获取总数
    count_sql = f"SELECT COUNT(*) as total FROM logs WHERE {where}"
    total = db.execute(count_sql, params).fetchone()['total']
    
    # 获取数据
    offset = (page - 1) * per_page
    data_sql = f"""
        SELECT logs.id, user_id, created_at, logs.type as log_type,
               username, token_name, model_name,
               quota, prompt_tokens, completion_tokens, use_time,
               channel_id, channel_name, is_stream,
               COALESCE(NULLIF(channels.remark, ''), channels.name) as channel_remark,
               ip, logs.`group` as user_group, logs.other, logs.content
        FROM logs
        LEFT JOIN channels ON logs.channel_id = channels.id
        WHERE {where}
        ORDER BY created_at DESC 
        LIMIT ? OFFSET ?
    """
    rows = db.execute(data_sql, params + [per_page, offset]).fetchall()
    db.close()
    
    import json as _json
    logs = []
    for r in rows:
        # 从 other 字段提取 cache_tokens 和模型重定向信息
        cache_tokens = 0
        upstream_model_name = ''
        is_model_mapped = False
        response_model = ''
        frt = 0
        tps = 0
        if r['other']:
            try:
                other = _json.loads(r['other'])
                cache_tokens = other.get('cache_tokens', 0) or 0
                is_model_mapped = bool(other.get('is_model_mapped'))
                upstream_model_name = other.get('upstream_model_name') or ''
                response_model = other.get('response_model') or ''
                frt = other.get('frt', 0) or 0
                tps = other.get('tps', 0) or 0
            except:
                pass
        # 新版 new-api 用 response_model 记录实际响应模型
        if not is_model_mapped and response_model and response_model != (r['model_name'] or ''):
            is_model_mapped = True
        
        logs.append({
            'id': r['id'],
            'user_id': r['user_id'],
            'created_at': r['created_at'],
            'log_type': r['log_type'],
            'username': r['username'],
            'token_name': r['token_name'],
            'model_name': r['model_name'],
            'upstream_model_name': upstream_model_name,
            'response_model': response_model,
            'is_model_mapped': is_model_mapped,
            'quota': r['quota'],
            'prompt_tokens': r['prompt_tokens'],
            'completion_tokens': r['completion_tokens'],
            'cache_tokens': cache_tokens,
            'use_time': r['use_time'],
            'is_stream': bool(r['is_stream']),
            'frt': frt,
            'tps': tps,
            'channel_id': r['channel_id'] if is_admin else None,
            'channel_name': r['channel_name'] if is_admin else '',
            'channel_remark': r['channel_remark'] if is_admin else '',
            'error_content': r['content'] if r['log_type'] == 5 else '',
            'ip': r['ip'],
            'user_group': r['user_group'],
        })
    
    return {'total': total, 'page': page, 'per_page': per_page, 'logs': logs}


def get_stats(model=None, username=None, token_name=None, channel=None, start_time=None, end_time=None,
              group_by='day', current_user=None):
    """获取统计数据"""
    db = get_db()
    conditions = ["type = 2"]
    params = []
    
    # 权限控制：非管理员只能看自己的数据
    if current_user and current_user.get('role') != 100:
        conditions.append("username = ?")
        params.append(current_user['username'])
    elif username:
        conditions.append("username = ?")
        params.append(username)
    if model:
        conditions.append("model_name = ?")
        params.append(model)
    if token_name:
        conditions.append("token_name = ?")
        params.append(token_name)
    # 渠道筛选仅管理员可用（渠道属内部信息）
    if channel and str(channel).isdigit() and (not current_user or current_user.get('role') == 100):
        conditions.append("channel_id = ?")
        params.append(int(channel))
    if username:
        conditions.append("username = ?")
        params.append(username)
    if start_time:
        conditions.append("created_at >= ?")
        params.append(int(start_time))
    if end_time:
        conditions.append("created_at <= ?")
        params.append(int(end_time))
    
    where = " AND ".join(conditions) if conditions else "1=1"
    
    # 总量统计
    total_sql = f"""
        SELECT COUNT(*) as call_count,
               COALESCE(SUM(prompt_tokens), 0) as total_prompt,
               COALESCE(SUM(completion_tokens), 0) as total_completion,
               COALESCE(SUM(quota), 0) as total_quota,
               COALESCE(SUM(CASE WHEN other LIKE '%cache_tokens%' AND json_valid(other)
                                 THEN COALESCE(json_extract(other, '$.cache_tokens'), 0) ELSE 0 END), 0) as total_cache,
               COALESCE(SUM(CASE WHEN other LIKE '%cache_tokens%' THEN prompt_tokens ELSE 0 END), 0) as cache_prompt
        FROM logs WHERE {where}
    """
    totals = db.execute(total_sql, params).fetchone()

    # 平均缓存命中率 = 缓存读取 tokens / 输入 tokens（只统计上报了缓存信息的请求，避免 embedding 等无缓存请求稀释）
    cache_prompt = totals['cache_prompt'] or 0
    cache_hit_rate = round(totals['total_cache'] / cache_prompt * 100, 1) if cache_prompt else 0.0
    
    # 按时间段分组统计
    if group_by == 'hour':
        # 小时桶直接按 Unix 时间戳截断，避免先转本地时间字符串再转回时间戳导致前端二次 +8 小时偏移。
        time_expr = "(created_at / 3600) * 3600"
    elif group_by == 'month':
        time_expr = "CAST(strftime('%s', strftime('%Y-%m-01', datetime(created_at, 'unixepoch', 'localtime'))) AS INTEGER)"
    else:
        time_expr = "CAST(strftime('%s', strftime('%Y-%m-%d', datetime(created_at, 'unixepoch', 'localtime'))) AS INTEGER)"
    
    time_sql = f"""
        SELECT {time_expr} as time_bucket,
               COUNT(*) as call_count,
               COALESCE(SUM(prompt_tokens), 0) as prompt_tokens,
               COALESCE(SUM(completion_tokens), 0) as completion_tokens,
               COALESCE(SUM(quota), 0) as quota
        FROM logs WHERE {where}
        GROUP BY time_bucket
        ORDER BY time_bucket ASC
    """
    time_data = db.execute(time_sql, params).fetchall()
    
    # 按模型统计
    model_sql = f"""
        SELECT model_name,
               COUNT(*) as call_count,
               COALESCE(SUM(prompt_tokens), 0) as prompt_tokens,
               COALESCE(SUM(completion_tokens), 0) as completion_tokens,
               COALESCE(SUM(quota), 0) as quota
        FROM logs WHERE {where}
        GROUP BY model_name
        ORDER BY quota DESC
    """
    model_data = db.execute(model_sql, params).fetchall()
    
    # 按用户统计
    user_sql = f"""
        SELECT username,
               COUNT(*) as call_count,
               COALESCE(SUM(prompt_tokens), 0) as prompt_tokens,
               COALESCE(SUM(completion_tokens), 0) as completion_tokens,
               COALESCE(SUM(quota), 0) as quota
        FROM logs WHERE {where}
        GROUP BY username
        ORDER BY quota DESC
    """
    user_data = db.execute(user_sql, params).fetchall()
    db.close()
    
    return {
        'totals': {
            'call_count': totals['call_count'],
            'prompt_tokens': totals['total_prompt'],
            'completion_tokens': totals['total_completion'],
            'total_tokens': totals['total_prompt'] + totals['total_completion'],
            'total_quota': totals['total_quota'],
            'total_usd': round(totals['total_quota'] / QUOTA_PER_UNIT, 4),
            'cache_tokens': totals['total_cache'],
            'cache_hit_rate': cache_hit_rate
        },
        'time_series': [{
            'time': r['time_bucket'],
            'call_count': r['call_count'],
            'prompt_tokens': r['prompt_tokens'],
            'completion_tokens': r['completion_tokens'],
            'total_tokens': r['prompt_tokens'] + r['completion_tokens'],
            'quota': r['quota'],
            'usd': round(r['quota'] / QUOTA_PER_UNIT, 4)
        } for r in time_data],
        'by_model': [{
            'model_name': r['model_name'],
            'call_count': r['call_count'],
            'prompt_tokens': r['prompt_tokens'],
            'completion_tokens': r['completion_tokens'],
            'total_tokens': r['prompt_tokens'] + r['completion_tokens'],
            'quota': r['quota'],
            'usd': round(r['quota'] / QUOTA_PER_UNIT, 4)
        } for r in model_data],
        'by_user': [{
            'username': r['username'],
            'call_count': r['call_count'],
            'prompt_tokens': r['prompt_tokens'],
            'completion_tokens': r['completion_tokens'],
            'total_tokens': r['prompt_tokens'] + r['completion_tokens'],
            'quota': r['quota'],
            'usd': round(r['quota'] / QUOTA_PER_UNIT, 4)
        } for r in user_data]
    }


def get_filter_options(current_user=None, start_time=None, end_time=None):
    """获取筛选选项

    start_time / end_time (unix 秒) 可选：只返回该时间范围内有记录的选项，
    避免下拉框里塞满当前区间根本没有数据的模型/用户/令牌/渠道。
    """
    db = get_db()

    def time_conds(prefix=''):
        conds, params = [], []
        if start_time:
            conds.append(f"{prefix}created_at >= ?")
            params.append(int(start_time))
        if end_time:
            conds.append(f"{prefix}created_at <= ?")
            params.append(int(end_time))
        return conds, params

    conds, tparams = time_conds()
    t_sql = ''.join(f" AND {c}" for c in conds)

    # 权限控制：非管理员只能看到自己使用过的模型/令牌
    if current_user and current_user.get('role') != 100:
        models = [r[0] for r in db.execute(
            "SELECT DISTINCT model_name FROM logs WHERE type=2 AND model_name != '' AND username = ?" + t_sql + " ORDER BY model_name",
            [current_user['username']] + tparams
        ).fetchall()]
        users = [current_user['username']]  # 普通用户只能看到自己
        tokens = [r[0] for r in db.execute(
            "SELECT DISTINCT token_name FROM logs WHERE type=2 AND token_name != '' AND username = ?" + t_sql + " ORDER BY token_name",
            [current_user['username']] + tparams
        ).fetchall()]
    else:
        models = [r[0] for r in db.execute(
            "SELECT DISTINCT model_name FROM logs WHERE type=2 AND model_name != ''" + t_sql + " ORDER BY model_name",
            tparams
        ).fetchall()]
        users = [r[0] for r in db.execute(
            "SELECT DISTINCT username FROM logs WHERE type=2 AND username != ''" + t_sql + " ORDER BY username",
            tparams
        ).fetchall()]
        tokens = [r[0] for r in db.execute(
            "SELECT DISTINCT token_name FROM logs WHERE type=2 AND token_name != ''" + t_sql + " ORDER BY token_name",
            tparams
        ).fetchall()]
    
    # 渠道列表（logs 中出现过的渠道，与 channels 表 join 取备注名）
    # 渠道属内部信息：普通用户不下发任何渠道数据
    l_conds, l_params = time_conds('l.')
    l_sql = ''.join(f" AND {c}" for c in l_conds)
    if current_user and current_user.get('role') != 100:
        channels = []
    else:
        channels = [{'id': r['id'], 'label': r['label']} for r in db.execute(
            "SELECT DISTINCT c.id, COALESCE(NULLIF(c.remark, ''), c.name) as label "
            "FROM logs l JOIN channels c ON l.channel_id = c.id "
            "WHERE l.type=2 AND l.channel_id > 0" + l_sql + " ORDER BY c.id",
            l_params
        ).fetchall()]
    
    db.close()
    return {'models': models, 'users': users, 'tokens': tokens, 'channels': channels, 'is_admin': current_user.get('role') == 100 if current_user else False}


class DashboardHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass
    
    def get_cookie(self, name):
        """从 Cookie 中获取值"""
        cookie_str = self.headers.get('Cookie', '')
        for part in cookie_str.split(';'):
            part = part.strip()
            if part.startswith(f'{name}='):
                return part[len(name)+1:]
        return None
    
    def set_cookie(self, name, value, max_age=SESSION_EXPIRE):
        """设置 Cookie"""
        self.send_header('Set-Cookie', f'{name}={value}; Path=/; HttpOnly; SameSite=Lax; Max-Age={max_age}')
    
    def send_json(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Access-Control-Allow-Origin', '*')
        self.end_headers()
        self.wfile.write(body)
    
    def send_html(self, html):
        body = html.encode()
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Cache-Control', 'no-store, no-cache, must-revalidate, max-age=0')
        self.send_header('Pragma', 'no-cache')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    
    def redirect(self, url):
        self.send_response(302)
        self.send_header('Location', url)
        self.send_header('Content-Length', '0')
        self.end_headers()
    
    def get_session(self):
        """获取当前 session"""
        token = self.get_cookie('dashboard_session')
        return check_session(token)
    
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        params = urllib.parse.parse_qs(parsed.query)
        
        def get_param(key, default=None):
            return params.get(key, [default])[0]
        
        # 登录页面
        if path == '/login':
            html_path = os.path.join(os.path.dirname(__file__), 'login.html')
            with open(html_path, 'r', encoding='utf-8') as f:
                html = f.read()
                # 注入 API_BASE 配置
                html = html.replace(
                    "window.__API_BASE__ || 'http://localhost:6600'",
                    f"'{API_BASE}'"
                )
                self.send_html(html)
            return
        
        # 登出
        if path == '/logout':
            token = self.get_cookie('dashboard_session')
            if token and token in sessions:
                del sessions[token]
            self.send_response(302)
            self.set_cookie('dashboard_session', '', max_age=0)
            self.send_header('Location', '/login')
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        
        # 网站图标（无需鉴权，浏览器会自动请求）
        if path == '/icon.jpg' or path == '/favicon.ico':
            icon_path = os.path.join(os.path.dirname(__file__), 'icon.jpg')
            if os.path.exists(icon_path):
                with open(icon_path, 'rb') as f:
                    content = f.read()
                self.send_response(200)
                self.send_header('Content-Type', 'image/jpeg')
                self.send_header('Content-Length', str(len(content)))
                self.send_header('Cache-Control', 'public, max-age=86400')
                self.end_headers()
                self.wfile.write(content)
            else:
                self.send_json({'error': 'Not found'}, 404)
            return

        # 静态资源（如果有的话）
        if path.startswith('/static/'):
            base_dir = os.path.join(os.path.dirname(__file__), 'static')
            requested = urllib.parse.unquote(path[len('/static/'):])
            file_path = os.path.realpath(os.path.join(base_dir, requested))
            base_real = os.path.realpath(base_dir)
            if not file_path.startswith(base_real + os.sep):
                self.send_json({'error': 'Not found'}, 404)
                return
            if os.path.isfile(file_path):
                with open(file_path, 'rb') as f:
                    content = f.read()
                self.send_response(200)
                if path.endswith('.css'):
                    self.send_header('Content-Type', 'text/css')
                elif path.endswith('.js'):
                    self.send_header('Content-Type', 'application/javascript')
                else:
                    self.send_header('Content-Type', 'application/octet-stream')
                self.send_header('Content-Length', str(len(content)))
                self.end_headers()
                self.wfile.write(content)
            else:
                self.send_json({'error': 'Not found'}, 404)
            return
        
        # API 接口需要鉴权
        if path.startswith('/api/'):
            session = self.get_session()
            if not session:
                self.send_json({'error': 'Unauthorized', 'message': '请先登录'}, 401)
                return
            
            # 定期清理过期 session
            cleanup_sessions()
            
            start_time, end_time = clamp_range(get_param('start_time'), get_param('end_time'))

            if path == '/api/stats':
                data = get_stats(
                    model=get_param('model'),
                    username=get_param('username'),
                    token_name=get_param('token_name'),
                    channel=get_param('channel'),
                    start_time=start_time,
                    end_time=end_time,
                    group_by=get_param('group_by', 'day'),
                    current_user=session
                )
                self.send_json(data)
            
            elif path == '/api/logs':
                data = query_logs(
                    model=get_param('model'),
                    username=get_param('username'),
                    token_name=get_param('token_name'),
                    channel=get_param('channel'),
                    start_time=start_time,
                    end_time=end_time,
                    page=int(get_param('page', 1)),
                    per_page=int(get_param('per_page', 50)),
                    current_user=session
                )
                self.send_json(data)
            
            elif path == '/api/filters':
                data = get_filter_options(
                    current_user=session,
                    start_time=start_time,
                    end_time=end_time
                )
                self.send_json(data)
            
            elif path == '/api/me':
                self.send_json({
                    'user_id': session['user_id'],
                    'username': session['username'],
                    'role': session['role']
                })
            
            else:
                self.send_json({'error': 'Not found'}, 404)
            return
        
        # 主页面需要鉴权
        if path == '/' or path == '/index.html':
            session = self.get_session()
            if not session:
                self.redirect('/login')
                return
            html_path = os.path.join(os.path.dirname(__file__), 'index.html')
            with open(html_path, 'r', encoding='utf-8') as f:
                self.send_html(f.read())
            return
        
        # 其他路径重定向到登录
        self.redirect('/login')
    
    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        
        # 读取 POST body
        content_length = int(self.headers.get('Content-Length', 0))
        body = self.rfile.read(content_length).decode('utf-8')
        
        if path == '/api/login':
            try:
                data = json.loads(body) if body else {}
            except json.JSONDecodeError:
                data = {}
            
            username = data.get('username', '').strip()
            password = data.get('password', '')
            
            if not username or not password:
                self.send_json({'success': False, 'message': '请输入用户名和密码'}, 400)
                return
            
            user_info = verify_password(username, password)
            if user_info:
                token = create_session(user_info)
                body = json.dumps({
                    'success': True,
                    'message': '登录成功',
                    'user': {
                        'user_id': user_info['user_id'],
                        'username': user_info['username'],
                        'role': user_info['role']
                    }
                }, ensure_ascii=False).encode()
                self.send_response(200)
                self.set_cookie('dashboard_session', token, max_age=SESSION_EXPIRE)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_json({'success': False, 'message': '用户名或密码错误'}, 401)
            return
        
        self.send_json({'error': 'Not found'}, 404)


if __name__ == '__main__':
    print(f"🎀 New API Dashboard 启动中... 端口 {PORT}")
    server = http.server.ThreadingHTTPServer(('0.0.0.0', PORT), DashboardHandler)
    server.serve_forever()
