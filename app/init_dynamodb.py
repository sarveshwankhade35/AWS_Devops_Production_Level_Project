import os
import time

import boto3
from botocore.exceptions import EndpointConnectionError


table_name = os.environ["TASKS_TABLE"]
client = boto3.client(
    "dynamodb",
    region_name=os.getenv("AWS_REGION", "us-east-1"),
    endpoint_url=os.getenv("DYNAMODB_ENDPOINT_URL"),
)

for attempt in range(30):
    try:
        client.list_tables()
        break
    except EndpointConnectionError:
        if attempt == 29:
            raise
        time.sleep(1)

try:
    client.describe_table(TableName=table_name)
except client.exceptions.ResourceNotFoundException:
    client.create_table(
        TableName=table_name,
        AttributeDefinitions=[{"AttributeName": "id", "AttributeType": "S"}],
        KeySchema=[{"AttributeName": "id", "KeyType": "HASH"}],
        BillingMode="PAY_PER_REQUEST",
    )
    client.get_waiter("table_exists").wait(TableName=table_name)
