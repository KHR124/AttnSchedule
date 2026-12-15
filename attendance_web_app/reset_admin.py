from getpass import getpass

from werkzeug.security import generate_password_hash

from app import app
from database import db
from models import User


def main():
    username = input("Administrator username: ").strip().lower()

    with app.app_context():
        user = User.query.filter_by(username=username, is_admin=True).first()
        if user is None:
            raise SystemExit("No administrator account found for that username.")

        reactivate = False
        if not user.is_active:
            answer = input(
                "This administrator is disabled. Reactivate it? (y/N): "
            ).strip().lower()
            if answer != "y":
                raise SystemExit("Password reset cancelled.")
            reactivate = True

        password = getpass("New password (at least 10 characters): ")
        confirmation = getpass("Confirm new password: ")
        if len(password) < 10:
            raise SystemExit("Password must be at least 10 characters.")
        if password != confirmation:
            raise SystemExit("Passwords do not match.")

        user.password_hash = generate_password_hash(password)
        if reactivate:
            user.is_active = True
        db.session.commit()

    print("Administrator password updated. You can now sign in.")


if __name__ == "__main__":
    main()
