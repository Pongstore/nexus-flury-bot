import asyncio
import logging
import os
from pathlib import Path
from aiogram import Bot, Dispatcher
from dotenv import load_dotenv

# Load .env មុនគេ មុនពេល import bot / payment / security
load_dotenv(Path(__file__).resolve().with_name(".env"), override=True)

from bot import router
from security import BanAndSpamMiddleware, security_router


async def main() -> None:
  logging.basicConfig(level=logging.INFO)
  bot_token = os.getenv("BOT_TOKEN", "").strip()
  if not bot_token:
    raise ValueError("Missing BOT_TOKEN in .env")

  bot = Bot(token=bot_token)
  dp = Dispatcher()

  # ភ្ជាប់ Middleware សុវត្ថិភាព និង Router សម្រាប់ប៊ូតុង Report / Ban / Unban
  dp.message.outer_middleware(BanAndSpamMiddleware())
  dp.callback_query.outer_middleware(BanAndSpamMiddleware())
  dp.include_router(security_router)
  dp.include_router(router)

  await dp.start_polling(bot)


if __name__ == "__main__":
  asyncio.run(main())
