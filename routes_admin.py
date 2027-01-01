import copy
import hmac
import json
import os
import threading
import time
import urllib.request
import uuid

from config import (
    ADMIN_ID,
    ADMIN_IDS,
    BOT_TOKEN,
    DZD_PER_USDT,
    FAST_WITHDRAW_FEE_RATE,
    MIN_ADS_FOR_WITHDRAW,
    MIN_REFS_FOR_WITHDRAW,
    MIN_WITHDRAW,
    POINTS_PER_USDT,
    WEBHOOK_SECRET,
    WITHDRAW_LOCK,
    WITHDRAWS_FILE,
)
from db import (
    load_all_users,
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
    is_payment_seen,
    log_move,
    norm_username,
    seen_payment,
    seen_update,
    tg_send,
)


def _safe_int(val, default=0):
    try:
        return int(val)
    except Exception:
        return default


def _notify_admins(text):
    targets = set(ADMIN_IDS or ())
    if ADMIN_ID:
        targets.add(str(ADMIN_ID))
    for aid in targets:
        try:
            tg_send(aid, text)
        except Exception:
            pass


# ==================== معالجة الدفع (retry-safe) ====================
def _process_stars_payment(pay, msg, from_u):
    """
    ✅ معالجة دفع Telegram Stars بطريقة آمنة من التكرار وفقدان الأموال.
    
    النتائج:
    - "not_ours" : ليس دفعتنا (لنعالجه كـ ok)
    - "already_paid" : سبق معالجته
    - "ok" : تم بنجاح
    - "failed" : فشل - يجب إرجاع 500 ليعيد Telegram المحاولة
    """
    payload = str(pay.get("invoice_payload") or "")
    charge_id = str(pay.get("telegram_payment_charge_id") or "").strip()

    if not payload.startswith("points:"):
        return "not_ours"
    if not charge_id:
        return "not_ours"

    # ✅ التحقق من المعالجة السابقة (بدون تعليم!)
    if is_payment_seen(charge_id):
        return "already_paid"

    parts = payload.split(":")
    if len(parts) != 3:
        print(f"[Webhook] invalid payload format: {payload}")
        return "not_ours"

    _, uid2, pts = parts
    pts_val = _safe_int(pts)
    if not (0 < pts_val <= 1000000):
        print(f"[Webhook] invalid points value: {pts_val}")
        return "not_ours"

    try:
        with user_lock(uid2):
            users = load_all_users()
            # ✅ إنشاء المستخدم تلقائياً إذا لم يكن موجوداً (هو دفع!)
            buyer = get_user(
                users,
                uid2,
                name=from_u.get("first_name") or "لاعب",
                create=True,
                username=norm_username(from_u.get("username")),
            )
            if not buyer:
                print(f"[Webhook] failed to create buyer {uid2}")
                return "failed"

            buyer["balance"] = _safe_int(buyer.get("balance")) + pts_val
            log_move(buyer, pts_val, "شراء بالنجوم")

            if not save_user(buyer, users):
                print(f"[Webhook] failed to save buyer {uid2}")
                return "failed"

            audit(uid2, "stars_paid", {"pts": pts_val, "charge_id": charge_id})
            # ✅ الآن فقط نعلّم الدفع كـ "تم" (بعد النجاح!)
            seen_payment(charge_id)

        # إشعار المستخدم (لا نُفشل الدفع إذا فشل الإشعار)
        try:
            tg_send(uid2, f"⭐ وصلتك {pts_val} نقطة، شكرا!")
        except Exception as e:
            print(f"[Webhook] notify failed: {e}")

        return "ok"

    except Exception as e:
        print(f"[Webhook] stars payment error: {type(e).__name__}: {e}")
        return "failed"


