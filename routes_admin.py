import hmac
import json
import os
import threading
import time
import urllib.request
import uuid

from config import (
    ADMIN_ID,
    BOT_TOKEN,
    DZD_PER_USDT,
    MIN_ADS_FOR_WITHDRAW,
    MIN_REFS_FOR_WITHDRAW,
    MIN_WITHDRAW,
    POINTS_PER_USDT,
    WEBHOOK_SECRET,
    WITHDRAW_LOCK,
    WITHDRAWS_FILE,
)
from db import (
    load_cloud_user,
    load_settings,
    load_withdraws,
    save_settings,
    save_user,
    save_withdraw,
    supa_on,
    supa_rpc,
    user_lock,
    write_json,
)
from services import (
    admin_stats,
    audit,
    display_user,
    find_user_by_id_or_username,
    get_user,
    is_admin_uid,
    log_move,
    norm_username,
    seen_payment,
    seen_update,
    tg_send,
)


def handle_webhook(h, headers, raw_body):
    if WEBHOOK_SECRET:
        hdr = headers.get("X-Telegram-Bot-Api-Secret-Token", "")
        if not hmac.compare_digest(hdr, WEBHOOK_SECRET):
            h.send_json(403, {"ok": False, "error": "forbidden"})
            return
    try:
        upd = json.loads(raw_body.decode() or "{}") if raw_body else {}
    except Exception:
        upd = {}
    if seen_update(upd.get("update_id")):
        h.send_json(200, {"ok": True, "dedup": True})
        return
    msg = upd.get("message") or {}
    txt = str(msg.get("text") or "").strip()
    chat_id = (msg.get("chat") or {}).get("id")
    from_u = msg.get("from") or {}
    if chat_id:
        from db import load_all_users
        users = load_all_users()
        existing = users.get(str(chat_id))
        uname = norm_username(from_u.get("username"))
        if existing and uname and existing.get("username") != uname:
            with user_lock(chat_id):
                u_cur = get_user(users, str(chat_id), from_u.get("first_name") or "لاعب", create=False, username=uname)
                if u_cur:
                    u_cur["username"] = uname
                    save_user(u_cur, users)
    if chat_id and txt.startswith("/start"):
        base = (os.environ.get("RENDER_EXTERNAL_URL") or os.environ.get("WEBHOOK_URL") or "").strip().rstrip("/")
        kb = {"inline_keyboard": [[{"text": "🚀 فتح DiGa Coin", "web_app": {"url": base + "/"}}]]} if base else None
        tg_send(chat_id, "مرحباً بك في DiGa Coin 👋\nبوت مهام ونقاط وتجربة تداول مصغّرة على تيليغرام.", kb)
    pc = upd.get("pre_checkout_query")
    if pc and BOT_TOKEN:
        try:
            data = json.dumps({"pre_checkout_query_id": pc["id"], "ok": True}).encode()
            urllib.request.urlopen(
                urllib.request.Request(
                    f"https://api.telegram.org/bot{BOT_TOKEN}/answerPreCheckoutQuery",
                    data=data,
                    headers={"Content-Type": "application/json"},
                ),
                timeout=8,
            )
        except Exception:
            pass
    pay = msg.get("successful_payment") or {}
    payload = str(pay.get("invoice_payload") or "")
    charge_id = pay.get("telegram_payment_charge_id")
    if payload.startswith("points:") and not seen_payment(charge_id):
        try:
            _, uid2, pts = payload.split(":")
            pts = int(pts)
            if 0 < pts <= 1000000:
                with user_lock(uid2):
                    from db import load_all_users
                    users = load_all_users()
                    buyer = get_user(users, uid2, create=False)
                    if buyer:
                        buyer["balance"] = int(buyer.get("balance") or 0) + pts
                        log_move(buyer, pts, "شراء بالنجوم")
                        save_user(buyer, users)
                        audit(uid2, "stars_paid", {"pts": pts, "charge_id": charge_id})
                tg_send(uid2, f"⭐ وصلتك {pts} نقطة، شكرا!")
        except Exception:
            pass
    h.send_json(200, {"ok": True})


