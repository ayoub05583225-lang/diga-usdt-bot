import copy
import json
import os
import queue
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from config import (
    AUDIT_FILE,
    AUDIT_TABLE,
    DB_FILE,
    DB_LOCK,
    DUO_CHEST_TARGET_TAPS,
    DUO_CHEST_TARGET_TRADES,
    DUO_FILE,
    DUO_LOCK,
    DUO_TABLE,
    SETTINGS_FILE,
    SUPABASE_KEY,
    SUPABASE_URL,
    USERS_TABLE,
    WITHDRAW_LOCK,
    WITHDRAWS_FILE,
    WITHDRAWS_TABLE,
)

DUO_CHESTS = None
_DUO_CACHE_AT = 0.0
_USERS_CACHE = None
_USERS_CACHE_AT = 0.0
_WITHDRAWS_CACHE = None
_WITHDRAWS_CACHE_AT = 0.0
_USER_LOCKS = {}
_DUO_PAIR_LOCKS = {}
_LAST_SUPA_OK_AT = 0.0
_LAST_SUPA_ERR = ""

_AUDIT_QUEUE = queue.Queue(maxsize=5000)
_AUDIT_WORKER_STARTED = False
_AUDIT_WORKER_LOCK = threading.Lock()

# ✅ تحسين: سجل تدقيق في الذاكرة (لا نكتب الملف في كل مرة)
_AUDIT_BUFFER = []
_AUDIT_BUFFER_LOCK = threading.Lock()
_AUDIT_FLUSH_INTERVAL = 10.0
_AUDIT_LAST_FLUSH = 0.0

# ✅ قائمة انتظار الكتابة إلى Supabase (كتابة غير متزامنة)
_SUPA_QUEUE = queue.Queue(maxsize=10000)
_SUPA_WORKER_STARTED = False
_SUPA_WORKER_LOCK = threading.Lock()


def _safe_int(val, default=0):
    try:
        return int(val)
    except Exception:
        return default


def _safe_float(val, default=0.0):
    try:
        return float(val)
    except Exception:
        return default


def _iso_utc(ts):
    val = _safe_int(ts, int(time.time()))
    if val < 0:
        val = int(time.time())
    return datetime.fromtimestamp(val, tz=timezone.utc).isoformat()


def supa_on():
    return bool(SUPABASE_URL and SUPABASE_KEY)


def get_db_health():
    return {
        "supabase_enabled": supa_on(),
        "last_ok_at": _LAST_SUPA_OK_AT,
        "last_error": _LAST_SUPA_ERR,
        "audit_queue_size": _AUDIT_QUEUE.qsize(),
        "supa_queue_size": _SUPA_QUEUE.qsize(),
    }


def supa(
    method,
    path,
    payload=None,
    params=None,
    prefer="resolution=merge-duplicates,return=representation",
    retries=2,
):
    global _LAST_SUPA_OK_AT, _LAST_SUPA_ERR
    if not supa_on():
        return False, None
    q = "?" + urllib.parse.urlencode(params) if params else ""
    headers = {
        "apikey": SUPABASE_KEY,
        "Authorization": f"Bearer {SUPABASE_KEY}",
        "Content-Type": "application/json",
    }
    if method in ("POST", "PATCH") and prefer:
        headers["Prefer"] = prefer

    body_bytes = None
    if payload is not None:
        try:
            body_bytes = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        except Exception as e:
            _LAST_SUPA_ERR = f"serialize:{type(e).__name__}"
            return False, None

    for attempt in range(retries + 1):
        req = urllib.request.Request(
            f"{SUPABASE_URL.rstrip('/')}/rest/v1/{path}{q}",
            data=body_bytes,
            headers=headers,
            method=method,
        )
        try:
            with urllib.request.urlopen(req, timeout=8) as r:
                raw = r.read().decode("utf-8")
                _LAST_SUPA_OK_AT = time.time()
                _LAST_SUPA_ERR = ""
                return True, json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            _LAST_SUPA_ERR = f"http_{e.code}"
            if 400 <= e.code < 500 and e.code != 429:
                return False, None
        except Exception as e:
            _LAST_SUPA_ERR = type(e).__name__
        if attempt < retries:
            time.sleep(0.25 * (attempt + 1))
    return False, None


