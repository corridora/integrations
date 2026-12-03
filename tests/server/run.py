"""Real server/config/export checks in an unprivileged disposable Linux container.

systemctl is a stand-in; the applications, PHP SAPIs, Collector, TLS, OTLP,
permissions, package installs and native config validators are real.
"""
import base64
import gzip
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import signal
import ssl
import subprocess
import threading
import time
from urllib.request import ProxyHandler, Request, build_opener


BASE = Path('/fixtures')
KEY = 'synthetic=key,not-a-real-credential'
opener = build_opener(ProxyHandler({}))


def run(args, expected=0):
    result = subprocess.run(args, capture_output=True, text=True)
    assert result.returncode == expected, (args, result.stdout[-1500:], result.stderr[-1500:])
    assert KEY not in result.stdout + result.stderr, 'Installer disclosed the ingest key'
    return result.stdout


def wait(url):
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        try:
            with opener.open(url, timeout=2) as response:
                if response.status == 200:
                    return response.read()
        except OSError:
            time.sleep(.3)
    raise AssertionError('Server did not become ready: ' + url)


captures = []
class Capture(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers['Content-Length']))
        if self.headers.get('Content-Encoding') == 'gzip':
            body = gzip.decompress(body)
        captures.append({'path': self.path, 'body': base64.b64encode(body).decode(),
                         'key': self.headers.get('X-CORRIDORA-KEY')})
        self.send_response(200)
        self.send_header('Content-Type', 'application/x-protobuf')
        self.send_header('Content-Length', '0')
        self.end_headers()
    def log_message(self, *args):
        pass


run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1',
     '-subj', '/CN=ingest.corridora.test', '-addext', 'subjectAltName=DNS:ingest.corridora.test',
     '-keyout', str(BASE / 'tls.key'), '-out', '/usr/local/share/ca-certificates/corridora-test.crt'])
run(['update-ca-certificates'])
with Path('/etc/hosts').open('a') as output:
    output.write('\n127.0.0.1 ingest.corridora.test\n')
server = ThreadingHTTPServer(('127.0.0.1', 18443), Capture)
context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
context.load_cert_chain('/usr/local/share/ca-certificates/corridora-test.crt', BASE / 'tls.key')
server.socket = context.wrap_socket(server.socket, server_side=True)
threading.Thread(target=server.serve_forever, daemon=True).start()

Path('/srv/node/app.cjs').write_text('''const express=require('express'); const logger=require('pino')(); const winston=require('winston').createLogger({transports:[new (require('winston').transports.Console)()]});
const app=express(); app.get('/work',(_q,r)=>{logger.info({'db.statement':'SQL_MUST_NOT_LEAVE'},'pino request completed');winston.info('winston request completed');r.json({ok:true});});
const s=app.listen(3001,'127.0.0.1'); process.on('SIGTERM',()=>s.close());''')
Path('/srv/python/app.py').write_text('''import logging
from fastapi import FastAPI
app=FastAPI()
@app.get('/work')
def work():
    logging.warning('request completed', extra={'db.statement':'SQL_MUST_NOT_LEAVE'})
    return {'ok':True}
''')
Path('/srv/python/lib').mkdir()
units = {
    # Container root lacks CAP_SYS_PTRACE for another UID's /proc/environ.
    # Root-run fixtures exercise real process-environment preservation without
    # granting the container extra capabilities. Production services need not
    # run as root; Python packages are still installed as the virtualenv owner.
    'node-api.service': {'cmd': ['/usr/local/bin/node', '/srv/node/app.cjs'], 'user': 'root',
                         'cwd': '/srv/node', 'env': {'NODE_OPTIONS': '--max-old-space-size=256'}},
    'python-api.service': {'cmd': ['/srv/python/.venv/bin/python', '-m', 'uvicorn', 'app:app',
                                 '--host', '127.0.0.1', '--port', '8001'], 'user': 'root',
                           'cwd': '/srv/python', 'env': {'PYTHONPATH': '/srv/python/lib'}},
    'apache2.service': {'cmd': ['/usr/sbin/apache2ctl', '-D', 'FOREGROUND'], 'user': 'root', 'cwd': '/'},
    'php8.3-fpm.service': {'cmd': ['/usr/sbin/php-fpm8.3', '--nodaemonize'], 'user': 'root', 'cwd': '/'},
}
(BASE / 'units.json').write_text(json.dumps(units))
for unit, item in units.items():
    Path('/etc/systemd/system', unit).write_text('[Unit]\nDescription=Existing fixture application\n[Service]\nType=simple\nWorkingDirectory=' + item['cwd'] + '\nExecStart=' + ' '.join(item['cmd']) + '\nUser=' + item['user'] + '\n')


