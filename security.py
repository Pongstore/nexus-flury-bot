from html import escape
import os
from pathlib import Path
import shutil
import sqlite3
import time
from aiogram import BaseMiddleware, F, Router
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from database import get_conn, get_user, init_db, set_ban_status, upsert_user

security_router = Router(name="security")

# ១. កំណត់កម្រិត Spam ធម្មតា និង High Spam (Bot/Script)
SPAM_THRESHOLD = 5
SPAM_WINDOW_SECONDS = 10
HIGH_SPAM_THRESHOLD = 12  # ចុច/ផ្ញើ >= 12 ដង ក្នុង 10s -> Auto Temp-Cooldown ភ្លាមៗ
AUTO_COOLDOWN_SECONDS = 120  # ស្ងាត់ 120 វិនាទី ដោយស្វ័យប្រវត្តិ (ទោះមិនទាន់ចុច Ban)
ALERT_COOLDOWN_SECONDS = 30

# ២. កំណត់ Database និង Folder Backup
DB_FILE = Path(__file__).with_name("nexus_flury.db")
BACKUP_DIR = Path(__file__).with_name("db_backups")
BACKUP_INTERVAL_SECONDS = 3600  # Backup ស្វ័យប្រវត្តិរៀងរាល់ 1 ម៉ោងម្តង

# ៣. ពាក្យគន្លឹះ/Callback ដែលទាក់ទងនឹងមុខងារ Admin (បើអ្នកមិនមែន Admin ព្យាយាមហៅ -> Alert ភ្លាម)
ADMIN_CALLBACK_PREFIXES = (
    "admin",
    "adm_",
    "approve_",
    "reject_",
    "add_bal",
    "deduct_bal",
    "set_bal",
    "pause_",
    "brand_",
    "broadcast",
    "users_list",
)
ADMIN_TEXT_KEYWORDS = (
    "/admin",
    "admin panel",
    "add balance",
    "set balance",
    "broadcast",
)

_spam_tracker: dict[int, list[float]] = {}
_auto_cooldown_until: dict[int, float] = {}
_alert_last_sent: dict[str, float] = {}
_last_backup_ts: float = 0.0


def get_owner_admin_id() -> int | None:
  raw = os.getenv("ADMIN_ID", "").strip()
  return int(raw) if raw.isdigit() else None


def is_owner_admin(user_id: int | None) -> bool:
  owner_id = get_owner_admin_id()
  return bool(owner_id is not None and user_id == owner_id)


def _can_send_alert(key: str) -> bool:
  now = time.time()
  if now - _alert_last_sent.get(key, 0.0) < ALERT_COOLDOWN_SECONDS:
    return False
  _alert_last_sent[key] = now
  return True


def backup_database_now(force: bool = False) -> Path | None:
  """Backup ឯកសារ nexus_flury.db ដោយប្រើ SQLite backup API (សុវត្ថិភាពជាង copy ធម្មតា)"""
  global _last_backup_ts
  if not DB_FILE.exists():
    return None

  now = time.monotonic()
  if not force and (now - _last_backup_ts) < BACKUP_INTERVAL_SECONDS:
    return None

  try:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S", time.localtime())
    dest = BACKUP_DIR / f"nexus_flury_backup_{stamp}.db"
    with sqlite3.connect(DB_FILE) as src_conn, sqlite3.connect(dest) as dst_conn:
      src_conn.backup(dst_conn)
    _last_backup_ts = now

    # រក្សាទុកតែ 10 file backup ចុងក្រោយបំផុត ដើម្បីកុំឱ្យពេញទំហំ disk
    backups = sorted(BACKUP_DIR.glob("nexus_flury_backup_*.db"))
    for old_file in backups[:-10]:
      try:
        old_file.unlink()
      except OSError:
        pass
    return dest
  except Exception:
    # Fallback បើ SQLite backup API ជួបបញ្ហា
    try:
      BACKUP_DIR.mkdir(parents=True, exist_ok=True)
      stamp = time.strftime("%Y%m%d_%H%M%S", time.localtime())
      dest = BACKUP_DIR / f"nexus_flury_backup_{stamp}.db"
      shutil.copy2(DB_FILE, dest)
      _last_backup_ts = now
      return dest
    except Exception:
      return None


