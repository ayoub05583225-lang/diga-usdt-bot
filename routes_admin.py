import copy
import hmac
import json
import os
import re
import threading
import time
import urllib.request
import uuid

from config import (
    ADMIN_ID, ADMIN_IDS, BOT_TOKEN, DZD_PER_USDT, FAST_WITHDRAW_FEE_RATE,
    MIN_ADS_FOR_WITHDRAW, MIN_REFS_FOR_WITHDRAW, MIN_WITHDRAW,
    POINTS_PER_USDT, WEBHOOK_SECRET, WITHDRAW_LOCK,
)
from db import (
    audit, load_all_users, load_cloud_user, load_settings, load_withdraws,
    save_settings, save_user, save_withdraw, supa_on, supa_rpc, user_lock,
)
from services import (
    admin_stats, display_user, find_user_by_id_or_username, get_user,
    is_admin_uid, is_payment_seen, log_move, norm_username, seen_payment,
    seen_update, tg_send,
)

STARS_PACKS = {50: 5000, 120: 15000, 250: 40000}
_PAYMENT_LOCK = threading.Lock()
_BROADCAST_LOCK = threading.Lock()
_broadcast_running = False


def _safe_int(val, default=0):
    try:
        return int(val)
    except Exception:
        return default


def _notify_admins(text):
    targets = {str(x) for x in (ADMIN_IDS or ())}
    if ADMIN_ID:
        targets.add(str(ADMIN_ID))
    for aid in targets:
        try:
            tg_send(aid, text)
        except Exception:
            pass


def _parse_points_payload(payload):
    parts = str(payload or "").split(":")
    if len(parts) != 3 or parts[0] != "points":
        return "", 0
    return parts[1], _safe_int(parts[2])


def _process_stars_payment(pay, from_u):
    payload = str(pay.get("invoice_payload") or "")
    charge_id = str(pay.get("telegram_payment_charge_id") or "").strip()
    if not payload.startswith("points:") or not charge_id:
        return "not_ours"
    uid2, pts_val = _parse_points_payload(payload)
    total = _safe_int(pay.get("total_amount"))
    # النقاط لازم تطابق الحزمة المدفوعة فعلاً، والدافع هو صاحب الحساب
    if STARS_PACKS.get(total) != pts_val:
        print(f"[Webhook] pack mismatch total={total} pts={pts_val}")
        return "not_ours"
    if str(pay.get("currency") or "XTR") != "XTR":
        return "not_ours"
    payer_id = str(from_u.get("id") or "")
    if not uid2 or (payer_id and payer_id != uid2):
        print("[Webhook] payer mismatch")
        return "not_ours"
    # قفل واحد للمدفوعات: يمنع نسختين متزامنتين من نفس الدفع
    with _PAYMENT_LOCK:
        if is_payment_seen(charge_id):
            return "already_paid"
        try:
            with user_lock(uid2):
                users = load_all_users()
                buyer = get_user(
                    users, uid2,
                    name=from_u.get("first_name") or "لاعب",
                    create=True,
                    username=norm_username(from_u.get("username")),
                )
                if not buyer:
                    return "failed"
                prev = _safe_int(buyer.get("balance"))
                buyer["balance"] = prev + pts_val
                log_move(buyer, pts_val, "شراء بالنجوم")
                if not save_user(buyer, users):
                    buyer["balance"] = prev
                    return "failed"
                audit(uid2, "stars_paid",
                      {"pts": pts_val, "charge_id": charge_id})
                seen_payment(charge_id, uid=uid2, points=pts_val)
        except Exception as e:
            print(f"[Webhook] stars payment error: {type(e).__name__}: {e}")
            return "failed"
    try:
        tg_send(uid2, f"⭐ وصلتك {pts_val} نقطة، شكرا!")
    except Exception:
        pass
    return "ok"


