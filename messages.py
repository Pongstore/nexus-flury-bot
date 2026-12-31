from html import escape

STORE_NAME = "NEXUS FLURY STORE BOT"

FF_PACKAGES = [
    ("FFKH_WEEKLY_LITE", "Weekly Lite", 0.39),
    ("FFKH_100DM", "100 Diamonds", 0.99),
    ("FFKH_WEEKLY", "Weekly Pass", 1.70),
    ("FFKH_205DM", "205 Diamonds", 1.99),
    ("FFKH_650DM", "650 Diamonds", 5.95),
    ("FFKH_MONTHLY", "Monthly Pass", 8.50),
    ("FFKH_1100DM", "1100 Diamonds", 9.75),
    ("FFKH_2250DM", "2250 Diamonds", 19.50),
]

MLBB_PACKAGES = [
    ("MLBB_55", "55 Diamonds", 0.89),
    ("MLBB_Weekly_Elite_Pack", "Weekly Elite Pack", 0.99),
    ("MLBB_Diamond_Pass", "Diamond Pass", 0.95),
    ("MLBB_86", "86 Diamonds", 1.29),
    ("MLBB_Weekly", "Weekly Pass", 1.69),
    ("MLBB_165", "165 Diamonds", 2.45),
    ("MLBB_172", "172 Diamonds", 2.55),
    ("MLBB_257", "257 Diamonds", 3.77),
    ("MLBB_275", "275 Diamonds", 3.87),
    ("MLBB_Monthly_Elite_Pack", "Monthly Elite Pack", 3.85),
    ("MLBB_343", "343 Diamonds", 4.76),
    ("MLBB_344", "344 Diamonds", 4.79),
    ("MLBB_429", "429 Diamonds", 6.13),
    ("MLBB_430", "430 Diamonds", 6.15),
    ("MLBB_514", "514 Diamonds", 7.65),
    ("MLBB_516", "516 Diamonds", 7.68),
    ("MLBB_565", "565 Diamonds", 8.36),
    ("MLBB_Twilight", "Twilight Pass", 8.75),
    ("MLBB_600", "600 Diamonds", 8.50),
    ("MLBB_602", "602 Diamonds", 8.54),
]


def welcome_message(full_name: str, user_id: int, balance: float = 0.00) -> str:
    safe_name = escape(full_name or "Gamer")
    return (
        f"╔══════════════════════════════╗\n"
        f"   ⚡ <b>{STORE_NAME}</b> ⚡\n"
        f"╚══════════════════════════════╝\n\n"
        f"👋 Hello, <b>{safe_name}</b>!\n"
        f"🆔 ID: <code>{user_id}</code>\n"
        f"💰 Balance: <b>${balance:.2f}</b>\n\n"
        f"╭──────────────────────────────╮\n"
        f"│ 🛍️ <b>ផលិតផល</b> - Mobile Legends & FF│\n"
        f"│ 💳 <b>បញ្ចូលទឹកប្រាក់</b> - QR / Balance │\n"
        f"│ 📦 <b>ការបញ្ជាទិញ</b> - ឆែក Order       │\n"
        f"│ 👤 <b>គណនី</b> - ព័ត៌មានគណនី         │\n"
        f"╰──────────────────────────────╯\n\n"
        f"👇 <i>សូមជ្រើសរើសប៊ូតុងខាងក្រោម៖</i>"
    )


def shop_category_message() -> str:
    return (
        f"╔══════════════════════════════╗\n"
        f"     🛍️ <b>ជ្រើសរើសផលិតផល</b> 🛍️\n"
        f"╚══════════════════════════════╝\n\n"
        f"🎮 សូមជ្រើសរើសហ្គេមដើម្បីមើល Price List:\n"
        f"  • ⚔️ <b>Mobile Legends</b> (ID + Zone ID)\n"
        f"  • 🔥 <b>Free Fire</b> (Player ID)"
    )


def price_list_message(game_title: str, packages: list[tuple[str, str, float]], balance: float) -> str:
    lines = [
        f"╔══════════════════════════════╗",
        f"   💎 <b>{escape(game_title)}</b> 💎",
        f"╚══════════════════════════════╝",
        f"💰 Balance របស់អ្នក: <b>${balance:.2f}</b>\n",
    ]
    for _, label, price in packages:
        lines.append(f"  ▪ <b>{escape(label)}</b> — <b>${price:.2f}</b>")
    lines.append("\n👇 <i>ចុចលើកញ្ចប់ខាងក្រោមដើម្បីទិញ៖</i>")
    return "\n".join(lines)


def deposit_message(balance: float = 0.00) -> str:
    return (
        f"╔══════════════════════════════╗\n"
        f"     💳 <b>បញ្ចូលទឹកប្រាក់</b> 💳\n"
        f"╚══════════════════════════════╝\n\n"
        f"💰 សមតុល្យបច្ចុប្បន្ន: <b>${balance:.2f}</b>\n\n"
        f"ជ្រើសរើសចំនួនទឹកប្រាក់ ឬវាយចំនួនផ្ទាល់\n"
        f"ដើម្បីបង្កើត QR ទូទាត់។"
    )


def orders_message(orders: list[dict]) -> str:
    if not orders:
        return (
            f"╔══════════════════════════════╗\n"
            f"       📦 <b>ការបញ្ជាទិញ</b> 📦\n"
            f"╚══════════════════════════════╝\n\n"
            f"📭 អ្នកមិនទាន់មានប្រវត្តិបញ្ជាទិញនៅឡើយទេ។"
        )
    lines = [
        f"╔══════════════════════════════╗",
        f"       📦 <b>ការបញ្ជាទិញ</b> 📦",
        f"╚══════════════════════════════╝\n",
    ]
    for o in orders:
        lines.append(
            f"• #{o['id']} | <b>{escape(o['game'])}</b> - {escape(o['package_name'])} "
            f"(<b>${o['price']:.2f}</b>) — <code>{escape(o['status'])}</code>"
        )
    return "\n".join(lines)


def account_message(full_name: str, user_id: int, username: str | None, balance: float = 0.00) -> str:
    safe_name = escape(full_name or "Gamer")
    handle = f"@{escape(username)}" if username else "មិនមាន"
    return (
        f"╔══════════════════════════════╗\n"
        f"       👤 <b>ព័ត៌មានគណនី</b> 👤\n"
        f"╚══════════════════════════════╝\n\n"
        f"• ឈ្មោះ: <b>{safe_name}</b>\n"
        f"• Username: {handle}\n"
        f"• User ID: <code>{user_id}</code>\n"
        f"• សមតុល្យ: <b>${balance:.2f}</b>"
    )


def admin_panel_message(total_users: int, total_orders: int, supplier_balance: str) -> str:
    return (
        f"╔══════════════════════════════╗\n"
        f"      🛡️ <b>ADMIN PANEL</b> 🛡️\n"
        f"╚══════════════════════════════╝\n\n"
        f"👥 អ្នកប្រើប្រាស់សរុប: <b>{total_users}</b>\n"
        f"📦 ការបញ្ជាទិញសរុប: <b>{total_orders}</b>\n"
        f"🏦 Kaize Topup Balance: <b>{escape(supplier_balance)}</b>\n\n"
        f"<i>ជ្រើសរើសមុខងារគ្រប់គ្រងខាងក្រោម៖</i>"
    )
