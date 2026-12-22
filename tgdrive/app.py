"""Server web FastAPI: REST API + giao diện tĩnh. Chỉ dành cho 127.0.0.1."""
from __future__ import annotations

import asyncio
import logging
import mimetypes
import os
import re
import secrets
import shutil
import time
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.background import BackgroundTask
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import config
from .catalog import Catalog, NotFound
from .crypto import WrongPassword
from .jobs import Job, JobManager
from .remote import AuthError, RemoteAuth
from .service import DriveService, IntegrityError, UploadCancelled, restore_catalog_if_missing

log = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).parent / "static"
DOWNLOAD_TTL = 3600
ALLOWED_HOSTS = ["127.0.0.1", "localhost"]

# Kiểu MIME cho xem trước. Chrome phát được nhiều file .mkv (H.264/VP9) nếu khai báo là webm.
_MIME_OVERRIDES = {
    ".mkv": "video/webm", ".webm": "video/webm", ".mp4": "video/mp4", ".m4v": "video/mp4",
    ".mov": "video/mp4", ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".flac": "audio/flac",
    ".ogg": "audio/ogg", ".opus": "audio/ogg", ".wav": "audio/wav", ".pdf": "application/pdf",
    ".webp": "image/webp", ".heic": "image/heic",
}
TEXT_EXTS = {".txt", ".md", ".log", ".csv", ".json", ".xml", ".yml", ".yaml", ".ini", ".cfg", ".py",
             ".js", ".ts", ".html", ".css", ".sql", ".sh", ".bat", ".ps1", ".java", ".c", ".cpp", ".h",
             ".cs", ".go", ".rs", ".php", ".rb", ".srt", ".vtt"}


def preview_mime(name: str) -> str:
    ext = Path(name).suffix.lower()
    if ext in _MIME_OVERRIDES:
        return _MIME_OVERRIDES[ext]
    if ext in TEXT_EXTS:
        return "text/plain; charset=utf-8"
    return mimetypes.guess_type(name)[0] or "application/octet-stream"


def inline_disposition(name: str) -> str:
    return f"inline; filename*=utf-8''{quote(name)}"


def parse_range(header: str | None, size: int) -> tuple[int, int] | None:
    """Trả (start, end) gồm cả end; None nếu không có Range. ValueError nếu không hợp lệ."""
    if not header:
        return None
    m = re.fullmatch(r"bytes=(\d*)-(\d*)", header.strip())
    if not m or (not m.group(1) and not m.group(2)):
        raise ValueError("Range không hợp lệ")
    if not m.group(1):  # bytes=-N: N byte cuối
        n = int(m.group(2))
        start, end = max(0, size - n), size - 1
    else:
        start = int(m.group(1))
        end = int(m.group(2)) if m.group(2) else size - 1
    end = min(end, size - 1)
    if start > end or start >= size:
        raise ValueError("Range nằm ngoài file")
    return start, end


def _default_session_factory(api_id: int, api_hash: str, session_path: Path) -> Any:
    from .telegram import TelegramSession
    # Trên máy chủ (Render…) ổ đĩa bị xoá mỗi lần khởi động lại: phiên lấy từ biến môi trường.
    return TelegramSession(api_id, api_hash, session_path,
                           session_string=os.environ.get("TG_SESSION", "").strip() or None)


def _describe_error(e: BaseException) -> str:
    if isinstance(e, WrongPassword):
        return "Sai mật khẩu"
    if isinstance(e, UploadCancelled):
        return str(e)
    if isinstance(e, NotFound):
        return "Không tìm thấy file hoặc thư mục"
    if isinstance(e, IntegrityError):
        return "Dữ liệu trên Telegram bị hỏng hoặc thiếu"
    return str(e) or e.__class__.__name__