def handle_webhook(h, headers, raw_body):
    if not WEBHOOK_SECRET:
        h.send_json(503, {"ok": False, "error": "webhook_secret_missing"})
        return
    hdr = headers.get("X-Telegram-Bot-Api-Secret-Token", "")
    if not hmac.compare_digest(str(hdr), str(WEBHOOK_SECRET)):
        h.send_json(403, {"ok": False, "error": "forbidden"})
        return
    try:
        upd = json.loads(raw_body.decode("utf-8") or "{}") if raw_body else {}
    except Exception:
        upd = {}
    if not isinstance(upd, dict):
        upd = {}
    update_id = upd.get("update_id")
    msg = upd.get("message") or {}
    pay = msg.get("successful_payment") or {}
    is_payment_update = bool(pay)
    if not is_payment_update and seen_update(update_id):
        h.send_json(200, {"ok": True, "dedup": True})
        return
    txt = str(msg.get("text") or "").strip()
    chat_id = (msg.get("chat") or {}).get("id")
    from_u = msg.get("from") or {}

    pc = upd.get("pre_checkout_query")
    if pc and pc.get("id") and BOT_TOKEN:
        uid2, pts_val = _parse_points_payload(pc.get("invoice_payload"))
        total = _safe_int(pc.get("total_amount"))
        payer_id = str((pc.get("from") or {}).get("id") or "")
        valid = STARS_PACKS.get(total) == pts_val and \
            (not payer_id or payer_id == uid2)
        try:
            data = json.dumps({
                "pre_checkout_query_id": pc["id"], "ok": bool(valid),
                **({} if valid else {"error_message": "فاتورة غير صالحة"}),
            }).encode("utf-8")
            urllib.request.urlopen(
                urllib.request.Request(
                    f"https://api.telegram.org/bot{BOT_TOKEN}/answerPreCheckoutQuery",
                    data=data, headers={"Content-Type": "application/json"}),
                timeout=8)
        except Exception as e:
            print(f"[Webhook] answerPreCheckoutQuery error: {e}")

    if is_payment_update:
        result = _process_stars_payment(pay, from_u)
        if result == "failed":
            h.send_json(500, {"ok": False,
                              "error": "payment_processing_failed"})
            return
        seen_update(update_id)
        h.send_json(200, {"ok": True})
        return

    if chat_id and str(from_u.get("id") or "") == str(chat_id):
        uname = norm_username(from_u.get("username"))
        if uname:
            users = load_all_users()
            existing = users.get(str(chat_id))
            if existing and existing.get("username") != uname:
                with user_lock(str(chat_id)):
                    existing["username"] = uname
                    save_user(existing, users, sync=False)

    if chat_id and txt.startswith("/start"):
        base = (os.environ.get("RENDER_EXTERNAL_URL")
                or os.environ.get("WEBHOOK_URL") or "").strip().rstrip("/")
        kb = {"inline_keyboard": [[
            {"text": "🚀 فتح DiGa Coin", "web_app": {"url": base + "/"}}]]} \
            if base.startswith("https://") else None
        tg_send(chat_id,
                "مرحباً بك في DiGa Coin 👋\nبوت مهام ونقاط وتجربة تداول مصغّرة على تيليغرام.",
                kb)
    h.send_json(200, {"ok": True})


