import json
import logging
import os
import subprocess
from typing import Any, Dict, List

import anthropic
import requests


logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

MAX_DIFF_CHARS = 12000


def get_env_or_default(name: str, default: str) -> str:
    value = os.getenv(name)
    if value is None:
        return default

    normalized = value.strip()
    return normalized or default


REVIEW_MODEL = get_env_or_default("ANTHROPIC_REVIEW_MODEL", "claude-sonnet-4-6")


def require_env(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


def run_git_command(args: List[str]) -> str:
    result = subprocess.run(args, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(
            f"Command failed: {' '.join(args)}\nstdout: {result.stdout}\nstderr: {result.stderr}"
        )
    return result.stdout


def get_github_event() -> Dict[str, Any]:
    event_path = require_env("GITHUB_EVENT_PATH")
    with open(event_path, "r", encoding="utf-8") as event_file:
        return json.load(event_file)


def get_diff() -> str:
    base_branch = get_env_or_default("GITHUB_BASE_REF", "main")
    base_ref = f"origin/{base_branch}"

    logger.info("Fetching base branch %s", base_ref)
    subprocess.run(
        ["git", "fetch", "origin", base_branch],
        capture_output=True,
        text=True,
        check=False,
    )

    diff = run_git_command(["git", "diff", f"{base_ref}...HEAD"])
    if not diff.strip():
        logger.info("No diff found against %s", base_ref)
        return ""

    if len(diff) > MAX_DIFF_CHARS:
        logger.info("Truncating diff from %s to %s characters", len(diff), MAX_DIFF_CHARS)
    return diff[:MAX_DIFF_CHARS]


def request_review(diff: str) -> str:
    client = anthropic.Anthropic(api_key=require_env("ANTHROPIC_API_KEY"))
    message = client.messages.create(
        model=REVIEW_MODEL,
        max_tokens=2000,
        messages=[
            {
                "role": "user",
                "content": f"""Review this pull request diff. Be concise, actionable, and specific.

Focus on:
- Logic bugs or edge cases
- Security issues (injection, auth, secrets)
- Performance red flags (N+1, sync I/O in hot path)
- Missing error handling
- API contract violations

Skip minor style issues caught by linters.

Diff:
{diff}

Format your response as markdown with sections for Issues Found and Suggestions.""",
            }
        ],
    )

    parts = [block.text for block in message.content if getattr(block, "type", "") == "text"]
    return "\n\n".join(parts).strip()


def post_comment(review_text: str) -> None:
    event = get_github_event()
    pr_number = event.get("pull_request", {}).get("number") or event.get("number")
    if not pr_number:
        raise RuntimeError("Could not determine pull request number from GitHub event payload.")

    repository = require_env("GITHUB_REPOSITORY")
    github_token = require_env("GITHUB_TOKEN")

    url = f"https://api.github.com/repos/{repository}/issues/{pr_number}/comments"
    headers = {
        "Authorization": f"Bearer {github_token}",
        "Accept": "application/vnd.github+json",
        "Content-Type": "application/json",
    }
    payload = {
        "body": (
            "## Claude Code Review\n\n"
            f"{review_text}\n\n"
            "---\n"
            "*Reviewed by Claude Sonnet. Always require human approval before merging.*"
        )
    }

    response = requests.post(url, json=payload, headers=headers, timeout=30)
    response.raise_for_status()
    logger.info("Review posted with status %s", response.status_code)


def main() -> None:
    diff = get_diff()
    if not diff:
        post_comment("No diff detected against the pull request base branch.")
        return

    review_text = request_review(diff)
    if not review_text:
        raise RuntimeError("Claude returned an empty review response.")

    post_comment(review_text)


if __name__ == "__main__":
    main()