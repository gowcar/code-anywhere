"""Public code-only installer; pairing keys stay on the already-paired computer."""
import base64
import hashlib
import json
import os
from pathlib import Path
import shlex
from urllib.parse import urlsplit

from aiohttp import web


def public_origin():
    value = os.environ.get('CODE_ANYWHERE_NODE_PUBLIC_URL')
    if not value:
        path = Path.home() / '.config/code-anywhere/projects.json'
        data = json.loads(path.read_text()) if path.exists() else {}
        value = data.get('public_url')
    if not value:
        raise ValueError('Node public HTTPS URL is not configured')
    parsed = urlsplit(value)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError('Node public HTTPS URL is invalid')
    return value.rstrip('/')


def install_command(node_id):
    from .registry import IDENTIFIER
    if not IDENTIFIER.fullmatch(node_id):
        raise ValueError('Invalid node identity')
    origin = public_origin()
    return ('curl -fsSL ' + shlex.quote(origin + '/ca/node-agent/install.py')
            + ' | python3 - --node ' + shlex.quote(node_id)
            + ' --url ' + shlex.quote(origin + '/ca/node-agent/poll'))


def installer_source():
    source = Path(__file__).with_name('link.py').read_bytes()
    encoded = base64.b64encode(source).decode()
    digest = hashlib.sha256(source).hexdigest()
    return f'''# Code Anywhere: install only the outbound link for an already-paired Node.
import argparse,base64,hashlib,json,os,plistlib,socket,subprocess,sys,time,uuid
from pathlib import Path
from urllib.parse import urlsplit
parser=argparse.ArgumentParser()
parser.add_argument('--node',required=True)
parser.add_argument('--url',required=True)
args=parser.parse_args()
if sys.version_info < (3,10): raise SystemExit('Python 3.10+ is required')
if sys.platform != 'darwin': raise SystemExit('This recovery installer supports macOS')
url=urlsplit(args.url)
if url.scheme!='https' or url.username or url.password or url.query or url.fragment:
 raise SystemExit('An HTTPS connection without credentials is required')
home=Path.home();config=home/'.config/code-anywhere/node-agent.json'
if not config.is_file(): raise SystemExit('Run this as the Mac account that already owns the paired Node Agent')
if config.stat().st_mode & 0o077: raise SystemExit('Node configuration must be owner-only')
doc=json.loads(config.read_text())
if doc.get('node_id')!=args.node: raise SystemExit('Paired Node identity differs; nothing was changed')
if not any(v.get('enabled') and len(v.get('secret',''))>=32 for v in doc.get('projects',{{}}).values()):
 raise SystemExit('No enabled paired grant; nothing was changed')
def executor_ready():
 try:
  with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as sock:
   sock.settimeout(2);sock.connect(str(home/'.local/run/code-anywhere/node.sock'))
   ident=uuid.uuid4().hex
   sock.sendall((json.dumps({{'id':ident,'method':'node.health','params':{{}}}})+'\\n').encode())
   reply=json.loads(sock.makefile('rb').readline(4096))
   return reply.get('id')==ident and reply.get('result',{{}}).get('node_id')==args.node
 except (OSError,ValueError): return False
if not executor_ready():
 executor='gui/'+str(os.getuid())+'/im.sxf.code-anywhere.node-agent'
 loaded=subprocess.run(['launchctl','print',executor],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
 if loaded.returncode!=0:
  original=home/'Library/LaunchAgents/im.sxf.code-anywhere.node-agent.plist'
  if not original.is_file(): raise SystemExit('Existing Node executor is missing; contact Guardian without deleting the node')
  subprocess.run(['launchctl','bootstrap','gui/'+str(os.getuid()),str(original)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
 else:
  subprocess.run(['launchctl','kickstart',executor],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
 for attempt in range(10):
  if executor_ready(): break
  time.sleep(.5)
 else: raise SystemExit('Existing Node executor did not become ready; business files and grants were preserved')
data=base64.b64decode({encoded!r})
if hashlib.sha256(data).hexdigest()!={digest!r}: raise SystemExit('Code checksum mismatch')
root=home/'.local/share/code-anywhere/node-link';state=root/'state'
release=root/'releases'/{digest!r};release.mkdir(parents=True,exist_ok=True,mode=0o700)
state.mkdir(parents=True,exist_ok=True,mode=0o700)
script=release/'link.py';script.write_bytes(data);script.chmod(0o600)
label='im.sxf.code-anywhere.node-link';plist=home/'Library/LaunchAgents'/(label+'.plist')
plist.parent.mkdir(parents=True,exist_ok=True)
spec={{'Label':label,'ProgramArguments':[sys.executable,str(script),'--url',args.url],
 'RunAtLoad':True,'KeepAlive':True,'ThrottleInterval':5,'Umask':63,
 'StandardOutPath':str(state/'link.log'),'StandardErrorPath':str(state/'link-error.log')}}
plist.write_bytes(plistlib.dumps(spec));plist.chmod(0o600)
domain='gui/'+str(os.getuid());target=domain+'/'+label
old=subprocess.run(['launchctl','print',target],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
if old.returncode==0:
 subprocess.run(['launchctl','bootout',target],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
subprocess.run(['launchctl','bootstrap',domain,str(plist)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
print('Code Anywhere Node outbound connection installed; refresh /nodes in a few seconds.')
print('The existing Node executor, project grants and business files were preserved.')
'''


async def installer_response(request):
    return web.Response(text=installer_source(), content_type='text/x-python',
                        headers={'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'})