def _decide_withdraw(h, uid, users, u, body, now_ts, idem_key):
    wid = str(body.get("id") or "").strip()
    decision = str(body.get("decision") or "").strip()
    reason = str(body.get("reason") or body.get("note") or "").strip()[:200]
    if decision not in ("approved", "rejected") or not wid:
        h.fail(u, "invalid_decision")
        return True
    used_rpc = False
    rpc_data = {}
    with WITHDRAW_LOCK:
        items = load_withdraws()
        item = next((w for w in items if str(w.get("id")) == wid), None)
        if not item:
            h.fail(u, "not_found")
            return True
        is_game_order = bool(item.get("game_name")
                             or item.get("kind") == "game_topup")
        if item.get("status") not in (None, "pending", "قيد المراجعة"):
            h.fail(u, "already_decided")
            return True
        if supa_on() and not is_game_order:
            ok_rpc, rpc_res = supa_rpc("decide_withdraw_rpc", {
                "p_withdraw_id": wid, "p_admin_id": uid,
                "p_decision": decision, "p_reason": reason,
            })
            rpc_data = rpc_res if isinstance(rpc_res, dict) else {}
            if not ok_rpc:
                # ما نطيحوش للقرار المحلي: الـ RPC يقدر يكون نجح
                # والرد ضاع، والقرار الثاني يعني استرجاع مزدوج
                _notify_admins(f"⚠️ فشل اتصال RPC قرار سحب: {wid}")
                h.fail(u, "rpc_unavailable")
                return True
            if not rpc_data.get("ok"):
                h.fail(u, rpc_data.get("error") or "rpc_rejected")
                return True
            used_rpc = True
        item["status"] = decision
        item["decided_by"] = uid
        item["decided_at"] = now_ts
        if reason:
            item["note"] = reason
        save_withdraw(item, items)
        owner_id = str(item.get("user_id") or rpc_data.get("user_id") or "")
        amount_val = _safe_int(rpc_data.get("amount")) or _safe_int(item.get("amount"))
        game_desc = f"{item.get('game_name')} - {item.get('package_label') or ''}"
    audit(uid, "withdraw_decide",
          {"id": wid, "decision": decision, "rpc": used_rpc,
           "game": is_game_order})
    if decision == "rejected" and owner_id and amount_val > 0:
        with user_lock(owner_id):
            owner = get_user(users, owner_id, create=False, sync_cloud=False)
            if owner:
                prev_bal = _safe_int(owner.get("balance"))
                if used_rpc:
                    cloud_bal = rpc_data.get("balance")
                    if cloud_bal is None:
                        cloud_owner = load_cloud_user(owner_id)
                        cloud_bal = cloud_owner.get("balance") \
                            if isinstance(cloud_owner, dict) else None
                    if cloud_bal is not None:
                        new_bal = _safe_int(cloud_bal)
                        if new_bal != prev_bal:
                            log_move(owner, new_bal - prev_bal,
                                     "مزامنة استرجاع سحب")
                        owner["balance"] = new_bal
                    # بلا رصيد سحابي ما نزيدوش من عندنا: الـ RPC رجّع أصلاً
                else:
                    owner["balance"] = prev_bal + amount_val
                    log_move(owner, amount_val,
                             "استرجاع شحن مرفوض" if is_game_order
                             else "استرجاع سحب مرفوض")
                save_user(owner, users)
        note_txt = f"\nالسبب: {reason}" if reason else ""
        kind_txt = f"طلب شحن {game_desc}" if is_game_order else "طلب السحب"
        tg_send(owner_id,
                f"❌ تم رفض {kind_txt} ({amount_val:,} نقطة) وإرجاع الرصيد إلى حسابك.{note_txt}")
    elif decision == "approved" and owner_id:
        if is_game_order:
            tg_send(owner_id,
                    f"✅ تمت الموافقة وتنفيذ شحن {game_desc} ({amount_val:,} نقطة).")
        else:
            tg_send(owner_id,
                    f"✅ تمت الموافقة على طلب السحب ({amount_val:,} نقطة).")
    h.reply(u, users, {"message": "تم: " + decision,
                       "admin": admin_stats(users)}, idem_key=idem_key)
    return True


