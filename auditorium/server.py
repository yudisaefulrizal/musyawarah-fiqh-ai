#!/usr/bin/env python3
"""Backend server untuk Auditorium Musyawarah Fiqh 3D (32 Agent — 8 Tahap).
- 1 Pimpinan Musyawarah + 1 Agent Notulis (Podium)
- 18 Ahl al-Khibrah (6 Bidang termasuk Tim Statistik x [Ahli Pro, Ahli Kontra, Ketua Tim]): 5 bidang berbasis min. 6 PDF jurnal bereputasi Open-Access, sedangkan Tim Statistik berbasis sumber terbuka & data publik terkini (bisa dipanggil hingga 2 putaran)
- 2 Ahli Dalil (Tafsir & Hadits) + 4 Mazhab (35 Kitab Maktabah Syamilah)
- 1 Ahli Fatwa Kontemporer (pembanding keputusan lembaga, sesudah tarjih) + 1 Ahli Pengukuran (Logika Ukur)
- 1 Ketua Tim Metodologi (tarjih dengan kaidah ushul fiqh dari Tim Ushul)
"""
import base64
import hashlib
import hmac
import json
import logging
from logging.handlers import RotatingFileHandler
import os
import queue
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
WORKSPACE_ROOT = os.path.dirname(BASE_DIR)
KITAB_ROOT = os.path.join(WORKSPACE_ROOT, "kitab-rujukan-inti")
AGENT_ROOT = os.path.join(WORKSPACE_ROOT, "agent")
LOG_DIR = os.path.join(BASE_DIR, "logs")
LOG_FILE = os.path.join(LOG_DIR, "musyawarah.log")
MASUKAN_FILE = os.path.join(LOG_DIR, "masukan.json")
DUKUNGAN_DB = os.path.join(LOG_DIR, "dukungan.db")
os.makedirs(LOG_DIR, exist_ok=True)

