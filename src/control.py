#!/usr/bin/python3
"""Local-only macOS startup item dashboard.

The program binds to loopback, serves a small HTML application, and changes
only launchd jobs found in the three non-Apple launchd directories. Modern
Background Task Management records are shown read-only because macOS exposes
no supported API for one app to toggle another app's login item.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import plistlib
import re
import secrets
import shlex
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

APP_ID = "local.startup-control"
APP_VERSION = "1.0.0"
DEFAULT_PORT = 47821
LOOPBACK = "127.0.0.1"
HOME = Path.home()
UID = os.getuid()
RESOURCE_DIR = Path(__file__).resolve().parent
STATIC_DIR = RESOURCE_DIR / "static"
LAUNCHCTL = "/bin/launchctl"
OSASCRIPT = "/usr/bin/osascript"
SFLTOOL = "/usr/bin/sfltool"

PLIST_DIRS: Tuple[Tuple[Path, str, str, bool, str], ...] = (
    (HOME / "Library/LaunchAgents", f"gui/{UID}", "当前用户", False, "personal"),
    (Path("/Library/LaunchAgents"), f"gui/{UID}", "所有用户", False, "third_party"),
    (Path("/Library/LaunchDaemons"), "system", "开机", True, "system_service"),
)
ALLOWED_PLIST_ROOTS = tuple(str(root.resolve()) for root, *_ in PLIST_DIRS)

# Keep the public release independent of the maintainer's installed apps.
# Unknown services are displayed by their launchd label.
FRIENDLY: Dict[str, str] = {}

BTM_TYPES = {
    "app": ("app", "登录时打开的应用"),
    "agent": ("service", "用户后台服务"),
    "daemon": ("service", "系统后台服务"),
    "login item": ("login_item", "登录项"),
    "background tasks": ("background", "后台任务"),
}


def run(argv: List[str], timeout: float = 15.0) -> subprocess.CompletedProcess:
    return subprocess.run(
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        errors="replace",
        timeout=timeout,
    )


def safe_message(value: str, limit: int = 400) -> str:
    value = value.replace(str(HOME), "~").strip()
    value = re.sub(r"(?i)(token|password|secret|key)=([^\s]+)", r"\1=[redacted]", value)
    return value[:limit]


def short_path(value: str) -> str:
    if not value:
        return ""
    return value.replace(str(HOME), "~")


def parse_disabled(domain: str) -> Dict[str, str]:
    proc = run([LAUNCHCTL, "print-disabled", domain])
    if proc.returncode != 0:
        return {}
    return {
        label: state
        for label, state in re.findall(r'"([^"]+)"\s*=>\s*(disabled|enabled)', proc.stdout)
    }


def launch_state(domain: str, label: str) -> Tuple[bool, str]:
    proc = run([LAUNCHCTL, "print", f"{domain}/{label}"], timeout=5)
    if proc.returncode != 0:
        return False, "not_loaded"
    match = re.search(r"^\s*state\s*=\s*(.+?)\s*$", proc.stdout, re.MULTILINE)
    if match:
        state = match.group(1).strip().lower()
        if state in {"running", "spawn scheduled", "waiting", "not running", "exited"}:
            return True, state
    return True, "loaded"


def classify(label: str, program: str, root_kind: str) -> Tuple[str, str]:
    lowered = f"{label} {program}".lower()
    if root_kind == "system_service":
        return "系统服务", "会影响所有用户；切换时 macOS 会要求管理员授权。"
    if any(word in lowered for word in ("updater", "update", "steamclean")):
        return "更新与维护", "负责应用更新或清理，通常按需唤醒。"
    if root_kind == "third_party":
        return "第三方服务", "由第三方应用安装到所有用户范围。"
    if label.startswith(("com.local.", "local.")):
        return "本地服务", "由本地配置创建的后台服务。"
    return "应用组件", "由已安装应用创建的用户级后台组件。"


def list_launchd_items(
    legacy_policy: Optional[Dict[str, Dict[str, bool]]] = None,
    policy_available: bool = False,
) -> List[Dict[str, Any]]:
    user_overrides = parse_disabled(f"gui/{UID}")
    system_overrides = parse_disabled("system")
    items: List[Dict[str, Any]] = []
    seen = set()
    for directory, domain, scope, needs_admin, root_kind in PLIST_DIRS:
        if not directory.is_dir():
            continue
        overrides = system_overrides if domain == "system" else user_overrides
        try:
            entries = sorted(directory.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            continue
        for path in entries:
            if path.suffix != ".plist":
                continue
            try:
                resolved = path.resolve(strict=True)
                if not any(
                    os.path.commonpath((str(resolved), allowed)) == allowed
                    for allowed in ALLOWED_PLIST_ROOTS
                ):
                    continue
                with resolved.open("rb") as handle:
                    data = plistlib.load(handle)
            except (OSError, ValueError, plistlib.InvalidFileException):
                continue
            if not isinstance(data, dict):
                continue
            label = str(data.get("Label", "")).strip()
            if not label or not re.fullmatch(r"[A-Za-z0-9._-]+", label):
                continue
            service_key = f"{domain}/{label}"
            if service_key in seen:
                continue
            seen.add(service_key)
            program_args = data.get("ProgramArguments") or []
            program = data.get("Program") or (program_args[0] if program_args else "")
            program = short_path(str(program or "内置于 launchd 配置"))
            override = overrides.get(label)
            plist_disabled = bool(data.get("Disabled", False))
            if override == "disabled":
                enabled = False
            elif override == "enabled":
                enabled = True
            else:
                enabled = not plist_disabled
            policy = (legacy_policy or {}).get(label)
            blocked_by_btm = bool(policy_available and policy and not policy["allowed"])
            if blocked_by_btm:
                enabled = False
            loaded, state = launch_state(domain, label)
            category, note = classify(label, program, root_kind)
            if blocked_by_btm:
                note = "macOS 的“允许在后台活动”已禁止它；需要到系统设置中重新允许。"
            items.append(
                {
                    "id": f"launchd:{domain}:{label}",
                    "kind": "launchd",
                    "name": FRIENDLY.get(label, label),
                    "label": label,
                    "program": str(program),
                    "plist": short_path(str(resolved)),
                    "domain": domain,
                    "scope": scope,
                    "enabled": enabled,
                    "loaded": loaded,
                    "state": state,
                    "run_at_load": bool(data.get("RunAtLoad", False)),
                    "keep_alive": bool(data.get("KeepAlive", False)),
                    "needs_admin": needs_admin,
                    "controllable": not blocked_by_btm,
                    "blocked_by_btm": blocked_by_btm,
                    "policy_known": bool(policy_available and policy),
                    "category": category,
                    "note": note,
                    "override": override or "",
                    "plist_disabled": plist_disabled,
                }
            )
    items.sort(
        key=lambda item: (
            item["needs_admin"],
            not item["enabled"],
            item["category"],
            item["name"].lower(),
        )
    )
    return items


def parse_btm_records(output: str, uid: int) -> List[Dict[str, str]]:
    section_match = re.search(
        rf"(?:^|\n) Records for UID {uid} :.*?(?=\n========================\n Records for UID |\Z)",
        output,
        re.DOTALL,
    )
    if not section_match:
        return []
    records: List[Dict[str, str]] = []
    for block in re.split(r"\n(?= #\d+:)", section_match.group(0)):
        if not re.search(r"^ #\d+:", block):
            continue

        def field(name: str) -> str:
            match = re.search(rf"^\s*{re.escape(name)}:\s*(.*)$", block, re.MULTILINE)
            return match.group(1).strip() if match else ""

        records.append(
            {
                "type": field("Type"),
                "disposition": field("Disposition"),
                "identifier": field("Identifier"),
                "name": field("Name"),
                "url": field("URL"),
                "executable": field("Executable Path"),
                "parent": field("Parent Identifier"),
            }
        )
    return records


_btm_cache: Dict[str, Any] = {
    "expires": 0.0,
    "items": [],
    "legacy": {},
    "ok": True,
}
_btm_lock = threading.Lock()


def list_managed_items() -> Tuple[List[Dict[str, Any]], bool]:
    now = time.monotonic()
    with _btm_lock:
        if _btm_cache["expires"] > now:
            return list(_btm_cache["items"]), bool(_btm_cache["ok"])
        try:
            proc = run([SFLTOOL, "dumpbtm"], timeout=60)
            ok = proc.returncode == 0
            records = parse_btm_records(proc.stdout, UID) if ok else []
            system_records = parse_btm_records(proc.stdout, -2) if ok else []
            for system_record in system_records:
                system_record["_system_section"] = "true"
            records = system_records + records
        except subprocess.TimeoutExpired:
            # macOS can take several seconds to wake the background task
            # database. Keep the launchd controls usable if that read stalls.
            ok = False
            records = []
        names = {}
        app_policies: Dict[str, bool] = {}
        for record in records:
            identifier = record["identifier"]
            if record["type"] == "app (0x2)" and identifier.startswith("2."):
                names[identifier] = record["name"]
                if not record.get("_system_section"):
                    policy_flags = re.search(r"\[([^\]]+)\]", record["disposition"])
                    app_policies[identifier] = bool(
                        policy_flags
                        and "allowed" in {part.strip() for part in policy_flags.group(1).split(",")}
                    )
        items: List[Dict[str, Any]] = []
        legacy: Dict[str, Dict[str, bool]] = {}
        for record in records:
            type_name = record["type"].split(" (", 1)[0]
            flags_match = re.search(r"\[([^\]]+)\]", record["disposition"])
            flags = {part.strip() for part in flags_match.group(1).split(",")} if flags_match else set()
            enabled = "enabled" in flags
            allowed = "allowed" in flags
            if type_name in {"legacy agent", "legacy daemon"}:
                identifier = record["identifier"]
                label = identifier.split(".", 1)[1] if "." in identifier else identifier
                legacy[label] = {
                    "enabled": enabled,
                    "allowed": allowed,
                    "notified": "notified" in flags,
                }
                continue
            if type_name not in BTM_TYPES:
                continue
            # UID -2 also lists app registrations that are repeated in the
            # user's section. Only its system-wide services add new records.
            if record.get("_system_section") and type_name not in {"agent", "daemon"}:
                continue
            kind, type_label = BTM_TYPES[type_name]
            parent_allowed = app_policies.get(record["parent"], True)
            effective = enabled and allowed and parent_allowed
            identifier = record["identifier"]
            name = record["name"] or identifier
            if kind == "background":
                name = re.sub(r"\s+-\s+background tasks$", "", name)
            path = record["url"] if record["url"] not in {"", "(null)"} else record["executable"]
            items.append(
                {
                    "id": "managed:" + hashlib.sha256(
                        (record["type"] + "|" + identifier + "|" + name).encode("utf-8")
                    ).hexdigest()[:20],
                    "kind": "managed",
                    "managed_type": kind,
                    "type_label": type_label,
                    "name": name,
                    "label": identifier,
                    "program": short_path(path),
                    "scope": "macOS 管理",
                    "enabled": effective,
                    "loaded": effective,
                    "state": "allowed" if effective else (
                        "blocked" if enabled and (not allowed or not parent_allowed) else "disabled"
                    ),
                    "needs_admin": False,
                    "controllable": False,
                    "category": "macOS 托管",
                    "note": "由 macOS 的登录项与后台活动权限管理。",
                    "parent": names.get(record["parent"], ""),
                }
            )
        items.sort(key=lambda item: (not item["enabled"], item["type_label"], item["name"].lower()))
        _btm_cache.update(
            {
                "expires": time.monotonic() + (8.0 if ok else 3.0),
                "items": items,
                "legacy": legacy,
                "ok": ok,
            }
        )
        return list(items), ok


def apple_service_counts() -> Dict[str, int]:
    counts = {"agents": 0, "daemons": 0}
    for key, path in (
        ("agents", Path("/System/Library/LaunchAgents")),
        ("daemons", Path("/System/Library/LaunchDaemons")),
    ):
        try:
            counts[key] = sum(1 for entry in path.iterdir() if entry.suffix == ".plist")
        except OSError:
            pass
    return counts


def inventory() -> Dict[str, Any]:
    managed, btm_ok = list_managed_items()
    launchd = list_launchd_items(
        legacy_policy=_btm_cache["legacy"] if btm_ok else {},
        policy_available=btm_ok,
    )
    on_count = sum(1 for item in launchd if item["enabled"])
    loaded_count = sum(1 for item in launchd if item["loaded"])
    managed_on = sum(1 for item in managed if item["enabled"])
    categories: Dict[str, int] = {}
    for item in launchd:
        categories[item["category"]] = categories.get(item["category"], 0) + 1
    return {
        "app": {"id": APP_ID, "version": APP_VERSION, "platform": "macOS", "uid": UID},
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "summary": {
            "launchd_total": len(launchd),
            "launchd_on": on_count,
            "launchd_off": len(launchd) - on_count,
            "launchd_loaded": loaded_count,
            "launchd_controllable": sum(1 for item in launchd if item["controllable"]),
            "launchd_blocked_by_btm": sum(1 for item in launchd if item["blocked_by_btm"]),
            "managed_allowed": managed_on,
            "managed_total": len(managed),
            "btm_available": btm_ok,
            "apple_services": apple_service_counts(),
            "categories": categories,
        },
        "launchd": launchd,
        "managed": managed,
    }


def find_launchd_item(item_id: str) -> Optional[Dict[str, Any]]:
    list_managed_items()
    for item in list_launchd_items(
        legacy_policy=_btm_cache["legacy"],
        policy_available=bool(_btm_cache["ok"]),
    ):
        if item["id"] == item_id and item["controllable"]:
            return item
    return None


def elevated(shell_command: str) -> subprocess.CompletedProcess:
    escaped = shell_command.replace("\\", "\\\\").replace('"', '\\"')
    script = f'do shell script "{escaped}" with administrator privileges'
    return run([OSASCRIPT, "-e", script], timeout=180)


def result_error(proc: subprocess.CompletedProcess) -> str:
    message = proc.stderr.strip() or proc.stdout.strip() or f"命令退出码 {proc.returncode}"
    if "-128" in message or "User canceled" in message or "用户已取消" in message:
        return "已取消管理员授权，没有改动。"
    return safe_message(message)


def toggle_item(item_id: str, enable: bool) -> Dict[str, Any]:
    item = find_launchd_item(item_id)
    if not item:
        raise ValueError("没有找到这个可控制的启动项；它可能已被移除。请刷新页面。")
    service = f"{item['domain']}/{item['label']}"
    commands: List[List[str]] = []
    if enable:
        commands.append([LAUNCHCTL, "enable", service])
        if not item["loaded"]:
            plist_path = str(Path(item["plist"]).expanduser())
            # Resolve through the already inventory-scanned plist path.
            original_path = str(HOME / item["plist"][2:]) if item["plist"].startswith("~/") else item["plist"]
            commands.append([LAUNCHCTL, "bootstrap", item["domain"], original_path])
        verb = "已开启，并会按配置在登录或触发时启动。"
    else:
        commands.append([LAUNCHCTL, "disable", service])
        if item["loaded"]:
            commands.append([LAUNCHCTL, "bootout", service])
        verb = "已关闭；当前进程已停止，下次登录或开机也不会自动启动。"
    if item["needs_admin"]:
        shell_command = " && ".join(shlex.join(command) for command in commands)
        proc = elevated(shell_command)
        if proc.returncode != 0:
            raise RuntimeError(result_error(proc))
    else:
        for command in commands:
            proc = run(command, timeout=30)
            if proc.returncode != 0:
                # bootout can report "No such process" after the job exited by itself.
                if command[1] == "bootout" and "No such process" in proc.stderr:
                    continue
                raise RuntimeError(result_error(proc))
    _btm_cache["expires"] = 0.0
    fresh = inventory()
    updated = next((entry for entry in fresh["launchd"] if entry["id"] == item_id), None)
    return {"ok": True, "message": verb, "item": updated, "inventory": fresh}


class ActionLock:
    def __init__(self) -> None:
        self.lock = threading.Lock()

    def __enter__(self) -> "ActionLock":
        if not self.lock.acquire(blocking=False):
            raise RuntimeError("另一个开关操作仍在进行，请稍候。")
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.lock.release()


ACTION_LOCK = ActionLock()


class AppServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: Tuple[str, int], token: str):
        self.csrf_token = token
        super().__init__(address, Handler)


class Handler(BaseHTTPRequestHandler):
    server: AppServer
    server_version = "StartupControl/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:
        # Keep the app quiet when launched from Finder; unexpected errors are
        # returned to the page instead of writing to a user-visible terminal.
        return

    def valid_host(self) -> bool:
        host = self.headers.get("Host", "")
        return host in {f"{LOOPBACK}:{self.server.server_port}", f"localhost:{self.server.server_port}"}

    def send_bytes(
        self,
        status: int,
        body: bytes,
        content_type: str,
        extra_headers: Optional[Dict[str, str]] = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        )
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, status: int, payload: Dict[str, Any]) -> None:
        self.send_bytes(
            status,
            json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            "application/json; charset=utf-8",
        )

    def do_GET(self) -> None:
        if not self.valid_host():
            self.send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "Host 不被允许"})
            return
        path = self.path.split("?", 1)[0]
        if path == "/health":
            self.send_json(200, {"ok": True, "app": APP_ID, "version": APP_VERSION})
            return
        files = {
            "/": ("index.html", "text/html; charset=utf-8"),
            "/index.html": ("index.html", "text/html; charset=utf-8"),
            "/app.css": ("app.css", "text/css; charset=utf-8"),
            "/app.js": ("app.js", "application/javascript; charset=utf-8"),
        }
        if path not in files:
            self.send_json(404, {"ok": False, "error": "未找到"})
            return
        filename, content_type = files[path]
        try:
            body = (STATIC_DIR / filename).read_bytes()
            if filename == "index.html":
                # A fresh unguessable token is generated per process. It never
                # appears in a URL or log; same-origin policy protects this DOM.
                body = body.replace(b"__CSRF_TOKEN__", self.server.csrf_token.encode("ascii"))
            self.send_bytes(200, body, content_type)
        except OSError:
            self.send_json(500, {"ok": False, "error": "界面文件缺失，请重新生成应用。"})

    def authorized_post(self) -> bool:
        if not self.valid_host():
            self.send_json(403, {"ok": False, "error": "Host 不被允许"})
            return False
        if not secrets.compare_digest(self.headers.get("X-Startup-Token", ""), self.server.csrf_token):
            self.send_json(403, {"ok": False, "error": "页面令牌无效，请重新启动小工具。"})
            return False
        return True

    def read_json(self) -> Dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise ValueError("请求长度无效")
        if length <= 0 or length > 4096:
            raise ValueError("请求内容无效")
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ValueError("请求内容不是有效 JSON")
        if not isinstance(payload, dict):
            raise ValueError("请求内容无效")
        return payload

    def do_POST(self) -> None:
        if not self.authorized_post():
            return
        try:
            payload = self.read_json()
            path = self.path.split("?", 1)[0]
            if path == "/api/toggle":
                item_id = payload.get("id")
                enabled = payload.get("enabled")
                if not isinstance(item_id, str) or not isinstance(enabled, bool):
                    raise ValueError("开关参数无效")
                with ACTION_LOCK:
                    response = toggle_item(item_id, enabled)
                self.send_json(200, response)
                return
            if path == "/api/inventory":
                self.send_json(200, {"ok": True, "inventory": inventory()})
                return
            if path == "/api/open-login-settings":
                subprocess.Popen(
                    ["/usr/bin/open", "x-apple.systempreferences:com.apple.LoginItems-Settings.extension"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                self.send_json(200, {"ok": True, "message": "已打开系统设置中的登录项页面。"})
                return
            if path == "/api/shutdown":
                self.send_json(200, {"ok": True, "message": "小工具已退出。"})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            raise ValueError("未知操作")
        except ValueError as exc:
            self.send_json(400, {"ok": False, "error": str(exc)})
        except RuntimeError as exc:
            self.send_json(409, {"ok": False, "error": str(exc)})
        except subprocess.TimeoutExpired:
            self.send_json(504, {"ok": False, "error": "系统命令超时；请刷新页面确认最终状态。"})
        except Exception as exc:  # Keep details local and return a useful error.
            self.send_json(500, {"ok": False, "error": safe_message(str(exc))})


def probe_existing(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://{LOOPBACK}:{port}/health", timeout=0.8) as response:
            data = json.loads(response.read().decode("utf-8"))
            return data.get("app") == APP_ID
    except (OSError, ValueError, urllib.error.URLError):
        return False


def port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.3)
        return probe.connect_ex((LOOPBACK, port)) == 0


def main() -> int:
    parser = argparse.ArgumentParser(description="本机启动项控制面板")
    parser.add_argument("--no-open", action="store_true", help="启动后不打开浏览器")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = parser.parse_args()
    url = f"http://{LOOPBACK}:{args.port}/"
    if port_in_use(args.port):
        if probe_existing(args.port):
            if not args.no_open:
                webbrowser.open(url)
            return 0
        print(f"端口 {args.port} 已被其他程序占用。", file=sys.stderr)
        return 2
    token = secrets.token_urlsafe(32)
    try:
        server = AppServer((LOOPBACK, args.port), token)
    except OSError as exc:
        print(f"无法在 {LOOPBACK}:{args.port} 启动：{exc}", file=sys.stderr)
        return 2
    if not args.no_open:
        threading.Timer(0.25, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