@dataclass
class Runtime:
    data_dir: Path
    env_file: Path
    session_factory: Callable[..., Any]
    backup_delay: float
    sync_interval: float = 60.0
    session: Any = None
    catalog: Catalog | None = None
    service: DriveService | None = None
    jobs: JobManager = field(default_factory=JobManager)
    downloads: dict[str, tuple[Path, str, float, bool]] = field(default_factory=dict)  # path, tên, hạn, dùng lại được
    backup_event: asyncio.Event | None = None
    backup_task: asyncio.Task | None = None
    sync_task: asyncio.Task | None = None
    sync_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    ready_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    undo_seconds: float = 10.0
    undos: dict[str, tuple[float, str, Any]] = field(default_factory=dict)  # id -> (hạn, loại, dữ liệu)
    purge_task: asyncio.Task | None = None

    def add_undo(self, kind: str, data: Any) -> str:
        now = time.monotonic()
        for k in [k for k, v in self.undos.items() if v[0] < now]:
            del self.undos[k]
        uid = secrets.token_urlsafe(12)
        self.undos[uid] = (now + self.undo_seconds, kind, data)
        return uid

    async def _purge_loop(self) -> None:
        # thêm 1 giây dự phòng để yêu cầu hoàn tác sát giờ vẫn kịp
        while True:
            await asyncio.sleep(min(1.0, max(self.undo_seconds / 4, 0.05)))
            try:
                await self.service.purge_trash(self.undo_seconds + 1)  # type: ignore[union-attr]
            except Exception:  # noqa: BLE001
                log.warning("Xoá hẳn file trong thùng rác tạm thất bại, sẽ thử lại", exc_info=True)

    @property
    def tmp_dir(self) -> Path:
        return self.data_dir / "tmp"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "catalog.db"

    def get_session(self) -> Any:
        if self.session is None:
            api = config.load_api(self.env_file)
            if api is None:
                return None
            self.session = self.session_factory(api[0], api[1], self.data_dir / "tgdrive.session")
        return self.session

    async def ensure_ready(self) -> DriveService:
        if self.service:
            return self.service
        async with self.ready_lock:
            if self.service:
                return self.service
            session = self.get_session()
            if session is None:
                raise HTTPException(401, "Chưa cấu hình api_id / api_hash")
            if not await session.is_authorized():
                raise HTTPException(401, "Chưa đăng nhập Telegram")
            channel_id = None
            if self.db_path.exists():
                tmp_cat = Catalog(self.db_path)
                cid = tmp_cat.get_meta("channel_id")
                tmp_cat.close()
                channel_id = int(cid) if cid else None
            backend = await session.storage(channel_id)
            if await restore_catalog_if_missing(backend, self.db_path):
                log.info("Đã khôi phục danh mục từ Telegram")
            catalog = Catalog(self.db_path)
            catalog.set_meta("channel_id", str(backend.channel_id), notify=False)
            service = DriveService(catalog, backend, self.tmp_dir)
            await service.cleanup_stale()
            await service.purge_trash(0)  # mục đã xoá trước khi tắt app: hết hạn hoàn tác
            self.backup_event = asyncio.Event()
            loop = asyncio.get_running_loop()
            catalog.on_change = lambda: loop.call_soon_threadsafe(self.backup_event.set)
            self.backup_task = asyncio.create_task(self._backup_loop())
            self.catalog, self.service = catalog, service
            if self.sync_interval > 0:
                self.sync_task = asyncio.create_task(self._sync_loop())
            self.purge_task = asyncio.create_task(self._purge_loop())
            return service

    async def sync(self) -> int:
        """Đồng bộ file gửi thẳng vào kênh; một lần một lượt."""
        service = await self.ensure_ready()
        async with self.sync_lock:
            return await service.sync_from_channel()

    async def _sync_loop(self) -> None:
        while True:
            try:
                n = await self.sync()
                if n:
                    log.info("Đã thêm %s file từ kênh Telegram", n)
            except Exception:  # noqa: BLE001
                log.warning("Đồng bộ từ kênh thất bại", exc_info=True)
            await asyncio.sleep(self.sync_interval)

    async def _backup_loop(self) -> None:
        assert self.backup_event
        while True:
            await self.backup_event.wait()
            await asyncio.sleep(self.backup_delay)
            self.backup_event.clear()
            try:
                await self.service.backup_catalog()  # type: ignore[union-attr]
            except Exception:  # noqa: BLE001
                log.warning("Sao lưu danh mục thất bại, sẽ thử lại lần thay đổi sau", exc_info=True)

    async def stop_service(self) -> None:
        """Dừng các vòng chạy nền, sao lưu danh mục lần cuối nếu còn thay đổi chưa gửi."""
        await self.jobs.wait_all()
        for task in (self.sync_task, self.purge_task, self.backup_task):
            if task:
                task.cancel()
        if self.backup_task and self.backup_event and self.backup_event.is_set() and self.service:
            try:
                await self.service.backup_catalog()
            except Exception:  # noqa: BLE001
                log.warning("Sao lưu cuối cùng thất bại", exc_info=True)
        self.sync_task = self.purge_task = self.backup_task = None

    async def shutdown(self) -> None:
        await self.stop_service()
        if self.session:
            await self.session.disconnect()

    async def change_api(self, api_id: int, api_hash: str) -> None:
        """Đổi khoá API: sao lưu, đăng xuất phiên cũ trên Telegram (thu hồi luôn), xoá file phiên,
        lưu khoá mới. Sau đó phải đăng nhập lại bằng số điện thoại + mã Telegram."""
        api_id, api_hash = config.validate_api(api_id, api_hash)
        await self.stop_service()
        if self.catalog:
            self.catalog.close()
        self.catalog = self.service = None
        if self.session:
            try:
                await self.session.log_out()
            except Exception:  # noqa: BLE001
                log.warning("Không đăng xuất được phiên cũ trên Telegram", exc_info=True)
            try:
                await self.session.disconnect()
            except Exception:  # noqa: BLE001
                pass
        self.session = None
        for p in self.data_dir.glob("tgdrive.session*"):
            p.unlink(missing_ok=True)
        config.save_api(api_id, api_hash, self.env_file)

    def purge_downloads(self) -> None:
        now = time.time()
        for token, (path, _, exp, _r) in list(self.downloads.items()):
            if exp < now:
                path.unlink(missing_ok=True)
                del self.downloads[token]


