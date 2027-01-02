"""Telegram project memory list, provenance and resumable correction workflows."""
import asyncio
import hashlib
from io import BytesIO
import json
from pathlib import Path
import sqlite3

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest
from telegram.ext import ApplicationHandlerStop, CallbackQueryHandler, CommandHandler, MessageHandler, filters

from src.memory_access import MemoryAccess
from src.project_memory import STATES, checked_text
from .panels import begin_navigation, bind_navigation, is_quick_action, navigation_current, present_panel

LABELS = {'constraint':'用户约束', 'decision':'决策', 'lesson':'经验', 'fact':'事实',
          'candidate':'候选', 'active':'已启用', 'retired':'已停用'}


class MemoryProjects:
    def __init__(self, config_path, *, directories=(), bindings=()):
        self.config_path = Path(config_path)
        self.directories, self.bindings = directories, bindings

    def all(self):
        found = {}
        remote = set()
        def add(directory, brain):
            key = hashlib.sha256(json.dumps(brain, sort_keys=True).encode()).hexdigest()[:12]
            found[key] = {'key': key, 'name': Path(directory).name, 'directory': directory, 'brain': brain}
        for directory in self.directories:
            if (Path(directory)/'recon/PROGRESS.md').is_file():
                add(str(directory), {'path':str(Path(directory)/'recon/PROGRESS.md')})
        for filename in self.bindings:
            if Path(filename).is_file():
                for directory in json.loads(Path(filename).read_text()).values():
                    if (Path(directory)/'recon/PROGRESS.md').is_file():
                        add(directory, {'path':str(Path(directory)/'recon/PROGRESS.md')})
        if self.config_path.is_file():
            config = json.loads(self.config_path.read_text())
            thread_config = config.get('threads_config')
            if thread_config and Path(thread_config).is_file():
                state = Path(json.loads(Path(thread_config).read_text())['state'])
                if state.is_file():
                    with sqlite3.connect(state.resolve().as_uri()+'?mode=ro', uri=True) as db:
                        for directory, raw, active in db.execute('''SELECT directory,brain,
                            id NOT IN (SELECT thread_id FROM thread_retired) FROM logical_threads'''):
                            brain=json.loads(raw)
                            if brain.get('node_config'): remote.add(directory)
                            if active: add(directory, brain)
            for entry in found.values():
                entry['name'] = config.get('project_names', {}).get(entry['directory'], entry['name'])
        # Remote projects are represented only by their authoritative Node brain.
        remote.update(p['directory'] for p in found.values() if p['brain'].get('node_config'))
        return sorted((p for p in found.values() if p['brain'].get('node_config') or p['directory'] not in remote),
                      key=lambda p:(p['name'], p['key']))

    def find(self, key):
        project = next((p for p in self.all() if p['key'] == key), None)
        if project is None:
            raise ValueError('项目已移除或列表已过期，请重新打开 /memory。')
        return project


