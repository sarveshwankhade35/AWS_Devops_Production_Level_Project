import os
import uuid
from datetime import datetime, timezone
from functools import lru_cache

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from flask import Flask, jsonify, request
from flask_cors import CORS


app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024
CORS(app, origins=os.getenv("CORS_ORIGINS", "*"))


@lru_cache(maxsize=1)
def get_table():
    table_name = os.getenv("TASKS_TABLE")
    if not table_name:
        raise RuntimeError("TASKS_TABLE is not configured")
    return boto3.resource(
        "dynamodb",
        region_name=os.getenv("AWS_REGION"),
        endpoint_url=os.getenv("DYNAMODB_ENDPOINT_URL"),
    ).Table(table_name)


@app.get("/healthz")
def health():
    return jsonify(status="ok")


@app.get("/readyz")
def ready():
    try:
        get_table().table_status
    except (BotoCoreError, ClientError, RuntimeError):
        app.logger.exception("DynamoDB readiness check failed")
        return jsonify(status="not_ready"), 503
    return jsonify(status="ready")


@app.get("/api/tasks")
def list_tasks():
    try:
        table = get_table()
        items = []
        response = table.scan()
        items.extend(response.get("Items", []))
        while response.get("LastEvaluatedKey"):
            response = table.scan(ExclusiveStartKey=response["LastEvaluatedKey"])
            items.extend(response.get("Items", []))
        items.sort(key=lambda task: task["created_at"], reverse=True)
        return jsonify(items)
    except (BotoCoreError, ClientError, RuntimeError):
        app.logger.exception("Unable to list tasks")
        return jsonify(error="task service unavailable"), 503


@app.post("/api/tasks")
def create_task():
    payload = request.get_json(silent=True)
    title = payload.get("title") if isinstance(payload, dict) else None
    if not isinstance(title, str):
        return jsonify(error="title must contain 1 to 120 characters"), 400
    title = title.strip()
    if not title or len(title) > 120:
        return jsonify(error="title must contain 1 to 120 characters"), 400

    task = {
        "id": str(uuid.uuid4()),
        "title": title,
        "status": "todo",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    try:
        get_table().put_item(Item=task, ConditionExpression="attribute_not_exists(id)")
        return jsonify(task), 201
    except (BotoCoreError, ClientError, RuntimeError):
        app.logger.exception("Unable to create task")
        return jsonify(error="task service unavailable"), 503


@app.patch("/api/tasks/<task_id>")
def update_task(task_id):
    payload = request.get_json(silent=True)
    status = payload.get("status") if isinstance(payload, dict) else None
    if status not in {"todo", "in_progress", "done"}:
        return jsonify(error="status must be todo, in_progress, or done"), 400

    try:
        result = get_table().update_item(
            Key={"id": task_id},
            UpdateExpression="SET #task_status = :task_status",
            ConditionExpression="attribute_exists(id)",
            ExpressionAttributeNames={"#task_status": "status"},
            ExpressionAttributeValues={":task_status": status},
            ReturnValues="ALL_NEW",
        )
        return jsonify(result["Attributes"])
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return jsonify(error="task not found"), 404
        app.logger.exception("Unable to update task")
        return jsonify(error="task service unavailable"), 503
    except (BotoCoreError, RuntimeError):
        app.logger.exception("Unable to update task")
        return jsonify(error="task service unavailable"), 503


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "8080")))
