#!/usr/bin/env python3
"""
SmartLink Offline — Local Network Direct File & Photo Transfer Server
Zero external dependencies (Python 3 standard library only).
Works 100% offline over Wi-Fi router or Mobile Hotspot (with Mobile Data OFF).
"""

from __future__ import annotations

import atexit
import hashlib
import json
import mimetypes
import os
import queue
import secrets
import shutil
import signal
import socket
import sys
import tempfile
import threading
import time
import urllib.parse
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from qr_offline import generate_qr_svg

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
TEMP_ROOT = Path(tempfile.mkdtemp(prefix="smartlink_offline_"))

ROOM_TTL_SECONDS = 2 * 60 * 60  # 2 hours idle cleanup
DOWNLOAD_CHUNK_SIZE = 256 * 1024  # 256 KB streaming chunks


def cleanup_temp_root() -> None:
    shutil.rmtree(TEMP_ROOT, ignore_errors=True)


atexit.register(cleanup_temp_root)


def get_local_ips() -> list[str]:
    """Detect active LAN/Hotspot IPv4 addresses without requiring internet access."""
    ips: list[str] = []

    # Primary trick: UDP connect to non-routable LAN/private targets (no packet sent)
    for target in ("192.168.1.1", "10.0.0.1", "172.16.0.1", "8.8.8.8"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect((target, 80))
                ip = s.getsockname()[0]
                if ip and not ip.startswith("127.") and ip not in ips:
                    ips.append(ip)
        except OSError:
            pass

    # Fallback: hostname resolution
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127.") and not ip.startswith("169.254.") and ip not in ips:
                ips.append(ip)
    except OSError:
        pass

    if not ips:
        ips.append("127.0.0.1")
    return ips


class Room:
    def __init__(self, code: str) -> None:
        self.code = code
        self.created_at = time.time()
        self.last_activity = self.created_at
        self.dir = TEMP_ROOT / f"room_{code}"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.receivers: dict[str, dict[str, Any]] = {}
        self.sse_clients: list[queue.Queue[str]] = []
        self.uploads: dict[str, dict[str, Any]] = {}
        self.files: dict[str, dict[str, Any]] = {}
        self.closed = False

    def touch(self) -> None:
        self.last_activity = time.time()

    def broadcast(self, event_name: str, payload: dict[str, Any]) -> None:
        data = f"event: {event_name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
        with self.lock:
            dead: list[queue.Queue[str]] = []
            for q in self.sse_clients:
                try:
                    q.put_nowait(data)
                except queue.Full:
                    dead.append(q)
            for q in dead:
                if q in self.sse_clients:
                    self.sse_clients.remove(q)

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return {
                "code": self.code,
                "receivers": [
                    {"id": rid, "name": info["name"], "joinedAt": info["joinedAt"]}
                    for rid, info in self.receivers.items()
                ],
                "files": [
                    {
                        "id": fid,
                        "name": f["name"],
                        "size": f["size"],
                        "mime": f["mime"],
                        "sha256": f["sha256"],
                        "uploadedAt": f["uploadedAt"],
                        "isImage": f["mime"].startswith("image/"),
                    }
                    for fid, f in self.files.items()
                ],
            }

    def destroy(self) -> None:
        with self.lock:
            if self.closed:
                return
            self.closed = True
            self.broadcast("room_closed", {"code": self.code})
            for up in self.uploads.values():
                try:
                    up["fp"].close()
                except Exception:
                    pass
            self.uploads.clear()
            self.files.clear()
            self.receivers.clear()
        shutil.rmtree(self.dir, ignore_errors=True)


class RoomManager:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.rooms: dict[str, Room] = {}

    def create_room(self) -> Room:
        with self.lock:
            self._prune_expired()
            for _ in range(100):
                code = f"{secrets.randbelow(900000) + 100000}"
                if code not in self.rooms:
                    room = Room(code)
                    self.rooms[code] = room
                    return room
            raise RuntimeError("تعذر توليد رمز فريد حالياً")

    def get_room(self, code: str) -> Room | None:
        with self.lock:
            room = self.rooms.get(code)
            if room and not room.closed:
                room.touch()
                return room
            return None

    def close_room(self, code: str) -> bool:
        with self.lock:
            room = self.rooms.pop(code, None)
        if room:
            room.destroy()
            return True
        return False

    def _prune_expired(self) -> None:
        now = time.time()
        expired = [c for c, r in self.rooms.items() if now - r.last_activity > ROOM_TTL_SECONDS]
        for c in expired:
            room = self.rooms.pop(c, None)
            if room:
                room.destroy()

    def close_all(self) -> None:
        with self.lock:
            rooms = list(self.rooms.values())
            self.rooms.clear()
        for r in rooms:
            r.destroy()


MANAGER = RoomManager()


def sanitize_filename(name: str) -> str:
    clean = os.path.basename(name or "file.bin").strip()
    clean = clean.replace("\x00", "").replace("/", "_").replace("\\", "_")
    return clean or "file.bin"


class SmartLinkHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        # Clean concise console log
        sys.stdout.write(f"[SmartLink] {self.client_address[0]} - {fmt % args}\n")
        sys.stdout.flush()

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0 or length > 2 * 1024 * 1024:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def _serve_static(self, rel_path: str) -> None:
        target = (STATIC_DIR / rel_path).resolve()
        if not str(target).startswith(str(STATIC_DIR.resolve())) or not target.is_file():
            self.send_error(HTTPStatus.NOT_FOUND, "Not Found")
            return
        mime, _ = mimetypes.guess_type(str(target))
        if target.suffix == ".js":
            mime = "application/javascript; charset=utf-8"
        elif target.suffix == ".css":
            mime = "text/css; charset=utf-8"
        elif target.suffix == ".html":
            mime = "text/html; charset=utf-8"
        elif not mime:
            mime = "application/octet-stream"

        data = target.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path in ("/", "/index.html"):
            return self._serve_static("index.html")
        if path.startswith("/static/"):
            return self._serve_static(path[len("/static/") :])

        if path == "/api/info":
            port = self.server.server_port
            ips = get_local_ips()
            urls = [f"http://{ip}:{port}" for ip in ips]
            return self._send_json(
                HTTPStatus.OK,
                {"ips": ips, "port": port, "primaryUrl": urls[0], "urls": urls},
            )

        if path == "/api/qr":
            text = qs.get("text", [""])[0]
            if not text or len(text.encode("utf-8")) > 134:
                return self._send_json(HTTPStatus.BAD_REQUEST, {"error": "نص QR غير صالح"})
            svg = generate_qr_svg(text).encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "image/svg+xml; charset=utf-8")
            self.send_header("Content-Length", str(len(svg)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(svg)
            return

        # GET /api/rooms/<code>/events  (SSE stream)
        parts = [p for p in path.split("/") if p]
        if len(parts) == 4 and parts[0] == "api" and parts[1] == "rooms" and parts[3] == "events":
            return self._handle_sse(parts[2], qs)

        # GET /api/rooms/<code>/files/<file_id>  (Download / Preview stream)
        if len(parts) == 5 and parts[0] == "api" and parts[1] == "rooms" and parts[3] == "files":
            return self._handle_download(parts[2], parts[4], inline=("inline" in qs))

        self.send_error(HTTPStatus.NOT_FOUND, "Not Found")

    def do_POST(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        parts = [p for p in path.split("/") if p]

        try:
            # POST /api/rooms  -> create new 6-digit room
            if path == "/api/rooms":
                room = MANAGER.create_room()
                return self._send_json(HTTPStatus.CREATED, room.snapshot())

            # POST /api/rooms/<code>/join
            if len(parts) == 4 and parts[0] == "api" and parts[1] == "rooms" and parts[3] == "join":
                code = parts[2]
                room = MANAGER.get_room(code)
                if not room:
                    return self._send_json(
                        HTTPStatus.NOT_FOUND, {"error": "الرمز غير صحيح أو انتهت الجلسة."}
                    )
                body = self._read_json()
                device_name = str(body.get("name", "جهاز مستقبِل")).strip()[:40] or "جهاز مستقبِل"
                rid = secrets.token_hex(6)
                with room.lock:
                    room.receivers[rid] = {
                        "name": device_name,
                        "joinedAt": time.time(),
                    }
                    snap = room.snapshot()
                room.broadcast("receivers_updated", {"receivers": snap["receivers"]})
                return self._send_json(HTTPStatus.OK, {"receiverId": rid, **snap})

            # POST /api/rooms/<code>/upload/init
            if len(parts) == 5 and parts[0] == "api" and parts[1] == "rooms" and parts[3] == "upload" and parts[4] == "init":
                code = parts[2]
                room = MANAGER.get_room(code)
                if not room:
                    return self._send_json(HTTPStatus.NOT_FOUND, {"error": "الغرفة غير موجودة."})
                body = self._read_json()
                filename = sanitize_filename(str(body.get("name", "file.bin")))
                size = int(body.get("size", 0))
                mime = str(body.get("mime") or mimetypes.guess_type(filename)[0] or "application/octet-stream")
                file_id = secrets.token_hex(8)
                dest_path = room.dir / f"{file_id}.bin"
                fp = open(dest_path, "wb")
                with room.lock:
                    room.uploads[file_id] = {
                        "id": file_id,
                        "name": filename,
                        "size": size,
                        "received": 0,
                        "mime": mime,
                        "path": dest_path,
                        "fp": fp,
                        "hasher": hashlib.sha256(),
                    }
                room.broadcast(
                    "upload_started",
                    {"id": file_id, "name": filename, "size": size, "mime": mime},
                )
                return self._send_json(HTTPStatus.OK, {"fileId": file_id})

            # POST /api/rooms/<code>/upload/<file_id>/chunk
            if len(parts) == 6 and parts[0] == "api" and parts[1] == "rooms" and parts[3] == "upload" and parts[5] == "chunk":
                code, file_id = parts[2], parts[4]
                room = MANAGER.get_room(code)
                if not room:
                    return self._send_json(HTTPStatus.NOT_FOUND, {"error": "الغرفة غير موجودة."})
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0:
                    return self._send_json(HTTPStatus.BAD_REQUEST, {"error": "دفعة فارغة"})
                chunk = self.rfile.read(length)
                with room.lock:
                    up = room.uploads.get(file_id)
                    if not up:
                        return self._send_json(HTTPStatus.NOT_FOUND, {"error": "عملية رفع غير موجودة."})
                    up["fp"].write(chunk)
                    up["hasher"].update(chunk)
                    up["received"] += len(chunk)
                    received = up["received"]
                    total = up["size"]
                room.broadcast(
                    "upload_progress",
                    {"id": file_id, "received": received, "size": total},
                )
                return self._send_json(HTTPStatus.OK, {"received": received})

            # POST /api/rooms/<code>/upload/<file_id>/finish
            if len(parts) == 6 and parts[0] == "api" and parts[1] == "rooms" and parts[3] == "upload" and parts[5] == "finish":
                code, file_id = parts[2], parts[4]
                room = MANAGER.get_room(code)
                if not room:
                    return self._send_json(HTTPStatus.NOT_FOUND, {"error": "الغرفة غير موجودة."})
                with room.lock:
                    up = room.uploads.pop(file_id, None)
                    if not up:
                        return self._send_json(HTTPStatus.NOT_FOUND, {"error": "عملية رفع غير موجودة."})
                    up["fp"].flush()
                    up["fp"].close()
                    digest = up["hasher"].hexdigest()
                    file_meta = {
                        "id": file_id,
                        "name": up["name"],
                        "size": up["received"],
                        "mime": up["mime"],
                        "sha256": digest,
                        "path": up["path"],
                        "uploadedAt": time.time(),
                    }
                    room.files[file_id] = file_meta

                public_meta = {
                    "id": file_id,
                    "name": file_meta["name"],
                    "size": file_meta["size"],
                    "mime": file_meta["mime"],
                    "sha256": digest,
                    "uploadedAt": file_meta["uploadedAt"],
                    "isImage": file_meta["mime"].startswith("image/"),
                }
                room.broadcast("file_ready", public_meta)
                return self._send_json(HTTPStatus.OK, public_meta)

            # POST /api/rooms/<code>/close
            if len(parts) == 4 and parts[0] == "api" and parts[1] == "rooms" and parts[3] == "close":
                MANAGER.close_room(parts[2])
                return self._send_json(HTTPStatus.OK, {"closed": True})

            self.send_error(HTTPStatus.NOT_FOUND, "Not Found")
        except Exception as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

    def _handle_sse(self, code: str, qs: dict[str, list[str]]) -> None:
        room = MANAGER.get_room(code)
        if not room:
            return self._send_json(HTTPStatus.NOT_FOUND, {"error": "الغرفة غير موجودة."})

        rid = qs.get("rid", [""])[0]
        q: queue.Queue[str] = queue.Queue(maxsize=200)
        with room.lock:
            room.sse_clients.append(q)
            snap = room.snapshot()

        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        try:
            init_msg = f"event: snapshot\ndata: {json.dumps(snap, ensure_ascii=False)}\n\n"
            self.wfile.write(init_msg.encode("utf-8"))
            self.wfile.flush()

            while not room.closed:
                try:
                    msg = q.get(timeout=15)
                    self.wfile.write(msg.encode("utf-8"))
                    self.wfile.flush()
                except queue.Empty:
                    # Keep-alive comment
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            with room.lock:
                if q in room.sse_clients:
                    room.sse_clients.remove(q)
                if rid and rid in room.receivers:
                    del room.receivers[rid]
                    room.broadcast(
                        "receivers_updated",
                        {
                            "receivers": [
                                {"id": k, "name": v["name"], "joinedAt": v["joinedAt"]}
                                for k, v in room.receivers.items()
                            ]
                        },
                    )

    def _handle_download(self, code: str, file_id: str, inline: bool = False) -> None:
        room = MANAGER.get_room(code)
        if not room:
            return self.send_error(HTTPStatus.NOT_FOUND, "Room not found")
        with room.lock:
            fmeta = room.files.get(file_id)
        if not fmeta or not fmeta["path"].is_file():
            return self.send_error(HTTPStatus.NOT_FOUND, "File not found")

        file_path: Path = fmeta["path"]
        size = file_path.stat().st_size
        encoded_name = urllib.parse.quote(fmeta["name"])
        disp = "inline" if inline else "attachment"

        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", fmeta["mime"])
        self.send_header("Content-Length", str(size))
        self.send_header(
            "Content-Disposition",
            f"{disp}; filename=\"file\"; filename*=UTF-8''{encoded_name}",
        )
        self.send_header("X-File-SHA256", fmeta["sha256"])
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

        try:
            with open(file_path, "rb") as fp:
                while True:
                    buf = fp.read(DOWNLOAD_CHUNK_SIZE)
                    if not buf:
                        break
                    self.wfile.write(buf)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass


def main() -> None:
    port = int(os.environ.get("SMARTLINK_PORT", "8080"))
    if len(sys.argv) > 1 and sys.argv[1].isdigit():
        port = int(sys.argv[1])
    no_browser = "--no-browser" in sys.argv

    server = ThreadingHTTPServer(("0.0.0.0", port), SmartLinkHandler)
    server.daemon_threads = True

    def _shutdown(signum: int, _frame: Any) -> None:
        print("\n[SmartLink] إيقاف السيرفر ومسح الملفات المؤقتة...")
        MANAGER.close_all()
        cleanup_temp_root()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)

    ips = get_local_ips()
    print("=" * 56)
    print("  SmartLink Offline — نقل ملفات وصور بدون إنترنت")
    print("=" * 56)
    print(f"  على هذا الجهاز:   http://localhost:{port}")
    for ip in ips:
        print(f"  على باقي الأجهزة: http://{ip}:{port}")
    print("-" * 56)
    print("  تأكد أن جميع الأجهزة على نفس شبكة Wi-Fi أو نقطة الاتصال")
    print("  (يمكنك إطفاء بيانات الهاتف والإنترنت بالكامل).")
    print("  للإغلاق: اضغط Ctrl+C")
    print("=" * 56)

    if not no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(f"http://localhost:{port}")).start()

    try:
        server.serve_forever()
    finally:
        MANAGER.close_all()
        cleanup_temp_root()


if __name__ == "__main__":
    main()