def apply_ban_state(target_user_id: int, banned: bool) -> None:
  init_db()
  updated = set_ban_status(target_user_id, banned)
  if not updated:
    with get_conn() as conn:
      conn.execute(
          """
          INSERT INTO users (user_id, username, full_name, balance, is_banned)
          VALUES (?, NULL, NULL, 0.0, ?)
          ON CONFLICT(user_id) DO UPDATE SET is_banned = excluded.is_banned
          """,
          (target_user_id, 1 if banned else 0),
      )
      conn.commit()
  # Backup DB ភ្លាមៗពេលមានការផ្លាស់ប្តូរស្ថានភាពសុវត្ថិភាព
  backup_database_now(force=True)


def is_user_banned(user_id: int | None) -> bool:
  if user_id is None or is_owner_admin(user_id):
    return False
  db_user = get_user(user_id)
  return bool(db_user and int(db_user.get("is_banned", 0)) == 1)


def is_in_auto_cooldown(user_id: int | None) -> bool:
  if user_id is None or is_owner_admin(user_id):
    return False
  until = _auto_cooldown_until.get(user_id, 0.0)
  if time.monotonic() < until:
    return True
  _auto_cooldown_until.pop(user_id, None)
  return False


def trigger_auto_cooldown(user_id: int) -> None:
  _auto_cooldown_until[user_id] = time.monotonic() + AUTO_COOLDOWN_SECONDS


def detect_unauthorized_admin_attempt(event) -> str | None:
  """ពិនិត្យមើលថាតើអ្នកមិនមែន Admin កំពុងព្យាយាមហៅ callback/command របស់ Admin ឬទេ"""
  if isinstance(event, CallbackQuery) and event.data:
    data_low = event.data.strip().lower()
    for prefix in ADMIN_CALLBACK_PREFIXES:
      if data_low.startswith(prefix):
        return f"ព្យាយាមហៅ Admin Callback: {event.data[:60]}"
  elif isinstance(event, Message) and event.text:
    txt_low = event.text.strip().lower()
    for kw in ADMIN_TEXT_KEYWORDS:
      if txt_low == kw or txt_low.startswith(kw + " "):
        return f"ព្យាយាមប្រើ Admin Command/Text: {event.text[:60]}"
  return None


def security_action_keyboard(target_user_id: int) -> InlineKeyboardMarkup:
  return InlineKeyboardMarkup(
      inline_keyboard=[[
          InlineKeyboardButton(
              text="🚨 Report & Block", callback_data=f"sec_report:{target_user_id}"
          ),
          InlineKeyboardButton(
              text="🔨 Ban (ស្ងាត់)", callback_data=f"sec_ban:{target_user_id}"
          ),
          InlineKeyboardButton(
              text="✅ Unban", callback_data=f"sec_unban:{target_user_id}"
          ),
      ]]
  )


def record_spam_hit(user_id: int) -> int:
  now = time.monotonic()
  recent_hits = [
      ts for ts in _spam_tracker.get(user_id, []) if now - ts <= SPAM_WINDOW_SECONDS
  ]
  recent_hits.append(now)
  _spam_tracker[user_id] = recent_hits
  return len(recent_hits)