def _request_withdraw(h, uid, users, u, body, now_ts, idem_key):
    if bool(load_settings().get("maintenance")) and not is_admin_uid(uid):
        h.fail(u, "maintenance")
        return True
    method = str(body.get("method") or "").lower()
    wallet = str(body.get("wallet") or "").strip()
    amount = _safe_int(body.get("amount"))
    wallet_ok = bool(re.fullmatch(r"[A-Za-z0-9@._+\-]{4,128}", wallet))
    if method not in ("binance", "ccp") or not wallet_ok \
            or amount < MIN_WITHDRAW:
        h.fail(u, "invalid_amount_or_balance")
        return True
    if _safe_int(u.get("totalAdsWatched")) < MIN_ADS_FOR_WITHDRAW:
        h.fail(u, "ads_requirement_not_met",
               {"requiredAds": MIN_ADS_FOR_WITHDRAW})
        return True
    if _safe_int(u.get("refCount")) < MIN_REFS_FOR_WITHDRAW:
        h.fail(u, "refs_requirement_not_met",
               {"requiredRefs": MIN_REFS_FOR_WITHDRAW})
        return True
    pending = [w for w in load_withdraws()
               if str(w.get("user_id")) == uid
               and w.get("status") in (None, "pending", "قيد المراجعة")
               and w.get("kind") != "game_topup"]
    if pending:
        h.fail(u, "withdraw_pending")
        return True
    fee = int(amount * FAST_WITHDRAW_FEE_RATE) if body.get("fast") else 0
    net_amount = max(0, amount - fee)
    withdraw_id = f"wd_{uuid.uuid4().hex}"
    # بلا مفتاح من العميل نولّدو واحد جديد: المفتاح المشتق من
    # المعاملات كان يمنع أي سحب ثاني بنفس المبلغ للأبد
    idem_rpc = str(idem_key or uuid.uuid4().hex)
    item = {
        "id": withdraw_id, "user_id": uid,
        "user_name": display_user(u, uid),
        "username": u.get("username") or "",
        "method": method, "wallet": wallet, "amount": amount,
        "fee": fee, "fast": bool(fee),
        "usdt_amount": round(net_amount / POINTS_PER_USDT, 3),
        "dzd_amount": round(net_amount / POINTS_PER_USDT * DZD_PER_USDT)
        if method == "ccp" else None,
        "status": "pending", "created_at": now_ts,
    }
    with user_lock(uid):
        prev_bal = _safe_int(u.get("balance"))
        if prev_bal < amount:
            h.fail(u, "invalid_amount_or_balance")
            return True
        prev_ledger = copy.deepcopy(u.get("ledger") or [])
        if supa_on():
            ok_rpc, rpc_res = supa_rpc("request_withdraw_rpc", {
                "p_withdraw_id": withdraw_id, "p_user_id": uid,
                "p_amount": int(amount), "p_method": method,
                "p_address": wallet, "p_idempotency_key": idem_rpc,
            })
            rpc_data = rpc_res if isinstance(rpc_res, dict) else {}
            if not ok_rpc or not rpc_data.get("ok"):
                err_msg = rpc_data.get("error") or "withdraw_rpc_failed"
                _notify_admins(f"withdraw RPC failed: {withdraw_id} | {err_msg}")
                h.fail(u, err_msg)
                return True
            u["balance"] = _safe_int(rpc_data.get("balance"),
                                     max(0, prev_bal - amount))
            log_move(u, -amount, "سحب" + (" سريع" if fee else ""))
            save_user(u, users, sync=False)
            with WITHDRAW_LOCK:
                save_withdraw(item)
        else:
            u["balance"] = prev_bal - amount
            log_move(u, -amount, "سحب" + (" سريع" if fee else ""))
            with WITHDRAW_LOCK:
                saved = save_withdraw(item)
            if not saved or not save_user(u, users):
                u["balance"] = prev_bal
                u["ledger"] = prev_ledger
                item["status"] = "cancelled"
                with WITHDRAW_LOCK:
                    save_withdraw(item)
                save_user(u, users, sync=False)
                h.fail(u, "withdraw_save_failed")
                return True
    audit(uid, "withdraw_request",
          {"id": item["id"], "amount": amount, "fee": fee, "method": method})
    threading.Thread(
        target=_notify_admins,
        args=(f"💸 طلب سحب جديد\n{display_user(u, uid)} · {amount} نقطة · {method}"
              + (" ⚡سريع" if fee else ""),),
        daemon=True).start()
    h.reply(u, users, {"withdraw": item, "message": "تم إرسال السحب ✅"},
            save=False, idem_key=idem_key)
    return True


