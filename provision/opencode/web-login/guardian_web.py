"""Authenticated, single-owner Web entry for the existing Telegram Guardian workflow."""
import asyncio
import base64
from html import escape
import json
import os
import re
import secrets
import tempfile
from pathlib import Path
import sqlite3
from contextlib import closing

from aiohttp import web

PREFIX = "/auth/workmate"
URL = PREFIX + "/guardian"


def note_path(thread):
    if not re.fullmatch(r'thr_[a-f0-9]{32}', thread):
        raise ValueError("Invalid thread")
    return Path.home()/'.config/code-anywhere/project-notes'/(thread + '.txt')


def read_note(thread):
    try:
        return note_path(thread).read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return ""


def save_note(thread, text):
    path = note_path(thread)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode='w', encoding='utf-8', delete=False) as tmp:
        tmp.write(text.strip() + '\n')
    os.replace(tmp.name, path)


def project_card(tid, name):
    about = escape(read_note(tid))
    label = escape(name)
    return f"""<article class="card"><a href="{PREFIX}/current/{escape(tid)}">
        <div class="row"><b>{label}</b><i>↗</i></div>
        <div class="summary">{about or '尚未填写项目说明'}</div></a>
        <details><summary>编辑说明</summary>
        <form method="post" action="{URL}">
        <input type="hidden" name="thread" value="{escape(tid)}">
        <textarea name="about" maxlength="240" required aria-label="{label} 项目说明">{about}</textarea>
        <button name="confirm" value="describe">保存说明</button></form></details></article>"""


def projects():
    with closing(sqlite3.connect(Path(os.environ['THREAD_DB']).as_uri() + '?mode=ro', uri=True)) as db:
        rows = db.execute("""SELECT id,directory,active_sid FROM logical_threads
                             WHERE id NOT IN (SELECT thread_id FROM thread_retired)""").fetchall()
    config = json.loads((Path.home()/'.config/code-anywhere/projects.json').read_text())
    names = config.get('project_names', {})
    return [(tid, names.get(path, Path(path).name), sid) for tid, path, sid in rows]


def history(origin, query):
    server = base64.urlsafe_b64encode(origin.encode()).decode().rstrip('=')
    with closing(sqlite3.connect(Path(os.environ['SESSION_DB']).as_uri() + '?mode=ro', uri=True)) as db:
        rows = db.execute("""SELECT s.id, coalesce(p.name,''), s.title,
            date(coalesce(s.time_idle,s.time_created)/1000,'unixepoch','+8 hours')
            FROM session_v2 s JOIN project p ON p.id=s.project_id
            WHERE s.time_archived IS NOT NULL AND s.parent_id IS NULL
            AND (json_extract(s.metadata,'$.workmate_thread') IS NOT NULL
                 OR json_extract(s.metadata,'$.workmate_retired') IS NOT NULL
                 OR json_extract(s.metadata,'$.code_anywhere_thread') IS NOT NULL)
            AND (?='' OR instr(lower(p.name||' '||s.title),lower(?))>0
                 OR EXISTS(SELECT 1 FROM session_message m WHERE m.session_id=s.id
                    AND m.type='user' AND instr(lower(json_extract(m.data,'$.text')),lower(?))>0)
                 OR EXISTS(SELECT 1 FROM session_message a, json_each(a.data,'$.content') part
                    WHERE a.session_id=s.id AND a.type='assistant' AND part.type='object'
                    AND json_extract(part.value,'$.type')='text'
                    AND instr(lower(json_extract(part.value,'$.text')),lower(?))>0)
                 OR EXISTS(SELECT 1 FROM session_part r WHERE r.session_id=s.id
                    AND r.type='text' AND instr(lower(json_extract(r.data,'$.text')),lower(?))>0))
            ORDER BY coalesce(s.time_idle,s.time_created) DESC""", (query,)*5).fetchall()
    return ''.join(f'<a class="old" href="/server/{server}/session/{escape(sid)}">'
                   f'<small>{escape(date)} · {escape(name)}</small>{escape(title or name)}</a>'
                   for sid, name, title, date in rows)


async def create(name):
    from src import config
    from src.guardian.project_wizard import ProjectWizard, valid_name
    from src.ipc import GatewayRequest
    from telegram import Bot

    if not valid_name(name):
        raise ValueError("名称须以字母、汉字或数字开头，最多 80 个字符。")
    owner = config.CHAT_ID
    if not owner or owner <= 0 or config.ALLOWED_USERS != {owner} or not config.GUARDIAN_THREAD_ID:
        raise ValueError("请在 Telegram Guardian 中新建项目。")
    wizard = ProjectWizard(Path.home()/'.config/code-anywhere/projects.json',
                           config.PROCESS_STATE_DIR/'project-wizards.sqlite3',
                           allowed_users={owner}, guardian_topic=config.GUARDIAN_THREAD_ID)
    root = Path(wizard.config()['workspace_root'])
    if any(p.name.casefold() == name.casefold() for p in root.iterdir()):
        raise ValueError("项目目录已存在，请打开已有项目。")
    if wizard.state.active(owner, config.GUARDIAN_THREAD_ID, owner):
        raise ValueError("已有流程待处理，请在 Guardian 中用 /new 继续，或用 /cancel 取消。")
    async with Bot('0:CODE_ANYWHERE_GUARDIAN', request=GatewayRequest(config.GATEWAY_BOT_API_SOCKET),
                   get_updates_request=GatewayRequest(config.GATEWAY_BOT_API_SOCKET)) as bot:
        job = wizard.state.create(owner, config.GUARDIAN_THREAD_ID, owner, state='creating', data={'name': name})
        done = await wizard.create(bot, job)
        return done['data']['logical_thread_id']


