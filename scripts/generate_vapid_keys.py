#!/usr/bin/env python3
"""生成 Web Push VAPID 密钥对，写入 data/ 目录的 PEM 文件。"""

from pathlib import Path
from py_vapid import Vapid

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)

PRIVATE_PATH = DATA_DIR / "vapid_private.pem"
PUBLIC_PATH = DATA_DIR / "vapid_public.pem"


def main():
    vapid = Vapid()
    vapid.generate_keys()

    PRIVATE_PATH.write_bytes(vapid.private_pem())
    PUBLIC_PATH.write_bytes(vapid.public_pem())

    print(f"私钥已写入: {PRIVATE_PATH}")
    print(f"公钥已写入: {PUBLIC_PATH}")
    print()
    print("公钥内容（用于浏览器订阅）：")
    print(vapid.public_pem().decode("utf-8").strip())
    print()
    print("# 如需自定义路径，可在 .env 中配置：")
    print(f"# VAPID_PRIVATE_KEY_PATH={PRIVATE_PATH}")
    print(f"# VAPID_PUBLIC_KEY_PATH={PUBLIC_PATH}")
    print("# VAPID_CLAIMS_SUB=mailto:admin@example.com")
    print()
    print("# 注意：")
    print("# 1. 公钥会下发给浏览器订阅，私钥只保存在服务器。")
    print("# 2. 密钥变化会导致已有 Push Subscription 失效，生成后请勿随意更换。")


if __name__ == "__main__":
    main()
