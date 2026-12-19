"""Trusted Google HTTP client; Buddy brokers credentials, Google executes operations."""
import asyncio
import hashlib
import fcntl
import json
import os
from pathlib import Path
import re
import shlex
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

from src.stdio_mcp import StdioMCP
from src.node_agent.account import AccountNodes

BROKER = 'https://mcp.buddy.shopee.io/api/v1/connectors/google-workspace/token'
SECRET = Path.home() / '.config/code-anywhere/secrets/buddy-token'
STATE = Path.home() / '.local/state/code-anywhere/google-direct'
SERVICES = {'drive': ('www.googleapis.com', '/drive/v3/'),
            'docs': ('docs.googleapis.com', '/v1/documents'),
            'sheets': ('sheets.googleapis.com', '/v4/spreadsheets'),
            'slides': ('slides.googleapis.com', '/v1/presentations'),
            'gmail': ('gmail.googleapis.com', '/gmail/v1/users/me/'),
            'calendar': ('www.googleapis.com', '/calendar/v3/')}


class SafeError(RuntimeError):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class GoogleDirect:
    def __init__(self, nodes=None, state=STATE, secret=SECRET, transport=None):
        self.nodes = nodes or AccountNodes()
        self.state = Path(state)
        self.secret = Path(secret)
        self.transport = transport or self._http
        self._token = None
        self._expires = 0
        self._token_lock = asyncio.Lock()
        self._upload_locks = {}

    @staticmethod
    def _http(method, url, token, body=None):
        headers = {'Authorization': 'Bearer ' + token}
        data = None if body is None else json.dumps(body).encode()
        if data is not None:
            headers['Content-Type'] = 'application/json'
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.build_opener(NoRedirect).open(request, timeout=30) as response:
                raw = response.read(8 * 1024 * 1024 + 1)
                if len(raw) > 8 * 1024 * 1024:
                    raise SafeError('response_too_large: request fewer fields')
                return response.status, json.loads(raw) if raw else {}
        except urllib.error.HTTPError as error:
            # Never return provider bodies or token request details to model/logs.
            return error.code, {}
        except SafeError:
            raise
        except Exception:
            raise SafeError('network_failure: reconcile any write before retry') from None

    async def token(self):
        async with self._token_lock:
            if self._token and time.monotonic() < self._expires:
                return self._token
            try:
                if self.secret.stat().st_mode & 0o077:
                    raise SafeError('buddy_credential_permissions: require 0600')
                credential = self.secret.read_text().strip()
                status, data = await asyncio.to_thread(self.transport, 'POST', BROKER, credential,
                                                       {'purpose': 'direct_google_api'})
                if status != 200:
                    raise SafeError(f'buddy_token_http_{status}: check Full grant and Google connection')
                token = data.get('access_token', '')
                expires = int(data.get('expires_in', 0))
                if not re.fullmatch(r'[^\s]{1,8192}', token) or not 60 <= expires <= 86400 or data.get('token_type') != 'Bearer':
                    raise SafeError('invalid_broker_response')
                self._token, self._expires = token, time.monotonic() + expires - 45
                return token
            except SafeError:
                raise
            except Exception:
                raise SafeError('buddy_credential_unavailable') from None

    async def request(self, service, method, path, query=None, body=None):
        method = method.upper()
        if service not in SERVICES or method not in {'GET', 'POST', 'PATCH', 'PUT', 'DELETE'}:
            raise SafeError('unsupported_google_service_or_method')
        host, prefix = SERVICES[service]
        # Reject origin/path tricks and credentials in caller-supplied query parameters.
        decoded = urllib.parse.unquote(path)
        if (not path.startswith(prefix) or '?' in path or '#' in path or '\\' in decoded
                or '..' in decoded.split('/') or any(ord(c) < 32 for c in path)):
            raise SafeError('invalid_google_api_path')
        query = query or {}
        if any(k.lower() in {'access_token', 'oauth_token', 'key'} for k in query):
            raise SafeError('credentials_in_query_forbidden')
        url = 'https://' + host + path
        if query:
            url += '?' + urllib.parse.urlencode(query, doseq=True)
        token = await self.token()
        status, data = await asyncio.to_thread(self.transport, method, url, token, body)
        if status == 401:
            self._token = None
            # Reads may refresh once. Writes are never replayed automatically.
            if method == 'GET':
                token = await self.token()
                status, data = await asyncio.to_thread(self.transport, method, url, token, body)
        if not 200 <= status < 300:
            raise SafeError(f'google_http_{status}: reconcile writes before retry')
        return data

    def _save(self, key, data):
        self.state.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = self.state / (key + '.' + uuid.uuid4().hex)
        with open(os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), 'w') as stream:
            json.dump(data, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, self.state / (key + '.json'))

    async def upload(self, node_id, path, name='', parent_id='', mime_type='', expected_md5=''):
        # Multiple project MCP processes share the same durable upload ledger.
        self.state.mkdir(parents=True, exist_ok=True, mode=0o700)
        lock_path = self.state / 'upload.lock'
        with open(os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600), 'w') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return {'status':'another_upload_call_active', 'retry':'repeat identical arguments shortly'}
            try:
                return await self._upload_locked(node_id, path, name, parent_id, mime_type, expected_md5)
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    async def _upload_locked(self, node_id, path, name='', parent_id='', mime_type='', expected_md5=''):
        if not path.startswith('/') or '\n' in mime_type or '\r' in mime_type:
            raise SafeError('absolute_source_path_and_valid_mime_required')
        if expected_md5 and not re.fullmatch('[a-fA-F0-9]{32}', expected_md5):
            raise SafeError('invalid_expected_md5')
        name = name or Path(path).name
        args = dict(node_id=node_id, path=path, name=name, parent_id=parent_id,
                    mime_type=mime_type, expected_md5=expected_md5.lower())
        # Same source/destination always reconciles the original operation, across MCP restarts.
        key = hashlib.sha256(json.dumps({k: args[k] for k in ('node_id','path','name','parent_id')}, sort_keys=True).encode()).hexdigest()
        async with self._upload_locks.setdefault(key, asyncio.Lock()):
            ledger_path = self.state / (key + '.json')
            entry = json.loads(ledger_path.read_text()) if ledger_path.exists() else None
            if entry and entry['arguments'] != args:
                raise SafeError('upload_contract_changed: reconcile original operation first')
            if not entry:
                # Check owner-enabled/current Trusted Full before minting or writing credentials.
                await self.nodes.call(node_id, 'node.info')
                result = await self.request('drive', 'GET', '/drive/v3/files/generateIds', {'count':1, 'space':'drive', 'type':'files'})
                entry = {'arguments': args, 'file_id': result['ids'][0], 'status': 'prepared'}
                self._save(key, entry)
            if entry['status'] == 'prepared':
                token = await self.token()
                tmp = '/tmp/ca-google-' + uuid.uuid4().hex
                helper = tmp + '.py'
                config = tmp + '.json'
                await self.nodes.call(node_id, 'fs.write', {'path':helper, 'content':Path(__file__).with_name('google_node_upload.py').read_text()})
                await self.nodes.call(node_id, 'fs.write', {'path':config, 'content':json.dumps(args | {'file_id':entry['file_id'], 'access_token':token})})
                # Persist before dispatch: an interrupted start must never trigger a second upload.
                entry.update(status='dispatched', temporary_paths=[helper,config], receipt_path=config + '.receipt')
                self._save(key, entry)
                command = 'python3 ' + shlex.quote(helper) + ' ' + shlex.quote(config) + '; rm -f ' + shlex.quote(helper) + ' ' + shlex.quote(config)
                try:
                    job = await self.nodes.call(node_id, 'shell.start', {'command':command,'cwd':'/tmp','timeout':900})
                    entry['job_id'] = job['job_id']
                    self._save(key, entry)
                except Exception:
                    raise SafeError('upload_dispatch_uncertain: repeat same upload to reconcile only') from None
            if entry.get('job_id') and entry['status'] not in {'verified','verification_failed'}:
                # Bound each MCP call; existing durable Node job continues after caller disconnects.
                for _ in range(10):
                    job = await self.nodes.call(node_id, 'job.status', {'job_id':entry['job_id']})
                    if job['status'] != 'running':
                        outputs = ''.join(c['text'] for c in job.get('chunks',[]) if c['stream']=='stdout')
                        try:
                            receipt = json.loads(outputs.strip())
                        except ValueError:
                            receipt = {'status':'needs_reconcile'}
                        entry['receipt'] = receipt
                        entry['status'] = receipt.get('status','needs_reconcile')
                        self._save(key, entry)
                        break
                    await asyncio.sleep(1)
            if entry.get('receipt_path') and entry['status'] != 'verified':
                try:
                    remote = await self.nodes.call(node_id, 'fs.read', {'path':entry['receipt_path']})
                    receipt = json.loads(remote['content'])
                    entry['receipt'] = receipt
                    entry['status'] = receipt.get('status','needs_reconcile')
                    self._save(key, entry)
                except Exception:
                    pass  # Not yet written or Node unavailable: preserve uncertainty, never redispatch.
            if entry.get('receipt_path') and not entry.get('receipt',{}).get('source_md5'):
                try:
                    checkpoint = await self.nodes.call(node_id, 'fs.read', {'path':entry['receipt_path'].removesuffix('.receipt') + '.source'})
                    entry['receipt'] = json.loads(checkpoint['content'])
                    self._save(key, entry)
                except Exception:
                    pass
            if entry.get('receipt',{}).get('source_md5'):
                try:
                    file = await self.request('drive','GET','/drive/v3/files/' + entry['file_id'],
                        {'fields':'id,name,size,md5Checksum,webViewLink,parents,trashed','supportsAllDrives':'true'})
                except SafeError as error:
                    if 'google_http_404' in str(error):
                        return {'status':entry['status'], 'file_id':entry['file_id'],
                                'job_id':entry.get('job_id'), 'google_file_visible':False}
                    raise
                receipt = entry['receipt']
                verified = (not file.get('trashed') and file.get('md5Checksum') == receipt['source_md5']
                            and int(file.get('size',-1)) == receipt['source_size']
                            and receipt.get('source_unchanged',True))
                entry.update(status='verified' if verified else 'verification_failed', file=file)
                self._save(key, entry)
            return {k:entry[k] for k in ('status','file_id','job_id','file','receipt') if k in entry}


def build_mcp(client=None):
    client = client or GoogleDirect()
    mcp = StdioMCP('code-anywhere-google-direct')

    @mcp.tool()
    async def google_request(service: str, method: str, path: str, query: dict = None, body: dict = None) -> dict:
        """Call Google Drive/Docs/Sheets/Slides/Gmail/Calendar directly using internally refreshed Buddy credentials. No tokens are returned. Reads are authorized globally; writes require the user's task authorization. Use fields to bound large responses; never replay uncertain writes."""
        return await client.request(service, method, path, query, body)

    @mcp.tool()
    async def google_upload_file(node_id: str, path: str, name: str = '', parent_id: str = '', mime_type: str = '', expected_md5: str = '') -> dict:
        """Upload an existing file from the named Trusted Full Node directly to Google Drive. Requires explicit user upload authorization. Original stays unchanged; no sharing changes. Returns file ID/link/checksum receipt only. Repeat identical arguments to poll/reconcile the SAME upload; never create duplicates or reprocess the original. A dispatched job continues if the connection drops."""
        return await client.upload(node_id, path, name, parent_id, mime_type, expected_md5)

    return mcp


if __name__ == '__main__':
    build_mcp().run()
