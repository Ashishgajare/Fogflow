import argparse
import json
import os
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from simulation.database import SimulationDatabase


DEFAULT_DATABASE = Path(__file__).parent / "instance" / "fogflow.sqlite3"


def _utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


def backup_database(source_path: Path, backup_path: Path) -> Path:
    source_path = source_path.resolve()
    backup_path = backup_path.resolve()
    if source_path == backup_path:
        raise ValueError("Backup destination must differ from the database path.")
    if not source_path.is_file():
        raise FileNotFoundError(f"Database does not exist: {source_path}")
    if backup_path.exists():
        raise FileExistsError(f"Backup already exists: {backup_path}")
    backup_path.parent.mkdir(parents=True, exist_ok=True)

    created = False
    try:
        with closing(sqlite3.connect(str(source_path), timeout=10.0)) as source:
            integrity = source.execute("PRAGMA integrity_check").fetchone()[0]
            if integrity != "ok":
                raise sqlite3.DatabaseError(
                    f"Source database integrity check failed: {integrity}"
                )
            with closing(
                sqlite3.connect(str(backup_path), timeout=10.0)
            ) as destination:
                created = True
                source.backup(destination, pages=256, sleep=0.05)
                result = destination.execute("PRAGMA integrity_check").fetchone()[0]
                if result != "ok":
                    raise sqlite3.DatabaseError(
                        f"Backup integrity check failed: {result}"
                    )
    except Exception:
        if created and backup_path.exists():
            backup_path.unlink()
        raise
    return backup_path


def _default_backup_path(database_path: Path) -> Path:
    return (
        database_path.parent
        / "backups"
        / f"{database_path.stem}-{_utc_stamp()}.sqlite3"
    )


def _retention_days(name: str, argument: int | None, default: int) -> int:
    value = argument
    if value is None:
        raw = os.environ.get(name, str(default))
        try:
            value = int(raw)
        except ValueError as exc:
            raise ValueError(f"{name} must be a non-negative integer.") from exc
    if value < 0:
        raise ValueError(f"{name} must be a non-negative integer.")
    return value


def _cutoff(days: int) -> str | None:
    if days == 0:
        return None
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()


def _cleanup_batch_size(argument: int | None) -> int:
    if argument is None:
        raw = os.environ.get("TELEMETRY_CLEANUP_BATCH_SIZE", "500")
        try:
            argument = int(raw)
        except ValueError as exc:
            raise ValueError(
                "TELEMETRY_CLEANUP_BATCH_SIZE must be an integer."
            ) from exc
    if not 1 <= argument <= 5000:
        raise ValueError(
            "TELEMETRY_CLEANUP_BATCH_SIZE/--batch-size must be between 1 and 5000."
        )
    return argument


def _database_status(database_path: Path) -> dict[str, object]:
    if not database_path.is_file():
        raise FileNotFoundError(f"Database does not exist: {database_path}")
    with closing(
        sqlite3.connect(f"file:{database_path.resolve()}?mode=ro", uri=True)
    ) as db:
        integrity = db.execute("PRAGMA integrity_check").fetchone()[0]
        tables = [
            row[0]
            for row in db.execute(
                """
                SELECT name FROM sqlite_master
                WHERE type = 'table' AND name NOT LIKE 'sqlite_%'
                ORDER BY name
                """
            )
        ]
        counts = {
            table: db.execute(
                f'SELECT COUNT(*) FROM "{table.replace(chr(34), chr(34) * 2)}"'
            ).fetchone()[0]
            for table in tables
        }
        migration_table = "schema_migrations" in tables
        migrations = (
            [
                {"version": row[0], "name": row[1], "applied_at": row[2]}
                for row in db.execute(
                    "SELECT version, name, applied_at FROM schema_migrations ORDER BY version"
                )
            ]
            if migration_table
            else []
        )
    return {
        "database": str(database_path.resolve()),
        "integrity": integrity,
        "size_bytes": database_path.stat().st_size,
        "tables": counts,
        "migrations": migrations,
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Back up, migrate, inspect, and safely clean FogFlow SQLite data."
    )
    parser.add_argument(
        "--database",
        type=Path,
        default=DEFAULT_DATABASE,
        help=f"SQLite database path (default: {DEFAULT_DATABASE})",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    backup = commands.add_parser("backup", help="Create and verify a SQLite backup.")
    backup.add_argument("--output", type=Path)
    commands.add_parser("migrate", help="Back up and apply additive schema migrations.")
    cleanup = commands.add_parser(
        "cleanup", help="Back up and remove expired, unreferenced telemetry."
    )
    cleanup.add_argument("--sensor-days", type=int)
    cleanup.add_argument("--network-days", type=int)
    cleanup.add_argument("--batch-size", type=int)
    commands.add_parser("status", help="Show integrity, table counts, and migrations.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    database_path = args.database.resolve()
    try:
        if args.command == "backup":
            backup_path = args.output or _default_backup_path(database_path)
            print(backup_database(database_path, backup_path))
            return 0

        if args.command == "status":
            print(json.dumps(_database_status(database_path), indent=2))
            return 0

        if args.command == "migrate":
            backup_path = None
            if database_path.exists():
                backup_path = backup_database(
                    database_path, _default_backup_path(database_path)
                )
            database = SimulationDatabase(str(database_path))
            status = _database_status(database_path)
            print(
                json.dumps(
                    {
                        "backup": str(backup_path) if backup_path else None,
                        "integrity": status["integrity"],
                        "migrations": status["migrations"],
                    },
                    indent=2,
                )
            )
            return 0

        if args.command == "cleanup":
            if not database_path.is_file():
                raise FileNotFoundError(f"Database does not exist: {database_path}")
            sensor_days = _retention_days(
                "REAL_SENSOR_RETENTION_DAYS", args.sensor_days, 180
            )
            network_days = _retention_days(
                "REAL_NETWORK_RETENTION_DAYS", args.network_days, 90
            )
            batch_size = _cleanup_batch_size(args.batch_size)
            backup_path = backup_database(
                database_path, _default_backup_path(database_path)
            )
            database = SimulationDatabase(str(database_path))
            deleted = database.cleanup_expired_telemetry(
                sensor_cutoff_utc=_cutoff(sensor_days),
                network_cutoff_utc=_cutoff(network_days),
                batch_size=batch_size,
            )
            print(
                json.dumps(
                    {
                        "backup": str(backup_path),
                        "retention_days": {
                            "sensor": sensor_days,
                            "network": network_days,
                        },
                        "deleted": deleted,
                    },
                    indent=2,
                )
            )
            return 0

        raise ValueError(f"Unsupported command: {args.command}")
    except (OSError, sqlite3.Error, ValueError) as exc:
        print(f"Database maintenance failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