def install(app, origin, authorized, redirect, headers):
    page = Path(__file__).with_name('guardian.html').read_text()
    jobs = {}

    async def start(name, about):
        try:
            tid = await create(name)
            if about:
                save_note(tid, about)
            return tid, ''
        except ValueError as e:
            allowed = ('名称须', '请在', '项目目录', '已有流程')
            return None, str(e) if str(e).startswith(allowed) else '请检查项目名称和目录。'
        except Exception:
            return None, '尚未完成。请在 Telegram Guardian 使用 /new 查看进度，避免重复创建。'

    def progress(token, name):
        link = f"{URL}?creating={token}"
        body = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
        <meta name="viewport" content="width=device-width,initial-scale=1">
        <title>Guardian · 正在创建项目</title>
        <main style="margin:14vh auto;padding:18px;max-width:450px;font:16px/1.65 system-ui;overflow-wrap:anywhere">
        <h2>正在创建 {escape(name)}</h2><progress></progress>
        <p>正在准备主会话、验证模型并绑定 Telegram 话题。完成后会自动进入对话，离开页面也会继续创建。</p>
        <a href="{link}">查看进度</a> · <a href="{URL}">返回 Guardian</a></main></html>"""
        return web.Response(text=body, status=202, content_type="text/html",
                            headers={**headers, "Refresh": "1; url=" + link})

    async def drain(_):
        await asyncio.gather(*(task for _, task in jobs.values()), return_exceptions=True)

    app.on_cleanup.append(drain)

    async def handler(req):
        if not authorized(req):
            return redirect(PREFIX + '/login?next=' + URL)
        error = ''
        if req.method == 'POST':
            if req.headers.get('Origin') != origin or req.content_type != 'application/x-www-form-urlencoded':
                return web.Response(status=403, headers=headers)
            data = await req.post()
            about = data.get('about', '').strip()
            if len(about) > 240:
                return web.Response(status=400, text='项目说明最多 240 字。', headers=headers)
            if data.get('confirm') == 'describe':
                thread = data.get('thread', '')
                if not about or not any(thread == t for t, _, _ in projects()):
                    return web.Response(status=400, text='请确认项目和说明。', headers=headers)
                save_note(thread, about)
                return redirect(URL)
            if data.get('confirm') != 'create':
                return web.Response(status=400, headers=headers)
            name = data.get('name', '').strip()
            for key, (pending, task) in jobs.items():
                if not task.done():
                    if name == pending:
                        return progress(key, pending)
                    return web.Response(status=409, text='另一个项目正在创建，请稍后再试。', headers=headers)
            # The wizard owns durable state. This short-lived handle only tracks a Web submission.
            token = secrets.token_hex(16)
            task = asyncio.create_task(start(name, about))
            jobs[token] = (name, task)
            loop = asyncio.get_running_loop()
            task.add_done_callback(lambda _: loop.call_later(600, jobs.pop, token, None))
            return progress(token, name)
        if 'creating' in req.query:
            token = req.query['creating']
            if token not in jobs:
                return redirect(URL)
            name, task = jobs[token]
            if req.method == 'GET':
                await asyncio.wait([task], timeout=10)
            if not task.done():
                return progress(token, name)
            tid, error = task.result()
            if tid:
                from login import landing
                return redirect(landing(origin, tid))
        entries = projects()
        primary = os.environ['LANDING_THREAD']
        entries.sort(key=lambda row: (row[0] != primary, row[1].casefold()))
        cards = ''.join(project_card(tid, name) for tid, name, _ in entries)
        q = req.query.get('q','').strip()[:100]
        old = await asyncio.to_thread(history, origin, q) if 'q' in req.query else ''
        if 'q' in req.query and not old:
            old = '<p>没有匹配的归档会话。</p>'
        body = (page.replace('@@cards@@',cards).replace('@@error@@',escape(error))
                .replace('@@old@@',old).replace('@@query@@',escape(q,quote=True)))
        return web.Response(text=body, content_type='text/html', headers=headers, status=409 if error else 200)

    app.router.add_get(URL, handler)
    app.router.add_post(URL, handler)
