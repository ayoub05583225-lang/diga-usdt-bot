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
    PAYMENTS_TABLE,
    SETTINGS_FILE,
    SETTINGS_TABLE,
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
_SETTINGS_CACHE = None
_SETTINGS_CACHE_AT = 0.0
_SETTINGS_LOCK = threading.RLock()
_SQUADS_CACHE = None
_SQUADS_CACHE_AT = 0.0
_SQUADS_LOCK = threading.RLock()
_USER_LOCKS = {}
_DUO_PAIR_LOCKS = {}
_DUO_PERSIST_AT = {}
_LAST_SUPA_OK_AT = 0.0
_LAST_SUPA_ERR = ""
_REFRESHING = set()
_REFRESH_LOCK = threading.Lock()

_AUDIT_QUEUE = queue.Queue(maxsize=5000)
_AUDIT_WORKER_STARTED = False
_AUDIT_WORKER_LOCK = threading.Lock()
_AUDIT_BUFFER = []
_AUDIT_BUFFER_LOCK = threading.Lock()
_AUDIT_FLUSH_INTERVAL = 10.0
_AUDIT_LAST_FLUSH = 0.0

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
    if val <= 0:
        val = int(time.time())
    return datetime.fromtimestamp(val, tz=timezone.utc).isoformat()


def supa_on():
    return bool(SUPABASE_URL and SUPABASE_KEY)


def get_db_health():
    with DB_LOCK:
        users_cached = len(_USERS_CACHE or {})
    return {
        "supabase_enabled": supa_on(),
        "last_ok_at": _LAST_SUPA_OK_AT,
        "last_error": _LAST_SUPA_ERR,
        "audit_queue_size": _AUDIT_QUEUE.qsize(),
        "supa_queue_size": _SUPA_QUEUE.qsize(),
        "users_cached": users_cached,
    }


def supa(method, path, payload=None, params=None,
         prefer="resolution=merge-duplicates,return=minimal", retries=2, timeout=8):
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
            data=body_bytes, headers=headers, method=method,
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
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


def _supa_worker_loop():
    while True:
        item = _SUPA_QUEUE.get()
        try:
            method, path, payload, prefer = item
            supa(method, path, payload=payload, prefer=prefer, retries=2)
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
        threading.Thread(target=_supa_worker_loop, daemon=True).start()
        _SUPA_WORKER_STARTED = True


def _enqueue_supa(method, path, payload=None,
                  prefer="resolution=merge-duplicates,return=minimal"):
    if not supa_on():
        return False
    _ensure_supa_worker()
    try:
        _SUPA_QUEUE.put_nowait((method, path, payload, prefer))
        return True
    except queue.Full:
        print("[DB] warning: supa queue full, dropping write")
        return False


def read_json(p, d):
    try:
        with open(p, encoding="utf-8") as f:
            x = json.load(f)
            return x if isinstance(x, type(d)) else copy.deepcopy(d)
    except Exception:
        return copy.deepcopy(d)


def write_json(p, d):
    parent = os.path.dirname(os.path.abspath(p))
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = f"{p}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, default=str)
        os.replace(tmp, p)
    except Exception:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except Exception:
            pass
        raise


def _get_lock_from_map(lock_map, key):
    k = str(key)
    with DB_LOCK:
        lk = lock_map.get(k)
        if lk is None:
            lk = lock_map[k] = threading.RLock()
        return lk


def user_lock(uid):
    return _get_lock_from_map(_USER_LOCKS, uid)


def duo_pair_lock(key):
    return _get_lock_from_map(_DUO_PAIR_LOCKS, key)


def _ts_of(d):
    if not isinstance(d, dict):
        return 0.0
    return _safe_float(d.get("_updated_at") or d.get("updated_at") or d.get("lastSeen") or 0)


def merge_user_dict(old, new):
    old_d = old if isinstance(old, dict) else {}
    new_d = new if isinstance(new, dict) else {}
    if not old_d:
        return copy.deepcopy(new_d)
    if not new_d:
        return copy.deepcopy(old_d)
    if _ts_of(old_d) > _ts_of(new_d):
        merged = copy.deepcopy(new_d)
        merged.update(copy.deepcopy(old_d))
    else:
        merged = copy.deepcopy(old_d)
        merged.update(copy.deepcopy(new_d))
    return merged


