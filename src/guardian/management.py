"""Object-first Telegram management, available independently of model inference."""
import hashlib
import json
from pathlib import Path
import sqlite3

import aiohttp
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest
from telegram.ext import ApplicationHandlerStop, CallbackQueryHandler, CommandHandler

from src import config
from src.opencode.thread_store import conversation_url
from .panels import begin_navigation,bind_navigation,navigation_current

STATUS={'running':'处理中','waiting_input':'空闲','sleeping':'休眠','rotating':'切换会话中','offline':'暂不可连接',
        'archived':'已归档','exited':'已退出','unknown':'状态未知','waiting_confirmation':'等待确认',
        'accepted':'已排队','received':'已收到','replied':'已有关联回复','not_sent':'未发送','unconfirmed':'结果待确认'}


def key(value):
    return hashlib.sha256(value.encode()).hexdigest()[:12]


class ManagementUI:
    def __init__(self, projects, *, port=None, state_dir=None):
        self.projects=projects
        self.port=port or config.RUNTIME_BOT_PORT
        self.state_dir=Path(state_dir or config.PROCESS_STATE_DIR)
        self.last_sessions=[]

    def install(self, app):
        app.add_handler(CommandHandler(['manage','start'],self.start),group=-6)
        app.add_handler(CallbackQueryHandler(self.callback,pattern=r'^mg:'),group=-6)

    @staticmethod
    def menu(buttons):
        return InlineKeyboardMarkup([[InlineKeyboardButton(label[:60],**({'url':action} if action.startswith('https://')
            else {'callback_data':'mg:'+action}))] for label,action in buttons])

    async def panel(self,message,text,buttons,*,edit=True):
        if not navigation_current():return
        markup=self.menu(buttons)
        if edit and hasattr(message,'edit_text'):
            try:
                await message.edit_text(text[:3800],reply_markup=markup,parse_mode=None)
                return
            except BadRequest as exc:
                if 'message is not modified' not in str(exc).lower(): raise
                return
        sent=await message.reply_text(text[:3800],message_thread_id=self.projects.guardian_topic,reply_markup=markup,parse_mode=None)
        bind_navigation(sent)

    async def http(self,path):
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10),trust_env=False) as client:
            async with client.get(f'http://127.0.0.1:{self.port}'+path) as response:
                response.raise_for_status()
                return await response.json()

    async def home(self,message,user,*,edit=True):
        count=len(self.projects.memory_ui.projects.all())
        nodes=len(self.projects.nodes.registry.all())
        buttons=[('项目与会话','projects:0'),('＋ 新建项目','new'),('远程节点','nodes'),
                 ('项目记忆','memory'),('协作消息与回执','messages:0'),('运行状态','health')]
        if active:=self.projects.state.active(message.chat_id,self.projects.guardian_topic,user):
            self.projects.state.pause(active['id'],True)
            buttons.insert(0,('继续未完成的设置','resume'))
        await self.panel(message,f'Code Anywhere\n项目 {count} · 远程节点 {nodes}\n选择对象查看详情、维护或继续设置。',buttons,edit=edit)

    async def start(self,update,context):
        if not self.projects.permitted(update): return
        begin_navigation(update.effective_message)
        await self.home(update.effective_message,update.effective_user.id,edit=False)
        raise ApplicationHandlerStop

    async def sessions(self):
        try:
            self.last_sessions=(await self.http('/agent/sessions'))['sessions']
            return self.last_sessions,True
        except (aiohttp.ClientError,TimeoutError,OSError):
            return [{**s,'status':'暂不可检查'} for s in self.last_sessions],False

    def project_rows(self,sessions):
        result={str(Path(p['directory']).resolve()):{**p,'directory':str(Path(p['directory']).resolve()),'sessions':[]}
                for p in self.projects.memory_ui.projects.all()}
        for session in sessions:
            directory=str(Path(session['cwd']).resolve())
            row=result.setdefault(directory,{'name':session['project'],'directory':directory,'sessions':[]})
            row['sessions'].append(session)
        return sorted(result.values(),key=lambda p:(p['name'],p['directory']))

    async def project_list(self,message,page=0):
        sessions,online=await self.sessions();rows=self.project_rows(sessions)
        buttons=[(p['name']+f" · {len(p['sessions'])}会话",'project:'+key(p['directory'])) for p in rows[page*8:page*8+8]]
        if page:buttons.append(('上一页',f'projects:{page-1}'))
        if len(rows)>(page+1)*8:buttons.append(('下一页',f'projects:{page+1}'))
        buttons.append(('管理首页','home'))
        await self.panel(message,'项目与会话\n选择项目，再查看具体主题与所在位置。'+('' if online else '\nRuntime 暂不可连接，显示可读取的项目与最近会话。'),buttons)

    async def project_detail(self,message,project_key):
        sessions,_=await self.sessions()
        project=next((p for p in self.project_rows(sessions) if key(p['directory'])==project_key),None)
        if not project:raise ValueError('项目列表已过期，请返回刷新。')
        location=project['directory']
        if project.get('brain',{}).get('node_config'):location=str(Path(project['brain']['path']).parent.parent)+' · 远程节点'
        buttons=[((s.get('title') or s['backend']+' · '+s.get('summary','')[:24])+' · '+STATUS.get(s['status'],s['status']),
            'session:'+key(s['session_id'])) for s in project['sessions']]
        if project.get('brain'):buttons.append(('查看项目记忆','projectmemory:'+project['key']))
        buttons += [('返回项目列表','projects:0'),('管理首页','home')]
        await self.panel(message,f"{project['name']}\n位置：{location}\n会话 {len(project['sessions'])} 个，按具体主题进入详情。",buttons)

    def binding(self,session):
        native=session.get('backend')=='opencode'
        if native:
            setup=self.projects.config();state=Path(setup['bridge_state'])
            if state.is_file():
                with sqlite3.connect(state.resolve().as_uri()+'?mode=ro',uri=True) as db:
                    row=db.execute('SELECT chat_id,topic_id FROM threads WHERE session_id=?',
                        (session.get('canonical_session_id',session.get('native_session_id')),)).fetchone()
                    if row:return row
        else:
            path=config.PROJECT_ROOT/'.bindings.json'
            if path.is_file():
                matches=[int(t) for t,p in json.loads(path.read_text()).items() if p==session['cwd']]
                if len(matches)==1:return config.CHAT_ID,matches[0]
        return None

    async def session_detail(self,message,session_key):
        sessions,_=await self.sessions()
        session=next((s for s in sessions if key(s['session_id'])==session_key),None)
        if not session:raise ValueError('此会话已退出或身份已变化，请刷新；未选择同项目的其他会话。')
        text=(session.get('title') or session['project'])+'\n项目：'+session['project']+'\n状态：'+STATUS.get(session['status'],session['status'])
        buttons=[]
        if bound:=self.binding(session):
            chat,topic=bound
            text+=f'\nTelegram 话题：{topic}；在对应话题继续聊天，/stop 可停止该会话。'
            if chat<0:buttons.append(('打开 Telegram 话题',f"https://t.me/c/{str(chat).removeprefix('-100')}/{topic}"))
        if session.get('backend')=='opencode':
            buttons.append(('打开原生会话',conversation_url(self.projects.config()['public_url'],session['native_session_id'])))
        text+='\n会话编号：'+session['session_id']
        buttons += [('返回项目详情','project:'+key(str(Path(session['cwd']).resolve()))),('管理首页','home')]
        await self.panel(message,text,buttons)

    def messages(self,page=0):
        path=self.state_dir/'collaboration.sqlite3'
        if not path.is_file():return []
        with sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True) as db:
            return [json.loads(row[0]) for row in db.execute('SELECT result FROM collaboration ORDER BY rowid DESC LIMIT 9 OFFSET ?',(page*8,))]

    async def message_list(self,message,page=0):
        rows=self.messages(page)
        buttons=[((r.get('sender','会话')+' → '+r.get('target_label',r['session_id']))[:45]+' · '+STATUS.get(r['status'],r['status']),
                   'receipt:'+key(r['request_id'])) for r in rows[:8]]
        if page:buttons.append(('上一页',f'messages:{page-1}'))
        if len(rows)>8:buttons.append(('下一页',f'messages:{page+1}'))
        buttons.append(('管理首页','home'))
        await self.panel(message,'协作消息与回执\n已收到表示确认进入目标原生日志，不表示任务完成。\n关联答复与回信投递状态分别展示。'+('' if rows else '\n暂无协作记录。'),buttons)

    async def receipt(self,message,receipt_key):
        path=self.state_dir/'collaboration.sqlite3';record=None
        if path.is_file():
            with sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True) as db:
                for (raw,) in db.execute('SELECT result FROM collaboration ORDER BY rowid DESC'):
                    row=json.loads(raw)
                    if key(row['request_id'])==receipt_key:record=row;break
        if not record:raise ValueError('回执已不存在，请返回消息列表。')
        from urllib.parse import quote
        try:
            feedback=await self.http('/agent/sessions/'+quote(record['session_id'],safe='')+'/feedback?request_id='+quote(record['request_id'],safe=''))
            record=feedback.get('delivery') or record;fresh=True
        except (aiohttp.ClientError,TimeoutError,OSError):fresh=False
        text=(f"协作请求 {record['request_id']}\n状态：{STATUS.get(record['status'],record['status'])}"
              f"\n发送方：{record.get('sender','')}\n目标：{record.get('target_label',record['session_id'])}"
              f"\n\n请求：{record.get('request_text','旧记录未保存正文')[:1000]}")
        if record.get('reply_text'):text+='\n\n关联答复：'+record['reply_text'][:1200]+'\n回信投递：'+STATUS.get(record.get('reply_delivery_status'),record.get('reply_delivery_status','未知'))
        text+='\n已收到或存在答复都不等于原业务任务已完成。'
        if not fresh:text+='\nRuntime 暂不可连接；这是已保存的回执。'
        await self.panel(message,text,[('刷新回执','receipt:'+receipt_key),('返回消息列表','messages:0'),('管理首页','home')])

    async def callback(self,update,context):
        if not self.projects.permitted(update):return
        q=update.callback_query
        begin_navigation(q.message)
        try:await q.answer()
        except BadRequest:pass
        parts=q.data.split(':');action=parts[1];value=parts[2] if len(parts)>2 else None
        try:
            if action=='home':await self.home(q.message,update.effective_user.id)
            elif action=='nodes':await self.projects.node_wizard.list_nodes(q.message,update.effective_user.id,edit=True)
            elif action=='memory':await self.projects.memory_ui.list_projects(q.message,edit=True)
            elif action=='projectmemory':await self.projects.memory_ui.home(q.message,self.projects.memory_ui.projects.find(value))
            elif action=='new':await self.projects.start(update,context)
            elif action=='resume':
                job=self.projects.state.active(q.message.chat_id,self.projects.guardian_topic,update.effective_user.id)
                if not job:await self.home(q.message,update.effective_user.id)
                else:
                    self.projects.state.pause(job['id'],False)
                    if type(getattr(q.message,'message_id',None)) is int:self.projects.state.update_data(job['id'],panel_id=q.message.message_id)
                    job=self.projects.state.get(job['id'])
                    if job['data'].get('kind')=='node':await self.projects.node_wizard.present(q.message,job)
                    elif job['data'].get('kind')=='memory':await self.projects.memory_ui.present(q.message,job)
                    else:await self.projects.present(q.message,job)
            elif action=='projects':await self.project_list(q.message,max(0,int(value)))
            elif action=='project':await self.project_detail(q.message,value)
            elif action=='session':await self.session_detail(q.message,value)
            elif action=='messages':await self.message_list(q.message,max(0,int(value)))
            elif action=='receipt':await self.receipt(q.message,value)
            elif action=='health':
                lines=['运行状态']
                for name,port in [('Guardian',config.GUARDIAN_PORT),('Runtime',self.port)]:
                    try:
                        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=2),trust_env=False) as client:
                            async with client.get(f'http://127.0.0.1:{port}/health') as response:ok=response.status==200
                    except (aiohttp.ClientError,TimeoutError):ok=False
                    lines.append(name+' · '+('可连接' if ok else '暂不可连接'))
                lines.append('组件不可连接时，仍可在 Guardian 描述故障并继续诊断。')
                await self.panel(q.message,'\n'.join(lines),[('刷新状态','health'),('管理首页','home')])
        except (ValueError,KeyError,OSError,sqlite3.Error) as exc:
            await self.panel(q.message,str(exc),[('管理首页','home')],edit=False)
        raise ApplicationHandlerStop
