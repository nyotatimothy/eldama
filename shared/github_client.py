"""
GitHub API integration — reads PRs, issues and CI/CD pipeline status.
"""
import os

from github import Github, GithubException
from shared.config import get_github_config


GITHUB_API_TIMEOUT_SECONDS = int(os.environ.get("GITHUB_API_TIMEOUT_SECONDS", "12"))
GITHUB_MAX_REPOS_SCAN = int(os.environ.get("GITHUB_MAX_REPOS_SCAN", "25"))


def _client() -> Github:
    # Keep requests bounded so orchestrated queries do not block the whole response.
    cfg = get_github_config()
    return Github(cfg.get("token") or "", timeout=GITHUB_API_TIMEOUT_SECONDS)


def _github_org() -> str:
    cfg = get_github_config()
    return cfg.get("org") or ""


def get_open_prs(repo_name: str = None) -> list:
    """Return open pull requests across the org or for a specific repo."""
    try:
        g = _client()
        org = g.get_organization(_github_org())
        results = []

        repos = [org.get_repo(repo_name)] if repo_name else list(org.get_repos())[:GITHUB_MAX_REPOS_SCAN]
        for repo in repos:
            try:
                for pr in repo.get_pulls(state="open"):
                    results.append({
                        "repo": repo.name,
                        "pr_number": pr.number,
                        "title": pr.title,
                        "author": pr.user.login,
                        "created_at": str(pr.created_at),
                        "draft": pr.draft,
                    })
                    if len(results) >= 50:
                        return results
            except GithubException:
                continue

        return results
    except Exception as e:
        return [{"error": str(e)}]


def get_failing_pipelines() -> list:
    """Return GitHub Actions workflow runs that are currently failing."""
    try:
        g = _client()
        org = g.get_organization(_github_org())
        failing = []

        for repo in list(org.get_repos())[:GITHUB_MAX_REPOS_SCAN]:
            try:
                for run in repo.get_workflow_runs(status="failure"):
                    failing.append({
                        "repo": repo.name,
                        "workflow": run.name,
                        "branch": run.head_branch,
                        "failed_at": str(run.updated_at),
                        "url": run.html_url,
                    })
                    if len(failing) >= 20:
                        return failing
            except GithubException:
                continue

        return failing
    except Exception as e:
        return [{"error": str(e)}]
