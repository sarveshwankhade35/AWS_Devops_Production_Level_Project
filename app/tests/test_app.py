import importlib
import sys

import pytest


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setenv("TASKS_TABLE", "test-tasks")
    sys.modules.pop("app.app", None)
    module = importlib.import_module("app.app")
    with module.app.test_client() as test_client:
        yield module, test_client
    sys.modules.pop("app.app", None)


def test_health_does_not_require_aws(client):
    _, test_client = client
    response = test_client.get("/healthz")
    assert response.status_code == 200
    assert response.json == {"status": "ok"}


def test_create_task_validates_and_persists(client, monkeypatch):
    module, test_client = client
    saved = []

    class Table:
        def put_item(self, **kwargs):
            saved.append(kwargs["Item"])

    monkeypatch.setattr(module, "get_table", lambda: Table())

    assert test_client.post("/api/tasks", json={"title": " "}).status_code == 400
    assert test_client.post("/api/tasks", json={"title": 42}).status_code == 400
    response = test_client.post("/api/tasks", json={"title": "Practice EKS"})

    assert response.status_code == 201
    assert response.json["title"] == "Practice EKS"
    assert response.json["status"] == "todo"
    assert saved == [response.json]


def test_update_task_validates_status_and_returns_updated_task(client, monkeypatch):
    module, test_client = client
    updated = {
        "id": "task-1",
        "title": "Practice EKS",
        "status": "done",
        "created_at": "2026-12-26T00:00:00+00:00",
    }

    class Table:
        def update_item(self, **kwargs):
            assert kwargs["Key"] == {"id": "task-1"}
            return {"Attributes": updated}

    monkeypatch.setattr(module, "get_table", lambda: Table())

    assert test_client.patch("/api/tasks/task-1", json={"status": "unknown"}).status_code == 400
    response = test_client.patch("/api/tasks/task-1", json={"status": "done"})

    assert response.status_code == 200
    assert response.json == updated