def setup(profile, identity, unit, app, extra):
    path = BASE / (identity + '.env')
    config = {'CORRIDORA_OTLP_ENDPOINT': 'https://ingest.corridora.test:18443',
              'CORRIDORA_INGEST_KEY': KEY, 'OTEL_SERVICE_NAME': identity,
              'SYSTEMD_SERVICE': unit, 'APP_DIR': app, 'INTEGRATION_ID': identity,
              'TRACE_SAMPLE_RATIO': '1', **extra}
    contents = ''.join(k + '=' + json.dumps(v) + '\n' for k, v in config.items())
    path.write_text(contents)
    original = path.read_bytes()
    command = ['bash', '/repo/' + profile + '/setup.sh', '--config', str(path)]
    before = Path('/etc/systemd/system', unit + '.d/90-corridora-otel.conf')
    assert not before.exists()
    run(command + ['--dry-run'])
    assert not before.exists(), 'Dry run changed startup configuration'
    run(command)
    assert path.read_bytes() == original, 'Installer overwrote input configuration'
    state_path = Path('/var/lib/corridora-otel', identity, 'installation.json')
    first = json.loads(state_path.read_text())
    run(command)  # Repeat without duplicate preloads, pool directives or SDKs.
    assert json.loads(state_path.read_text()) == first, 'Repeated installation changed managed state'
    assert state_path.stat().st_mode & 0o777 == 0o600
    collector_config = Path('/etc/corridora-otel', identity, 'collector.yaml')
    assert collector_config.stat().st_mode & 0o777 == 0o640
    denied = subprocess.run(['runuser', '-u', 'app', '--', 'cat', str(collector_config)], capture_output=True)
    assert denied.returncode != 0, 'Unrelated user can read the ingest credential'
    if profile != 'wordpress-php-apache':
        assert KEY not in Path('/etc/corridora-otel', identity, 'application.env').read_text()
        fields = dict(line.split('=', 1) for line in run(['systemctl', 'show', unit]).splitlines())
        assert KEY.encode() not in Path('/proc', fields['MainPID'], 'environ').read_bytes()
    original_config = collector_config.read_bytes()
    collector_config.write_bytes(original_config + b'\n# external operator edit\n')
    run(command, expected=1)
    run(command + ['--rollback'], expected=1)
    assert collector_config.read_bytes() == original_config + b'\n# external operator edit\n'
    collector_config.write_bytes(original_config)
    path.write_text(contents.replace('https://ingest.corridora.test:18443', 'http://ingest.corridora.test:18443'))
    run(command, expected=1)
    assert collector_config.read_bytes() == original_config
    path.write_bytes(original)
    run(['systemd-analyze', 'verify', '--man=no', '/etc/systemd/system/corridora-otel-' + identity + '.service', '/etc/systemd/system/' + unit])
    print('PASS:', profile, extra.get('PHP_SAPI', ''), 'server changes, dry run, idempotence and native configuration validation', flush=True)
    return command


run(['systemctl', 'restart', 'node-api.service'])
wait('http://127.0.0.1:3001/work')
node_command = setup('node-express', 'server-node', 'node-api.service', '/srv/node',
                     {'NODE_BINARY': '/usr/local/bin/node', 'NPM_BINARY': '/usr/local/bin/npm'})
wait('http://127.0.0.1:3001/work?secret=QUERY_MUST_NOT_LEAVE')
run(['systemctl', 'restart', 'python-api.service'])
wait('http://127.0.0.1:8001/work')
python_command = setup('python-fastapi', 'server-python', 'python-api.service', '/srv/python',
                       {'PYTHON_BINARY': '/srv/python/.venv/bin/python'})
wait('http://127.0.0.1:8001/work?secret=QUERY_MUST_NOT_LEAVE')

# Existing WordPress and database are prepared before the collection installer.
Path('/run/mysqld').mkdir(exist_ok=True)
run(['chown', 'mysql:mysql', '/run/mysqld'])
database = subprocess.Popen(['mariadbd', '--user=mysql'], stdout=(BASE / 'mysql.log').open('w'), stderr=subprocess.STDOUT)
until = time.monotonic() + 30
while subprocess.run(['mariadb-admin', 'ping'], capture_output=True).returncode:
    assert time.monotonic() < until
    time.sleep(.2)