async def send_security_alert_to_owner(
    bot,
    user,
    reason: str,
    hit_count: int = 0,
    alert_tag: str = "general",
) -> None:
  owner_id = get_owner_admin_id()
  if not owner_id or not user:
    return

  dedup_key = f"{user.id}:{alert_tag}"
  if not _can_send_alert(dedup_key):
    return

  try:
    upsert_user(user.id, user.username, user.full_name)
  except Exception:
    pass

  db_user = get_user(user.id) or {}
  balance_val = f"${float(db_user.get('balance', 0.0)):.2f}"
  phone_raw = str(
      db_user.get("phone_number") or db_user.get("phone") or ""
  ).strip()
  bday_raw = str(
      db_user.get("birth_date") or db_user.get("birthday") or ""
  ).strip()

  phone_display = phone_raw if phone_raw else "មិនមាន / មិនទាន់កត់ត្រា"
  bday_display = (
      bday_raw if bday_raw else "មិនមាន (Telegram Bot API មិនបង្ហាញ)"
  )
  username_display = (
      f"@{escape(user.username)}" if user.username else "គ្មាន Username"
  )
  full_name_display = escape(user.full_name or "គ្មានឈ្មោះ")
  count_line = (
      f"\n• ចំនួនដងចុច/ផ្ញើ៖ <b>{hit_count} ដង / {SPAM_WINDOW_SECONDS}s</b>"
      if hit_count
      else ""
  )
  now_ts = time.time()
  time_str = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now_ts))

  alert_text = (
      f"🚨 <b>ព្រមានសុវត្ថិភាព៖ សង្ស័យមានគេវាយប្រហារ / SPAM!</b>\n"
      f"────────────────────────────\n"
      f"• មូលហេតុ៖ <b>{escape(reason)}</b>{count_line}\n"
      f"• User ID៖ <code>{user.id}</code>\n"
      f"• Username៖ {username_display}\n"
      f"• ឈ្មោះ៖ {full_name_display}\n"
      f"• Balance បច្ចុប្បន្ន៖ <code>{escape(balance_val)}</code>\n"
      f"• លេខទូរស័ព្ទ៖ <code>{escape(phone_display)}</code>\n"
      f"• ថ្ងៃខែឆ្នាំកំណើត៖ <code>{escape(bday_display)}</code>\n"
      f"• ពេលវេលា៖ <code>{time_str}</code>"
  )

  await bot.send_message(
      chat_id=owner_id,
      text=alert_text,
      parse_mode="HTML",
      reply_markup=security_action_keyboard(user.id),
  )


class BanAndSpamMiddleware(BaseMiddleware):
  """
  1) អ្នកដែលត្រូវ Ban (is_banned == 1) -> Bot ស្ងាត់ លែងផ្ញើសារតបតអ្វីទាំងអស់
  2) អ្នកកំពុងជាប់ Auto Temp-Cooldown (High Spam) -> Bot ស្ងាត់បណ្តោះអាសន្ន
  3) អ្នកមិនមែន Admin ព្យាយាមហៅមុខងារ Admin -> Alert ភ្លាមៗ និងបដិសេធ
  4) អ្នកចុច/ផ្ញើសារញឹកញាប់លើសកំណត់ -> Alert ទៅ ADMIN_ID + Auto Cooldown បើលើសខ្លាំង
  """

  async def __call__(self, handler, event, data):
    # ព្យាយាម backup DB តាមកាលកំណត់ដោយស្វ័យប្រវត្តិ (មិនរំខាន flow ធម្មតា)
    backup_database_now(force=False)

    user = getattr(event, "from_user", None)
    if not user or is_owner_admin(user.id):
      return await handler(event, data)

    if is_user_banned(user.id) or is_in_auto_cooldown(user.id):
      if isinstance(event, CallbackQuery):
        try:
          await event.answer()
        except Exception:
          pass
      return None

    admin_attempt = detect_unauthorized_admin_attempt(event)
    if admin_attempt:
      trigger_auto_cooldown(user.id)
      await send_security_alert_to_owner(
          bot=event.bot,
          user=user,
          reason=admin_attempt,
          alert_tag="admin_attempt",
      )
      if isinstance(event, Message):
        await event.answer("⛔ មុខងារនេះត្រូវបានការពារសុវត្ថិភាព។")
      elif isinstance(event, CallbackQuery):
        await event.answer(
            "⛔ មុខងារនេះត្រូវបានការពារសុវត្ថិភាព។", show_alert=True
        )
      return None

    hits = record_spam_hit(user.id)
    if hits >= HIGH_SPAM_THRESHOLD:
      trigger_auto_cooldown(user.id)
      await send_security_alert_to_owner(
          bot=event.bot,
          user=user,
          reason=(
              f"វាយប្រហារ Bot/Script លឿនខ្លាំង (Auto-Cooldown {AUTO_COOLDOWN_SECONDS}s)"
          ),
          hit_count=hits,
          alert_tag="high_spam",
      )
      if isinstance(event, CallbackQuery):
        try:
          await event.answer()
        except Exception:
          pass
      return None

    if hits >= SPAM_THRESHOLD:
      await send_security_alert_to_owner(
          bot=event.bot,
          user=user,
          reason="ចុច/ផ្ញើសារវាយប្រហារ Bot ញឹកញាប់ខុសធម្មតា",
          hit_count=hits,
          alert_tag="spam",
      )
      if isinstance(event, Message):
        await event.answer(
            "⚠️ សកម្មភាពរបស់អ្នកត្រូវបានកត់ត្រាថាផ្ញើសារញឹកញាប់ពេក។"
        )
      elif isinstance(event, CallbackQuery):
        await event.answer(
            "⚠️ ចុចញឹកញាប់ពេក សូមរង់ចាំបន្តិច។", show_alert=True
        )
      return None

    return await handler(event, data)


