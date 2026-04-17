#!/usr/bin/env python3
import os, sys, json
from pathlib import Path
from datetime import datetime, timedelta, date

# Load settings
settings_file = Path('/Users/Timothy.Nyottah/bomet-web/local.settings.json')
with open(settings_file) as f:
    settings = json.load(f)
    for k, v in settings.get('Values', {}).items():
        os.environ[k] = str(v)

from app import app

client = app.test_client()

# Get engineers and projects
eng_resp = client.get('/engineers')
proj_resp = client.get('/projects')
engineers = (eng_resp.get_json() or {}).get('items', [])
projects = (proj_resp.get_json() or {}).get('items', [])

print("=" * 80)
print("SEEDING TEST DATA")
print("=" * 80)

# ============================================================================
# 1. PROJECT UPDATES (15 entries across last 14 days)
# ============================================================================
print("\n1. SEEDING PROJECT UPDATES (15 entries)...")

update_texts = [
    "Completed the banner component for Obrio V2 relaunch homepage [Test]",
    "Fixed bug on Safaricom Corporate Site navigation menu [Test]",
    "Reviewed staging environment for Crown Paints website project [Test]",
    "Integrated CRM API for Diageo CRM operations on Optimus [Test]",
    "Deployed security patches to production environment [Test]",
    "Migrated database schema for tax compliance module [Test]",
    "Reviewed pull requests and conducted code review session [Test]",
    "Updated API documentation for third-party integrations [Test]",
    "Resolved performance bottleneck in payment processing system [Test]",
    "Configured monitoring and alerting for production systems [Test]",
    "Completed user acceptance testing for new dashboard [Test]",
    "Fixed regression bug affecting customer login flow [Test]",
    "Implemented new authentication mechanism using OAuth2 [Test]",
    "Conducted security audit of cloud infrastructure [Test]",
    "Deployed hotfix for critical data synchronization issue [Test]",
]

update_count = 0
for i, text in enumerate(update_texts):
    engineer = engineers[i % len(engineers)]
    project = projects[i % len(projects)]
    
    # Spread across last 14 days
    days_ago = (i % 14) + 1
    update_date = (date.today() - timedelta(days=days_ago)).isoformat()
    
    resp = client.post('/updates', json={
        'engineer_id': engineer['id'],
        'update_text': text,
        'update_date': update_date,
        'project_id': project['id']
    })
    if resp.status_code == 200:
        update_count += 1
        print(f"  ✓ {text[:60]}...")

print(f"✓ Created {update_count} project updates")

# ============================================================================
# 2. COMPLIANCE FORMS (8 entries with varied statuses)
# ============================================================================
print("\n2. SEEDING COMPLIANCE FORMS (8 entries)...")

form_configs = [
    # Overdue (2)
    {'name': 'Privacy Impact Assessment [Test]', 'due_days': -5, 'status': 'Pending'},
    {'name': 'Security Audit Checklist [Test]', 'due_days': -2, 'status': 'Pending'},
    # Pending (3)
    {'name': 'Data Retention Form [Test]', 'due_days': 3, 'status': 'Pending'},
    {'name': 'Compliance Review [Test]', 'due_days': 5, 'status': 'Pending'},
    {'name': 'Risk Assessment [Test]', 'due_days': 6, 'status': 'Pending'},
    # Submitted (3)
    {'name': 'Q1 Compliance Report [Test]', 'due_days': -10, 'status': 'Submitted'},
    {'name': 'Annual Security Review [Test]', 'due_days': -30, 'status': 'Submitted'},
    {'name': 'Vendor Assessment [Test]', 'due_days': -15, 'status': 'Submitted'},
]

form_count = 0
for i, cfg in enumerate(form_configs):
    engineer = engineers[i % len(engineers)]
    project = projects[i % len(projects)]
    due_date = (date.today() + timedelta(days=cfg['due_days'])).isoformat()
    
    resp = client.post('/compliance-forms', json={
        'form_name': cfg['name'],
        'assigned_to_engineer_id': engineer['id'],
        'due_date': due_date,
        'status': cfg['status'],
        'project_id': project['id']
    })
    if resp.status_code == 200:
        form_count += 1
        print(f"  ✓ {cfg['name']} (due: {due_date}, status: {cfg['status']})")

print(f"✓ Created {form_count} compliance forms")

# ============================================================================
# 3. DOCUMENTS (4 entries with content)
# ============================================================================
print("\n3. SEEDING DOCUMENTS (4 entries)...")