def _begin_refresh(name):
    with _REFRESH_LOCK:
        if name in _REFRESHING:
            return False
        _REFRESHING.add(name)
        return True


def _end_refresh(name):
    with _REFRESH_LOCK:
        _REFRESHING.discard(name)


# ==================== المستخدمون ====================
def _fetch_users_remote():
    local = read_json(DB_FILE, {})
    if not isinstance(local, dict):
        local = {}
    if not supa_on():
        return local
    ok, rows = supa("GET", USERS_TABLE,
                    params={"select": "user_id,data", "limit": "5000"}, retries=1)
    if not ok or not isinstance(rows, list):
        return None
    merged = dict(local)
    for row in rows:
        if not isinstance(row, dict):
            continue
        uid = str(row.get("user_id") or "")
        data = row.get("data")
        if uid and isinstance(data, dict):
            comb = merge_user_dict(merged.get(uid), data)
            comb["user_id"] = uid
            merged[uid] = comb
    return merged


def load_all_users(force=False):
    global _USERS_CACHE, _USERS_CACHE_AT
    now = time.time()
    with DB_LOCK:
        stale = _USERS_CACHE is None or (supa_on() and now - _USERS_CACHE_AT > 15)
        if _USERS_CACHE is not None and not force and not stale:
            return dict(_USERS_CACHE)
        have_cache = _USERS_CACHE is not None
    if have_cache and not force and not _begin_refresh("users"):
        with DB_LOCK:
            return dict(_USERS_CACHE or {})
    try:
        fetched = _fetch_users_remote()
    finally:
        _end_refresh("users")
    with DB_LOCK:
        if fetched is None:
            if _USERS_CACHE is None:
                local = read_json(DB_FILE, {})
                _USERS_CACHE = local if isinstance(local, dict) else {}
            _USERS_CACHE_AT = time.time()
            return dict(_USERS_CACHE)
        for uid, cur in (_USERS_CACHE or {}).items():
            if _ts_of(cur) > _ts_of(fetched.get(uid)):
                fetched[uid] = cur
        _USERS_CACHE = fetched
        _USERS_CACHE_AT = time.time()
        return dict(_USERS_CACHE)


def load_cloud_user(uid):
    if not supa_on():
        return None
    ok, rows = supa("GET", USERS_TABLE,
                    params={"select": "user_id,data", "user_id": f"eq.{uid}", "limit": "1"},
                    retries=1)
    if ok and isinstance(rows, list) and rows and isinstance(rows[0].get("data"), dict):
        d = dict(rows[0]["data"])
        d["user_id"] = str(uid)
        return d
    return None


def save_user(u, users=None, sync=True):
    global _USERS_CACHE
    if not isinstance(u, dict):
        return False
    uid = str(u.get("user_id") or "")
    if not uid:
        return False
    u["_updated_at"] = round(time.time(), 3)
    snap = copy.deepcopy(u)
    with DB_LOCK:
        if _USERS_CACHE is None:
            _USERS_CACHE = {}
        _USERS_CACHE[uid] = snap
        if isinstance(users, dict):
            users[uid] = u
    if not supa_on():
        try:
            with DB_LOCK:
                write_json(DB_FILE, _USERS_CACHE or {})
            return True
        except Exception as e:
            print(f"[DB] failed to write users file: {e}")
            return False
    payload = [{"user_id": uid, "data": snap}]
    if not sync:
        return _enqueue_supa("POST", USERS_TABLE, payload=payload)
    ok, _ = supa("POST", USERS_TABLE, payload=payload, retries=1)
    if not ok:
        _enqueue_supa("POST", USERS_TABLE, payload=payload)
        try:
            with DB_LOCK:
                write_json(DB_FILE, _USERS_CACHE or {})
        except Exception as e:
            print(f"[DB] failed to write users file: {e}")
            return False
    return True


