#!/usr/bin/env python3
"""Sync one owner-authorized CertMS certificate to local HTTPS, with rollback."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import ssl
import subprocess
import tarfile
import tempfile
import time


def run(args, *, check=True, timeout=60):
    return subprocess.run(args, check=check, capture_output=True, timeout=timeout)


def unpack(package, directory):
    """Extract only the two expected regular files; never follow archive paths."""
    directory = Path(directory)
    with tarfile.open(package) as archive:
        for name in ('ssl.chain.crt', 'server.key'):
            matches = [m for m in archive.getmembers() if m.isfile() and Path(m.name).name == name]
            if len(matches) != 1 or matches[0].size > 1024 * 1024:
                raise ValueError('Unexpected certificate package members')
            destination = directory / name
            fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, 'wb') as stream:
                stream.write(archive.extractfile(matches[0]).read())


def validate(directory, hostname, *, ca_file=None):
    directory = Path(directory)
    chain, key = directory / 'ssl.chain.crt', directory / 'server.key'
    public = run(['openssl', 'x509', '-in', str(chain), '-pubkey', '-noout']).stdout
    if public != run(['openssl', 'pkey', '-in', str(key), '-pubout']).stdout:
        raise ValueError('Certificate and key do not match')
    blocks = re.findall(rb'-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----', chain.read_bytes(), re.S)
    if not blocks:
        raise ValueError('Certificate chain is empty')
    leaf = directory / 'leaf.crt'
    leaf.write_bytes(blocks[0] + b'\n')
    run(['openssl', 'x509', '-in', str(leaf), '-checkend', str(7 * 86400), '-noout'])
    trust = ['-CAfile', str(ca_file)] if ca_file else ['-CApath', '/etc/ssl/certs']
    run(['openssl', 'verify', '-purpose', 'sslserver', '-verify_hostname', hostname,
         *trust, '-untrusted', str(chain), str(leaf)])
    der = run(['openssl', 'x509', '-in', str(leaf), '-outform', 'DER']).stdout
    return hashlib.sha256(der).hexdigest()


def served(hostname, address):
    with socket.create_connection((address, 443), timeout=10) as connection:
        with ssl.create_default_context().wrap_socket(connection, server_hostname=hostname) as tls:
            return hashlib.sha256(tls.getpeercert(binary_form=True)).hexdigest()


def activate(directory, target, fingerprint, hostname, address, nginx):
    """Change a single symlink only after validating the matching certificate pair."""
    target = Path(target)
    revision = hashlib.sha256((Path(directory) / 'ssl.chain.crt').read_bytes()).hexdigest()[:24]
    release = target / 'releases' / revision
    current = target / 'current'
    previous = run(['sudo', '-n', 'readlink', str(current)], check=False).stdout.decode().strip()
    if previous == str(release) and served(hostname, address) == fingerprint:
        return False
    run(['sudo', '-n', 'install', '-d', '-m', '700', str(release)])
    for name in ('ssl.chain.crt', 'server.key'):
        run(['sudo', '-n', 'install', '-m', '600', str(Path(directory) / name), str(release / name)])
    temporary = target / ('.current-' + str(os.getpid()))

    def point(value):
        run(['sudo', '-n', 'ln', '-sfn', value, str(temporary)])
        run(['sudo', '-n', 'mv', '-Tf', str(temporary), str(current)])

    try:
        point(str(release))
        run(['sudo', '-n', nginx, '-t'])
        run(['sudo', '-n', nginx, '-s', 'reload'])
        for _ in range(20):
            if served(hostname, address) == fingerprint:
                return True
            time.sleep(.25)
        raise RuntimeError('The local HTTPS endpoint did not serve the expected certificate')
    except BaseException:
        if previous:
            point(previous)
        else:
            run(['sudo', '-n', 'rm', '-f', str(current)])
        run(['sudo', '-n', nginx, '-t'])
        run(['sudo', '-n', nginx, '-s', 'reload'])
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--certificate', required=True)
    parser.add_argument('--hostname', required=True)
    parser.add_argument('--connect-address', required=True)
    parser.add_argument('--target', required=True, type=Path)
    parser.add_argument('--report', required=True, type=Path)
    parser.add_argument('--nginx', default='/usr/local/openresty/nginx/sbin/nginx')
    args = parser.parse_args()
    args.report.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock_fd = os.open(args.report.with_suffix('.lock'), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(lock_fd)
        print(json.dumps({'status': 'already_running'}))
        return 0
    report = {'certificate': args.certificate, 'hostname': args.hostname, 'checked_at': time.time()}
    try:
        metadata = json.loads(run(['smc', 'certms', 'certificate', 'get', args.certificate,
                                   '--section', 'overview', '--output', 'json']).stdout)
        overview = metadata['overview']
        if overview['cert_name'] != args.certificate:
            raise ValueError('CertMS returned a different certificate')
        with tempfile.TemporaryDirectory(prefix='code-anywhere-cert-') as temporary:
            directory = Path(temporary)
            payload = directory / 'request.json'
            payload.write_text(json.dumps({'ids': [overview['cert_id']]}))
            payload.chmod(0o600)
            package = directory / 'certificate.tar'
            run(['smc', 'curl', '--auth', '-fsS', '-X', 'POST', '-H', 'Content-Type: application/json',
                 '--data-binary', '@' + str(payload), 'https://space.shopee.io/apis/certms/v1/cert/download',
                 '-o', str(package)])
            package.chmod(0o600)
            unpack(package, directory)
            fingerprint = validate(directory, args.hostname)
            changed = activate(directory, args.target, fingerprint, args.hostname, args.connect_address, args.nginx)
            report.update(status='updated' if changed else 'unchanged', fingerprint=fingerprint,
                          cert_id=overview['cert_id'], expires_at=overview.get('expiry_time'))
    except Exception as exc:
        # CLI exceptions can contain authentication details; report only their class.
        report.update(status='failed', error_type=type(exc).__name__)
    args.report.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = args.report.with_suffix('.tmp')
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as stream:
        json.dump(report, stream, indent=2)
    os.replace(temporary, args.report)
    print(json.dumps(report))
    os.close(lock_fd)
    return int(report['status'] == 'failed')


if __name__ == '__main__':
    raise SystemExit(main())
