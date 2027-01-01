"""Prints a one-time pairing text for the phone:  python -m haitham_bot.pair"""
import os

from .config import DATA_DIR
from .db import DB
from .security import Auth, ensure_cert, pairing_string

if __name__ == "__main__":
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    _, _, fp = ensure_cert(DATA_DIR)
    code = Auth(DB(DATA_DIR / "bot.db")).new_code()
    print("\n" + pairing_string(os.environ.get("HB_PUBLIC_HOST", "127.0.0.1"), int(os.environ.get("HB_PUBLIC_PORT", "8443")), fp, code))
    print("\nانسخ السطر أعلاه والصقه في التطبيق. صالح لمرة واحدة ولمدة 30 دقيقة.\n")
