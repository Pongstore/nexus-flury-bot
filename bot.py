import asyncio
from html import escape
import os
import re
import time
from aiogram import Bot, F, Router
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
)

from api_service import create_order, get_kaize_balance_summary
from database import (
    add_balance,
    create_deposit_record,
    create_order_record,
    credit_deposit_once,
    deduct_balance,
    deduct_robux_stock,
    get_all_user_ids,
    get_all_users_for_admin,
    get_order,
    get_robux_stock,
    get_stats,
    get_user,
    get_user_orders,
    is_game_paused,
    mark_deposit_status,
    set_ban_status,
    set_game_paused,
    update_order_status,
    upsert_user,
)
from messages import (
    FF_PACKAGES,
    MLBB_PACKAGES,
    account_message,
    admin_panel_message,
    deposit_message,
    orders_message,
    price_list_message,
    shop_category_message,
    welcome_message,
)
from payment import (
    extract_md5,
    extract_tran_id,
    generate_qr,
    qr_photo_from_paylink_response,
    wait_for_paid_and_fulfill,
)

router = Router()

ROBUX_QR_TTL_SECONDS = 180
_robux_qr_tasks: dict[int, asyncio.Task] = {}
_deposit_qr_tasks: dict[tuple[int, str], asyncio.Task] = {}

ROBUX_LIMIT_WARNING = (
    "⚠️ <b>សម្គាល់មុនទិញ៖</b> សូមពិនិត្យ <b>Account / Gamepass Limit</b> របស់ Roblox "
    "ឱ្យបានច្បាស់ជាមុន។ ប្រសិនបើគណនីពេញ Limit ឬបញ្ចូលខុស ហាងមិនទទួលខុសត្រូវលើការបរាជ័យ "
    "ឬការបាត់បង់ឡើយ។"
)


class ShopStates(StatesGroup):
    waiting_mlbb_id = State()
    waiting_ff_id = State()
    waiting_payment_method = State()
    waiting_slip_photo = State()


class RobuxShopStates(StatesGroup):
    waiting_username = State()
    waiting_payment_method = State()
    waiting_slip_photo = State()


class AdminStates(StatesGroup):
    waiting_user_topup_id = State()
    waiting_user_topup_amount = State()
    waiting_ban_user_id = State()
    waiting_unban_user_id = State()
    waiting_broadcast_message = State()


def is_admin(user_id: int | None) -> bool:
    admin_id_raw = os.getenv("ADMIN_ID", "").strip()
    if not admin_id_raw.isdigit() or user_id is None:
        return False
    return int(admin_id_raw) == user_id


def is_banned(user_id: int | None) -> bool:
    if user_id is None or is_admin(user_id):
        return False
    u = get_user(user_id)
    return bool(u and u.get("is_banned"))


def main_menu_keyboard(user_id: int | None) -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text="🛍️ ផលិតផល"), KeyboardButton(text="💳 បញ្ចូលទឹកប្រាក់")],
        [KeyboardButton(text="📦 ការបញ្ជាទិញ"), KeyboardButton(text="👤 គណនី")],
    ]
    if is_admin(user_id):
        rows.append([KeyboardButton(text="🛡️ Admin Panel")])

    return ReplyKeyboardMarkup(
        keyboard=rows,
        resize_keyboard=True,
        input_field_placeholder="ចុចប៊ូតុងខាងក្រោមដើម្បីប្រើប្រាស់...",
    )


def products_inline_keyboard() -> InlineKeyboardMarkup:
    rb_paused = is_game_paused("Roblox")
    rb_text = "⏸️ ផ្អាក • Robux Send" if rb_paused else "🎮 Robux Send"
    rb_cb = "robux_paused_alert" if rb_paused else "prod_robux_send"

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="⚔️ Mobile Legends", callback_data="prod_mlbb"),
                InlineKeyboardButton(text="🔥 Free Fire", callback_data="prod_ff"),
            ],
            [
                InlineKeyboardButton(text=rb_text, callback_data=rb_cb),
            ],
            [InlineKeyboardButton(text="⬅️ Back", callback_data="back_home")],
        ]
    )


def robux_packages_keyboard() -> InlineKeyboardMarkup:
    stock_map = get_robux_stock()
    rows: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []
    for code, (label, price, stock) in stock_map.items():
        if stock <= 0:
            btn = InlineKeyboardButton(text=f"❌ {label}", callback_data="rb_out_of_stock")
        else:
            btn = InlineKeyboardButton(
                text=f"{label} — ${price:.2f} ({stock})",
                callback_data=f"rb_pkg_{code}",
            )
        row.append(btn)
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([InlineKeyboardButton(text="⬅️ Back", callback_data="open_shop")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def robux_payment_keyboard(balance: float, price: float) -> InlineKeyboardMarkup:
    bal_text = (
        f"💰 បង់តាម Balance (${balance:.2f})"
        if balance >= price
        else f"💰 បង់តាម Balance (មិនគ្រប់: ${balance:.2f})"
    )
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="💳 បង់តាម KHQR Auto", callback_data="rb_pay_qr")],
            [InlineKeyboardButton(text=bal_text, callback_data="rb_pay_balance")],
            [InlineKeyboardButton(text="⬅️ Back", callback_data="prod_robux_send")],
        ]
    )


def packages_inline_keyboard(
    prefix: str,
    packages: list[tuple[str, str, float]],
    is_paused: bool = False,
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []
    for code, label, price in packages:
        if is_paused:
            btn_text = f"⏸️ ផ្អាក • {label}"
            cb_data = "game_paused_alert"
        else:
            btn_text = f"{label} — ${price:.2f}"
            cb_data = f"{prefix}_{code}"
        row.append(InlineKeyboardButton(text=btn_text, callback_data=cb_data))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([InlineKeyboardButton(text="⬅️ Back", callback_data="open_shop")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def payment_method_keyboard(balance: float, price: float) -> InlineKeyboardMarkup:
    bal_label = (
        f"💰 បង់ប្រាក់តាម Balance (${balance:.2f})"
        if balance >= price
        else f"💰 បង់ប្រាក់តាម Balance (មិនគ្រប់: ${balance:.2f})"
    )
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="💳 បញ្ជាក់ការបង់ប្រាក់តាម QR Code", callback_data="pay_qr")],
            [InlineKeyboardButton(text=bal_label, callback_data="pay_balance")],
            [InlineKeyboardButton(text="⬅️ Back", callback_data="open_shop")],
        ]
    )