class ConfigIn(BaseModel):
    api_id: int
    api_hash: str


class ConfigChangeIn(ConfigIn):
    confirm: bool = False  # phải là true: đổi khoá sẽ đăng xuất Telegram


class PhoneIn(BaseModel):
    phone: str
    force: bool = False  # true = nút "Gửi lại mã"


class CodeIn(BaseModel):
    code: str


class PasswordIn(BaseModel):
    password: str


class FolderIn(BaseModel):
    name: str
    parent_id: int | None = None


class FolderPatch(BaseModel):
    name: str | None = None
    parent_id: int | None = None
    move: bool = False  # true = đổi parent_id (kể cả về None = thư mục gốc)


class FilePatch(BaseModel):
    name: str | None = None
    folder_id: int | None = None
    move: bool = False


class BatchIn(BaseModel):
    files: list[int] = []
    folders: list[int] = []
    dest: int | None = None  # thư mục đích (None = gốc) cho move / copy


class AuthPasswordIn(BaseModel):
    password: str


class AuthCodeIn(BaseModel):
    challenge: str
    code: str


class ShareIn(BaseModel):
    kind: str  # "file" | "folder"
    id: int
    days: int | None = None  # hết hạn sau số ngày; None = không hết hạn


class QuotaIn(BaseModel):
    gb: float | None = None  # None hoặc 0 = không đặt giới hạn


def _quota_bytes(meta: str | None, env_file: Path) -> int | None:
    """Giới hạn đặt trong app (lưu trong danh mục) > biến TGDRIVE_QUOTA_GB (môi trường hoặc .env)
    > không giới hạn."""
    raw = meta if meta is not None else (
        os.environ.get("TGDRIVE_QUOTA_GB", "").strip()
        or config._read_env(env_file).get("TGDRIVE_QUOTA_GB", ""))
    try:
        gb = float(raw)
    except (TypeError, ValueError):
        return None
    return int(gb * 1024 ** 3) if gb > 0 else None


class PrepareIn(BaseModel):
    password: str | None = None
    inline: bool = False  # true = để xem trước: link dùng lại được (cho video tua) đến khi đóng


