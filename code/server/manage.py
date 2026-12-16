"""Explicit database maintenance. No production DDL during ordinary HTTP requests."""
import argparse
from pathlib import Path
from storage import Database


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('migrate', 'cleanup'))
    parser.add_argument("--env-file", type=Path)
    args = parser.parse_args()
    from web import load_environment
    load_environment(args.env_file) if args.env_file else load_environment()
    db = Database.from_env()
    if args.command == 'migrate':
        db.migrate()
        print('Миграции применены.')
    else:
        with db.transaction() as cur:
            cur.execute('DELETE FROM sessions WHERE expires_at<UTC_TIMESTAMP() LIMIT 10000')
            cur.execute('DELETE FROM auth_attempts WHERE expires_at<UTC_TIMESTAMP() LIMIT 10000')
        print('Просроченные записи удалены (до 10000 на таблицу).')


if __name__ == '__main__':
    main()