documents = [
    {
        'title': 'Privacy Guidelines [Test]',
        'category': 'Policies',
        'content': '''Privacy Guidelines [Test]

All customer data must be handled in accordance with GDPR and local data protection regulations. Personal information should only be collected when necessary and with explicit user consent. Data shall be encrypted at rest and in transit using industry standard protocols.

Employees must sign data protection agreements before accessing customer databases. Regular privacy audits are conducted quarterly to ensure compliance. Any data breach must be reported immediately to the security team and relevant authorities within 72 hours.

Data retention policies follow a tiered approach: active customer data is retained for contract duration plus 5 years, historical data is archived securely, and sensitive personal data is purged according to regulatory requirements. All data processors must be GDPR certified.'''
    },
    {
        'title': 'Security Policy [Test]',
        'category': 'Policies',
        'content': '''Security Policy [Test]

Every system must implement multi-factor authentication for privileged access. All source code repositories are protected with required code reviews before merge. Production environments are isolated from development environments with strict firewall rules.

Security patches must be applied within 7 days for critical vulnerabilities and 30 days for non-critical issues. Annual penetration testing is conducted by external security firms. All production systems must have monitoring and alerting configured for suspicious activities.

Passwords must be at minimum 12 characters with complexity requirements. Session tokens expire after 4 hours of inactivity. API keys are rotated quarterly and stored in secure vaults. Zero-trust architecture principles guide all infrastructure design decisions.'''
    },
    {
        'title': 'Onboarding Checklist [Test]',
        'category': 'Processes',
        'content': '''Onboarding Checklist [Test]

Day 1:
• Welcome and team introductions
• Laptop and equipment setup
• VPN and network access configuration
• Email account and calendar setup
• Company policies and handbook review

Week 1:
☐ Complete security training (2 hours)
☐ Review git workflows and coding standards
☐ Set up development environment locally
☐ Attend team standup meetings
☐ Meet with mentor for 1-on-1 session

Week 2:
☐ Deploy first change to staging environment
☐ Participate in code review process
☐ Complete health and safety briefing
☐ Review project documentation

Week 3-4:
☐ Deploy first change to production
☐ Complete GDPR and compliance training
☐ Finalize knowledge base documentation
☐ Onboarding complete assessment'''
    },
    {
        'title': 'Tech COE Ways of Working [Test]',
        'category': 'Processes',
        'content': '''Tech COE Ways of Working [Test]

Our team operates under Agile principles with 2-week sprints. Daily standups occur at 9:30 AM with each person covering: completed work, blockers, and plans for the day. Retrospectives are held at sprint end to discuss improvements.

Code ownership is distributed across team members with peer review required for all changes. We maintain a definition of done: code reviewed, tests passing, documentation updated, and QA approved. Technical debt is discussed in refinement sessions and included in sprint planning.

Communication happens primarily through Slack for quick updates and structured decisions via GitHub issues and pull requests. All architecture decisions are documented in ADRs (Architecture Decision Records). We aim for 80% test coverage minimum and conduct monthly security reviews.

Pairing is encouraged for knowledge sharing and complex problems. We allocate 10% of sprint capacity for learning and professional development. On-call rotation ensures 24/7 support with post-incident reviews for all critical incidents.'''
    }
]

doc_count = 0
for doc in documents:
    resp = client.post('/documents', json=doc)
    if resp.status_code == 200:
        doc_count += 1
        print(f"  ✓ {doc['title']}")

print(f"✓ Created {doc_count} documents")

# ============================================================================
# 4. EMAILS (5 entries with realistic content)
# ============================================================================
print("\n4. SEEDING EMAILS (5 entries)...")

emails = [
    {
        'sender': 'client@safaricom.co.ke',
        'date_sent': '2026-04-08T10:30:00',
        'subject': 'Status Update Request - Safaricom Corporate Site [Test]',
        'message_body': 'Hi team, Could you provide a status update on the Safaricom Corporate Site project? We are particularly interested in the current phase and expected completion date. Thanks.',
        'related_project_id': next((p['id'] for p in projects if 'Safaricom' in p.get('name', '')), projects[0]['id']) if projects else None
    },
    {
        'sender': 'stakeholder@diageo.com',
        'date_sent': '2026-04-07T14:15:00',
        'subject': 'Concern: Deadline Slippage Risk on Diageo CRM [Test]',
        'message_body': 'Team, I am concerned about the pace of development on the Diageo CRM module. We are approaching the agreed deadline and I would like to discuss mitigation strategies. Please schedule a call this week.',
        'related_project_id': next((p['id'] for p in projects if 'Diageo' in p.get('name', '')), projects[1]['id'] if len(projects) > 1 else projects[0]['id']) if projects else None
    },
    {
        'sender': 'pmoffice@crownpaints.co.za',
        'date_sent': '2026-04-09T09:00:00',
        'subject': 'APPROVED: Crown Paints Website Go-Live [Test]',
        'message_body': 'Excellent news! The Crown Paints website has been approved for go-live. Please proceed with the production deployment plan. Congratulations to the team.',
        'related_project_id': next((p['id'] for p in projects if 'Crown Paints' in p.get('name', '')), projects[2]['id'] if len(projects) > 2 else projects[0]['id']) if projects else None
    },
    {
        'sender': 'lead@aar.co.ke',
        'date_sent': '2026-04-06T13:45:00',
        'subject': 'API Integration Issue - AAR Optimus Project [Test]',
        'message_body': 'We have encountered an issue with the API integration in the staging environment. The payment gateway is not responding to our requests. Can the tech team investigate urgently?',
        'related_project_id': next((p['id'] for p in projects if 'AAR' in p.get('name', '') and 'Optimus' in p.get('name', '')), projects[3]['id'] if len(projects) > 3 else projects[0]['id']) if projects else None
    },
    {
        'sender': 'qa@absa.com',
        'date_sent': '2026-04-10T11:20:00',
        'subject': 'UAT Results - Absa Kenya Optimus [Test]',
        'message_body': 'User acceptance testing for Absa Kenya Optimus has been completed. We found 3 minor issues and 1 critical issue. The team should address these before production release.',
        'related_project_id': next((p['id'] for p in projects if 'Absa Kenya' in p.get('name', '')), projects[4]['id'] if len(projects) > 4 else projects[0]['id']) if projects else None
    }
]

email_count = 0
for email in emails:
    resp = client.post('/emails', json=email)
    if resp.status_code == 200:
        email_count += 1
        print(f"  ✓ {email['subject']}")

print(f"✓ Created {email_count} emails")

print("\n" + "=" * 80)
print(f"SEEDING COMPLETE: {update_count} updates, {form_count} forms, {doc_count} docs, {email_count} emails")
print("=" * 80)