def admin_panel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🏦 Check Balance", callback_data="adm_check_bal"),
                InlineKeyboardButton(text="💰 បញ្ចូលលុយខ្លួនឯង", callback_data="adm_self_topup"),
            ],
            [
                InlineKeyboardButton(text="🎁 បញ្ចូលលុយឱ្យអតិថិជន", callback_data="adm_user_topup"),
                InlineKeyboardButton(text="📋 ប្រវត្តិ Order អតិថិជន", callback_data="adm_users_orders"),
            ],
            [
                InlineKeyboardButton(text="📢 ផ្ញើសារទៅ Member ទាំងអស់", callback_data="adm_broadcast"),
            ],
            [
                InlineKeyboardButton(text="⏸️ ផ្អាក/បើក MLBB, FF & Robux", callback_data="adm_pause_menu"),
            ],
            [
                InlineKeyboardButton(text="🚫 Ban", callback_data="adm_ban"),
                InlineKeyboardButton(text="✅ Unban", callback_data="adm_unban"),
            ],
            [InlineKeyboardButton(text="⬅️ Back", callback_data="back_home")],
        ]
    )


def users_orders_list_keyboard() -> InlineKeyboardMarkup:
    users = get_all_users_for_admin(limit=30)
    rows: list[list[InlineKeyboardButton]] = []
    for u in users:
        uid = int(u["user_id"])
        name = (
            str(u.get("full_name") or "").strip()
            or str(u.get("username") or "").strip()
            or f"User {uid}"
        )
        if len(name) > 20:
            name = name[:19] + "…"
        ban_tag = "🚫" if u.get("is_banned") else "👤"
        bal = float(u.get("balance") or 0.0)
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"{ban_tag} {name} (${bal:.2f})",
                    callback_data=f"adm_view_user_{uid}",
                )
            ]
        )
    rows.append([InlineKeyboardButton(text="⬅️ Back", callback_data="adm_home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def pause_games_keyboard() -> InlineKeyboardMarkup:
    ml_paused = is_game_paused("Mobile Legends")
    ff_paused = is_game_paused("Free Fire")
    rb_paused = is_game_paused("Roblox")

    ml_label = (
        "▶️ បើក Mobile Legends វិញ (កំពុងផ្អាក)"
        if ml_paused
        else "⏸️ ផ្អាក Mobile Legends (កំពុងបើក)"
    )
    ff_label = (
        "▶️ បើក Free Fire វិញ (កំពុងផ្អាក)"
        if ff_paused
        else "⏸️ ផ្អាក Free Fire (កំពុងបើក)"
    )
    rb_label = (
        "▶️ បើក Robux Send វិញ (កំពុងបិទ)"
        if rb_paused
        else "⏸️ បិទ Robux Send (កំពុងបើក)"
    )

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=ml_label, callback_data="adm_toggle_mlbb")],
            [InlineKeyboardButton(text=ff_label, callback_data="adm_toggle_ff")],
            [InlineKeyboardButton(text=rb_label, callback_data="adm_toggle_robux")],
            [InlineKeyboardButton(text="⬅️ Back", callback_data="adm_home")],
        ]
    )


def self_topup_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="+$5.00", callback_data="self_add_5"),
                InlineKeyboardButton(text="+$10.00", callback_data="self_add_10"),
                InlineKeyboardButton(text="+$25.00", callback_data="self_add_25"),
            ],
            [
                InlineKeyboardButton(text="+$50.00", callback_data="self_add_50"),
                InlineKeyboardButton(text="+$100.00", callback_data="self_add_100"),
            ],
            [InlineKeyboardButton(text="⬅️ Back", callback_data="adm_home")],
        ]
    )


def back_to_admin_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="⬅️ Back", callback_data="adm_home")]]
    )


def fetch_kaize_balance_text() -> str:
    bal_text, _ = get_kaize_balance_summary()
    return bal_text


def _extract_robux_amount(product_code: str) -> int | None:
    m = re.search(r"(\d+)", product_code or "")
    if not m:
        return None
    amt = int(m.group(1))
    return amt if amt > 0 else None


async def execute_kaize_order(order: dict) -> tuple[int, str, str | None, str | None]:
    order_id = int(order["id"])
    product_code = str(order["product_code"])
    player_info = str(order["player_info"])
    game = str(order["game"])

    player_id = player_info
    zone_id: str | None = None
    if game == "Mobile Legends" and "(" in player_info and ")" in player_info:
        p_part = player_info.split("(", 1)[0].strip()
        z_part = player_info.split("(", 1)[1].split(")", 1)[0].strip()
        if p_part:
            player_id = p_part
        if z_part:
            zone_id = z_part

    robux_amount = _extract_robux_amount(product_code) if game == "Roblox" else None

    api_res = await asyncio.to_thread(
        create_order,
        product_code=product_code,
        player_id=player_id,
        zone_id=zone_id,
        ref_id=f"ORD-{order_id}",
        amount=robux_amount,
    )

    is_ok = isinstance(api_res, dict) and api_res.get("success") is True
    final_status = "COMPLETED" if is_ok else "FAILED"
    ext_ref = api_res.get("external_ref") if isinstance(api_res, dict) else None
    err_msg = None if is_ok else (api_res.get("message") if isinstance(api_res, dict) else "API Error")
    update_order_status(order_id, final_status, external_ref=ext_ref)
    return order_id, final_status, ext_ref, err_msg


async def fulfill_paid_order(bot: Bot, order_id: int, payment_data: dict) -> None:
    order = get_order(order_id)
    if not order or order.get("status") in {"COMPLETED", "PROCESSING"}:
        return

    user_id = int(order["user_id"])
    game = str(order["game"])
    code = str(order["product_code"])

    update_order_status(order_id, "PROCESSING")
    _, final_status, ext_ref, err_msg = await execute_kaize_order(order)

    if game == "Roblox" and final_status == "COMPLETED":
        deduct_robux_stock(code, 1)

    ref_line = f"\n• Ref: <code>{escape(str(ext_ref))}</code>" if ext_ref else ""
    err_line = f"\n⚠️ API Note: <code>{escape(str(err_msg)[:180])}</code>" if err_msg else ""

    await bot.send_message(
        chat_id=user_id,
        text=(
            f"✅ <b>ទូទាត់ស្វ័យប្រវត្តិជោគជ័យ — Order <code>#{order_id}</code></b>\n"
            f"• ហ្គេម: <b>{escape(game)}</b>\n"
            f"• ស្ថានភាព: <code>{final_status}</code>{ref_line}{err_line}"
        ),
        parse_mode="HTML",
    )


