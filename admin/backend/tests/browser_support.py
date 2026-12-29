"""Shared Chromium fixtures for explicit GEOMG end-to-end tests."""

import asyncio
import socket
from dataclasses import replace
from uuid import uuid4

import pytest
import uvicorn
from playwright.async_api import async_playwright
from starlette.applications import Starlette
from starlette.routing import Mount
from test_api import make_settings

from app.identity import passwords
from app.identity.local_schemas import LocalAccount
from app.main import create_app


@pytest.fixture
async def admin_url(database_engine):
    # Reproduce the /admin mount and session cookie path using only the test schema.
    settings = replace(
        make_settings(), auth_mode="local-password", app_env="dev2", geomg_v2_enabled=True
    )
    app = create_app(settings=settings)
    app.state.database_engine = database_engine
    root = Starlette(routes=[Mount("/admin", app=app)])
    server = uvicorn.Server(uvicorn.Config(root, log_level="warning"))
    with socket.create_server(("127.0.0.1", 0)) as sock:
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(10):
                while not server.started:
                    if task.done():
                        await task
                        pytest.fail("Admin server stopped during startup")
                    await asyncio.sleep(0.01)
            yield f"http://127.0.0.1:{sock.getsockname()[1]}/admin"
        finally:
            server.should_exit = True
            await task


@pytest.fixture
def browser_permissions():
    return ["identity:manage", "resources:import", "resources:associate"]


@pytest.fixture
async def page(admin_url, database_engine, browser_permissions):
    account = LocalAccount(
        email="csv@example.edu",
        permissions=browser_permissions,
        set_ids=None,
    )
    user = await passwords.provision(database_engine, None, account, uuid4(), bootstrap=True)
    # Tabs in one test share the signed-in session, request rules and timeouts.
    async with (
        async_playwright() as playwright,
        await playwright.chromium.launch() as browser,
        await browser.new_context() as context,
    ):
        # Keep thumbnail requests and other remote assets off the network.
        await context.route(
            "**/*",
            lambda route: (
                route.continue_()
                if route.request.url.startswith(f"{admin_url}/")
                else route.abort()
            ),
        )
        context.set_default_timeout(10000)
        page = await context.new_page()
        await page.goto(f"{admin_url}/access")
        await page.get_by_role("button", name="Use a setup or reset code").click()
        await page.get_by_label("Email", exact=True).fill(account.email)
        await page.get_by_label("Setup code", exact=True).fill(user["setup_code"])
        await page.get_by_label("New password").fill(uuid4().hex)
        await page.get_by_role("button", name="Set password and sign in").click()
        await page.get_by_role("link", name="Open catalog").click()
        yield page
