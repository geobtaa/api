"""Isolate native encoders and the async Elasticsearch client from worker processes."""

import subprocess
import sys

from celery import shared_task


@shared_task(ignore_result=True)
def refresh_research():
    subprocess.run(
        [sys.executable, "-m", "scripts.conversation_research", "--apply"], check=True, timeout=7200
    )
