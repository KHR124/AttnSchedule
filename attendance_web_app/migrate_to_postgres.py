import argparse
import os
from pathlib import Path

from sqlalchemy import MetaData, Table, create_engine, func, inspect, select
from sqlalchemy.engine import Engine, URL, make_url
from sqlalchemy.sql.sqltypes import Integer

from config import Config
from database import db
import models

APP_MODELS = (
    models.DayOffRecord,
    models.LeaveRecord,
    models.Location,
    models.MonthlyDayOffRule,
    models.Staff,
    models.TotalLate,
    models.User,
    models.UserPermission,
)
APP_TABLE_NAMES = {model.__tablename__ for model in APP_MODELS}


def copy_sqlite_data(source_path: Path, target_engine: Engine):
    if not source_path.is_file():
        raise FileNotFoundError(
            f"SQLite database not found: {source_path}"
        )

    source_engine = create_engine(
        URL.create(
            "sqlite",
            database=str(source_path.resolve()),
        )
    )
    try:
        db.metadata.create_all(target_engine)
        source_tables = set(inspect(source_engine).get_table_names())
        target_tables = [
            table
            for table in db.metadata.sorted_tables
            if table.name in APP_TABLE_NAMES
        ]
        tables = [
            table
            for table in target_tables
            if table.name in source_tables
        ]
        if not tables:
            raise RuntimeError(
                "The SQLite database contains no attendance app tables."
            )

        with source_engine.connect() as source_connection:
            with target_engine.begin() as target_connection:
                nonempty_tables = [
                    table.name
                    for table in target_tables
                    if target_connection.execute(
                        select(func.count()).select_from(table)
                    ).scalar_one()
                ]
                if nonempty_tables:
                    raise RuntimeError(
                        "PostgreSQL already contains data in app tables "
                        f"({', '.join(nonempty_tables)}); refusing to merge."
                    )

                copied_rows = {}
                for table in tables:
                    source_table = Table(
                        table.name,
                        MetaData(),
                        autoload_with=source_engine,
                    )
                    rows = source_connection.execute(
                        select(source_table)
                    ).mappings().all()
                    if rows:
                        target_columns = set(table.c.keys())
                        target_connection.execute(
                            table.insert(),
                            [
                                {
                                    key: value
                                    for key, value in row.items()
                                    if key in target_columns
                                }
                                for row in rows
                            ],
                        )
                    copied_rows[table.name] = len(rows)

                if target_engine.dialect.name == "postgresql":
                    for table in tables:
                        primary_key = list(table.primary_key.columns)
                        if len(primary_key) != 1:
                            continue
                        column = primary_key[0]
                        if not isinstance(column.type, Integer):
                            continue
                        maximum = target_connection.execute(
                            select(func.max(column))
                        ).scalar_one()
                        if maximum is None:
                            continue
                        sequence_name = target_connection.execute(
                            select(
                                func.pg_get_serial_sequence(
                                    table.fullname,
                                    column.name,
                                )
                            )
                        ).scalar_one()
                        if sequence_name:
                            target_connection.execute(
                                select(
                                    func.setval(
                                        sequence_name,
                                        maximum,
                                        True,
                                    )
                                )
                            )

                for table in tables:
                    target_count = target_connection.execute(
                        select(func.count()).select_from(table)
                    ).scalar_one()
                    if target_count != copied_rows[table.name]:
                        raise RuntimeError(
                            f"Row count verification failed for {table.name}: "
                            f"copied {copied_rows[table.name]}, found "
                            f"{target_count} in PostgreSQL."
                        )
        return copied_rows
    finally:
        source_engine.dispose()


def main():
    parser = argparse.ArgumentParser(
        description="Copy the local attendance SQLite database to PostgreSQL."
    )
    parser.add_argument(
        "--sqlite-path",
        type=Path,
        default=Path(__file__).parent / "instance" / "attendance.db",
        help="Path to the local SQLite database.",
    )
    args = parser.parse_args()

    if not os.environ.get("DATABASE_URL"):
        parser.error("Set DATABASE_URL to the destination PostgreSQL URL.")

    database_url = Config.SQLALCHEMY_DATABASE_URI
    if make_url(database_url).get_backend_name() != "postgresql":
        parser.error("DATABASE_URL must point to a PostgreSQL database.")

    target_engine = create_engine(database_url)
    try:
        copied_rows = copy_sqlite_data(args.sqlite_path, target_engine)
    finally:
        target_engine.dispose()

    for table_name, row_count in copied_rows.items():
        print(f"{table_name}: {row_count} rows copied")


if __name__ == "__main__":
    main()
