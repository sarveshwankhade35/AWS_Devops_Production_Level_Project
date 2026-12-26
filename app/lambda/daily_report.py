import json
import hashlib
import hmac
import os

import boto3
from botocore.exceptions import ClientError


def handler(_event, _context):
    table_name = os.environ["TASKS_TABLE"]
    table = boto3.resource("dynamodb").Table(table_name)
    response = table.scan(Select="COUNT")
    count = response["Count"]
    while response.get("LastEvaluatedKey"):
        response = table.scan(
            Select="COUNT", ExclusiveStartKey=response["LastEvaluatedKey"]
        )
        count += response["Count"]

    report = {"task_count": count}
    secrets = boto3.client("secretsmanager")
    secret_arn = os.environ["REPORT_SECRET_ARN"]
    try:
        secret = secrets.get_secret_value(SecretId=secret_arn)["SecretString"]
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") != "ResourceNotFoundException":
            raise
        secret = secrets.get_random_password(PasswordLength=64)["RandomPassword"]
        secrets.put_secret_value(SecretId=secret_arn, SecretString=secret)

    signature = hmac.new(
        secret.encode(), json.dumps(report, sort_keys=True).encode(), hashlib.sha256
    ).hexdigest()
    print(json.dumps({**report, "signature": signature}))
    return report