async def expire_unpaid_order(bot: Bot, user_id: int, order_id: int, reason: str) -> None:
    order = get_order(order_id)
    if not order or order.get("status") in {"COMPLETED", "PROCESSING"}:
        return
    update_order_status(order_id, "EXPIRED")
    await bot.send_message(
        chat_id=user_id,
        text=f"⌛ Order <code>#{order_id}</code> ផុតសុពលភាព ({escape(reason)})។ សូមកុម្ម៉ង់ម្តងទៀត។",
        parse_mode="HTML",
    )


async def _credit_deposit_order(bot: Bot, tran_id: str) -> None:
    credited_now, user_id, amount = await asyncio.to_thread(
        credit_deposit_once, tran_id, int(time.time())
    )
    try:
        if not credited_now or user_id <= 0:
            return
        db_user = get_user(user_id)
        new_bal = float(db_user["balance"]) if db_user else amount
        await bot.send_message(
            chat_id=user_id,
            text=(
                f"✅ <b>បញ្ចូលទឹកប្រាក់ស្វ័យប្រវត្តិជោគជ័យ!</b>\n"
                f"• ចំនួន: <b>+${amount:.2f}</b>\n"
                f"• Ref: <code>{escape(tran_id)}</code>\n"
                f"• Balance ថ្មី: <b>${new_bal:.2f}</b>"
            ),
            parse_mode="HTML",
        )
    finally:
        for key in [k for k in _deposit_qr_tasks if k[1] == tran_id]:
            _deposit_qr_tasks.pop(key, None)


# --- Main Menu ---


@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext) -> None:
    await state.clear()
    user = message.from_user
    if not user:
        return
    if is_banned(user.id):
        await message.answer("⛔ គណនីរបស់អ្នកត្រូវបាន Ban ពីការប្រើប្រាស់ Bot នេះ។")
        return

    upsert_user(user.id, user.username, user.full_name)
    db_user = get_user(user.id)
    bal = float(db_user["balance"]) if db_user else 0.0

    await message.answer(
        welcome_message(full_name=user.full_name, user_id=user.id, balance=bal),
        parse_mode="HTML",
        reply_markup=main_menu_keyboard(user.id),
    )


@router.message(F.text == "🛍️ ផលិតផល")
async def handle_products(message: Message, state: FSMContext) -> None:
    await state.clear()
    if message.from_user and is_banned(message.from_user.id):
        return
    await message.answer(
        shop_category_message(),
        parse_mode="HTML",
        reply_markup=products_inline_keyboard(),
    )


@router.message(F.text == "💳 បញ្ចូលទឹកប្រាក់")
async def handle_deposit(message: Message, state: FSMContext) -> None:
    await state.clear()
    user = message.from_user
    if not user or is_banned(user.id):
        return
    upsert_user(user.id, user.username, user.full_name)
    db_user = get_user(user.id)
    bal = float(db_user["balance"]) if db_user else 0.0

    await message.answer(
        deposit_message(balance=bal),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(text="+$1.00", callback_data="dep_1"),
                    InlineKeyboardButton(text="+$5.00", callback_data="dep_5"),
                    InlineKeyboardButton(text="+$10.00", callback_data="dep_10"),
                ],
                [
                    InlineKeyboardButton(text="+$20.00", callback_data="dep_20"),
                    InlineKeyboardButton(text="+$50.00", callback_data="dep_50"),
                    InlineKeyboardButton(text="+$100.00", callback_data="dep_100"),
                ],
                [InlineKeyboardButton(text="⬅️ Back", callback_data="back_home")],
            ]
        ),
    )


@router.message(F.text == "📦 ការបញ្ជាទិញ")
async def handle_orders(message: Message, state: FSMContext) -> None:
    await state.clear()
    user = message.from_user
    if not user or is_banned(user.id):
        return
    orders = get_user_orders(user.id)
    await message.answer(
        orders_message(orders),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="⬅️ Back", callback_data="back_home")]]
        ),
    )


@router.message(F.text == "👤 គណនី")
async def handle_account(message: Message, state: FSMContext) -> None:
    await state.clear()
    user = message.from_user
    if not user or is_banned(user.id):
        return
    upsert_user(user.id, user.username, user.full_name)
    db_user = get_user(user.id)
    bal = float(db_user["balance"]) if db_user else 0.0

    await message.answer(
        account_message(
            full_name=user.full_name,
            user_id=user.id,
            username=user.username,
            balance=bal,
        ),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="⬅️ Back", callback_data="back_home")]]
        ),
    )


@router.message(F.text == "🛡️ Admin Panel")
async def handle_admin_panel(message: Message, state: FSMContext) -> None:
    await state.clear()
    uid = message.from_user.id if message.from_user else None
    if not is_admin(uid):
        await message.answer("⛔ មុខងារនេះសម្រាប់តែ Admin តែប៉ុណ្ណោះ។")
        return

    total_users, total_orders = get_stats()
    sup_bal = await asyncio.to_thread(fetch_kaize_balance_text)
    await message.answer(
        admin_panel_message(total_users, total_orders, sup_bal),
        parse_mode="HTML",
        reply_markup=admin_panel_keyboard(),
    )


# --- Deposit QR (PayLink KHQR Auto) ---