sql = "CREATE DATABASE wordpress; CREATE USER 'wordpress'@'localhost' IDENTIFIED BY 'fixture-only'; GRANT ALL ON wordpress.* TO 'wordpress'@'localhost';"
run(['mariadb', '-e', sql])
Path('/var/www/wordpress/wp-config.php').write_text("<?php\ndefine('DB_NAME','wordpress');define('DB_USER','wordpress');define('DB_PASSWORD','fixture-only');define('DB_HOST','localhost');define('DB_CHARSET','utf8');$table_prefix='wp_';define('ABSPATH',__DIR__.'/');require_once ABSPATH.'wp-settings.php';")
Path('/var/www/wordpress/fixture-install.php').write_text("<?php\ndefine('WP_INSTALLING',true);$_SERVER['HTTP_HOST']='localhost';$_SERVER['REQUEST_URI']='/';require __DIR__.'/wp-load.php';require __DIR__.'/wp-admin/includes/upgrade.php';add_filter('pre_wp_mail','__return_false');wp_install('Existing site','fixture','admin@example.invalid',false,'','fixture-only');")
run(['php8.3', '/var/www/wordpress/fixture-install.php'])
Path('/var/www/wordpress/fixture-install.php').unlink()
Path('/etc/apache2/sites-enabled/000-default.conf').unlink()
Path('/etc/apache2/sites-enabled/wordpress.conf').write_text('<VirtualHost *:80>\nDocumentRoot /var/www/wordpress\n<Directory /var/www/wordpress>\nRequire all granted\n</Directory>\n</VirtualHost>\n')
run(['systemctl', 'restart', 'apache2.service'])
wait('http://localhost/')
php_base = {'PHP_BINARY': '/usr/bin/php8.3', 'PHP_VERSION': '8.3', 'WEB_GROUP': 'www-data'}
php_command = setup('wordpress-php-apache', 'server-wordpress', 'apache2.service', '/var/www/wordpress', {**php_base, 'PHP_SAPI': 'apache2'})
wait('http://localhost/?rest_route=/')
time.sleep(3)
run(php_command + ['--rollback'])
wait('http://localhost/')
run(['a2dismod', 'php8.3'])
run(['a2enmod', 'proxy_fcgi'])
with Path('/etc/apache2/sites-enabled/wordpress.conf').open('a') as output:
    output.write('<FilesMatch "\\.php$">\nSetHandler "proxy:unix:/run/php/php8.3-fpm.sock|fcgi://localhost"\n</FilesMatch>\n')
run(['systemctl', 'restart', 'php8.3-fpm.service'])
run(['systemctl', 'restart', 'apache2.service'])
wait('http://localhost/')
fpm_command = setup('wordpress-php-apache', 'server-wordpress-fpm', 'apache2.service', '/var/www/wordpress',
                    {**php_base, 'PHP_SAPI': 'fpm', 'PHP_FPM_POOL': 'www', 'PHP_FPM_SERVICE': 'php8.3-fpm.service',
                     'PHP_FPM_BINARY': '/usr/sbin/php-fpm8.3'})
wait('http://localhost/?rest_route=/')
time.sleep(12)  # Allow application metrics and the Collector batch to export.
(BASE / 'captures.json').write_text(json.dumps(captures))
Path('/fixtures/verify_payloads.py').write_text('''import base64,json
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import ExportMetricsServiceRequest
frames=json.load(open('/fixtures/captures.json'));seen={};node_logs=set()
for frame in frames:
 assert frame['key']=='synthetic=key,not-a-real-credential'
 data=base64.b64decode(frame['body'])
 assert b'SQL_MUST_NOT_LEAVE' not in data and b'QUERY_MUST_NOT_LEAVE' not in data
 cls,field={'/v1/traces':(ExportTraceServiceRequest,'resource_spans'),'/v1/logs':(ExportLogsServiceRequest,'resource_logs'),'/v1/metrics':(ExportMetricsServiceRequest,'resource_metrics')}[frame['path']]
 message=cls.FromString(data)
 for resource in getattr(message,field):
  name=next(a.value.string_value for a in resource.resource.attributes if a.key=='service.name')
  seen.setdefault(name,set()).add(frame['path'])
  if name=='server-node' and frame['path']=='/v1/logs':
   for scope in resource.scope_logs:
    for record in scope.log_records:
     node_logs.add(record.body.string_value)
     assert len(record.trace_id)==16 and len(record.span_id)==8,'Missing Node log trace correlation'
for name in ['server-node','server-python']:
 assert seen.get(name)=={'/v1/traces','/v1/logs','/v1/metrics'},(name,seen)
assert {'pino request completed','winston request completed'} <= node_logs,node_logs
for name in ['server-wordpress','server-wordpress-fpm']:
 assert '/v1/traces' in seen.get(name,set()),(name,seen)
print('PASS: actual server telemetry -> Collector -> HTTPS Corridora-format ingestion; exact auth, all expected signals, SQL/query redaction')
''')
print(run(['/srv/python/.venv/bin/python', '/fixtures/verify_payloads.py']), flush=True)
for command in [node_command, python_command, fpm_command]:
    run(command + ['--rollback'])
assert not list(Path('/etc/systemd/system').glob('*.service.d/90-corridora-otel.conf'))
wait('http://127.0.0.1:3001/work')
wait('http://127.0.0.1:8001/work')
wait('http://localhost/')
print('PASS: rollback restores original application startup and leaves all existing applications serving', flush=True)
