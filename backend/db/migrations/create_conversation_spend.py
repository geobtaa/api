"""Run from backend with python -m db.migrations.create_conversation_spend."""

from db.models import conversation_spend
from db.session import sync_engine

if __name__ == "__main__":
    conversation_spend.create(sync_engine, checkfirst=True)