def handle_webhook(h, headers, raw_body):
    if not WEBHOOK_SECRET:
        h.send_json(503, {"ok": False, "error": "webhook_secret_missing"})
        return
    hdr = headers.get("X-Telegram-Bot-Api-Secret-Token", "")
    if not hmac.compare_digest(hdr, WEBHOOK_SECRET):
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

    # ✅ للمدفوعات: لا نستخدم seen_update (نستخدم charge_id بدلاً منه)
    # ✅ لغير المدفوعات: dedup بـ update_id (كما هو)
    if not is_payment_update and seen_update(update_id):
        h.send_json(200, {"ok": True, "dedup": True})
        return

    txt = str(msg.get("text") or "").strip()
    chat_id = (msg.get("chat") or {}).get("id")
    from_u = msg.get("from") or {}

    # تحديث اسم المستخدم
    if chat_id:
        uid_str = str(chat_id)
        uname = norm_username(from_u.get("username"))
        if uname:
            users = load_all_users()
            existing = users.get(uid_str)
            if existing and existing.get("username") != uname:
                with user_lock(uid_str):
                    u_cur = get_user(users, uid_str, from_u.get("first_name") or "لاعب", create=False, username=uname)
                    if u_cur:
                        u_cur["username"] = uname
                        save_user(u_cur, users)

    # /start
    if chat_id and txt.startswith("/start"):
        base = (os.environ.get("RENDER_EXTERNAL_URL") or os.environ.get("WEBHOOK_URL") or "").strip().rstrip("/")
        kb = {"inline_keyboard": [[{"text": "🚀 فتح DiGa Coin", "web_app": {"url": base + "/"}}]]} if base.startswith("https://") else None
        tg_send(chat_id, "مرحباً بك في DiGa Coin 👋\nبوت مهام ونقاط وتجربة تداول مصغّرة على تيليغرام.", kb)

    # pre_checkout_query
    pc = upd.get("pre_checkout_query")
    if pc and pc.get("id") and BOT_TOKEN:
        # ✅ تحقق من صحة الفاتورة قبل الموافقة
        inv_payload = str(pc.get("invoice_payload") or "")
        total_amount = _safe_int(pc.get("total_amount"))
        valid = (
            inv_payload.startswith("points:")
            and total_amount in (50, 120, 250)  # حسب الحزم في routes_core
        )
        try:
            data = json.dumps({
                "pre_checkout_query_id": pc["id"],
                "ok": bool(valid),
                **({} if valid else {"error_message": "فاتورة غير صالحة"}),
            }).encode("utf-8")
            urllib.request.urlopen(
                urllib.request.Request(
                    f"https://api.telegram.org/bot{BOT_TOKEN}/answerPreCheckoutQuery",
                    data=data,
                    headers={"Content-Type": "application/json"},
                ),
                timeout=8,
            )
        except Exception as e:
            print(f"[Webhook] answerPreCheckoutQuery error: {e}")

    # successful_payment (معالج بطريقة retry-safe)
    if is_payment_update:
        result = _process_stars_payment(pay, msg, from_u)
        if result == "failed":
            # ✅ إرجاع 500 حتى يعيد Telegram المحاولة
            h.send_json(500, {"ok": False, "error": "payment_processing_failed"})
            return
        # نجاح أو "already_paid" - نعلّم update_id لمنع تكرار
        seen_update(update_id)

    h.send_json(200, {"ok": True})


