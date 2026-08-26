"""
创建第一个管理员用户。
用法：
    source .venv/bin/activate
    python scripts/init_admin.py admin 管理员 password123
"""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.database import SessionLocal, engine, Base
from app.models import User
from app.auth import get_password_hash


def main():
    if len(sys.argv) != 4:
        print("Usage: python scripts/init_admin.py <username> <display_name> <password>")
        sys.exit(1)

    username, display_name, password = sys.argv[1:]

    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        existing = db.query(User).filter(User.username == username).first()
        if existing:
            print(f"User '{username}' already exists.")
            sys.exit(0)

        user = User(
            username=username,
            display_name=display_name,
            password_hash=get_password_hash(password),
            role="admin",
            is_active=1,
        )
        db.add(user)
        db.commit()
        print(f"Admin user '{username}' created successfully.")
    finally:
        db.close()


if __name__ == "__main__":
    main()