@router.callback_query(F.data.startswith("dep_"))
async def cb_deposit_quick(callback: CallbackQuery) -> None:
    user = callback.from_user
    if not user or is_banned(user.id):
        await callback.answer()
        return
    try:
        amount = round(float(callback.data.removeprefix("dep_")), 2)
    except ValueError:
        await callback.answer("មិនត្រឹមត្រូវ", show_alert=True)
        return

    if amount <= 0:
        await callback.answer("ចំនួនមិនត្រឹមត្រូវ", show_alert=True)
        return

    await callback.answer("⏳ កំពុងបង្កើត KHQR បញ្ចូលទឹកប្រាក់...")

    try:
        qr_res = await generate_qr(amount, "USD")
    except Exception as exc:
        await callback.message.answer(
            f"❌ មិនអាចបង្កើត KHQR បានទេ: <code>{escape(str(exc)[:220])}</code>",
            parse_mode="HTML",
        )
        return

    tran_id = extract_tran_id(qr_res) or f"DEP-{user.id}-{int(time.time())}"
    md5_hash = extract_md5(qr_res)
    qr_photo = qr_photo_from_paylink_response(qr_res, 0)

    if not qr_photo:
        await callback.message.answer(
            "❌ PayLinkAPI មិនបានបញ្ជូនរូប KHQR ត្រឹមត្រូវមកទេ។ សូមព្យាយាមម្ដងទៀត។",
            parse_mode="HTML",
        )
        return

    now_ts = int(time.time())
    upsert_user(user.id, user.username, user.full_name)
    await asyncio.to_thread(
        create_deposit_record,
        tran_id,
        user.id,
        amount,
        "USD",
        "PENDING",
        now_ts,
    )

    bank_name = str(qr_res.get("bank") or "KHQR") if isinstance(qr_res, dict) else "KHQR"
    deeplink = str(qr_res.get("deeplink") or "").strip() if isinstance(qr_res, dict) else ""
    deeplink_line = (
        f'\n• Link: <a href="{escape(deeplink)}">បើកក្នុង App</a>'
        if deeplink.startswith("http")
        else ""
    )

    caption = (
        f"💳 <b>បញ្ចូលទឹកប្រាក់ស្វ័យប្រវត្តិ ({escape(bank_name)})</b>\n"
        f"• ចំនួន: <b>${amount:.2f}</b>\n"
        f"• User ID: <code>{user.id}</code> | Ref: <code>{escape(tran_id)}</code>{deeplink_line}\n\n"
        f"<i>បន្ទាប់ពីស្កេនបង់រួច Balance នឹងចូលដោយស្វ័យប្រវត្តិ (មិនបាច់ផ្ញើវិក្កយបត្រ)។</i>"
    )

    await callback.message.answer_photo(
        photo=qr_photo,
        caption=caption,
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="⬅️ Back", callback_data="back_home")]]
        ),
    )

    bot = callback.message.bot
    task_key = (user.id, tran_id)
    old_task = _deposit_qr_tasks.get(task_key)
    if old_task:
        old_task.cancel()

    async def _on_paid(pay_data: dict) -> None:
        await _credit_deposit_order(bot, tran_id)

    async def _on_fail(reason: str) -> None:
        await asyncio.to_thread(mark_deposit_status, tran_id, str(reason).upper())
        _deposit_qr_tasks.pop(task_key, None)
        await bot.send_message(
            chat_id=user.id,
            text=f"⌛ QR បញ្ចូលទឹកប្រាក់ (<code>{escape(tran_id)}</code>) ផុតសុពលភាព ({escape(reason)})។",
            parse_mode="HTML",
        )

    _deposit_qr_tasks[task_key] = asyncio.create_task(
        wait_for_paid_and_fulfill(
            tran_id=tran_id,
            on_paid=_on_paid,
            on_terminal_fail=_on_fail,
            interval_sec=5,
            max_attempts=max(1, ROBUX_QR_TTL_SECONDS // 5),
            md5=md5_hash,
        )
    )


# --- Robux Send Flow ---


@router.callback_query(F.data == "robux_paused_alert")
async def cb_robux_paused_alert(callback: CallbackQuery) -> None:
    await callback.answer(
        "⏸️ Robux Send កំពុងបិទបណ្ដោះអាសន្ន! សូមរង់ចាំ Admin បើកដំណើរការវិញ។",
        show_alert=True,
    )


@router.callback_query(F.data == "rb_out_of_stock")
async def cb_rb_out_of_stock(callback: CallbackQuery) -> None:
    await callback.answer("❌ Stock Robux កញ្ចប់នេះអស់ហើយ!", show_alert=True)


@router.callback_query(F.data == "prod_robux_send")
async def cb_prod_robux_send(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    user = callback.from_user
    if not user or is_banned(user.id):
        await callback.answer()
        return

    if is_game_paused("Roblox"):
        await callback.answer(
            "⏸️ Robux Send កំពុងបិទបណ្ដោះអាសន្ន! សូមរង់ចាំ Admin បើកវិញ។",
            show_alert=True,
        )
        return

    db_user = get_user(user.id)
    bal = float(db_user["balance"]) if db_user else 0.0
    stock_map = get_robux_stock()
    lines = [
        "🎮 <b>ROBUX SEND — PRICE LIST & STOCK</b>",
        f"💰 Balance: <b>${bal:.2f}</b>\n",
    ]
    for label, price, stock in stock_map.values():
        status_txt = f"Stock: {stock}" if stock > 0 else "អស់ Stock"
        lines.append(f"• {label} — <b>${price:.2f}</b> ({status_txt})")
    lines.append(f"\n{ROBUX_LIMIT_WARNING}")
    lines.append("\nសូមជ្រើសរើស Robux:")

    await callback.message.edit_text(
        "\n".join(lines),
        parse_mode="HTML",
        reply_markup=robux_packages_keyboard(),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("rb_pkg_"))
async def cb_rb_pkg(callback: CallbackQuery, state: FSMContext) -> None:
    if is_game_paused("Roblox"):
        await callback.answer(
            "⏸️ Robux Send កំពុងបិទបណ្ដោះអាសន្ន! មិនអាចទិញបានទេ។",
            show_alert=True,
        )
        return

    code = callback.data.removeprefix("rb_pkg_")
    stock_map = get_robux_stock()
    pkg = stock_map.get(code)
    if not pkg:
        await callback.answer("រកមិនឃើញកញ្ចប់", show_alert=True)
        return
    label, price, stock = pkg
    if stock <= 0:
        await callback.answer("❌ Stock អស់ហើយ!", show_alert=True)
        return

    await state.set_state(RobuxShopStates.waiting_username)
    await state.update_data(
        game="Roblox",
        product_code=code,
        package_name=label,
        price=price,
    )
    await callback.message.edit_text(
        f"🎮 <b>Robux Send — {escape(label)}</b> (<b>${price:.2f}</b>)\n\n"
        f"សូមវាយបញ្ចូល <b>Username Roblox</b> របស់អ្នក៖",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="⬅️ Back", callback_data="prod_robux_send")]]
        ),
    )
    await callback.answer()


