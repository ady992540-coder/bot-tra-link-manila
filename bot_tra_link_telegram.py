"""Bot tự trả lời tin nhắn riêng trên Telegram @manila_xiuche2026 và @xiuche_gaigoi2025.

MỤC ĐÍCH:
    Khi bất kì ai nhắn tin riêng vào một trong hai tài khoản:
        @manila_xiuche2026   (SĐT +56 9 4132 4757)
        @xiuche_gaigoi2025
    mà gửi một nội dung bất kì (chữ, emoji, sticker, ảnh, tệp...), bot tự động:
        1. Người thường       → gửi đường link https://t.me/xiuche_gaigoi_manila_05
        2. Nhân viên (username có trong tab 'update_attendance' của Google Sheet
           master) → gửi tin yêu cầu cập nhật @update_available_everyhour_bot
        3. @Lu3927            → KHÔNG gửi bất kì tin nhắn nào (cấm tuyệt đối)

ĐIỀU KIỆN GỬI:
    - Chỉ người đó thực sự gửi tin nhắn / biểu tượng / sticker / ảnh trước.
    - Chỉ tin nhắn riêng tư (không trả lời nhóm, kênh).
    - Không trả lời chính mình, không trả lời tài khoản bot.
    - Mặc định mỗi người chỉ nhận 1 lần cho mỗi loại phản hồi, và chỉ được
      nhận lại sau 6 giờ (đổi bằng "chi_gui_mot_lan" / "giay_nhan_lai"
      trong bot_tra_link_config.json).
    - Danh sách "cam_tuyet_doi" + mặc định @Lu3927 không bao giờ nhận tin.

CÁCH DÙNG:
    python bot_tra_link_telegram.py --check          # kiểm tra session + cấu hình
    python bot_tra_link_telegram.py --selftest       # tự kiểm tra logic (không cần mạng)
    python bot_tra_link_telegram.py --dry-run        # chạy thử, chỉ ghi nhật ký, không gửi thật
    python bot_tra_link_telegram.py                  # chạy thật, giữ máy bật để bot trả lời
    python bot_tra_link_telegram.py --xem-da-gui     # xem danh sách người đã nhận tin
    python bot_tra_link_telegram.py --xoa-nguoi 123456  # xóa 1 người để họ nhận lại
    python bot_tra_link_telegram.py --xuat-session   # in session string để đưa lên Render
    python bot_tra_link_telegram.py --cap-nhat-nhan-vien  # tải lại danh sách nhân viên

CẤU HÌNH:
    File bot_tra_link_config.json (xem DEFAULT_CONFIG bên dưới).
    Session lấy từ telegram_control.py (mặc định tài khoản manila_xiuche2026).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import re
import sys
import threading
import time
import uuid
from collections import deque
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from telethon import TelegramClient, events
from telethon.errors import FloodWaitError, RPCError
from telethon.sessions import StringSession
from telethon.tl.types import User

BASE = Path(__file__).resolve().parent
CONFIG_FILE = BASE / "bot_tra_link_config.json"
CAM_TUYET_DOI_MAC_DINH = ["lu3927"]
ACCOUNT_SESSION_SQLITE = {
    "xiuche_gaigoi2025": "5327980281",
}
MAU_TIN_NHAN_NHAN_VIEN = (
    "Hi {ten} 👋\n\n"
    "Please update your availability on @update_available_everyhour_bot now:\n"
    "1. Open @update_available_everyhour_bot and press Start.\n"
    "2. Choose your status (Available / Not Available / Rest / Off duty).\n\n"
    "Thank you! 🙏"
)
DEFAULT_CONFIG = {
    "tai_khoan": "manila_xiuche2026",
    "tai_khoan_thu_hai": "xiuche_gaigoi2025",
    "link": "https://t.me/xiuche_gaigoi_manila_05",
    "mau_tin_nhan": "{link}",
    "mau_tin_nhan_nhan_vien": MAU_TIN_NHAN_NHAN_VIEN,
    "chi_gui_mot_lan": True,
    "giay_nhan_lai": 21600,
    "bo_qua_nguoi_dung": [],
    "cam_tuyet_doi": ["@Lu3927"],
    "file_trang_thai": "logs/bot_tra_link_trang_thai.json",
    "file_nhat_ky": "logs/bot_tra_link.log",
    "nhan_vien": {
        "bat": True,
        "spreadsheet_id": "103uW3heFVkI04ZztceLELQHSRqXJZhX85mkPg6oiIyA",
        "ten_tab": "update_attendance",
        "gid": 1448034609,
        "cot_username": "USERNAME",
        "cache_giay": 600,
        "file_cache": "bot_tra_link_nhan_vien.json",
    },
    "nhac_chua_tra_loi": {
        "bat": True,
        "tai_khoan_thu_hai": "xiuche_gaigoi2025",
        "bien_moi_truong_session_thu_hai": "TELEGRAM_SESSION_2",
        "thoi_gian_cho_giay": 180,
        "bo_qua_tra_loi_tu_dong": True,
        "toi_da_cuoc_moi_ngay": 20,
        "nhac_lai_sau_giay": 1800,
        "nguoi_nhan_bao": "doi_dien",
        "bo_qua_nguoi_dung": [],
    },
}


# ----------------------------- Tiện ích -----------------------------
def bay_gio() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _doc_file_env(path: Path) -> dict:
    data = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                data[k.strip()] = v.strip().strip('"').strip("'")
    return data


def doc_cau_hinh_telegram(tai_khoan: str | None = None,
                          bien_session: str = "TELEGRAM_SESSION") -> dict:
    """Lấy api_id/api_hash/session theo thứ tự ưu tiên.

    1. Biến môi trường (mặc định TELEGRAM_SESSION; tài khoản 2 dùng
       TELEGRAM_SESSION_2) + TELEGRAM_API_ID + TELEGRAM_API_HASH.
    2. File telegram_sessions.json (nhiều tài khoản).
    3. File telegram_session.env hoặc telegram_api.env.
    4. Session SQLite <tài khoản>_session.session.
    """
    if os.getenv(bien_session, "").strip():
        api_id = os.getenv("TELEGRAM_API_ID", "").strip()
        api_hash = os.getenv("TELEGRAM_API_HASH", "").strip()
        if not api_id.isdigit() or not api_hash:
            raise SystemExit("🔴 Thiếu TELEGRAM_API_ID / TELEGRAM_API_HASH "
                             "khi dùng session từ biến môi trường.")
        return {"api_id": int(api_id), "api_hash": api_hash,
                "session": os.environ[bien_session].strip()}

    json_path = BASE / "telegram_sessions.json"
    if json_path.exists():
        data = json.loads(json_path.read_text(encoding="utf-8"))
        name = tai_khoan or (
            "manila_xiuche2026" if "manila_xiuche2026" in data else next(iter(data)))
        if name in data:
            cfg = dict(data[name])
            if not cfg.get("session"):
                cfg["sqlite"] = cfg.get("sqlite") or f"{name}_session"
            return cfg

    env = _doc_file_env(BASE / "telegram_api.env")
    env.update({k: v for k, v in _doc_file_env(BASE / "telegram_session.env").items()
                if v})
    api_id = env.get("TELEGRAM_API_ID", "").strip()
    api_hash = env.get("TELEGRAM_API_HASH", "").strip()
    name = tai_khoan or "manila_xiuche2026"

    # Tài khoản CSKH phụ có session SQLite riêng trong login_sessions/.
    sid = ACCOUNT_SESSION_SQLITE.get(name.strip().lower())
    if sid:
        sqlite_path = BASE / "login_sessions" / f"{sid}.session"
        if sqlite_path.is_file():
            if not api_id.isdigit() or not api_hash:
                raise SystemExit("🔴 Chưa có TELEGRAM_API_ID / TELEGRAM_API_HASH "
                                 "trong telegram_api.env.")
            return {"api_id": int(api_id), "api_hash": api_hash,
                    "sqlite": str(sqlite_path)}

    if not api_id.isdigit() or not api_hash:
        raise SystemExit("🔴 Chưa có TELEGRAM_API_ID / TELEGRAM_API_HASH "
                         "trong biến môi trường hoặc telegram_api.env.")
    if env.get("TELEGRAM_SESSION", "").strip() and (
            not tai_khoan or tai_khoan == "manila_xiuche2026"):
        return {"api_id": int(api_id), "api_hash": api_hash,
                "session": env["TELEGRAM_SESSION"].strip()}
    if tai_khoan and tai_khoan != "manila_xiuche2026":
        raise SystemExit(f"🔴 Không có session cho tài khoản '{tai_khoan}'.")
    return {"api_id": int(api_id), "api_hash": api_hash,
            "sqlite": str(BASE / f"{name}_session")}


def tao_client(cfg: dict) -> TelegramClient:
    session = StringSession(cfg["session"]) if cfg.get("session") else str(cfg["sqlite"])
    return TelegramClient(session, cfg["api_id"], cfg["api_hash"])


def duong_dan_tuong_doi(value: str) -> Path:
    p = Path(value)
    return p if p.is_absolute() else BASE / p


def chuan_hoa_username(value) -> str:
    s = str(value or "").strip()
    m = re.search(r"t\.me/([A-Za-z0-9_]+)", s)
    if m:
        s = m.group(1)
    return s.lstrip("@").strip().lower()


class CamGui:
    """Danh sách tài khoản TUYỆT ĐỐI không được gửi bất kì tin nhắn nào."""

    def __init__(self, ds_username=None):
        self.usernames: set[str] = set(CAM_TUYET_DOI_MAC_DINH)
        self.ids: set[int] = set()
        self.da_tra_cuu_id = False
        for x in ds_username or []:
            u = chuan_hoa_username(x)
            if u:
                self.usernames.add(u)

    def them_id(self, uid) -> None:
        try:
            n = int(uid)
        except (TypeError, ValueError):
            return
        if n > 0:
            self.ids.add(n)

    def bi_cam(self, *, username=None, id=None, target=None) -> bool:
        if username and chuan_hoa_username(username) in self.usernames:
            return True
        for x in (id, target):
            if x is None or isinstance(x, bool):
                continue
            if isinstance(x, int) or (
                    isinstance(x, str) and x.strip().lstrip("-").isdigit()):
                try:
                    if int(x) in self.ids:
                        return True
                except (TypeError, ValueError):
                    pass
                continue
            if isinstance(x, str):
                t = x.strip()
                if t.lower() in ("me", "self"):
                    continue
                if chuan_hoa_username(t) in self.usernames:
                    return True
        return False


def tim_file_service_account() -> Path | None:
    ung_vien = []
    env_path = os.getenv("GOOGLE_CREDENTIALS_FILE", "").strip()
    if env_path:
        ung_vien.append(Path(env_path))
    ung_vien.extend([Path("/etc/secrets/fb_sheet_sa.json"),
                     BASE / "fb_sheet_sa.json"])
    for p in ung_vien:
        if p.is_file():
            return p
    raw = (os.getenv("GOOGLE_CREDENTIALS", "")
           or os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON", "")).strip()
    if raw:
        dich = Path("/tmp/fb_sheet_sa_bot_tra_link.json")
        try:
            dich.write_text(raw, encoding="utf-8")
            return dich
        except OSError:
            return None
    return None


class DanhSachNhanVien:
    """Danh sách username nhân viên từ tab update_attendance (Google Sheet)."""

    def __init__(self, cfg: dict, logger: logging.Logger, base: Path = BASE):
        mac_dinh = DEFAULT_CONFIG["nhan_vien"]
        self.bat = bool(cfg.get("bat", mac_dinh["bat"]))
        self.spreadsheet_id = str(
            cfg.get("spreadsheet_id") or mac_dinh["spreadsheet_id"])
        self.ten_tab = str(cfg.get("ten_tab") or mac_dinh["ten_tab"])
        self.gid = cfg.get("gid", mac_dinh["gid"])
        self.cot_username = str(
            cfg.get("cot_username") or mac_dinh["cot_username"])
        self.cache_giay = max(30, int(cfg.get("cache_giay", mac_dinh["cache_giay"])))
        raw_file = str(cfg.get("file_cache") or mac_dinh["file_cache"])
        p = Path(raw_file)
        self.file_cache = p if p.is_absolute() else base / p
        self.logger = logger
        self.du_lieu: dict[str, dict] = {}
        self.luc_cap_nhat = 0.0
        self._lock = asyncio.Lock()
        self._nap_file_cache()

    def _nap_file_cache(self) -> None:
        if not self.file_cache.exists():
            return
        try:
            raw = json.loads(self.file_cache.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        ds = raw.get("nhan_vien", raw) if isinstance(raw, dict) else {}
        if isinstance(ds, dict):
            self.du_lieu = {chuan_hoa_username(k): v for k, v in ds.items()
                            if chuan_hoa_username(k)}

    def _luu_file_cache(self) -> None:
        try:
            self.file_cache.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.file_cache.with_suffix(self.file_cache.suffix + ".tmp")
            tmp.write_text(json.dumps({
                "cap_nhat": bay_gio(),
                "spreadsheet_id": self.spreadsheet_id,
                "ten_tab": self.ten_tab,
                "gid": self.gid,
                "cot_username": self.cot_username,
                "nhan_vien": self.du_lieu,
            }, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self.file_cache)
        except OSError as e:
            self.logger.warning("🟡 Không lưu được cache nhân viên: %s", e)

    def _tai_tu_sheet(self) -> dict[str, dict]:
        from google.oauth2.service_account import Credentials
        from googleapiclient.discovery import build

        sa = tim_file_service_account()
        if sa is None:
            raise RuntimeError(
                "Chưa có file Service Account (GOOGLE_CREDENTIALS_FILE "
                "hoặc fb_sheet_sa.json)")
        creds = Credentials.from_service_account_file(
            str(sa),
            scopes=["https://www.googleapis.com/auth/spreadsheets.readonly"])
        svc = build("sheets", "v4", credentials=creds, cache_discovery=False)
        rows = svc.spreadsheets().values().get(
            spreadsheetId=self.spreadsheet_id,
            range=f"'{self.ten_tab}'!A1:Z",
        ).execute().get("values", [])
        if not rows:
            raise RuntimeError(f"Tab '{self.ten_tab}' rỗng")
        header = [str(h).strip().lower() for h in rows[0]]
        cot = 3
        can = self.cot_username.strip().lower()
        if can in header:
            cot = header.index(can)
        else:
            for i, h in enumerate(header):
                if can in h:
                    cot = i
                    break
        ket_qua: dict[str, dict] = {}
        for r in rows[1:]:
            if len(r) <= cot:
                continue
            u = chuan_hoa_username(r[cot])
            if not u or u in ("không có", "khong co", "-"):
                continue
            ma = str(r[0]).strip() if r else ""
            ket_qua[u] = {"ma": ma, "username": u}
        if not ket_qua:
            raise RuntimeError(f"Tab '{self.ten_tab}' chưa có username nhân viên")
        return ket_qua

    async def lam_moi_neu_can(self, bat_buoc: bool = False) -> None:
        if not self.bat:
            return
        if not bat_buoc and time.monotonic() - self.luc_cap_nhat < self.cache_giay:
            return
        async with self._lock:
            if not bat_buoc and \
                    time.monotonic() - self.luc_cap_nhat < self.cache_giay:
                return
            try:
                du_lieu = await asyncio.to_thread(self._tai_tu_sheet)
                self.du_lieu = du_lieu
                self.luc_cap_nhat = time.monotonic()
                self._luu_file_cache()
                self.logger.info("🟢 Đã cập nhật danh sách nhân viên: %s người",
                                 len(self.du_lieu))
            except Exception as e:  # noqa: BLE001
                cho = min(60, self.cache_giay)
                self.luc_cap_nhat = time.monotonic() - self.cache_giay + cho
                self.logger.warning(
                    "🟡 Không đọc được danh sách nhân viên trên Sheet (%s); "
                    "dùng %s người đã lưu, thử lại sau %s giây.",
                    e, len(self.du_lieu), cho)

    def la_nhan_vien(self, username) -> bool:
        return bool(self.bat and chuan_hoa_username(username) in self.du_lieu)

    def thong_tin(self, username) -> dict:
        return self.du_lieu.get(chuan_hoa_username(username), {})


def co_session_tai_khoan(tai_khoan: str, bien_session: str = "") -> bool:
    if bien_session and os.getenv(bien_session, "").strip():
        return True
    try:
        doc_cau_hinh_telegram(
            tai_khoan, bien_session=bien_session or "TELEGRAM_SESSION")
        return True
    except SystemExit:
        return False


def ten_tai_khoan_thu_hai(cfg: dict) -> str:
    nhac = cfg.get("nhac_chua_tra_loi")
    if not isinstance(nhac, dict):
        nhac = {}
    return str(cfg.get("tai_khoan_thu_hai")
               or nhac.get("tai_khoan_thu_hai")
               or "xiuche_gaigoi2025").lstrip("@")


def doc_cau_hinh(path: Path = CONFIG_FILE) -> dict:
    cfg = dict(DEFAULT_CONFIG)
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                cfg.update(raw)
        except (OSError, json.JSONDecodeError) as e:
            raise SystemExit(f"🔴 Không đọc được {path.name}: {e}")
    link = str(cfg.get("link") or "").strip()
    if not link.startswith("https://t.me/") and not link.startswith("http://t.me/"):
        raise SystemExit(f"🔴 Link trong cấu hình không hợp lệ: {link!r}")
    if not str(cfg.get("mau_tin_nhan") or "").strip():
        raise SystemExit("🔴 'mau_tin_nhan' trong cấu hình đang để trống.")
    cfg["link"] = link
    return cfg


def thiet_lap_nhat_ky(file_nhat_ky: str) -> logging.Logger:
    # Console Windows mặc định không in được tiếng Việt/emoji -> chuyển UTF-8.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    logger = logging.getLogger("bot_tra_link")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    fmt = logging.Formatter("%(asctime)s | %(levelname)s | %(message)s",
                            "%d/%m/%Y %H:%M:%S")

    try:
        path = duong_dan_tuong_doi(file_nhat_ky)
        path.parent.mkdir(parents=True, exist_ok=True)
        fh = logging.FileHandler(path, encoding="utf-8")
        fh.setFormatter(fmt)
        logger.addHandler(fh)
    except OSError:
        pass

    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    logger.addHandler(sh)
    return logger


def mo_ta_loai_tin(message) -> str:
    if getattr(message, "sticker", None) is not None:
        return "sticker"
    if getattr(message, "photo", None) is not None:
        return "ảnh"
    if getattr(message, "gif", None) is not None:
        return "GIF"
    if getattr(message, "voice", None) is not None:
        return "ghi âm"
    if getattr(message, "video", None) is not None:
        return "video"
    if getattr(message, "media", None) is not None:
        return "tệp/media"
    return "chữ/emoji"


class KhoTrangThai:
    """Nhớ những người đã nhận link để không gửi lặp lại."""

    def __init__(self, path: Path):
        self.path = path
        self.da_gui: dict = {}
        self.nap()

    def nap(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            data = raw.get("da_gui", {}) if isinstance(raw, dict) else {}
            if isinstance(data, dict):
                self.da_gui = data
        except (OSError, json.JSONDecodeError):
            self.da_gui = {}

    def luu(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        data = {"cap_nhat": bay_gio(), "da_gui": self.da_gui}
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)


# ----------------------------- Logic chính -----------------------------
class BoTraLink:
    def __init__(self, cfg: dict, logger: logging.Logger, dry_run: bool = False,
                 tai_khoan: str = "", nhan_vien=None, cam_gui=None, kho=None):
        self.cfg = cfg
        self.logger = logger
        self.dry_run = dry_run
        self.tai_khoan = chuan_hoa_username(tai_khoan or cfg.get("tai_khoan") or "")
        self.link = cfg["link"]
        self.chi_gui_mot_lan = bool(cfg.get("chi_gui_mot_lan", True))
        self.giay_nhan_lai = max(0, int(cfg.get(
            "giay_nhan_lai", DEFAULT_CONFIG["giay_nhan_lai"])))
        self.bo_qua = {str(x).strip().lower() for x in cfg.get("bo_qua_nguoi_dung", [])
                       if str(x).strip()}
        self.cam_gui = cam_gui if cam_gui is not None else CamGui(
            cfg.get("cam_tuyet_doi"))
        if nhan_vien is None:
            nv_cfg = dict(DEFAULT_CONFIG["nhan_vien"])
            if isinstance(cfg.get("nhan_vien"), dict):
                nv_cfg.update(cfg["nhan_vien"])
            nhan_vien = DanhSachNhanVien(nv_cfg, logger)
        self.nhan_vien = nhan_vien
        self.kho = kho if kho is not None else KhoTrangThai(
            duong_dan_tuong_doi(
                str(cfg.get("file_trang_thai")
                    or DEFAULT_CONFIG["file_trang_thai"])))
        self.me_id: int | None = None
        self.dang_xu_ly: set[str] = set()
        self.tin_tu_dong_ids: set[int] = set()

    def tao_noi_dung(self) -> str:
        mau = str(self.cfg.get("mau_tin_nhan") or "{link}")
        return mau.replace("{link}", self.link)

    def tao_noi_dung_nhan_vien(self, ten: str = "", ma: str = "",
                               username: str = "") -> str:
        mau = str(self.cfg.get("mau_tin_nhan_nhan_vien")
                  or DEFAULT_CONFIG["mau_tin_nhan_nhan_vien"])
        if not ten:
            ten = f"KTV {ma}" if ma else "bạn"
        return (mau.replace("{ten}", ten).replace("{ma}", ma or "")
                .replace("{username}", username or ""))

    def _khoa_luu(self, uid: str, loai: str) -> str:
        return f"{self.tai_khoan}:{loai}:{uid}"

    def _ban_ghi_da_gui(self, uid: str, loai: str):
        info = self.kho.da_gui.get(self._khoa_luu(uid, loai))
        if info is not None:
            return info
        # Tương thích dữ liệu cũ: khóa chỉ có uid, thuộc tài khoản chính.
        if (loai == "link" and uid in self.kho.da_gui
                and self.tai_khoan == chuan_hoa_username(
                    self.cfg.get("tai_khoan") or "manila_xiuche2026")):
            return self.kho.da_gui.get(uid)
        return None

    def _da_nhan_roi(self, uid: str, loai: str) -> bool:
        info = self._ban_ghi_da_gui(uid, loai)
        if not info:
            return False
        if self.giay_nhan_lai <= 0:
            return True
        luc = info.get("luc_gui")
        if not isinstance(luc, (int, float)):
            try:
                luc = datetime.fromisoformat(
                    str(info.get("thoi_gian") or "")).timestamp()
            except ValueError:
                return True
        return (time.time() - float(luc)) < self.giay_nhan_lai

    async def xu_ly_tin_nhan(self, event) -> str:
        # 1) Chỉ tin nhắn riêng tư, không phải tin do chính tài khoản gửi đi.
        if not getattr(event, "is_private", False) or getattr(event, "out", False):
            return "bo_qua_khong_phai_tin_rieng"
        message = event.message
        if getattr(message, "action", None) is not None:
            return "bo_qua_tin_he_thong"

        # 2) Điều kiện bắt buộc: họ phải gửi nội dung (chữ, emoji, sticker, ảnh...).
        co_chu = bool((getattr(message, "text", "") or "").strip())
        co_media = any(getattr(message, k, None) is not None for k in (
            "media", "sticker", "photo", "gif", "voice", "video"))
        if not (co_chu or co_media):
            return "bo_qua_khong_co_noi_dung"

        # 3) Xác định người gửi.
        try:
            nguoi = await event.get_sender()
        except Exception as e:  # noqa: BLE001
            self.logger.warning("🟡 Không lấy được người gửi: %s", e)
            return "loi_khong_lay_duoc_nguoi_gui"
        if nguoi is None:
            return "bo_qua_khong_ro_nguoi_gui"
        if self.me_id and getattr(nguoi, "id", None) == self.me_id:
            return "bo_qua_tin_cua_chinh_minh"
        if getattr(nguoi, "bot", False):
            return "bo_qua_tai_khoan_bot"

        uid = str(getattr(nguoi, "id", "") or "").strip()
        if not uid:
            return "bo_qua_khong_co_id"
        username = (getattr(nguoi, "username", None) or "").strip()
        if self.cam_gui.bi_cam(username=username, id=uid):
            self.logger.info(
                "⛔ Bỏ qua tin từ @%s (ID %s) — nằm trong danh sách CẤM TUYỆT ĐỐI",
                username or "không có username", uid)
            return "bo_qua_cam_tuyet_doi"
        ten = " ".join(x for x in (
            getattr(nguoi, "first_name", "") or "",
            getattr(nguoi, "last_name", "") or "",
        ) if x).strip()

        khoa = {uid, username.lower()}
        if username:
            khoa.add(f"@{username}".lower())
        if khoa & self.bo_qua:
            return "bo_qua_trong_danh_sach"

        # 4) Nhân viên (username có trong tab update_attendance) → nhắc cập nhật bot.
        if self.nhan_vien.bat:
            await self.nhan_vien.lam_moi_neu_can()
        la_nv = self.nhan_vien.la_nhan_vien(username)
        loai = "nv" if la_nv else "link"

        # 5) Mỗi người chỉ nhận 1 lần mỗi loại (nếu bật chi_gui_mot_lan).
        if self.chi_gui_mot_lan and self._da_nhan_roi(uid, loai):
            return "da_gui_truoc_do"
        xu_ly_key = f"{loai}:{uid}"
        if xu_ly_key in self.dang_xu_ly:
            return "dang_xu_ly"

        self.dang_xu_ly.add(xu_ly_key)
        try:
            if la_nv:
                info_nv = self.nhan_vien.thong_tin(username)
                noi_dung = self.tao_noi_dung_nhan_vien(
                    ten="", ma=str(info_nv.get("ma") or ""), username=username)
            else:
                noi_dung = self.tao_noi_dung()
            if self.dry_run:
                self.logger.info(
                    "🧪 DRY-RUN sẽ gửi cho %s | %s | @%s | loại phản hồi: %s | nội dung: %s",
                    uid, ten or "(không tên)", username or "-",
                    "yêu cầu cập nhật bot" if la_nv else "link", noi_dung)
                return "dry_run"

            msg = await self._gui_kem_thu_lai(event, uid, noi_dung, username=username)
            if msg is None:
                return "bo_qua_cam_tuyet_doi"
            if getattr(msg, "id", None):
                self.tin_tu_dong_ids.add(msg.id)
            self.kho.da_gui[self._khoa_luu(uid, loai)] = {
                "ten": ten,
                "username": username,
                "tai_khoan": self.tai_khoan,
                "thoi_gian": bay_gio(),
                "luc_gui": time.time(),
                "loai_tin": mo_ta_loai_tin(message),
                "loai_phan_hoi": "nhân viên" if la_nv else "link",
            }
            self.kho.luu()
            if la_nv:
                self.logger.info(
                    "🟢 Đã gửi yêu cầu cập nhật @update_available_everyhour_bot "
                    "cho nhân viên %s | %s | @%s",
                    uid, ten or "(không tên)", username or "-")
            else:
                self.logger.info(
                    "🟢 Đã gửi link cho %s | %s | @%s | loại tin: %s",
                    uid, ten or "(không tên)", username or "-",
                    mo_ta_loai_tin(message))
            return "da_gui"
        except FloodWaitError as e:
            self.logger.warning("⏳ Telegram yêu cầu chờ %s giây (FloodWait).", e.seconds)
            return "flood_wait"
        except (RPCError, ValueError, OSError) as e:
            self.logger.error("🔴 Lỗi gửi tin cho %s: %s", uid, e)
            return "loi_gui"
        finally:
            self.dang_xu_ly.discard(xu_ly_key)

    async def _gui_kem_thu_lai(self, event, uid: str, noi_dung: str,
                               username: str = ""):
        if self.cam_gui.bi_cam(username=username, id=uid):
            self.logger.info("⛔ Chặn gửi vì người nhận thuộc danh sách CẤM TUYỆT ĐỐI")
            return None
        try:
            return await event.respond(noi_dung, link_preview=True)
        except FloodWaitError as e:
            self.logger.warning("⏳ FloodWait %s giây khi gửi cho %s, thử lại...",
                                e.seconds, uid)
            await asyncio.sleep(e.seconds + 1)
            return await event.respond(noi_dung, link_preview=True)


# ------------------------ Nhắc khách chưa trả lời ------------------------
class KhoHangDoiCuocGoi:
    """Hàng chờ cuộc gọi nhắc + kết quả trả về từ điện thoại Android."""

    def __init__(self, logger: logging.Logger | None = None):
        self.logger = logger or logging.getLogger("bot_tra_link")
        self._lock = threading.Lock()
        self.cho: list[dict] = []
        self.dang_goi: dict[str, dict] = {}
        self.ket_qua: list[tuple[dict, str]] = []
        self.da_xong: deque = deque(maxlen=200)
        self.da_huy: dict[str, str] = {}

    def them(self, item: dict) -> bool:
        with self._lock:
            for x in self.cho:
                if (x.get("chat_id") == item.get("chat_id")
                        and x.get("tai_khoan") == item.get("tai_khoan")):
                    x.update({k: v for k, v in item.items()
                              if not k.startswith("_")})
                    return False
            for x in self.dang_goi.values():
                if (x.get("chat_id") == item.get("chat_id")
                        and x.get("tai_khoan") == item.get("tai_khoan")):
                    return False
            item = dict(item)
            item["id"] = item.get("id") or uuid.uuid4().hex[:12]
            item["tao_luc"] = bay_gio()
            self.cho.append(item)
            return True

    def lay_tat_ca_dang_cho(self) -> list[dict]:
        """Danh sách khách đang chờ gọi + đang gọi (để nhắn tin liệt kê)."""
        with self._lock:
            items = list(self.cho) + list(self.dang_goi.values())
            return [{k: v for k, v in x.items() if not k.startswith("_")}
                    for x in items]

    def lay(self) -> dict | None:
        with self._lock:
            now = time.time()
            for cid, item in list(self.dang_goi.items()):
                if now - float(item.get("_giao_luc", 0)) > 90:
                    self.dang_goi.pop(cid, None)
                    self.cho.append(item)
            if not self.cho:
                return None
            item = self.cho.pop(0)
            item["_giao_luc"] = now
            self.dang_goi[item["id"]] = item
            return {k: v for k, v in item.items() if not k.startswith("_")}

    def nhan_ket_qua(self, id_cuoc: str, trang_thai: str) -> dict | None:
        with self._lock:
            item = self.dang_goi.pop(id_cuoc, None)
            if item is None:
                for x in list(self.cho):
                    if x.get("id") == id_cuoc:
                        self.cho.remove(x)
                        item = x
                        break
            if item is None:
                return None
            sach = {k: v for k, v in item.items() if not k.startswith("_")}
            self.ket_qua.append((sach, trang_thai))
            self.da_xong.appendleft({**sach, "ket_qua": trang_thai,
                                     "xong_luc": bay_gio()})
            return sach

    def huy_chat(self, chat_id, tai_khoan: str, ly_do: str = "") -> bool:
        """Hủy cuộc gọi nhắc của một chat (ví dụ khách đã được trả lời)."""
        tk = str(tai_khoan or "").lstrip("@").lower()
        with self._lock:
            da_huy_it = False
            for ds in (self.cho, list(self.dang_goi.values())):
                for x in list(ds):
                    if x.get("chat_id") != chat_id:
                        continue
                    if tk and str(x.get("tai_khoan") or "").lstrip("@").lower() != tk:
                        continue
                    if ds is self.cho:
                        self.cho.remove(x)
                    else:
                        self.dang_goi.pop(x.get("id"), None)
                    if x.get("id"):
                        self.da_huy[x["id"]] = ly_do or "đã hủy"
                        if len(self.da_huy) > 500:
                            self.da_huy.pop(next(iter(self.da_huy)))
                    da_huy_it = True
            return da_huy_it

    def trang_thai(self, id_cuoc: str) -> dict | None:
        """Cho biết cuộc gọi nhắc này còn cần gọi tiếp không."""
        with self._lock:
            if id_cuoc in self.dang_goi:
                return {"con_can_goi": True, "ly_do": "đang gọi"}
            for x in self.cho:
                if x.get("id") == id_cuoc:
                    return {"con_can_goi": True, "ly_do": "đang chờ gọi"}
            if id_cuoc in self.da_huy:
                return {"con_can_goi": False, "ly_do": self.da_huy[id_cuoc]}
            for x in self.da_xong:
                if x.get("id") == id_cuoc:
                    return {"con_can_goi": False, "ly_do": "đã gọi xong"}
        return None

    def lay_ket_qua(self) -> list[tuple[dict, str]]:
        with self._lock:
            kq = list(self.ket_qua)
            self.ket_qua.clear()
            return kq

    def thong_ke(self) -> dict:
        with self._lock:
            return {"cho": len(self.cho), "dang_goi": len(self.dang_goi),
                    "da_xong": len(self.da_xong)}


class TheoDoiChuaTraLoi:
    """Theo dõi tin nhắn riêng chưa được trả lời quá N giây."""

    def __init__(self, cfg_nhac: dict, tai_khoan: str, username: str,
                 logger: logging.Logger, kho: KhoHangDoiCuocGoi,
                 tin_tu_dong_text: str = "", cam_gui: CamGui | None = None):
        self.cfg = cfg_nhac
        self.tai_khoan = tai_khoan.lstrip("@")
        self.username = username.lstrip("@") or self.tai_khoan
        self.logger = logger
        self.kho = kho
        self.cam_gui = cam_gui or CamGui()
        self.cho_giay = max(1, int(cfg_nhac.get("thoi_gian_cho_giay", 180)))
        self.bo_qua_tra_loi_tu_dong = bool(
            cfg_nhac.get("bo_qua_tra_loi_tu_dong", True))
        self.nhac_lai_sau = max(0, int(cfg_nhac.get("nhac_lai_sau_giay", 1800)))
        self.toi_da_moi_ngay = max(0, int(cfg_nhac.get("toi_da_cuoc_moi_ngay", 20)))
        self.tin_tu_dong_text = (tin_tu_dong_text or "").strip()
        self.tin_tu_dong_ids: set[int] = set()
        self.bo_qua = {str(x).strip().lower()
                       for x in (cfg_nhac.get("bo_qua_nguoi_dung") or [])
                       if str(x).strip()}
        self.bo_qua.update({self.tai_khoan.lower(), self.username.lower()})
        tk_thu_hai = str(cfg_nhac.get("tai_khoan_thu_hai") or "").lstrip("@").lower()
        if tk_thu_hai:
            self.bo_qua.update({tk_thu_hai, f"@{tk_thu_hai}"})
        self.pending: dict = {}
        self.da_nhac: dict = {}
        self.dem_nhac_ngay: dict = {}
        self.me_id: int | None = None
        self.client = None

    async def xu_ly_tin_den_async(self, event) -> str:
        if getattr(event, "out", False) or not getattr(event, "is_private", False):
            return "bo_qua"
        message = event.message
        if getattr(message, "action", None) is not None:
            return "bo_qua"
        co_chu = bool((getattr(message, "text", "") or "").strip())
        co_media = any(getattr(message, k, None) is not None for k in (
            "media", "sticker", "photo", "gif", "voice", "video"))
        if not (co_chu or co_media):
            return "bo_qua"
        try:
            nguoi = await event.get_sender()
        except Exception as e:  # noqa: BLE001
            self.logger.warning("🟡 Không lấy được người gửi: %s", e)
            return "loi"
        if nguoi is None:
            return "bo_qua"
        self._ghi_nhan_tin_den(event, message, nguoi)
        return "da_ghi_nhan"

    def _ghi_nhan_tin_den(self, event, message, nguoi) -> None:
        if self.me_id and getattr(nguoi, "id", None) == self.me_id:
            return
        if getattr(nguoi, "bot", False):
            return
        username = (getattr(nguoi, "username", None) or "").strip()
        uid = str(getattr(nguoi, "id", "") or "").strip()
        if self.cam_gui.bi_cam(username=username, id=uid):
            return
        khoa = {uid, username.lower()}
        if username:
            khoa.add(f"@{username}".lower())
        if khoa & self.bo_qua:
            return
        chat_id = getattr(event, "chat_id", None) or getattr(nguoi, "id", None)
        if chat_id is None:
            return
        now = time.monotonic()
        lan_cuoi = self.da_nhac.get(chat_id)
        if lan_cuoi is not None and self.nhac_lai_sau > 0 \
                and now - lan_cuoi < self.nhac_lai_sau:
            return
        ten = " ".join(x for x in (
            getattr(nguoi, "first_name", "") or "",
            getattr(nguoi, "last_name", "") or "",
        ) if x).strip()
        noi_dung = (getattr(message, "text", "") or "").strip() \
            or f"[{mo_ta_loai_tin(message)}]"
        chat_link = (f"https://t.me/{username}" if username
                     else f"tg://user?id={uid}")
        moi = {
            "tai_khoan": self.username,
            "chat_id": chat_id,
            "khach_id": getattr(nguoi, "id", None),
            "ten_khach": ten,
            "username_khach": username,
            "noi_dung": noi_dung[:300],
            "message_id": getattr(message, "id", 0) or 0,
            "chat_link": chat_link,
        }
        if chat_id in self.pending:
            self.pending[chat_id].update(moi)
        else:
            moi["hen_kiem_tra"] = now + self.cho_giay
            self.pending[chat_id] = moi

    def xu_ly_tin_gui(self, event) -> None:
        if not getattr(event, "is_private", False):
            return
        message = event.message
        mid = getattr(message, "id", None)
        text = (getattr(message, "text", "") or "").strip()
        if self.bo_qua_tra_loi_tu_dong:
            if mid and mid in self.tin_tu_dong_ids:
                return
            if self.tin_tu_dong_text and text == self.tin_tu_dong_text:
                return
        chat_id = getattr(event, "chat_id", None)
        if chat_id in self.pending:
            self.pending.pop(chat_id, None)
            self.logger.info("🟢 Đã trả lời chat %s — hủy nhắc gọi", chat_id)
        if chat_id is not None and self.kho.huy_chat(
                chat_id, self.username, "khách đã được trả lời"):
            self.logger.info(
                "🟢 Đã hủy cuộc gọi nhắc chat %s vì đã trả lời", chat_id)
        # Trả lời xong thì xóa mốc chờ 30 phút của chat này:
        # khách nhắn tin mới chưa trả lời sẽ được nhắc gọi lại ngay.
        if chat_id is not None:
            self.da_nhac.pop(chat_id, None)

    def _la_tin_tu_dong(self, message) -> bool:
        if not self.bo_qua_tra_loi_tu_dong:
            return False
        mid = getattr(message, "id", None)
        if mid and mid in self.tin_tu_dong_ids:
            return True
        text = (getattr(message, "text", "") or "").strip()
        return bool(self.tin_tu_dong_text and text == self.tin_tu_dong_text)

    async def _da_co_tra_loi(self, item: dict) -> bool:
        client = self.client
        if client is None:
            return False
        try:
            msgs = await client.get_messages(
                item["chat_id"], min_id=int(item.get("message_id") or 0), limit=30)
        except Exception as e:  # noqa: BLE001
            self.logger.warning("🟡 Không kiểm tra lại lịch sử chat %s: %s",
                                item.get("chat_id"), e)
            return False
        for m in msgs or []:
            if getattr(m, "out", False) and not self._la_tin_tu_dong(m):
                return True
        return False

    async def kiem_tra_den_han(self) -> None:
        if not self.pending:
            return
        now = time.monotonic()
        for chat_id, item in list(self.pending.items()):
            if now < item.get("hen_kiem_tra", 0):
                continue
            self.pending.pop(chat_id, None)
            if await self._da_co_tra_loi(item):
                self.logger.info("🟢 Khách %s trên @%s đã được trả lời",
                                 chat_id, self.username)
                continue
            ngay = datetime.now().strftime("%Y-%m-%d")
            so = self.dem_nhac_ngay.get(ngay, 0)
            if self.toi_da_moi_ngay and so >= self.toi_da_moi_ngay:
                self.logger.warning(
                    "🟡 @%s đã đạt giới hạn %s cuộc/ngày — bỏ qua nhắc %s",
                    self.username, self.toi_da_moi_ngay, chat_id)
                continue
            sach = {k: v for k, v in item.items() if not k.startswith("_")}
            sach["ly_do"] = f"Quá {self.cho_giay} giây chưa trả lời"
            if self.kho.them(sach):
                self.dem_nhac_ngay[ngay] = so + 1
                self.da_nhac[chat_id] = now
                self.logger.info(
                    "🔔 @%s: khách %s (%s) quá %s giây chưa trả lời → hàng chờ gọi",
                    self.username, item.get("ten_khach") or chat_id,
                    item.get("username_khach") or "-", self.cho_giay)


# ----------------------------- Tự kiểm tra -----------------------------
class _TinGia:
    def __init__(self, text="", media=None, action=None, sticker=None, photo=None,
                 id=0):
        self.id = id
        self.text = text
        self.media = media
        self.action = action
        self.sticker = sticker
        self.photo = photo


class _NguoiGia:
    def __init__(self, id, bot=False, username=None, first_name="Khách", last_name=""):
        self.id = id
        self.bot = bot
        self.username = username
        self.first_name = first_name
        self.last_name = last_name


class _NhanVienGia:
    bat = True

    def __init__(self, usernames):
        self.du_lieu = {
            chuan_hoa_username(u): {"ma": str(100 + i), "username": u}
            for i, u in enumerate(usernames)}

    async def lam_moi_neu_can(self, bat_buoc: bool = False):
        return None

    def la_nhan_vien(self, username) -> bool:
        return chuan_hoa_username(username) in self.du_lieu

    def thong_tin(self, username) -> dict:
        return self.du_lieu.get(chuan_hoa_username(username), {})


class _SuKienGia:
    _next_id = 1000

    def __init__(self, nguoi, *, text="", media=None, is_private=True, out=False,
                 sticker=None, photo=None, action=None, id=0, chat_id=None):
        self.is_private = is_private
        self.out = out
        self.nguoi = nguoi
        self.chat_id = chat_id if chat_id is not None else getattr(nguoi, "id", None)
        _SuKienGia._next_id += 1
        self.message = _TinGia(text=text, media=media, sticker=sticker,
                               photo=photo, action=action,
                               id=id or _SuKienGia._next_id)
        self.da_gui: list[str] = []

    async def get_sender(self):
        return self.nguoi

    async def respond(self, noi_dung, link_preview=True):
        self.da_gui.append(noi_dung)
        _SuKienGia._next_id += 1
        return _TinGia(text=noi_dung, id=_SuKienGia._next_id)


async def chay_selftest() -> int:
    import tempfile

    tmp_dir = Path(tempfile.mkdtemp(prefix="bot_tra_link_"))
    cfg = dict(DEFAULT_CONFIG)
    cfg["file_trang_thai"] = str(tmp_dir / "trang_thai.json")
    logger = logging.getLogger("bot_tra_link_selftest")
    logger.addHandler(logging.NullHandler())
    logger.propagate = False
    nhan_vien = _NhanVienGia(["gaigoi_manila_501"])
    bot = BoTraLink(cfg, logger, dry_run=False, nhan_vien=nhan_vien)
    bot.me_id = 999
    link = cfg["link"]

    truong_hop = []
    khach = _NguoiGia(101, username="khachmoi")
    sk = _SuKienGia(khach, text="Xin chào")
    truong_hop.append(("Tin chữ của người mới", await bot.xu_ly_tin_nhan(sk) == "da_gui"
                       and sk.da_gui == [link]))

    sk2 = _SuKienGia(khach, text="cho hỏi giá")
    truong_hop.append(("Cùng người đó nhắn lại trong 6 giờ thì không gửi lặp",
                       await bot.xu_ly_tin_nhan(sk2) == "da_gui_truoc_do"
                       and not sk2.da_gui))

    # Sau 6 giờ thì được nhận link lại
    khoa_101 = bot._khoa_luu("101", "link")
    bot.kho.da_gui[khoa_101]["luc_gui"] = time.time() - 21601
    sk2b = _SuKienGia(khach, text="sau 6 tiếng nhắn lại")
    truong_hop.append(("Quá 6 giờ nhắn lại thì được nhận link tiếp",
                       await bot.xu_ly_tin_nhan(sk2b) == "da_gui"
                       and sk2b.da_gui == [link]))
    sk2c = _SuKienGia(khach, text="nhắn tiếp trong 6 giờ")
    truong_hop.append(("Trong vòng 6 giờ nhắn thêm thì không gửi lặp",
                       await bot.xu_ly_tin_nhan(sk2c) == "da_gui_truoc_do"
                       and not sk2c.da_gui))

    sk3 = _SuKienGia(_NguoiGia(102), text="hi", is_private=False)
    truong_hop.append(("Tin trong nhóm thì bỏ qua",
                       await bot.xu_ly_tin_nhan(sk3) == "bo_qua_khong_phai_tin_rieng"
                       and not sk3.da_gui))

    sk4 = _SuKienGia(_NguoiGia(103), text="", sticker=object())
    truong_hop.append(("Sticker của người mới thì gửi link",
                       await bot.xu_ly_tin_nhan(sk4) == "da_gui"
                       and sk4.da_gui == [link]))

    sk5 = _SuKienGia(_NguoiGia(104), text="😀")
    truong_hop.append(("Emoji của người mới thì gửi link",
                       await bot.xu_ly_tin_nhan(sk5) == "da_gui"
                       and sk5.da_gui == [link]))

    sk6 = _SuKienGia(_NguoiGia(105), text="", media=None)
    truong_hop.append(("Tin rỗng không có nội dung thì bỏ qua",
                       await bot.xu_ly_tin_nhan(sk6) == "bo_qua_khong_co_noi_dung"
                       and not sk6.da_gui))

    sk7 = _SuKienGia(_NguoiGia(106, bot=True), text="bot khác")
    truong_hop.append(("Tin từ tài khoản bot thì bỏ qua",
                       await bot.xu_ly_tin_nhan(sk7) == "bo_qua_tai_khoan_bot"
                       and not sk7.da_gui))

    sk8 = _SuKienGia(_NguoiGia(999), text="chính mình")
    truong_hop.append(("Tin của chính tài khoản thì bỏ qua",
                       await bot.xu_ly_tin_nhan(sk8) == "bo_qua_tin_cua_chinh_minh"
                       and not sk8.da_gui))

    sk9 = _SuKienGia(_NguoiGia(107), text="ảnh", media=object())
    truong_hop.append(("Ảnh của người mới thì gửi link",
                       await bot.xu_ly_tin_nhan(sk9) == "da_gui"
                       and sk9.da_gui == [link]))

    # --- Nhân viên nhận tin yêu cầu cập nhật bot ---
    nv = _NguoiGia(108, username="gaigoi_manila_501")
    sk_nv = _SuKienGia(nv, text="xin chào")
    truong_hop.append(("Nhân viên nhận yêu cầu cập nhật @update_available_everyhour_bot",
                       await bot.xu_ly_tin_nhan(sk_nv) == "da_gui"
                       and len(sk_nv.da_gui) == 1
                       and "@update_available_everyhour_bot" in sk_nv.da_gui[0]
                       and link not in sk_nv.da_gui[0]))

    # --- Cấm tuyệt đối @Lu3927 ---
    for i, uname in enumerate(["Lu3927", "lu3927", "@LU3927"]):
        sk_cam = _SuKienGia(_NguoiGia(200 + i, username=uname), text="hello")
        truong_hop.append((f"Cấm gửi cho @{uname.lstrip('@')} (không phản hồi)",
                           await bot.xu_ly_tin_nhan(sk_cam)
                           == "bo_qua_cam_tuyet_doi"
                           and not sk_cam.da_gui))
    bot.cam_gui.them_id(250)
    sk_cam_id = _SuKienGia(_NguoiGia(250, username="doiten_cam"), text="hi")
    truong_hop.append(("Cấm gửi theo Telegram ID đã biết của @Lu3927",
                       await bot.xu_ly_tin_nhan(sk_cam_id)
                       == "bo_qua_cam_tuyet_doi"
                       and not sk_cam_id.da_gui))
    truong_hop.append(("Chặn đích gửi @Lu3927 ở hàm kiểm tra",
                       bot.cam_gui.bi_cam(target="@Lu3927") is True
                       and bot.cam_gui.bi_cam(target="khachmoi") is False))

    # --- Tài khoản thứ hai cũng phản hồi, trạng thái riêng từng tài khoản ---
    bot2 = BoTraLink(cfg, logger, dry_run=False, tai_khoan="xiuche_gaigoi2025",
                     nhan_vien=nhan_vien, cam_gui=bot.cam_gui, kho=bot.kho)
    bot2.me_id = 998
    sk2a = _SuKienGia(khach, text="nhắn lại bên tài khoản 2")
    truong_hop.append(("Tài khoản thứ hai vẫn trả lời khách đã nhận link bên tài khoản 1",
                       await bot2.xu_ly_tin_nhan(sk2a) == "da_gui"
                       and sk2a.da_gui == [link]))

    # --- Kiểm tra theo dõi khách chưa trả lời ---
    kho = KhoHangDoiCuocGoi(logger)
    cfg_nhac = dict(DEFAULT_CONFIG["nhac_chua_tra_loi"])
    cfg_nhac["thoi_gian_cho_giay"] = 1
    mon = TheoDoiChuaTraLoi(cfg_nhac, "manila_xiuche2026",
                            "manila_xiuche2026", logger, kho,
                            tin_tu_dong_text=link, cam_gui=bot.cam_gui)
    mon.me_id = 999
    await mon.xu_ly_tin_den_async(
        _SuKienGia(_NguoiGia(299, username="Lu3927"), text="aloo"))
    truong_hop.append(("@Lu3927 không vào hàng chờ nhắc/trả lời",
                       not mon.pending))

    kh2 = _NguoiGia(201, username="khach2", first_name="An")
    await mon.xu_ly_tin_den_async(_SuKienGia(kh2, text="còn phòng không"))
    truong_hop.append(("Khách nhắn tin thì ghi nhận chờ trả lời",
                       201 in mon.pending))

    mon.xu_ly_tin_gui(_SuKienGia(_NguoiGia(999), text=link, out=True, chat_id=201))
    truong_hop.append(("Tin tự động gửi link không tính là trả lời",
                       201 in mon.pending))

    mon.xu_ly_tin_gui(_SuKienGia(_NguoiGia(999), text="Dạ còn phòng",
                                 out=True, chat_id=201))
    truong_hop.append(("Người thật trả lời thì hủy nhắc",
                       201 not in mon.pending))

    kh3 = _NguoiGia(202, username="khach3")
    await mon.xu_ly_tin_den_async(_SuKienGia(kh3, text="aloo"))
    mon.pending[202]["hen_kiem_tra"] = time.monotonic() - 1
    await mon.kiem_tra_den_han()
    item = kho.lay()
    truong_hop.append(("Quá thời gian chưa trả lời thì vào hàng chờ gọi",
                       bool(item) and item.get("chat_id") == 202))
    if item:
        truong_hop.append(("Đang gọi thì server báo còn cần gọi",
                           kho.trang_thai(item["id"]).get("con_can_goi") is True))
        kho.nhan_ket_qua(item["id"], "da_goi")
    truong_hop.append(("Nhận kết quả cuộc gọi từ điện thoại",
                       len(kho.lay_ket_qua()) == 1))

    # Khách trả lời trong lúc điện thoại đang gọi thì hủy cuộc gọi nhắc
    kh4 = _NguoiGia(203, username="khach4")
    await mon.xu_ly_tin_den_async(_SuKienGia(kh4, text="còn không"))
    mon.pending[203]["hen_kiem_tra"] = time.monotonic() - 1
    await mon.kiem_tra_den_han()
    item2 = kho.lay()
    truong_hop.append(("Khách 203 vào hàng chờ gọi",
                       bool(item2) and item2.get("chat_id") == 203))
    mon.xu_ly_tin_gui(_SuKienGia(_NguoiGia(999), text="Dạ còn", out=True,
                                 chat_id=203))
    truong_hop.append(("Khách đã được trả lời thì báo ngừng gọi",
                       bool(item2) and kho.trang_thai(item2["id"]).get("con_can_goi")
                       is False))

    ok = 0
    for ten_kt, dat in truong_hop:
        print(f"{'🟢' if dat else '🔴'} {ten_kt}")
        ok += int(dat)
    print(f"\n{'🟢' if ok == len(truong_hop) else '🔴'} Tự kiểm tra: {ok}/{len(truong_hop)} đạt")
    return 0 if ok == len(truong_hop) else 1


# ----------------------------- Lệnh -----------------------------
async def lenh_kiem_tra(cfg: dict, logger: logging.Logger) -> int:
    cfg_tg = doc_cau_hinh_telegram(cfg.get("tai_khoan"))
    client = tao_client(cfg_tg)
    await client.connect()
    try:
        if not await client.is_user_authorized():
            print("🔴 Session chưa đăng nhập hoặc đã bị thu hồi.")
            return 2
        me = await client.get_me()
        bot = BoTraLink(cfg, logger)
        print(f"🟢 Session hợp lệ: {me.first_name or ''}".strip())
        print(f"🔵 ID       : {me.id}")
        print(f"🔵 Username : @{me.username}" if me.username else "🔵 Username : (không có)")
        print(f"🔵 SĐT      : +{me.phone}" if me.phone else "🔵 SĐT      : (ẩn)")
        print(f"🟤 Link tự gửi: {bot.link}")
        print(f"🟤 Nội dung   : {bot.tao_noi_dung()}")
        print(f"🟤 Tin nhân viên: {bot.tao_noi_dung_nhan_vien(ma='501')[:80]}…")
        print(f"🟤 Chỉ gửi 1 lần/người: {'có' if bot.chi_gui_mot_lan else 'không'}")
        if bot.chi_gui_mot_lan and bot.giay_nhan_lai > 0:
            print(f"🟤 Nhận lại sau: {bot.giay_nhan_lai} giây "
                  f"({bot.giay_nhan_lai / 3600:.2f} giờ)")
        elif bot.chi_gui_mot_lan:
            print("🟤 Nhận lại sau: không bao giờ (1 lần duy nhất)")
        print(f"🟤 Đã gửi cho : {len(bot.kho.da_gui)} lượt")
        print(f"🟤 Nhân viên từ Sheet '{bot.nhan_vien.ten_tab}' "
              f"(gid {bot.nhan_vien.gid}): {len(bot.nhan_vien.du_lieu)} người | "
              f"bật: {'có' if bot.nhan_vien.bat else 'không'}")
        print("⛔ Cấm tuyệt đối: "
              + ", ".join("@" + u for u in sorted(bot.cam_gui.usernames)))
        second_name = ten_tai_khoan_thu_hai(cfg)
        if co_session_tai_khoan(second_name, "TELEGRAM_SESSION_2"):
            print(f"🟢 Có session cho tài khoản thứ hai: @{second_name}")
        else:
            print(f"🟡 Chưa có session cho tài khoản thứ hai: @{second_name}")
        return 0
    except (RPCError, OSError) as e:
        print(f"🔴 Lỗi kết nối Telegram: {e}")
        return 1
    finally:
        await client.disconnect()


async def lenh_xuat_session(cfg: dict) -> int:
    cfg_tg = doc_cau_hinh_telegram(cfg.get("tai_khoan"))
    if cfg_tg.get("session"):
        print(cfg_tg["session"])
        return 0
    client = tao_client(cfg_tg)
    await client.connect()
    try:
        if not await client.is_user_authorized():
            print("🔴 Session chưa đăng nhập hoặc đã bị thu hồi.")
            return 2
        ss = StringSession()
        ss.set_dc(client.session.dc_id, client.session.server_address,
                  client.session.port)
        ss.auth_key = client.session.auth_key
        print("🔒 Giữ chuỗi này bí mật như mật khẩu. Dùng cho biến TELEGRAM_SESSION:")
        print(ss.save())
        return 0
    finally:
        await client.disconnect()


def lenh_xem_da_gui(cfg: dict) -> int:
    bot = BoTraLink(cfg, logging.getLogger("bot_tra_link"))
    if not bot.kho.da_gui:
        print("🟡 Chưa gửi tin cho ai.")
        return 0
    print(f"🟢 Đã gửi tin cho {len(bot.kho.da_gui)} lượt:")
    for khoa, info in sorted(bot.kho.da_gui.items(),
                             key=lambda x: str(x[1].get("thoi_gian", ""))):
        print(f"  🔵 {khoa} | {info.get('ten') or '(không tên)'} | "
              f"@{info.get('username') or '-'} | {info.get('thoi_gian')} | "
              f"{info.get('loai_tin')} | "
              f"{info.get('loai_phan_hoi') or 'link'}")
    return 0


def lenh_xoa_nguoi(cfg: dict, uid: str) -> int:
    bot = BoTraLink(cfg, logging.getLogger("bot_tra_link"))
    uid = str(uid).strip()
    can_xoa = [k for k in bot.kho.da_gui
               if k == uid or k.endswith(f":{uid}")]
    if not can_xoa:
        print(f"🟡 Không có {uid} trong danh sách đã gửi.")
        return 1
    for k in can_xoa:
        bot.kho.da_gui.pop(k, None)
    bot.kho.luu()
    print(f"🟢 Đã xóa {uid} ({len(can_xoa)} mục); "
          "lần sau người này nhắn tin sẽ nhận lại.")
    return 0


async def lenh_cap_nhat_nhan_vien(cfg: dict, logger: logging.Logger) -> int:
    nv_cfg = dict(DEFAULT_CONFIG["nhan_vien"])
    if isinstance(cfg.get("nhan_vien"), dict):
        nv_cfg.update(cfg["nhan_vien"])
    nv = DanhSachNhanVien(nv_cfg, logger)
    await nv.lam_moi_neu_can(bat_buoc=True)
    print(f"🟢 Danh sách nhân viên: {len(nv.du_lieu)} người")
    print(f"🟤 Tab: '{nv.ten_tab}' (gid {nv.gid}) | file: {nv.file_cache}")
    return 0


def khoi_dong_health_server(bot: BoTraLink, cfg: dict,
                            kho: KhoHangDoiCuocGoi | None = None,
                            api_token: str = ""):
    port = int(os.getenv("PORT", "0") or 0)
    if not port:
        return None

    class Handler(BaseHTTPRequestHandler):
        server_version = "BotTraLink/2.0"

        def _tra_json(self, code: int, data: dict, head: bool = False):
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if not head:
                self.wfile.write(body)

        def _du_quyen(self) -> bool:
            return bool(api_token) and \
                self.headers.get("X-Api-Token", "").strip() == api_token

        def _du_lieu_health(self) -> dict:
            data = {
                "ok": True,
                "tai_khoan": cfg.get("tai_khoan"),
                "tai_khoan_tra_link": [
                    cfg.get("tai_khoan") or "manila_xiuche2026",
                    cfg.get("tai_khoan_thu_hai") or "xiuche_gaigoi2025",
                ],
                "link": bot.link,
                "da_gui": len(bot.kho.da_gui),
                "nhan_vien": len(bot.nhan_vien.du_lieu),
                "cam_tuyet_doi": sorted(bot.cam_gui.usernames),
            }
            if kho is not None:
                data["hang_cho_goi"] = kho.thong_ke()
            return data

        def do_HEAD(self):  # noqa: N802
            # UptimeRobot (và nhiều dịch vụ uptime) kiểm tra bằng HEAD.
            # Thiếu do_HEAD thì BaseHTTPRequestHandler trả 501 → monitor luôn DOWN
            # → Render free không được giữ thức, bot ngủ, tin nhắn không được trả lời.
            path = self.path.split("?")[0]
            if path in ("/", "/health"):
                self._tra_json(200, self._du_lieu_health(), head=True)
                return
            self._tra_json(404, {"ok": False, "loi": "Không tìm thấy"}, head=True)

        def do_GET(self):  # noqa: N802
            path = self.path.split("?")[0]
            if path in ("/", "/health"):
                self._tra_json(200, self._du_lieu_health())
                return
            if path == "/api/call/pending":
                if not api_token:
                    self._tra_json(503, {"ok": False, "loi": "Chưa cấu hình CALL_API_TOKEN"})
                    return
                if not self._du_quyen():
                    self._tra_json(401, {"ok": False, "loi": "Sai token"})
                    return
                item = kho.lay() if kho is not None else None
                if item is None:
                    self.send_response(204)
                    self.end_headers()
                    return
                self._tra_json(200, item)
                return
            if path == "/api/call/status":
                if not api_token:
                    self._tra_json(503, {"ok": False, "loi": "Chưa cấu hình CALL_API_TOKEN"})
                    return
                if not self._du_quyen():
                    self._tra_json(401, {"ok": False, "loi": "Sai token"})
                    return
                qs = parse_qs(urlparse(self.path).query)
                id_cuoc = (qs.get("id") or [""])[0].strip()
                if not id_cuoc or kho is None:
                    self._tra_json(400, {"ok": False, "loi": "Thiếu id"})
                    return
                st = kho.trang_thai(id_cuoc)
                if st is None:
                    self._tra_json(404, {"ok": False, "loi": "Không thấy cuộc gọi"})
                    return
                self._tra_json(200, {"ok": True, "id": id_cuoc, **st})
                return
            self._tra_json(404, {"ok": False, "loi": "Không tìm thấy"})

        def do_POST(self):  # noqa: N802
            if self.path.split("?")[0] != "/api/call/result":
                self._tra_json(404, {"ok": False, "loi": "Không tìm thấy"})
                return
            if not api_token:
                self._tra_json(503, {"ok": False, "loi": "Chưa cấu hình CALL_API_TOKEN"})
                return
            if not self._du_quyen():
                self._tra_json(401, {"ok": False, "loi": "Sai token"})
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length > 0 else b"{}"
                data = json.loads(raw.decode("utf-8") or "{}")
            except (ValueError, OSError):
                self._tra_json(400, {"ok": False, "loi": "JSON không hợp lệ"})
                return
            id_cuoc = str(data.get("id") or "").strip()
            trang_thai = str(data.get("status") or "da_goi").strip()[:100]
            if not id_cuoc or kho is None:
                self._tra_json(400, {"ok": False, "loi": "Thiếu id"})
                return
            item = kho.nhan_ket_qua(id_cuoc, trang_thai)
            if item is None:
                self._tra_json(404, {"ok": False, "loi": "Không thấy cuộc gọi"})
                return
            self._tra_json(200, {"ok": True, "id": id_cuoc})

        def log_message(self, *args):  # noqa: D401
            return

    try:
        srv = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    except OSError as e:
        logging.warning("🟡 Không mở được cổng health %s: %s", port, e)
        return None
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def _tim_monitor(monitors: dict, tai_khoan: str):
    tk = str(tai_khoan or "").lstrip("@").lower()
    for m in monitors.values():
        if m.username.lower() == tk or m.tai_khoan.lower() == tk:
            return m
    return monitors.get(tk)


async def gui_bao_co_khach(kho: KhoHangDoiCuocGoi, monitors: dict,
                           logger: logging.Logger,
                           cam_gui: CamGui | None = None) -> None:
    for item, trang_thai in kho.lay_ket_qua():
        tk = str(item.get("tai_khoan") or "").lstrip("@")
        mon = _tim_monitor(monitors, tk)
        if mon is None or mon.client is None:
            logger.warning("🟡 Không gửi được tin báo cho @%s (chưa kết nối)", tk)
            continue
        nguoi_nhan = str(mon.cfg.get("nguoi_nhan_bao") or "doi_dien").strip()
        if nguoi_nhan == "doi_dien":
            khac = [m.username for m in monitors.values()
                    if m.username.lower() != tk.lower()]
            target = khac[0] if khac else "me"
        else:
            target = nguoi_nhan
        if cam_gui is not None and cam_gui.bi_cam(target=target):
            logger.info("⛔ Không gửi tin báo tới %s (danh sách CẤM TUYỆT ĐỐI)",
                        target)
            continue
        ten_khach = item.get("ten_khach") or "(không tên)"
        uname = item.get("username_khach") or ""
        text = (
            "🔔 Có khách trên Telegram!\n"
            f"Tài khoản: @{tk}\n"
            f"Khách: {ten_khach}" + (f" (@{uname})" if uname else "") + "\n"
            f"Nội dung: {(item.get('noi_dung') or '')[:200]}\n"
            f"Trả lời ngay: {item.get('chat_link') or ''}\n"
            f"Cuộc gọi nhắc: {trang_thai}")
        try:
            await mon.client.send_message(target, text)
            logger.info("🟢 Đã gửi tin báo có khách trên Telegram (@%s → @%s)",
                        tk, target)
        except Exception as e:  # noqa: BLE001
            logger.warning("🟡 Chưa gửi được tin báo Telegram: %s", e)


async def gui_bao_dang_cho(kho: KhoHangDoiCuocGoi, monitors: dict,
                          logger: logging.Logger,
                          cam_gui: CamGui | None,
                          da_bao: set) -> None:
    """Nhắn ngay khách nào chưa trả lời để chủ tài khoản trả lời và dừng gọi."""
    for item in kho.lay_tat_ca_dang_cho():
        id_cuoc = str(item.get("id") or "")
        if not id_cuoc or id_cuoc in da_bao:
            continue
        da_bao.add(id_cuoc)
        tk = str(item.get("tai_khoan") or "").lstrip("@")
        mon = _tim_monitor(monitors, tk)
        if mon is None or mon.client is None:
            continue
        nguoi_nhan = str(mon.cfg.get("nguoi_nhan_bao") or "doi_dien").strip()
        if nguoi_nhan == "doi_dien":
            khac = [m.username for m in monitors.values()
                    if m.username.lower() != tk.lower()]
            target = khac[0] if khac else "me"
        else:
            target = nguoi_nhan
        if cam_gui is not None and cam_gui.bi_cam(target=target):
            continue
        uname = item.get("username_khach") or ""
        text = (
            "🔔 Có khách chưa trả lời — đang gọi đánh thức\n"
            f"Tài khoản: @{tk}\n"
            f"Khách: {item.get('ten_khach') or '(không tên)'}"
            + (f" (@{uname})" if uname else "") + "\n"
            f"Nội dung: {(item.get('noi_dung') or '')[:200]}\n"
            f"Trả lời ngay: {item.get('chat_link') or ''}\n"
            "Trả lời xong thì cuộc gọi sẽ tự dừng."
        )
        try:
            await mon.client.send_message(target, text)
            logger.info("🟢 Đã nhắn khách chưa trả lời (@%s → @%s)", tk, target)
        except Exception as e:  # noqa: BLE001
            logger.warning("🟡 Chưa gửi được tin khách chưa trả lời: %s", e)


async def vong_hang_cho(kho: KhoHangDoiCuocGoi, monitors: dict,
                        logger: logging.Logger,
                        cam_gui: CamGui | None = None) -> None:
    da_bao: set = set()
    while True:
        try:
            for mon in monitors.values():
                await mon.kiem_tra_den_han()
            await gui_bao_dang_cho(kho, monitors, logger, cam_gui, da_bao)
            await gui_bao_co_khach(kho, monitors, logger, cam_gui)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            logger.exception("🔴 Lỗi vòng nhắc chưa trả lời")
        await asyncio.sleep(2)


class SuKienTinNhanDaCo:
    """Giả lập sự kiện Telethon cho tin nhắn đã đến lúc bot ngủ (dùng để trả lời bù)."""

    def __init__(self, client, entity, message):
        self.client = client
        self.entity = entity
        self.message = message
        self.is_private = True
        self.out = False

    async def get_sender(self):
        return self.entity

    async def respond(self, noi_dung, **kwargs):
        return await self.client.send_message(self.entity, noi_dung, **kwargs)


async def tra_loi_bu_tin_nhan_luot_lo(client, bot, logger,
                                       trong_gio: int = 24) -> int:
    """Trả lời bù tin nhắn riêng còn chưa đọc (đến lúc bot ngủ / mất kết nối)."""
    if bot is None:
        return 0
    gioi_han = datetime.now(timezone.utc) - timedelta(hours=trong_gio)
    da_gui = 0
    try:
        async for dialog in client.iter_dialogs(limit=80):
            entity = dialog.entity
            if not isinstance(entity, User) or getattr(entity, "is_self", False):
                continue
            if int(getattr(dialog, "unread_count", 0) or 0) <= 0:
                continue
            try:
                tin = await client.get_messages(entity, limit=1)
            except Exception:  # noqa: BLE001
                continue
            if not tin:
                continue
            message = tin[0]
            if getattr(message, "out", False):
                continue
            ngay = getattr(message, "date", None)
            if ngay is not None and ngay < gioi_han:
                continue
            ket_qua = await bot.xu_ly_tin_nhan(
                SuKienTinNhanDaCo(client, entity, message))
            if ket_qua == "da_gui":
                da_gui += 1
                logger.info(
                    "🟢 Trả lời bù tin nhắn lỡ của %s | @%s | tin lúc %s",
                    getattr(entity, "first_name", "") or "",
                    getattr(entity, "username", None) or "-",
                    ngay.strftime("%d/%m/%Y %H:%M") if ngay else "?")
    except asyncio.CancelledError:
        raise
    except Exception as e:  # noqa: BLE001
        logger.warning("🟡 Lỗi khi trả lời bù tin nhắn lỡ: %s", e)
    if da_gui:
        logger.info("🟢 Đã trả lời bù %d tin nhắn riêng chưa đọc", da_gui)
    return da_gui


async def vong_ket_noi(ten_hien_thi: str, lay_cfg, bot, monitor, logger,
                      dry_run: bool, cam_gui: CamGui | None = None) -> None:
    while True:
        try:
            cfg_tg = lay_cfg()
            client = tao_client(cfg_tg)
        except SystemExit as e:
            logger.error("🔴 Cấu hình session @%s thiếu: %s", ten_hien_thi, e)
            await asyncio.sleep(30)
            continue
        except Exception as e:  # noqa: BLE001
            logger.error("🔴 Lỗi tạo client @%s: %s", ten_hien_thi, e)
            await asyncio.sleep(10)
            continue

        if monitor is not None:
            monitor.client = client

        @client.on(events.NewMessage(incoming=True))
        async def _nhan_tin(event):
            try:
                if monitor is not None:
                    await monitor.xu_ly_tin_den_async(event)
                if bot is not None:
                    await bot.xu_ly_tin_nhan(event)
            except Exception:  # noqa: BLE001
                logger.exception("🔴 Lỗi khi xử lý tin nhắn @%s", ten_hien_thi)

        @client.on(events.NewMessage(outgoing=True))
        async def _gui_tin(event):
            try:
                if monitor is not None:
                    mid = getattr(event.message, "id", None)
                    if (bot is not None and mid
                            and mid in bot.tin_tu_dong_ids):
                        monitor.tin_tu_dong_ids.add(mid)
                    monitor.xu_ly_tin_gui(event)
            except Exception:  # noqa: BLE001
                logger.exception("🔴 Lỗi khi xử lý tin gửi @%s", ten_hien_thi)

        try:
            await client.connect()
            if not await client.is_user_authorized():
                logger.error("🔴 Session @%s chưa đăng nhập hoặc đã bị thu hồi.",
                             ten_hien_thi)
                await client.disconnect()
                await asyncio.sleep(30)
                continue
            me = await client.get_me()
            if bot is not None:
                bot.me_id = me.id
            if monitor is not None:
                monitor.me_id = me.id
                if me.username:
                    monitor.username = me.username
            if cam_gui is not None and not cam_gui.da_tra_cuu_id:
                cam_gui.da_tra_cuu_id = True
                for uname in list(cam_gui.usernames):
                    try:
                        ent = await client.get_entity(uname)
                        cam_gui.them_id(getattr(ent, "id", None))
                    except Exception:  # noqa: BLE001
                        pass
            phan_theo_doi = (f"link: {bot.link} | " if bot is not None else
                             (f"theo dõi trả lời {monitor.cho_giay} giây | "
                              if monitor is not None else ""))
            logger.info(
                "🟢 Bot đang chạy cho @%s (ID %s) | %s%s",
                me.username or ten_hien_thi, me.id, phan_theo_doi,
                "CHẾ ĐỘ DRY-RUN" if dry_run else "")
            if bot is not None:
                await tra_loi_bu_tin_nhan_luot_lo(client, bot, logger)
            await client.run_until_disconnected()
            logger.warning("🟡 Mất kết nối @%s, thử kết nối lại sau 5 giây...",
                           me.username or ten_hien_thi)
        except asyncio.CancelledError:
            raise
        except (RPCError, ConnectionError, OSError) as e:
            logger.error("🔴 Lỗi kết nối Telegram @%s: %s — thử lại sau 5 giây",
                         ten_hien_thi, e)
        except Exception:  # noqa: BLE001
            logger.exception("🔴 Lỗi không mong đợi @%s", ten_hien_thi)
        finally:
            if monitor is not None:
                monitor.client = None
            try:
                await client.disconnect()
            except Exception:  # noqa: BLE001
                pass
        await asyncio.sleep(5)


async def lenh_chay(cfg: dict, logger: logging.Logger, dry_run: bool) -> int:
    cam_gui = CamGui(cfg.get("cam_tuyet_doi"))
    nv_cfg = dict(DEFAULT_CONFIG["nhan_vien"])
    if isinstance(cfg.get("nhan_vien"), dict):
        nv_cfg.update(cfg["nhan_vien"])
    nhan_vien = DanhSachNhanVien(nv_cfg, logger)
    if nhan_vien.bat:
        await nhan_vien.lam_moi_neu_can(bat_buoc=True)

    kho_trang_thai = KhoTrangThai(duong_dan_tuong_doi(
        str(cfg.get("file_trang_thai") or DEFAULT_CONFIG["file_trang_thai"])))
    main_name = str(cfg.get("tai_khoan") or "manila_xiuche2026").lstrip("@")
    bot = BoTraLink(cfg, logger, dry_run=dry_run, tai_khoan=main_name,
                    nhan_vien=nhan_vien, cam_gui=cam_gui, kho=kho_trang_thai)
    nhac_cfg = dict(DEFAULT_CONFIG["nhac_chua_tra_loi"])
    if isinstance(cfg.get("nhac_chua_tra_loi"), dict):
        nhac_cfg.update(cfg["nhac_chua_tra_loi"])
    kho = KhoHangDoiCuocGoi(logger)
    api_token = os.getenv("CALL_API_TOKEN", "").strip()
    if not api_token:
        logger.warning("🟡 Chưa đặt CALL_API_TOKEN — API hàng chờ gọi bị tắt")
    khoi_dong_health_server(bot, cfg, kho, api_token)

    monitors: dict = {}
    tasks = []
    main_monitor = None
    if nhac_cfg.get("bat", True):
        main_monitor = TheoDoiChuaTraLoi(
            nhac_cfg, main_name, main_name, logger, kho,
            tin_tu_dong_text=bot.tao_noi_dung(), cam_gui=cam_gui)
        monitors[main_name.lower()] = main_monitor
    tasks.append(asyncio.create_task(vong_ket_noi(
        main_name, lambda: doc_cau_hinh_telegram(cfg.get("tai_khoan")),
        bot, main_monitor, logger, dry_run, cam_gui)))

    # Tài khoản thứ hai: cũng trả lời tin nhắn như tài khoản chính.
    second_name = str(cfg.get("tai_khoan_thu_hai")
                      or nhac_cfg.get("tai_khoan_thu_hai")
                      or "xiuche_gaigoi2025").lstrip("@")
    bien = str(nhac_cfg.get("bien_moi_truong_session_thu_hai")
               or "TELEGRAM_SESSION_2")
    if co_session_tai_khoan(second_name, bien):
        second_bot = BoTraLink(cfg, logger, dry_run=dry_run,
                               tai_khoan=second_name, nhan_vien=nhan_vien,
                               cam_gui=cam_gui, kho=kho_trang_thai)
        second_monitor = None
        if nhac_cfg.get("bat", True):
            second_monitor = TheoDoiChuaTraLoi(
                nhac_cfg, second_name, second_name, logger, kho,
                tin_tu_dong_text=second_bot.tao_noi_dung(), cam_gui=cam_gui)
            monitors[second_name.lower()] = second_monitor
        tasks.append(asyncio.create_task(vong_ket_noi(
            second_name,
            lambda: doc_cau_hinh_telegram(second_name, bien_session=bien),
            second_bot, second_monitor, logger, dry_run, cam_gui)))
        logger.info("🟢 Sẽ trả lời trên cả @%s (tài khoản thứ hai)", second_name)
    else:
        logger.warning("🟡 Chưa có session cho @%s — chưa trả lời trên tài khoản này",
                       second_name)

    tasks.append(asyncio.create_task(vong_hang_cho(kho, monitors, logger, cam_gui)))
    await asyncio.gather(*tasks)


# ----------------------------- Main -----------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Bot trả lời tin nhắn Telegram @manila_xiuche2026 và "
                    "@xiuche_gaigoi2025 (link / nhân viên / cấm @Lu3927)")
    parser.add_argument("--config", default=str(CONFIG_FILE),
                        help="Đường dẫn file cấu hình JSON")
    parser.add_argument("--check", action="store_true",
                        help="Kiểm tra session + cấu hình rồi thoát")
    parser.add_argument("--selftest", action="store_true",
                        help="Tự kiểm tra logic xử lý tin nhắn (không cần mạng)")
    parser.add_argument("--dry-run", action="store_true",
                        help="Chạy thử, chỉ ghi nhật ký, không gửi tin thật")
    parser.add_argument("--xem-da-gui", action="store_true",
                        help="Xem danh sách người đã nhận link")
    parser.add_argument("--xoa-nguoi", default=None,
                        help="Xóa ID người khỏi danh sách đã gửi để nhận link lại")
    parser.add_argument("--xuat-session", action="store_true",
                        help="In session string để đưa lên server/Render")
    parser.add_argument("--cap-nhat-nhan-vien", action="store_true",
                        help="Tải lại danh sách nhân viên từ Google Sheet")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    if args.selftest:
        return asyncio.run(chay_selftest())

    cfg = doc_cau_hinh(Path(args.config))
    logger = thiet_lap_nhat_ky(
        str(cfg.get("file_nhat_ky") or DEFAULT_CONFIG["file_nhat_ky"]))

    if args.xem_da_gui:
        return lenh_xem_da_gui(cfg)
    if args.xoa_nguoi:
        return lenh_xoa_nguoi(cfg, args.xoa_nguoi)
    if args.check:
        return asyncio.run(lenh_kiem_tra(cfg, logger))
    if args.xuat_session:
        return asyncio.run(lenh_xuat_session(cfg))
    if args.cap_nhat_nhan_vien:
        return asyncio.run(lenh_cap_nhat_nhan_vien(cfg, logger))
    return asyncio.run(lenh_chay(cfg, logger, args.dry_run))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\n🟡 Đã dừng bot theo yêu cầu.")
        sys.exit(130)
