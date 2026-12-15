import tempfile
import unittest
from pathlib import Path

from sqlalchemy import create_engine, select

from database import db
from migrate_to_postgres import copy_sqlite_data
from models import Location, Staff, User, UserPermission


class CopySqliteDataTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.source_path = self.root / "source.db"
        self.source_engine = create_engine(
            f"sqlite:///{self.source_path.as_posix()}"
        )
        self.target_engine = create_engine(
            f"sqlite:///{(self.root / 'target.db').as_posix()}"
        )
        db.metadata.create_all(self.source_engine)

    def tearDown(self):
        self.source_engine.dispose()
        self.target_engine.dispose()
        self.temp_dir.cleanup()

    def test_copies_records_and_preserves_integer_ids(self):
        with self.source_engine.begin() as connection:
            connection.execute(
                Location.__table__.insert(),
                {
                    "code": "LOC1",
                    "name": "Location One",
                    "shifts": "A",
                    "shift": "A",
                    "contract_staff_amount": 1,
                    "staff_variance": 0,
                    "is_active": True,
                },
            )
            connection.execute(
                Staff.__table__.insert(),
                {
                    "id": "S1",
                    "name": "Staff One",
                    "gender": "F",
                    "shift": "A",
                    "location_code": "LOC1",
                },
            )
            connection.execute(
                User.__table__.insert(),
                {
                    "id": 24,
                    "username": "admin",
                    "password_hash": "test-hash",
                    "is_admin": True,
                    "is_active": True,
                },
            )
            connection.execute(
                UserPermission.__table__.insert(),
                {
                    "id": 31,
                    "user_id": 24,
                    "section": "staff",
                    "can_view": True,
                    "can_edit": False,
                },
            )

        copied = copy_sqlite_data(self.source_path, self.target_engine)

        self.assertEqual(copied["location"], 1)
        self.assertEqual(copied["staff"], 1)
        self.assertEqual(copied["users"], 1)
        self.assertEqual(copied["user_permissions"], 1)
        with self.target_engine.connect() as connection:
            staff = connection.execute(
                select(Staff.__table__)
            ).mappings().one()
            permission = connection.execute(
                select(UserPermission.__table__)
            ).mappings().one()
        self.assertEqual(staff["location_code"], "LOC1")
        self.assertEqual(permission["id"], 31)
        self.assertEqual(permission["user_id"], 24)

    def test_refuses_to_merge_into_nonempty_database(self):
        db.metadata.create_all(self.target_engine)
        with self.target_engine.begin() as connection:
            connection.execute(
                Location.__table__.insert(),
                {
                    "code": "EXISTING",
                    "name": "Existing",
                    "shifts": "A",
                    "shift": "A",
                    "contract_staff_amount": 0,
                    "staff_variance": 0,
                    "is_active": True,
                },
            )

        with self.assertRaisesRegex(RuntimeError, "refusing to merge"):
            copy_sqlite_data(self.source_path, self.target_engine)


if __name__ == "__main__":
    unittest.main()