@router.message(RobuxShopStates.waiting_username)
async def got_robux_username(message: Message, state: FSMContext) -> None:
    user = message.from_user
    if not user or is_banned(user.id):
        return
    if is_game_paused("Roblox"):
        await state.clear()
        await message.answer("⏸️ Robux Send កំពុងបិទបណ្ដោះអាសន្ន! សូមរង់ចាំ Admin បើកវិញ។")
        return

    username = (message.text or "").strip()
    if len(username) < 2:
        await message.answer("⚠️ សូមវាយ <b>Username Roblox</b> ឱ្យត្រឹមត្រូវ។", parse_mode="HTML")
        return

    upsert_user(user.id, user.username, user.full_name)
    db_user = get_user(user.id)
    bal = float(db_user["balance"]) if db_user else 0.0
    data = await state.get_data()
    price = float(data["price"])

    await state.update_data(player_info=username)
    await state.set_state(RobuxShopStates.waiting_payment_method)
    await message.answer(
        f"🧾 <b>សង្ខេប Robux Send</b>\n"
        f"• Username: <code>{escape(username)}</code>\n"
        f"• កញ្ចប់: <b>{escape(str(data['package_name']))}</b>\n"
        f"• តម្លៃ: <b>${price:.2f}</b>\n\n"
        f"ជ្រើសរើសវិធីបង់ប្រាក់៖",
        parse_mode="HTML",
        reply_markup=robux_payment_keyboard(bal, price),
    )


@router.callback_query(F.data == "rb_pay_balance", RobuxShopStates.waiting_payment_method)
async def cb_rb_pay_balance(callback: CallbackQuery, state: FSMContext) -> None:
    user = callback.from_user
    if not user or is_banned(user.id):
        await callback.answer()
        return

    if is_game_paused("Roblox"):
        await state.clear()
        await callback.answer("⏸️ Robux Send កំពុងបិទបណ្ដោះអាសន្ន!", show_alert=True)
        return

    data = await state.get_data()
    price = float(data["price"])
    code = str(data["product_code"])
    stock_map = get_robux_stock()
    label, _, stock = stock_map.get(code, (str(data["package_name"]), price, 0))
    if stock <= 0:
        await callback.answer("❌ Stock អស់ហើយ!", show_alert=True)
        return

    if not deduct_balance(user.id, price):
        await callback.answer("❌ Balance របស់អ្នកមិនគ្រប់គ្រាន់ទេ!", show_alert=True)
        return

    order_id = create_order_record(
        user_id=user.id,
        game="Roblox",
        product_code=code,
        package_name=label,
        price=price,
        player_info=str(data["player_info"]),
        payment_method="BALANCE",
        status="PROCESSING",
        created_at=int(time.time()),
    )
    await state.clear()
    await callback.answer("⚡ កំពុងផ្ញើ Robux តាម Kaize Topup...")

    order = get_order(order_id)
    _, final_status, ext_ref, err_msg = await execute_kaize_order(order)
    if final_status == "COMPLETED":
        deduct_robux_stock(code, 1)
    else:
        add_balance(user.id, price)

    ref_line = f"\n• Ref: <code>{escape(ext_ref)}</code>" if ext_ref else ""
    err_line = f"\n⚠️ API Note: <code>{escape(str(err_msg)[:180])}</code>" if err_msg else ""

    await callback.message.edit_text(
        f"✅ <b>Robux Send Order <code>#{order_id}</code></b>\n"
        f"• Username: <code>{escape(str(data['player_info']))}</code>\n"
        f"• កញ្ចប់: <b>{escape(label)}</b>\n"
        f"• ស្ថានភាព: <code>{final_status}</code>{ref_line}{err_line}",
        parse_mode="HTML",
    )


