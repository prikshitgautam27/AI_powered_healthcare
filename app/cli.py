"""Operational CLI: `flask --app wsgi <command>`."""
from __future__ import annotations

import secrets

import click
from flask import Flask
from sqlalchemy.orm.attributes import flag_modified

from .extensions import db
from .models import CacheEntry, Conversation, Message, User, utcnow
from .security.crypto import generate_key
from .security.passwords import hash_password, password_problems


def register_cli(app: Flask) -> None:
    @app.cli.command("generate-keys")
    def generate_keys():
        """Print fresh SECRET_KEY and DATA_ENCRYPTION_KEYS values for .env."""
        click.echo(f"SECRET_KEY={secrets.token_hex(32)}")
        click.echo(f"DATA_ENCRYPTION_KEYS={generate_key()}")

    @app.cli.command("create-user")
    @click.argument("username")
    @click.password_option()
    def create_user(username: str, password: str):
        """Create an account (useful when public registration is disabled)."""
        problems = password_problems(password, username, app.config["PASSWORD_MIN_LENGTH"])
        if problems:
            raise click.ClickException(" ".join(problems))
        if User.query.filter_by(username=username).first():
            raise click.ClickException("User already exists.")
        db.session.add(User(username=username, password_hash=hash_password(password)))
        db.session.commit()
        click.echo(f"Created user {username}")

    @app.cli.command("rotate-keys")
    def rotate_keys():
        """Re-encrypt every encrypted column with the first (newest) key."""
        targets = [
            (Conversation, ["title"]),
            (Message, ["content", "sources_json", "safety_notice"]),
            (CacheEntry, ["query_text", "answer", "sources_json"]),
        ]
        total = 0
        for model, fields in targets:
            for row in model.query.yield_per(500):
                for f in fields:
                    if getattr(row, f) is not None:
                        flag_modified(row, f)
                total += 1
            db.session.commit()
        click.echo(f"Re-encrypted {total} rows. You can now remove old keys.")

    @app.cli.command("purge-cache")
    @click.option("--all", "purge_all", is_flag=True, help="Delete every entry, not just expired ones.")
    def purge_cache(purge_all: bool):
        """Delete expired (or all) semantic-cache entries."""
        from datetime import timedelta
        q = CacheEntry.query
        if not purge_all:
            q = q.filter(CacheEntry.created_at < utcnow() - timedelta(hours=app.config["CACHE_TTL_HOURS"]))
        n = q.delete()
        db.session.commit()
        click.echo(f"Deleted {n} cache entries.")