logger = logging.getLogger("musyawarah")
logger.setLevel(logging.INFO)
if not logger.handlers:
    _fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S")
    _fh = RotatingFileHandler(LOG_FILE, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8")
    _fh.setFormatter(_fmt)
    _sh = logging.StreamHandler(sys.stderr)
    _sh.setFormatter(_fmt)
    logger.addHandler(_fh)
    logger.addHandler(_sh)

def _load_env_file(path):
    """Muat KEY=VALUE dari .env. Variabel yang sudah ada di environment tidak ditimpa."""
    if not os.path.isfile(path):
        return
    with open(path, "r", encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            value = value.strip()
            if value[:1] in ("'", '"'):
                value = value[1:].split(value[0], 1)[0]
            else:
                value = value.split(" #", 1)[0].strip()
            os.environ.setdefault(key.strip(), value)


_load_env_file(os.path.join(WORKSPACE_ROOT, ".env"))

# 1 = agy, 2 = Claude Code (login langganan di PC ini)
AI_PROVIDER = "claude" if os.environ.get("AI_PROVIDER") == "2" else "agy"

def _env_int(name: str, default: int) -> int:
    try:
        return max(0, int(os.environ.get(name, str(default)).strip()))
    except Exception:
        return default


DAILY_LIMIT = _env_int("DAILY_LIMIT", 5)
COOLDOWN_MINUTES = _env_int("COOLDOWN_MINUTES", 0)
QUOTA_FILE = os.path.join(LOG_DIR, "daily_quota.json")

AGY_BIN = os.environ.get("AGY_BIN") or shutil.which("agy") or os.path.expanduser("~/.local/bin/agy")
CLAUDE_BIN = shutil.which("claude") or os.path.expanduser("~/.local/bin/claude")

sys.path.insert(0, AGENT_ROOT)
sys.path.insert(0, BASE_DIR)
import cari_fatwa  # noqa: E402
import cari_jurnal  # noqa: E402
import cari_statistik  # noqa: E402
import tim_hadits  # noqa: E402
import tim_mazhab  # noqa: E402
import tim_tafsir  # noqa: E402
import tim_ushul  # noqa: E402
import pembanding  # noqa: E402
import pdf_journal  # noqa: E402

HARAKAT_RE = re.compile(r"[\u064B-\u065F\u0670\u0640]")


def _read_hasil_archive(exclude_folders=None):
    exclude = set(exclude_folders or ())
    hasil_root = os.path.join(WORKSPACE_ROOT, "hasil")
    items = []
    if not os.path.isdir(hasil_root):
        return items
    for entry in sorted(os.listdir(hasil_root), reverse=True):
        if entry in exclude:
            continue
        full = os.path.join(hasil_root, entry)
        if not os.path.isdir(full):
            continue
        mds = [f for f in os.listdir(full) if f.endswith(".md") and f != "riwayat-pembina.md"]
        if not mds:
            continue
        md_name = mds[0]
        title = ""
        try:
            with open(os.path.join(full, md_name), "r", encoding="utf-8", errors="ignore") as f:
                for _ in range(10):
                    line = f.readline()
                    if not line:
                        break
                    s = line.strip()
                    if s.startswith("# "):
                        title = s[2:].strip()
                        break
        except Exception:
            pass
        if not title:
            cleaned = re.sub(r"^\d+_", "", entry).replace("-", " ").strip()
            title = cleaned.title() if cleaned else entry
        items.append({
            "id": f"archive-{entry}",
            "topic": title,
            "ar_query": "",
            "status": "done",
            "stage": "Sidang Selesai (Arsip)",
            "folder": entry,
            "md": md_name,
            "source": "archive",
        })
    return items


class MusyawarahQueueManager:
    """Manajer antrian FIFO (1 topik aktif bergantian) untuk Musyawarah Fiqh."""

    def __init__(self):
        self._lock = threading.Lock()
        self._jobs = {}
        self._order = []
        self._fifo = queue.Queue()
        self._active_job_id = None
        self._counter = 0
        self._worker = threading.Thread(target=self._worker_loop, daemon=True)
        self._worker.start()

    def _summarize(self, job, queue_pos=None):
        step_count = sum(1 for ev in job["events"] if ev.get("type") == "result")
        return {
            "id": job["id"],
            "topic": job["topic"],
            "ar_query": job["ar_query"],
            "status": job["status"],
            "stage": job["stage"],
            "created_at": job["created_at"],
            "started_at": job["started_at"],
            "finished_at": job["finished_at"],
            "folder": job["folder"],
            "error": job["error"],
            "step_count": step_count,
            "queue_position": queue_pos,
            "source": "session",
            "job_type": job.get("job_type", "musyawarah"),
        }

    def enqueue_pembina_update(self, folder: str, topic: str, instruction: str):
        clean_folder = (folder or "").strip()
        clean_inst = (instruction or "").strip()
        clean_topic = (topic or "").strip() or clean_folder
        with self._lock:
            self._counter += 1
            jid = f"update-{self._counter:03d}"
            job = {
                "id": jid,
                "topic": f"[Update] {clean_topic}",
                "raw_topic": clean_topic,
                "ar_query": "",
                "job_type": "pembina_update",
                "instruction": clean_inst,
                "status": "queued",
                "stage": "Menunggu antrian masukan...",
                "created_at": datetime.now().strftime("%H:%M:%S"),
                "started_at": None,
                "finished_at": None,
                "folder": clean_folder,
                "error": "",
                "events": [],
                "subscribers": [],
                "cancelled": False,
            }
            self._jobs[jid] = job
            self._order.append(jid)
            self._fifo.put(jid)
            pos = self._queue_position_locked(jid)
            return self._summarize(job, pos)

    def _load_quota_locked(self) -> dict:
        today = datetime.now().strftime("%Y-%m-%d")
        data = {"date": today, "used": 0, "last_started_at": 0.0}
        if os.path.isfile(QUOTA_FILE):
            try:
                with open(QUOTA_FILE, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict) and loaded.get("date") == today:
                    data["used"] = max(0, int(loaded.get("used", 0)))
                    data["last_started_at"] = float(loaded.get("last_started_at", 0.0))
            except Exception:
                pass
        return data

    def _save_quota_locked(self, data: dict):
        try:
            with open(QUOTA_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception as exc:
            logger.warning("Gagal menyimpan kuota harian: %s", exc)

    def _quota_status_locked(self) -> dict:
        now_dt = datetime.now()
        next_midnight = (now_dt + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        reset_in_sec = max(0, int((next_midnight - now_dt).total_seconds()))
        data = self._load_quota_locked()
        used = data["used"]
        limit = DAILY_LIMIT
        remaining = max(0, limit - used) if limit > 0 else None

        cooldown_rem = 0
        if COOLDOWN_MINUTES > 0 and data["last_started_at"] > 0:
            elapsed = time.time() - data["last_started_at"]
            cooldown_rem = max(0, int(COOLDOWN_MINUTES * 60 - elapsed))

        reason = ""
        if limit > 0 and used >= limit:
            h, rem_m = divmod(reset_in_sec // 60, 60)
            reason = f"Batas harian ({limit}x/hari) sudah tercapai. Reset otomatis dalam {h}j {rem_m}m (pukul 00:00)."
        elif cooldown_rem > 0:
            m, s = divmod(cooldown_rem, 60)
            reason = f"Cooldown antar sidang aktif. Tunggu {m}m {s}d lagi."

        return {
            "date": data["date"],
            "used": used,
            "limit": limit,
            "remaining": remaining,
            "reset_at": "00:00",
            "reset_in_seconds": reset_in_sec,
            "cooldown_minutes": COOLDOWN_MINUTES,
            "cooldown_remaining_seconds": cooldown_rem,
            "can_start": not reason,
            "reason": reason,
        }

    def get_quota_status(self) -> dict:
        with self._lock:
            return self._quota_status_locked()

    def enqueue(self, topic: str, ar_query: str = ""):
        clean_topic = (topic or "").strip() or "Hukum Rokok"
        clean_ar = (ar_query or "").strip()
        topic_key = clean_topic.lower()
        with self._lock:
            for jid in self._order:
                job = self._jobs[jid]
                if job["status"] in ("queued", "running") and job["topic"].lower() == topic_key:
                    pos = self._queue_position_locked(jid)
                    return self._summarize(job, pos), True, ""

            quota = self._quota_status_locked()
            if not quota["can_start"]:
                return None, False, quota["reason"]

            qdata = self._load_quota_locked()
            qdata["used"] += 1
            qdata["last_started_at"] = time.time()
            self._save_quota_locked(qdata)

            self._counter += 1
            jid = f"topik-{self._counter:03d}"
            job = {
                "id": jid,
                "topic": clean_topic,
                "ar_query": clean_ar,
                "status": "queued",
                "stage": "Menunggu antrian...",
                "created_at": datetime.now().strftime("%H:%M:%S"),
                "started_at": None,
                "finished_at": None,
                "folder": "",
                "error": "",
                "events": [],
                "subscribers": [],
                "cancelled": False,
            }
            self._jobs[jid] = job
            self._order.append(jid)
            self._fifo.put(jid)
            pos = self._queue_position_locked(jid)
            return self._summarize(job, pos), False, ""

    def _queue_position_locked(self, jid):
        if jid == self._active_job_id:
            return 0
        pos = 1
        for other_id in self._order:
            other = self._jobs[other_id]
            if other["status"] == "queued":
                if other_id == jid:
                    return pos
                pos += 1
        return None

    def cancel(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job or job["status"] != "queued":
                return False
            job["cancelled"] = True
            job["status"] = "cancelled"
            job["stage"] = "Dibatalkan dari antrian"
            job["finished_at"] = datetime.now().strftime("%H:%M:%S")
            return True

    def get_active_job_id(self):
        with self._lock:
            return self._active_job_id

    def get_snapshot(self):
        with self._lock:
            active = None
            queued = []
            completed_session = []
            session_folders = set()

            q_pos = 1
            for jid in self._order:
                job = self._jobs[jid]
                if job["status"] == "running":
                    active = self._summarize(job, 0)
                elif job["status"] == "queued":
                    queued.append(self._summarize(job, q_pos))
                    q_pos += 1
                elif job["status"] in ("done", "error"):
                    completed_session.append(self._summarize(job, None))
                    if job["folder"]:
                        session_folders.add(job["folder"])

        completed_session.reverse()
        dedup_completed = []
        seen_folders = set()
        for item in completed_session:
            fld = item.get("folder")
            if fld and item.get("status") == "done":
                if fld in seen_folders:
                    continue
                seen_folders.add(fld)
                if item.get("job_type") == "pembina_update" and item.get("topic", "").startswith("[Update] "):
                    item = dict(item, topic=item["topic"][len("[Update] "):])
            dedup_completed.append(item)

        archive_items = _read_hasil_archive(exclude_folders=session_folders)
        return {
            "active": active,
            "queued": queued,
            "completed": dedup_completed + archive_items,
            "quota": self.get_quota_status(),
        }

    def subscribe(self, job_id: str):
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return None, [], None, True
            past = list(job["events"])
            is_terminal = job["status"] in ("done", "error", "cancelled")
            q = None
            if not is_terminal:
                q = queue.Queue()
                job["subscribers"].append(q)
            pos = self._queue_position_locked(job_id)
            return self._summarize(job, pos), past, q, is_terminal

    def unsubscribe(self, job_id: str, q):
        if q is None:
            return
        with self._lock:
            job = self._jobs.get(job_id)
            if job and q in job["subscribers"]:
                job["subscribers"].remove(q)

    def _emit_to_job(self, job_id: str, obj: dict):
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return
            ev_type = obj.get("type")
            if ev_type == "thinking" and obj.get("stage"):
                job["stage"] = obj["stage"]
            elif ev_type == "result":
                st = (obj.get("step") or {}).get("stage")
                if st:
                    job["stage"] = st
            elif ev_type == "done":
                job["folder"] = obj.get("folder") or job["folder"]
                job["stage"] = "Sidang Selesai"
            elif ev_type == "error":
                job["error"] = obj.get("message", "Terjadi kesalahan")
                job["stage"] = f"Gagal: {job['error']}"

            job["events"].append(obj)
            for q in list(job["subscribers"]):
                q.put(obj)

    def _worker_loop(self):
        while True:
            job_id = self._fifo.get()
            try:
                with self._lock:
                    job = self._jobs.get(job_id)
                    if not job or job["cancelled"]:
                        continue
                    job["status"] = "running"
                    job["started_at"] = datetime.now().strftime("%H:%M:%S")
                    job_type = job.get("job_type", "musyawarah")
                    job["stage"] = "Memproses Masukan..." if job_type == "pembina_update" else "1. Memulai Sidang..."
                    self._active_job_id = job_id
                    topic = job["topic"]
                    ar_query = job["ar_query"]
                    folder = job.get("folder", "")
                    instruction = job.get("instruction", "")
                    raw_topic = job.get("raw_topic", topic)

                if job_type == "pembina_update":
                    self._emit_to_job(job_id, {
                        "type": "thinking",
                        "agentId": "pembina",
                        "stage": "Tinjauan Masukan",
                        "bubble": f"Menerima masukan untuk \"{raw_topic}\"...",
                    })
                else:
                    self._emit_to_job(job_id, {
                        "type": "thinking",
                        "agentId": "pimpinan",
                        "stage": "1. Memulai Sidang...",
                        "bubble": f"Memulai sidang musyawarah untuk topik \"{topic}\"...",
                    })

                logger.info("Worker memulai job=%s type=%s topic=%s", job_id, job_type, topic)
                try:
                    if job_type == "pembina_update":
                        stream_pembina_followup(folder, raw_topic, instruction, lambda obj: self._emit_to_job(job_id, obj))
                    else:
                        stream_agy_musyawarah(topic, ar_query, lambda obj: self._emit_to_job(job_id, obj))
                    with self._lock:
                        if job_id in self._jobs:
                            self._jobs[job_id]["status"] = "done"
                            self._jobs[job_id]["stage"] = "Sidang Selesai"
                    logger.info("Worker selesai job=%s topic=%s", job_id, topic)
                except Exception as exc:
                    err_msg = str(exc)
                    logger.exception("Worker gagal job=%s topic=%s: %s", job_id, topic, err_msg)
                    self._emit_to_job(job_id, {"type": "error", "topic": topic, "message": err_msg})
                    with self._lock:
                        if job_id in self._jobs:
                            self._jobs[job_id]["status"] = "error"
                            self._jobs[job_id]["error"] = err_msg
                            self._jobs[job_id]["stage"] = f"Gagal: {err_msg}"
                finally:
                    with self._lock:
                        if job_id in self._jobs:
                            self._jobs[job_id]["finished_at"] = datetime.now().strftime("%H:%M:%S")
                        self._active_job_id = None
            finally:
                self._fifo.task_done()


QUEUE_MANAGER = MusyawarahQueueManager()

EXPERT_DOMAINS = {
    "medis": ("Medis & Kesehatan", "medis", "medis", "medical clinical health"),
    "ekonomi": ("Ekonomi & Keuangan", "ekonomi", "general", "economic financial market"),
    "teknologi": ("Teknologi & Digital", "teknologi", "teknologi", "technology digital system"),
    "sains_falak": ("Sains, Pangan & Falak", "sains-falak", "sains_falak", "chemistry food science"),
    "sosial_hukum": ("Sosial & Hukum RI", "sosial-hukum", "general", "law legal regulation social"),
    "statistik": ("Tim Statistik & Data", "statistik", "general", "statistics quantitative meta-analysis empirical"),
}

TAFSIR_KITAB_SPECS = [
    ("tafsir_thabari", "agent-tafsir-thabari", "Tafsir al-Thabari", "01_Tafsir-al-Thabari_md"),
    ("tafsir_ibnkatsir", "agent-tafsir-ibnkatsir", "Tafsir Ibn Katsir", "02_Tafsir-Ibn-Katsir_md"),
    ("tafsir_qurthubi", "agent-tafsir-qurthubi", "Tafsir al-Qurthubi", "03_Tafsir-al-Qurthubi_md"),
]

HADITS_KITAB_SPECS = [
    ("hadits_bukhari", "agent-hadits-bukhari", "Shahih al-Bukhari", "01_Shahih-al-Bukhari_md"),
    ("hadits_muslim", "agent-hadits-muslim", "Shahih Muslim", "02_Shahih-Muslim_md"),
    ("hadits_abudawud", "agent-hadits-abudawud", "Sunan Abi Dawud", "03_Sunan-Abi-Dawud_md"),
    ("hadits_tirmidzi", "agent-hadits-tirmidzi", "Jami' al-Tirmidzi", "04_Jami-al-Tirmidzi_md"),
    ("hadits_nasai", "agent-hadits-nasai", "Sunan al-Nasa'i", "05_Sunan-al-Nasai_md"),
    ("hadits_ibnmajah", "agent-hadits-ibnmajah", "Sunan Ibn Majah", "06_Sunan-Ibn-Majah_md"),
    ("hadits_ahmad", "agent-hadits-ahmad", "Musnad Ahmad", "07_Musnad-Ahmad_md"),
]

USHUL_KITAB_SPECS = [
    ("ushul_risalah", "agent-ushul-risalah", "Al-Risalah (Dilalah & Ta'arudh)", "01_Al-Risalah_Imam-Syafii_md"),
    ("ushul_raudhah", "agent-ushul-raudhah", "Raudhah al-Nazhir (Qiyas & 'Illah)", "02_Raudhah-al-Nazhir_Ibn-Qudamah_md"),
    ("ushul_muwafaqat", "agent-ushul-muwafaqat", "Al-Muwafaqat (Maqashid & Maslahah)", "03_Al-Muwafaqat_al-Syathibi_md"),
    ("ushul_qawaid", "agent-ushul-qawaid", "Al-Qawa'id Ibn Rajab (Qawa'id Fiqhiyyah)", "04_Al-Qawaid_Ibn-Rajab_md"),
]

AGENT_SKILL_MAP = {
    "pimpinan": ("agent-pimpinan-musyawarah", None),
    "tafsir": ("agent-ahli-tafsir", "kitab-tafsir"),
    "hadits": ("agent-ahli-hadits", "kitab-hadits-utama"),
    "fatwa_kontemporer": ("agent-ahli-fatwa-kontemporer", None),
    "pengukuran": ("agent-ahli-pengukuran", None),
    "syafii": ("agent-syafii", "kitab-mazhab-syafii"),
    "hanafi": ("agent-hanafi", "kitab-mazhab-hanafi"),
    "maliki": ("agent-maliki", "kitab-mazhab-maliki"),
    "hanbali": ("agent-hanbali", "kitab-mazhab-hanbali"),
    "pimpinan_metodologi": ("agent-pimpinan-metodologi", None),
    "ushul_ketua": ("agent-ushul-ketua", None),
    "notulis": ("agent-notulis", None),
    "asisten_peninjau": ("agent-asisten-peninjau", None),
}
for _hid, _hfolder, _hlabel, _hkitab in HADITS_KITAB_SPECS:
    AGENT_SKILL_MAP[_hid] = (_hfolder, "kitab-hadits-utama")
for _tid, _tfolder, _tlabel, _tkitab in TAFSIR_KITAB_SPECS:
    AGENT_SKILL_MAP[_tid] = (_tfolder, "kitab-tafsir")
for _uid, _ufolder, _ulabel, _ukitab in USHUL_KITAB_SPECS:
    AGENT_SKILL_MAP[_uid] = (_ufolder, "kitab-ushul-fiqh")
for _code, (_label, _slug, _jdom, _jkw) in EXPERT_DOMAINS.items():
    for _role in ("pro", "kontra", "pimpinan"):
        AGENT_SKILL_MAP[f"ahli_{_code}_{_role}"] = (f"agent-ahli-{_slug}-{_role}", _jdom)

ID_TO_AR = {
    "zakat fitrah": "زكاة الفطر",
    "zakat": "الزكاة",
    "sholat jamak": "الجمع بين الصلاتين",
    "shalat jamak": "الجمع بين الصلاتين",
    "jamak": "الجمع بين الصلاتين",
    "qashar": "قصر الصلاة",
    "sholat": "الصلاة",
    "shalat": "الصلاة",
    "wudhu": "الوضوء",
    "tayammum": "التيمم",
    "puasa": "الصيام",
    "ramadhan": "رمضان",
    "haji": "الحج",
    "umrah": "العمرة",
    "qurban": "الأضحية",
    "kurban": "الأضحية",
    "rokok": "الضرر",
    "vape": "الضرر",
    "riba": "الربا",
    "jual beli": "البيع",
    "salam": "السلم",
    "gadai": "الرهن",
    "wakaf": "الوقف",
    "nikah": "النكاح",
    "talak": "الطلاق",
    "waris": "الميراث",
    "faraidh": "الفرائض",
    "sewa": "الإجارة",
    "utang": "الدين",
    "hutang": "الدين",
    "qardh": "القرض",
    "dropship": "بيع ما ليس عنده",
    "online": "البيع",
    "emas": "الذهب",
    "kripto": "الغرر",
    "bunga bank": "الربا",
}


def normalize_ar(text: str) -> str:
    text = HARAKAT_RE.sub("", text)
    text = text.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ى", "ي")
    return text


def infer_arabic_query(topic: str, explicit_ar: str = "") -> str:
    if explicit_ar.strip():
        return explicit_ar.strip()
    if re.search(r"[\u0600-\u06FF]", topic):
        return topic.strip()
    low = topic.lower()
    for k, v in sorted(ID_TO_AR.items(), key=lambda x: -len(x[0])):
        if k in low:
            return v
    return "الضرر"


def read_skill(agent_id: str) -> str:
    folder = AGENT_SKILL_MAP[agent_id][0]
    path = os.path.join(AGENT_ROOT, folder, "SKILL.md")
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return f.read()
    return f"Anda adalah {folder}."


def _read_json_file(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


KITAB_CATEGORIES = [
    ("kitab-tafsir", "Kitab Tafsir"),
    ("kitab-hadits-utama", "Kitab Hadits Utama"),
    ("kitab-mazhab-syafii", "Mazhab Syafi'i"),
    ("kitab-mazhab-hanafi", "Mazhab Hanafi"),
    ("kitab-mazhab-maliki", "Mazhab Maliki"),
    ("kitab-mazhab-hanbali", "Mazhab Hanbali"),
]
KITAB_CAT_MAP = dict(KITAB_CATEGORIES)
KITAB_REQUESTS_FILE = os.path.join(KITAB_ROOT, "daftar-permintaan-kitab.json")


def _parse_info_kitab(info_path: str, fallback_folder: str):
    title = ""
    author = ""
    meta_lines = []
    if os.path.exists(info_path):
        try:
            with open(info_path, "r", encoding="utf-8", errors="ignore") as f:
                lines = [ln.strip() for ln in f.read().splitlines()]
            for ln in lines:
                if not ln or ln.startswith("#"):
                    continue
                if ln.startswith("- **"):
                    meta_lines.append(ln.lstrip("- ").replace("**", ""))
                    if "الكتاب" in ln or "Judul" in ln:
                        title = ln.split(":", 1)[-1].replace("**", "").strip()
                    elif "المؤلف" in ln or "Penulis" in ln:
                        author = ln.split(":", 1)[-1].replace("**", "").strip()
                elif not title:
                    title = ln
                elif not author:
                    author = ln
        except Exception:
            pass
    if not title:
        cleaned = re.sub(r"^\d+_", "", fallback_folder)
        cleaned = re.sub(r"_md$", "", cleaned).replace("_", " — ").replace("-", " ")
        title = cleaned.strip()
    return title, author, meta_lines[:5]


def list_all_kitabs():
    categories = []
    total_kitab = 0
    total_indexed = 0
    for cat_slug, cat_label in KITAB_CATEGORIES:
        cat_dir = os.path.join(KITAB_ROOT, cat_slug)
        db_path = os.path.join(cat_dir, "_indeks", "kitab.db")
        tsv_path = os.path.join(cat_dir, "_indeks", "indeks-bab.tsv")
        counts_map = {}
        if os.path.exists(tsv_path):
            try:
                with open(tsv_path, "r", encoding="utf-8", errors="ignore") as tf:
                    next(tf, None)
                    for ln in tf:
                        k_name = ln.split("\t", 1)[0].strip()
                        if k_name:
                            counts_map[k_name] = counts_map.get(k_name, 0) + 1
            except Exception as exc:
                logger.warning("Gagal membaca indeks bab %s: %s", tsv_path, exc)
        db_exists = os.path.exists(db_path)

        items = []
        if os.path.isdir(cat_dir):
            for entry in sorted(os.listdir(cat_dir)):
                full = os.path.join(cat_dir, entry)
                if not os.path.isdir(full) or entry.startswith("_") or not entry.endswith("_md"):
                    continue
                info_path = os.path.join(full, "info-kitab.md")
                title, author, meta = _parse_info_kitab(info_path, entry)
                md_files = [f for f in os.listdir(full) if f.endswith(".md") and f != "info-kitab.md"]
                idx_count = counts_map.get(entry, 0)
                if idx_count == 0 and db_exists and len(md_files) > 0:
                    idx_count = len(md_files)
                if idx_count > 0:
                    total_indexed += 1
                total_kitab += 1
                items.append({
                    "folder": entry,
                    "title": title,
                    "author": author,
                    "meta": meta,
                    "md_files": len(md_files),
                    "indexed_pages": idx_count,
                })
        categories.append({
            "slug": cat_slug,
            "label": cat_label,
            "kitabs": items,
        })

    requests = _read_json_file(KITAB_REQUESTS_FILE, [])
    return {
        "categories": categories,
        "total_kitab": total_kitab,
        "total_indexed": total_indexed,
        "requests": requests,
    }


def _extract_text_from_upload(filename: str, raw_bytes: bytes) -> str:
    ext = os.path.splitext(filename or "")[1].lower()
    if ext == ".pdf":
        pdftotext_bin = shutil.which("pdftotext")
        if not pdftotext_bin:
            raise RuntimeError("Ekstraksi PDF membutuhkan `pdftotext` (poppler-utils) yang belum terpasang. Silakan unggah file `.md` atau `.txt`.")
        import tempfile
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tf:
            tf.write(raw_bytes)
            tmp_pdf = tf.name
        try:
            proc = subprocess.run([pdftotext_bin, tmp_pdf, "-"], capture_output=True, text=True, timeout=60)
            if proc.returncode != 0 or not proc.stdout.strip():
                raise RuntimeError("Gagal mengekstrak teks dari PDF.")
            return proc.stdout
        finally:
            if os.path.exists(tmp_pdf):
                os.remove(tmp_pdf)

    text = raw_bytes.decode("utf-8", errors="ignore")
    if ext in (".html", ".htm"):
        text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", text, flags=re.S | re.I)
        text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
        text = re.sub(r"</(p|div|h\d|li|tr)>", "\n", text, flags=re.I)
        text = re.sub(r"<[^>]+>", "", text)
    return text


def format_and_index_kitab(category: str, title: str, author: str, publisher: str, filename: str, raw_bytes: bytes):
    if category not in KITAB_CAT_MAP:
        raise ValueError("Kategori kitab tidak valid.")
    clean_title = (title or "").strip()
    if not clean_title:
        raise ValueError("Judul kitab wajib diisi.")
    clean_author = (author or "").strip() or "-"
    clean_pub = (publisher or "").strip() or "-"

    raw_text = _extract_text_from_upload(filename, raw_bytes).strip()
    if not raw_text:
        raise ValueError("Isi file kitab kosong.")

    cat_dir = os.path.join(KITAB_ROOT, category)
    os.makedirs(cat_dir, exist_ok=True)
    max_num = 0
    for entry in os.listdir(cat_dir):
        m = re.match(r"^(\d+)_", entry)
        if m and os.path.isdir(os.path.join(cat_dir, entry)):
            max_num = max(max_num, int(m.group(1)))

    title_slug = re.sub(r"[^a-zA-Z0-9]+", "-", clean_title).strip("-")[:40] or "Kitab-Baru"
    author_slug = re.sub(r"[^a-zA-Z0-9]+", "-", clean_author).strip("-")[:25] or "Anonim"
    prefix = f"{max_num + 1:02d}"
    folder_name = f"{prefix}_{title_slug}_{author_slug}_md"
    folder_path = os.path.join(cat_dir, folder_name)
    os.makedirs(folder_path, exist_ok=True)

    info_md = (
        f"# Informasi Kitab (Kartu Bibliografi)\n\n"
        f"{clean_title}\n\n"
        f"{clean_author}\n\n"
        f"- **الكتاب / Judul:** {clean_title}\n"
        f"- **المؤلف / Penulis:** {clean_author}\n"
        f"- **الناشر / Penerbit:** {clean_pub}\n"
        f"- **Ditambahkan:** {datetime.now().strftime('%Y-%m-%d %H:%M')}\n"
    )
    with open(os.path.join(folder_path, "info-kitab.md"), "w", encoding="utf-8") as f:
        f.write(info_md)

    # Format into system Markdown with page markers if not already present
    has_markers = bool(re.search(r">\s*\*الجزء:.*¦\s*الصفحة:", raw_text))
    lines = [ln.rstrip() for ln in raw_text.splitlines()]
    if has_markers:
        formatted_md = raw_text
    else:
        chunks = []
        buf = []
        page_no = 1
        for ln in lines:
            buf.append(ln)
            if len(buf) >= 35:
                chunks.append((page_no, "\n".join(buf).strip()))
                buf = []
                page_no += 1
        if buf:
            chunks.append((page_no, "\n".join(buf).strip()))
        out_parts = [f"# {clean_title}\n\n{clean_author}\n"]
        for pno, body in chunks:
            out_parts.append(f"> *الجزء: 1 ¦ الصفحة: {pno}*\n\n---\n\n{body}\n")
        formatted_md = "\n".join(out_parts)

    md_filename = f"{prefix}_{title_slug}.md"
    md_path = os.path.join(folder_path, md_filename)
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(formatted_md)

    # Index into _indeks/kitab.db (FTS5) & indeks-bab.tsv
    idx_dir = os.path.join(cat_dir, "_indeks")
    os.makedirs(idx_dir, exist_ok=True)
    db_path = os.path.join(idx_dir, "kitab.db")
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.execute(
        """CREATE VIRTUAL TABLE IF NOT EXISTS pages_fts USING fts5(
            kitab UNINDEXED,
            file UNINDEXED,
            start_line UNINDEXED,
            page_info UNINDEXED,
            text_orig UNINDEXED,
            text_norm
        )"""
    )

    page_rows = []
    bab_rows = []
    cur_page_info = "1"
    cur_start_line = 1
    cur_lines = []
    rel_file = f"{folder_name}/{md_filename}"
    marker_re = re.compile(r"^>\s*\*الجزء:\s*(.*?)\s*¦\s*الصفحة:\s*(.*?)\*\s*$")

    for line_no, ln in enumerate(formatted_md.splitlines(), start=1):
        m = marker_re.match(ln.strip())
        if m:
            if cur_lines:
                txt = "\n".join(cur_lines).strip()
                if txt:
                    page_rows.append((folder_name, rel_file, cur_start_line, cur_page_info, txt, normalize_ar(txt)))
                cur_lines = []
            cur_page_info = f"Juz {m.group(1)} | Hlm {m.group(2)}"
            cur_start_line = line_no
        else:
            if ln.strip() != "---":
                cur_lines.append(ln)
            if ln.startswith("#"):
                heading = ln.lstrip("#").strip()
                if heading:
                    bab_rows.append(f"{folder_name}\t{rel_file}\t{line_no}\t{heading}\t{normalize_ar(heading)}\n")

    if cur_lines:
        txt = "\n".join(cur_lines).strip()
        if txt:
            page_rows.append((folder_name, rel_file, cur_start_line, cur_page_info, txt, normalize_ar(txt)))

    if page_rows:
        cur.executemany(
            "INSERT INTO pages_fts (kitab, file, start_line, page_info, text_orig, text_norm) VALUES (?, ?, ?, ?, ?, ?)",
            page_rows,
        )
    conn.commit()
    conn.close()

    tsv_path = os.path.join(idx_dir, "indeks-bab.tsv")
    if bab_rows:
        write_header = not os.path.exists(tsv_path)
        with open(tsv_path, "a", encoding="utf-8") as tf:
            if write_header:
                tf.write("kitab\tfile\tbaris\tjudul_bab\tjudul_norm\n")
            tf.writelines(bab_rows)

    logger.info("Kitab baru ditambahkan & diindeks: %s/%s (%d halaman)", category, folder_name, len(page_rows))
    return {
        "category": category,
        "folder": folder_name,
        "md_file": md_filename,
        "indexed_pages": len(page_rows),
        "title": clean_title,
    }


def search_category_db(category: str, ar_query: str, limit: int = 4, kitab_filter: str = None):
    db_path = os.path.join(KITAB_ROOT, category, "_indeks", "kitab.db")
    if not os.path.exists(db_path):
        return []
    raw_terms = [q.strip() for q in re.split(r"[,،;|\n]+", ar_query or "") if q.strip()]
    if not raw_terms:
        return []
    results = []
    seen = set()
    try:
        conn = sqlite3.connect(db_path)
        for term in raw_terms[:4]:
            norm_q = normalize_ar(term).strip()
            tokens = [f'"{t}"' for t in norm_q.split() if t]
            if not tokens:
                continue
            fts_query = " AND ".join(tokens)
            if kitab_filter:
                rows = conn.execute(
                    """
                    SELECT kitab, file, start_line, page_info, text_orig
                    FROM pages_fts
                    WHERE text_norm MATCH ? AND kitab = ?
                    LIMIT ?
                    """,
                    (fts_query, kitab_filter, max(2, limit)),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT kitab, file, start_line, page_info, text_orig
                    FROM pages_fts
                    WHERE text_norm MATCH ?
                    LIMIT ?
                    """,
                    (fts_query, max(2, limit)),
                ).fetchall()
            for kitab, file_rel, line_no, page_info, text_orig in rows:
                key = (kitab, file_rel, line_no)
                if key in seen:
                    continue
                seen.add(key)
                clean_name = kitab.replace("_md", "")
                excerpt = re.sub(r"\s+", " ", text_orig).strip()
                if len(excerpt) > 750:
                    excerpt = excerpt[:750] + " ..."
                results.append(
                    {
                        "kitab": clean_name,
                        "file": f"{category}/{file_rel}:{line_no}",
                        "page": page_info or "-",
                        "excerpt": excerpt,
                    }
                )
                if len(results) >= limit:
                    break
            if len(results) >= limit:
                break
        conn.close()
        return results
    except Exception:
        return []


def _run_agy_cli(prompt: str, allow_write: bool, effort: str) -> str:
    cmd = [
        AGY_BIN,
        "-p",
        prompt,
        "--output-format",
        "text",
        "--effort",
        effort,
        "--print-timeout",
        "900s",
        "--add-dir",
        WORKSPACE_ROOT,
        "--dangerously-skip-permissions",
    ]
    if allow_write:
        cmd.extend(["--mode", "auto"])

    proc = subprocess.run(
        cmd,
        cwd=WORKSPACE_ROOT,
        capture_output=True,
        text=True,
        timeout=910,
    )
    out = (proc.stdout or "").strip()
    err = (proc.stderr or "").strip()
    if proc.returncode != 0:
        logger.warning("agy exit=%s stderr=%s", proc.returncode, err[:500])
    return out or err or "Tidak ada output dari agy."


def _run_claude_cli(prompt: str, allow_write: bool, effort: str) -> str:
    cmd = [
        CLAUDE_BIN,
        "-p",
        "--output-format",
        "text",
        "--effort",
        effort,
        "--add-dir",
        WORKSPACE_ROOT,
        "--dangerously-skip-permissions",
        "--strict-mcp-config",
    ]
    # Tanpa variabel API agar yang dipakai login langganan
    env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDECODE")}

    # Prompt dikirim lewat stdin karena bisa melebihi batas panjang argumen
    proc = subprocess.run(
        cmd,
        cwd=WORKSPACE_ROOT,
        env=env,
        input=prompt,
        capture_output=True,
        text=True,
        timeout=910,
    )
    out = (proc.stdout or "").strip()
    err = (proc.stderr or "").strip()
    if proc.returncode != 0:
        logger.warning("claude exit=%s stderr=%s", proc.returncode, err[:500])
    return out or err or "Tidak ada output dari claude."


def run_agy_agent(agent_id: str, stage: str, prompt_body: str, extra_format: str = "", allow_write: bool = False, effort: str = "low") -> dict:
    skill_text = read_skill(agent_id)
    full_prompt = (
        f"Berikut adalah SKILL.md dan peran wajib Anda:\n"
        f"---\n{skill_text}\n---\n\n"
        f"{prompt_body}\n\n"
        f"Jawab SINGKAT, AKURAT, dan terstruktur persis dalam baris berlabel berikut (tanpa blok kode markdown):\n"
        f"BUBBLE: <ringkasan 1-2 kalimat maksimal 165 karakter untuk balon teks di atas kepala>\n"
        f"DETAIL: <penjelasan lengkap/ringkas beserta kutipan Arab atau temuan jurnal>\n"
        f"CITATION: <sumber kitab/jurnal/DOI/halaman>\n"
        f"{extra_format}"
    )
    runner = _run_claude_cli if AI_PROVIDER == "claude" else _run_agy_cli
    try:
        logger.info("Menjalankan provider=%s agent=%s stage=%s allow_write=%s", AI_PROVIDER, agent_id, stage, allow_write)
        out = runner(full_prompt, allow_write, effort)
    except Exception as exc:
        logger.exception("Gagal menjalankan agent=%s: %s", agent_id, exc)
        out = f"BUBBLE: Gagal menjalankan {AI_PROVIDER} ({exc})\nDETAIL: {exc}\nCITATION: Error"

    parsed = {"BUBBLE": "", "DETAIL": "", "CITATION": "", "AHLI": "", "QUERY_EN": "", "QUERY_AR": "", "FOLLOWUP_AHLI": "", "FOLLOWUP_Q": "", "STATUS": "", "AYAT": "", "VALID": "", "TAMBAHAN": "", "KLAIM": "", "KATA": ""}
    for line in out.splitlines():
        s = line.strip()
        for key in parsed:
            if s.upper().startswith(key + ":"):
                parsed[key] = s.split(":", 1)[1].strip()
                break

    bubble = parsed["BUBBLE"] or (re.sub(r"\s+", " ", out).strip()[:160])
    detail = parsed["DETAIL"] or out
    citation = parsed["CITATION"] or f"Agent: {AGENT_SKILL_MAP[agent_id][0]}"

    return {
        "stage": stage,
        "agentId": agent_id,
        "bubble": bubble,
        "detail": detail,
        "citation": citation,
        "ahli_raw": parsed["AHLI"],
        "query_en": parsed["QUERY_EN"],
        "query_ar": parsed["QUERY_AR"],
        "followup_ahli": parsed["FOLLOWUP_AHLI"],
        "followup_q": parsed["FOLLOWUP_Q"],
        "status": parsed["STATUS"],
        "ayat_raw": parsed["AYAT"],
        "valid_raw": parsed["VALID"],
        "tambahan_raw": parsed["TAMBAHAN"],
        "klaim_raw": parsed["KLAIM"],
        "kata_raw": parsed["KATA"],
    }


def parse_appointed_experts(ahli_raw: str):
    if not ahli_raw or "none" in ahli_raw.lower():
        return []
    found = []
    low = ahli_raw.lower()
    for code in EXPERT_DOMAINS:
        if code in low or code.replace("_", " ") in low or code.replace("_", "-") in low:
            found.append(code)
    return found


def _extract_pdf_text(pdf_path: str, max_chars: int = 24000) -> str:
    """Ekstrak teks dari PDF final menggunakan pdftotext jika tersedia."""
    if not os.path.exists(pdf_path):
        return ""
    pdftotext_bin = shutil.which("pdftotext")
    if not pdftotext_bin:
        return ""
    try:
        proc = subprocess.run([pdftotext_bin, pdf_path, "-"], capture_output=True, text=True, timeout=60)
        return (proc.stdout or "").strip()[:max_chars]
    except Exception as exc:
        logger.warning("Gagal mengekstrak teks PDF %s: %s", pdf_path, exc)
        return ""


def _resolve_followup_agents(raw_str: str) -> list:
    """Petakan kode ahli/mazhab/dalil dari FOLLOWUP_AHLI ke agent_id di AGENT_SKILL_MAP."""
    if not raw_str or "none" in raw_str.lower():
        return []
    low = raw_str.lower()
    direct_keys = ("tafsir", "hadits", "fatwa_kontemporer", "pengukuran", "syafii", "hanafi", "maliki", "hanbali")
    found = []
    for k in direct_keys:
        if k in low or k.replace("_", " ") in low or k.replace("_", "-") in low:
            found.append(k)
    for code in EXPERT_DOMAINS:
        if code in low or code.replace("_", " ") in low or code.replace("_", "-") in low:
            lead_id = f"ahli_{code}_pimpinan"
            if lead_id not in found:
                found.append(lead_id)
    return found[:3]


def _run_pimpinan_specialist_followup(topic: str, ar_query: str, folder_name: str, agent_ids: list, question: str, emit) -> str:
    """Panggil 1x agent spesialis terkait untuk melengkapi data/rujukan atas arahan Ketua Tim Metodologi."""
    results = []

    def _call_team(aid: str):
        # Tafsir & Hadits wajib lewat alur tim: Ketua menunjuk, kode mengambil teks, Ketua memvalidasi
        modul = {"tafsir": tim_tafsir, "hadits": tim_hadits}[aid]
        folder_path = os.path.join(WORKSPACE_ROOT, "hasil", folder_name)

        def emit_lanjutan(event):
            target = event.get("step", event)
            if "stage" in target:
                target = {**target, "stage": f"Tindak Lanjut — {target['stage']}"}
                event = {**event, "step": target} if "step" in event else target
            emit(event)

        res = modul.jalankan(
            f"{topic}\nPertanyaan Ketua Tim Metodologi yang harus dijawab: {question}",
            "Tindak lanjut setelah peninjauan artikel.",
            folder_path, folder_name, run_agy_agent, emit_lanjutan, sub="tindak-lanjut",
        )
        emit_lanjutan({"type": "result", "step": res})
        return f"- {aid}: {res['detail']} ({res['citation']})"

    def _call_comparator():
        # Sama seperti tahap 7B: tanpa dokumen resmi yang membahas topik, tidak ada yang diteruskan
        folder_path = os.path.join(WORKSPACE_ROOT, "hasil", folder_name)
        try:
            with open(os.path.join(folder_path, "referensi-fatwa", "referensi-link-fatwa.md"), encoding="utf-8") as f:
                arsip = f.read()
        except OSError:
            arsip = "Tidak ada hasil penelusuran."
        res = pembanding.jalankan(topic, question, arsip, folder_path, folder_name, run_agy_agent, emit)
        return f"- Pembanding Keputusan Lembaga: {res['detail']} ({res['citation']})" if res else ""

    def _call_mazhab(aid: str):
        folder_path = os.path.join(WORKSPACE_ROOT, "hasil", folder_name)

        def emit_lanjutan(event):
            target = event.get("step", event)
            if "stage" in target:
                target = {**target, "stage": f"Tindak Lanjut — {target['stage']}"}
                event = {**event, "step": target} if "step" in event else target
            emit(event)

        res = tim_mazhab.jalankan(
            aid,
            topic,
            f"Pertanyaan lanjutan Ketua Tim Metodologi: {question}",
            "-",
            ar_query,
            folder_path,
            folder_name,
            run_agy_agent,
            emit_lanjutan,
            sub="tindak-lanjut",
        )
        emit_lanjutan({"type": "result", "step": res})
        return f"- {aid}: {res['detail']} ({res['citation']})"

    def _call_one(aid: str):
        if aid == "fatwa_kontemporer":
            return _call_comparator()
        if aid in ("tafsir", "hadits"):
            return _call_team(aid)
        if aid in ("syafii", "hanafi", "maliki", "hanbali"):
            return _call_mazhab(aid)
        stage_lbl = f"Tindak Lanjut Ahli — {aid}"
        emit({"type": "thinking", "agentId": aid, "stage": stage_lbl, "bubble": f"Menjawab klarifikasi Ketua Tim Metodologi: {question[:70]}..."})
        kitab_cat = AGENT_SKILL_MAP[aid][1]
        kitab_ctx = ""
        if kitab_cat and kitab_cat.startswith("kitab-"):
            hits = search_category_db(kitab_cat, ar_query or topic, 4)
            found = "\n".join(f"- {h['kitab']} ({h['page']} | {h['file']}): {h['excerpt']}" for h in hits) or "Tidak ada cuplikan langsung di DB."
            kitab_ctx = f"\n\nHasil pencarian kitab terkait (`{kitab_cat}`):\n{found}"
        res = run_agy_agent(
            aid,
            stage_lbl,
            (
                f"Topik: \"{topic}\" ({ar_query}).\n"
                f"Anda dipanggil oleh Ketua Tim Metodologi untuk melengkapi data/rujukan yang masih kurang pada artikel final di `hasil/{folder_name}/`.\n"
                f"Permintaan spesifik:\n{question}{kitab_ctx}\n\n"
                f"Jawab hanya berdasarkan kitab rujukan, jurnal di `hasil/{folder_name}/referensi-jurnal/`, atau fatwa di `hasil/{folder_name}/referensi-fatwa/` secara jujur dan presisi."
            ),
        )
        emit({"type": "result", "step": res})
        return f"- {aid}: {res['detail']} ({res['citation']})"

    with ThreadPoolExecutor(max_workers=max(1, len(agent_ids))) as ex:
        for txt in ex.map(_call_one, agent_ids):
            if txt:
                results.append(txt)
    return "\n".join(results)


def next_hasil_folder(topic: str):
    hasil_root = os.path.join(WORKSPACE_ROOT, "hasil")
    os.makedirs(hasil_root, exist_ok=True)
    max_num = 0
    for entry in os.listdir(hasil_root):
        m = re.match(r"^(\d+)_", entry)
        if m and os.path.isdir(os.path.join(hasil_root, entry)):
            max_num = max(max_num, int(m.group(1)))
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", topic.lower()).strip("-")[:50] or "pembahasan"
    folder_name = f"{max_num + 1:02d}_{slug}"
    folder_path = os.path.join(hasil_root, folder_name)
    os.makedirs(folder_path, exist_ok=True)
    return folder_name, slug, folder_path


def stream_agy_musyawarah(topic: str, explicit_ar: str, emit):
    ar_query = infer_arabic_query(topic, explicit_ar)
    folder_name, slug, folder_path = next_hasil_folder(topic)
    ref_dir = os.path.join(folder_path, "referensi-jurnal")
    fatwa_dir = os.path.join(folder_path, "referensi-fatwa")

    # Tahap 1: Pimpinan Musyawarah (Tashwir + Penunjukan Bidang Ahl al-Khibrah)
    emit({"type": "thinking", "agentId": "pimpinan", "stage": "1. Pembukaan, Tashwir & Penunjukan Panel Ahli", "bubble": "Merumuskan Tashwir al-Mas'alah & menunjuk seluruh Panel Ahl al-Khibrah yang relevan..."})
    pimp_res = run_agy_agent(
        "pimpinan",
        "1. Pembukaan, Tashwir & Penunjukan Panel Ahli",
        (
            f"Topik musyawarah dari pengguna: \"{topic}\" (kata kunci Arab: {ar_query}).\n"
            f"1. Rumuskan Tashwir al-Mas'alah & Takyif Fiqhi secara utuh dan mendalam.\n"
            f"2. Tentukan seluruh bidang Ahl al-Khibrah yang relevan secara ilmiah untuk membedah topik ini dari daftar: medis, ekonomi, teknologi, sains_falak, sosial_hukum, statistik (atau `none` bila perkara ibadah murni)."
        ),
        extra_format=(
            "AHLI: <kode bidang dipisah koma, misal: medis, statistik, ekonomi — atau none>\n"
            "QUERY_EN: <kata kunci pencarian jurnal ilmiah bahasa Inggris 2-4 kata, misal: tobacco smoking health>\n"
            "QUERY_AR: <2-3 istilah fiqh bahasa Arab dipisah koma untuk pencarian 35 kitab klasik, misal: الصرف, بيع الذهب, الوديعة>\n"
        ),
    )
    emit({"type": "result", "step": pimp_res})

    if not explicit_ar.strip() and pimp_res.get("query_ar") and re.search(r"[\u0600-\u06FF]", pimp_res["query_ar"]):
        ar_query = pimp_res["query_ar"].strip()
    appointed_codes = parse_appointed_experts(pimp_res.get("ahli_raw", ""))
    query_en = pimp_res.get("query_en") or topic

    # Tahap 2: Ketua Tim Metodologi (Awal) — Menetapkan Protokol Metodologi & Pertanyaan Kunci sebelum para ahli menelaah
    emit({"type": "thinking", "agentId": "pimpinan_metodologi", "stage": "2. Protokol Metodologi Awal (Ketua Tim Metodologi)", "bubble": "Menyusun kerangka metodologi & pertanyaan kunci bagi Panel Ahli dan 4 Mazhab..."})
    appointed_labels = ", ".join(EXPERT_DOMAINS[c][0] for c in appointed_codes) if appointed_codes else "Tidak ada (perkara ibadah murni)"
    protocol_res = run_agy_agent(
        "pimpinan_metodologi",
        "2. Protokol Metodologi Awal (Ketua Tim Metodologi)",
        (
            f"Sebagai Ketua Tim Metodologi (metodologi sidang ini adalah kaidah ushul fiqh; JANGAN merujuk atau menyebut metodologi lembaga mana pun), "
            f"tetapkan PROTOKOL METODOLOGI SIDANG sebelum para ahli menelaah topik \"{topic}\" ({ar_query}):\n"
            f"Rumusan Pimpinan Musyawarah: {pimp_res['detail']}\n"
            f"Panel Ahli yang ditunjuk: {appointed_labels}\n\n"
            f"Susun:\n"
            f"1. Pertanyaan teknis dan indikator pembuktian spesifik (tahqiq al-manath) yang WAJIB dijawab oleh tiap Panel Ahli yang ditunjuk.\n"
            f"2. Kerangka takyif fiqhi dan titik kunci yang harus dijawab oleh Ahli Dalil dan 4 Mazhab."
        ),
    )
    emit({"type": "result", "step": protocol_res})

    # Tahap 3 (Dinamis & Paralel): Panel Ahl al-Khibrah Putaran 1
    expert_summaries = []
    panel_journals_ctx = {}

    if appointed_codes:
        def run_expert_panel(code):
            label, _, jdomain, domain_kw = EXPERT_DOMAINS[code]
            pro_id = f"ahli_{code}_pro"
            kon_id = f"ahli_{code}_kontra"
            lead_id = f"ahli_{code}_pimpinan"
            is_open_stats = (code == "statistik")

            if is_open_stats:
                stat_dir = os.path.join(folder_path, "referensi-statistik")
                emit({"type": "thinking", "agentId": pro_id, "stage": f"3. Panel {label} (Putaran 1) — Ahli Pro", "bubble": f"Mengumpulkan data statistik dari sumber terbuka terkini ({topic[:50]})..."})
                emit({"type": "thinking", "agentId": kon_id, "stage": f"3. Panel {label} (Putaran 1) — Ahli Kontra", "bubble": "Menyiapkan telaah risiko & bias data dari sumber terbuka terkini..."})

                open_sources = cari_statistik.search_open_sources(
                    f"{topic} {query_en}".strip(), dest_dir=stat_dir, limit=8, prefix="stat"
                )
                if open_sources:
                    j_ctx = "\n".join(
                        f"- [{s['source']} | File lokal: hasil/{folder_name}/referensi-statistik/{s['text_file']} ({s['chars']} karakter)] {s['title']} | URL: {s['url']}"
                        for s in open_sources
                    )
                else:
                    j_ctx = "Belum ada arsip otomatis; gunakan pencarian sumber terbuka (BPS, BI, OJK, Kemenkes, World Bank, WHO, Our World in Data, laporan resmi publik)."
                panel_journals_ctx[code] = j_ctx
                source_intro = (
                    f"Berikut kumpulan **sumber terbuka & data statistik terkini** (tanpa perlu jurnal akademik) yang telah dihimpun di `hasil/{folder_name}/referensi-statistik/`:\n{j_ctx}\n\n"
                )
                source_rule = (
                    f"ATURAN WAJIB: Gunakan **sumber terbuka terkini** (baca file `.txt` di `hasil/{folder_name}/referensi-statistik/` dan/atau lengkapi dengan pencarian web ke portal resmi seperti BPS, BI, OJK, Kemenkes, data.go.id, World Bank, WHO, Our World in Data, atau laporan publik terverifikasi) — TIDAK PERLU merujuk jurnal ilmiah. Cantumkan Nama Lembaga/Sumber, Tahun/Tanggal Data, Judul Laporan/Dataset, dan URL secara jujur."
                )
            else:
                emit({"type": "thinking", "agentId": pro_id, "stage": f"3. Panel {label} (Putaran 1) — Ahli Pro", "bubble": f"Mengunduh min. 6 jurnal bereputasi ({query_en})..."})
                emit({"type": "thinking", "agentId": kon_id, "stage": f"3. Panel {label} (Putaran 1) — Ahli Kontra", "bubble": f"Menyiapkan telaah risiko dari 6 jurnal bereputasi..."})

                journals = cari_jurnal.search_and_download_journals(
                    f"{query_en} {domain_kw}".strip(), dest_dir=ref_dir, domain=jdomain, limit=6, prefix=code
                )
                if len(journals) < 6:
                    more = cari_jurnal.search_and_download_journals(
                        query_en, dest_dir=ref_dir, domain=jdomain, limit=6 - len(journals), prefix=code
                    )
                    journals.extend(more)

                if journals:
                    j_ctx = "\n".join(
                        f"- [{j['tier']} | ISSN {j['issn']} | PDF: hasil/{folder_name}/referensi-jurnal/{j['local_file']} ({j['size_kb']} KB) | FULL TEXT ({j.get('full_text_pages', 0)} hlm, {j.get('full_text_chars', 0)} karakter): hasil/{folder_name}/referensi-jurnal/{j.get('full_text_file', '')}] {j['authors']} ({j['year']}). {j['title']} {j['journal']}. {j['url']}"
                        for j in journals
                    )
                else:
                    j_ctx = "Tidak ditemukan PDF jurnal bereputasi Open-Access yang dapat diunduh."
                panel_journals_ctx[code] = j_ctx
                source_intro = (
                    f"Berikut kumpulan jurnal bereputasi (minimal 6 bila tersedia, prioritas internasional/Scopus lalu Indonesia) yang SUDAH DIUNDUH PDF-nya beserta EKSTRAK FULL TEXT seluruh halamannya (`.txt`) di `hasil/{folder_name}/referensi-jurnal/`:\n{j_ctx}\n\n"
                )
                source_rule = (
                    f"ATURAN WAJIB: BACA SELURUH ISI FILE FULL TEXT (`.txt`) dari setiap jurnal di atas secara utuh (termasuk Abstract, Methods, Results, Tabel, angka N/M/SD/p, Discussion, dan Conclusion) menggunakan tool baca file Anda. Jawab pertanyaan protokol metodologi secara mendalam berbasis isi penuh jurnal, dan hanya rujuk jurnal yang berhasil diunduh di atas (sertakan Penulis, Tahun, Jurnal, ISSN, DOI/URL, dan nama file lokal `referensi-jurnal/...pdf`)."
                )

            def run_side(aid, side_label, focus_instruction):
                res = run_agy_agent(
                    aid,
                    f"3. Panel {label} (Putaran 1) — {side_label}",
                    (
                        f"Topik: \"{topic}\". Peran Anda: {side_label} bidang {label}.\n"
                        f"Protokol & Pertanyaan Kunci dari Ketua Tim Metodologi:\n{protocol_res['detail']}\n\n"
                        f"{source_intro}"
                        f"{focus_instruction}\n"
                        f"{source_rule}"
                    ),
                )
                emit({"type": "result", "step": res})
                return res

            with ThreadPoolExecutor(max_workers=2) as sub_ex:
                if is_open_stats:
                    f_pro = sub_ex.submit(run_side, pro_id, "Ahli Pro (Manfaat)", "Gali seluruh sisi manfaat, peluang, keunggulan, atau dukungan data kuantitatif positif dari sumber terbuka terkini di atas.")
                    f_kon = sub_ex.submit(run_side, kon_id, "Ahli Kontra (Risiko)", "Gali seluruh sisi risiko, bahaya, kelemahan, kesenjangan cakupan, keterbatasan data, atau mudarat dari sumber terbuka terkini di atas.")
                else:
                    f_pro = sub_ex.submit(run_side, pro_id, "Ahli Pro (Manfaat)", "Gali seluruh sisi manfaat, peluang, keunggulan, atau dukungan data positif dari jurnal-jurnal di atas.")
                    f_kon = sub_ex.submit(run_side, kon_id, "Ahli Kontra (Risiko)", "Gali seluruh sisi risiko, bahaya, kelemahan, keterbatasan metodologis, atau mudarat dari jurnal-jurnal di atas.")
                res_pro = f_pro.result()
                res_kon = f_kon.result()

            lead_bubble = (
                "Menimbang bukti statistik sumber terbuka Pro vs Kontra secara objektif..."
                if is_open_stats
                else "Menimbang bukti jurnal Pro vs Kontra secara objektif..."
            )
            emit({"type": "thinking", "agentId": lead_id, "stage": f"3. Panel {label} (Putaran 1) — Ketua Tim", "bubble": lead_bubble})
            res_lead = run_agy_agent(
                lead_id,
                f"3. Panel {label} (Putaran 1) — Ketua Tim",
                (
                    f"Sebagai Ketua Tim Ahli {label}, timbang paparan Ahli Pro dan Ahli Kontra berikut untuk topik \"{topic}\" berdasarkan bobot bukti ilmiah dan konsensus riset, lalu simpulkan FAKTA ILMIAH OBJEKTIF lengkap dengan angka/ukuran konkret yang ditemukan:\n\n"
                    f"- Ahli Pro: {res_pro['detail']} ({res_pro['citation']})\n"
                    f"- Ahli Kontra: {res_kon['detail']} ({res_kon['citation']})"
                ),
            )
            emit({"type": "result", "step": res_lead})
            return (
                f"### Panel Ahli {label} (Putaran 1)\n"
                f"- Pro: {res_pro['detail']} ({res_pro['citation']})\n"
                f"- Kontra: {res_kon['detail']} ({res_kon['citation']})\n"
                f"- Kesimpulan Ketua Tim {label}: {res_lead['detail']}"
            )

        with ThreadPoolExecutor(max_workers=len(appointed_codes)) as ex:
            futs = [ex.submit(run_expert_panel, c) for c in appointed_codes]
            for fut in as_completed(futs):
                expert_summaries.append(fut.result())

    expert_ctx = "\n\n".join(expert_summaries) if expert_summaries else "Tidak ada Panel Ahli yang ditunjuk (perkara ibadah murni)."

    # Tahap 4 (Paralel): Tim Tafsir (tim_tafsir.py) dan Tim Hadits (tim_hadits.py)
    dalil_results = {}

    with ThreadPoolExecutor(max_workers=2) as ex:
        f_tl = ex.submit(tim_tafsir.jalankan, topic, protocol_res["bubble"], folder_path, folder_name, run_agy_agent, emit)
        f_hl = ex.submit(tim_hadits.jalankan, topic, protocol_res["bubble"], folder_path, folder_name, run_agy_agent, emit)
        tafsir_lead_res = f_tl.result()
        hadits_lead_res = f_hl.result()

    dalil_results["tafsir"] = tafsir_lead_res
    dalil_results["hadits"] = hadits_lead_res
    emit({"type": "result", "step": tafsir_lead_res})
    emit({"type": "result", "step": hadits_lead_res})

    # Tahap 5 (Paralel): 4 Mazhab (tiap mazhab punya 5-7 sub-agent kitab tanpa AI)
    mazhab_codes = ("syafii", "hanafi", "maliki", "hanbali")
    mazhab_results = {}

    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = {
            ex.submit(
                tim_mazhab.jalankan,
                aid,
                topic,
                protocol_res["detail"],
                expert_ctx,
                ar_query,
                folder_path,
                folder_name,
                run_agy_agent,
                emit,
            ): aid
            for aid in mazhab_codes
        }
        for fut in as_completed(futs):
            res = fut.result()
            mazhab_results[res["agentId"]] = res
            emit({"type": "result", "step": res})

    dalil_ctx = "\n".join(f"- {k}: {v['detail']} ({v['citation']})" for k, v in dalil_results.items()
                          if v["detail"] not in (tim_tafsir.TIDAK_ADA, tim_hadits.TIDAK_ADA))
    mazhab_ctx = "\n".join(f"- {k}: {v['detail']} ({v['citation']})" for k, v in mazhab_results.items())

    # Tahap 5B: Tim Ushul Fiqh (lihat tim_ushul.py) sebagai metodologi istinbath
    ushul_res = tim_ushul.jalankan(
        topic,
        f"Dalil Pokok:\n{dalil_ctx or '-'}\n\nPendapat 4 Mazhab:\n{mazhab_ctx}\n\nFakta Panel Ahli:\n{expert_ctx}",
        folder_path, folder_name, run_agy_agent, emit,
    )
    emit({"type": "result", "step": ushul_res})

    # Tahap 6: Ahli Pengukuran (Logika Ukur)
    emit({"type": "thinking", "agentId": "pengukuran", "stage": "6. Logika Ukur & Audit Ambang Batas", "bubble": "Memetakan ambang batas hukum & memeriksa kecukupan satuan ukuran..."})

    def run_pengukuran_awal():
        res = run_agy_agent(
            "pengukuran",
            "6. Logika Ukur & Audit Ambang Batas",
            (
                f"Topik: \"{topic}\" ({ar_query}).\n"
                f"Fakta Panel Ahli (Putaran 1):\n{expert_ctx}\n\n"
                f"Dalil Pokok:\n{dalil_ctx}\n\n"
                f"Pandangan 4 Mazhab:\n{mazhab_ctx}\n\n"
                f"Tugas Anda sebagai Ahli Pengukuran (Logika Ukur):\n"
                f"1. Identifikasi seluruh syarat, batas aman, atau ambang batas (threshold) dari Dalil, 4 Mazhab, dan Panel Ahli.\n"
                f"2. Konversikan ambang batas tersebut ke satuan nyata sehari-hari yang mudah dipahami masyarakat umum menggunakan logika dan perhitungan yang transparan.\n"
                f"3. Jika masih ada variabel, satuan, atau data empiris yang belum tersedia dari Panel Ahli Putaran 1 untuk membuat ukuran benar-benar jelas (misalnya takaran per porsi, batas harian, rasio spesifik, atau angka risiko), JANGAN mengarang angka — cantumkan bidang ahli yang perlu ditanya ulang pada Putaran ke-2 di baris FOLLOWUP_AHLI dan pertanyaan konkretnya di FOLLOWUP_Q."
            ),
            extra_format=(
                "FOLLOWUP_AHLI: <kode bidang ahli yang perlu dipanggil Putaran ke-2: medis/ekonomi/teknologi/sains_falak/sosial_hukum/statistik — atau none jika semua variabel ukuran sudah lengkap>\n"
                "FOLLOWUP_Q: <pertanyaan teknis/satuan spesifik yang perlu dijawab pada Putaran ke-2 — atau none>\n"
            ),
        )
        emit({"type": "result", "step": res})
        return res

    ukur_res = run_pengukuran_awal()

    # Tahap 6B (Putaran ke-2 Ahli bila masih ada informasi/satuan yang dibutuhkan)
    followup_codes = parse_appointed_experts(ukur_res.get("followup_ahli", ""))
    followup_q = (ukur_res.get("followup_q") or "").strip()
    round2_summaries = []

    if followup_codes and followup_q and followup_q.lower() != "none":
        def run_expert_round2(code):
            label, _, jdomain, domain_kw = EXPERT_DOMAINS[code]
            lead_id = f"ahli_{code}_pimpinan"
            is_open_stats = (code == "statistik")
            emit({"type": "thinking", "agentId": lead_id, "stage": f"6B. Panel {label} (Putaran 2 — Klarifikasi)", "bubble": f"Menjawab pertanyaan lanjutan Ahli Pengukuran: {followup_q[:70]}..."})

            j_ctx = panel_journals_ctx.get(code, "")
            if is_open_stats:
                stat_dir = os.path.join(folder_path, "referensi-statistik")
                extra_s = cari_statistik.search_open_sources(
                    f"{topic} {followup_q[:60]}".strip(),
                    dest_dir=stat_dir,
                    limit=4,
                    prefix=f"{code}_r2",
                )
                if extra_s:
                    extra_txt = "\n".join(
                        f"- [{s['source']} | File lokal: hasil/{folder_name}/referensi-statistik/{s['text_file']} ({s['chars']} karakter)] {s['title']} | URL: {s['url']}"
                        for s in extra_s
                    )
                    j_ctx = (j_ctx + "\n" + extra_txt).strip()
                r2_sources_block = (
                    f"Sumber terbuka & data statistik terkini di `hasil/{folder_name}/referensi-statistik/`:\n{j_ctx or 'Gunakan data sumber terbuka terkini dari Putaran 1 atau pencarian web resmi.'}\n\n"
                    f"Gunakan data sumber terbuka terkini (BPS, BI, OJK, Kemenkes, data.go.id, World Bank, WHO, Our World in Data, dll.) tanpa perlu jurnal akademik, lalu jawab secara presisi dengan angka, takaran, satuan, atau parameter konkret beserta URL sumbernya."
                )
            else:
                # Unduh jurnal tambahan khusus untuk pertanyaan lanjutan bila perlu
                extra_j = cari_jurnal.search_and_download_journals(
                    f"{query_en} {domain_kw} {followup_q[:60]}".strip(),
                    dest_dir=ref_dir,
                    domain=jdomain,
                    limit=3,
                    prefix=f"{code}_r2",
                )
                if extra_j:
                    extra_txt = "\n".join(
                        f"- [{j['tier']} | ISSN {j['issn']} | PDF: hasil/{folder_name}/referensi-jurnal/{j['local_file']} ({j['size_kb']} KB) | FULL TEXT ({j.get('full_text_pages', 0)} hlm, {j.get('full_text_chars', 0)} karakter): hasil/{folder_name}/referensi-jurnal/{j.get('full_text_file', '')}] {j['authors']} ({j['year']}). {j['title']} {j['journal']}. {j['url']}"
                        for j in extra_j
                    )
                    j_ctx = (j_ctx + "\n" + extra_txt).strip()
                r2_sources_block = (
                    f"Jurnal PDF bereputasi beserta FULL TEXT (`.txt`) seluruh halamannya yang tersedia di `hasil/{folder_name}/referensi-jurnal/`:\n{j_ctx or 'Gunakan data terverifikasi dari jurnal Putaran 1.'}\n\n"
                    f"WAJIB baca file FULL TEXT (`.txt`) jurnal yang relevan secara utuh menggunakan tool baca file Anda, lalu jawab secara presisi dengan angka, takaran, satuan, atau parameter konkret dari jurnal."
                )

            res_r2 = run_agy_agent(
                lead_id,
                f"6B. Panel {label} (Putaran 2 — Klarifikasi)",
                (
                    f"Topik: \"{topic}\". Anda dipanggil kembali pada PUTARAN KE-2 sebagai Ketua Tim Ahli {label}.\n"
                    f"Pertanyaan lanjutan yang perlu diklarifikasi agar batasan/ukuran hukum menjadi jelas:\n{followup_q}\n\n"
                    f"{r2_sources_block}"
                ),
            )
            emit({"type": "result", "step": res_r2})
            return f"### Klarifikasi Putaran 2 — Panel Ahli {label}\n{res_r2['detail']} ({res_r2['citation']})"

        with ThreadPoolExecutor(max_workers=len(followup_codes)) as ex:
            futs = [ex.submit(run_expert_round2, c) for c in followup_codes]
            for fut in as_completed(futs):
                round2_summaries.append(fut.result())

        # Finalisasi perhitungan oleh Ahli Pengukuran setelah mendapat jawaban Putaran ke-2
        round2_ctx = "\n\n".join(round2_summaries)
        emit({"type": "thinking", "agentId": "pengukuran", "stage": "6B. Finalisasi Logika Ukur (Pasca Putaran 2)", "bubble": "Menyelesaikan konversi ukuran konkret berdasarkan jawaban Putaran 2..."})
        ukur_res = run_agy_agent(
            "pengukuran",
            "6B. Finalisasi Logika Ukur (Pasca Putaran 2)",
            (
                f"Topik: \"{topic}\".\n"
                f"Analisis awal Anda:\n{ukur_res['detail']}\n\n"
                f"Jawaban Klarifikasi Putaran ke-2 dari Panel Ahli:\n{round2_ctx}\n\n"
                f"Selesaikan perhitungan logis dan operasionalisasi ambang batas konkret ke dalam satuan nyata sehari-hari yang mudah dipahami masyarakat umum."
            ),
        )
        emit({"type": "result", "step": ukur_res})
        expert_ctx = expert_ctx + "\n\n" + round2_ctx

    summary_ctx = (
        f"Topik: {topic} ({ar_query})\n"
        f"Pimpinan Musyawarah: {pimp_res['detail']}\n\n"
        f"Protokol Metodologi Awal (Ketua Tim Metodologi):\n{protocol_res['detail']}\n\n"
        f"Fakta Panel Ahl al-Khibrah (Putaran 1 & Klarifikasi Putaran 2 bila ada):\n{expert_ctx}\n\n"
        f"Dalil Pokok:\n{dalil_ctx}\n\n"
        f"Pendapat 4 Mazhab:\n{mazhab_ctx}\n\n"
        + (f"Analisis Tim Ushul Fiqh:\n{ushul_res['detail']} ({ushul_res['citation']})\n\n" if ushul_res["detail"] != tim_ushul.TIDAK_ADA else "")
        + f"Operasionalisasi Pengukuran & Batasan Konkret (Ahli Pengukuran):\n{ukur_res['detail']} ({ukur_res['citation']})"
    )

    # Tahap 7: Tarjih oleh Ketua Tim Metodologi dengan kaidah ushul fiqh
    emit({"type": "thinking", "agentId": "pimpinan_metodologi", "stage": "7. Tarjih Final (Ketua Tim Metodologi)", "bubble": "Menimbang dalil, mazhab, dan fakta dengan kaidah ushul fiqh..."})
    pimp_met_res = run_agy_agent(
        "pimpinan_metodologi",
        "7. Tarjih Final (Ketua Tim Metodologi)",
        (
            f"Sebagai Ketua Tim Metodologi, tetapkan TARJIH FINAL untuk topik \"{topic}\". Metodologinya adalah kaidah ushul fiqh dari analisis Tim Ushul "
            f"dan teks kitabnya (`hasil/{folder_name}/tim-ushul/keluaran.md`). Petakan titik temu dan titik beda mazhab, jelaskan wajh al-tarjih dari dalil ke hukum, "
            f"gunakan fakta ahli dan hasil pengukuran, lalu rumuskan kesimpulan hukum beserta dawabit-nya. DILARANG mengatasnamakan atau menyebut metodologi maupun sikap lembaga mana pun. "
            f"Bila dasar suatu bagian belum cukup, nyatakan belum dapat ditetapkan.\n\nKonteks Musyawarah Lengkap:\n{summary_ctx}"
        ),
        effort="medium",
    )
    emit({"type": "result", "step": pimp_met_res})

    # Tahap 7B: perbandingan dengan keputusan lembaga (sesudah tarjih)
    archive = cari_fatwa.search_and_archive_fatwas(topic, query_en, fatwa_dir)
    try:
        with open(archive["md_path"], "r", encoding="utf-8") as f:
            fatwa_md = f.read()
    except OSError:
        fatwa_md = "Tidak ada hasil penelusuran."
    banding = pembanding.jalankan(topic, pimp_met_res["detail"], fatwa_md, folder_path, folder_name, run_agy_agent, emit)

    # Tahap 7C: bila ada perbedaan penting, tarjih ditinjau sekali lagi terhadap dalil
    if banding and banding["status"] == "BEDA":
        emit({"type": "thinking", "agentId": "pimpinan_metodologi", "stage": "7C. Tinjau Ulang Tarjih", "bubble": "Memeriksa ulang dalil pada titik yang berbeda..."})
        pimp_met_res = run_agy_agent(
            "pimpinan_metodologi",
            "7C. Tinjau Ulang Tarjih",
            (
                f"Topik: \"{topic}\". Tarjih Anda berbeda pada hal penting dengan pembanding berikut:\n{banding['detail']} ({banding['citation']})\n\n"
                f"Periksa ulang dalil dan kaidah ushul pada titik yang berbeda. Ubah tarjih HANYA bila dalil atau faktanya memang menuntut, bukan karena nama lembaga. "
                f"DETAIL harus berisi TARJIH FINAL yang lengkap (dipertahankan atau diperbaiki), tanpa menyebut lembaga.\n\n"
                f"Tarjih sebelumnya:\n{pimp_met_res['detail']}\n\nKonteks Musyawarah:\n{summary_ctx}"
            ),
            effort="medium",
        )
        emit({"type": "result", "step": pimp_met_res})
    banding_ctx = (f"\n\nPembanding Keputusan Lembaga (dari dokumen resmi yang dibaca):\n{banding['detail']} ({banding['citation']})" if banding else "")

    # Tahap 8: Agent Notulis — Menyusun Artikel Jurnal IMRaD + APA 7th Edition
    emit({"type": "thinking", "agentId": "notulis", "stage": "8. Penyusunan Artikel Jurnal Final", "bubble": f"Menyusun artikel jurnal IMRaD (APA 7th) ke hasil/{folder_name}/{slug}.md..."})
    notulis_res = run_agy_agent(
        "notulis",
        "8. Penyusunan Artikel Jurnal Final",
        (
            f"Susun ARTIKEL JURNAL ILMU SYARIAH siap terbit yang tenang, mengalir, mendalam, dan netral untuk topik \"{topic}\". "
            f"WAJIB: (1) JANGAN gunakan BAB I–VI, JANGAN gunakan garis pemisah `---`, JANGAN buat matriks pengulangan 4 mazhab, JANGAN sebut istilah internal ('Sistem 32 Agent', 'Nomor Risalah', 'Pro/Kontra/Pimpinan Ahli/Ketua Tim', 'Putaran 1/2'), dan DILARANG KERAS menggunakan Em-Dash (`—`) — gunakan koma atau tanda kurung; "
            f"(2) Struktur utama WAJIB mengikuti pola IMRaD: Judul (1 bahasa Indonesia), Abstrak & Kata Kunci, Abstract (diawali judul Inggris) & Keywords, Pendahuluan, Metode Penelitian, Hasil dan Pembahasan (memuat Tinjauan Fakta Ilmiah, Landasan Dalil Al-Qurʾān & Hadits, Perbandingan Empat Mazhab, Perbandingan Keputusan Lembaga HANYA bila bahan memuat 'Pembanding Keputusan Lembaga', Operasionalisasi Pengukuran dan Batasan Hukum, serta Analisis Ushul Fiqh dan Tarjih Final), Kesimpulan, Daftar Pustaka; seluruh heading memakai Title Case APA 7th; terapkan aturan italics (istilah asing/kitab miring; serapan baku KBBI & 'et al.' tegak), Koma Oxford, titik/koma di dalam tanda kutip penutup, en-dash (`–`) untuk rentang, serta Unicode `ʿ` (ain) dan `ʾ` (hamzah); "
            f"(3) WAJIB KUTIPAN TEKS ASLI KITAB: Setiap dalil Al-Qurʾān, Hadits, Tafsir, dan rujukan 4 Mazhab WAJIB menyertakan **teks Arab asli (*verbatim*)** dalam blok kutipan (`> ...`) persis sebagaimana disampaikan dari kitab lokal, diikuti langsung oleh terjemahan bahasa Indonesianya (`*\"...\"*`) dan sitasi APA 7th `(Pengarang, Tahun, Juz X, hlm. Y)` — DILARANG hanya memparafrase tanpa teks Arab aslinya; "
            f"(4) Gunakan sitasi **APA 7th Edition**: sitasi dalam teks `(Penulis, Tahun)` atau `(Pengarang, Tahun, Juz/Hlm.)` — TANPA `[1]` dan TANPA Catatan Akhir — lalu susun **Daftar Pustaka** dalam **satu daftar alfabetis tunggal** APA 7th (tanpa subkategori, tanpa kota penerbit, tanpa nomor/bullet, tanpa titik setelah DOI/URL, mencakup kitab induk, jurnal PDF di `referensi-jurnal/`, sumber terbuka statistik di `referensi-statistik/` bila ada, dan fatwa resmi dari `referensi-fatwa/`). "
            f"(5) ATURAN LEMBAGA: lembaga (apa pun) hanya boleh disebut bila ada pada bagian 'Pembanding Keputusan Lembaga'. Bila bagian itu tidak ada, JANGAN menyebut nama lembaga fatwa mana pun "
            f"di bagian mana pun, termasuk Abstrak, Metode Penelitian, dan Daftar Pustaka, jangan membuat subbab perbandingan lembaga, dan jangan menulis klaim bahwa suatu lembaga belum membahas atau fatwa tidak ditemukan. "
            f"Metodologi istinbath yang ditulis adalah ushul fiqh.\n"
            f"Ikuti persis `metodologi/hasil/format-final.md`, simpan PERSIS ke `hasil/{folder_name}/{slug}.md`, dan perbarui tabel pemetaan di `hasil/readmi.md`.\n\n"
            f"{summary_ctx}\n\nTarjih Final Ketua Tim Metodologi:\n{pimp_met_res['detail']}{banding_ctx}"
        ),
        allow_write=True,
    )
    emit({"type": "result", "step": notulis_res})
    md_target = os.path.join(folder_path, f"{slug}.md")
    pdf_target = os.path.join(folder_path, f"{slug}.pdf")
    if os.path.exists(md_target):
        try:
            pdf_journal.markdown_to_journal_pdf(md_target, pdf_target)
        except Exception as exc:
            logger.exception("Gagal membuat PDF untuk %s: %s", md_target, exc)

    # Tahap 9: Asisten Peninjau memeriksa fundamental pembahasan pada PDF final -> Ketua Tim Metodologi (berbasis Ahli)
    if os.path.exists(pdf_target) or os.path.exists(md_target):
        pdf_text = _extract_pdf_text(pdf_target)
        if not pdf_text and os.path.exists(md_target):
            with open(md_target, "r", encoding="utf-8", errors="ignore") as mf:
                pdf_text = mf.read()[:24000]

        emit({
            "type": "thinking",
            "agentId": "asisten_peninjau",
            "stage": "9. Peninjauan Fundamental PDF Final",
            "bubble": f"Memeriksa fundamental pembahasan pada {slug}.pdf terhadap hasil sidang...",
        })
        review_res = run_agy_agent(
            "asisten_peninjau",
            "9. Peninjauan Fundamental PDF Final",
            (
                f"Periksa PDF final di `hasil/{folder_name}/{slug}.pdf` untuk topik \"{topic}\" terhadap ringkasan hasil sidang berikut. "
                f"Fokus HANYA pada 4 pilar fundamental (akurasi tarjih & dawabit, kejujuran & kelengkapan rujukan, alur istinbath & wajh al-tarjih, ketuntasan masalah). "
                f"Secara khusus pada pilar kelengkapan rujukan, pastikan bagian Daftar Pustaka sudah mencatat SELURUH referensi (kitab tafsir, hadits, kitab 4 mazhab, ushul fiqh, jurnal/sumber ilmiah, dan keputusan lembaga bila ada) yang dikutip/digunakan di dalam tubuh artikel; jika ada referensi yang dipakai di teks tetapi belum masuk Daftar Pustaka, nyatakan `PERLU_TINDAK_LANJUT` dengan tag `[PERBAIKI_ARTIKEL]` dan sebutkan daftar referensi yang terlewat.\n\n"
                f"=== TEKS PDF FINAL ===\n{pdf_text}\n\n"
                f"=== TARJIH FINAL KETUA TIM METODOLOGI ===\n{pimp_met_res['detail']}{banding_ctx}\n\n"
                f"ATURAN LEMBAGA: nyatakan PERLU_TINDAK_LANJUT [PERBAIKI_ARTIKEL] bila artikel menyebut lembaga fatwa yang tidak ada pada 'Pembanding Keputusan Lembaga', "
                f"memuat klaim bahwa suatu lembaga belum membahas atau fatwa tidak ditemukan, atau menyandarkan metodologi/tarjih kepada lembaga.\n\n"
                f"=== RINGKASAN SIDANG TAHAP 1-7 ===\n{summary_ctx[:10000]}"
            ),
            extra_format="STATUS: <LOLOS atau PERLU_TINDAK_LANJUT>\n",
            effort="medium",
        )
        emit({"type": "result", "step": review_res})

        needs_followup = "PERLU_TINDAK_LANJUT" in (review_res.get("status") or "").upper() or (
            "LOLOS" not in (review_res.get("status") or "").upper() and "PERLU_TINDAK_LANJUT" in (review_res.get("detail") or "").upper()
        )
        if needs_followup:
            emit({
                "type": "thinking",
                "agentId": "pimpinan_metodologi",
                "stage": "9B. Tindak Lanjut Ketua Tim Metodologi",
                "bubble": "Menelaah catatan Asisten Peninjau & menentukan rujukan ahli yang diperlukan...",
            })
            pm_rev_res = run_agy_agent(
                "pimpinan_metodologi",
                "9B. Tindak Lanjut Ketua Tim Metodologi",
                (
                    f"Sebagai Ketua Tim Metodologi, telaah catatan Asisten Peninjau berikut untuk artikel `{slug}.pdf` (topik \"{topic}\").\n"
                    f"ATURAN WAJIB: DILARANG mengarang data/dalil/rujukan dari ingatan sendiri. Jika ada temuan `[DATA_AHLI_KURANG]`, wajib sebutkan agent spesialis di FOLLOWUP_AHLI dan pertanyaan konkretnya di FOLLOWUP_Q.\n\n"
                    f"Catatan Asisten Peninjau:\n{review_res['detail']}\n\n"
                    f"Ringkasan Sidang:\n{summary_ctx[:8000]}\n\nTarjih Final:\n{pimp_met_res['detail']}"
                ),
                extra_format=(
                    "FOLLOWUP_AHLI: <tafsir/hadits/fatwa_kontemporer/pengukuran/syafii/hanafi/maliki/hanbali/medis/ekonomi/teknologi/sains_falak/sosial_hukum/statistik atau none>\n"
                    "FOLLOWUP_Q: <pertanyaan konkret untuk spesialis tersebut, atau none>\n"
                ),
                effort="medium",
            )
            emit({"type": "result", "step": pm_rev_res})

            rev_agents = _resolve_followup_agents(pm_rev_res.get("followup_ahli", ""))
            rev_q = (pm_rev_res.get("followup_q") or "").strip()
            specialist_ctx = ""
            if rev_agents and rev_q and rev_q.lower() != "none":
                specialist_ctx = _run_pimpinan_specialist_followup(topic, ar_query, folder_name, rev_agents, rev_q, emit)
                emit({
                    "type": "thinking",
                    "agentId": "pimpinan_metodologi",
                    "stage": "9C. Arahan Final Ketua Tim Metodologi",
                    "bubble": "Merumuskan perbaikan artikel berdasarkan jawaban spesialis...",
                })
                pm_rev_res = run_agy_agent(
                    "pimpinan_metodologi",
                    "9C. Arahan Final Ketua Tim Metodologi",
                    (
                        f"Berdasarkan jawaban spesialis berikut untuk topik \"{topic}\", rumuskan arahan perbaikan substansi yang tepat untuk `agent-notulis`:\n\n"
                        f"Catatan Awal Asisten Peninjau:\n{review_res['detail']}\n\n"
                        f"Jawaban Spesialis:\n{specialist_ctx}"
                    ),
                    effort="medium",
                )
                emit({"type": "result", "step": pm_rev_res})

            emit({
                "type": "thinking",
                "agentId": "notulis",
                "stage": "9D. Penyempurnaan Artikel Final",
                "bubble": f"Memperbaiki hasil/{folder_name}/{slug}.md sesuai arahan Pimpinan & merender ulang PDF...",
            })
            notulis_rev_res = run_agy_agent(
                "notulis",
                "9D. Penyempurnaan Artikel Final",
                (
                    f"EDIT LANGSUNG file asli `hasil/{folder_name}/{slug}.md` untuk topik \"{topic}\" berdasarkan arahan Ketua Tim Metodologi berikut.\n"
                    f"Tetap patuhi penuh `metodologi/hasil/format-final.md` (IMRaD, APA 7th, tanpa em-dash, tanpa istilah internal sistem/tinjauan).\n\n"
                    f"Arahan Perbaikan Ketua Tim Metodologi:\n{pm_rev_res['detail']}"
                    + (f"\n\nData Spesialis Terverifikasi:\n{specialist_ctx}" if specialist_ctx else "")
                ),
                allow_write=True,
            )
            emit({"type": "result", "step": notulis_rev_res})
            if os.path.exists(md_target):
                try:
                    pdf_journal.markdown_to_journal_pdf(md_target, pdf_target)
                except Exception as exc:
                    logger.exception("Gagal merender ulang PDF untuk %s: %s", md_target, exc)

    emit({"type": "done", "topic": topic, "ar_query": ar_query, "folder": folder_name})


def stream_pembina_followup(folder: str, topic: str, instruction: str, emit):
    """Menjalankan tindak lanjut/update pasca-sidang berdasarkan masukan pengguna langsung pada file asli tanpa duplikasi file."""
    hasil_root = os.path.join(WORKSPACE_ROOT, "hasil")
    folder_path = os.path.join(hasil_root, folder)
    if not os.path.isdir(folder_path):
        raise FileNotFoundError(f"Folder hasil tidak ditemukan: {folder}")

    mds = [f for f in os.listdir(folder_path) if f.endswith(".md") and f != "riwayat-pembina.md"]
    if not mds:
        raise FileNotFoundError(f"File artikel .md tidak ditemukan di hasil/{folder}")

    md_filename = mds[0]
    md_path = os.path.join(folder_path, md_filename)
    with open(md_path, "r", encoding="utf-8", errors="ignore") as f:
        existing_md = f.read()

    fatwa_ref_path = os.path.join(folder_path, "referensi-fatwa", "referensi-link-fatwa.md")
    fatwa_ref_ctx = ""
    if os.path.exists(fatwa_ref_path):
        try:
            with open(fatwa_ref_path, "r", encoding="utf-8", errors="ignore") as ff:
                fatwa_ref_ctx = f"\n\nReferensi fatwa yang tersimpan (`referensi-fatwa/referensi-link-fatwa.md`):\n{ff.read()[:4000]}"
        except Exception:
            pass

    emit({
        "type": "result",
        "step": {
            "stage": "Tinjauan Masukan",
            "agentId": "pembina",
            "bubble": instruction[:160],
            "detail": instruction,
            "citation": f"hasil/{folder}/{md_filename}",
        },
    })

    emit({
        "type": "thinking",
        "agentId": "pimpinan_metodologi",
        "stage": "Tindak Lanjut Dewan Metodologi",
        "bubble": "Menelaah masukan & merumuskan jawaban serta penyempurnaan materi...",
    })
    pm_res = run_agy_agent(
        "pimpinan_metodologi",
        "Tindak Lanjut Dewan Metodologi",
        (
            f"Anda adalah Ketua Tim Metodologi. Pembahasan untuk topik \"{topic}\" telah menghasilkan artikel di `hasil/{folder}/{md_filename}`.\n"
            f"Terdapat masukan/pertanyaan/permintaan tambahan berikut:\n\"{instruction}\"\n\n"
            f"Tugas Anda:\n"
            f"1. Jawab pertanyaan atau jelaskan hal yang kurang jelas secara ilmiah, objektif, dan berdasar dalil/referensi.\n"
            f"2. DILARANG mengarang data/dalil/rujukan baru dari ingatan sendiri. Jika masukan ini membutuhkan rujukan kitab/hadits/tafsir/fakta ahli yang belum ada di artikel, sebutkan agent spesialisnya di FOLLOWUP_AHLI dan pertanyaannya di FOLLOWUP_Q.\n"
            f"3. Susun arahan materi penyempurnaan yang perlu diintegrasikan ke dalam artikel jurnal (tanpa pernah menyebut kata 'Pembina', 'Masukan', 'revisi', atau proses internal).\n\n"
            f"Cuplikan artikel saat ini:\n{existing_md[:12000]}{fatwa_ref_ctx}"
        ),
        extra_format=(
            "FOLLOWUP_AHLI: <tafsir/hadits/fatwa_kontemporer/pengukuran/syafii/hanafi/maliki/hanbali/medis/ekonomi/teknologi/sains_falak/sosial_hukum/statistik atau none>\n"
            "FOLLOWUP_Q: <pertanyaan konkret untuk spesialis tersebut, atau none>\n"
        ),
        effort="medium",
    )
    emit({"type": "result", "step": pm_res})

    followup_agents = _resolve_followup_agents(pm_res.get("followup_ahli", ""))
    followup_q = (pm_res.get("followup_q") or "").strip()
    specialist_ctx = ""
    if followup_agents and followup_q and followup_q.lower() != "none":
        specialist_ctx = _run_pimpinan_specialist_followup(topic, "", folder, followup_agents, followup_q, emit)
        pm_res = run_agy_agent(
            "pimpinan_metodologi",
            "Tindak Lanjut Dewan Metodologi (Berbasis Ahli)",
            (
                f"Berdasarkan jawaban spesialis berikut untuk masukan \"{instruction}\" pada topik \"{topic}\", rumuskan arahan penyempurnaan final untuk `agent-notulis`:\n\n"
                f"Jawaban Spesialis:\n{specialist_ctx}"
            ),
            effort="medium",
        )
        emit({"type": "result", "step": pm_res})

    emit({
        "type": "thinking",
        "agentId": "notulis",
        "stage": "Pembaruan Artikel Jurnal",
        "bubble": f"Memperbarui artikel asli hasil/{folder}/{md_filename} & merender ulang PDF...",
    })
    notulis_res = run_agy_agent(
        "notulis",
        "Pembaruan Artikel Jurnal",
        (
            f"EDIT LANGSUNG file asli yang sudah ada di `hasil/{folder}/{md_filename}` untuk topik \"{topic}\" berdasarkan hasil telaah tindak lanjut berikut.\n"
            f"ATURAN WAJIB:\n"
            f"1. EDIT file asli `hasil/{folder}/{md_filename}` secara langsung. DILARANG membuat file `.md` baru, salinan, atau duplikasi file apa pun.\n"
            f"2. Integrasikan tambahan, klarifikasi, atau jawaban atas permintaan berikut secara alami ke dalam struktur IMRaD yang ada.\n"
            f"3. DILARANG KERAS menyebut kata 'Pembina', 'Masukan', 'arahan pembina', 'permintaan pengguna', 'revisi', atau proses internal apa pun di dalam karya tulis final.\n"
            f"4. Tetap patuhi penuh `metodologi/hasil/format-final.md` (IMRaD, APA 7th Edition, kutipan teks Arab asli verbatim + terjemahan untuk setiap rujukan kitab, tanpa em-dash, Unicode `ʿ`/`ʾ`).\n"
            f"5. Perbarui `hasil/readmi.md` bila kesimpulan tarjih berubah.\n\n"
            f"Catatan/Permintaan yang harus diakomodasi:\n{instruction}\n\n"
            f"Rumusan Ilmiah Ketua Tim Metodologi:\n{pm_res['detail']}"
        ),
        allow_write=True,
    )
    emit({"type": "result", "step": notulis_res})

    pdf_name = md_filename[:-3] + ".pdf"
    pdf_path = os.path.join(folder_path, pdf_name)
    if os.path.exists(md_path):
        pdf_journal.markdown_to_journal_pdf(md_path, pdf_path)

    emit({"type": "done", "topic": topic, "ar_query": "", "folder": folder})


# ---------------------------------------------------------------------------
# Dukungan Saweria (webhook)
# ---------------------------------------------------------------------------
_DUKUNGAN_LOCK = threading.Lock()


def _dukungan_conn():
    conn = sqlite3.connect(DUKUNGAN_DB)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS dukungan ("
        "id TEXT PRIMARY KEY, created_at TEXT NOT NULL, received_at TEXT NOT NULL, "
        "amount INTEGER NOT NULL, donator_name TEXT NOT NULL, message TEXT NOT NULL)"
    )
    return conn


def verify_saweria_signature(payload, signature):
    """Validasi Saweria-Callback-Signature (HMAC-SHA256 dengan stream key)."""
    key = os.environ.get("SAWERIA_STREAM_KEY", "").strip()
    if not key or not signature:
        return False
    try:
        msg = "".join([
            str(payload.get("version", "")),
            str(payload.get("id", "")),
            str(payload.get("amount_raw", "")),
            str(payload.get("donator_name", "")),
            str(payload.get("donator_email", "")),
        ]).encode("utf-8")
    except Exception:
        return False
    expected = hmac.new(key.encode("utf-8"), msg, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature.strip().lower())


def simpan_dukungan(payload):
    """Simpan donasi (email tidak disimpan). Return True bila baru, False bila duplikat."""
    did = str(payload.get("id", "")).strip()[:100]
    if not did:
        raise ValueError("id kosong")
    amount = int(payload.get("amount_raw", 0))
    if amount < 0:
        raise ValueError("nominal tidak valid")
    name = str(payload.get("donator_name", "")).strip()[:60] or "Anonim"
    message = str(payload.get("message", "")).strip()[:300]
    created = str(payload.get("created_at", "")).strip()[:40] or datetime.utcnow().isoformat() + "Z"
    received = datetime.utcnow().isoformat() + "Z"
    with _DUKUNGAN_LOCK:
        conn = _dukungan_conn()
        try:
            cur = conn.execute(
                "INSERT OR IGNORE INTO dukungan (id, created_at, received_at, amount, donator_name, message) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (did, created, received, amount, name, message),
            )
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()


def daftar_dukungan(limit=50):
    with _DUKUNGAN_LOCK:
        conn = _dukungan_conn()
        try:
            rows = conn.execute(
                "SELECT created_at, amount, donator_name, message FROM dukungan "
                "ORDER BY received_at DESC LIMIT ?", (limit,)
            ).fetchall()
            total_count, total_amount = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(amount), 0) FROM dukungan"
            ).fetchone()
        finally:
            conn.close()
    return {
        "total_count": total_count,
        "total_amount": total_amount,
        "items": [
            {"created_at": r[0], "amount": r[1], "name": r[2], "message": r[3]} for r in rows
        ],
    }


class AuditoriumHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=BASE_DIR, **kwargs)

    def _send_json(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/queue":
            self._send_json(QUEUE_MANAGER.get_snapshot())
            return

        if parsed.path == "/api/dukungan":
            qs = urllib.parse.parse_qs(parsed.query)
            try:
                limit = max(1, min(200, int(qs.get("limit", ["50"])[0])))
            except Exception:
                limit = 50
            self._send_json(daftar_dukungan(limit))
            return

        if parsed.path == "/api/kitab-list":
            self._send_json(list_all_kitabs())
            return

        if parsed.path == "/api/masukan":
            items = _read_json_file(MASUKAN_FILE, [])
            self._send_json({"items": items if isinstance(items, list) else []})
            return

        if parsed.path == "/api/logs":
            qs = urllib.parse.parse_qs(parsed.query)
            try:
                limit = max(1, min(500, int(qs.get("lines", ["120"])[0])))
            except Exception:
                limit = 120
            lines = []
            if os.path.exists(LOG_FILE):
                with open(LOG_FILE, "r", encoding="utf-8", errors="ignore") as f:
                    lines = f.read().splitlines()[-limit:]
            self._send_json({"log_file": LOG_FILE, "lines": lines})
            return

        if parsed.path == "/api/hasil-list":
            hasil_root = os.path.join(WORKSPACE_ROOT, "hasil")
            items = []
            if os.path.isdir(hasil_root):
                for entry in sorted(os.listdir(hasil_root), reverse=True):
                    full = os.path.join(hasil_root, entry)
                    if os.path.isdir(full):
                        mds = [f for f in os.listdir(full) if f.endswith(".md") and f != "riwayat-pembina.md"]
                        if mds:
                            items.append({"folder": entry, "md": mds[0]})
            self._send_json(items)
            return

        if parsed.path == "/api/download-md":
            qs = urllib.parse.parse_qs(parsed.query)
            folder = (qs.get("folder", [""])[0] or "").strip()
            hasil_root = os.path.join(WORKSPACE_ROOT, "hasil")
            if not folder or "/" in folder or "\\" in folder or ".." in folder:
                self.send_error(404, "Folder hasil tidak valid.")
                return
            target_dir = os.path.join(hasil_root, folder)
            mds = [f for f in os.listdir(target_dir) if f.endswith(".md") and f != "riwayat-pembina.md"] if os.path.isdir(target_dir) else []
            if not mds:
                self.send_error(404, "File karya tulis .md tidak ditemukan di folder hasil.")
                return
            md_path = os.path.join(target_dir, mds[0])
            with open(md_path, "rb") as f:
                md_bytes = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/markdown; charset=utf-8")
            self.send_header("Content-Disposition", f'attachment; filename="{mds[0]}"')
            self.send_header("Content-Length", str(len(md_bytes)))
            self.end_headers()
            self.wfile.write(md_bytes)
            return

        if parsed.path == "/api/download-pdf":
            qs = urllib.parse.parse_qs(parsed.query)
            folder = (qs.get("folder", [""])[0] or "").strip()
            hasil_root = os.path.join(WORKSPACE_ROOT, "hasil")
            if not folder and os.path.isdir(hasil_root):
                dirs = [
                    d for d in sorted(os.listdir(hasil_root), reverse=True)
                    if os.path.isdir(os.path.join(hasil_root, d))
                    and any(f.endswith(".md") for f in os.listdir(os.path.join(hasil_root, d)))
                ]
                folder = dirs[0] if dirs else ""

            if not folder or "/" in folder or "\\" in folder or ".." in folder:
                self.send_error(404, "Belum ada karya tulis hasil musyawarah untuk diunduh.")
                return

            target_dir = os.path.join(hasil_root, folder)
            mds = [f for f in os.listdir(target_dir) if f.endswith(".md") and f != "riwayat-pembina.md"] if os.path.isdir(target_dir) else []
            if not mds:
                self.send_error(404, "File karya tulis .md tidak ditemukan di folder hasil.")
                return

            md_path = os.path.join(target_dir, mds[0])
            pdf_name = mds[0][:-3] + ".pdf"
            pdf_path = os.path.join(target_dir, pdf_name)
            try:
                if not os.path.exists(pdf_path) or os.path.getmtime(md_path) > os.path.getmtime(pdf_path):
                    pdf_journal.markdown_to_journal_pdf(md_path, pdf_path)
                with open(pdf_path, "rb") as f:
                    pdf_bytes = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "application/pdf")
                self.send_header("Content-Disposition", f'attachment; filename="{pdf_name}"')
                self.send_header("Content-Length", str(len(pdf_bytes)))
                self.end_headers()
                self.wfile.write(pdf_bytes)
            except Exception as exc:
                self.send_error(500, f"Gagal membuat PDF: {exc}")
            return

        if parsed.path == "/api/musyawarah-stream":
            qs = urllib.parse.parse_qs(parsed.query)
            job_id = (qs.get("job_id", [""])[0] or "").strip()
            topic = (qs.get("topic", [""])[0] or "").strip()
            ar_q = (qs.get("ar_query", [""])[0] or "").strip()

            if not job_id:
                if topic:
                    job_summary, _ = QUEUE_MANAGER.enqueue(topic, ar_q)
                    job_id = job_summary["id"]
                else:
                    job_id = QUEUE_MANAGER.get_active_job_id() or ""

            if not job_id:
                self.send_error(404, "Tidak ada topik musyawarah yang aktif.")
                return

            job_summary, past_events, sub_q, is_terminal = QUEUE_MANAGER.subscribe(job_id)
            if not job_summary:
                self.send_error(404, "ID antrian musyawarah tidak ditemukan.")
                return

            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.end_headers()

            try:
                init_ev = {"type": "job_info", "job": job_summary}
                self.wfile.write(f"data: {json.dumps(init_ev, ensure_ascii=False)}\n\n".encode("utf-8"))
                for ev in past_events:
                    self.wfile.write(f"data: {json.dumps(ev, ensure_ascii=False)}\n\n".encode("utf-8"))
                self.wfile.flush()

                if is_terminal or sub_q is None:
                    return

                while True:
                    try:
                        obj = sub_q.get(timeout=20)
                    except queue.Empty:
                        self.wfile.write(b": keepalive\n\n")
                        self.wfile.flush()
                        continue
                    data = f"data: {json.dumps(obj, ensure_ascii=False)}\n\n".encode("utf-8")
                    self.wfile.write(data)
                    self.wfile.flush()
                    if obj.get("type") in ("done", "error"):
                        break
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                QUEUE_MANAGER.unsubscribe(job_id, sub_q)
            return

        super().do_GET()

    def _read_json_body(self):
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length).decode("utf-8", "ignore")
        try:
            return json.loads(raw) if raw else {}
        except Exception:
            return {}

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/saweria-webhook":
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length <= 0 or length > 65536:
                self._send_json({"error": "Ukuran body tidak valid."}, status=413 if length > 65536 else 400)
                return
            if not os.environ.get("SAWERIA_STREAM_KEY", "").strip():
                logger.warning("Webhook Saweria ditolak: SAWERIA_STREAM_KEY belum diatur.")
                self._send_json({"error": "Webhook belum dikonfigurasi."}, status=503)
                return
            raw = self.rfile.read(length).decode("utf-8", "ignore")
            try:
                payload = json.loads(raw)
                if not isinstance(payload, dict):
                    raise ValueError("bukan objek")
            except Exception:
                self._send_json({"error": "JSON tidak valid."}, status=400)
                return
            sig = self.headers.get("Saweria-Callback-Signature", "")
            if not verify_saweria_signature(payload, sig):
                logger.warning("Webhook Saweria ditolak: tanda tangan tidak cocok.")
                self._send_json({"error": "Tanda tangan tidak valid."}, status=401)
                return
            try:
                baru = simpan_dukungan(payload)
            except Exception as exc:
                logger.warning("Webhook Saweria: payload tidak bisa disimpan (%s).", exc)
                self._send_json({"error": "Payload tidak valid."}, status=400)
                return
            logger.info("Webhook Saweria diterima: id=%s baru=%s", str(payload.get("id", ""))[:20], baru)
            self._send_json({"ok": True, "duplicate": not baru})
            return

        if parsed.path == "/api/queue":
            payload = self._read_json_body()
            topic = str(payload.get("topic", "")).strip()
            if not topic:
                self._send_json({"error": "Topik tidak boleh kosong."}, status=400)
                return
            ar_q = str(payload.get("ar_query", "")).strip()
            job_summary, already_exists, limit_err = QUEUE_MANAGER.enqueue(topic, ar_q)
            if limit_err:
                self._send_json({
                    "error": limit_err,
                    "quota": QUEUE_MANAGER.get_quota_status(),
                    "queue": QUEUE_MANAGER.get_snapshot(),
                }, status=429)
                return
            self._send_json({
                "job": job_summary,
                "already_exists": already_exists,
                "quota": QUEUE_MANAGER.get_quota_status(),
                "queue": QUEUE_MANAGER.get_snapshot(),
            })
            return

        if parsed.path == "/api/queue/cancel":
            payload = self._read_json_body()
            job_id = str(payload.get("id", "")).strip()
            cancelled = QUEUE_MANAGER.cancel(job_id)
            self._send_json({
                "cancelled": cancelled,
                "queue": QUEUE_MANAGER.get_snapshot(),
            })
            return

        if parsed.path == "/api/pembina-update":
            payload = self._read_json_body()
            folder = str(payload.get("folder", "")).strip()
            topic = str(payload.get("topic", "")).strip()
            instruction = str(payload.get("instruction", "")).strip()
            if not folder or "/" in folder or "\\" in folder or ".." in folder:
                self._send_json({"error": "Folder pembahasan tidak valid."}, status=400)
                return
            if not instruction:
                self._send_json({"error": "Arahan atau pertanyaan Pembina tidak boleh kosong."}, status=400)
                return
            target_dir = os.path.join(WORKSPACE_ROOT, "hasil", folder)
            if not os.path.isdir(target_dir):
                self._send_json({"error": "Folder pembahasan tidak ditemukan."}, status=404)
                return
            job_summary = QUEUE_MANAGER.enqueue_pembina_update(folder, topic, instruction)
            self._send_json({
                "job": job_summary,
                "queue": QUEUE_MANAGER.get_snapshot(),
            })
            return

        if parsed.path == "/api/kitab-upload":
            payload = self._read_json_body()
            category = str(payload.get("category", "")).strip()
            title = str(payload.get("title", "")).strip()
            author = str(payload.get("author", "")).strip()
            publisher = str(payload.get("publisher", "")).strip()
            filename = str(payload.get("filename", "kitab.md")).strip()
            b64 = str(payload.get("content_base64", "")).strip()
            if not b64:
                self._send_json({"error": "File kitab wajib dipilih."}, status=400)
                return
            try:
                raw_bytes = base64.b64decode(b64)
                res = format_and_index_kitab(category, title, author, publisher, filename, raw_bytes)
                self._send_json({"ok": True, "kitab": res, "data": list_all_kitabs()})
            except Exception as exc:
                logger.exception("Gagal mengunggah kitab: %s", exc)
                self._send_json({"error": str(exc)}, status=400)
            return

        if parsed.path == "/api/kitab-request":
            payload = self._read_json_body()
            category = str(payload.get("category", "")).strip()
            title = str(payload.get("title", "")).strip()
            author = str(payload.get("author", "")).strip()
            note = str(payload.get("note", "")).strip()
            if category not in KITAB_CAT_MAP or not title:
                self._send_json({"error": "Kategori dan judul kitab wajib diisi."}, status=400)
                return
            reqs = _read_json_file(KITAB_REQUESTS_FILE, [])
            req_item = {
                "id": f"req-{int(time.time() * 1000)}",
                "category": category,
                "category_label": KITAB_CAT_MAP[category],
                "title": title,
                "author": author or "-",
                "note": note,
                "created_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
            }
            reqs.insert(0, req_item)
            with open(KITAB_REQUESTS_FILE, "w", encoding="utf-8") as f:
                json.dump(reqs, f, ensure_ascii=False, indent=2)
            self._send_json({"ok": True, "request": req_item, "data": list_all_kitabs()})
            return

        if parsed.path == "/api/masukan":
            payload = self._read_json_body()
            name = str(payload.get("name", "")).strip()[:100]
            category = str(payload.get("category", "")).strip()[:80] or "Lainnya"
            subject = str(payload.get("subject", "")).strip()[:200]
            message = str(payload.get("message", "")).strip()[:4000]
            if not subject or not message:
                self._send_json({"error": "Subjek dan isi masukan wajib diisi."}, status=400)
                return
            items = _read_json_file(MASUKAN_FILE, [])
            if not isinstance(items, list):
                items = []
            item = {
                "id": f"fb-{int(time.time() * 1000)}",
                "name": name or "Anonim",
                "category": category,
                "subject": subject,
                "message": message,
                "created_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
            }
            items.insert(0, item)
            with open(MASUKAN_FILE, "w", encoding="utf-8") as f:
                json.dump(items, f, ensure_ascii=False, indent=2)
            self._send_json({"ok": True, "item": item, "items": items})
            return

        self.send_error(404, "Not Found")

    def do_DELETE(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/kitab-request":
            qs = urllib.parse.parse_qs(parsed.query)
            req_id = (qs.get("id", [""])[0] or "").strip()
            reqs = _read_json_file(KITAB_REQUESTS_FILE, [])
            new_reqs = [r for r in reqs if r.get("id") != req_id]
            with open(KITAB_REQUESTS_FILE, "w", encoding="utf-8") as f:
                json.dump(new_reqs, f, ensure_ascii=False, indent=2)
            self._send_json({"ok": True, "data": list_all_kitabs()})
            return

        if parsed.path == "/api/queue":
            qs = urllib.parse.parse_qs(parsed.query)
            job_id = (qs.get("id", [""])[0] or "").strip()
            cancelled = QUEUE_MANAGER.cancel(job_id)
            self._send_json({
                "cancelled": cancelled,
                "queue": QUEUE_MANAGER.get_snapshot(),
            })
            return
        if parsed.path == "/api/kitab-upload":
            payload = self._read_json_body()
            category = str(payload.get("category", "")).strip()
            title = str(payload.get("title", "")).strip()
            author = str(payload.get("author", "")).strip()
            publisher = str(payload.get("publisher", "")).strip()
            filename = str(payload.get("filename", "kitab.md")).strip()
            b64 = str(payload.get("content_base64", "")).strip()
            if not b64:
                self._send_json({"error": "File kitab wajib dipilih."}, status=400)
                return
            try:
                raw_bytes = base64.b64decode(b64)
                res = format_and_index_kitab(category, title, author, publisher, filename, raw_bytes)
                self._send_json({"ok": True, "kitab": res, "data": list_all_kitabs()})
            except Exception as exc:
                logger.exception("Gagal mengunggah kitab: %s", exc)
                self._send_json({"error": str(exc)}, status=400)
            return

        if parsed.path == "/api/kitab-request":
            payload = self._read_json_body()
            category = str(payload.get("category", "")).strip()
            title = str(payload.get("title", "")).strip()
            author = str(payload.get("author", "")).strip()
            note = str(payload.get("note", "")).strip()
            if category not in KITAB_CAT_MAP or not title:
                self._send_json({"error": "Kategori dan judul kitab wajib diisi."}, status=400)
                return
            reqs = _read_json_file(KITAB_REQUESTS_FILE, [])
            req_item = {
                "id": f"req-{int(time.time() * 1000)}",
                "category": category,
                "category_label": KITAB_CAT_MAP[category],
                "title": title,
                "author": author or "-",
                "note": note,
                "created_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
            }
            reqs.insert(0, req_item)
            with open(KITAB_REQUESTS_FILE, "w", encoding="utf-8") as f:
                json.dump(reqs, f, ensure_ascii=False, indent=2)
            self._send_json({"ok": True, "request": req_item, "data": list_all_kitabs()})
            return

        self.send_error(404, "Not Found")

    def log_message(self, format, *args):
        pass


def main():
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "8765"))
    server = ThreadingHTTPServer((host, port), AuditoriumHandler)
    logger.info("Auditorium server berjalan di http://%s:%s (log: %s)", host, port, LOG_FILE)
    print(f"Auditorium 3D berjalan di http://{host}:{port} | Log: {LOG_FILE}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