@router.callback_query(F.data == "rb_pay_qr", RobuxShopStates.waiting_payment_method)
async def cb_rb_pay_qr(callback: CallbackQuery, state: FSMContext) -> None:
    user = callback.from_user
    if not user or is_banned(user.id):
        await callback.answer()
        return

    if is_game_paused("Roblox"):
        await state.clear()
        await callback.answer("⏸️ Robux Send កំពុងបិទបណ្ដោះអាសន្ន!", show_alert=True)
        return

    data = await state.get_data()
    price = float(data["price"])
    code = str(data["product_code"])
    label = str(data["package_name"])
    username = str(data["player_info"])

    now_ts = int(time.time())
    order_id = create_order_record(
        user_id=user.id,
        game="Roblox",
        product_code=code,
        package_name=label,
        price=price,
        player_info=username,
        payment_method="PAYLINK_QR",
        status="PENDING_PAYMENT",
        created_at=now_ts,
    )

    if user.id in _robux_qr_tasks:
        _robux_qr_tasks[user.id].cancel()

    await callback.answer("⏳ កំពុងបង្កើត KHQR ពី PayLinkAPI...")

    try:
        qr_res = await generate_qr(price, "USD")
    except Exception as exc:
        update_order_status(order_id, "FAILED")
        await state.clear()
        await callback.message.answer(
            f"❌ មិនអាចបង្កើត KHQR ពី PayLinkAPI បានទេ: <code>{escape(str(exc)[:220])}</code>",
            parse_mode="HTML",
        )
        return

    tran_id = extract_tran_id(qr_res) or f"ORD-{order_id}"
    md5_hash = extract_md5(qr_res)
    qr_photo = qr_photo_from_paylink_response(qr_res, order_id)

    if not qr_photo:
        update_order_status(order_id, "FAILED")
        await state.clear()
        keys_preview = (
            ", ".join(list(qr_res.keys())[:12])
            if isinstance(qr_res, dict)
            else str(type(qr_res).__name__)
        )
        await callback.message.answer(
            f"❌ PayLinkAPI មិនបានបញ្ជូនរូប KHQR ត្រឹមត្រូវមកទេ (បិទ fallback QR ដើម្បីការពារការបង់ខុស)។\n"
            f"• Order: <code>#{order_id}</code> | Ref: <code>{escape(tran_id)}</code>\n"
            f"• Response keys: <code>{escape(keys_preview[:180])}</code>",
            parse_mode="HTML",
        )
        return

    bank_name = str(qr_res.get("bank") or "KHQR") if isinstance(qr_res, dict) else "KHQR"
    deeplink = str(qr_res.get("deeplink") or "").strip() if isinstance(qr_res, dict) else ""
    deeplink_line = (
        f'\n• Link: <a href="{escape(deeplink)}">បើកក្នុង App</a>'
        if deeplink.startswith("http")
        else ""
    )

    caption = (
        f"💳 <b>PayLink KHQR Auto ({escape(bank_name)})</b>\n"
        f"• Order: <code>#{order_id}</code> | Ref: <code>{escape(tran_id)}</code>\n"
        f"• Username: <code>{escape(username)}</code>\n"
        f"• តម្លៃ: <b>${price:.2f}</b>{deeplink_line}\n\n"
        f"<i>បន្ទាប់ពីស្កេនបង់រួច Bot នឹងទម្លាក់ item ដោយស្វ័យប្រវត្តិ (មិនបាច់រង់ចាំ Group Confirm)។</i>"
    )

    await callback.message.answer_photo(photo=qr_photo, caption=caption, parse_mode="HTML")
    await state.clear()

    bot = callback.message.bot

    async def _on_paid(pay_data: dict) -> None:
        await fulfill_paid_order(bot, order_id, pay_data)

    async def _on_fail(reason: str) -> None:
        await expire_unpaid_order(bot, user.id, order_id, reason)

    _robux_qr_tasks[user.id] = asyncio.create_task(
        wait_for_paid_and_fulfill(
            tran_id=tran_id,
            on_paid=_on_paid,
            on_terminal_fail=_on_fail,
            interval_sec=5,
            max_attempts=max(1, ROBUX_QR_TTL_SECONDS // 5),
            md5=md5_hash,
        )
    )


# --- Shop -> Package -> ID ---


@router.callback_query(F.data == "game_paused_alert")
async def cb_game_paused_alert(callback: CallbackQuery) -> None:
    await callback.answer(
        "⏸️ ហ្គេមនេះកំពុងផ្អាកលក់បណ្ដោះអាសន្ន! សូមរង់ចាំបើកដំណើរការវិញ។",
        show_alert=True,
    )


@router.callback_query(F.data == "open_shop")
async def cb_open_shop(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.message.edit_text(
        shop_category_message(),
        parse_mode="HTML",
        reply_markup=products_inline_keyboard(),
    )
    await callback.answer()


@router.callback_query(F.data == "prod_mlbb")
async def cb_mlbb(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    user = callback.from_user
    db_user = get_user(user.id) if user else None
    bal = float(db_user["balance"]) if db_user else 0.0
    ml_paused = is_game_paused("Mobile Legends")
    base_text = price_list_message("MOBILE LEGENDS", MLBB_PACKAGES, bal)
    text = (
        f"{base_text}\n\n⏸️ <b>ស្ថានភាព៖ កំពុងផ្អាកលក់បណ្ដោះអាសន្ន</b>"
        if ml_paused
        else base_text
    )
    await callback.message.edit_text(
        text,
        parse_mode="HTML",
        reply_markup=packages_inline_keyboard("buy_ml", MLBB_PACKAGES, is_paused=ml_paused),
    )
    await callback.answer()


@router.callback_query(F.data == "prod_ff")
async def cb_ff(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    user = callback.from_user
    db_user = get_user(user.id) if user else None
    bal = float(db_user["balance"]) if db_user else 0.0
    ff_paused = is_game_paused("Free Fire")
    base_text = price_list_message("FREE FIRE", FF_PACKAGES, bal)
    text = (
        f"{base_text}\n\n⏸️ <b>ស្ថានភាព៖ កំពុងផ្អាកលក់បណ្ដោះអាសន្ន</b>"
        if ff_paused
        else base_text
    )
    await callback.message.edit_text(
        text,
        parse_mode="HTML",
        reply_markup=packages_inline_keyboard("buy_ff", FF_PACKAGES, is_paused=ff_paused),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("buy_ml_"))
async def cb_buy_ml(callback: CallbackQuery, state: FSMContext) -> None:
    if is_game_paused("Mobile Legends"):
        await callback.answer(
            "⏸️ Mobile Legends កំពុងផ្អាកបណ្ដោះអាសន្ន! សូមរង់ចាំបើកដំណើរការវិញ។",
            show_alert=True,
        )
        return

    code = callback.data.removeprefix("buy_ml_")
    pkg = next((p for p in MLBB_PACKAGES if p[0] == code), None)
    if not pkg:
        await callback.answer("រកមិនឃើញកញ្ចប់", show_alert=True)
        return

    product_code, label, price = pkg
    await state.set_state(ShopStates.waiting_mlbb_id)
    await state.update_data(
        game="Mobile Legends",
        product_code=product_code,
        package_name=label,
        price=price,
    )
    await callback.message.edit_text(
        f"⚔️ <b>Mobile Legends — {label}</b> (<b>${price:.2f}</b>)\n\n"
        f"សូមវាយ <b>User ID</b> និង <b>Zone ID</b> របស់អ្នក\n"
        f"(ឧទាហរណ៍៖ <code>12345678 2026</code>)",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="⬅️ Back", callback_data="prod_mlbb")]]
        ),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("buy_ff_"))
async def cb_buy_ff(callback: CallbackQuery, state: FSMContext) -> None:
    if is_game_paused("Free Fire"):
        await callback.answer(
            "⏸️ Free Fire កំពុងផ្អាកបណ្ដោះអាសន្ន! សូមរង់ចាំបើកដំណើរការវិញ។",
            show_alert=True,
        )
        return

    code = callback.data.removeprefix("buy_ff_")
    pkg = next((p for p in FF_PACKAGES if p[0] == code), None)
    if not pkg:
        await callback.answer("រកមិនឃើញកញ្ចប់", show_alert=True)
        return

    product_code, label, price = pkg
    await state.set_state(ShopStates.waiting_ff_id)
    await state.update_data(
        game="Free Fire",
        product_code=product_code,
        package_name=label,
        price=price,
    )
    await callback.message.edit_text(
        f"🔥 <b>Free Fire — {label}</b> (<b>${price:.2f}</b>)\n\n"
        f"សូមវាយ <b>Player ID</b> របស់អ្នក៖",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="⬅️ Back", callback_data="prod_ff")]]
        ),
    )
    await callback.answer()


# --- Admin Panel Callbacks & FSM Handlers ---


