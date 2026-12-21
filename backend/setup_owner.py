"""Provision missing local credentials without printing or rotating secrets."""
from pathlib import Path
from secrets import token_urlsafe
from dotenv import dotenv_values, set_key


def provision(path):
    values = dotenv_values(path, interpolate=False)
    if not values.get("USER_API_TOKEN"):
        set_key(str(path), "USER_API_TOKEN", token_urlsafe(32))
    if not values.get("DEVICE_TOKEN") and not values.get("WEBHOOK_TOKEN"):
        set_key(str(path), "DEVICE_TOKEN", token_urlsafe(32))


if __name__ == "__main__":
    provision(Path(__file__).with_name(".env"))
    print("Local configuration ready. Use USER_API_TOKEN from backend/.env for owner login.")