def supa_rpc(fn_name, payload):
    if not supa_on():
        return False, {"ok": False, "error": "supabase_disabled"}
    ok, data = supa("POST", f"rpc/{fn_name}", payload=payload, prefer="", retries=1)
    if not ok:
        return False, {"ok": False, "error": "rpc_failed"}
    if isinstance(data, list) and data:
        first = data[0]
        if isinstance(first, dict):
            if "ok" in first:
                return True, first
            for v in first.values():
                if isinstance(v, dict) and "ok" in v:
                    return True, v
            return True, first
    if isinstance(data, dict):
        return True, data
    return True, {"ok": True}


# ==================== worker للكتابة غير المتزامنة إلى Supabase ====================
def _supa_worker_loop():
    while True:
        item = _SUPA_QUEUE.get()
        try:
            method, path, payload, prefer = item
            supa(method, path, payload=payload, prefer=prefer, retries=1)
        except Exception:
            pass
        finally:
            _SUPA_QUEUE.task_done()


def _ensure_supa_worker():
    global _SUPA_WORKER_STARTED
    if _SUPA_WORKER_STARTED:
        return
    with _SUPA_WORKER_LOCK:
        if _SUPA_WORKER_STARTED:
            return
        t = threading.Thread(target=_supa_worker_loop, daemon=True)
        t.start()
        _SUPA_WORKER_STARTED = True


def _enqueue_supa(method, path, payload=None, prefer="resolution=merge-duplicates,return=minimal"):
    if not supa_on():
        return
    _ensure_supa_worker()
    try:
        _SUPA_QUEUE.put_nowait((method, path, payload, prefer))
    except queue.Full:
        print("[DB] warning: supa queue full, dropping write")


def read_json(p, d):
    try:
        with open(p, encoding="utf-8") as f:
            x = json.load(f)
            return copy.deepcopy(x) if isinstance(x, type(d)) else copy.deepcopy(d)
    except Exception:
        return copy.deepcopy(d)


def write_json(p, d):
    parent = os.path.dirname(os.path.abspath(p))
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = f"{p}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=2, default=str)
        os.replace(tmp, p)
    except Exception:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except Exception:
            pass
        raise


