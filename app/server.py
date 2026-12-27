#!/usr/bin/env python3
"""
CBETA 藏经阅览室 + 整经 Markdown 译文管理后台（纯 Python 标准库，零第三方依赖）
- 原文库（只读）: /srv/cbeta-library/source/latest/
- 译文库（可写）: /srv/cbeta-library/translations/{lang}/{edition}/merged/{canon}/{work_id}_{经名}.md
- 兼容读取:       .txt（整经或旧分卷 split/）
- 后台状态/凭据:  /srv/cbeta-library/app-data/
"""
import datetime
import gzip
import hashlib
import hmac
import io
import json
import mimetypes
import os
import re
import secrets
import shutil
import threading
import time
import zipfile
from collections import OrderedDict
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlparse

import md_parser

LIBRARY_ROOT = os.environ.get("CBETA_LIBRARY_ROOT", "/srv/cbeta-library")
SOURCE_ROOT = os.path.realpath(os.path.join(LIBRARY_ROOT, "source", "latest"))
TRANSLATIONS_ROOT = os.path.realpath(os.path.join(LIBRARY_ROOT, "translations"))
APP_DATA_ROOT = os.path.realpath(os.environ.get("CBETA_APP_DATA", os.path.join(LIBRARY_ROOT, "app-data")))
AUTH_FILE = os.path.join(APP_DATA_ROOT, "auth.json")
READER_KEY_FILE = os.path.join(APP_DATA_ROOT, "reader_secret.key")
AUDIT_FILE = os.path.join(APP_DATA_ROOT, "audit.jsonl")
BACKUP_ROOT = os.path.join(APP_DATA_ROOT, "backups")
STATIC_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "static"))
BIND_HOST = os.environ.get("CBETA_HOST", "0.0.0.0")
BIND_PORT = int(os.environ.get("CBETA_PORT", "8866"))

CANON_NAMES = {
    "T": "大正新脩大藏經",
    "X": "卍新纂大日本續藏經",
    "J": "嘉興大藏經（新文豐版）",
    "B": "大藏經補編",
    "ZW": "藏外佛教文獻",
    "I": "北朝佛教石刻拓片百品",
    "G": "佛教大藏經",
    "D": "國家圖書館善本佛典",
    "GA": "中國佛寺史志彙刊",
    "YP": "演培法師全集",
    "Y": "印順法師佛學著作集",
    "N": "漢譯南傳大藏經",
    "F": "房山石經",
    "L": "乾隆大藏經",
    "TX": "太虛大師全書",
    "P": "永樂北藏",
    "C": "中華大藏經",
    "A": "趙城金藏",
    "K": "高麗大藏經",
    "LC": "呂澂佛學著作集",
    "CC": "當代佛教文獻",
    "GB": "中國佛寺志叢刊",
    "S": "宋藏遺珍",
    "U": "洪武南藏",
    "M": "卍正藏經",
    "ZS": "正史佛教資料類編",
}

CANON_ORDER = [
    "T", "X", "J", "N", "B", "D", "F", "G", "K", "L", "P", "A", "C", "M", "S", "U",
    "ZW", "GA", "GB", "I", "ZS", "Y", "TX", "YP", "LC", "CC",
]

SAFE_LANG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")
SAFE_EDITION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,47}$")
SAFE_CANON = re.compile(r"^[A-Z]{1,4}$")
SAFE_WORK = re.compile(r"^[A-Za-z0-9]{2,20}$")
SAFE_JUAN = re.compile(r"^(merged|\d{3,4})$")
INVALID_TITLE_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

MAX_INLINE_MERGED_BYTES = 2 * 1024 * 1024       # 2 MiB inline reading limit (source)
MAX_SINGLE_UPLOAD_BYTES = 30 * 1024 * 1024      # 30 MiB single whole-sutra .md/.txt
MAX_ZIP_UPLOAD_BYTES = 60 * 1024 * 1024         # 60 MiB batch zip upload
MAX_ZIP_ENTRIES = 2000
MAX_ZIP_TOTAL_UNCOMPRESSED = 128 * 1024 * 1024  # 128 MiB anti zip-bomb limit
PARSED_CACHE_MAX = 8

SESSION_COOKIE = "cbeta_admin_sid"
READER_COOKIE = "cbeta_r"
READER_TOKEN_TTL = 2 * 3600
SESSION_TTL = 24 * 3600
LOGIN_WINDOW_SEC = 600
LOGIN_MAX_FAILS = 8
PBKDF2_ITERATIONS = 200_000

BLOCKED_UA_RE = re.compile(
    r"(curl|wget|python-requests|python-urllib|urllib|aiohttp|httpx|scrapy|go-http-client|"
    r"java/|libwww|perl|php/|node-fetch|axios|undici|postmanruntime|insomnia|"
    r"headlesschrome|phantomjs|playwright|selenium|puppeteer|"
    r"bot\b|crawler|spider|slurp|mediapartners|gptbot|chatgpt|claudebot|anthropic|"
    r"ccbot|bytespider|amazonbot|petalbot|semrush|ahrefs|mj12bot|dotbot|baiduspider|bingbot|googlebot|yandex)",
    re.IGNORECASE,
)

_catalog_lock = threading.Lock()
_catalog_cache = None
_tr_lock = threading.Lock()
_tr_cache = (0.0, [])
_parsed_lock = threading.Lock()
_parsed_cache = OrderedDict()  # (path, mtime_ns, size) -> parsed dict
_auth_lock = threading.Lock()
_sessions = {}
_login_fails = {}
_rate_lock = threading.Lock()
_rate_buckets = {}  # (name, ip) -> [timestamps]
_reader_secret = None
_audit_lock = threading.Lock()


def is_within(child_real: str, base_real: str) -> bool:
    try:
        return os.path.commonpath([child_real, base_real]) == base_real
    except ValueError:
        return False


def sanitize_title(title: str, max_len: int = 60) -> str:
    s = INVALID_TITLE_CHARS.sub("_", (title or "").strip())
    s = re.sub(r"\s+", " ", s).strip(" .")
    if len(s) > max_len:
        s = s[:max_len].rstrip(" .")
    return s


def parse_simple_yaml(text: str) -> dict:
    data = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line == "---" or line.startswith("#"):
            continue
        if ":" in line:
            k, v = line.split(":", 1)
            k = k.strip()
            v = v.strip()
            if (v.startswith('"') and v.endswith('"')) or (v.startswith("'") and v.endswith("'")):
                v = v[1:-1]
            data[k] = v
    return data


def split_cbeta_header(text: str):
    lines = text.splitlines()
    if lines and lines[0].startswith("#---"):
        for i in range(1, min(len(lines), 20)):
            if lines[i].startswith("#---"):
                header = [h.lstrip("#").strip() for h in lines[1:i]]
                j = i + 1
                while j < len(lines) and lines[j].strip() == "":
                    j += 1
                return header, "\n".join(lines[j:])
    return [], text


def hash_password(password: str, salt_hex: str = None, iterations: int = PBKDF2_ITERATIONS):
    if salt_hex is None:
        salt = secrets.token_bytes(16)
        salt_hex = salt.hex()
    else:
        salt = bytes.fromhex(salt_hex)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return salt_hex, dk.hex(), iterations


def verify_password(password: str, auth_doc: dict) -> bool:
    _, computed, _ = hash_password(password, auth_doc["salt"], int(auth_doc.get("iterations", PBKDF2_ITERATIONS)))
    return hmac.compare_digest(computed, auth_doc["hash"])


