"""Temporary browser-only takeover page for a shared Chrome slot.

This process binds to loopback. The caller supplies a random URL token and
exposes only this small server through the temporary remote-view tunnel.
"""

import argparse
import asyncio
import json

import aiohttp
from aiohttp import WSMsgType, web


HTML = r"""<!doctype html>
<html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>共享浏览器</title>
<style>
body{margin:0;background:#15191e;color:#fff;font:15px system-ui}header,footer{display:flex;gap:7px;padding:8px;align-items:center}header{flex-wrap:wrap}button,select,input{font:inherit;padding:8px;border:0;border-radius:5px}button{background:#3468ad;color:white}select{flex:1;min-width:160px}main{overflow:auto;background:#333}img{display:block;width:1100px;max-width:none;height:auto;touch-action:pan-x pan-y}footer{position:sticky;bottom:0;background:#15191e;flex-wrap:wrap}input{flex:1;min-width:120px}#status{font-size:12px;color:#ddd}#screen{width:max-content}
</style>
<header><select id="tabs" aria-label="浏览器标签页"></select><button id="refresh">刷新标签页</button><span id="status">连接中…</span></header>
<main><div id="screen"><img id="frame" alt="浏览器页面"></div></main>
<footer><input id="text" type="text" autocomplete="off" placeholder="向当前输入框输入文字"><button id="send">输入</button><button id="tab">Tab</button><button id="enter">Enter</button><button id="back">⌫</button><button id="scroll">向下滚动</button></footer>
<script>
const ws=new WebSocket(location.href.replace(/^http/,'ws').replace(/\/?$/, '/ws'));
const frame=document.getElementById('frame'), tabs=document.getElementById('tabs'), status=document.getElementById('status'), main=document.querySelector('main');
let width=1280,height=800,positioned=false;
frame.onload=()=>{if(!positioned){main.scrollLeft=(frame.clientWidth-main.clientWidth)/2;positioned=true}};
const send=x=>{if(ws.readyState===1)ws.send(JSON.stringify(x))};
ws.onopen=()=>{status.textContent='已连接';send({type:'tabs'})};
ws.onclose=()=>status.textContent='连接已结束';
ws.onmessage=e=>{const m=JSON.parse(e.data);if(m.type==='frame'){frame.src='data:image/jpeg;base64,'+m.data;width=m.width;height=m.height}
else if(m.type==='tabs'){const selected=tabs.value;tabs.replaceChildren(...m.items.map(t=>{const o=document.createElement('option');o.value=t.id;o.textContent=(t.title||t.url||'新标签页').slice(0,70);return o}));if(m.items.some(t=>t.id===selected))tabs.value=selected;else if(m.active)tabs.value=m.active}
else if(m.type==='error')status.textContent=m.message};
frame.addEventListener('click',e=>{const r=frame.getBoundingClientRect();send({type:'click',x:(e.clientX-r.left)/r.width*width,y:(e.clientY-r.top)/r.height*height})});
frame.addEventListener('wheel',e=>{e.preventDefault();send({type:'scroll',delta:e.deltaY,x:width/2,y:height/2})},{passive:false});
document.getElementById('refresh').onclick=()=>send({type:'tabs'});
tabs.onchange=()=>send({type:'select',id:tabs.value});
document.getElementById('send').onclick=()=>{const field=document.getElementById('text');send({type:'text',text:field.value});field.value=''};
document.getElementById('text').onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();document.getElementById('send').click()}};
for(const key of ['tab','enter','back'])document.getElementById(key).onclick=()=>send({type:'key',key});
document.getElementById('scroll').onclick=()=>send({type:'scroll',delta:450,x:width/2,y:height/2});
</script></html>"""