def handle_admin_post(h, path, body, tg, users, u, idem_key=""):
    uid = str(tg["id"])
    body = body or {}
    now_ts = int(time.time())

    if path == "/api/withdraw":
        return _request_withdraw(h, uid, users, u, body, now_ts, idem_key)

    if not path.startswith("/api/admin/"):
        return False
    if not is_admin_uid(uid):
        h.fail(u, "forbidden")
        return True

    if path == "/api/admin/withdraw-decide":
        return _decide_withdraw(h, uid, users, u, body, now_ts, idem_key)

    if path == "/api/admin/broadcast":
        global _broadcast_running
        text = str(body.get("text") or "").strip()[:500]
        if not text or not BOT_TOKEN:
            h.fail(u, "empty")
            return True
        targets = [str(x) for x in users.keys()]
        max_targets = _safe_int(body.get("max"), 0)
        if max_targets > 0:
            targets = targets[:max_targets]
        if not targets:
            h.fail(u, "no_users")
            return True
        with _BROADCAST_LOCK:
            if _broadcast_running:
                h.fail(u, "broadcast_running")
                return True
            _broadcast_running = True

        def _send_all():
            global _broadcast_running
            try:
                for idx, t in enumerate(targets):
                    try:
                        tg_send(t, text)
                    except Exception:
                        pass
                    if (idx + 1) % 25 == 0:
                        time.sleep(1.0)
            finally:
                with _BROADCAST_LOCK:
                    _broadcast_running = False

        threading.Thread(target=_send_all, daemon=True).start()
        audit(uid, "broadcast", {"queued": len(targets)})
        secs = max(1, len(targets) // 25)
        h.reply(u, users, {
            "message": f"تمت جدولة الإرسال لـ {len(targets)} مستخدم 📣\n(سيستغرق ~{secs} ثانية)",
        }, save=False, idem_key=idem_key)
        return True

    if path == "/api/admin/settings":
        st = load_settings()
        if "announcement" in body:
            st["announcement"] = str(body.get("announcement") or "")[:200]
        if "maintenance" in body:
            st["maintenance"] = bool(body.get("maintenance"))
        if "partnerChannel" in body:
            st["partnerChannel"] = str(
                body.get("partnerChannel") or "").strip().lstrip("@")[:64]
        if not save_settings(st):
            h.fail(u, "save_failed")
            return True
        audit(uid, "settings", st)
        h.reply(u, users, {"message": "تم الحفظ ✅",
                           "announcement": st.get("announcement", ""),
                           "maintenance": bool(st.get("maintenance")),
                           "partnerChannel": st.get("partnerChannel", "")},
                save=False, idem_key=idem_key)
        return True

    if path == "/api/admin/backup":
        audit(uid, "backup", {"users": len(users)})
        h.send_json(200, {
            "ok": True, "exportedAt": now_ts,
            "backup": {
                k: {"name": v.get("name"), "username": v.get("username"),
                    "balance": _safe_int(v.get("balance")),
                    "banned": bool(v.get("banned"))}
                for k, v in users.items() if isinstance(v, dict)
            },
        })
        return True

    if path == "/api/admin/ban":
        to_uid, target = find_user_by_id_or_username(
            users, str(body.get("to") or ""))
        to_uid = str(to_uid or "")
        if not target or not to_uid:
            h.fail(u, "not_found")
            return True
        if to_uid == uid or is_admin_uid(to_uid):
            h.fail(u, "forbidden")
            return True
        reason = str(body.get("reason") or "").strip()[:160]
        with user_lock(to_uid):
            target["banned"] = not bool(target.get("banned"))
            target["bannedAt"] = now_ts if target["banned"] else 0
            if target["banned"] and reason:
                target["banReason"] = reason
            elif not target["banned"]:
                target.pop("banReason", None)
            banned_now = target["banned"]
            save_user(target, users)
        audit(uid, "ban", {"to": to_uid, "banned": banned_now,
                           "reason": reason})
        h.reply(u, users, {
            "message": ("🚫 حظر " if banned_now else "✅ رفع الحظر عن ")
            + display_user(target, to_uid),
        }, save=False, idem_key=idem_key)
        return True

    return False