def load_auth():
    with open(AUTH_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def get_reader_secret() -> bytes:
    global _reader_secret
    if _reader_secret is not None:
        return _reader_secret
    os.makedirs(APP_DATA_ROOT, mode=0o700, exist_ok=True)
    if os.path.isfile(READER_KEY_FILE):
        with open(READER_KEY_FILE, "rb") as f:
            data = f.read().strip()
        if len(data) >= 32:
            _reader_secret = data
            return _reader_secret
    key = secrets.token_hex(32).encode("ascii")
    tmp = READER_KEY_FILE + ".tmp"
    with open(tmp, "wb") as f:
        f.write(key)
    os.chmod(tmp, 0o600)
    os.replace(tmp, READER_KEY_FILE)
    _reader_secret = key
    return _reader_secret


def _ua_hash(ua: str) -> str:
    return hashlib.sha256((ua or "").encode("utf-8", "ignore")).hexdigest()[:16]


def make_reader_token(ip: str, ua: str, nonce: str = None) -> tuple[str, str]:
    nonce = nonce or secrets.token_hex(8)
    ts = str(int(time.time()))
    msg = f"{ts}.{nonce}.{ip}.{_ua_hash(ua)}".encode("utf-8")
    sig = hmac.new(get_reader_secret(), msg, hashlib.sha256).hexdigest()[:32]
    return f"{ts}.{nonce}.{sig}", nonce


def verify_reader_token(tok: str, cookie_nonce: str, ip: str, ua: str) -> bool:
    if not tok or not cookie_nonce:
        return False
    parts = tok.split(".")
    if len(parts) != 3:
        return False
    ts_s, nonce, sig = parts
    if not hmac.compare_digest(nonce, cookie_nonce):
        return False
    try:
        ts = int(ts_s)
    except ValueError:
        return False
    now = int(time.time())
    if ts > now + 60 or now - ts > READER_TOKEN_TTL:
        return False
    msg = f"{ts_s}.{nonce}.{ip}.{_ua_hash(ua)}".encode("utf-8")
    expected = hmac.new(get_reader_secret(), msg, hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(sig, expected)


def rate_allow(bucket: str, ip: str, limit: int, window_sec: int) -> bool:
    now = time.time()
    key = (bucket, ip)
    with _rate_lock:
        if len(_rate_buckets) > 4096:
            cutoff = now - 3600
            stale = [k for k, v in _rate_buckets.items() if not v or v[-1] < cutoff]
            for k in stale:
                _rate_buckets.pop(k, None)
        arr = [t for t in _rate_buckets.get(key, []) if now - t < window_sec]
        if len(arr) >= limit:
            _rate_buckets[key] = arr
            return False
        arr.append(now)
        _rate_buckets[key] = arr
        return True


def save_auth(doc: dict):
    os.makedirs(APP_DATA_ROOT, mode=0o700, exist_ok=True)
    tmp = AUTH_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, AUTH_FILE)


def write_audit(user: str, ip: str, action: str, target: str, extra: dict = None):
    rec = {
        "ts": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "user": user,
        "ip": ip,
        "action": action,
        "target": target,
    }
    if extra:
        rec.update(extra)
    with _audit_lock:
        try:
            os.makedirs(APP_DATA_ROOT, mode=0o700, exist_ok=True)
            with open(AUDIT_FILE, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except Exception:
            pass


def invalidate_tr_cache():
    global _tr_cache
    with _tr_lock:
        _tr_cache = (0.0, [])
    with _parsed_lock:
        _parsed_cache.clear()


def get_catalog():
    global _catalog_cache
    with _catalog_lock:
        if _catalog_cache is not None:
            return _catalog_cache
        idx_path = os.path.join(SOURCE_ROOT, "metadata", "INDEX.json")
        with open(idx_path, "r", encoding="utf-8") as f:
            raw_rows = json.load(f)

        version = os.path.basename(SOURCE_ROOT)
        canon_counts = {}
        canon_juans = {}
        works_map = {}
        items = []

        for r in raw_rows:
            c = r["canon"]
            wid = r["work_id"]
            canon_counts[c] = canon_counts.get(c, 0) + 1
            canon_juans[c] = canon_juans.get(c, 0) + int(r["juan_files"])
            works_map[(c, wid)] = r
            items.append([
                c,
                wid,
                r["title"],
                int(r["juan_files"]),
                int(r["merged_txt_bytes"]),
                r.get("source", ""),
                r.get("publish_date", ""),
            ])

        order_idx = {c: i for i, c in enumerate(CANON_ORDER)}
        canons = [
            {
                "id": c,
                "name": CANON_NAMES.get(c, c),
                "works": canon_counts[c],
                "juans": canon_juans[c],
            }
            for c in sorted(canon_counts.keys(), key=lambda x: (order_idx.get(x, 999), x))
        ]

        payload = {
            "version": version,
            "total_works": len(raw_rows),
            "total_juans": sum(canon_juans.values()),
            "canons": canons,
            "works": items,
        }
        plain = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        gz = gzip.compress(plain, compresslevel=6)
        _catalog_cache = (plain, gz, works_map, version)
        return _catalog_cache


def get_parsed_translation(path: str, fallback_title: str = "") -> dict:
    st = os.stat(path)
    key = (path, st.st_mtime_ns, st.st_size)
    with _parsed_lock:
        if key in _parsed_cache:
            _parsed_cache.move_to_end(key)
            return _parsed_cache[key]
    with open(path, "rb") as f:
        raw = f.read()
    text, enc = md_parser.decode_sutra_bytes(raw)
    parsed = md_parser.parse_sutra_markdown(text, fallback_title=fallback_title)
    parsed["encoding"] = enc
    parsed["bytes"] = st.st_size
    parsed["mtime"] = int(st.st_mtime)
    parsed["filename"] = os.path.basename(path)
    parsed["ext"] = os.path.splitext(path)[1].lower()
    with _parsed_lock:
        _parsed_cache[key] = parsed
        _parsed_cache.move_to_end(key)
        while len(_parsed_cache) > PARSED_CACHE_MAX:
            _parsed_cache.popitem(last=False)
    return parsed


def list_translation_editions():
    global _tr_cache
    now = time.time()
    with _tr_lock:
        if now - _tr_cache[0] < 5.0:
            return _tr_cache[1]
        editions = []
        if os.path.isdir(TRANSLATIONS_ROOT):
            for lang in sorted(os.listdir(TRANSLATIONS_ROOT)):
                if not SAFE_LANG.match(lang) or lang.startswith("."):
                    continue
                lang_dir = os.path.join(TRANSLATIONS_ROOT, lang)
                if not os.path.isdir(lang_dir):
                    continue
                for ed in sorted(os.listdir(lang_dir)):
                    if not SAFE_EDITION.match(ed) or ed.startswith("."):
                        continue
                    ed_dir = os.path.join(lang_dir, ed)
                    if not os.path.isdir(ed_dir):
                        continue
                    has_split = os.path.isdir(os.path.join(ed_dir, "split"))
                    has_merged = os.path.isdir(os.path.join(ed_dir, "merged"))
                    if not (has_split or has_merged):
                        continue
                    editions.append({
                        "lang": lang,
                        "edition": ed,
                        "label": f"{lang} / {ed}",
                        "has_split": has_split,
                        "has_merged": has_merged,
                    })
        _tr_cache = (now, editions)
        return editions


def find_translation_merged_all(ed_dir: str, canon: str, work_id: str) -> list[str]:
    """Return matching whole-sutra translation files, preferring .md over .txt."""
    mdir = os.path.realpath(os.path.join(ed_dir, "merged", canon))
    if not is_within(mdir, TRANSLATIONS_ROOT) or not os.path.isdir(mdir):
        return []
    hits = []
    for ext in (".md", ".txt"):
        exact = os.path.join(mdir, f"{work_id}{ext}")
        if os.path.isfile(exact):
            hits.append(os.path.realpath(exact))
        prefix = f"{work_id}_"
        for fn in sorted(os.listdir(mdir)):
            if fn.startswith(prefix) and fn.lower().endswith(ext):
                p = os.path.realpath(os.path.join(mdir, fn))
                if is_within(p, TRANSLATIONS_ROOT) and os.path.isfile(p) and p not in hits:
                    hits.append(p)
    return hits


def find_translation_merged(ed_dir: str, canon: str, work_id: str):
    hits = find_translation_merged_all(ed_dir, canon, work_id)
    return hits[0] if hits else None


def find_work_translations(canon: str, work_id: str):
    _, _, works_map, _ = get_catalog()
    row = works_map.get((canon, work_id))
    title = row["title"] if row else work_id
    found = []
    for ed in list_translation_editions():
        ed_dir = os.path.join(TRANSLATIONS_ROOT, ed["lang"], ed["edition"])
        juans = []
        sdir = os.path.realpath(os.path.join(ed_dir, "split", canon, work_id))
        if is_within(sdir, TRANSLATIONS_ROOT) and os.path.isdir(sdir):
            pat = re.compile(rf"^{re.escape(work_id)}_(\d{{3,4}})\.(md|txt)$", re.IGNORECASE)
            for fn in sorted(os.listdir(sdir)):
                m = pat.match(fn)
                if m and m.group(1) not in juans:
                    juans.append(m.group(1))
        merged_path = find_translation_merged(ed_dir, canon, work_id)
        if juans or merged_path:
            entry = {
                "lang": ed["lang"],
                "edition": ed["edition"],
                "label": ed["label"],
                "juans": juans,
                "has_merged": merged_path is not None,
            }
            if merged_path:
                parsed = get_parsed_translation(merged_path, fallback_title=title)
                entry.update({
                    "ext": parsed["ext"],
                    "filename": parsed["filename"],
                    "bytes": parsed["bytes"],
                    "chapter_count": parsed["total_chapters"],
                    "gatha_blocks": parsed["gatha_blocks"],
                    "total_chars": parsed["total_chars"],
                })
            found.append(entry)
    return found


def list_all_translation_files(include_toc_summary: bool = True):
    _, _, works_map, _ = get_catalog()
    editions = []
    total_files = 0
    total_bytes = 0

    if not os.path.isdir(TRANSLATIONS_ROOT):
        return {"editions": [], "total_files": 0, "total_bytes": 0}

    for lang in sorted(os.listdir(TRANSLATIONS_ROOT)):
        if not SAFE_LANG.match(lang) or lang.startswith("."):
            continue
        lang_dir = os.path.join(TRANSLATIONS_ROOT, lang)
        if not os.path.isdir(lang_dir):
            continue
        for ed in sorted(os.listdir(lang_dir)):
            if not SAFE_EDITION.match(ed) or ed.startswith("."):
                continue
            ed_dir = os.path.join(lang_dir, ed)
            if not os.path.isdir(ed_dir):
                continue
            items = []
            ed_bytes = 0
            # whole-sutra merged files (.md / .txt)
            merged_base = os.path.join(ed_dir, "merged")
            if os.path.isdir(merged_base):
                for canon in sorted(os.listdir(merged_base)):
                    cdir = os.path.join(merged_base, canon)
                    if not os.path.isdir(cdir) or not SAFE_CANON.match(canon):
                        continue
                    for fn in sorted(os.listdir(cdir)):
                        low = fn.lower()
                        if not (low.endswith(".md") or low.endswith(".txt")):
                            continue
                        fp = os.path.join(cdir, fn)
                        if not os.path.isfile(fp):
                            continue
                        wid = os.path.splitext(fn)[0].split("_", 1)[0]
                        if not SAFE_WORK.match(wid):
                            continue
                        st = os.stat(fp)
                        row = works_map.get((canon, wid))
                        title = row["title"] if row else ""
                        it = {
                            "canon": canon,
                            "work_id": wid,
                            "title": title,
                            "juan": "merged",
                            "kind": "merged",
                            "ext": os.path.splitext(fn)[1].lower(),
                            "filename": fn,
                            "bytes": st.st_size,
                            "mtime": int(st.st_mtime),
                        }
                        if include_toc_summary:
                            parsed = get_parsed_translation(fp, fallback_title=title)
                            it["chapter_count"] = parsed["total_chapters"]
                            it["gatha_blocks"] = parsed["gatha_blocks"]
                            it["total_chars"] = parsed["total_chars"]
                        items.append(it)
                        ed_bytes += st.st_size

            # legacy split files if any
            split_base = os.path.join(ed_dir, "split")
            if os.path.isdir(split_base):
                for canon in sorted(os.listdir(split_base)):
                    cdir = os.path.join(split_base, canon)
                    if not os.path.isdir(cdir) or not SAFE_CANON.match(canon):
                        continue
                    for wid in sorted(os.listdir(cdir)):
                        wdir = os.path.join(cdir, wid)
                        if not os.path.isdir(wdir) or not SAFE_WORK.match(wid):
                            continue
                        pat = re.compile(rf"^{re.escape(wid)}_(\d{{3,4}})\.(md|txt)$", re.IGNORECASE)
                        for fn in sorted(os.listdir(wdir)):
                            m = pat.match(fn)
                            if not m:
                                continue
                            fp = os.path.join(wdir, fn)
                            if not os.path.isfile(fp):
                                continue
                            st = os.stat(fp)
                            row = works_map.get((canon, wid))
                            items.append({
                                "canon": canon,
                                "work_id": wid,
                                "title": row["title"] if row else "",
                                "juan": m.group(1),
                                "kind": "split",
                                "ext": "." + m.group(2).lower(),
                                "filename": fn,
                                "bytes": st.st_size,
                                "mtime": int(st.st_mtime),
                                "chapter_count": 1,
                            })
                            ed_bytes += st.st_size

            if items:
                total_files += len(items)
                total_bytes += ed_bytes
                editions.append({
                    "lang": lang,
                    "edition": ed,
                    "label": f"{lang} / {ed}",
                    "file_count": len(items),
                    "total_bytes": ed_bytes,
                    "items": items,
                })

    return {"editions": editions, "total_files": total_files, "total_bytes": total_bytes}


def backup_existing_file(path: str):
    if not os.path.isfile(path):
        return
    try:
        rel = os.path.relpath(path, TRANSLATIONS_ROOT)
        ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        bak_path = os.path.realpath(os.path.join(BACKUP_ROOT, f"{rel}.{ts}.bak"))
        if is_within(bak_path, BACKUP_ROOT):
            os.makedirs(os.path.dirname(bak_path), mode=0o700, exist_ok=True)
            shutil.copy2(path, bak_path)
    except Exception:
        pass


def atomic_write_whole_md(lang: str, edition: str, canon: str, work_id: str, text_content: str, ext: str = ".md"):
    """Save a whole-sutra translation as merged/{canon}/{work_id}_{title}.md (normalized UTF-8 LF)."""
    if not SAFE_LANG.match(lang):
        raise ValueError("語言代碼格式無效（僅支援英數、-、_，長度 1-32）")
    if not SAFE_EDITION.match(edition):
        raise ValueError("譯本標識格式無效（僅支援英數、.、-、_，長度 1-48）")
    if not SAFE_CANON.match(canon) or not SAFE_WORK.match(work_id):
        raise ValueError("經號格式無效")

    _, _, works_map, _ = get_catalog()
    row = works_map.get((canon, work_id))
    if not row:
        raise ValueError(f"目錄中不存在經典：{canon}/{work_id}")

    ext = ".md" if ext.lower() != ".txt" else ".md"  # always store canonical .md
    normalized = text_content.replace("\r\n", "\n").replace("\r", "\n")
    raw = normalized.encode("utf-8")
    if len(raw) == 0:
        raise ValueError("譯文內容不能為空")
    if len(raw) > MAX_SINGLE_UPLOAD_BYTES:
        raise ValueError("單部譯文超過 30 MiB 上限")

    ed_dir = os.path.realpath(os.path.join(TRANSLATIONS_ROOT, lang, edition))
    target_dir = os.path.realpath(os.path.join(ed_dir, "merged", canon))
    if not is_within(ed_dir, TRANSLATIONS_ROOT) or not is_within(target_dir, TRANSLATIONS_ROOT):
        raise ValueError("非法目標路徑")

    safe_t = sanitize_title(row.get("title", ""))
    fname = f"{work_id}_{safe_t}{ext}" if safe_t else f"{work_id}{ext}"
    target = os.path.realpath(os.path.join(target_dir, fname))
    if not is_within(target, TRANSLATIONS_ROOT):
        raise ValueError("非法目標路徑")

    os.makedirs(target_dir, mode=0o755, exist_ok=True)
    # Backup any existing whole-sutra file (.md or .txt) for this work_id, and replace old .txt cleanly
    old_files = find_translation_merged_all(ed_dir, canon, work_id)
    existed = len(old_files) > 0
    for old_p in old_files:
        backup_existing_file(old_p)

    tmp = target + f".tmp.{secrets.token_hex(6)}"
    with open(tmp, "wb") as f:
        f.write(raw)
    os.chmod(tmp, 0o644)
    os.replace(tmp, target)

    # Remove older differently-named/ext merged file for the exact same work_id (already backed up!)
    for old_p in old_files:
        if old_p != target and os.path.isfile(old_p):
            os.unlink(old_p)

    invalidate_tr_cache()
    parsed = get_parsed_translation(target, fallback_title=row.get("title", ""))
    rel = os.path.relpath(target, TRANSLATIONS_ROOT).replace("\\", "/")
    sha = hashlib.sha256(raw).hexdigest()
    return {
        "rel_path": rel,
        "filename": fname,
        "bytes": len(raw),
        "sha256": sha,
        "overwritten": existed,
        "toc": [
            {"index": ch["index"], "level": ch["level"], "title": ch["title"], "chars": ch["chars"]}
            for ch in parsed["chapters"]
        ],
        "chapter_count": parsed["total_chapters"],
        "has_headings": parsed["has_headings"],
        "gatha_blocks": parsed["gatha_blocks"],
        "noise_filtered": parsed["noise_filtered"],
        "total_chars": parsed["total_chars"],
    }


class ReaderHandler(BaseHTTPRequestHandler):
    server_version = "CBETAReader/2.0"

    def log_message(self, fmt, *args):
        pass

    def _client_ip(self):
        return self.client_address[0] if self.client_address else "unknown"

    def _send_bytes(self, body: bytes, ctype: str, status=200, cache="no-cache", extra_headers=None, gz_body=None):
        accept_enc = self.headers.get("Accept-Encoding", "")
        use_gz = "gzip" in accept_enc and (gz_body is not None or len(body) >= 1024)
        out = body
        if use_gz:
            out = gz_body if gz_body is not None else gzip.compress(body, compresslevel=5)

        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(out)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        if use_gz:
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(out)

    def _send_json(self, obj, status=200, cache="no-store", extra_headers=None):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send_bytes(data, "application/json; charset=utf-8", status=status, cache=cache, extra_headers=extra_headers)

    def _send_error_json(self, status: int, msg: str):
        self._send_json({"error": msg}, status=status, cache="no-store")

    def _read_body(self, max_bytes: int) -> bytes:
        cl_str = self.headers.get("Content-Length", "0")
        try:
            cl = int(cl_str)
        except ValueError:
            raise ValueError("無效的 Content-Length")
        if cl < 0 or cl > max_bytes:
            raise OverflowError(f"請求體超過上限（最大 {max_bytes // (1024*1024)} MiB）")
        if cl == 0:
            return b""
        buf = self.rfile.read(cl)
        if len(buf) != cl:
            raise ValueError("請求體不完整")
        return buf

    def _read_json(self, max_bytes: int = MAX_SINGLE_UPLOAD_BYTES + 131072):
        raw = self._read_body(max_bytes)
        return json.loads(raw.decode("utf-8"))

    def _get_session(self):
        cookie_hdr = self.headers.get("Cookie", "")
        if not cookie_hdr:
            return None, None
        c = SimpleCookie()
        try:
            c.load(cookie_hdr)
        except Exception:
            return None, None
        morsel = c.get(SESSION_COOKIE)
        if not morsel:
            return None, None
        sid = morsel.value
        now = time.time()
        with _auth_lock:
            sess = _sessions.get(sid)
            if not sess or sess["expires"] < now:
                _sessions.pop(sid, None)
                return None, None
            return sid, sess

    def _require_admin(self, check_csrf: bool = True):
        sid, sess = self._get_session()
        if not sess:
            self._send_error_json(401, "請先登入後台")
            return None, None
        if check_csrf:
            tok = self.headers.get("X-CSRF-Token", "")
            if not tok or not hmac.compare_digest(tok, sess["csrf"]):
                self._send_error_json(403, "CSRF 校驗失敗，請重新整理頁面後再試")
                return None, None
        return sid, sess

    def _check_login_rate(self, ip: str) -> bool:
        now = time.time()
        with _auth_lock:
            arr = [t for t in _login_fails.get(ip, []) if now - t < LOGIN_WINDOW_SEC]
            _login_fails[ip] = arr
            return len(arr) < LOGIN_MAX_FAILS

    def _record_login_fail(self, ip: str):
        now = time.time()
        with _auth_lock:
            arr = [t for t in _login_fails.get(ip, []) if now - t < LOGIN_WINDOW_SEC]
            arr.append(now)
            _login_fails[ip] = arr

    def _clear_login_fail(self, ip: str):
        with _auth_lock:
            _login_fails.pop(ip, None)

    def _get_cookie(self, name: str) -> str:
        cookie_hdr = self.headers.get("Cookie", "")
        if not cookie_hdr:
            return ""
        c = SimpleCookie()
        try:
            c.load(cookie_hdr)
        except Exception:
            return ""
        m = c.get(name)
        return m.value if m else ""

    def _is_blocked_ua(self) -> bool:
        ua = (self.headers.get("User-Agent") or "").strip()
        if not ua or len(ua) < 12:
            return True
        return bool(BLOCKED_UA_RE.search(ua))

    def _same_origin_ok(self) -> bool:
        sec_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if sec_site and sec_site not in ("same-origin", "none"):
            return False
        host = (self.headers.get("Host") or "").strip().lower()
        ref = (self.headers.get("Referer") or "").strip()
        if ref and host:
            rhost = (urlparse(ref).netloc or "").strip().lower()
            if rhost and rhost != host:
                return False
        orig = (self.headers.get("Origin") or "").strip()
        if orig and host:
            ohost = (urlparse(orig).netloc or "").strip().lower()
            if ohost and ohost != host:
                return False
        return True

    def _require_reader_or_admin(self, kind: str = "chapter") -> bool:
        # Logged-in admin always bypasses anti-crawler checks
        _, sess = self._get_session()
        if sess:
            return True
        ip = self._client_ip()
        if self._is_blocked_ua() or not self._same_origin_ok():
            self._send_error_json(403, "僅限站內瀏覽器閱讀")
            return False
        tok = self.headers.get("X-Reader-Token", "")
        cookie_nonce = self._get_cookie(READER_COOKIE)
        if not verify_reader_token(tok, cookie_nonce, ip, self.headers.get("User-Agent", "")):
            self._send_error_json(403, "閱讀憑證已過期，請重新整理頁面")
            return False
        if kind == "chapter":
            if not rate_allow("ch_min", ip, 20, 60) or not rate_allow("ch_hr", ip, 120, 3600):
                self._send_error_json(429, "翻頁過快，請稍候再讀")
                return False
        else:
            if not rate_allow("toc_min", ip, 30, 60):
                self._send_error_json(429, "請求過快，請稍候再試")
                return False
        return True

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        try:
            if path == "/robots.txt":
                txt = "User-agent: *\nDisallow: /api/\nDisallow: /admin\n".encode("utf-8")
                return self._send_bytes(txt, "text/plain; charset=utf-8", cache="public, max-age=86400")

            if path == "/healthz":
                _, _, works_map, version = get_catalog()
                return self._send_json({
                    "ok": True,
                    "version": version,
                    "works": len(works_map),
                    "translations_editions": len(list_translation_editions()),
                }, cache="no-cache")

            if path == "/api/reader-token":
                ip = self._client_ip()
                if self._is_blocked_ua() or not self._same_origin_ok():
                    return self._send_error_json(403, "forbidden")
                if not rate_allow("tok_min", ip, 30, 60):
                    return self._send_error_json(429, "請求過快")
                tok, nonce = make_reader_token(ip, self.headers.get("User-Agent", ""))
                cookie = f"{READER_COOKIE}={nonce}; Path=/; HttpOnly; SameSite=Strict; Max-Age={READER_TOKEN_TTL}"
                return self._send_json(
                    {"token": tok},
                    cache="private, no-store",
                    extra_headers={"Set-Cookie": cookie, "X-Robots-Tag": "noindex, nofollow, noarchive, nosnippet"},
                )

            if path == "/api/catalog":
                plain, gz, _, version = get_catalog()
                etag = f'"catalog-{version}-{len(plain)}"'
                if self.headers.get("If-None-Match") == etag:
                    self.send_response(HTTPStatus.NOT_MODIFIED)
                    self.send_header("ETag", etag)
                    self.end_headers()
                    return
                return self._send_bytes(
                    plain,
                    "application/json; charset=utf-8",
                    cache="public, max-age=3600",
                    extra_headers={"ETag": etag},
                    gz_body=gz,
                )

            if path == "/api/translations":
                # Metadata only (no text body) so home page can list published works
                data = list_all_translation_files(include_toc_summary=True)
                return self._send_json(
                    data,
                    cache="private, no-store",
                    extra_headers={"X-Robots-Tag": "noindex, nofollow, noarchive, nosnippet"},
                )

            m = re.fullmatch(r"/api/work/([A-Z]{1,4})/([A-Za-z0-9]{2,20})", path)
            if m:
                return self._handle_work(m.group(1), m.group(2))

            m = re.fullmatch(r"/api/text/([A-Z]{1,4})/([A-Za-z0-9]{2,20})/(merged|\d{3,4})", path)
            if m:
                return self._handle_text(m.group(1), m.group(2), m.group(3))

            # Protected whole-sutra Markdown TOC & chapter endpoints (anti-crawler + rate limited)
            m = re.fullmatch(
                r"/api/translation-toc/([A-Za-z0-9_-]+)/([A-Za-z0-9._-]+)/([A-Z]{1,4})/([A-Za-z0-9]{2,20})",
                path,
            )
            if m:
                if not self._require_reader_or_admin("toc"):
                    return
                return self._handle_translation_toc(*m.groups())

            m = re.fullmatch(
                r"/api/translation-chapter/([A-Za-z0-9_-]+)/([A-Za-z0-9._-]+)/([A-Z]{1,4})/([A-Za-z0-9]{2,20})/(\d{1,5})",
                path,
            )
            if m:
                if not self._require_reader_or_admin("chapter"):
                    return
                return self._handle_translation_chapter(m.group(1), m.group(2), m.group(3), m.group(4), int(m.group(5)))

            # Public /api/translation-download/ removed — admin-only below!
            m = re.fullmatch(
                r"/api/admin/translation-download/([A-Za-z0-9_-]+)/([A-Za-z0-9._-]+)/([A-Z]{1,4})/([A-Za-z0-9]{2,20})",
                path,
            )
            if m:
                _, sess = self._require_admin(check_csrf=False)
                if not sess:
                    return
                return self._handle_translation_download(*m.groups())

            # Raw whole-file translation endpoint: strictly ADMIN-ONLY!
            m = re.fullmatch(
                r"/api/translation/([A-Za-z0-9_-]+)/([A-Za-z0-9._-]+)/([A-Z]{1,4})/([A-Za-z0-9]{2,20})/(merged|\d{3,4})",
                path,
            )
            if m:
                _, sess = self._require_admin(check_csrf=False)
                if not sess:
                    return
                return self._handle_translation(*m.groups())

            m = re.fullmatch(r"/api/download/([A-Z]{1,4})/([A-Za-z0-9]{2,20})/(merged|\d{3,4})", path)
            if m:
                return self._handle_download(m.group(1), m.group(2), m.group(3))

            # Admin GET APIs
            if path == "/api/admin/me":
                _, sess = self._get_session()
                if not sess:
                    return self._send_json({"authenticated": False})
                return self._send_json({
                    "authenticated": True,
                    "user": sess["user"],
                    "csrf": sess["csrf"],
                })

            if path == "/api/admin/translations":
                _, sess = self._require_admin(check_csrf=False)
                if not sess:
                    return
                return self._send_json(list_all_translation_files(include_toc_summary=True))

            if path == "/api/admin/audit":
                _, sess = self._require_admin(check_csrf=False)
                if not sess:
                    return
                entries = []
                if os.path.isfile(AUDIT_FILE):
                    with open(AUDIT_FILE, "r", encoding="utf-8") as f:
                        lines = f.readlines()[-60:]
                    for ln in reversed(lines):
                        try:
                            entries.append(json.loads(ln))
                        except Exception:
                            pass
                return self._send_json({"entries": entries})

            if path == "/admin" or path == "/admin/":
                return self._handle_static("admin.html")

            if path.startswith("/api/"):
                return self._send_error_json(404, "not found")

            return self._handle_static(path)
        except BrokenPipeError:
            pass
        except Exception:
            self._send_error_json(500, "internal server error")

    def do_POST(self):
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        try:
            if path == "/api/admin/login":
                return self._handle_admin_login()

            if path == "/api/admin/logout":
                return self._handle_admin_logout()

            if path == "/api/admin/password":
                return self._handle_admin_password()

            if path == "/api/admin/preview-md":
                return self._handle_admin_preview_md()

            if path == "/api/admin/translation":
                return self._handle_admin_save_translation()

            if path == "/api/admin/upload-md":
                return self._handle_admin_upload_md(parsed.query)

            if path == "/api/admin/upload-zip":
                return self._handle_admin_upload_zip(parsed.query)

            return self._send_error_json(404, "not found")
        except OverflowError as e:
            return self._send_error_json(413, str(e))
        except ValueError as e:
            return self._send_error_json(400, str(e))
        except BrokenPipeError:
            pass
        except Exception:
            self._send_error_json(500, "internal server error")

    def do_DELETE(self):
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        try:
            m = re.fullmatch(
                r"/api/admin/translation/([A-Za-z0-9_-]+)/([A-Za-z0-9._-]+)/([A-Z]{1,4})/([A-Za-z0-9]{2,20})/(merged|\d{3,4})",
                path,
            )
            if m:
                return self._handle_admin_delete_translation(*m.groups())
            return self._send_error_json(404, "not found")
        except BrokenPipeError:
            pass
        except Exception:
            self._send_error_json(500, "internal server error")

    # --- Public handlers ---
    def _handle_work(self, canon: str, work_id: str):
        _, _, works_map, _ = get_catalog()
        row = works_map.get((canon, work_id))
        if not row:
            return self._send_error_json(404, "work not found")

        work_dir = os.path.realpath(os.path.join(SOURCE_ROOT, "split", canon, work_id))
        if not is_within(work_dir, SOURCE_ROOT) or not os.path.isdir(work_dir):
            return self._send_error_json(404, "work dir not found")

        pat = re.compile(rf"^{re.escape(work_id)}_(\d{{3,4}})\.txt$")
        juans = []
        for fn in sorted(os.listdir(work_dir)):
            mm = pat.match(fn)
            if mm:
                sz = os.path.getsize(os.path.join(work_dir, fn))
                juans.append({"id": mm.group(1), "bytes": sz})

        yaml_meta = {}
        yp = os.path.join(work_dir, f"{work_id}.yaml")
        if os.path.isfile(yp):
            with open(yp, "r", encoding="utf-8") as f:
                yaml_meta = parse_simple_yaml(f.read())

        merged_bytes = int(row["merged_txt_bytes"])
        return self._send_json({
            "canon": canon,
            "canon_name": CANON_NAMES.get(canon, canon),
            "work_id": work_id,
            "title": row["title"],
            "source": row.get("source", ""),
            "publish_date": row.get("publish_date", ""),
            "last_modified": row.get("last_modified", ""),
            "punctuation": row.get("punctuation", ""),
            "contributors": yaml_meta.get("contributors", ""),
            "license": yaml_meta.get("license", ""),
            "juan_count": len(juans),
            "juans": juans,
            "merged_bytes": merged_bytes,
            "allow_inline_merged": merged_bytes <= MAX_INLINE_MERGED_BYTES,
            "translations": find_work_translations(canon, work_id),
        }, cache="no-cache")

    def _handle_text(self, canon: str, work_id: str, juan: str):
        _, _, works_map, _ = get_catalog()
        row = works_map.get((canon, work_id))
        if not row:
            return self._send_error_json(404, "work not found")

        if juan == "merged":
            mpath = os.path.realpath(os.path.join(SOURCE_ROOT, row["merged_txt"]))
            if not is_within(mpath, SOURCE_ROOT) or not os.path.isfile(mpath):
                return self._send_error_json(404, "merged file not found")
            if os.path.getsize(mpath) > MAX_INLINE_MERGED_BYTES:
                return self._send_error_json(413, "整經體積超過 2 MiB，請按卷閱讀或點擊下載整經 TXT")
            target = mpath
        else:
            target = os.path.realpath(os.path.join(SOURCE_ROOT, "split", canon, work_id, f"{work_id}_{juan}.txt"))
            if not is_within(target, SOURCE_ROOT) or not os.path.isfile(target):
                return self._send_error_json(404, "juan not found")

        with open(target, "r", encoding="utf-8") as f:
            raw = f.read()
        header, body = split_cbeta_header(raw)
        return self._send_json({
            "canon": canon,
            "work_id": work_id,
            "juan": juan,
            "title": row["title"],
            "header": header,
            "body": body,
            "bytes": len(raw.encode("utf-8")),
        }, cache="public, max-age=3600")

    def _locate_whole_translation(self, lang: str, edition: str, canon: str, work_id: str):
        if lang.startswith(".") or edition.startswith("."):
            return None, None
        ed_dir = os.path.realpath(os.path.join(TRANSLATIONS_ROOT, lang, edition))
        if not is_within(ed_dir, TRANSLATIONS_ROOT) or not os.path.isdir(ed_dir):
            return None, None
        target = find_translation_merged(ed_dir, canon, work_id)
        if not target:
            return None, None
        _, _, works_map, _ = get_catalog()
        row = works_map.get((canon, work_id))
        return target, (row["title"] if row else work_id)

    def _handle_translation_toc(self, lang: str, edition: str, canon: str, work_id: str):
        target, title = self._locate_whole_translation(lang, edition, canon, work_id)
        if not target:
            return self._send_error_json(404, "未找到整經譯文")
        parsed = get_parsed_translation(target, fallback_title=title)
        return self._send_json({
            "lang": lang,
            "edition": edition,
            "canon": canon,
            "work_id": work_id,
            "title": title,
            "ext": parsed["ext"],
            "bytes": parsed["bytes"],
            "mtime": parsed["mtime"],
            "has_headings": parsed["has_headings"],
            "min_hash_level": parsed["min_hash_level"],
            "total_chapters": parsed["total_chapters"],
            "total_chars": parsed["total_chars"],
            "gatha_blocks": parsed["gatha_blocks"],
            "noise_filtered": parsed["noise_filtered"],
            "chapters": [
                {
                    "index": ch["index"],
                    "level": ch["level"],
                    "title": ch["title"],
                    "chars": ch["chars"],
                }
                for ch in parsed["chapters"]
            ],
        }, cache="private, no-store", extra_headers={"X-Robots-Tag": "noindex, nofollow, noarchive, nosnippet"})

    def _handle_translation_chapter(self, lang: str, edition: str, canon: str, work_id: str, idx: int):
        target, title = self._locate_whole_translation(lang, edition, canon, work_id)
        if not target:
            return self._send_error_json(404, "未找到整經譯文")
        parsed = get_parsed_translation(target, fallback_title=title)
        if idx < 0 or idx >= len(parsed["chapters"]):
            return self._send_error_json(404, "章節索引不存在")
        ch = parsed["chapters"][idx]
        return self._send_json({
            "lang": lang,
            "edition": edition,
            "canon": canon,
            "work_id": work_id,
            "total_chapters": parsed["total_chapters"],
            "index": ch["index"],
            "level": ch["level"],
            "title": ch["title"],
            "chars": ch["chars"],
            "blocks": ch["blocks"],
        }, cache="private, no-store", extra_headers={"X-Robots-Tag": "noindex, nofollow, noarchive, nosnippet"})

    def _handle_translation_download(self, lang: str, edition: str, canon: str, work_id: str):
        target, _ = self._locate_whole_translation(lang, edition, canon, work_id)
        if not target:
            return self._send_error_json(404, "未找到整經譯文")
        dl_name = os.path.basename(target)
        ext = os.path.splitext(dl_name)[1].lower()
        ctype = "text/markdown; charset=utf-8" if ext == ".md" else "text/plain; charset=utf-8"
        fsize = os.path.getsize(target)
        encoded = quote(dl_name)
        ascii_name = f"{work_id}{ext}"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(fsize))
        self.send_header("Content-Disposition", f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{encoded}')
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            with open(target, "rb") as f:
                while True:
                    chunk = f.read(128 * 1024)
                    if not chunk:
                        break
                    self.wfile.write(chunk)

    def _handle_translation(self, lang: str, edition: str, canon: str, work_id: str, juan: str):
        if lang.startswith(".") or edition.startswith("."):
            return self._send_error_json(400, "invalid path")
        ed_dir = os.path.realpath(os.path.join(TRANSLATIONS_ROOT, lang, edition))
        if not is_within(ed_dir, TRANSLATIONS_ROOT) or not os.path.isdir(ed_dir):
            return self._send_error_json(404, "translation edition not found")

        if juan == "merged":
            target = find_translation_merged(ed_dir, canon, work_id)
            if not target:
                return self._send_error_json(404, "本經暫無整經譯文")
        else:
            target = os.path.realpath(os.path.join(ed_dir, "split", canon, work_id, f"{work_id}_{juan}.txt"))
            if not is_within(target, TRANSLATIONS_ROOT) or not os.path.isfile(target):
                p2 = os.path.realpath(os.path.join(ed_dir, "split", canon, work_id, f"{work_id}_{juan}.md"))
                target = p2 if (is_within(p2, TRANSLATIONS_ROOT) and os.path.isfile(p2)) else find_translation_merged(ed_dir, canon, work_id)
            if not target:
                return self._send_error_json(404, "本卷暫無對應譯文")

        sz = os.path.getsize(target)
        if sz > MAX_SINGLE_UPLOAD_BYTES:
            return self._send_error_json(413, "譯文體積超過上限")
        with open(target, "rb") as f:
            raw_b = f.read()
        text, enc = md_parser.decode_sutra_bytes(raw_b)
        header, body = split_cbeta_header(text)
        return self._send_json({
            "lang": lang,
            "edition": edition,
            "canon": canon,
            "work_id": work_id,
            "juan": juan,
            "encoding": enc,
            "filename": os.path.basename(target),
            "header": header,
            "body": body,
            "bytes": sz,
        }, cache="no-cache")

    def _handle_download(self, canon: str, work_id: str, juan: str):
        _, _, works_map, _ = get_catalog()
        row = works_map.get((canon, work_id))
        if not row:
            return self._send_error_json(404, "work not found")

        if juan == "merged":
            target = os.path.realpath(os.path.join(SOURCE_ROOT, row["merged_txt"]))
            dl_name = os.path.basename(target)
        else:
            target = os.path.realpath(os.path.join(SOURCE_ROOT, "split", canon, work_id, f"{work_id}_{juan}.txt"))
            dl_name = f"{work_id}_{juan}.txt"

        if not is_within(target, SOURCE_ROOT) or not os.path.isfile(target):
            return self._send_error_json(404, "file not found")

        fsize = os.path.getsize(target)
        encoded = quote(dl_name)
        ascii_name = f"{work_id}_{juan}.txt"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(fsize))
        self.send_header("Content-Disposition", f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{encoded}')
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            with open(target, "rb") as f:
                while True:
                    chunk = f.read(128 * 1024)
                    if not chunk:
                        break
                    self.wfile.write(chunk)

    # --- Admin handlers ---
    def _handle_admin_login(self):
        ip = self._client_ip()
        if not self._check_login_rate(ip):
            return self._send_error_json(429, "登入失敗次數過多，請 10 分鐘後再試")
        body = self._read_json(8192)
        username = str(body.get("username", "")).strip()
        password = str(body.get("password", ""))
        auth_doc = load_auth()
        if not hmac.compare_digest(username, auth_doc["username"]) or not verify_password(password, auth_doc):
            self._record_login_fail(ip)
            write_audit(username or "-", ip, "login_fail", "admin")
            return self._send_error_json(401, "帳號或密碼錯誤")

        self._clear_login_fail(ip)
        sid = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(24)
        with _auth_lock:
            now = time.time()
            expired = [k for k, v in _sessions.items() if v["expires"] < now]
            for k in expired:
                _sessions.pop(k, None)
            _sessions[sid] = {"user": username, "csrf": csrf, "expires": now + SESSION_TTL}

        write_audit(username, ip, "login_ok", "admin")
        cookie = f"{SESSION_COOKIE}={sid}; Path=/; HttpOnly; SameSite=Lax; Max-Age={SESSION_TTL}"
        return self._send_json(
            {"ok": True, "user": username, "csrf": csrf},
            extra_headers={"Set-Cookie": cookie},
        )

    def _handle_admin_logout(self):
        sid, sess = self._get_session()
        if sid:
            with _auth_lock:
                _sessions.pop(sid, None)
            if sess:
                write_audit(sess["user"], self._client_ip(), "logout", "admin")
        cookie = f"{SESSION_COOKIE}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"
        return self._send_json({"ok": True}, extra_headers={"Set-Cookie": cookie})

    def _handle_admin_password(self):
        _, sess = self._require_admin(check_csrf=True)
        if not sess:
            return
        body = self._read_json(8192)
        old_pw = str(body.get("old_password", ""))
        new_pw = str(body.get("new_password", ""))
        if len(new_pw) < 8:
            raise ValueError("新密碼長度至少 8 個字元")
        auth_doc = load_auth()
        if not verify_password(old_pw, auth_doc):
            return self._send_error_json(401, "原密碼不正確")
        salt_hex, h_hex, iters = hash_password(new_pw)
        auth_doc["salt"] = salt_hex
        auth_doc["hash"] = h_hex
        auth_doc["iterations"] = iters
        auth_doc["updated_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
        save_auth(auth_doc)
        write_audit(sess["user"], self._client_ip(), "password_change", "auth.json")
        return self._send_json({"ok": True})

    def _handle_admin_preview_md(self):
        _, sess = self._require_admin(check_csrf=True)
        if not sess:
            return
        body = self._read_json(MAX_SINGLE_UPLOAD_BYTES + 131072)
        text = body.get("text", "")
        fallback_title = str(body.get("title", "")).strip()
        filename = str(body.get("filename", "")).strip()
        if not isinstance(text, str):
            raise ValueError("內容必須為字串")
        parsed = md_parser.parse_sutra_markdown(text, fallback_title=fallback_title)
        _, _, works_map, _ = get_catalog()
        guess = md_parser.resolve_work_from_file(filename, text[:600], works_map) if (filename or text) else None
        return self._send_json({
            "ok": True,
            "has_headings": parsed["has_headings"],
            "min_hash_level": parsed["min_hash_level"],
            "total_chapters": parsed["total_chapters"],
            "total_chars": parsed["total_chars"],
            "gatha_blocks": parsed["gatha_blocks"],
            "noise_filtered": parsed["noise_filtered"],
            "guessed_work": (
                {"canon": guess[0], "work_id": guess[1], "title": works_map[guess]["title"]}
                if guess else None
            ),
            "toc": [
                {"index": ch["index"], "level": ch["level"], "title": ch["title"], "chars": ch["chars"]}
                for ch in parsed["chapters"]
            ],
        })

    def _handle_admin_save_translation(self):
        _, sess = self._require_admin(check_csrf=True)
        if not sess:
            return
        body = self._read_json(MAX_SINGLE_UPLOAD_BYTES + 131072)
        lang = str(body.get("lang", "")).strip()
        edition = str(body.get("edition", "")).strip()
        canon = str(body.get("canon", "")).strip()
        work_id = str(body.get("work_id", "")).strip()
        text = body.get("text", "")
        if not isinstance(text, str):
            raise ValueError("譯文必須是純文字字串")

        info = atomic_write_whole_md(lang, edition, canon, work_id, text, ext=".md")
        write_audit(sess["user"], self._client_ip(), "save_md", info["rel_path"], {
            "bytes": info["bytes"],
            "chapters": info["chapter_count"],
            "sha256": info["sha256"],
            "overwritten": info["overwritten"],
        })
        return self._send_json({"ok": True, **info})

    def _handle_admin_upload_md(self, query_str: str):
        """Accept raw .md/.txt file bytes (supports utf-8-sig / utf-8 / gb18030 auto-detection!)."""
        _, sess = self._require_admin(check_csrf=True)
        if not sess:
            return
        qs = parse_qs(query_str)
        lang = (qs.get("lang") or [""])[0].strip()
        edition = (qs.get("edition") or [""])[0].strip()
        canon = (qs.get("canon") or [""])[0].strip()
        work_id = (qs.get("work_id") or [""])[0].strip()
        filename = (qs.get("filename") or ["upload.md"])[0].strip()

        raw = self._read_body(MAX_SINGLE_UPLOAD_BYTES)
        if not raw:
            raise ValueError("上傳檔案為空")
        text, enc = md_parser.decode_sutra_bytes(raw)

        _, _, works_map, _ = get_catalog()
        if not canon or not work_id:
            guess = md_parser.resolve_work_from_file(filename, text[:600], works_map)
            if not guess:
                raise ValueError(f"無法從檔名「{filename}」自動識別對應經號，請手動選擇經典後再上傳")
            canon, work_id = guess

        info = atomic_write_whole_md(lang, edition, canon, work_id, text, ext=".md")
        write_audit(sess["user"], self._client_ip(), "upload_md", info["rel_path"], {
            "source_file": filename,
            "encoding": enc,
            "bytes": info["bytes"],
            "chapters": info["chapter_count"],
            "overwritten": info["overwritten"],
        })
        return self._send_json({"ok": True, "canon": canon, "work_id": work_id, "encoding": enc, **info})

    def _handle_admin_delete_translation(self, lang: str, edition: str, canon: str, work_id: str, juan: str):
        _, sess = self._require_admin(check_csrf=True)
        if not sess:
            return
        if lang.startswith(".") or edition.startswith("."):
            return self._send_error_json(400, "非法路徑")
        ed_dir = os.path.realpath(os.path.join(TRANSLATIONS_ROOT, lang, edition))
        if not is_within(ed_dir, TRANSLATIONS_ROOT) or not os.path.isdir(ed_dir):
            return self._send_error_json(404, "譯本不存在")

        targets = []
        if juan == "merged":
            targets = find_translation_merged_all(ed_dir, canon, work_id)
        else:
            for ext in (".md", ".txt"):
                p = os.path.realpath(os.path.join(ed_dir, "split", canon, work_id, f"{work_id}_{juan}{ext}"))
                if is_within(p, TRANSLATIONS_ROOT) and os.path.isfile(p):
                    targets.append(p)

        if not targets:
            return self._send_error_json(404, "目標譯文檔案不存在")

        deleted_rels = []
        for target in targets:
            backup_existing_file(target)
            rel = os.path.relpath(target, TRANSLATIONS_ROOT).replace("\\", "/")
            os.unlink(target)
            deleted_rels.append(rel)
            cur = os.path.dirname(target)
            while cur != TRANSLATIONS_ROOT and is_within(cur, TRANSLATIONS_ROOT):
                try:
                    if os.listdir(cur):
                        break
                    if cur == os.path.join(TRANSLATIONS_ROOT, "zh-CN"):
                        break
                    os.rmdir(cur)
                    cur = os.path.dirname(cur)
                except Exception:
                    break

        invalidate_tr_cache()
        write_audit(sess["user"], self._client_ip(), "delete_translation", ", ".join(deleted_rels))
        return self._send_json({"ok": True, "deleted": deleted_rels[0]})

    def _handle_admin_upload_zip(self, query_str: str):
        _, sess = self._require_admin(check_csrf=True)
        if not sess:
            return
        qs = parse_qs(query_str)
        lang = (qs.get("lang") or [""])[0].strip()
        edition = (qs.get("edition") or [""])[0].strip()
        if not SAFE_LANG.match(lang):
            raise ValueError("語言代碼格式無效")
        if not SAFE_EDITION.match(edition):
            raise ValueError("譯本標識格式無效")

        raw_zip = self._read_body(MAX_ZIP_UPLOAD_BYTES)
        if not raw_zip:
            raise ValueError("上傳壓縮包為空")

        imported = []
        skipped = []
        total_uncomp = 0
        _, _, works_map, _ = get_catalog()

        try:
            zf = zipfile.ZipFile(io.BytesIO(raw_zip), "r")
        except zipfile.BadZipFile:
            raise ValueError("無效的 ZIP 壓縮包")

        with zf:
            infos = zf.infolist()
            if len(infos) > MAX_ZIP_ENTRIES:
                raise ValueError(f"ZIP 內檔案數量超過上限（最多 {MAX_ZIP_ENTRIES}）")
            for info in infos:
                if info.is_dir():
                    continue
                total_uncomp += info.file_size
                if total_uncomp > MAX_ZIP_TOTAL_UNCOMPRESSED:
                    raise OverflowError("解壓後總體積超過 128 MiB 上限")

                fn = info.filename.replace("\\", "/")
                low = fn.lower()
                if fn.startswith("/") or ".." in fn.split("/") or not (low.endswith(".md") or low.endswith(".txt")):
                    skipped.append({"file": fn, "reason": "略過（僅接受 .md / .txt 且路徑須安全）"})
                    continue

                raw_entry = zf.read(info)
                text, enc = md_parser.decode_sutra_bytes(raw_entry)
                guess = md_parser.resolve_work_from_file(fn, text[:600], works_map)
                if not guess:
                    skipped.append({"file": fn, "reason": "無法從檔名或開頭 600 字識別對應經號"})
                    continue
                canon, work_id = guess
                try:
                    res = atomic_write_whole_md(lang, edition, canon, work_id, text, ext=".md")
                    imported.append({
                        "file": fn,
                        "work_id": work_id,
                        "target": res["rel_path"],
                        "bytes": res["bytes"],
                        "chapters": res["chapter_count"],
                        "encoding": enc,
                    })
                except Exception as ex:
                    skipped.append({"file": fn, "reason": str(ex)})

        write_audit(sess["user"], self._client_ip(), "upload_zip", f"{lang}/{edition}", {
            "imported": len(imported),
            "skipped": len(skipped),
        })
        return self._send_json({
            "ok": True,
            "imported_count": len(imported),
            "skipped_count": len(skipped),
            "imported": imported[:150],
            "skipped": skipped[:150],
        })

    def _handle_static(self, path: str):
        if path == "/" or path == "":
            rel = "index.html"
        elif path.startswith("/static/"):
            rel = path[len("/static/"):]
        else:
            rel = path.lstrip("/")

        if ".." in rel or rel.startswith("/"):
            return self._send_error_json(400, "invalid path")

        target = os.path.realpath(os.path.join(STATIC_ROOT, rel))
        if not is_within(target, STATIC_ROOT) or not os.path.isfile(target):
            if "." not in os.path.basename(rel):
                target = os.path.join(STATIC_ROOT, "index.html")
            else:
                return self._send_error_json(404, "not found")

        ctype, _ = mimetypes.guess_type(target)
        if not ctype:
            ctype = "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype = f"{ctype}; charset=utf-8"
        with open(target, "rb") as f:
            data = f.read()
        cache = "no-cache" if target.endswith(".html") else "public, max-age=3600"
        extra = {"X-Robots-Tag": "noindex, nofollow, noarchive"} if target.endswith(".html") else None
        return self._send_bytes(data, ctype, cache=cache, extra_headers=extra)


def main():
    os.makedirs(APP_DATA_ROOT, mode=0o700, exist_ok=True)
    if not os.path.isfile(AUTH_FILE):
        raise RuntimeError(f"Missing auth config: {AUTH_FILE}")
    _, _, works_map, version = get_catalog()
    print(f"CBETA Reader+Admin v2 starting on {BIND_HOST}:{BIND_PORT} | source={version} | works={len(works_map)}", flush=True)
    srv = ThreadingHTTPServer((BIND_HOST, BIND_PORT), ReaderHandler)
    srv.daemon_threads = True
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