@router.callback_query(F.data == "back_home")
async def cb_back_home(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    user = callback.from_user
    if not user:
        await callback.answer()
        return
    db_user = get_user(user.id)
    bal = float(db_user["balance"]) if db_user else 0.0
    await callback.message.edit_text(
        welcome_message(full_name=user.full_name, user_id=user.id, balance=bal),
        parse_mode="HTML",
    )
    await callback.message.answer(
        "ត្រឡប់ទៅម៉ឺនុយដើមវិញ។",
        reply_markup=main_menu_keyboard(user.id),
    )
    await callback.answer()


@router.callback_query(F.data == "adm_home")
async def cb_adm_home(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    uid = callback.from_user.id if callback.from_user else None
    if not is_admin(uid):
        await callback.answer("⛔ សម្រាប់តែ Admin", show_alert=True)
        return
    total_users, total_orders = get_stats()
    sup_bal = await asyncio.to_thread(fetch_kaize_balance_text)
    await callback.message.edit_text(
        admin_panel_message(total_users, total_orders, sup_bal),
        parse_mode="HTML",
        reply_markup=admin_panel_keyboard(),
    )
    await callback.answer()


@router.callback_query(F.data == "adm_check_bal")
async def cb_adm_check_bal(callback: CallbackQuery) -> None:
    uid = callback.from_user.id if callback.from_user else None
    if not is_admin(uid):
        await callback.answer("⛔ សម្រាប់តែ Admin", show_alert=True)
        return
    await callback.answer("⏳ កំពុងឆែក Kaize Balance...")
    bal_text, raw = await asyncio.to_thread(get_kaize_balance_summary)
    name = escape(str(raw.get("name") or "")) if isinstance(raw, dict) else ""
    name_line = f"\n• Account: <b>{name}</b>" if name else ""
    await callback.message.answer(
        f"🏦 <b>Kaize Topup Balance</b>{name_line}\n• Status: <code>{escape(bal_text)}</code>",
        parse_mode="HTML",
        reply_markup=back_to_admin_keyboard(),
    )


@router.callback_query(F.data == "adm_self_topup")
async def cb_adm_self_topup(callback: CallbackQuery) -> None:
    uid = callback.from_user.id if callback.from_user else None
    if not is_admin(uid):
        await callback.answer("⛔ សម្រាប់តែ Admin", show_alert=True)
        return
    await callback.message.edit_text(
        "💰 <b>បញ្ចូលលុយខ្លួនឯង (Bot Balance)</b>\nជ្រើសរើសចំនួន៖",
        parse_mode="HTML",
        reply_markup=self_topup_keyboard(),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("self_add_"))
async def cb_self_add(callback: CallbackQuery) -> None:
    user = callback.from_user
    if not user or not is_admin(user.id):
        await callback.answer("⛔ សម្រាប់តែ Admin", show_alert=True)
        return
    try:
        amount = float(callback.data.removeprefix("self_add_"))
    except ValueError:
        await callback.answer("មិនត្រឹមត្រូវ", show_alert=True)
        return
    upsert_user(user.id, user.username, user.full_name)
    add_balance(user.id, amount)
    db_user = get_user(user.id)
    new_bal = float(db_user["balance"]) if db_user else amount
    await callback.answer(f"✅ បន្ថែម +${amount:.2f}", show_alert=True)
    await callback.message.edit_text(
        f"✅ បានបន្ថែម <b>+${amount:.2f}</b> ទៅ Balance របស់អ្នក។\n• Balance ថ្មី: <b>${new_bal:.2f}</b>",
        parse_mode="HTML",
        reply_markup=back_to_admin_keyboard(),
    )


@router.callback_query(F.data == "adm_user_topup")
async def cb_adm_user_topup(callback: CallbackQuery, state: FSMContext) -> None:
    uid = callback.from_user.id if callback.from_user else None
    if not is_admin(uid):
        await callback.answer("⛔ សម្រាប់តែ Admin", show_alert=True)
        return
    await state.set_state(AdminStates.waiting_user_topup_id)
    await callback.message.edit_text(
        "🎁 <b>បញ្ចូលលុយឱ្យអតិថិជន</b>\nសូមវាយ <b>User ID</b> (Telegram ID) របស់អតិថិជន៖",
        parse_mode="HTML",
        reply_markup=back_to_admin_keyboard(),
    )
    await callback.answer()


@router.message(AdminStates.waiting_user_topup_id)
async def got_user_topup_id(message: Message, state: FSMContext) -> None:
    if not is_admin(message.from_user.id if message.from_user else None):
        return
    raw_id = (message.text or "").strip()
    if not raw_id.isdigit():
        await message.answer("⚠️ សូមវាយ User ID ជាលេខ។")
        return
    target_id = int(raw_id)
    if not get_user(target_id):
        await message.answer("⚠️ រកមិនឃើញ User ID នេះក្នុង database ទេ។")
        return
    await state.update_data(target_user_id=target_id)
    await state.set_state(AdminStates.waiting_user_topup_amount)
    await message.answer(
        f"សូមវាយចំនួនទឹកប្រាក់ (USD) ដែលចង់បន្ថែមឱ្យ <code>{target_id}</code>៖",
        parse_mode="HTML",
    )


@router.message(AdminStates.waiting_user_topup_amount)
async def got_user_topup_amount(message: Message, state: FSMContext) -> None:
    if not is_admin(message.from_user.id if message.from_user else None):
        return
    try:
        amount = round(float((message.text or "").strip()), 2)
    except ValueError:
        await message.answer(
            "⚠️ សូមវាយលេខត្រឹមត្រូវ (ឧទាហរណ៍ <code>5</code> ឬ <code>10.5</code>)។",
            parse_mode="HTML",
        )
        return
    if amount <= 0:
        await message.answer("⚠️ ចំនួនត្រូវធំជាង 0។")
        return
    data = await state.get_data()
    target_id = int(data["target_user_id"])
    add_balance(target_id, amount)
    await state.clear()
    db_user = get_user(target_id)
    bal = float(db_user["balance"]) if db_user else amount
    await message.answer(
        f"✅ បញ្ចូល <b>+${amount:.2f}</b> ឱ្យ <code>{target_id}</code> បានជោគជ័យ (Balance: <b>${bal:.2f}</b>)។",
        parse_mode="HTML",
        reply_markup=back_to_admin_keyboard(),
    )


@router.callback_query(F.data == "adm_users_orders")
async def cb_adm_users_orders(callback: CallbackQuery) -> None:
    uid = callback.from_user.id if callback.from_user else None
    if not is_admin(uid):
        await callback.answer("⛔ សម្រាប់តែ Admin", show_alert=True)
        return
    await callback.message.edit_text(
        "📋 <b>ជ្រើសរើសអតិថិជនដើម្បីមើលប្រវត្តិ Order</b>",
        parse_mode="HTML",
        reply_markup=users_orders_list_keyboard(),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("adm_view_user_"))
async def cb_adm_view_user(callback: CallbackQuery) -> None:
    uid = callback.from_user.id if callback.from_user else None
    if not is_admin(uid):
        await callback.answer("⛔ សម្រាប់តែ Admin", show_alert=True)
        return
    raw_id = callback.data.removeprefix("adm_view_user_")
    if not raw_id.isdigit():
        await callback.answer("មិនត្រឹមត្រូវ", show_alert=True)
        return
    target_id = int(raw_id)
    orders = get_user_orders(target_id)
    await callback.message.edit_text(
        f"📦 <b>Orders របស់ User <code>{target_id}</code></b>\n\n{orders_message(orders)}",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="⬅️ Back", callback_data="adm_users_orders")]]
        ),
    )
    await callback.answer()


