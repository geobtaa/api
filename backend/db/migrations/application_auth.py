"""Idempotently create application authentication tables in the main database."""

from app.services.application_auth import engine
from db.auth_models import metadata


def install_application_auth():
    metadata.create_all(engine())


if __name__ == "__main__":
    install_application_auth()