class MemoryUI:
    def __init__(self, state, projects, *, allowed_users, guardian_topic, access_factory=MemoryAccess):
        self.state, self.projects = state, projects
        self.allowed_users, self.guardian_topic = allowed_users, guardian_topic
        self.access_factory, self.locks = access_factory, {}

    def install(self, app):
        app.add_handler(CommandHandler('memory', self.start), group=-5)
        app.add_handler(CommandHandler('cancel', self.cancel), group=-5)
        app.add_handler(CallbackQueryHandler(self.callback, pattern=r'^mm:'), group=-5)
        app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, self.text), group=-5)

    def permitted(self, update):
        u, m = update.effective_user, update.effective_message
        return bool(u and m and m.message_thread_id == self.guardian_topic and
                    (0 in self.allowed_users or u.id in self.allowed_users))

    @staticmethod
    def menu(*buttons):
        if not any(action=='mg:home' for _,action in buttons):buttons=(*buttons,('管理首页','mg:home'))
        return InlineKeyboardMarkup([[InlineKeyboardButton(label, callback_data=action if action.startswith('mg:') else 'mm:'+action)] for label, action in buttons])

    async def panel(self, message, text, buttons, *, edit=False):
        if not navigation_current():return
        markup = self.menu(*buttons)
        if edit and hasattr(message, 'edit_text'):
            try:
                await message.edit_text(text[:3800], reply_markup=markup, parse_mode=None)
                return
            except BadRequest as exc:
                if 'message is not modified' not in str(exc).lower():
                    raise
                return
        sent=await message.reply_text(text[:3800], message_thread_id=self.guardian_topic, reply_markup=markup, parse_mode=None)
        bind_navigation(sent)

    async def start(self, update, context):
        if not self.permitted(update): return
        m=update.effective_message
        begin_navigation(m)
        job=self.state.active(m.chat_id,m.message_thread_id,update.effective_user.id)
        if job and job['data'].get('kind')=='memory':
            self.state.pause(job['id'],False)
            self.state.update_data(job['id'],panel_id=None)
            job=self.state.get(job['id'])
            await self.present(m,job)
        else: await self.list_projects(m)
        raise ApplicationHandlerStop

    async def list_projects(self, message, page=0, *, edit=False):
        projects=self.projects.all()
        buttons=[(p['name'] + (' · 远程设备' if p['brain'].get('node_config') else ''), p['key']+':home')
                 for p in projects[page*8:page*8+8]]
        if page: buttons.append(('上一页', f'list:{page-1}'))
        if len(projects)>(page+1)*8: buttons.append(('下一页', f'list:{page+1}'))
        buttons.append(('管理首页','mg:home'))
        await self.panel(message, '项目记忆\n选择项目查看可复用经验及来源，或纠正、停用和导出。', buttons, edit=edit)

    async def home(self, message, project, *, edit=True):
        entries=(await self.access_factory(project['brain']).call('document'))['entries'].values()
        counts={s:sum(e['state']==s for e in entries) for s in STATES}
        key=project['key']
        text=(f"{project['name']} · 项目记忆\n位置：{project['directory']}\n"
              + ' · '.join(f'{LABELS[s]} {counts[s]}' for s in ('active','candidate','retired'))
              + '\n候选不自动成为规则；纠正保留旧版本，用户新指示优先。')
        buttons=[('查看'+LABELS[s], key+':list:'+s+':0') for s in ('active','candidate','retired')]
        buttons += [('按场景检索', key+':search'), ('新增经验', key+':add'), ('导出全部记忆', key+':export'), ('返回项目列表', 'list:0')]
        await self.panel(message,text,buttons,edit=edit)

    async def listing(self, message, project, state='active', page=0, query='', *, edit=True, query_id=None):
        rows=await self.access_factory(project['brain']).call('search',query=query,states=[state],limit=50)
        key=project['key']
        buttons=[(e['title'],key+':show:'+e['id']) for e in rows[page*8:page*8+8]]
        route=f'{key}:results:{query_id}' if query_id else f'{key}:list:{state}'
        if page: buttons.append(('上一页',f'{route}:{page-1}'))
        if len(rows)>(page+1)*8: buttons.append(('下一页',f'{route}:{page+1}'))
        buttons.append(('返回项目记忆',key+':home'))
        await self.panel(message, project['name']+' · '+LABELS[state]+(' · '+query if query else '')+
            ('\n选择一条查看内容和来源。' if rows else '\n没有匹配的记忆。'),buttons,edit=edit)

    async def detail(self, message, project, memory_id):
        e=await self.access_factory(project['brain']).call('get',memory_id=memory_id)
        key=project['key']; base=key+':'; revision=e['id']+':'+str(e['version'])
        text=(f"{e['title']}\n{LABELS[e['kind']]} · {LABELS[e['state']]} · v{e['version']}\n"
              f"\n适用场景：{e['trigger'][:500]}\n\n做法：{e['action'][:1300]}\n\n验证：{e['verification'][:500]}\n"
              + '\n来源：\n'+'\n'.join(e['evidence'])[:700]
              + f"\n修订记录：{len(e['history'])} 次 · 更新：{e['updated']}\n完整内容和历史可导出。")
        buttons=[('修正内容',base+'edit:'+revision)]
        buttons.append(('启用' if e['state']!='active' else '停用',base+('active:' if e['state']!='active' else 'retired:')+revision))
        buttons += [('返回项目记忆',key+':home')]
        await self.panel(message,text,buttons,edit=True)

    async def begin(self, update, project, state, **data):
        m=update.effective_message
        if self.state.active(m.chat_id,m.message_thread_id,update.effective_user.id):
            await self.panel(m,'已有流程尚未完成，请先继续或用 /cancel 退出。',[])
            return
        job=self.state.create(m.chat_id,m.message_thread_id,update.effective_user.id,state=state,
                              data={'kind':'memory','project':project['key'],**data})
        await self.present(m,job)

    async def present(self, message, job):
        state,data=job['state'],job['data']; prefix=job['id']+':'
        prompts={'memory_title':'新增经验 · 1/6\n请输入简短标题。',
                 'memory_trigger':'新增经验 · 2/6\n什么任务或情况适用？',
                 'memory_action':'新增经验 · 3/6\n下次应当如何判断或行动？',
                 'memory_verification':'新增经验 · 4/6\n如何独立验证做法有效？',
                 'memory_evidence':'新增经验 · 5/6\n来源是什么？可填用户决定日期、文档、提交或验收记录，每行一条。',
                 'memory_query':'请输入要检索的具体场景或问题。',
                 'memory_edit':'请输入修正后的做法；适用场景和证据保留。',
                 'memory_reason':'请输入修改或启用/停用的原因（可注明用户纠正或验收证据）。'}
        if state=='memory_field':
            text='选择要修正的内容。'
            buttons=[(label,prefix+'field:'+field) for label,field in
                     [('标题','title'),('适用场景','trigger'),('做法','action'),('验证方法','verification'),('来源','evidence')]]
            buttons.append(('取消',prefix+'cancel'))
        elif state=='memory_confirm':
            if data.get('record'):
                r=data['record']
                text=f"新增经验 · 6/6 确认\n{r['title']}\n场景：{r['trigger']}\n做法：{r['action']}\n验证：{r['verification']}\n来源："+'；'.join(r['evidence'])+'\n将保存为候选，暂不参与自动召回。'
            else:
                text='确认修改记忆\n'+json.dumps(data['changes'],ensure_ascii=False)+'\n原因：'+data['reason']
            buttons=[('保存',prefix+'save'),('取消',prefix+'cancel')]
        else:
            text=prompts.get(state,'请用 /memory 继续。');buttons=[('取消',prefix+'cancel')]
            if state=='memory_edit': text='请输入修正后的内容；其余字段保留。'
        await present_panel(message,job,self.state,self.guardian_topic,text[:3700],self.menu(*buttons))

    async def text(self, update, context):
        if not self.permitted(update): return
        m=update.effective_message
        if is_quick_action(m.text): return
        job=self.state.active(m.chat_id,m.message_thread_id,update.effective_user.id)
        if not job or job.get('input_paused') or job['data'].get('kind')!='memory': return
        begin_navigation(m,job['data'].get('panel_id'))
        try:
            async with self.locks.setdefault(job['id'],asyncio.Lock()):
                job=self.state.get(job['id']);data=job['data'];state=job['state'];value=m.text.strip()
                limits={'memory_title':100,'memory_trigger':1000,'memory_action':3000,'memory_verification':1500,'memory_query':1000,'memory_reason':1500}
                checked_text(value,'内容',limits.get(state,3000))
                project=self.projects.find(data['project'])
                if state=='memory_query':
                    job=self.state.save(job,'done',query=value)
                    await self.listing(m,project,query=value,query_id=job['id'],edit=False)
                elif state in {'memory_edit','memory_reason'}:
                    if state=='memory_edit':
                        field=data['edit_field']
                        changed=value.splitlines() if field=='evidence' else checked_text(value,field,{'title':100,'trigger':1000,'action':3000,'verification':1500}[field])
                        if field=='evidence' and (len(changed)>10 or any(len(v)>1000 or not v.strip() for v in changed)):
                            raise ValueError('来源最多 10 条，每条 1 到 1000 字。')
                        job=self.state.save(job,'memory_reason',changes={field:changed})
                    else: job=self.state.save(job,'memory_confirm',reason=value)
                    await self.present(m,job)
                elif state in {'memory_title','memory_trigger','memory_action','memory_verification','memory_evidence'}:
                    field=state.removeprefix('memory_');record={**data.get('record',{}),field:value}
                    if field=='evidence':
                        record['evidence']=value.splitlines();record['kind']='lesson'
                        if len(record['evidence'])>10 or any(len(v)>1000 or not v.strip() for v in record['evidence']):
                            raise ValueError('来源最多 10 条，每条 1 到 1000 字。')
                    order=['title','trigger','action','verification','evidence']
                    nxt=order.index(field)+1
                    job=self.state.save(job,'memory_'+order[nxt] if nxt<len(order) else 'memory_confirm',record=record)
                    await self.present(m,job)
                else:
                    await self.present(m,job)
        except (ValueError,RuntimeError,OSError) as exc:
            await self.panel(m,str(exc),[('返回项目列表','list:0')])
        raise ApplicationHandlerStop

    async def cancel(self, update, context):
        if not self.permitted(update): return
        m=update.effective_message;job=self.state.active(m.chat_id,m.message_thread_id,update.effective_user.id)
        if job and job['data'].get('kind')=='memory':
            self.state.save(job,'cancelled')
            await self.home(m,self.projects.find(job['data']['project']),edit=False)
            raise ApplicationHandlerStop

    async def callback(self, update, context):
        if not self.permitted(update): return
        q=update.callback_query
        begin_navigation(q.message)
        try:
            await q.answer()
        except BadRequest as exc:
            if 'query is too old' not in str(exc).lower() and 'query id is invalid' not in str(exc).lower():
                raise
        parts=q.data.split(':')[1:];key,action=parts[:2]
        try:
            if key=='list': await self.list_projects(q.message,max(0,int(action)),edit=True)
            elif len(key)==32:
                async with self.locks.setdefault(key,asyncio.Lock()):
                    job=self.state.get(key)
                    if not job or job['user_id']!=update.effective_user.id or job['chat_id']!=q.message.chat_id:
                        raise ValueError('这不是你的记忆设置流程。')
                    project=self.projects.find(job['data']['project'])
                    if job['state'] in {'done','cancelled'}: await self.home(q.message,project)
                    elif action=='field' and job['state']=='memory_field' and parts[2] in {'title','trigger','action','verification','evidence'}:
                        await self.present(q.message,self.state.save(job,'memory_edit',edit_field=parts[2]))
                    elif action=='cancel':
                        self.state.save(job,'cancelled');await self.home(q.message,project)
                    elif action=='save' and job['state']=='memory_confirm':
                        d=job['data'];access=self.access_factory(project['brain'])
                        if d.get('record'): entry=await access.call('add',**d['record'])
                        else: entry=await access.call('revise',memory_id=d['memory_id'],version=d['version'],reason=d['reason'],**d['changes'])
                        self.state.save(job,'done')
                        await self.detail(q.message,project,entry['id'])
                    else: await self.present(q.message,job)
            else:
                project=self.projects.find(key);access=self.access_factory(project['brain'])
                if action=='home': await self.home(q.message,project)
                elif action=='list': await self.listing(q.message,project,parts[2],max(0,int(parts[3])))
                elif action=='results':
                    job=self.state.get(parts[2])
                    if not job or job['user_id']!=update.effective_user.id or job['data'].get('project')!=key:
                        raise ValueError('检索结果已过期，请重新检索。')
                    await self.listing(q.message,project,query=job['data']['query'],query_id=job['id'],page=max(0,int(parts[3])))
                elif action=='show': await self.detail(q.message,project,parts[2])
                elif action in {'add','search'}: await self.begin(update,project,'memory_title' if action=='add' else 'memory_query')
                elif action in {'edit','active','retired'}:
                    await self.begin(update,project,'memory_field' if action=='edit' else 'memory_reason',
                        memory_id=parts[2],version=int(parts[3]),**({'changes':{'state':action}} if action!='edit' else {}))
                elif action=='export':
                    doc=await access.call('document')
                    data=BytesIO(json.dumps(doc,ensure_ascii=False,indent=2).encode());data.name='project-memory.json'
                    await context.bot.send_document(chat_id=q.message.chat_id,message_thread_id=self.guardian_topic,
                        document=data,filename=data.name,caption=project['name']+' · 项目记忆及完整修订记录')
        except (ValueError,RuntimeError,OSError,sqlite3.Error) as exc:
            await self.panel(q.message,str(exc),[('返回项目列表','list:0')])
        raise ApplicationHandlerStop
