import socket

import pytest
from fastapi.testclient import TestClient

from wardata.api import create_app
from wardata.local import Local


def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture(scope="session")
def local(tmp_path_factory):
    instance = Local(tmp_path_factory.mktemp("test archive"), port())
    try:
        instance.initialize()
        yield instance
    finally:
        if (instance.cluster / "postmaster.pid").exists():
            instance.stop()


@pytest.fixture
def pool(local):
    with local.pool() as pool:
        with pool.connection() as db:
            db.execute("TRUNCATE sources,monitor.samples,audit CASCADE")
        yield pool


@pytest.fixture
def client(pool, local):
    with TestClient(
        create_app(local, monitor=False), base_url="http://127.0.0.1", headers={"X-WarData": "1"}
    ) as client:
        yield client


def login(client, local, role="admin"):
    response = client.post(
        "/v1/login", json={"role": role, "password": (local.home / role).read_text()}
    )
    assert response.status_code == 200