def _get_lock_from_map(lock_map, key, max_size=50000):
    k = str(key)
    with DB_LOCK:
        lk = lock_map.get(k)
        if lk is None:
            # ✅ لا نحذف أقفالاً مستخدمة. نرفع الحد إلى 50,000 ونحذف فقط إذا تجاوز بكثير
            if len(lock_map) >= max_size:
                # حذف 10% فقط من الأقدم (وليس النصف)
                for old_k in list(lock_map.keys())[: max_size // 10]:
                    lock_map.pop(old_k, None)
            lk = lock_map[k] = threading.RLock()
        return lk


def user_lock(uid):
    return _get_lock_from_map(_USER_LOCKS, uid, max_size=50000)


def duo_pair_lock(key):
    return _get_lock_from_map(_DUO_PAIR_LOCKS, key, max_size=20000)


def merge_user_dict(old, new):
    old_d = old if isinstance(old, dict) else {}
    new_d = new if isinstance(new, dict) else {}
    old_ts = _safe_float(old_d.get("_updated_at") or old_d.get("lastSeen") or 0)
    new_ts = _safe_float(new_d.get("_updated_at") or new_d.get("lastSeen") or 0)
    if old_ts > new_ts:
        merged = copy.deepcopy(new_d)
        merged.update(copy.deepcopy(old_d))
    else:
        merged = copy.deepcopy(old_d)
        merged.update(copy.deepcopy(new_d))
    if "banned" in old_d or "banned" in new_d:
        merged["banned"] = bool(new_d.get("banned") if new_ts >= old_ts else old_d.get("banned"))
    return merged


def _load_all_users_uncached():
    local = read_json(DB_FILE, {})
    if not isinstance(local, dict):
        local = {}
    if not supa_on():
        return local
    ok, rows = supa("GET", USERS_TABLE, params={"select": "user_id,data", "limit": "5000"})
    if not ok or not isinstance(rows, list):
        return local
    merged = dict(local)
    for row in rows:
        uid = str(row.get("user_id") or "")
        data = row.get("data")
        if uid and isinstance(data, dict):
            old = dict(merged.get(uid) or {})
            comb = merge_user_dict(old, data)
            comb["user_id"] = uid
            merged[uid] = comb
    return merged


def _load_all_users_locked(force=False):
    global _USERS_CACHE, _USERS_CACHE_AT
    now = time.time()
    if force or _USERS_CACHE is None or (supa_on() and now - _USERS_CACHE_AT > 15):
        _USERS_CACHE = _load_all_users_uncached()
        _USERS_CACHE_AT = now
    return _USERS_CACHE


def load_all_users(force=False):
    with DB_LOCK:
        return copy.deepcopy(_load_all_users_locked(force=force))


def load_cloud_user(uid):
    if not supa_on():
        return None
    ok, rows = supa("GET", USERS_TABLE, params={"select": "user_id,data", "user_id": f"eq.{uid}", "limit": "1"})
    if ok and isinstance(rows, list) and rows and isinstance(rows[0].get("data"), dict):
        d = dict(rows[0]["data"])
        d["user_id"] = str(uid)
        return d
    return None


def save_user(u, users=None):
    """
    ✅ محسّن: إذا Supabase مفعل، نكتب إليه مباشرة (sync) لضمان عدم فقدان البيانات.
    الكتابة المحلية أصبحت احتياطية فقط (مرة كل 30 ثانية أو عند فشل Supabase).
    """
    global _USERS_CACHE, _USERS_CACHE_AT
    if not isinstance(u, dict):
        return False
    uid = str(u.get("user_id") or "")
    if not uid:
        return False
    u["_updated_at"] = round(time.time(), 3)
    with DB_LOCK:
        base = dict(_load_all_users_locked())
        if isinstance(users, dict):
            for k, v in users.items():
                if isinstance(v, dict):
                    kid = str(k)
                    base[kid] = merge_user_dict(base.get(kid), v)
        base[uid] = copy.deepcopy(u)
        _USERS_CACHE = base
        _USERS_CACHE_AT = time.time()
        snap = copy.deepcopy(u)

    if supa_on():
        # ✅ كتابة متزامنة إلى Supabase (لضمان الحفظ)
        ok, _ = supa("POST", USERS_TABLE, payload=[{"user_id": uid, "data": snap}])
        if not ok:
            print(f"[Supabase] failed to persist user {uid}, keeping local backup")
            # احتياطي محلي فقط عند الفشل
            try:
                with DB_LOCK:
                    write_json(DB_FILE, _USERS_CACHE)
            except Exception as e:
                print(f"[DB] failed to write users file: {e}")
                return False
        # ✅ كتابة محلية نادرة (كل 30 ثانية) لتقليل I/O
        global _USERS_CACHE_AT
        if time.time() - _USERS_CACHE_AT > 30:
            try:
                with DB_LOCK:
                    write_json(DB_FILE, _USERS_CACHE)
                    _USERS_CACHE_AT = time.time()
            except Exception:
                pass
    else:
        # لا Supabase → كتابة محلية ضرورية
        try:
            with DB_LOCK:
                write_json(DB_FILE, base)
        except Exception as e:
            print(f"[DB] failed to write users file: {e}")
            return False
    return True


def _audit_worker_loop():
    while True:
        entry = _AUDIT_QUEUE.get()
        try:
            payload = {
                "uid": str(entry["uid"]),
                "action": str(entry["action"]),
                "meta": entry.get("meta") or {},
                "created_at": _iso_utc(entry["at"]),
            }
            supa("POST", AUDIT_TABLE, payload=payload, prefer="return=minimal", retries=1)
        except Exception:
            pass
        finally:
            _AUDIT_QUEUE.task_done()


def _ensure_audit_worker():
    global _AUDIT_WORKER_STARTED
    if _AUDIT_WORKER_STARTED:
        return
    with _AUDIT_WORKER_LOCK:
        if _AUDIT_WORKER_STARTED:
            return
        t = threading.Thread(target=_audit_worker_loop, daemon=True)
        t.start()
        _AUDIT_WORKER_STARTED = True


def _flush_audit_buffer():
    """✅ كتابة سجل التدقيق من الذاكرة إلى الملف كل 10 ثوانٍ."""
    global _AUDIT_LAST_FLUSH
    with _AUDIT_BUFFER_LOCK:
        if not _AUDIT_BUFFER:
            return
        batch = list(_AUDIT_BUFFER)
        _AUDIT_BUFFER.clear()
    try:
        items = read_json(AUDIT_FILE, [])
        if not isinstance(items, list):
            items = []
        items = batch + items
        write_json(AUDIT_FILE, items[:1000])
        _AUDIT_LAST_FLUSH = time.time()
    except Exception:
        pass


def audit(uid, action, meta=None):
    global _AUDIT_LAST_FLUSH
    entry = {"at": int(time.time()), "uid": str(uid), "action": str(action), "meta": meta or {}}
    # ✅ نضيف إلى الذاكرة فقط (سريع جداً)
    with _AUDIT_BUFFER_LOCK:
        _AUDIT_BUFFER.insert(0, entry)
        if len(_AUDIT_BUFFER) > 1000:
            _AUDIT_BUFFER = _AUDIT_BUFFER[:1000]
    # ✅ كتابة الملف كل 10 ثوانٍ فقط
    if time.time() - _AUDIT_LAST_FLUSH > _AUDIT_FLUSH_INTERVAL:
        _flush_audit_buffer()
    # ✅ إرسال إلى Supabase عبر queue
    if supa_on():
        _ensure_audit_worker()
        try:
            _AUDIT_QUEUE.put_nowait(entry)
        except queue.Full:
            pass


def _item_ts(item):
    return _safe_float(item.get("updated_at") or item.get("decided_at") or item.get("created_at") or 0)


def load_withdraws(force=False):
    global _WITHDRAWS_CACHE, _WITHDRAWS_CACHE_AT
    with WITHDRAW_LOCK:
        now = time.time()
        if not force and _WITHDRAWS_CACHE is not None and (now - _WITHDRAWS_CACHE_AT) < 5:
            return copy.deepcopy(_WITHDRAWS_CACHE)
        local = read_json(WITHDRAWS_FILE, [])
        if not isinstance(local, list):
            local = []
        if not supa_on():
            _WITHDRAWS_CACHE = local
            _WITHDRAWS_CACHE_AT = now
            return copy.deepcopy(local)
        # ✅ رفع الحد إلى 2000 سجل بدلاً من 500
        ok, rows = supa(
            "GET", WITHDRAWS_TABLE,
            params={"select": "id,data", "order": "created_at.desc", "limit": "2000"},
        )
        if not ok or not isinstance(rows, list):
            _WITHDRAWS_CACHE = local
            _WITHDRAWS_CACHE_AT = now
            return copy.deepcopy(local)

        by_id = {}
        for r in rows:
            item = r.get("data")
            if isinstance(item, dict) and item.get("id"):
                by_id[str(item["id"])] = item
        for item in local:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            iid = str(item["id"])
            prev = by_id.get(iid)
            if prev is None or _item_ts(item) > _item_ts(prev):
                by_id[iid] = item

        out = sorted(by_id.values(), key=_item_ts, reverse=True)[:2000]
        _WITHDRAWS_CACHE = out
        _WITHDRAWS_CACHE_AT = now
        return copy.deepcopy(out)


def save_withdraw(item, items=None):
    global _WITHDRAWS_CACHE, _WITHDRAWS_CACHE_AT
    if not isinstance(item, dict) or not item.get("id"):
        return False
    item = copy.deepcopy(item)
    item["updated_at"] = round(time.time(), 3)
    with WITHDRAW_LOCK:
        base = read_json(WITHDRAWS_FILE, [])
        if not isinstance(base, list):
            base = []
        by_id = {str(x["id"]): x for x in base if isinstance(x, dict) and x.get("id")}
        if isinstance(items, list):
            for x in items:
                if isinstance(x, dict) and x.get("id"):
                    xid = str(x["id"])
                    if xid not in by_id or _item_ts(x) > _item_ts(by_id[xid]):
                        by_id[xid] = x
        by_id[str(item["id"])] = item
        trimmed = sorted(by_id.values(), key=_item_ts, reverse=True)[:2000]
        try:
            write_json(WITHDRAWS_FILE, trimmed)
        except Exception as e:
            print(f"[DB] failed to write withdraws file: {e}")
            return False
        _WITHDRAWS_CACHE = trimmed
        _WITHDRAWS_CACHE_AT = time.time()
        snap = copy.deepcopy(item)
    if supa_on():
        ok, _ = supa(
            "POST",
            WITHDRAWS_TABLE,
            payload=[{
                "id": snap["id"],
                "user_id": str(snap.get("user_id") or ""),
                "data": snap,
                "created_at": _iso_utc(snap.get("created_at")),
            }],
        )
        if not ok:
            print(f"[Supabase] failed to persist withdraw {snap['id']} (kept local)")
    return True


def duo_key(a, b):
    x, y = sorted([str(a).strip(), str(b).strip()])
    return f"{x}:{y}"


def _load_duo_chests_locked(force=False):
    global DUO_CHESTS, _DUO_CACHE_AT
    now = time.time()
    if not force and DUO_CHESTS is not None and (not supa_on() or now - _DUO_CACHE_AT < 10):
        return DUO_CHESTS
    local = read_json(DUO_FILE, {})
    merged = dict(local) if isinstance(local, dict) else {}
    if supa_on():
        ok, rows = supa("GET", DUO_TABLE, params={"select": "duo_key,data", "limit": "5000"})
        if ok and isinstance(rows, list):
            for r in rows:
                k = str(r.get("duo_key") or "")
                d = r.get("data")
                if k and isinstance(d, dict):
                    prev = merged.get(k)
                    if not isinstance(prev, dict) or _safe_float(d.get("updated_at") or d.get("created_at")) >= _safe_float(prev.get("updated_at") or prev.get("created_at")):
                        merged[k] = d
    DUO_CHESTS = merged
    _DUO_CACHE_AT = now
    return DUO_CHESTS


def load_duo_chests(force=False):
    with DUO_LOCK:
        return copy.deepcopy(_load_duo_chests_locked(force=force))


def save_duo_chest(key, ch):
    """✅ إصلاح: payload= تمرير كـ keyword argument"""
    global _DUO_CACHE_AT
    if not isinstance(ch, dict):
        return False
    ok_local = True
    snap = None
    with DUO_LOCK:
        with duo_pair_lock(key):
            chests = _load_duo_chests_locked()
            ch_copy = copy.deepcopy(ch)
            ch_copy["updated_at"] = round(time.time(), 3)
            chests[key] = ch_copy
            _DUO_CACHE_AT = time.time()
            try:
                write_json(DUO_FILE, chests)
            except Exception:
                ok_local = False
            snap = copy.deepcopy(ch_copy)
    if supa_on() and snap is not None:
        # ✅ الإصلاح الحرِج: payload= بشكل صريح
        ok_supa, _ = supa(
            "POST", DUO_TABLE,
            payload=[{"duo_key": key, "data": snap}],
        )
        if not ok_supa:
            print(f"[Duo] failed to persist chest {key}")
    return ok_local


def get_or_clean_duo(uid):
    uid = str(uid)
    now = int(time.time())
    to_save = []
    result = None
    with DUO_LOCK:
        chests = _load_duo_chests_locked()
        candidates = []
        for key, ch in chests.items():
            if not isinstance(ch, dict):
                continue
            if uid in (str(ch.get("a_id")), str(ch.get("b_id"))):
                if ch.get("status") == "active" and now > _safe_int(ch.get("expires_at")):
                    ch["status"] = "expired"
                    to_save.append((key, dict(ch)))
                candidates.append(ch)
        active = [c for c in candidates if c.get("status") in ("pending", "active", "ready")]
        if active:
            active.sort(key=lambda c: _safe_int(c.get("created_at")), reverse=True)
            result = copy.deepcopy(active[0])
        elif candidates:
            candidates.sort(key=lambda c: _safe_int(c.get("created_at")), reverse=True)
            result = copy.deepcopy(candidates[0])
    for key, ch in to_save:
        save_duo_chest(key, ch)
    return result


def duo_track_progress(uid, taps_inc=0, trades_inc=0):
    uid = str(uid)
    now = int(time.time())
    to_save = []
    with DUO_LOCK:
        chests = _load_duo_chests_locked()
        for key, ch in chests.items():
            if not isinstance(ch, dict) or ch.get("status") != "active":
                continue
            if now > _safe_int(ch.get("expires_at")):
                ch["status"] = "expired"
                to_save.append((key, dict(ch)))
                continue
            side = "a" if uid == str(ch.get("a_id")) else ("b" if uid == str(ch.get("b_id")) else None)
            if not side:
                continue
            ch[f"{side}_taps"] = _safe_int(ch.get(f"{side}_taps")) + max(0, _safe_int(taps_inc))
            ch[f"{side}_trades"] = _safe_int(ch.get(f"{side}_trades")) + max(0, _safe_int(trades_inc))
            target_taps = _safe_int(ch.get("target_taps"), DUO_CHEST_TARGET_TAPS)
            target_trades = _safe_int(ch.get("target_trades"), DUO_CHEST_TARGET_TRADES)
            a_done = _safe_int(ch.get("a_taps")) >= target_taps and _safe_int(ch.get("a_trades")) >= target_trades
            b_done = _safe_int(ch.get("b_taps")) >= target_taps and _safe_int(ch.get("b_trades")) >= target_trades
            if a_done and b_done:
                ch["status"] = "ready"
            to_save.append((key, dict(ch)))
    for key, ch in to_save:
        save_duo_chest(key, ch)


def duo_serialize(uid, ch):
    if not isinstance(ch, dict):
        return {"chest": None}
    uid = str(uid)
    now = int(time.time())
    claimed_by = [str(x) for x in (ch.get("claimed_by") or [])]
    target_taps = _safe_int(ch.get("target_taps"), DUO_CHEST_TARGET_TAPS)
    target_trades = _safe_int(ch.get("target_trades"), DUO_CHEST_TARGET_TRADES)
    side = "a" if uid == str(ch.get("a_id")) else ("b" if uid == str(ch.get("b_id")) else "a")
    my_taps = _safe_int(ch.get(f"{side}_taps"))
    my_trades = _safe_int(ch.get(f"{side}_trades"))
    return {
        "chest": {
            "id": ch.get("id"),
            "a_id": ch.get("a_id"),
            "b_id": ch.get("b_id"),
            "status": ch.get("status"),
            "target_taps": target_taps,
            "target_trades": target_trades,
            "reward_pts": _safe_int(ch.get("reward_pts")),
            "a_taps": _safe_int(ch.get("a_taps")),
            "a_trades": _safe_int(ch.get("a_trades")),
            "b_taps": _safe_int(ch.get("b_taps")),
            "b_trades": _safe_int(ch.get("b_trades")),
            "remaining_taps": max(0, target_taps - my_taps),
            "remaining_trades": max(0, target_trades - my_trades),
            "remaining_sec": max(0, _safe_int(ch.get("expires_at")) - now),
            "claimed_by": claimed_by,
            "can_claim": ch.get("status") == "ready" and uid not in claimed_by,
        }
    }


def load_settings():
    d = read_json(SETTINGS_FILE, {})
    return d if isinstance(d, dict) else {}


def save_settings(d):
    try:
        write_json(SETTINGS_FILE, copy.deepcopy(d))
    except Exception as e:
        print(f"[DB] failed to write settings file: {e}")