def handle_admin_post(h, path, body, tg, users, u, idem_key=""):
    uid = tg["id"]

    if path == "/api/admin/withdraw-decide":
        if not is_admin_uid(uid):
            h.fail(u, "forbidden")
            return True
        wid = str(body.get("id") or "")
        decision = str(body.get("decision") or "")
        reason = str(body.get("reason") or "")
        if decision not in ("approved", "rejected"):
            h.fail(u, "invalid_decision")
            return True

        used_rpc = False
        rpc_data = {}
        owner_id = ""
        amount_val = 0
        if supa_on():
            ok_rpc, rpc_res = supa_rpc("decide_withdraw_rpc", {
                "p_withdraw_id": wid,
                "p_admin_id": str(uid),
                "p_decision": decision,
                "p_reason": reason,
            })
            rpc_data = rpc_res if isinstance(rpc_res, dict) else {}
            if ok_rpc:
                used_rpc = True
                if not rpc_data.get("ok"):
                    err_msg = rpc_data.get("error") or "rpc_rejected"
                    tg_send(ADMIN_ID, f"⚠️ رفض/خطأ RPC قرار سحب: {wid} | {err_msg}")
                    h.fail(u, err_msg)
                    return True
                amount_val = int(rpc_data.get("amount") or 0)
            else:
                tg_send(ADMIN_ID, f"⚠️ فشل اتصال RPC قرار سحب: {wid}")

        with WITHDRAW_LOCK:
            items = load_withdraws()
            item = next((w for w in items if str(w.get("id")) == wid), None)
            if not used_rpc:
                if not item:
                    h.fail(u, "not_found")
                    return True
                if item.get("status") not in (None, "pending", "قيد المراجعة"):
                    h.fail(u, "already_decided")
                    return True
                item["status"] = decision
                save_withdraw(item, items)
            elif item:
                item["status"] = decision
                items_sorted = [item] + [x for x in items if str(x.get("id")) != wid]
                write_json(WITHDRAWS_FILE, items_sorted[:2000])
            owner_id = str((item or {}).get("user_id") or rpc_data.get("user_id") or "")
            if not amount_val:
                amount_val = int((item or {}).get("amount") or 0)

        audit(uid, "withdraw_decide", {"id": wid, "decision": decision, "rpc": used_rpc})
        if decision == "rejected" and owner_id:
            with user_lock(owner_id):
                owner = get_user(users, owner_id, create=False)
                if owner:
                    prev_bal = int(owner.get("balance") or 0)
                    if not used_rpc:
                        owner["balance"] = prev_bal + amount_val
                        log_move(owner, amount_val, "استرجاع سحب مرفوض")
                    else:
                        cloud_bal = rpc_data.get("balance")
                        if cloud_bal is None:
                            cloud_owner = load_cloud_user(owner_id)
                            cloud_bal = cloud_owner.get("balance") if isinstance(cloud_owner, dict) else None
                        if cloud_bal is not None:
                            new_bal = int(cloud_bal)
                            if new_bal != prev_bal:
                                log_move(owner, new_bal - prev_bal, "مزامنة استرجاع سحب")
                            owner["balance"] = new_bal
                        else:
                            owner["balance"] = prev_bal + amount_val
                            log_move(owner, amount_val, "استرجاع سحب مرفوض")
                    save_user(owner, users)
            tg_send(owner_id, f"❌ تم رفض طلب السحب ({amount_val} نقطة) وإرجاع الرصيد إلى حسابك.")
        elif decision == "approved" and owner_id:
            tg_send(owner_id, f"✅ تمت الموافقة على طلب السحب ({amount_val} نقطة).")
        h.reply(u, users, {"message": "تم: " + decision, "admin": admin_stats(users)})
        return True

    if path == "/api/admin/broadcast":
        if not is_admin_uid(uid):
            h.fail(u, "forbidden")
            return True
        text = str(body.get("text") or "").strip()[:500]
        if not text or not BOT_TOKEN:
            h.fail(u, "empty")
            return True
        targets = list(users.keys())[:500]

        def _send_all():
            for idx, t in enumerate(targets):
                tg_send(t, text)
                if (idx + 1) % 25 == 0:
                    time.sleep(1.0)

        threading.Thread(target=_send_all, daemon=True).start()
        audit(uid, "broadcast", {"queued": len(targets)})
        h.reply(u, users, {"message": f"تمت جدولة الإرسال لـ {len(targets)} مستخدم 📣"})
        return True

    if path == "/api/admin/settings":
        if not is_admin_uid(uid):
            h.fail(u, "forbidden")
            return True
        st = load_settings()
        if "announcement" in body:
            st["announcement"] = str(body.get("announcement") or "")[:200]
        if "maintenance" in body:
            st["maintenance"] = bool(body.get("maintenance"))
        save_settings(st)
        audit(uid, "settings", st)
        h.reply(u, users, {"message": "تم الحفظ ✅", "announcement": st.get("announcement", "")})
        return True

    if path == "/api/admin/backup":
        if not is_admin_uid(uid):
            h.fail(u, "forbidden")
            return True
        h.send_json(200, {"ok": True, "backup": {k: {"name": v.get("name"), "username": v.get("username"), "balance": v.get("balance")} for k, v in users.items()}})
        return True

    if path == "/api/admin/ban":
        if not is_admin_uid(uid):
            h.fail(u, "forbidden")
            return True
        to_uid, target = find_user_by_id_or_username(users, str(body.get("to") or ""))
        if not target or not to_uid:
            h.fail(u, "not_found")
            return True
        target["banned"] = not target.get("banned")
        save_user(target, users)
        audit(uid, "ban", {"to": to_uid, "banned": target["banned"]})
        h.reply(u, users, {"message": ("🚫 حظر " if target["banned"] else "✅ رفع الحظر عن ") + display_user(target, to_uid)})
        return True

    if path == "/api/withdraw":
        method = str(body.get("method") or "").lower()
        wallet = str(body.get("wallet") or "").strip()
        try:
            amount = int(body.get("amount") or 0)
        except Exception:
            amount = 0
        if method not in ("binance", "ccp") or len(wallet) < 4 or amount < MIN_WITHDRAW or u["balance"] < amount:
            h.fail(u, "invalid_amount_or_balance")
            return True
        if int(u.get("totalAdsWatched") or 0) < MIN_ADS_FOR_WITHDRAW:
            h.fail(u, "ads_requirement_not_met")
            return True
        if int(u.get("refCount") or 0) < MIN_REFS_FOR_WITHDRAW:
            h.fail(u, "refs_requirement_not_met")
            return True
        fee = int(amount * 0.02) if body.get("fast") else 0
        net_amount = max(0, amount - fee)
        withdraw_id = f"wd_{uuid.uuid4().hex}"
        idem_rpc = idem_key or f"{uid}:{method}:{wallet}:{amount}:{int(time.time()) // 30}"
        item = {
            "id": withdraw_id,
            "user_id": uid,
            "user_name": display_user(u, str(uid)),
            "username": u.get("username") or "",
            "method": method,
            "wallet": wallet,
            "amount": amount,
            "fee": fee,
            "fast": bool(fee),
            "usdt_amount": round(net_amount / POINTS_PER_USDT, 3),
            "dzd_amount": round(net_amount / POINTS_PER_USDT * DZD_PER_USDT) if method == "ccp" else None,
            "status": "pending",
            "created_at": int(time.time()),
        }

        if supa_on():
            ok_rpc, rpc_res = supa_rpc("request_withdraw_rpc", {
                "p_withdraw_id": withdraw_id,
                "p_user_id": str(uid),
                "p_amount": int(amount),
                "p_method": method,
                "p_address": wallet,
                "p_idempotency_key": str(idem_rpc),
            })
            rpc_data = rpc_res if isinstance(rpc_res, dict) else {}
            if not ok_rpc or not rpc_data.get("ok"):
                err_msg = rpc_data.get("error") or "withdraw_rpc_failed"
                tg_send(ADMIN_ID, f"withdraw RPC failed: {withdraw_id} | {err_msg}")
                h.fail(u, err_msg)
                return True

            new_bal = rpc_data.get("balance")
            if new_bal is not None:
                u["balance"] = int(new_bal)
            else:
                u["balance"] = max(0, int(u["balance"]) - amount)
            log_move(u, -amount, "سحب" + (" سريع" if fee else ""))
            save_withdraw(item)
        else:
            prev_bal = int(u["balance"])
            u["balance"] = prev_bal - amount
            log_move(u, -amount, "سحب" + (" سريع" if fee else ""))
            if not save_withdraw(item):
                u["balance"] = prev_bal
                if u.get("ledger"):
                    u["ledger"].pop(0)
                save_user(u, users)
                h.fail(u, "withdraw_save_failed")
                return True

        audit(uid, "withdraw_request", {"id": item["id"], "amount": amount, "method": method})
        if ADMIN_ID and BOT_TOKEN:
            threading.Thread(
                target=tg_send,
                args=(ADMIN_ID, f"💸 طلب سحب جديد\n{display_user(u, str(uid))} · {amount} نقطة · {method}" + (" ⚡سريع" if fee else "")),
                daemon=True,
            ).start()
        h.reply(u, users, {"withdraw": item, "message": "تم إرسال السحب ✅"}, idem_key=idem_key)
        return True

    return False