@router.callback_query(F.data == "adm_broadcast")
async def cb_adm_broadcast(callback: CallbackQuery, state: FSMContext) -> None:
    uid = callback.from_user.id if callback.from_user else None
    if not is_admin(uid):
        await callback.answer("⛔ សម្រាប់តែ Admin", show_alert=True)
        return
    await state.set_state(AdminStates.waiting_broadcast_message)
    await callback.message.edit_text(
        "📢 ផ្ញើសារទៅ Member ទាំងអស់៖ សូមវាយសារដែលចង់ផ្ញើ។",
        reply_markup=back_to_admin_keyboard(),
    )
    await callback.answer()


@router.message(AdminStates.waiting_broadcast_message)
async def got_broadcast_message(message: Message, state: FSMContext) -> None:
    if not is_admin(message.from_user.id if message.from_user else None):
        return
    text = (message.text or "").strip()
    await state.clear()
    if not text:
        await message.answer("⚠️ សារទទេ។")
        return
    user_ids = get_all_user_ids()
    sent = 0
    for uid in user_ids:
        try:
            await message.bot.send_message(chat_id=uid, text=text, parse_mode="HTML")
            sent += 1
        except Exception:
            continue
    await message.answer(
        f"✅ បានផ្ញើសារទៅ <b>{sent}/{len(user_ids)}</b> members។",
        parse_mode="HTML",
        reply_markup=back_to_admin_keyboard(),
    )


@router.callback_query(F.data == "adm_pause_menu")
async def cb_adm_pause_menu(callback: CallbackQuery) -> None:
    uid = callback.from_user.id if callback.from_user else None
    if not is_admin(uid):
        await callback.answer("⛔ សម្រាប់តែ Admin", show_alert=True)
        return
    await callback.message.edit_text(
        "⏸️ <b>គ្រប់គ្រងការផ្អាក/បើកហ្គេម</b>",
        parse_mode="HTML",
        reply_markup=pause_games_keyboard(),
    )
    await callback.answer()


@router.callback_query(F.data == "adm_toggle_mlbb")
async def cb_adm_toggle_mlbb(callback: CallbackQuery) -> None:
    if not is_admin(callback.from_user.id if callback.from_user else None):
        await callback.answer("⛔ សម្រាប់តែ Admin", show_alert=True)
        return
    set_game_paused("Mobile Legends", not is_game_paused("Mobile Legends"))
    await callback.message.edit_reply_markup(reply_markup=pause_games_keyboard())
    await callback.answer("✅ បានប្ដូរស្ថានភាព Mobile Legends")


@router.callback_query(F.data == "adm_toggle_ff")
async def cb_adm_toggle_ff(callback: CallbackQuery) -> None:
    if not is_admin(callback.from_user.id if callback.from_user else None):
        await callback.answer("⛔ សម្រាប់តែ Admin", show_alert=True)
        return
    set_game_paused("Free Fire", not is_game_paused("Free Fire"))
    await callback.message.edit_reply_markup(reply_markup=pause_games_keyboard())
    await callback.answer("✅ បានប្ដូរស្ថានភាព Free Fire")


@router.callback_query(F.data == "adm_toggle_robux")
async def cb_adm_toggle_robux(callback: CallbackQuery) -> None:
    if not is_admin(callback.from_user.id if callback.from_user else None):
        await callback.answer("⛔ សម្រាប់តែ Admin", show_alert=True)
        return
    set_game_paused("Roblox", not is_game_paused("Roblox"))
    await callback.message.edit_reply_markup(reply_markup=pause_games_keyboard())
    await callback.answer("✅ បានប្ដូរស្ថានភាព Robux Send")


@router.callback_query(F.data == "adm_ban")
async def cb_adm_ban(callback: CallbackQuery, state: FSMContext) -> None:
    if not is_admin(callback.from_user.id if callback.from_user else None):
        await callback.answer("⛔ សម្រាប់តែ Admin", show_alert=True)
        return
    await state.set_state(AdminStates.waiting_ban_user_id)
    await callback.message.edit_text(
        "🚫 សូមវាយ <b>User ID</b> ដែលចង់ Ban៖",
        parse_mode="HTML",
        reply_markup=back_to_admin_keyboard(),
    )
    await callback.answer()


@router.message(AdminStates.waiting_ban_user_id)
async def got_ban_user_id(message: Message, state: FSMContext) -> None:
    if not is_admin(message.from_user.id if message.from_user else None):
        return
    raw_id = (message.text or "").strip()
    await state.clear()
    if not raw_id.isdigit():
        await message.answer("⚠️ User ID ត្រូវតែជាលេខ។")
        return
    set_ban_status(int(raw_id), True)
    await message.answer(
        f"🚫 បាន Ban User <code>{raw_id}</code>។",
        parse_mode="HTML",
        reply_markup=back_to_admin_keyboard(),
    )


@router.callback_query(F.data == "adm_unban")
async def cb_adm_unban(callback: CallbackQuery, state: FSMContext) -> None:
    if not is_admin(callback.from_user.id if callback.from_user else None):
        await callback.answer("⛔ សម្រាប់តែ Admin", show_alert=True)
        return
    await state.set_state(AdminStates.waiting_unban_user_id)
    await callback.message.edit_text(
        "✅ សូមវាយ <b>User ID</b> ដែលចង់ Unban៖",
        parse_mode="HTML",
        reply_markup=back_to_admin_keyboard(),
    )
    await callback.answer()


@router.message(AdminStates.waiting_unban_user_id)
async def got_unban_user_id(message: Message, state: FSMContext) -> None:
    if not is_admin(message.from_user.id if message.from_user else None):
        return
    raw_id = (message.text or "").strip()
    await state.clear()
    if not raw_id.isdigit():
        await message.answer("⚠️ User ID ត្រូវតែជាលេខ។")
        return
    set_ban_status(int(raw_id), False)
    await message.answer(
        f"✅ បាន Unban User <code>{raw_id}</code>។",
        parse_mode="HTML",
        reply_markup=back_to_admin_keyboard(),
    )
