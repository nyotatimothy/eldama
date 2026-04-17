import re
from typing import Dict, List, Optional

from shared import github_client


def _norm(text: str) -> str:
    text = (text or "").lower()
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _serialize_dict(item: Dict) -> Dict:
    return item or {}


def _confidence(found: bool, exact: bool = True) -> str:
    if found and exact:
        return "high"
    if found:
        return "medium"
    return "low"


def _extract_repo_name(question: str) -> Optional[str]:
    """
    Extract repository name from question.
    Patterns: "PR in X", "PRs for X", "repo X", "repository X"
    """
    patterns = [
        r"(?:pr|pull request)(?:s)?\s+in\s+([a-z0-9\-_]+)",
        r"(?:pr|pull request)(?:s)?\s+for\s+([a-z0-9\-_]+)",
        r"repo(?:sitory)?\s+([a-z0-9\-_]+)",
        r"(\b[a-z0-9\-_]+\b)-repo",
    ]
    
    qn = _norm(question)
    for pattern in patterns:
        match = re.search(pattern, qn)
        if match:
            repo = match.group(1).strip()
            # Avoid matching common words that aren't repo names
            if repo not in {"the", "a", "an", "open", "all", "any"}:
                return repo
    
    return None


def _handle_open_prs(question: str) -> Dict:
    """Handle queries about open pull requests."""
    repo_name = _extract_repo_name(question)
    
    try:
        prs = github_client.get_open_prs(repo_name=repo_name)
    except Exception as e:
        return {
            "answer": f"Error fetching pull requests: {str(e)}",
            "data": [],
            "confidence": "low",
        }
    
    if not prs or (len(prs) == 1 and "error" in prs[0]):
        repo_context = f"in {repo_name}" if repo_name else "across the organization"
        return {
            "answer": f"I found no open pull requests {repo_context}.",
            "data": [],
            "confidence": "high",
        }
    
    # Group by repo
    by_repo = {}
    draft_count = 0
    for pr in prs:
        if pr.get("error"):
            continue
        if pr.get("draft"):
            draft_count += 1
        repo = pr.get("repo", "unknown")
        if repo not in by_repo:
            by_repo[repo] = []
        by_repo[repo].append(pr)
    
    # Build summary
    total = len(prs)
    if repo_name:
        answer = f"I found {total} open pull request(s) in {repo_name}."
    else:
        repo_list = ", ".join(sorted(by_repo.keys())[:5])
        answer = f"I found {total} open pull request(s) across {len(by_repo)} repo(s): {repo_list}."
    
    if draft_count > 0:
        answer += f" ({draft_count} are drafts)"
    
    data = [_serialize_dict(pr) for pr in prs if not pr.get("error")]
    
    return {
        "answer": answer,
        "data": data,
        "confidence": _confidence(len(data) > 0, exact=True),
    }


def _handle_failing_pipelines(question: str) -> Dict:
    """Handle queries about failing CI/CD pipelines."""
    try:
        failing = github_client.get_failing_pipelines()
    except Exception as e:
        return {
            "answer": f"Error fetching pipeline status: {str(e)}",
            "data": [],
            "confidence": "low",
        }
    
    if not failing or (len(failing) == 1 and "error" in failing[0]):
        return {
            "answer": "I found no failing pipelines. All CI/CD workflows are passing.",
            "data": [],
            "confidence": "high",
        }
    
    # Group by repo
    by_repo = {}
    for failure in failing:
        if failure.get("error"):
            continue
        repo = failure.get("repo", "unknown")
        if repo not in by_repo:
            by_repo[repo] = []
        by_repo[repo].append(failure)
    
    total = len(failing)
    repo_list = ", ".join(sorted(by_repo.keys()))
    answer = f"I found {total} failing workflow run(s) in {len(by_repo)} repo(s): {repo_list}."
    
    data = [_serialize_dict(failure) for failure in failing if not failure.get("error")]
    
    return {
        "answer": answer,
        "data": data,
        "confidence": _confidence(len(data) > 0, exact=True),
    }


def github_agent(question: str, context: Optional[Dict] = None) -> Dict:
    """
    GitHub agent for PR, code review, and CI/CD pipeline queries.
    
    Handles:
    - Open pull requests (org-wide or repository-specific)
    - Failing CI/CD pipelines
    """
    _ = context or {}
    qn = _norm(question)
    
    if "pull request" in qn or " pr " in qn or "prs" in qn:
        return _handle_open_prs(question)
    
    if "failing" in qn or "pipeline" in qn or "workflow" in qn or "ci/cd" in qn or "ci cd" in qn:
        return _handle_failing_pipelines(question)
    
    return {
        "answer": (
            "I could not map this question to a github-agent intent. "
            "Try asking about open pull requests, pipeline status, or CI/CD workflows."
        ),
        "data": [],
        "confidence": "low",
    }
