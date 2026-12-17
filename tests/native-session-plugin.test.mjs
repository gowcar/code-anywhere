import test from 'node:test'
import assert from 'node:assert/strict'
import { createHmac } from 'node:crypto'
import { createServer } from 'node:http'
import { mkdtemp, writeFile, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import plugin from '../plugins/code-anywhere-v2/index.mjs'

test('engine adapter signs real execution identity and refreshes memory from current task', async () => {
  const directory = await mkdtemp(join(tmpdir(), 'ca-native-plugin-'))
  const key = 'test-adapter-key-'.repeat(4)
  const keyFile = join(directory, 'key')
  await writeFile(keyFile, key, { mode: 0o600 })
  const calls = []
  let summary = 'ACTIVE_MEMORY_V1'
  let unavailable = false
  const server = createServer(async (request, response) => {
    const chunks = []
    for await (const part of request) chunks.push(part)
    const raw = Buffer.concat(chunks).toString()
    const signature = createHmac('sha256', key).update(request.headers['x-ca-time'] + '\n' + request.headers['x-ca-nonce'] + '\n' + raw).digest('hex')
    assert.equal(request.headers['x-ca-signature'], signature)
    const body = JSON.parse(raw)
    calls.push(body)
    response.setHeader('Content-Type', 'application/json')
    response.statusCode = unavailable ? 503 : 200
    response.end(JSON.stringify(unavailable ? { error: 'offline' } : body.operation === 'memory_context' ? { summary }
      : body.operation === 'browser' ? { content: [{ type: 'text', text: 'page ready' }, { type: 'image', mimeType: 'image/png', data: 'aW1hZ2U=' }] }
        : { status: 'accepted' }))
  })
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
  const tools = new Map()
  const desktopNavigate = { name: 'browser_navigate', options: { codemode: true } }
  tools.set(desktopNavigate.name, desktopNavigate)
  const hooks = new Map()
  let disposed = 0
  const context = {
    options: { endpoint: `http://127.0.0.1:${server.address().port}`, key_file: keyFile },
    tool: { async transform(fn) { fn({ add(tool) { tools.set(tool.name, tool) } }); return { dispose() { disposed++ } } } },
    session: { async hook(name, fn) { hooks.set(name, fn); return { dispose() { disposed++ } } } },
  }
  try {
    const close = await plugin.setup(context)
    assert.equal(tools.size, 53)
    assert.equal(tools.get('browser_navigate'), desktopNavigate)
    assert.equal(tools.has('ca_browser_close'), false)
    const execution = { sessionID: 'ses_actual', messageID: 'msg_actual', id: 'call_actual' }
    await tools.get('ca_sessions_send').execute({ session_id: 'opencode:target', text: '请只读检查。',
      request_id: 'request-1', source_session_id: 'ses_forged', urgent: true }, execution)
    assert.deepEqual(calls[0].context, { session_id: 'ses_actual', message_id: 'msg_actual', call_id: 'call_actual', tool: 'ca_sessions_send' })
    assert.equal(calls[0].operation, 'send')
    assert.equal(calls[0].arguments.source_session_id, undefined)
    assert.equal(calls[0].arguments.urgent, undefined)
    const browserResult = await tools.get('ca_browser_navigate').execute({ url: 'http://localhost/fixture', session_id: 'forged' }, execution)
    assert.equal(calls.at(-1).operation, 'browser')
    assert.equal(calls.at(-1).context.session_id, 'ses_actual')
    assert.equal(calls.at(-1).context.tool, 'ca_browser_navigate')
    assert.deepEqual(browserResult.content[1], { type: 'file', uri: 'data:image/png;base64,aW1hZ2U=', mime: 'image/png' })
    await tools.get('ca_browser_request_help').execute({ reason: '请登录' }, execution)
    assert.equal(calls.at(-1).context.tool, 'ca_browser_request_help')
    assert.deepEqual(calls.at(-1).arguments, { reason: '请登录' })
    await tools.get('ca_browser_resource_check').execute({}, execution)
    assert.equal(calls.at(-1).context.tool, 'ca_browser_resource_check')
    const makeEvent = () => ({ sessionID: 'ses_actual', system: [], messages: [{ role: 'user', content: [{ type: 'text', text: '节点管理' }] }] })
    let event = makeEvent(); await hooks.get('context')(event)
    assert.equal(event.system[0].text, 'ACTIVE_MEMORY_V1')
    assert.equal(calls.at(-1).arguments.query, '节点管理')
    summary = 'CORRECTED_MEMORY_V2'
    event = makeEvent(); await hooks.get('context')(event)
    assert.equal(event.system[0].text, 'CORRECTED_MEMORY_V2')
    summary = ''
    event = makeEvent(); await hooks.get('context')(event)
    assert.deepEqual(event.system, [])
    unavailable = true
    event = makeEvent(); await hooks.get('context')(event)
    assert.match(event.system[0].text, /暂不可用/)
    const count = calls.length
    event = makeEvent(); await hooks.get('context')(event)
    assert.equal(calls.length, count)
    await close()
    assert.equal(disposed, 2)
  } finally {
    await new Promise((resolve) => server.close(resolve))
    await rm(directory, { recursive: true, force: true })
  }
})