@security_router.callback_query(F.data.startswith("sec_report:"))
async def handle_sec_report(callback: CallbackQuery) -> None:
  actor_id = callback.from_user.id if callback.from_user else None
  if not is_owner_admin(actor_id):
    await callback.answer("⛔ សម្រាប់តែ Admin តែប៉ុណ្ណោះ", show_alert=True)
    return

  target_user_id = int(callback.data.split(":", 1)[1])
  apply_ban_state(target_user_id, True)
  await callback.answer(
      "🚨 បាន Report និង Block គណនីនេះរួចរាល់ (Bot លែងតបត)!",
      show_alert=True,
  )
  await callback.message.edit_text(
      f"{callback.message.html_text}\n\n🚨 <b>ស្ថានភាព៖ REPORTED & BLOCKED (Bot ស្ងាត់)</b>",
      parse_mode="HTML",
      reply_markup=security_action_keyboard(target_user_id),
  )


@security_router.callback_query(F.data.startswith("sec_ban:"))
async def handle_sec_ban(callback: CallbackQuery) -> None:
  actor_id = callback.from_user.id if callback.from_user else None
  if not is_owner_admin(actor_id):
    await callback.answer("⛔ សម្រាប់តែ Admin តែប៉ុណ្ណោះ", show_alert=True)
    return

  target_user_id = int(callback.data.split(":", 1)[1])
  apply_ban_state(target_user_id, True)
  await callback.answer(
      "🔨 បាន Ban គណនីនេះរួចរាល់ (Bot ស្ងាត់ លែងតបត)!", show_alert=True
  )
  await callback.message.edit_text(
      f"{callback.message.html_text}\n\n🔨 <b>ស្ថានភាព៖ BANNED (Bot ស្ងាត់ លែងផ្ញើសារតបត)</b>",
      parse_mode="HTML",
      reply_markup=security_action_keyboard(target_user_id),
  )


@security_router.callback_query(F.data.startswith("sec_unban:"))
async def handle_sec_unban(callback: CallbackQuery) -> None:
  actor_id = callback.from_user.id if callback.from_user else None
  if not is_owner_admin(actor_id):
    await callback.answer("⛔ សម្រាប់តែ Admin តែប៉ុណ្ណោះ", show_alert=True)
    return

  target_user_id = int(callback.data.split(":", 1)[1])
  _auto_cooldown_until.pop(target_user_id, None)
  apply_ban_state(target_user_id, False)
  await callback.answer("✅ បាន Unban គណនីនេះវិញរួចរាល់!", show_alert=True)
  await callback.message.edit_text(
      f"{callback.message.html_text}\n\n✅ <b>ស្ថានភាព៖ UNBANNED (អាចប្រើ Bot វិញបាន)</b>",
      parse_mode="HTML",
      reply_markup=security_action_keyboard(target_user_id),
  )