# ==================== التدقيق ====================
def _audit_worker_loop():
    while True:
        entry = _AUDIT_QUEUE.get()
        try:
            supa("POST", AUDIT_TABLE, payload={
                "uid": str(entry["uid"]),
                "action": str(entry["action"]),
                "meta": entry.get("meta") or {},
                "created_at": _iso_utc(entry["at"]),
            }, prefer="return=minimal", retries=1)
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
        threading.Thread(target=_audit_worker_loop, daemon=True).start()
        _AUDIT_WORKER_STARTED = True


def _flush_audit_buffer():
    global _AUDIT_LAST_FLUSH
    with _AUDIT_BUFFER_LOCK:
        if not _AUDIT_BUFFER:
            return
        batch = list(reversed(_AUDIT_BUFFER))
        _AUDIT_BUFFER.clear()
        _AUDIT_LAST_FLUSH = time.time()
    try:
        items = read_json(AUDIT_FILE, [])
        if not isinstance(items, list):
            items = []
        write_json(AUDIT_FILE, (batch + items)[:1000])
    except Exception:
        pass


def audit(uid, action, meta=None):
    entry = {"at": int(time.time()), "uid": str(uid),
             "action": str(action), "meta": meta or {}}
    with _AUDIT_BUFFER_LOCK:
        _AUDIT_BUFFER.append(entry)
        if len(_AUDIT_BUFFER) > 1000:
            del _AUDIT_BUFFER[:-1000]
        due = time.time() - _AUDIT_LAST_FLUSH > _AUDIT_FLUSH_INTERVAL
    if due:
        threading.Thread(target=_flush_audit_buffer, daemon=True).start()
    if supa_on():
        _ensure_audit_worker()
        try:
            _AUDIT_QUEUE.put_nowait(entry)
        except queue.Full:
            pass


# ==================== السحوبات ====================
def _item_ts(item):
    return _safe_float(item.get("updated_at") or item.get("decided_at")
                       or item.get("created_at") or 0)


def load_withdraws(force=False):
    global _WITHDRAWS_CACHE, _WITHDRAWS_CACHE_AT
    now = time.time()
    with WITHDRAW_LOCK:
        if not force and _WITHDRAWS_CACHE is not None and now - _WITHDRAWS_CACHE_AT < 5:
            return copy.deepcopy(_WITHDRAWS_CACHE)
    local = read_json(WITHDRAWS_FILE, [])
    if not isinstance(local, list):
        local = []
    by_id = {}
    if supa_on():
        ok, rows = supa("GET", WITHDRAWS_TABLE,
                        params={"select": "id,data", "order": "created_at.desc",
                                "limit": "2000"}, retries=1)
        if ok and isinstance(rows, list):
            for r in rows:
                if isinstance(r, dict) and isinstance(r.get("data"), dict) and r["data"].get("id"):
                    by_id[str(r["data"]["id"])] = r["data"]
    for item in local:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        iid = str(item["id"])
        if iid not in by_id or _item_ts(item) > _item_ts(by_id[iid]):
            by_id[iid] = item
    with WITHDRAW_LOCK:
        for item in (_WITHDRAWS_CACHE or []):
            iid = str(item.get("id") or "")
            if iid and (iid not in by_id or _item_ts(item) > _item_ts(by_id[iid])):
                by_id[iid] = item
        out = sorted(by_id.values(), key=_item_ts, reverse=True)[:2000]
        _WITHDRAWS_CACHE = out
        _WITHDRAWS_CACHE_AT = time.time()
        return copy.deepcopy(out)


