#!/usr/bin/env python3
"""Install the versioned engine adapter; credentials stay outside the repository."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from src.node_agent.registry import private_json
from src.session_hub import NativeAuth


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config',type=Path,required=True)
    parser.add_argument('--key-file',type=Path,required=True)
    parser.add_argument('--endpoint',default='http://127.0.0.1:5000/agent/native')
    args=parser.parse_args()
    NativeAuth(args.key_file)
    package=str(Path(__file__).resolve().parents[1]/'plugins/code-anywhere-v2/index.mjs')
    doc=json.loads(args.config.read_text())
    plugins=doc.setdefault('plugins',[])
    item={'package':package,'options':{'endpoint':args.endpoint,'key_file':str(args.key_file.resolve())}}
    for index,entry in enumerate(plugins):
        if (entry if isinstance(entry,str) else entry.get('package'))==package:
            plugins[index]=item;break
    else: plugins.append(item)
    private_json(args.config,doc)
    print('Native collaboration and per-turn memory adapter configured; existing providers and permissions preserved.')


if __name__=='__main__':main()
