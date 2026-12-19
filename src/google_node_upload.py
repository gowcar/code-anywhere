"""One-shot Node upload worker. Credentials enter via a 0600 file, never argv/output."""
import hashlib
import http.client
import json
import mimetypes
import os
from pathlib import Path
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def main(config_path):
    config_file = Path(config_path)
    try:
        config = json.loads(config_file.read_text())
    finally:
        config_file.unlink(missing_ok=True)
    token = config.pop('access_token')
    path = Path(config['path'])
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    conn = None
    try:
        with os.fdopen(fd, 'rb') as source:
            before = os.fstat(source.fileno())
            import stat
            if not stat.S_ISREG(before.st_mode):
                raise ValueError('source_not_regular')
            digest = hashlib.md5()
            while chunk := source.read(1024 * 1024):
                digest.update(chunk)
            checksum = digest.hexdigest()
            if config.get('expected_md5') and checksum != config['expected_md5']:
                raise ValueError('source_checksum_mismatch')
            with open(os.open(str(config_path) + '.source', os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), 'w') as checkpoint:
                json.dump({'source_md5': checksum, 'source_size': before.st_size}, checkpoint)
                checkpoint.flush()
                os.fsync(checkpoint.fileno())
            source.seek(0)
            metadata = {'id': config['file_id'], 'name': config['name']}
            if config.get('parent_id'):
                metadata['parents'] = [config['parent_id']]
            boundary = 'ca_' + uuid.uuid4().hex
            mime = config.get('mime_type') or mimetypes.guess_type(str(path))[0] or 'application/octet-stream'
            prefix = (f'--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n'
                      + json.dumps(metadata) + f'\r\n--{boundary}\r\nContent-Type: {mime}\r\n\r\n').encode()
            suffix = f'\r\n--{boundary}--\r\n'.encode()
            conn = http.client.HTTPSConnection('www.googleapis.com', timeout=180, context=ssl.create_default_context())
            fields = 'id,name,size,md5Checksum,webViewLink,parents'
            conn.putrequest('POST', '/upload/drive/v3/files?uploadType=multipart&supportsAllDrives=true&fields=' + fields)
            conn.putheader('Authorization', 'Bearer ' + token)
            conn.putheader('Content-Type', 'multipart/related; boundary=' + boundary)
            conn.putheader('Content-Length', str(len(prefix) + before.st_size + len(suffix)))
            conn.endheaders()
            conn.send(prefix)
            while chunk := source.read(1024 * 1024):
                conn.send(chunk)
            conn.send(suffix)
            response = conn.getresponse()
            payload = response.read(1024 * 1024)
            if response.status not in (200, 201):
                return {'status': 'needs_reconcile', 'google_status': response.status,
                        'file_id': config['file_id'], 'source_md5': checksum, 'source_size': before.st_size}
            result = json.loads(payload)
            after = os.fstat(source.fileno())
            unchanged = (before.st_size, before.st_mtime_ns, before.st_ctime_ns) == (after.st_size, after.st_mtime_ns, after.st_ctime_ns)
            verified = unchanged and result.get('md5Checksum') == checksum and int(result.get('size', -1)) == before.st_size
            return {'status': 'verified' if verified else 'verification_failed',
                    'file': result, 'source_md5': checksum, 'source_size': before.st_size,
                    'source_unchanged': unchanged}
    finally:
        token = None
        if conn:
            conn.close()


def run(config_path):
    try:
        result = main(config_path)
    except Exception:
        # Never print URLs, raw exceptions, credentials or provider error bodies.
        result = {'status': 'needs_reconcile', 'error': 'node_upload_failed'}
    receipt = str(config_path) + '.receipt'
    with open(os.open(receipt, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), 'w') as stream:
        json.dump(result, stream)
        stream.flush()
        os.fsync(stream.fileno())
    print(json.dumps(result))
    return result


if __name__ == '__main__':
    run(sys.argv[1])
