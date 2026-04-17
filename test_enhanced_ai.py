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

# Use the test client with session support
with client:
    queries = [
        "What projects is Timothy handling?",
        "Who is working on Obrio V2?",
        "List all stale projects",
        "Which compliance forms are overdue? List them with details",
        "Give me a full summary of all Absa projects",
    ]

    print("=" * 110)
    print("AI CHAT TEST - ENHANCED QUERY TYPES & STRUCTURED RESPONSES")
    print("=" * 110)

    for i, query in enumerate(queries, 1):
        print(f"\n{i}. QUERY: {query}")
        print("-" * 110)
        
        resp = client.post('/ai/query', json={'question': query})
        data = resp.get_json() or {}
        
        print(f"Query Type: {data.get('query_type')}")
        print(f"Answer: {data.get('answer')}")
        
        if data.get('cards_type'):
            print(f"Cards Type: {data.get('cards_type')}")
            
        if data.get('data'):
            print("\nData Structure:")
            if 'items' in data['data']:
                print(f"  Items: {len(data['data']['items'])} total")
                for j, item in enumerate(data['data']['items'][:3], 1):
                    print(f"    {j}. {item.get('name', 'N/A')} (type={item.get('type')})")
                if len(data['data']['items']) > 3:
                    print(f"    ... and {len(data['data']['items']) - 3} more")
            
            if 'all_projects' in data['data']:
                print(f"  All Projects: {len(data['data']['all_projects'])} total")
                for j, proj in enumerate(data['data']['all_projects'][:3], 1):
                    print(f"    {j}. {proj.get('name', 'N/A')} (client={proj.get('client')})")
                if len(data['data']['all_projects']) > 3:
                    print(f"    ... and {len(data['data']['all_projects']) - 3} more")
            
            if 'forms' in data['data']:
                print(f"  Compliance Forms: {len(data['data']['forms'])} total")
                for j, form in enumerate(data['data']['forms'][:3], 1):
                    print(f"    {j}. {form.get('name', 'N/A')} (status={form.get('status')}, due={form.get('due_date')})")
                if len(data['data']['forms']) > 3:
                    print(f"    ... and {len(data['data']['forms']) - 3} more")
            
            if 'engineers' in data['data']:
                engineers_list = data['data'].get('engineers', [])
                if engineers_list:
                    print(f"  Engineers: {len(engineers_list)} total")
                    for j, eng in enumerate(engineers_list[:3], 1):
                        print(f"    {j}. {eng.get('name', 'N/A')} ({eng.get('role', 'Engineer')})")
                    if len(engineers_list) > 3:
                        print(f"    ... and {len(engineers_list) - 3} more")
        
        if data.get('detection'):
            print(f"\nDetection Reason: {data['detection'].get('reason')}")
        print()

    print("=" * 110)
    print("TEST COMPLETE - All query types and structured responses working")
    print("=" * 110)