def save_withdraw(item, items=None):
    global _WITHDRAWS_CACHE, _WITHDRAWS_CACHE_AT
    if not isinstance(item, dict) or not item.get("id"):
        return False
    item = copy.deepcopy(item)
    item["updated_at"] = round(time.time(), 3)
    with WITHDRAW_LOCK:
        base = list(_WITHDRAWS_CACHE or read_json(WITHDRAWS_FILE, []) or [])
        by_id = {str(x["id"]): x for x in base if isinstance(x, dict) and x.get("id")}
        if isinstance(items, list):
            for x in items:
                if isinstance(x, dict) and x.get("id"):
                    xid = str(x["id"])
                    if xid not in by_id or _item_ts(x) > _item_ts(by_id[xid]):
                        by_id[xid] = x
        by_id[str(item["id"])] = item
        trimmed = sorted(by_id.values(), key=_item_ts, reverse=True)[:2000]
        _WITHDRAWS_CACHE = trimmed
        _WITHDRAWS_CACHE_AT = time.time()
        snap = copy.deepcopy(item)
    try:
        write_json(WITHDRAWS_FILE, trimmed)
    except Exception as e:
        print(f"[DB] failed to write withdraws file: {e}")
        if not supa_on():
            return False
    if supa_on():
        payload = [{
            "id": snap["id"],
            "user_id": str(snap.get("user_id") or ""),
            "data": snap,
            "created_at": _iso_utc(snap.get("created_at")),
        }]
        ok, _ = supa("POST", WITHDRAWS_TABLE, payload=payload, retries=1)
        if not ok:
            _enqueue_supa("POST", WITHDRAWS_TABLE, payload=payload)
    return True


# ==================== DUO ====================
def duo_key(a, b):
    x, y = sorted([str(a).strip(), str(b).strip()])
    return f"{x}:{y}"


def _load_duo_chests():
    global DUO_CHESTS, _DUO_CACHE_AT
    now = time.time()
    with DUO_LOCK:
        if DUO_CHESTS is not None and (not supa_on() or now - _DUO_CACHE_AT < 10):
            return DUO_CHESTS
        have_cache = DUO_CHESTS is not None
    if have_cache and not _begin_refresh("duo"):
        with DUO_LOCK:
            return DUO_CHESTS or {}
    try:
        local = read_json(DUO_FILE, {})
        merged = dict(local) if isinstance(local, dict) else {}
        if supa_on():
            ok, rows = supa("GET", DUO_TABLE,
                            params={"select": "duo_key,data", "limit": "5000"}, retries=1)
            if ok and isinstance(rows, list):
                for r in rows:
                    if not isinstance(r, dict):
                        continue
                    k = str(r.get("duo_key") or "")
                    d = r.get("data")
                    if k and isinstance(d, dict) and _ts_of(d) >= _ts_of(merged.get(k)):
                        merged[k] = d
    finally:
        _end_refresh("duo")
    with DUO_LOCK:
        for k, cur in (DUO_CHESTS or {}).items():
            if _ts_of(cur) > _ts_of(merged.get(k)):
                merged[k] = cur
        DUO_CHESTS = merged
        _DUO_CACHE_AT = time.time()
        return DUO_CHESTS


def load_duo_chests(force=False):
    if force:
        global _DUO_CACHE_AT
        with DUO_LOCK:
            _DUO_CACHE_AT = 0.0
    return copy.deepcopy(_load_duo_chests())


def save_duo_chest(key, ch, sync=True):
    global _DUO_CACHE_AT, DUO_CHESTS
    if not isinstance(ch, dict):
        return False
    ch_copy = copy.deepcopy(ch)
    ch_copy["updated_at"] = round(time.time(), 3)
    with DUO_LOCK:
        chests = DUO_CHESTS if DUO_CHESTS is not None else {}
        chests[key] = ch_copy
        DUO_CHESTS = chests
        _DUO_CACHE_AT = time.time()
        _DUO_PERSIST_AT[key] = time.time()
        snap_all = dict(chests)
    try:
        write_json(DUO_FILE, snap_all)
        ok_local = True
    except Exception:
        ok_local = False
    if supa_on():
        payload = [{"duo_key": key, "data": ch_copy}]
        if sync:
            ok, _ = supa("POST", DUO_TABLE, payload=payload, retries=1)
            if not ok:
                _enqueue_supa("POST", DUO_TABLE, payload=payload)
        else:
            _enqueue_supa("POST", DUO_TABLE, payload=payload)
    return ok_local or supa_on()


