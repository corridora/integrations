#!/usr/bin/env python3
"""Install collection for an existing Linux service; never provision an example app."""

import argparse
import base64
import fcntl
import grp
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import pwd
import re
import shlex
import shutil
import socket
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, build_opener, urlopen


ROOT = Path(__file__).resolve().parents[1]
PROFILES = {"node-express": 14318, "python-fastapi": 15318, "wordpress-php-apache": 16318}
KEYS = {
    "CORRIDORA_OTLP_ENDPOINT", "CORRIDORA_INGEST_KEY", "OTEL_SERVICE_NAME",
    "OTEL_RESOURCE_ATTRIBUTES", "SYSTEMD_SERVICE", "APP_DIR", "INTEGRATION_ID",
    "COLLECTOR_PORT", "TRACE_SAMPLE_RATIO", "NODE_BINARY", "NPM_BINARY",
    "PYTHON_BINARY", "PHP_BINARY", "PHP_VERSION", "PHP_SAPI", "PHP_FPM_POOL",
    "PHP_FPM_BINARY", "PHP_FPM_SERVICE", "WEB_GROUP", "PHP_EXISTING_PREPEND_FILE",
}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def config_file(path):
    require(path.is_file(), "Copy env.example to a private configuration file and pass --config PATH")
    values = {}
    for number, line in enumerate(path.read_text().splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        require("=" in line, f"Invalid configuration line {number}")
        key, raw = line.split("=", 1)
        key = key.strip()
        require(key in KEYS, f"Unknown configuration name on line {number}")
        words = shlex.split(raw, comments=True)
        require(len(words) <= 1, f"Quote values containing spaces on line {number}")
        values[key] = words[0] if words else ""
    values.update({key: os.environ[key] for key in KEYS if key in os.environ})
    require(all(not any(c in value for c in "\r\n\0") for value in values.values()),
            "Configuration values must not contain line breaks or NUL")
    return values


def snapshot(path):
    if path.is_symlink():
        return {"link": os.readlink(path)}
    if not path.exists():
        return None
    require(path.is_file(), f"Expected a file: {path}")
    info = path.stat()
    return {"data": base64.b64encode(path.read_bytes()).decode(), "mode": stat.S_IMODE(info.st_mode),
            "uid": info.st_uid, "gid": info.st_gid}


def replace(path, data, mode=0o600, uid=0, gid=0):
    require(not any(p.is_symlink() for p in path.parents), f"Refusing a symlink directory: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".corridora-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(data)
            os.fchmod(output.fileno(), mode)
            os.fchown(output.fileno(), uid, gid)
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def restore(files):
    for name, before in reversed(list(files.items())):
        path = Path(name)
        if before is None:
            path.unlink(missing_ok=True)
        elif "link" in before:
            path.unlink(missing_ok=True)
            path.symlink_to(before["link"])
        else:
            replace(path, base64.b64decode(before["data"]), before["mode"], before["uid"], before["gid"])


class Installer:
    def __init__(self, profile, values):
        self.profile, self.c = profile, values
        self.unit = values.get("SYSTEMD_SERVICE", "")
        require(re.fullmatch(r"[A-Za-z0-9_@.-]+\.service", self.unit) and ".." not in self.unit,
                "Set SYSTEMD_SERVICE to an existing service unit name")
        self.id = values.get("INTEGRATION_ID") or profile + "-" + self.unit.removesuffix(".service")
        require(re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", self.id), "Use a simple INTEGRATION_ID (letters, digits, _ or -)")
        self.app = Path(values.get("APP_DIR", ""))
        require(self.app.is_absolute() and self.app.is_dir(), "APP_DIR must name the existing application directory")
        self.managed = Path("/opt/corridora-otel") / self.id
        self.etc = Path("/etc/corridora-otel") / self.id
        self.state_dir = Path("/var/lib/corridora-otel") / self.id
        self.state_path = self.state_dir / "installation.json"
        self.state = json.loads(self.state_path.read_text()) if self.state_path.is_file() else {"files": {}, "installed": {}}
        identity = {"profile": profile, "unit": self.unit, "app": str(self.app)}
        require(not self.state_path.exists() or self.state.get("identity") == identity,
                "INTEGRATION_ID already belongs to another application or profile")
        self.state["identity"] = identity
        self.changed = {}
        self.collector_unit = "corridora-otel-" + self.id + ".service"
        self.port = int(values.get("COLLECTOR_PORT") or PROFILES[profile])
        require(1024 <= self.port < 65535, "COLLECTOR_PORT must be between 1024 and 65534")
        self.key = values.get("CORRIDORA_INGEST_KEY", "")
        self.endpoint = values.get("CORRIDORA_OTLP_ENDPOINT", "")
        self.runtime_env = {}
        self.physical_agent = ROOT / profile / "agent"
        self.app_restarted = False
        self.fpm_restarted = False

    def run(self, args, *, env=None, cwd=None):
        clean = {key: value for key, value in os.environ.items()
                 if not key.startswith(("CORRIDORA_", "OTEL_")) and key not in ("NODE_OPTIONS", "PYTHONPATH")}
        if env:
            clean.update(env)
        result = subprocess.run([str(a) for a in args], cwd=cwd, env=clean, capture_output=True, text=True)
        if result.returncode:
            detail = (result.stderr or result.stdout)[-1500:]
            if self.key:
                detail = detail.replace(self.key, "[redacted]")
            raise RuntimeError(f"{Path(str(args[0])).name} failed: {detail.strip()}")
        return result.stdout.strip()

    def service(self, unit):
        result = self.run(["systemctl", "show", unit, "--property=LoadState,MainPID,ExecStart,User,Group"])
        fields = dict(line.split("=", 1) for line in result.splitlines() if "=" in line)
        require(fields.get("LoadState") == "loaded", f"Service does not exist: {unit}")
        return fields

    def run_python(self, args):
        command = [self.python, *args]
        if self.python_account.pw_uid:
            command = ["runuser", "--user", self.python_account.pw_name, "--", *command]
        return self.run(command, cwd=self.managed if self.managed.exists() else Path("/"))

    def preflight(self):
        require(sys.platform == "linux", "Server setup requires Linux with systemd")
        require(os.geteuid() == 0, "Run server setup as root (including --dry-run)")
        require(shutil.which("systemctl"), "systemctl is required")
        url = urlsplit(self.endpoint)
        require(url.scheme == "https" and url.hostname and not url.username and not url.password
                and not url.query and not url.fragment and not re.search(r"/v1/(traces|metrics|logs)/?$", url.path),
                "CORRIDORA_OTLP_ENDPOINT must be the HTTPS Corridora ingest base URL")
        require(self.key and not self.key.startswith(("YOUR_", "REPLACE_")), "Load a real CORRIDORA_INGEST_KEY")
        require(self.c.get("OTEL_SERVICE_NAME", "").strip(), "Set OTEL_SERVICE_NAME")
        ratio = float(self.c.get("TRACE_SAMPLE_RATIO") or "0.1")
        require(math.isfinite(ratio) and 0 <= ratio <= 1, "TRACE_SAMPLE_RATIO must be between 0 and 1")
        unit = self.service(self.unit)
        pid = int(unit.get("MainPID") or "0")
        require(pid > 0, f"Start the existing service before setup: {self.unit}")
        raw = Path(f"/proc/{pid}/environ").read_bytes()
        self.app_account = pwd.getpwuid(Path(f"/proc/{pid}").stat().st_uid)
        self.runtime_env = {}
        for item in raw.split(b"\0"):
            name, separator, value = item.partition(b"=")
            if separator and name in (b"NODE_OPTIONS", b"PYTHONPATH"):
                self.runtime_env[name.decode()] = value.decode()
        require(not re.search(r"opentelemetry|--preload", unit.get("ExecStart", ""), re.I),
                "Existing telemetry startup or pre-fork preload detected; extend that configuration instead")
        if not self.state_path.exists():
            for port in (self.port, self.port + 1):
                with socket.socket() as sock:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    try:
                        sock.bind(("127.0.0.1", port))
                    except OSError:
                        raise RuntimeError("Choose a free COLLECTOR_PORT and the following health port") from None
        if self.profile == "node-express":
            self.node = self.c.get("NODE_BINARY") or shutil.which("node")
            self.npm = self.c.get("NPM_BINARY") or shutil.which("npm")
            require(self.node and self.npm, "Set the existing service's NODE_BINARY and NPM_BINARY")
            for executable in (self.node, self.npm):
                resolved = Path(executable).resolve()
                require(all(p.stat().st_uid == 0 and not p.stat().st_mode & 0o022
                            for p in (resolved, *resolved.parents)),
                        "Use root-managed Node and npm executables for privileged collection setup")
            require(int(self.run([self.node, "-p", 'process.versions.node.split(".")[0]'])) >= 24,
                    "This Node.js recipe requires Node.js 24 or later")
            package = json.loads((self.app / "package.json").read_text())
            require(package.get("type") != "module", "This installer supports CommonJS; configure ESM loading explicitly")
            existing = {**package.get("dependencies", {}), **package.get("devDependencies", {})}
            require("express" in existing, "APP_DIR must name the existing Express application")
            require(not any(name.startswith("@opentelemetry/sdk") for name in existing),
                    "The app already declares an OTel SDK; configure its Corridora exporter instead")
            options = self.runtime_env.get("NODE_OPTIONS", "")
            require(not re.search(r"opentelemetry|instrumentation", options.replace(str(self.managed), ""), re.I),
                    "An existing Node telemetry preload must be reused, not duplicated")
        elif self.profile == "python-fastapi":
            self.python = self.c.get("PYTHON_BINARY", "")
            require(Path(self.python).is_absolute(), "Set PYTHON_BINARY to the existing application's virtualenv interpreter")
            venv = Path(self.python).parent.parent
            self.python_account = pwd.getpwuid(venv.stat().st_uid)
            if self.python_account.pw_uid == 0:
                require(all(p.stat().st_uid == 0 and not p.stat().st_mode & 0o022 for p in (venv, *venv.parents)),
                        "A root-managed virtualenv must have root-managed parent directories")
            site_dirs = list(Path(self.python).parent.parent.glob("lib/python*/site-packages"))
            custom_dirs = [self.app, *site_dirs, *[Path(p) for p in self.runtime_env.get("PYTHONPATH", "").split(":") if p]]
            require(not any((p / "sitecustomize.py").is_file() and p != self.managed / "agent" for p in custom_dirs),
                    "Existing sitecustomize must be integrated manually; it will not be replaced")
            require(self.state_path.exists() or not any((p / "opentelemetry/sdk").is_dir() for p in site_dirs),
                    "An existing Python SDK must be configured rather than duplicated")
            info = json.loads(self.run_python(["-c", '''import sys,json,importlib.util,importlib.metadata as m
print(json.dumps({'venv':sys.prefix!=sys.base_prefix,'base':sys.base_prefix,'fastapi':m.version('fastapi'),'uvicorn':m.version('uvicorn'),'sdk':bool(importlib.util.find_spec('opentelemetry.sdk')) if importlib.util.find_spec('opentelemetry') else False,'site':getattr(importlib.util.find_spec('sitecustomize'),'origin',None)}))''']))
            require(info["venv"], "PYTHON_BINARY must use the application's existing virtual environment")
            fastapi = tuple(int(p) for p in info["fastapi"].split(".")[:2])
            require((0, 92) <= fastapi < (1, 0), "The pinned instrumentation supports FastAPI >=0.92,<1")
            require(not info["sdk"] or self.state_path.exists(), "An existing Python SDK must be configured rather than duplicated")
            self.system_site = ""
            if info["site"]:
                site = Path(info["site"]).resolve()
                standard = Path(info["base"]) / "lib" / ("python" + self.run_python(["-c", "import sys;print('.'.join(map(str,sys.version_info[:2])))"]))
                require(Path(info["site"]).parent == standard and all(p.stat().st_uid == 0 and not p.stat().st_mode & 0o022 for p in (site, *site.parents)),
                        "Existing custom sitecustomize must be integrated manually; it will not be replaced")
                self.system_site = str(site)
            require("uvicorn" in unit.get("ExecStart", "").lower(), "This Python recipe targets an existing Uvicorn systemd service")
        else:
            self.php_preflight()

    def remember(self, path, allow_existing=False):
        name = str(path)
        now = snapshot(path)
        if name in self.state["installed"]:
            require(now == self.state["installed"][name], f"Managed file changed outside setup; reconcile it first: {path}")
        else:
            require(now is None or allow_existing, f"Refusing to overwrite an unmanaged file: {path}")
        if name not in self.changed:
            self.changed[name] = now
            self.state["files"].setdefault(name, now)

    def write(self, path, content, mode=0o600, gid=0, allow_existing=False):
        self.remember(path, allow_existing)
        replace(path, content.encode() if isinstance(content, str) else content, mode, gid=gid)
        self.state["installed"][str(path)] = snapshot(path)

    def link(self, path, target):
        self.remember(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.unlink(missing_ok=True)
        path.symlink_to(target)
        self.state["installed"][str(path)] = snapshot(path)

    def collector_binary(self):
        release = json.loads((ROOT / "lib/collector-releases.json").read_text())
        arch = {"x86_64": "amd64", "aarch64": "arm64"}.get(platform.machine())
        require(arch, "Collector installation supports Linux amd64 and arm64")
        version = release["version"]
        binary = Path("/opt/corridora-otel/bin") / ("otelcol-contrib-" + version)
        if binary.is_file():
            require(binary.stat().st_uid == 0 and not binary.stat().st_mode & 0o022,
                    "Existing Collector binary must be root-owned and not writable by other users")
            return binary
        url = ("https://github.com/open-telemetry/opentelemetry-collector-releases/releases/download/v"
               + version + "/otelcol-contrib_" + version + "_linux_" + arch + ".tar.gz")
        with tempfile.TemporaryDirectory(prefix="corridora-collector-") as temporary:
            archive = Path(temporary) / "collector.tar.gz"
            with urlopen(url, timeout=60) as response, archive.open("wb") as output:
                shutil.copyfileobj(response, output)
            require(hashlib.sha256(archive.read_bytes()).hexdigest() == release["linux_" + arch],
                    "Collector release checksum mismatch")
            with tarfile.open(archive) as bundle:
                member = next(m for m in bundle if m.name in ("otelcol-contrib", "./otelcol-contrib"))
                require(member.isfile(), "Unexpected Collector release entry")
                replace(binary, bundle.extractfile(member).read(), 0o755)
        return binary

    def collector(self):
        binary = self.collector_binary()
        try:
            account = pwd.getpwnam("corridora-otel")
        except KeyError:
            self.run(["useradd", "--system", "--user-group", "--no-create-home", "--shell", "/usr/sbin/nologin", "corridora-otel"])
            account = pwd.getpwnam("corridora-otel")
        queue = self.state_dir / "queue"
        queue.mkdir(parents=True, exist_ok=True)
        os.chown(queue, account.pw_uid, account.pw_gid)
        os.chmod(queue, 0o700)
        # YAML accepts JSON quoted strings. The key is stored literally, never
        # interpolated into shell commands or an application's environment.
        endpoint, key = json.dumps(self.endpoint), json.dumps(self.key)
        config = f'''receivers:
  otlp:
    protocols:
      http:
        endpoint: 127.0.0.1:{self.port}
extensions:
  health_check:
    endpoint: 127.0.0.1:{self.port + 1}
  file_storage:
    directory: {queue}
processors:
  memory_limiter:
    check_interval: 1s
    limit_mib: 128
    spike_limit_mib: 32
  attributes/redact:
    actions:
      - {{key: db.statement, action: delete}}
      - {{key: db.query.text, action: delete}}
      - {{key: http.url, action: delete}}
      - {{key: url.full, action: delete}}
      - {{key: http.target, action: delete}}
      - {{key: url.query, action: delete}}
  batch:
    timeout: 1s
exporters:
  otlp_http/corridora:
    endpoint: {endpoint}
    headers:
      X-CORRIDORA-KEY: {key}
    sending_queue:
      storage: file_storage
    retry_on_failure:
      enabled: true
service:
  extensions: [health_check, file_storage]
  telemetry:
    metrics:
      level: none
  pipelines:
    traces:
      receivers: [otlp]
      processors: [memory_limiter, attributes/redact, batch]
      exporters: [otlp_http/corridora]
    logs:
      receivers: [otlp]
      processors: [memory_limiter, attributes/redact, batch]
      exporters: [otlp_http/corridora]
    metrics:
      receivers: [otlp]
      processors: [memory_limiter, batch]
      exporters: [otlp_http/corridora]
'''
        self.etc.mkdir(parents=True, exist_ok=True)
        os.chmod(self.etc, 0o750)
        os.chown(self.etc, 0, account.pw_gid)
        self.write(self.etc / "collector.yaml", config, 0o640, account.pw_gid)
        self.run([binary, "validate", "--config=" + str(self.etc / "collector.yaml")])
        self.write(Path("/etc/systemd/system") / self.collector_unit, f'''[Unit]
Description=Corridora collection for {self.id}
Wants=network-online.target
After=network-online.target
[Service]
Type=simple
User=corridora-otel
Group=corridora-otel
ExecStart={binary} --config={self.etc}/collector.yaml
Restart=on-failure
RestartSec=3
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
PrivateTmp=true
ReadWritePaths={queue}
[Install]
WantedBy=multi-user.target
''', 0o644)

    def environment(self):
        return {
            "OTEL_SERVICE_NAME": self.c["OTEL_SERVICE_NAME"],
            "OTEL_RESOURCE_ATTRIBUTES": self.c.get("OTEL_RESOURCE_ATTRIBUTES", "deployment.environment.name=production"),
            "OTEL_EXPORTER_OTLP_ENDPOINT": f"http://127.0.0.1:{self.port}",
            "OTEL_EXPORTER_OTLP_PROTOCOL": "http/json" if self.profile == "node-express" else "http/protobuf",
            # Python's pinned exporter takes seconds; Node/PHP take milliseconds.
            "OTEL_EXPORTER_OTLP_HEADERS": "", "OTEL_EXPORTER_OTLP_TIMEOUT": "5" if self.profile == "python-fastapi" else "5000",
            "OTEL_TRACES_EXPORTER": "otlp", "OTEL_METRICS_EXPORTER": "otlp", "OTEL_LOGS_EXPORTER": "otlp",
            "OTEL_SDK_DISABLED": "false", "OTEL_PROPAGATORS": "tracecontext,baggage",
            "OTEL_TRACES_SAMPLER": "parentbased_traceidratio",
            "OTEL_TRACES_SAMPLER_ARG": self.c.get("TRACE_SAMPLE_RATIO") or "0.1",
            "OTEL_METRIC_EXPORT_INTERVAL": "10000",
        }

    def agent(self):
        destination = self.managed / "agent"
        changed = any(not (destination / p.name).is_file() or (destination / p.name).read_bytes() != p.read_bytes()
                      for p in self.physical_agent.iterdir() if p.is_file())
        for source in self.physical_agent.iterdir():
            if source.is_file():
                self.write(destination / source.name, source.read_bytes(), 0o644)
        env = self.environment()
        if self.profile == "node-express":
            if changed or not (destination / "node_modules").is_dir():
                self.run([self.npm, "ci", "--prefix", destination, "--ignore-scripts", "--no-audit", "--no-fund"],
                         env={"PATH": str(Path(self.node).parent) + ":" + os.environ.get("PATH", "")})
            preload = str(destination / "preload.cjs")
            base = self.runtime_env.get("NODE_OPTIONS", "").replace("--require=" + preload, "").strip()
            env["NODE_OPTIONS"] = (base + " --require=" + preload).strip()
        else:
            # Constrain every installed distribution: collection may add SDK
            # dependencies, but must not upgrade/downgrade application packages.
            constraint_path = self.state_dir / "application-constraints.txt"
            if not constraint_path.exists():
                constraints = self.run_python(["-c", '''import importlib.metadata as m
print('\\n'.join(sorted(d.metadata['Name']+'=='+d.version for d in m.distributions() if d.metadata.get('Name'))))'''])
                self.write(constraint_path, constraints + "\n", 0o644)
            else:
                require(snapshot(constraint_path) == self.state["installed"].get(str(constraint_path)),
                        "Saved application constraints changed; reconcile before installing")
            if changed or not self.state_path.exists():
                args = ["-m", "pip", "install", "--constraint", self.state_dir / "application-constraints.txt",
                        "--requirement", destination / "requirements.txt", "--disable-pip-version-check"]
                self.run_python(args + ["--dry-run"])
                self.run_python(args)
                self.run_python(["-m", "pip", "check"])
            previous = [p for p in self.runtime_env.get("PYTHONPATH", "").split(":") if p and p != str(destination)]
            env["PYTHONPATH"] = ":".join([str(destination), *previous])
            env["CORRIDORA_PYTHON_SYSTEM_SITECUSTOMIZE"] = self.system_site
            env["OTEL_PYTHON_LOGGING_AUTO_INSTRUMENTATION_ENABLED"] = "true"
        self.write(self.etc / "application.env", "".join(name + "=" + json.dumps(value, ensure_ascii=False) + "\n" for name, value in env.items()))
        unsets = ["OTEL_CONFIG_FILE", "OTEL_EXPERIMENTAL_CONFIG_FILE", "OTEL_PYTHON_DISTRO", "OTEL_PYTHON_CONFIGURATOR"]
        unsets += ["OTEL_EXPORTER_OTLP_" + signal + "_" + option for signal in ("TRACES", "LOGS", "METRICS")
                   for option in ("ENDPOINT", "HEADERS", "PROTOCOL", "TIMEOUT")]
        self.write(Path("/etc/systemd/system") / (self.unit + ".d/90-corridora-otel.conf"),
                   "[Service]\nEnvironmentFile=" + str(self.etc / "application.env") + "\nUnsetEnvironment=" + " ".join(unsets) + "\n", 0o644)

    def php_preflight(self):
        try:
            grp.getgrnam(self.c.get("WEB_GROUP", "www-data"))
        except KeyError:
            raise RuntimeError("WEB_GROUP must name the existing web worker group") from None
        self.php = self.c.get("PHP_BINARY", "/usr/bin/php8.3")
        self.version = self.c.get("PHP_VERSION", "8.3")
        self.sapi = self.c.get("PHP_SAPI", "apache2")
        require(re.fullmatch(r"8\.[345]", self.version) and self.sapi in ("apache2", "fpm"), "Choose PHP 8.3–8.5 and PHP_SAPI=apache2 or fpm")
        require((self.app / "wp-includes/version.php").is_file(), "APP_DIR must contain the existing WordPress installation")
        actual = self.run([self.php, "-r", 'echo PHP_MAJOR_VERSION.".".PHP_MINOR_VERSION;'])
        require(actual == self.version, "PHP_BINARY and PHP_VERSION must select the same installed runtime")
        self.run(["apache2ctl", "configtest"])
        self.php_dir = Path("/etc/php") / self.version
        require((self.php_dir / self.sapi / "conf.d").is_dir(), "The selected Debian/Ubuntu web PHP configuration is missing")
        if self.sapi == "apache2":
            self.run(["a2query", "-m", "php" + self.version])
        else:
            self.fpm = self.c.get("PHP_FPM_BINARY", "/usr/sbin/php-fpm" + self.version)
            self.fpm_unit = self.c.get("PHP_FPM_SERVICE", "php" + self.version + "-fpm.service")
            require(re.fullmatch(r"[A-Za-z0-9_@.-]+\.service", self.fpm_unit) and ".." not in self.fpm_unit, "Invalid PHP_FPM_SERVICE")
            self.service(self.fpm_unit)
            self.pool = self.c.get("PHP_FPM_POOL", "")
            require(re.fullmatch(r"[A-Za-z0-9_-]+", self.pool), "Set PHP_FPM_POOL to the existing pool name")
            pools = list((self.php_dir / "fpm/pool.d").glob("*.conf"))
            require(any(re.search(r"(?m)^\[" + re.escape(self.pool) + r"\]\s*$", p.read_text()) for p in pools), "The specified FPM pool does not exist")
            self.run([self.fpm, "-t"])
        previous = self.c.get("PHP_EXISTING_PREPEND_FILE", "")
        if previous:
            require(Path(previous).is_absolute() and Path(previous).is_file(), "PHP_EXISTING_PREPEND_FILE must name an existing file")
        candidates = [self.php_dir / self.sapi / "php.ini", self.app / ".htaccess", self.app / ".user.ini"]
        candidates += list((self.php_dir / self.sapi / "conf.d").glob("*.ini"))
        candidates += list(Path("/etc/apache2/sites-enabled").glob("*"))
        if self.sapi == "fpm":
            candidates += pools
        for path in candidates:
            if not path.is_file():
                continue
            for line in path.read_text().splitlines():
                if line.lstrip().startswith(("#", ";")) or "auto_prepend_file" not in line:
                    continue
                if str(self.managed) in line:
                    continue
                value = re.split(r"auto_prepend_file\]?\s*(?:=|\s)\s*", line, maxsplit=1)[-1].strip().strip('"\'')
                require(value in ("", "none", previous), "Existing PHP prepend detected; provide its exact PHP_EXISTING_PREPEND_FILE to preserve it")

    def php_agent(self):
        # Native extension installation is scoped to the selected PHP version.
        loaded = self.run([self.php, "-r", 'echo phpversion("opentelemetry") ?: "";'])
        if not loaded:
            compiled = self.run([self.php, "-r", 'echo ini_get("extension_dir");'])
            candidate = Path(compiled) / "opentelemetry.so"
            if candidate.is_file():
                version = self.run([self.php, "-d", "extension=" + str(candidate), "-r", 'echo phpversion("opentelemetry");'])
                require(version == "1.5.0", "An existing native extension must be upgraded deliberately to the tested 1.5.0")
        if not loaded and not candidate.is_file():
            require(self.run(["php", "-r", 'echo PHP_MAJOR_VERSION.".".PHP_MINOR_VERSION;']) == self.version,
                    "Install the matching OTel extension manually when the default PHP differs from the web runtime")
            self.run(["apt-get", "update"])
            self.run(["apt-get", "install", "-y", "--no-install-recommends", "php" + self.version + "-dev", "php" + self.version + "-curl", "php-pear", "build-essential", "autoconf", "composer", "unzip"])
            self.run(["pecl", "install", "opentelemetry-1.5.0"])
        if loaded:
            require(loaded == "1.5.0", "The tested PHP extension is 1.5.0; do not silently replace a shared extension version")
        ini = self.php_dir / "mods-available/opentelemetry.ini"
        if not ini.exists():
            replace(ini, b"extension=opentelemetry.so\n", 0o644)
        self.run(["phpenmod", "-v", self.version, "-s", self.sapi, "opentelemetry"])
        composer = shutil.which("composer")
        if not composer:
            self.run(["apt-get", "update"])
            self.run(["apt-get", "install", "-y", "--no-install-recommends", "composer"])
            composer = shutil.which("composer")
        require(composer, "Composer 2 is required on the server")
        if not shutil.which("unzip") and self.run([self.php, "-r", "echo extension_loaded('zip') ? 'yes' : 'no';"]) != "yes":
            self.run(["apt-get", "update"])
            self.run(["apt-get", "install", "-y", "--no-install-recommends", "unzip"])
        destination = self.managed / "agent"
        for source in self.physical_agent.iterdir():
            if source.is_file():
                content = source.read_text().replace("__SETTINGS_FILE__", str(self.etc / "php.json"))
                self.write(destination / source.name, content, 0o644)
        php_command = [self.php] if loaded else [self.php, "-d", "extension=opentelemetry.so"]
        self.run([*php_command, composer, "install", "--working-dir=" + str(destination),
                  "--no-dev", "--no-interaction", "--prefer-dist", "--no-scripts"], env={"COMPOSER_ALLOW_SUPERUSER": "1"})
        self.run([self.php, "-l", destination / "bootstrap.php"])
        env = self.environment()
        env.update(OTEL_PHP_AUTOLOAD_ENABLED="true", OTEL_METRICS_EXPORTER="none", OTEL_LOGS_EXPORTER="none")
        for signal in ("TRACES", "METRICS", "LOGS"):
            for option in ("ENDPOINT", "HEADERS", "PROTOCOL", "TIMEOUT"):
                env["OTEL_EXPORTER_OTLP_" + signal + "_" + option] = env.get("OTEL_EXPORTER_OTLP_" + option, "")
        # Signal-specific endpoints require their complete path.
        for signal in ("TRACES", "METRICS", "LOGS"):
            env["OTEL_EXPORTER_OTLP_" + signal + "_ENDPOINT"] = env["OTEL_EXPORTER_OTLP_ENDPOINT"] + "/v1/" + signal.lower()
        settings = {"environment": env, "autoload": str(destination / "vendor/autoload.php"),
                    "previous_prepend": self.c.get("PHP_EXISTING_PREPEND_FILE", "")}
        web_gid = grp.getgrnam(self.c.get("WEB_GROUP", "www-data")).gr_gid
        self.write(self.etc / "php.json", json.dumps(settings, indent=2) + "\n", 0o640, web_gid)
        # Only the non-secret PHP settings need to be readable by the web group.
        os.chmod(self.etc, 0o755)
        if self.sapi == "apache2":
            path = Path("/etc/apache2/conf-available") / ("corridora-otel-" + self.id + ".conf")
            require('"' not in str(self.app) and "\n" not in str(self.app), "Unsupported Apache directory path")
            self.write(path, f'<Directory "{self.app}">\n    php_admin_value auto_prepend_file "{destination}/bootstrap.php"\n</Directory>\n', 0o644)
            self.link(Path("/etc/apache2/conf-enabled") / path.name, path)
        else:
            path = self.php_dir / "fpm/pool.d" / ("zz-corridora-otel-" + self.id + ".conf")
            self.write(path, f'[{self.pool}]\nphp_admin_value[auto_prepend_file] = {destination}/bootstrap.php\n', 0o644)

    def validate_web(self):
        if self.profile == "wordpress-php-apache":
            self.run(["apache2ctl", "configtest"])
            if self.sapi == "fpm":
                self.run([self.fpm, "-t"])

    def apply(self):
        self.state_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self.state_dir, 0o711)
        lock = (self.state_dir / "setup.lock").open("a")
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            for name, installed in self.state["installed"].items():
                require(snapshot(Path(name)) == installed,
                        f"Managed file changed outside setup; reconcile it first: {name}")
            self.collector()
            if self.profile == "wordpress-php-apache":
                self.php_agent()
            else:
                self.agent()
            self.validate_web()
            self.run(["systemctl", "daemon-reload"])
            self.run(["systemctl", "enable", "--now", self.collector_unit])
            self.run(["systemctl", "restart", self.collector_unit])
            deadline = time.monotonic() + 30
            while True:
                try:
                    with build_opener(ProxyHandler({})).open(f"http://127.0.0.1:{self.port + 1}/", timeout=1) as response:
                        require(response.status == 200, "Collector health check failed")
                    break
                except OSError:
                    require(time.monotonic() < deadline, "Collector did not become healthy; app was not restarted")
                    time.sleep(0.3)
            if self.profile == "wordpress-php-apache" and self.sapi == "fpm":
                self.fpm_restarted = True
                self.run(["systemctl", "restart", self.fpm_unit])
            self.app_restarted = True
            self.run(["systemctl", "restart", self.unit])
            self.run(["systemctl", "is-active", "--quiet", self.unit])
            replace(self.state_path, (json.dumps(self.state, indent=2) + "\n").encode())
        except BaseException:
            collector_path = str(Path("/etc/systemd/system") / self.collector_unit)
            if collector_path in self.changed and not self.state_path.exists():
                try:
                    self.run(["systemctl", "disable", "--now", self.collector_unit])
                except RuntimeError:
                    pass
            restore(self.changed)
            if self.changed:
                self.run(["systemctl", "daemon-reload"])
            if collector_path in self.changed and self.state_path.exists():
                self.run(["systemctl", "restart", self.collector_unit])
            if self.fpm_restarted:
                self.run(["systemctl", "restart", self.fpm_unit])
            if self.app_restarted:
                self.run(["systemctl", "restart", self.unit])
            raise
        finally:
            lock.close()

    def rollback(self):
        require(self.state_path.is_file(), "No completed collection installation exists for this ID")
        for name, installed in self.state["installed"].items():
            require(snapshot(Path(name)) == installed,
                    f"Managed file changed outside setup; reconcile before rollback: {name}")
        self.run(["systemctl", "disable", "--now", self.collector_unit])
        restore(self.state["files"])
        self.run(["systemctl", "daemon-reload"])
        self.run(["systemctl", "restart", self.unit])
        if self.profile == "wordpress-php-apache" and self.c.get("PHP_SAPI") == "fpm":
            self.run(["systemctl", "restart", self.c.get("PHP_FPM_SERVICE", "php" + self.c.get("PHP_VERSION", "8.3") + "-fpm.service")])
        self.state_path.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=PROFILES)
    parser.add_argument("--config", type=Path, default=Path(".env"), help="Server settings; values are not executed as shell code")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--dry-run", action="store_true", help="Inspect the existing server and print the plan without changing it")
    modes.add_argument("--rollback", action="store_true", help="Restore saved startup configuration; installed packages remain")
    args = parser.parse_args()
    try:
        installer = Installer(args.profile, config_file(args.config))
        if args.rollback:
            require(sys.platform == "linux" and os.geteuid() == 0, "Rollback requires root on Linux")
            installer.rollback()
            print("Collection startup configuration restored; installed dependencies remain.")
            return
        installer.preflight()
        if args.dry_run:
            print(f"Would install collection for existing {installer.unit} ({installer.app}).")
            print(f"Would forward OTLP only to {installer.endpoint}; ingest key is not displayed.")
            print(f"Would configure {installer.collector_unit} and restart the named application service.")
            return
        installer.apply()
        print(f"Collection configured for {installer.unit}; destination: {installer.endpoint}.")
        print(f"Verify service {installer.c['OTEL_SERVICE_NAME']} in Corridora; setup alone does not prove remote storage.")
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        message = str(error)
        key = os.environ.get("CORRIDORA_INGEST_KEY", "")
        if key:
            message = message.replace(key, "[redacted]")
        parser.exit(1, "Collection setup failed: " + message + "\n")


if __name__ == "__main__":
    main()
