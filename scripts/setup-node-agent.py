#!/usr/bin/env python3
"""Install only the Node Agent in its own directory on an already-authorized SSH host."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.node_agent.manage import config_path


REMOTE_INSTALL = r'''
from pathlib import Path
import hashlib,json,os,plistlib,subprocess,sys
p=json.load(sys.stdin);h=Path.home()
root=h/'.local/share/code-anywhere/node-agent';state=root/'state'
project=Path(p['root']).resolve(strict=True)
if not project.is_dir():raise RuntimeError('Project root is not a directory')
for d in [root,state,h/'.config/code-anywhere',h/'.local/run/code-anywhere']:
 d.mkdir(mode=0o700,parents=True,exist_ok=True);d.chmod(0o700)
release=root/'releases'/p['revision']
for name,item in p['files'].items():
 data=item['data'].encode()
 if hashlib.sha256(data).hexdigest()!=item['sha256']:raise RuntimeError('Source checksum mismatch')
 target=release/name;target.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
 if target.exists() and target.read_bytes()!=data:raise RuntimeError('Existing release content differs')
 target.write_bytes(data);target.chmod(0o600)
config=h/'.config/code-anywhere/node-agent.json'
doc=json.loads(config.read_text()) if config.exists() else {'node_id':p['node_id'],'projects':{}}
if doc['node_id']!=p['node_id']:raise RuntimeError('Existing node identity differs')
doc['projects'][p['project_id']]=p['grant']
tmp=config.with_suffix('.tmp');tmp.write_text(json.dumps(doc,indent=2)+'\n');tmp.chmod(0o600);tmp.replace(config)
sock=h/'.local/run/code-anywhere/node.sock'
label='im.sxf.code-anywhere.node-agent';plist=h/'Library/LaunchAgents'/str(label+'.plist')
plist.parent.mkdir(parents=True,exist_ok=True)
spec={'Label':label,'ProgramArguments':[sys.executable,'-m','src.node_agent','daemon','--config',str(config),'--state',str(state),'--socket',str(sock)],'EnvironmentVariables':{'PYTHONPATH':str(release),'PYTHONUNBUFFERED':'1'},'WorkingDirectory':str(root),'RunAtLoad':True,'KeepAlive':True,'ThrottleInterval':5,'Umask':63,'StandardOutPath':str(state/'daemon.log'),'StandardErrorPath':str(state/'daemon-error.log')}
if plist.exists() and plist.read_bytes()!=plistlib.dumps(spec):
 backup=root/'launch-agent.previous.plist';backup.write_bytes(plist.read_bytes());backup.chmod(0o600)
plist.write_bytes(plistlib.dumps(spec));plist.chmod(0o600)
domain='gui/'+str(os.getuid());target=domain+'/'+label
existing=subprocess.run(['launchctl','print',target],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
if existing.returncode==0:
 subprocess.run(['launchctl','bootout',target],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
subprocess.run(['launchctl','bootstrap',domain,str(plist)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
print(json.dumps({'home':str(h),'release':str(release),'socket':str(sock),'python':sys.executable,'node_id':p['node_id'],'service':target}))
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ssh-host", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--node", required=True)
    parser.add_argument("--root", required=True)
    args = parser.parse_args()
    if any(not re.fullmatch(r"[a-zA-Z0-9_-]{2,63}", x) for x in [args.project, args.node, args.ssh_host]):
        parser.error("Use existing simple SSH aliases and alphanumeric project/node IDs")
    repository = Path(__file__).resolve().parents[1]
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repository, text=True).strip()
    config = config_path(Path.home() / ".config/code-anywhere/nodes", args.project, args.node)
    config.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    config.parent.chmod(0o700)
    previous = json.loads(config.read_text()) if config.exists() else {}
    value = previous.get("projects", {}).get(args.project, {
        "enabled": True, "secret": secrets.token_urlsafe(48), "roots": [args.root],
        "capabilities": ["node.info", "fs.read", "fs.write", "shell.run", "usb.inspect"],
    })
    if value["roots"] != [args.root] or previous.get("node_id", args.node) != args.node:
        raise RuntimeError("Existing grant differs; review it before changing its scope")
    names = ["src/stdio_mcp.py"] + [str(p.relative_to(repository)) for p in sorted((repository / "src/node_agent").glob("*.py"))]
    files = {name: {"data": (repository / name).read_text(),
                    "sha256": hashlib.sha256((repository / name).read_bytes()).hexdigest()} for name in names}
    files["src/__init__.py"] = {"data": "", "sha256": hashlib.sha256(b"").hexdigest()}
    payload = {"revision": revision, "node_id": args.node, "project_id": args.project,
               "root": args.root, "grant": value, "files": files}
    remote_command = shlex.join(["python3", "-c", REMOTE_INSTALL])
    ssh = ["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
           "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=2", args.ssh_host]
    result = subprocess.run(ssh + [remote_command], input=json.dumps(payload), capture_output=True, text=True, timeout=40)
    if result.returncode:
        # An installer error must never print a captured payload or configuration.
        raise RuntimeError("Node installation failed; inspect the node's managed service logs")
    remote = json.loads(result.stdout)
    local_release = Path.home() / ".local/share/code-anywhere/node-agent/releases" / revision
    for name, item in files.items():
        target = local_release / name
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        target.write_text(item["data"])
        target.chmod(0o600)
    command = shlex.join(["env", "PYTHONPATH=" + remote["release"], remote["python"],
                          "-m", "src.node_agent", "bridge", "--socket", remote["socket"]])
    document = {"node_id": args.node, "project_id": args.project, "projects": {args.project: value},
                "ssh_command": ssh + [command], "local_release": str(local_release)}
    temporary = config.with_suffix(".tmp")
    temporary.write_text(json.dumps(document, indent=2) + "\n")
    temporary.chmod(0o600)
    temporary.replace(config)
    print(json.dumps({"node_id": args.node, "project_id": args.project,
                      "proxy_config": str(config), "local_release": str(local_release), **remote}))


if __name__ == "__main__":
    main()