def get_or_clean_duo(uid):
    uid = str(uid)
    now = int(time.time())
    to_save = []
    result = None
    chests = _load_duo_chests()
    with DUO_LOCK:
        candidates = []
        for key, ch in list(chests.items()):
            if not isinstance(ch, dict):
                continue
            if uid in (str(ch.get("a_id")), str(ch.get("b_id"))):
                if ch.get("status") == "active" and now > _safe_int(ch.get("expires_at")):
                    ch["status"] = "expired"
                    to_save.append((key, dict(ch)))
                candidates.append(ch)
        active = [c for c in candidates if c.get("status") in ("pending", "active", "ready")]
        pool = active or candidates
        if pool:
            pool.sort(key=lambda c: _safe_int(c.get("created_at")), reverse=True)
            result = copy.deepcopy(pool[0])
    for key, ch in to_save:
        with duo_pair_lock(key):
            save_duo_chest(key, ch, sync=False)
    return result


def duo_track_progress(uid, taps_inc=0, trades_inc=0):
    uid = str(uid)
    now = int(time.time())
    to_save = []
    chests = _load_duo_chests()
    with DUO_LOCK:
        for key, ch in list(chests.items()):
            if not isinstance(ch, dict) or ch.get("status") != "active":
                continue
            if now > _safe_int(ch.get("expires_at")):
                ch["status"] = "expired"
                to_save.append((key, dict(ch), True))
                continue
            side = "a" if uid == str(ch.get("a_id")) else ("b" if uid == str(ch.get("b_id")) else None)
            if not side:
                continue
            ch[f"{side}_taps"] = _safe_int(ch.get(f"{side}_taps")) + max(0, _safe_int(taps_inc))
            ch[f"{side}_trades"] = _safe_int(ch.get(f"{side}_trades")) + max(0, _safe_int(trades_inc))
            ch["updated_at"] = round(time.time(), 3)
            target_taps = _safe_int(ch.get("target_taps"), DUO_CHEST_TARGET_TAPS)
            target_trades = _safe_int(ch.get("target_trades"), DUO_CHEST_TARGET_TRADES)
            a_done = _safe_int(ch.get("a_taps")) >= target_taps and _safe_int(ch.get("a_trades")) >= target_trades
            b_done = _safe_int(ch.get("b_taps")) >= target_taps and _safe_int(ch.get("b_trades")) >= target_trades
            ready = a_done and b_done
            if ready:
                ch["status"] = "ready"
            if ready or now - _DUO_PERSIST_AT.get(key, 0) >= 15:
                to_save.append((key, dict(ch), ready))
    for key, ch, urgent in to_save:
        with duo_pair_lock(key):
            save_duo_chest(key, ch, sync=urgent)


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


# ==================== الفرق / الكلانات ====================
def _squads_file_path():
    base = os.path.dirname(os.path.abspath(DB_FILE or SETTINGS_FILE or "."))
    return os.path.join(base, "squads.json")


def load_squads(force=False):
    global _SQUADS_CACHE, _SQUADS_CACHE_AT
    now = time.time()
    with _SQUADS_LOCK:
        if not force and _SQUADS_CACHE is not None and now - _SQUADS_CACHE_AT < 10:
            return copy.deepcopy(_SQUADS_CACHE)
    local = read_json(_squads_file_path(), {})
    squads = local if isinstance(local, dict) else {}
    st = load_settings()
    if isinstance(st.get("squads"), dict):
        for k, v in st["squads"].items():
            if not isinstance(v, dict):
                continue
            cur = squads.get(k)
            if not cur or _safe_int(v.get("created_at")) >= _safe_int(cur.get("created_at")):
                squads[k] = copy.deepcopy(v)
    with _SQUADS_LOCK:
        _SQUADS_CACHE = squads
        _SQUADS_CACHE_AT = time.time()
        return copy.deepcopy(_SQUADS_CACHE)


def save_squads(squads, sync=True):
    global _SQUADS_CACHE, _SQUADS_CACHE_AT
    data = copy.deepcopy(squads) if isinstance(squads, dict) else {}
    with _SQUADS_LOCK:
        _SQUADS_CACHE = data
        _SQUADS_CACHE_AT = time.time()
    try:
        write_json(_squads_file_path(), data)
    except Exception as e:
        print(f"[DB] failed to write squads file: {e}")
    if sync:
        st = load_settings()
        st["squads"] = data
        save_settings(st)
    return True