class Viewer:
    def __init__(self, port: int):
        self.port = port
        self.http = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5), trust_env=False)
        self.cdp = None
        self.reader = None
        self.target = None
        self.counter = 0

    async def tabs(self):
        async with self.http.get(f"http://127.0.0.1:{self.port}/json/list") as response:
            return [item for item in await response.json() if item.get("type") == "page"]

    async def select(self, browser_ws, target_id):
        items = await self.tabs()
        target = next((item for item in items if item["id"] == target_id), None)
        if not target:
            await browser_ws.send_json({"type": "error", "message": "标签页已关闭，请刷新"})
            return
        if self.reader:
            self.reader.cancel()
            try:
                await self.reader
            except asyncio.CancelledError:
                pass
        if self.cdp:
            await self.cdp.close()
        self.cdp = await self.http.ws_connect(target["webSocketDebuggerUrl"], heartbeat=20)
        self.target = target_id
        self.counter = 0
        self.reader = asyncio.create_task(self.read_frames(browser_ws))
        await self.command("Page.enable")
        await self.command("Page.startScreencast", {"format": "jpeg", "quality": 65,
                                                     "maxWidth": 1280, "maxHeight": 900, "everyNthFrame": 1})

    async def command(self, method, params=None):
        if not self.cdp or self.cdp.closed:
            return
        self.counter += 1
        await self.cdp.send_json({"id": self.counter, "method": method, "params": params or {}})

    async def read_frames(self, browser_ws):
        async for message in self.cdp:
            if message.type != WSMsgType.TEXT:
                break
            data = json.loads(message.data)
            if data.get("method") != "Page.screencastFrame":
                continue
            params = data["params"]
            metadata = params.get("metadata") or {}
            try:
                await browser_ws.send_json({"type": "frame", "data": params["data"],
                                            "width": metadata.get("deviceWidth", 1280),
                                            "height": metadata.get("deviceHeight", 800)})
                await self.command("Page.screencastFrameAck", {"sessionId": params["sessionId"]})
            except (ConnectionResetError, RuntimeError):
                break

    async def handle(self, browser_ws, data):
        kind = data.get("type")
        if kind == "tabs":
            items = await self.tabs()
            await browser_ws.send_json({"type": "tabs", "active": self.target,
                                        "items": [{"id": t["id"], "title": t.get("title"), "url": t.get("url")}
                                                  for t in items]})
            if items and not self.target:
                preferred = next((t for t in items if "suunto.cn" in t.get("url", "")), items[0])
                await self.select(browser_ws, preferred["id"])
                await browser_ws.send_json({"type": "tabs", "active": self.target,
                                            "items": [{"id": t["id"], "title": t.get("title"), "url": t.get("url")}
                                                      for t in items]})
        elif kind == "select":
            await self.select(browser_ws, data.get("id"))
        elif kind == "click":
            x, y = float(data.get("x", 0)), float(data.get("y", 0))
            if 0 <= x <= 4096 and 0 <= y <= 4096:
                for event in ("mousePressed", "mouseReleased"):
                    await self.command("Input.dispatchMouseEvent", {"type": event, "x": x, "y": y,
                                                                     "button": "left", "clickCount": 1})
        elif kind == "scroll":
            delta = max(-1200, min(1200, float(data.get("delta", 0))))
            await self.command("Input.dispatchMouseEvent", {"type": "mouseWheel", "x": float(data.get("x", 500)),
                                                             "y": float(data.get("y", 400)), "deltaX": 0,
                                                             "deltaY": delta})
        elif kind == "text":
            value = data.get("text", "")
            if isinstance(value, str) and len(value) <= 2048:
                await self.command("Input.insertText", {"text": value})
        elif kind == "key":
            keys = {"tab": ("Tab", "Tab", 9), "enter": ("Enter", "\r", 13),
                    "back": ("Backspace", "Backspace", 8)}
            if data.get("key") in keys:
                key, text, code = keys[data["key"]]
                for event in ("keyDown", "keyUp"):
                    await self.command("Input.dispatchKeyEvent", {"type": event, "key": key,
                                                                   "code": key, "windowsVirtualKeyCode": code,
                                                                   "text": text if event == "keyDown" and key == "Enter" else ""})

    async def close(self):
        if self.reader:
            self.reader.cancel()
        if self.cdp:
            await self.cdp.close()
        await self.http.close()


def app_for(cdp_port: int, token: str):
    app = web.Application(client_max_size=4096)

    async def page(request):
        return web.Response(text=HTML, content_type="text/html", headers={"Cache-Control": "no-store",
                           "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff"})

    async def websocket(request):
        browser_ws = web.WebSocketResponse(heartbeat=20, max_msg_size=4096)
        await browser_ws.prepare(request)
        viewer = Viewer(cdp_port)
        try:
            async for message in browser_ws:
                if message.type == WSMsgType.TEXT:
                    try:
                        await viewer.handle(browser_ws, json.loads(message.data))
                    except (ValueError, KeyError, aiohttp.ClientError, asyncio.TimeoutError):
                        await browser_ws.send_json({"type": "error", "message": "浏览器连接中断，请刷新页面"})
        finally:
            await viewer.close()
        return browser_ws

    app.router.add_get(f"/{token}/", page)
    app.router.add_get(f"/{token}/ws", websocket)
    return app


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--listen-port", type=int, required=True)
    parser.add_argument("--cdp-port", type=int, required=True)
    parser.add_argument("--token", required=True)
    args = parser.parse_args()
    web.run_app(app_for(args.cdp_port, args.token), host="127.0.0.1", port=args.listen_port,
                access_log=None, print=None)


if __name__ == "__main__":
    main()