def handle_admin_post(h, path, body, tg, users, u, idem_key=""):
    uid = str(tg["id"])
    now_ts = int(time.time())

    if path == "/api/admin/withdraw-decide":
        if not is_admin_uid(uid):
            h.fail(u, "forbidden")
            return True
        wid = str(body.get("id") or "").strip()
        decision = str(body.get("decision") or "").strip()
        reason = str(body.get("reason") or body.get("note") or "").strip()[:200]
        if decision not in ("approved", "rejected") or not wid:
            h.fail(u, "invalid_decision")
            return True

        used_rpc = False
        rpc_data = {}
        owner_id = ""
        amount_val = 0
        is_game_order = False
        game_desc = ""

        with WITHDRAW_LOCK:
            items = load_withdraws()
            item = next((w for w in items if str(w.get("id")) == wid), None)
            is_game_order = bool((item or {}).get("game_name") or (item or {}).get("kind") == "game_topup")
            if is_game_order:
                game_desc = f"{item.get('game_name')} - {item.get('package_label') or ''}"

            if supa_on() and not is_game_order:
                ok_rpc, rpc_res = supa_rpc("decide_withdraw_rpc", {
                    "p_withdraw_id": wid,
                    "p_admin_id": uid,
                    "p_decision": decision,
                    "p_reason": reason,
                })
                rpc_data = rpc_res if isinstance(rpc_res, dict) else {}
                if ok_rpc:
                    used_rpc = True
                    if not rpc_data.get("ok"):
                        err_msg = rpc_data.get("error") or "rpc_rejected"
                        _notify_admins(f"⚠️ رفض/خطأ RPC قرار سحب: {wid} | {err_msg}")
                        h.fail(u, err_msg)
                        return True
                    amount_val = _safe_int(rpc_data.get("amount"))
                else:
                    _notify_admins(f"⚠️ فشل اتصال RPC قرار سحب: {wid}")

            if not used_rpc:
                if not item:
                    h.fail(u, "not_found")
                    return True
                if item.get("status") not in (None, "pending", "قيد المراجعة"):
                    h.fail(u, "already_decided")
                    return True
                item["status"] = decision
                item["decided_by"] = uid
                item["decided_at"] = now_ts
                if reason:
                    item["note"] = reason
                save_withdraw(item, items)
            elif item:
                item["status"] = decision
                item["decided_by"] = uid
                item["decided_at"] = now_ts
                if reason:
                    item["note"] = reason
                items_sorted = [item] + [x for x in items if str(x.get("id")) != wid]
                write_json(WITHDRAWS_FILE, items_sorted)

            owner_id = str((item or {}).get("user_id") or rpc_data.get("user_id") or "")
            if not amount_val:
                amount_val = _safe_int((item or {}).get("amount"))

        audit(uid, "withdraw_decide", {"id": wid, "decision": decision, "rpc": used_rpc, "game": is_game_order})

        if decision == "rejected" and owner_id:
            with user_lock(owner_id):
                owner = get_user(users, owner_id, create=False)
                if owner:
                    prev_bal = _safe_int(owner.get("balance"))
                    if not used_rpc:
                        owner["balance"] = prev_bal + amount_val
                        log_move(owner, amount_val, "استرجاع شحن مرفوض" if is_game_order else "استرجاع سحب مرفوض")
                    else:
                        cloud_bal = rpc_data.get("balance")
                        if cloud_bal is None:
                            cloud_owner = load_cloud_user(owner_id)
                            cloud_bal = cloud_owner.get("balance") if isinstance(cloud_owner, dict) else None
                        if cloud_bal is not None:
                            new_bal = _safe_int(cloud_bal)
                            if new_bal != prev_bal:
                                log_move(owner, new_bal - prev_bal, "مزامنة استرجاع سحب")
                            owner["balance"] = new_bal
                        else:
                            owner["balance"] = prev_bal + amount_val
                            log_move(owner, amount_val, "استرجاع سحب مرفوض")
                    save_user(owner, users)
            note_txt = f"\nالسبب: {reason}" if reason else ""
            if is_game_order:
                tg_send(owner_id, f"❌ تم رفض طلب شحن {game_desc} ({amount_val:,} نقطة) وإرجاع الرصيد إلى حسابك.{note_txt}")
            else:
                tg_send(owner_id, f"❌ تم رفض طلب السحب ({amount_val:,} نقطة) وإرجاع الرصيد إلى حسابك.{note_txt}")
        elif decision == "approved" and owner_id:
            if is_game_order:
                tg_send(owner_id, f"✅ تمت الموافقة وتنفيذ شحن {game_desc} ({amount_val:,} نقطة).")
            else:
                tg_send(owner_id, f"✅ تمت الموافقة على طلب السحب ({amount_val:,} نقطة).")

        h.reply(u, users, {"message": "تم: " + decision, "admin": admin_stats(users)}, idem_key=idem_key)
        return True

    if path == "/api/admin/broadcast":
        if not is_admin_uid(uid):
            h.fail(u, "forbidden")
            return True
        text = str(body.get("text") or "").strip()[:500]
        if not text or not BOT_TOKEN:
            h.fail(u, "empty")
            return True

        # ✅ الإصلاح: أرسل للجميع (ليس أول 500 فقط)
        # يمكن تمرير max في body لتحديد عدد المستلمين (للاختبار)
        targets = list(users.keys())
        max_targets = _safe_int(body.get("max"), 0)
        if max_targets > 0:
            targets = targets[:max_targets]

        if not targets:
            h.fail(u, "no_users")
            return True

        def _send_all():
            # 25 رسالة/ثانية (آمن لحد Telegram 30/ثانية)
            for idx, t in enumerate(targets):
                try:
                    tg_send(t, text)
                except Exception:
                    pass
                if (idx + 1) % 25 == 0:
                    time.sleep(1.0)

        threading.Thread(target=_send_all, daemon=True).start()
        audit(uid, "broadcast", {"queued": len(targets)})
        h.reply(u, users, {
            "message": f"تمت جدولة الإرسال لـ {len(targets)} مستخدم 📣\n(سيستغرق ~{max(1, len(targets) // 25)} دقيقة)",
        }, idem_key=idem_key)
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
        h.reply(u, users, {"message": "تم الحفظ ✅", "announcement": st.get("announcement", "")}, idem_key=idem_key)
        return True

    if path == "/api/admin/backup":
        if not is_admin_uid(uid):
            h.fail(u, "forbidden")
            return True
        h.send_json(200, {
            "ok": True,
            "exportedAt": now_ts,
            "backup": {
                k: {
                    "name": v.get("name"),
                    "username": v.get("username"),
                    "balance": _safe_int(v.get("balance")),
                    "banned": bool(v.get("banned")),
                }
                for k, v in users.items()
            },
        })
        return True

    if path == "/api/admin/ban":
        if not is_admin_uid(uid):
            h.fail(u, "forbidden")
            return True
        to_uid, target = find_user_by_id_or_username(users, str(body.get("to") or ""))
        if not target or not to_uid:
            h.fail(u, "not_found")
            return True
        reason = str(body.get("reason") or "").strip()[:160]
        with user_lock(to_uid):
            target["banned"] = not bool(target.get("banned"))
            target["bannedAt"] = now_ts if target["banned"] else 0
            if target["banned"] and reason:
                target["banReason"] = reason
            elif not target["banned"]:
                target.pop("banReason", None)
            save_user(target, users)
        audit(uid, "ban", {"to": to_uid, "banned": target["banned"], "reason": reason})
        h.reply(
            u,
            users,
            {"message": ("🚫 حظر " if target["banned"] else "✅ رفع الحظر عن ") + display_user(target, to_uid)},
            idem_key=idem_key,
        )
        return True

    if path == "/api/withdraw":
        if bool(load_settings().get("maintenance")) and not is_admin_uid(uid):
            h.fail(u, "maintenance")
            return True

        method = str(body.get("method") or "").lower()
        wallet = str(body.get("wallet") or "").strip()
        amount = _safe_int(body.get("amount"))
        if method not in ("binance", "ccp") or len(wallet) < 4 or amount < MIN_WITHDRAW:
            h.fail(u, "invalid_amount_or_balance")
            return True
        if _safe_int(u.get("totalAdsWatched")) < MIN_ADS_FOR_WITHDRAW:
            h.fail(u, "ads_requirement_not_met")
            return True
        if _safe_int(u.get("refCount")) < MIN_REFS_FOR_WITHDRAW:
            h.fail(u, "refs_requirement_not_met")
            return True

        fee = int(amount * FAST_WITHDRAW_FEE_RATE) if body.get("fast") else 0
        net_amount = max(0, amount - fee)
        withdraw_id = f"wd_{uuid.uuid4().hex}"

        # ✅ الإصلاح: idempotency key ثابت لكل طلب
        # نستخدم idem_key من الـ header إذا وُجد، وإلا نولّد مفتاحاً ثابتاً لكل مستخدم+معاملات
        # (بدون now_ts // 30 الذي كان يتغير كل 30 ثانية)
        if idem_key:
            idem_rpc = idem_key
        else:
            # مفتاح يعتمد على معاملات الطلب فقط (بدون وقت)
            # يمكّن إعادة المحاولة بنفس الطلب خلال نفس الجلسة
            raw_sig = f"{uid}:{method}:{wallet}:{amount}:{fee}:{bool(body.get('fast'))}"
            import hashlib
            idem_rpc = "auto_" + hashlib.sha256(raw_sig.encode("utf-8")).hexdigest()[:24]

        item = {
            "id": withdraw_id,
            "user_id": uid,
            "user_name": display_user(u, uid),
            "username": u.get("username") or "",
            "method": method,
            "wallet": wallet,
            "amount": amount,
            "fee": fee,
            "fast": bool(fee),
            "usdt_amount": round(net_amount / POINTS_PER_USDT, 3),
            "dzd_amount": round(net_amount / POINTS_PER_USDT * DZD_PER_USDT) if method == "ccp" else None,
            "status": "pending",
            "created_at": now_ts,
        }

        with user_lock(uid):
            prev_bal = _safe_int(u.get("balance"))
            if prev_bal < amount:
                h.fail(u, "invalid_amount_or_balance")
                return True

            prev_ledger = copy.deepcopy(u.get("ledger") or [])

            if supa_on():
                ok_rpc, rpc_res = supa_rpc("request_withdraw_rpc", {
                    "p_withdraw_id": withdraw_id,
                    "p_user_id": uid,
                    "p_amount": int(amount),
                    "p_method": method,
                    "p_address": wallet,
                    "p_idempotency_key": str(idem_rpc),
                })
                rpc_data = rpc_res if isinstance(rpc_res, dict) else {}
                if not ok_rpc or not rpc_data.get("ok"):
                    err_msg = rpc_data.get("error") or "withdraw_rpc_failed"
                    _notify_admins(f"withdraw RPC failed: {withdraw_id} | {err_msg}")
                    h.fail(u, err_msg)
                    return True

                new_bal = rpc_data.get("balance")
                u["balance"] = _safe_int(new_bal, max(0, prev_bal - amount))
                log_move(u, -amount, "سحب" + (" سريع" if fee else ""))
                save_user(u, users)
                with WITHDRAW_LOCK:
                    if not save_withdraw(item):
                        print(f"[Withdraw] failed to persist local withdraw {withdraw_id}")
            else:
                u["balance"] = prev_bal - amount
                log_move(u, -amount, "سحب" + (" سريع" if fee else ""))
                with WITHDRAW_LOCK:
                    saved = save_withdraw(item)
                if not saved:
                    u["balance"] = prev_bal
                    u["ledger"] = prev_ledger
                    save_user(u, users)
                    h.fail(u, "withdraw_save_failed")
                    return True

        audit(uid, "withdraw_request", {"id": item["id"], "amount": amount, "fee": fee, "method": method})
        if BOT_TOKEN:
            threading.Thread(
                target=_notify_admins,
                args=(f"💸 طلب سحب جديد\n{display_user(u, uid)} · {amount} نقطة · {method}" + (" ⚡سريع" if fee else ""),),
                daemon=True,
            ).start()
        h.reply(u, users, {"withdraw": item, "message": "تم إرسال السحب ✅"}, idem_key=idem_key)
        return True

    return False
