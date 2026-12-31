import copy
import json
import os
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


def _safe_int(val, default=0):
    try:
        return int(val)
    except Exception:
        return default


def _iso_utc(ts):
    val = _safe_int(ts, int(time.time()))
    if val < 0:
        val = int(time.time())
    return datetime.fromtimestamp(val, tz=timezone.utc).isoformat()


def supa_on():
    return bool(SUPABASE_URL and SUPABASE_KEY)


def supa(
    method,
    path,
    payload=None,
    params=None,
    prefer="resolution=merge-duplicates,return=representation",
    retries=2,
):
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
    body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    for attempt in range(retries + 1):
        req = urllib.request.Request(
            f"{SUPABASE_URL}/rest/v1/{path}{q}",
            data=body_bytes,
            headers=headers,
            method=method,
        )
        try:
            with urllib.request.urlopen(req, timeout=8) as r:
                raw = r.read().decode("utf-8")
                return True, json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            print(f"[Supabase] HTTP {e.code} on {method} {path}")
            if 400 <= e.code < 500 and e.code != 429:
                return False, None
        except Exception as e:
            print(f"[Supabase] {type(e).__name__}: {e}")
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
            json.dump(d, f, ensure_ascii=False, indent=2)
        os.replace(tmp, p)
    except Exception:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except Exception:
            pass
        raise


def user_lock(uid):
    uid_s = str(uid)
    with DB_LOCK:
        if len(_USER_LOCKS) > 10000:
            _USER_LOCKS.clear()
        lk = _USER_LOCKS.get(uid_s)
        if lk is None:
            lk = _USER_LOCKS[uid_s] = threading.RLock()
        return lk


def merge_user_dict(old, new):
    old_ts = float(old.get("_updated_at") or old.get("lastSeen") or 0)
    new_ts = float(new.get("_updated_at") or new.get("lastSeen") or 0)
    if old_ts > new_ts:
        merged = dict(new)
        merged.update(old)
    else:
        merged = dict(old)
        merged.update(new)
    if "banned" in old or "banned" in new:
        merged["banned"] = bool(new.get("banned") if new_ts >= old_ts else old.get("banned"))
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
        return _load_all_users_locked(force=force)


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
    global _USERS_CACHE, _USERS_CACHE_AT
    uid = str((u or {}).get("user_id") or "")
    if not uid:
        return False
    u["_updated_at"] = round(time.time(), 3)
    with DB_LOCK:
        base = dict(_load_all_users_locked())
        if isinstance(users, dict):
            for k, v in users.items():
                if isinstance(v, dict):
                    base[str(k)] = v
        base[uid] = u
        _USERS_CACHE = base
        _USERS_CACHE_AT = time.time()
        try:
            write_json(DB_FILE, base)
        except Exception as e:
            print(f"[DB] failed to write users file: {e}")
            return False
        snap = copy.deepcopy(u)
    if supa_on():
        ok, _ = supa("POST", USERS_TABLE, payload=[{"user_id": uid, "data": snap}])
        if not ok:
            print(f"[Supabase] failed to persist user {uid} (kept local)")
    return True


def _push_audit_supabase(entry):
    payload = {
        "uid": str(entry["uid"]),
        "action": str(entry["action"]),
        "meta": entry.get("meta") or {},
        "created_at": _iso_utc(entry["at"]),
    }
    supa("POST", AUDIT_TABLE, payload=payload, prefer="return=minimal")


def audit(uid, action, meta=None):
    entry = {"at": int(time.time()), "uid": str(uid), "action": str(action), "meta": meta or {}}
    try:
        with DB_LOCK:
            items = read_json(AUDIT_FILE, [])
            if not isinstance(items, list):
                items = []
            items.insert(0, entry)
            write_json(AUDIT_FILE, items[:1000])
    except Exception:
        pass
    if supa_on():
        threading.Thread(target=_push_audit_supabase, args=(entry,), daemon=True).start()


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
        ok, rows = supa("GET", WITHDRAWS_TABLE, params={"select": "id,data", "order": "created_at.desc", "limit": "500"})
        if not ok or not isinstance(rows, list):
            _WITHDRAWS_CACHE = local
            _WITHDRAWS_CACHE_AT = now
            return copy.deepcopy(local)
        out, seen = [], set()
        for r in rows:
            item = r.get("data")
            if isinstance(item, dict) and str(item.get("id")) not in seen:
                seen.add(str(item.get("id")))
                out.append(item)
        for item in local:
            if str(item.get("id")) not in seen:
                out.append(item)
        _WITHDRAWS_CACHE = out
        _WITHDRAWS_CACHE_AT = now
        return copy.deepcopy(out)


def save_withdraw(item, items=None):
    global _WITHDRAWS_CACHE, _WITHDRAWS_CACHE_AT
    if not isinstance(item, dict) or not item.get("id"):
        return False
    with WITHDRAW_LOCK:
        base = read_json(WITHDRAWS_FILE, [])
        if not isinstance(base, list):
            base = []
        if isinstance(items, list):
            existing_ids = {str(z.get("id")) for z in base if isinstance(z, dict)}
            for x in items:
                if isinstance(x, dict) and str(x.get("id")) not in existing_ids:
                    base.append(x)
                    existing_ids.add(str(x.get("id")))
        base = [x for x in base if isinstance(x, dict) and str(x.get("id")) != str(item.get("id"))]
        base.insert(0, item)
        trimmed = base[:2000]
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
        ok, rows = supa("GET", DUO_TABLE, params={"select": "duo_key,data", "limit": "2000"})
        if ok and isinstance(rows, list):
            for r in rows:
                k = str(r.get("duo_key") or "")
                d = r.get("data")
                if k and isinstance(d, dict):
                    merged[k] = d
    DUO_CHESTS = merged
    _DUO_CACHE_AT = now
    return DUO_CHESTS


def load_duo_chests(force=False):
    with DUO_LOCK:
        return _load_duo_chests_locked(force=force)


def save_duo_chest(key, ch):
    global _DUO_CACHE_AT
    ok_local = True
    snap = None
    with DUO_LOCK:
        chests = _load_duo_chests_locked()
        chests[key] = ch
        _DUO_CACHE_AT = time.time()
        try:
            write_json(DUO_FILE, chests)
        except Exception:
            ok_local = False
        snap = copy.deepcopy(ch)
    if supa_on() and snap is not None:
        ok_supa, _ = supa("POST", DUO_TABLE, [{"duo_key": key, "data": snap}])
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
            result = dict(active[0])
        elif candidates:
            candidates.sort(key=lambda c: _safe_int(c.get("created_at")), reverse=True)
            result = dict(candidates[0])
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
    if not ch:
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
            "id": ch["id"],
            "a_id": ch["a_id"],
            "b_id": ch["b_id"],
            "status": ch["status"],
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
            "can_claim": ch["status"] == "ready" and uid not in claimed_by,
        }
    }


def load_settings():
    d = read_json(SETTINGS_FILE, {})
    return d if isinstance(d, dict) else {}


def save_settings(d):
    try:
        write_json(SETTINGS_FILE, d)
    except Exception:
        pass
