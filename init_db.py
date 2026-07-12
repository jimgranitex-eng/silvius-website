"""
Database initialization script.
Uses the canonical schema from db.py — single source of truth.

Usage:
    python init_db.py                  # Initialize the default DB
    python init_db.py --path my.db     # Initialize a custom path
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from db import init_schema, get_db_path


def main():
    parser = argparse.ArgumentParser(description='Initialize the Silvius database schema')
    parser.add_argument('--path', default=None, help='Database path (default: from env or silvius_data.db)')
    args = parser.parse_args()

    path = args.path or get_db_path()
    init_schema(path)
    print(f"Database initialized at {path}")


if __name__ == '__main__':
    main()
