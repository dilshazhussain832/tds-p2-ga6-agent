from telethon.sync import TelegramClient
from telethon.sessions import StringSession

api_id = int(input("Enter TG_API_ID: ").strip())
api_hash = input("Enter TG_API_HASH: ").strip()

with TelegramClient(StringSession(), api_id, api_hash) as client:
    print("\n=== COPY THIS TG_SESSION SECRET ===")
    print(client.session.save())
    print("===================================")