def create_app(data_dir: Path | None = None, env_file: Path | None = None,
               session_factory: Callable[..., Any] | None = None,
               backup_delay: float = 30.0, sync_interval: float = 60.0,
               undo_seconds: float = 10.0, remote_password: str | None = None,
               remote_secret: str | None = None, hosts: list[str] | None = None) -> FastAPI:
    """remote_password: bật chế độ máy chủ (mặc định lấy từ biến TGDRIVE_PASSWORD) — mọi API cần
    đăng nhập bằng mật khẩu + mã gửi qua Telegram, và không thể đăng nhập Telegram qua web."""
    env = os.environ
    remote_password = remote_password if remote_password is not None else env.get("TGDRIVE_PASSWORD") or None
    remote_secret = remote_secret if remote_secret is not None else env.get("TGDRIVE_SECRET") or None
    if hosts is None:
        hosts = [h.strip() for h in env.get("TGDRIVE_HOSTS", "").split(",") if h.strip()]
        if env.get("RENDER_EXTERNAL_HOSTNAME"):
            hosts.append(env["RENDER_EXTERNAL_HOSTNAME"])
    if remote_password and not remote_secret:
        raise RuntimeError("Chế độ máy chủ cần biến TGDRIVE_SECRET (một chuỗi ngẫu nhiên dài)")
    rt = Runtime(Path(data_dir or config.DATA_DIR), Path(env_file or config.ENV_FILE),
                 session_factory or _default_session_factory, backup_delay, sync_interval,
                 undo_seconds=undo_seconds)
    rt.data_dir.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(rt.tmp_dir, ignore_errors=True)
    rt.tmp_dir.mkdir(parents=True, exist_ok=True)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async def init() -> None:
            try:
                await rt.ensure_ready()
                log.info("Đã kết nối kho lưu trữ Telegram")
            except HTTPException as e:
                log.warning("Chưa kết nối được Telegram: %s", e.detail)
            except Exception:  # noqa: BLE001
                log.warning("Không khởi tạo được kho lưu trữ", exc_info=True)
        # Kết nối Telegram chạy nền để máy chủ mở cổng ngay (Render chờ cổng mở mới coi là chạy).
        init_task = asyncio.create_task(init())
        yield
        init_task.cancel()
        await rt.shutdown()

    app = FastAPI(title="TGDrive Lite", lifespan=lifespan)
    app.state.rt = rt

    auth: RemoteAuth | None = None
    if remote_password:
        async def notify(text: str) -> None:
            session = rt.get_session()
            if session is None:
                raise AuthError("Máy chủ chưa được cấu hình Telegram (TG_API_ID, TG_API_HASH, TG_SESSION)", 503)
            await session.notify(text)
        auth = RemoteAuth(remote_password, remote_secret.encode(), notify)  # type: ignore[union-attr]
    app.state.auth = auth
    COOKIE = "tgd_auth"
    PUBLIC_API = ("/api/auth/", "/api/public/")
    BLOCKED_REMOTE = ("/api/config", "/api/login/")

    @app.middleware("http")
    async def require_login(request: Request, call_next):
        path = request.url.path
        if auth and path.startswith("/api/"):
            if path.startswith(BLOCKED_REMOTE):
                return JSONResponse({"detail": "Không dùng được trên máy chủ. Phiên Telegram lấy từ TG_SESSION."},
                                    status_code=403)
            if not path.startswith(PUBLIC_API) and not auth.check(request.cookies.get(COOKIE)):
                return JSONResponse({"detail": "Cần đăng nhập"}, status_code=401)
        return await call_next(request)

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS + hosts)

    @app.middleware("http")
    async def require_custom_header(request: Request, call_next):
        # Header tuỳ chỉnh buộc trình duyệt gửi preflight CORS (mà server không cho phép),
        # nên trang web lạ không thể gửi lệnh ghi tới API này.
        if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get("x-tgdrive") != "1":
            return JSONResponse({"detail": "Thiếu header X-TGDrive"}, status_code=403)
        return await call_next(request)

    @app.exception_handler(NotFound)
    async def _nf(_: Request, e: NotFound):
        return JSONResponse({"detail": "Không tìm thấy"}, status_code=404)

    @app.exception_handler(ValueError)
    async def _ve(_: Request, e: ValueError):
        return JSONResponse({"detail": str(e)}, status_code=400)

    @app.exception_handler(AuthError)
    async def _ae(_: Request, e: AuthError):
        return JSONResponse({"detail": str(e)}, status_code=e.status)

    # ---- đăng nhập trang web (chỉ ở chế độ máy chủ) ----------------------
    def _ip(request: Request) -> str:
        return request.client.host if request.client else "?"

    @app.get("/api/auth/status")
    async def auth_status(request: Request):
        if not auth:
            return {"remote": False, "logged_in": True}
        return {"remote": True, "logged_in": auth.check(request.cookies.get(COOKIE))}

    @app.post("/api/auth/password")
    async def auth_password(body: AuthPasswordIn, request: Request):
        if not auth:
            raise HTTPException(404)
        try:
            return {"challenge": await auth.start(body.password, _ip(request))}
        except AuthError:
            raise
        except Exception as e:  # noqa: BLE001
            log.warning("Không gửi được mã đăng nhập qua Telegram", exc_info=True)
            raise HTTPException(502, f"Không gửi được mã qua Telegram: {_describe_error(e)}") from e

    @app.post("/api/auth/code")
    async def auth_code(body: AuthCodeIn, request: Request):
        if not auth:
            raise HTTPException(404)
        token = await auth.verify(body.challenge, body.code, _ip(request))
        resp = JSONResponse({"ok": True})
        resp.set_cookie(COOKIE, token, max_age=30 * 24 * 3600, httponly=True, samesite="strict",
                        secure=request.url.scheme == "https", path="/")
        return resp

    @app.post("/api/auth/logout")
    async def auth_logout():
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(COOKIE, path="/")
        return resp

    def svc_now() -> DriveService:
        if not rt.service:
            raise HTTPException(401, "Chưa đăng nhập Telegram")
        return rt.service

    # ---- setup & login ---------------------------------------------------
    @app.get("/api/status")
    async def status():
        session = rt.get_session()
        authorized = bool(session) and await session.is_authorized()
        stage = session.login_stage() if session else "phone"
        return {"configured": session is not None, "authorized": authorized, "stage": stage}

    @app.get("/api/config")
    async def get_config():
        """Không bao giờ trả api_hash: chỉ 4 ký tự cuối để nhận ra đang dùng khoá nào."""
        api = config.load_api(rt.env_file)
        return {"source": config.api_source(rt.env_file),
                "api_id": api[0] if api else None,
                "api_hash_hint": ("…" + api[1][-4:]) if api else None}

    @app.post("/api/config")
    async def set_config(body: ConfigIn):
        """Chỉ dùng cho lần thiết lập đầu. Đã đăng nhập thì phải đổi qua /api/config/change."""
        session = rt.get_session()
        if session is not None and await session.is_authorized():
            raise HTTPException(409, "Đã đăng nhập. Đổi khoá API trong mục ⚙ Cài đặt.")
        if config.api_source(rt.env_file) == "env":
            raise HTTPException(409, "Khoá API đang lấy từ biến môi trường hệ thống; hãy đổi ở đó.")
        config.save_api(body.api_id, body.api_hash, rt.env_file)
        if rt.session:
            await rt.session.disconnect()
        rt.session = None
        return {"ok": True}

    @app.post("/api/config/change")
    async def change_config(body: ConfigChangeIn):
        if not body.confirm:
            raise ValueError("Cần xác nhận: đổi khoá API sẽ đăng xuất Telegram trên app này")
        if config.api_source(rt.env_file) == "env":
            raise HTTPException(409, "Khoá API đang lấy từ biến môi trường hệ thống; hãy đổi ở đó.")
        if rt.jobs.busy():
            raise HTTPException(409, "Đang có file tải lên / tải về. Chờ xong rồi đổi khoá.")
        config.validate_api(body.api_id, body.api_hash)
        await rt.change_api(body.api_id, body.api_hash)
        return {"ok": True}

    def _session():
        s = rt.get_session()
        if s is None:
            raise HTTPException(400, "Chưa cấu hình api_id / api_hash")
        return s

    async def _login(coro):
        try:
            return await coro
        except HTTPException:
            raise
        except Exception as e:  # noqa: BLE001
            raise HTTPException(400, _describe_error(e)) from e

    @app.post("/api/login/send-code")
    async def send_code(body: PhoneIn):
        await _login(_session().send_code(body.phone, force=body.force))
        return {"ok": True}

    @app.post("/api/login/code")
    async def login_code(body: CodeIn):
        result = await _login(_session().sign_in_code(body.code))
        if result == "ok":
            await rt.ensure_ready()
        return {"result": result}

    @app.post("/api/login/password")
    async def login_password(body: PasswordIn):
        await _login(_session().sign_in_password(body.password))
        await rt.ensure_ready()
        return {"result": "ok"}

    # ---- browsing --------------------------------------------------------
    @app.get("/api/list")
    async def list_folder(folder_id: int | None = None):
        svc = await rt.ensure_ready()
        folders, files = svc.catalog.list_folder(folder_id)
        return {
            "folders": [asdict(f) for f in folders],
            "files": [asdict(f) for f in files],
            "path": [{"id": f.id, "name": f.name} for f in svc.catalog.folder_path(folder_id)],
        }

    @app.get("/api/search")
    async def search(q: str):
        svc = await rt.ensure_ready()
        return [asdict(f) for f in svc.catalog.search(q)]

    @app.get("/api/folders/all")
    async def all_folders():
        svc = await rt.ensure_ready()
        out, stack = [], [(None, "")]
        while stack:
            fid, prefix = stack.pop()
            for f in svc.catalog.list_folder(fid)[0]:
                path = f"{prefix}{f.name}"
                out.append({"id": f.id, "path": path})
                stack.append((f.id, path + "/"))
        return sorted(out, key=lambda f: f["path"].casefold())

    # ---- folders ---------------------------------------------------------
    @app.post("/api/folders")
    async def create_folder(body: FolderIn):
        svc = await rt.ensure_ready()
        return asdict(svc.catalog.create_folder(body.name, body.parent_id))

    @app.patch("/api/folders/{folder_id}")
    async def patch_folder(folder_id: int, body: FolderPatch):
        svc = await rt.ensure_ready()
        old = svc.catalog.get_folder(folder_id)
        if body.name is not None:
            svc.catalog.rename_folder(folder_id, body.name)
        if body.move or body.parent_id is not None:
            svc.catalog.move_folder(folder_id, body.parent_id)
        undo_id = rt.add_undo("moves", [("folder", folder_id, old.parent_id, old.name)])
        return {**asdict(svc.catalog.get_folder(folder_id)), "undo_id": undo_id}

    @app.delete("/api/folders/{folder_id}")
    async def delete_folder(folder_id: int):
        svc = await rt.ensure_ready()
        await svc.delete_folder(folder_id)
        return {"ok": True}

    # ---- files -----------------------------------------------------------
    @app.post("/api/upload")
    async def upload(file: UploadFile = File(...), folder_id: int | None = Form(None),
                     password: str | None = Form(None)):
        svc = await rt.ensure_ready()
        if folder_id is not None:
            svc.catalog.get_folder(folder_id)
        name = Path(file.filename or "file").name
        tmp = rt.tmp_dir / f"up_{secrets.token_hex(8)}"

        def copy() -> int:
            with open(tmp, "wb") as out:
                shutil.copyfileobj(file.file, out, 1024 * 1024)
                return out.tell()
        size = await asyncio.to_thread(copy)

        async def work(job: Job) -> None:
            def progress(done: int, total: int) -> None:
                job.done, job.total = done, total
            try:
                await svc.upload(tmp, folder_id, name, password or None, progress)
            finally:
                tmp.unlink(missing_ok=True)

        job = rt.jobs.start("upload", name, size, work, _describe_error)
        return {"job_id": job.id}

    @app.post("/api/sync")
    async def sync():
        try:
            return {"imported": await rt.sync()}
        except HTTPException:
            raise
        except Exception as e:  # noqa: BLE001
            raise HTTPException(502, f"Không đồng bộ được: {_describe_error(e)}") from e

    @app.get("/api/jobs")
    async def jobs():
        return rt.jobs.list()

    @app.patch("/api/files/{file_id}")
    async def patch_file(file_id: int, body: FilePatch):
        svc = await rt.ensure_ready()
        old = svc.catalog.get_file(file_id)
        if body.name is not None:
            svc.catalog.rename_file(file_id, body.name)
        if body.move or body.folder_id is not None:
            svc.catalog.move_file(file_id, body.folder_id)
        undo_id = rt.add_undo("moves", [("file", file_id, old.folder_id, old.name)])
        return {**asdict(svc.catalog.get_file(file_id)), "undo_id": undo_id}

    # ---- thao tác hàng loạt (có hoàn tác) ---------------------------------
    @app.post("/api/batch/delete")
    async def batch_delete(body: BatchIn):
        svc = await rt.ensure_ready()
        batch = svc.catalog.trash(body.files, body.folders)
        return {"undo_id": rt.add_undo("trash", batch), "undo_seconds": rt.undo_seconds}

    @app.post("/api/batch/move")
    async def batch_move(body: BatchIn):
        svc = await rt.ensure_ready()
        moves = svc.catalog.move_items(body.files, body.folders, body.dest)
        return {"undo_id": rt.add_undo("moves", moves), "undo_seconds": rt.undo_seconds}

    @app.post("/api/batch/copy")
    async def batch_copy(body: BatchIn):
        svc = await rt.ensure_ready()
        cat = svc.catalog
        if body.dest is not None:
            dest_path = {p.id for p in cat.folder_path(body.dest)}
            if dest_path & set(body.folders):
                raise ValueError("Không thể sao chép thư mục vào chính nó hoặc thư mục con")
        for fid in body.files:
            cat.get_file(fid)
        for fid in body.folders:
            cat.get_folder(fid)
        made_files = [cat.copy_file(fid, body.dest).id for fid in body.files]
        made_folders = [cat.copy_folder(fid, body.dest).id for fid in body.folders]
        return {"undo_id": rt.add_undo("copy", (made_files, made_folders)), "undo_seconds": rt.undo_seconds}

    @app.post("/api/undo/{undo_id}")
    async def undo(undo_id: str):
        svc = await rt.ensure_ready()
        rec = rt.undos.pop(undo_id, None)
        if rec is None or rec[0] < time.monotonic():
            raise HTTPException(410, "Đã hết thời gian hoàn tác")
        _, kind, data = rec
        if kind == "trash":
            try:
                svc.catalog.restore(data)
            except ValueError as e:
                raise HTTPException(410, str(e)) from e
        elif kind == "moves":
            svc.catalog.undo_moves(data)
        elif kind == "copy":
            files, folders = data
            for fid in files:
                try:
                    await svc.delete_file(fid)
                except NotFound:
                    pass
            for fid in folders:
                try:
                    await svc.delete_folder(fid)
                except NotFound:
                    pass
        return {"ok": True}

    @app.delete("/api/files/{file_id}")
    async def delete_file(file_id: int):
        svc = await rt.ensure_ready()
        await svc.delete_file(file_id)
        return {"ok": True}

    @app.post("/api/files/{file_id}/prepare")
    async def prepare(file_id: int, body: PrepareIn):
        svc = await rt.ensure_ready()
        entry = svc.catalog.get_file(file_id)
        if entry.status != "ready":
            raise NotFound(file_id)
        rt.purge_downloads()

        async def work(job: Job) -> None:
            def progress(done: int, total: int) -> None:
                job.done, job.total = done, total
            token = secrets.token_hex(16)
            dest = rt.tmp_dir / f"dl_{token}"
            await svc.download(file_id, dest, body.password, progress)
            rt.downloads[token] = (dest, entry.name, time.time() + DOWNLOAD_TTL, body.inline)
            job.token = token

        job = rt.jobs.start("download", entry.name, entry.size, work, _describe_error)
        return {"job_id": job.id}

    @app.get("/api/downloads/{token}")
    async def get_download(token: str, inline: int = 0):
        item = rt.downloads.get(token)
        if not item or not item[0].exists():
            rt.downloads.pop(token, None)
            raise HTTPException(404, "Link tải đã hết hạn")
        path, name, _, reusable = item
        if inline and reusable:
            # FileResponse tự xử lý Range nên video tua được
            return FileResponse(path, media_type=preview_mime(name),
                                headers={"Content-Disposition": inline_disposition(name)})
        rt.downloads.pop(token, None)
        return FileResponse(path, filename=name, media_type="application/octet-stream",
                            background=BackgroundTask(path.unlink, missing_ok=True))

    @app.delete("/api/downloads/{token}")
    async def drop_download(token: str):
        item = rt.downloads.pop(token, None)
        if item:
            item[0].unlink(missing_ok=True)
        return {"ok": True}

    # ---- xem trước ---------------------------------------------------------
    @app.get("/api/files/{file_id}/thumb")
    async def thumb(file_id: int):
        svc = await rt.ensure_ready()
        data = await svc.thumbnail(file_id)
        if not data:
            raise HTTPException(404, "Không có ảnh thu nhỏ")
        return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})

    @app.get("/api/files/{file_id}/stream")
    async def stream(file_id: int, request: Request):
        svc = await rt.ensure_ready()
        entry = svc.catalog.get_file(file_id)
        if entry.status != "ready":
            raise NotFound(file_id)
        if entry.encrypted:
            raise HTTPException(400, "File mã hoá cần mật khẩu để xem")
        return _stream(svc, entry, request, inline_disposition(entry.name))

    # ---- dung lượng ------------------------------------------------------
    @app.get("/api/usage")
    async def usage():
        svc = await rt.ensure_ready()
        u = svc.catalog.usage()
        quota = _quota_bytes(svc.catalog.get_meta("quota_bytes_gb"), rt.env_file)
        used = u["stored"]
        disk = shutil.disk_usage(rt.data_dir)
        return {**u, "used": used, "quota": quota,
                "percent": round(100 * used / quota, 1) if quota else None,
                "remaining": max(quota - used, 0) if quota else None,
                "disk_free": disk.free, "disk_total": disk.total}

    @app.put("/api/usage/quota")
    async def set_quota(body: QuotaIn):
        svc = await rt.ensure_ready()
        gb = body.gb or 0
        if gb < 0 or gb > 1_000_000:
            raise ValueError("Giới hạn không hợp lệ")
        svc.catalog.set_meta("quota_bytes_gb", str(gb))
        return await usage()

    # ---- link chia sẻ (chủ tài khoản quản lý) ------------------------------
    @app.post("/api/shares")
    async def create_share(body: ShareIn):
        svc = await rt.ensure_ready()
        expires = time.time() + body.days * 86400 if body.days else None
        token = svc.catalog.create_share(body.kind, body.id, expires)
        return {"token": token, "path": f"/s/{token}"}

    @app.get("/api/shares")
    async def list_shares():
        svc = await rt.ensure_ready()
        return svc.catalog.list_shares()

    @app.delete("/api/shares/{token}")
    async def delete_share(token: str):
        svc = await rt.ensure_ready()
        svc.catalog.delete_share(token)
        return {"ok": True}

    # ---- trang công khai: chỉ đọc, chỉ trong phạm vi được chia sẻ ----------
    def _share(svc: DriveService, token: str) -> tuple[str, int]:
        sh = svc.catalog.get_share(token)
        if sh is None:
            raise NotFound(token)
        return sh

    def _public_file(svc: DriveService, token: str, file_id: int):
        kind, item_id = _share(svc, token)
        cat = svc.catalog
        entry = cat.get_file(file_id)
        if entry.status != "ready" or entry.encrypted or not cat.item_alive("file", file_id):
            raise NotFound(file_id)
        if kind == "file" and file_id != item_id:
            raise NotFound(file_id)
        if kind == "folder" and not cat.in_tree(entry.folder_id, item_id):
            raise NotFound(file_id)
        return entry

    @app.get("/api/public/{token}/list")
    async def public_list(token: str, folder_id: int | None = None):
        svc = await rt.ensure_ready()
        cat = svc.catalog
        kind, item_id = _share(svc, token)
        pub_file = lambda f: {"id": f.id, "name": f.name, "size": f.size, "created_at": f.created_at}  # noqa: E731
        if kind == "file":
            if folder_id is not None:
                raise NotFound(folder_id)
            f = cat.get_file(item_id)
            return {"kind": "file", "name": f.name, "path": [], "folders": [], "files": [pub_file(f)]}
        fid = item_id if folder_id is None else folder_id
        if not cat.in_tree(fid, item_id):
            raise NotFound(fid)
        folders, files = cat.list_folder(fid)
        full = cat.folder_path(fid)
        root_idx = next(i for i, x in enumerate(full) if x.id == item_id)
        return {
            "kind": "folder", "name": full[root_idx].name,
            "path": [{"id": x.id, "name": x.name} for x in full[root_idx + 1:]],
            "folders": [{"id": x.id, "name": x.name} for x in folders],
            "files": [pub_file(f) for f in files if not f.encrypted],
        }

    @app.get("/api/public/{token}/files/{file_id}/download")
    async def public_download(token: str, file_id: int, request: Request):
        svc = await rt.ensure_ready()
        entry = _public_file(svc, token, file_id)
        return _stream(svc, entry, request, f"attachment; filename*=utf-8''{quote(entry.name)}")

    @app.get("/api/public/{token}/files/{file_id}/stream")
    async def public_stream(token: str, file_id: int, request: Request):
        svc = await rt.ensure_ready()
        entry = _public_file(svc, token, file_id)
        return _stream(svc, entry, request, inline_disposition(entry.name))

    @app.get("/api/public/{token}/files/{file_id}/thumb")
    async def public_thumb(token: str, file_id: int):
        svc = await rt.ensure_ready()
        _public_file(svc, token, file_id)
        data = await svc.thumbnail(file_id)
        if not data:
            raise HTTPException(404, "Không có ảnh thu nhỏ")
        return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})

    @app.get("/s/{token}")
    async def share_page(token: str):
        return FileResponse(STATIC_DIR / "share.html", media_type="text/html",
                            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})

    def _stream(svc: DriveService, entry, request: Request, disposition: str):
        headers = {"Accept-Ranges": "bytes", "Content-Disposition": disposition}
        try:
            rng = parse_range(request.headers.get("range"), entry.size)
        except ValueError:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{entry.size}"})
        start, end = rng or (0, entry.size - 1)
        headers["Content-Length"] = str(max(0, end - start + 1))
        if rng:
            headers["Content-Range"] = f"bytes {start}-{end}/{entry.size}"
        body = svc.read_range(entry.id, start, end) if entry.size else iter(())
        return StreamingResponse(body, status_code=206 if rng else 200,
                                 media_type=preview_mime(entry.name), headers=headers)

    if STATIC_DIR.exists():
        app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
    return app
