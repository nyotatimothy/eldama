#!/usr/bin/env python3
import os, json
from pathlib import Path
from datetime import datetime

# Load settings
settings_file = Path('/Users/Timothy.Nyottah/bomet-web/local.settings.json')
with open(settings_file) as f:
    settings = json.load(f)
    for k, v in settings.get('Values', {}).items():
        os.environ[k] = str(v)

from app import app

client = app.test_client()

queries = [
    "What has Boniface been working on this week?",
    "Are there any overdue compliance forms?",
    "Give me a full status update on the Obrio V2 relaunch",
    "Which projects have not been updated in the last 7 days?",
    "What are our privacy guidelines?",
    "Give me a bulletin for a meeting about the Safaricom projects"
]

print("=" * 100)
print("AI CHAT QUERY RESULTS WITH SEEDED TEST DATA")
print("=" * 100)

for i, query in enumerate(queries, 1):
    print(f"\n{i}. QUERY: {query}")
    print("-" * 100)
    
    resp = client.post('/ai/query', json={'question': query})
    data = resp.get_json() or {}
    
    answer = data.get('answer', '(No response)')
    query_type = data.get('query_type', 'unknown')
    
    print(f"Query Type: {query_type}")
    print(f"\nANSWER:\n{answer}")
    print()

print("=" * 100)
print("TEST COMPLETE")
print("=" * 100)