def squad_create_or_join(uid, action, code=""):
    uid_s = str(uid)
    clean_code = "".join(c for c in str(code or "").upper() if c.isalnum() or c in "-_")[:16]
    with _SQUADS_LOCK:
        squads = load_squads(force=True)
        if action == "create":
            new_code = clean_code or f"SQ{hex(int(time.time()))[-5:].upper()}"
            if new_code in squads:
                return False, "already", "الكود مستخدم بالفعل", squads
            for sq in squads.values():
                members = sq.get("members") or []
                if uid_s in members:
                    sq["members"] = [m for m in members if str(m) != uid_s]
            squads[new_code] = {"members": [uid_s], "created_at": int(time.time())}
            save_squads(squads, sync=True)
            return True, new_code, f"🛡️ تم إنشاء الفريق {new_code}", squads
        if not clean_code or clean_code not in squads:
            return False, "not_available", "الفريق غير موجود", squads
        sq = squads[clean_code]
        members = [str(m) for m in (sq.get("members") or [])]
        if len(members) >= 5 and uid_s not in members:
            return False, "not_available", "الفريق مكتمل (5 أعضاء)", squads
        for other in squads.values():
            other_m = [str(m) for m in (other.get("members") or [])]
            if uid_s in other_m:
                other["members"] = [m for m in other_m if m != uid_s]
        if uid_s not in members:
            members.append(uid_s)
        sq["members"] = members
        save_squads(squads, sync=True)
        return True, clean_code, f"🛡️ انضممت للفريق {clean_code}", squads


# ==================== الإعدادات ====================
def load_settings():
    global _SETTINGS_CACHE, _SETTINGS_CACHE_AT
    now = time.time()
    with _SETTINGS_LOCK:
        if _SETTINGS_CACHE is not None and now - _SETTINGS_CACHE_AT < 10:
            return dict(_SETTINGS_CACHE)
    data = None
    if supa_on():
        ok, rows = supa("GET", SETTINGS_TABLE,
                        params={"select": "data", "id": "eq.main", "limit": "1"},
                        retries=0, timeout=4)
        if ok and isinstance(rows, list) and rows and isinstance(rows[0].get("data"), dict):
            data = rows[0]["data"]
    if data is None:
        local = read_json(SETTINGS_FILE, {})
        data = local if isinstance(local, dict) else {}
    with _SETTINGS_LOCK:
        _SETTINGS_CACHE = dict(data)
        _SETTINGS_CACHE_AT = time.time()
        return dict(_SETTINGS_CACHE)


def save_settings(d):
    global _SETTINGS_CACHE, _SETTINGS_CACHE_AT
    data = copy.deepcopy(d) if isinstance(d, dict) else {}
    with _SETTINGS_LOCK:
        _SETTINGS_CACHE = dict(data)
        _SETTINGS_CACHE_AT = time.time()
    try:
        write_json(SETTINGS_FILE, data)
        ok_local = True
    except Exception as e:
        print(f"[DB] failed to write settings file: {e}")
        ok_local = False
    if supa_on():
        ok, _ = supa("POST", SETTINGS_TABLE,
                     payload=[{"id": "main", "data": data}], retries=1)
        if not ok:
            _enqueue_supa("POST", SETTINGS_TABLE,
                          payload=[{"id": "main", "data": data}])
            return ok_local
        return True
    return ok_local


# ==================== دفعات Stars ====================
def payment_seen_db(charge_id):
    cid = str(charge_id or "").strip()
    if not cid:
        return False
    if not supa_on():
        return None
    ok, rows = supa("GET", PAYMENTS_TABLE,
                    params={"select": "charge_id", "charge_id": f"eq.{cid}", "limit": "1"},
                    retries=1)
    if not ok or not isinstance(rows, list):
        return None
    return bool(rows)


def mark_payment_db(charge_id, uid="", points=0):
    cid = str(charge_id or "").strip()
    if not cid or not supa_on():
        return False
    ok, _ = supa("POST", PAYMENTS_TABLE, payload=[{
        "charge_id": cid,
        "user_id": str(uid or ""),
        "points": _safe_int(points),
        "created_at": _iso_utc(int(time.time())),
    }], prefer="resolution=ignore-duplicates,return=minimal", retries=1)
    return ok
