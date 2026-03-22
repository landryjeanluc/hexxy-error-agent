import subprocess
import os
import re
import logging
import tempfile
from datetime import datetime
from config import REPO_MAP, GITHUB_TOKEN, HEXXY_CALLBACK_URL, AGENT_SECRET, MAX_FILES_CHANGED

logger = logging.getLogger(__name__)


def git(repo_path: str, args: list[str]) -> subprocess.CompletedProcess:
    """Run a git command in repo_path. Raises CalledProcessError on non-zero exit."""
    logger.debug("git %s (cwd=%s)", " ".join(args), repo_path)
    return subprocess.run(
        ["git"] + args,
        cwd=repo_path, capture_output=True, text=True, check=True
    )


def get_changed_files(repo_path: str) -> list[str]:
    """
    Return all files that have changed relative to HEAD — both staged and unstaged.
    Combines `git diff --name-only HEAD` (staged + unstaged tracked changes)
    and `git status --short` (untracked new files added by Claude Code).
    """
    changed: set[str] = set()

    # Staged and unstaged changes to tracked files
    result = subprocess.run(
        ["git", "diff", "--name-only", "HEAD"],
        cwd=repo_path, capture_output=True, text=True
    )
    for line in result.stdout.strip().splitlines():
        if line:
            changed.add(line)

    # Catch new/untracked files and any other status entries
    status_result = subprocess.run(
        ["git", "status", "--short"],
        cwd=repo_path, capture_output=True, text=True
    )
    for line in status_result.stdout.strip().splitlines():
        if line:
            # Format is "XY filename" — filename starts at index 3
            filename = line[3:].strip()
            if filename:
                changed.add(filename)

    return list(changed)


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9-]", "-", text.lower())[:40].strip("-")


async def run_remediation(payload) -> None:
    """
    Full remediation flow for one error event.
    Always resets the repo to its default branch before returning,
    whether the fix succeeded or failed.
    """
    repo = REPO_MAP[payload.client_id]
    repo_path = repo["local_path"]
    branch_name: str | None = None

    logger.info(
        "Starting remediation — event_id=%s client=%s error=%s",
        payload.event_id, payload.client_id, payload.error_type
    )

    try:
        slug        = slugify(f"{payload.error_type}-{payload.source_file or 'unknown'}")
        ts          = datetime.now().strftime("%Y%m%d-%H%M")
        branch_name = f"auto-fix/{payload.client_id}/{slug}/{ts}"

        # Ensure we start from a clean, up-to-date default branch
        logger.info("Checking out %s and pulling latest...", repo["default_branch"])
        git(repo_path, ["checkout", repo["default_branch"]])
        git(repo_path, ["pull", "origin", repo["default_branch"]])
        git(repo_path, ["checkout", "-b", branch_name])
        logger.info("Created branch %s", branch_name)

        logger.info("Handing off to Claude Code CLI — this may take up to 5 minutes...")
        fix_attempted = run_claude_code(repo_path, payload)

        if not fix_attempted:
            logger.info("Claude Code made no changes — aborting branch")
            _cleanup_branch(repo_path, repo["default_branch"], branch_name)
            branch_name = None
            await notify_hexxy(
                payload, status="no_fix", branch=None, pr_url=None,
                detail="Claude Code made no changes"
            )
            return

        changed = get_changed_files(repo_path)
        logger.info("Files changed: %d — %s", len(changed), changed)

        if len(changed) > MAX_FILES_CHANGED:
            logger.warning(
                "Scope limit exceeded (%d files) — aborting branch", len(changed)
            )
            _cleanup_branch(repo_path, repo["default_branch"], branch_name)
            branch_name = None
            await notify_hexxy(
                payload, status="scope_exceeded", branch=None, pr_url=None,
                detail=f"Claude Code modified {len(changed)} files — needs manual review",
                files_changed=len(changed)
            )
            return

        # Stage everything and commit
        git(repo_path, ["add", "-A"])

        try:
            git(repo_path, ["commit", "-m",
                f"auto-fix: {payload.error_type} in {payload.source_file or 'unknown'}\n\n"
                f"Automated fix by Hexxy | Event ID: {payload.event_id}"
            ])
        except subprocess.CalledProcessError as commit_err:
            if "nothing to commit" in commit_err.stderr or "nothing to commit" in commit_err.stdout:
                logger.info("git commit reported nothing to commit — treating as no_fix")
                _cleanup_branch(repo_path, repo["default_branch"], branch_name)
                branch_name = None
                await notify_hexxy(
                    payload, status="no_fix", branch=None, pr_url=None,
                    detail="Claude Code made no changes (git commit: nothing to commit)"
                )
                return
            raise

        git(repo_path, ["push", "origin", branch_name])
        logger.info("Pushed branch %s", branch_name)

        pr_url, pr_number = create_github_pr(repo, branch_name, payload)
        logger.info("PR opened: %s (#%s)", pr_url, pr_number)

        await notify_hexxy(
            payload, status="pr_opened", branch=branch_name,
            pr_url=pr_url, pr_number=pr_number, files_changed=len(changed)
        )

    except Exception as exc:
        logger.exception("Remediation pipeline error — event_id=%s", payload.event_id)
        # Best-effort cleanup: switch back to default branch and delete the fix branch
        if branch_name:
            try:
                _cleanup_branch(repo_path, repo["default_branch"], branch_name)
            except Exception:
                logger.exception("Failed to clean up branch %s after error", branch_name)
        await notify_hexxy(payload, status="error", branch=None, pr_url=None, detail=str(exc))


def _cleanup_branch(repo_path: str, default_branch: str, branch_name: str) -> None:
    """Switch back to default_branch and delete branch_name locally."""
    try:
        git(repo_path, ["checkout", default_branch])
        git(repo_path, ["branch", "-D", branch_name])
        logger.info("Cleaned up branch %s", branch_name)
    except subprocess.CalledProcessError:
        logger.warning("Branch cleanup failed for %s (may not exist locally)", branch_name)


def _sanitize_email_content(text: str) -> str:
    """Strip email noise — signatures, unsubscribe blocks, base64 blobs, image links."""
    if not text:
        return text
    # Remove long URLs (unsubscribe links, tracking links, etc.)
    text = re.sub(r'https?://\S{100,}', '[long-url-removed]', text)
    # Remove image/logo references
    text = re.sub(r'\[https?://\S+\.(png|jpg|gif|svg)\S*\]', '', text, flags=re.IGNORECASE)
    # Remove "Notice: If you DO NOT want to receive..." blocks
    text = re.sub(r'Notice:\s*If you DO NOT want to receive.*?(?=\n\n|\Z)', '', text, flags=re.DOTALL)
    # Remove mailto: duplicates
    text = re.sub(r'<mailto:[^>]+>', '', text)
    # Remove tel: links
    text = re.sub(r'<tel:[^>]+>', '', text)
    # Remove Google Maps links
    text = re.sub(r'https://www\.google\.com/maps/\S+', '[map-link]', text)
    # Collapse excessive whitespace
    text = re.sub(r'\n{4,}', '\n\n\n', text)
    return text.strip()


def run_claude_code(repo_path: str, payload) -> bool:
    """
    Invoke Claude Code CLI to attempt a fix.
    Writes the prompt to a temp file to avoid Windows command-line length limits.
    Returns True if any file changes were detected afterward, False otherwise.
    """
    source_context = ""
    if payload.source_file:
        candidate = os.path.join(repo_path, payload.source_file)
        if os.path.exists(candidate):
            try:
                with open(candidate, "r", encoding="utf-8") as f:
                    source_context = f"\n\nSOURCE FILE ({payload.source_file}):\n{f.read()}"
            except OSError as exc:
                logger.warning("Could not read source file %s: %s", candidate, exc)

    # Sanitize email thread noise from stack_trace (which carries the email body)
    clean_trace = _sanitize_email_content(payload.stack_trace or 'Not available')

    prompt = (
        f"You are fixing a bug in a production application for client: {payload.client_id}.\n\n"
        f"ERROR REPORT\n"
        f"- Type: {payload.error_type}\n"
        f"- Message: {payload.error_message}\n"
        f"- File: {payload.source_file or 'unknown'}\n"
        f"- Line: {payload.source_line or 'unknown'}\n"
        f"- Environment: {payload.environment}\n"
        f"- Timestamp: {payload.timestamp}\n\n"
        f"CONTEXT:\n"
        f"{clean_trace}"
        f"{source_context}\n\n"
        f"INSTRUCTIONS:\n"
        f"- Identify the root cause from the error report and context above\n"
        f"- Make the minimal surgical fix — as few files as possible\n"
        f"- Do NOT refactor unrelated code\n"
        f"- Do NOT change formatting or whitespace outside the fix\n"
        f"- Do NOT add explanatory comments\n"
        f"- If you cannot identify a safe, high-confidence fix, make NO changes at all\n"
        f"- When done, stop. Do not summarize or explain what you did.\n"
    )

    # Write prompt to temp file to avoid Windows 32K command-line limit
    prompt_file = None
    try:
        prompt_file = tempfile.NamedTemporaryFile(
            mode='w', suffix='.txt', prefix='hexxy-prompt-',
            dir=repo_path, delete=False, encoding='utf-8'
        )
        prompt_file.write(prompt)
        prompt_file.close()

        logger.info(
            "Invoking Claude Code CLI (timeout=600s) in %s — prompt written to %s (%d chars)",
            repo_path, prompt_file.name, len(prompt)
        )

        # Use stdin pipe instead of -p argument
        with open(prompt_file.name, 'r', encoding='utf-8') as pf:
            proc = subprocess.Popen(
                ["claude", "--dangerously-skip-permissions", "--print"],
                cwd=repo_path, stdin=pf, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
            )
        try:
            stdout, stderr = proc.communicate(timeout=600)
            result_code = proc.returncode
        except subprocess.TimeoutExpired:
            logger.warning("Claude Code timed out after 600s — killing process tree")
            try:
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                    capture_output=True, timeout=10
                )
            except Exception:
                proc.kill()
            proc.wait(timeout=10)
            raise

        if result_code != 0:
            logger.warning(
                "Claude Code exited with code %d — stderr: %s",
                result_code, (stderr or "")[:500]
            )
        else:
            logger.info("Claude Code completed successfully")

    finally:
        # Clean up temp prompt file
        if prompt_file and os.path.exists(prompt_file.name):
            try:
                os.unlink(prompt_file.name)
            except OSError:
                pass

    changed = get_changed_files(repo_path)
    logger.info("Claude Code produced %d changed file(s)", len(changed))
    return len(changed) > 0


def create_github_pr(repo: dict, branch_name: str, payload) -> tuple[str, int]:
    """Open a GitHub PR and return (html_url, pr_number)."""
    import httpx

    pr_body = (
        "## Automated Fix\n\n"
        f"**Client:** {payload.client_id}  \n"
        f"**Environment:** {payload.environment}  \n"
        f"**Triggered:** {payload.timestamp}  \n"
        f"**Event ID:** {payload.event_id}  \n\n"
        "### Error\n\n"
        f"**Type:** `{payload.error_type}`  \n"
        f"**Message:** {payload.error_message}  \n"
        f"**File:** `{payload.source_file}` line {payload.source_line}  \n\n"
        "### Stack Trace\n\n"
        "```\n"
        f"{payload.stack_trace}\n"
        "```\n\n"
        "---\n"
        "*This PR was opened automatically by Hexxy. Review the diff carefully before merging.*  \n"
        "*Merging will trigger the deployment workflow.*\n"
    )

    logger.info("Creating GitHub PR on %s from branch %s", repo["github_repo"], branch_name)
    r = httpx.post(
        f"https://api.github.com/repos/{repo['github_repo']}/pulls",
        headers={
            "Authorization": f"Bearer {GITHUB_TOKEN}",
            "Accept": "application/vnd.github+json"
        },
        json={
            "title": f"auto-fix: {payload.error_type} in {payload.source_file or 'unknown'}",
            "body":  pr_body,
            "head":  branch_name,
            "base":  repo["default_branch"]
        },
        timeout=30
    )
    r.raise_for_status()
    data = r.json()
    return data["html_url"], data["number"]


async def notify_hexxy(
    payload,
    status: str,
    branch: str | None,
    pr_url: str | None,
    pr_number: int | None = None,
    detail: str | None = None,
    files_changed: int | None = None
) -> None:
    """POST the remediation result back to Hexxy."""
    import httpx

    body = {
        "event_id":      payload.event_id,
        "fingerprint":   payload.fingerprint,
        "client_id":     payload.client_id,
        "status":        status,
        "branch":        branch,
        "pr_url":        pr_url,
        "pr_number":     pr_number,
        "files_changed": files_changed,
        "detail":        detail
    }
    logger.info("Notifying Hexxy — event_id=%s status=%s", payload.event_id, status)
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.post(
                HEXXY_CALLBACK_URL,
                json=body,
                headers={"X-Agent-Secret": AGENT_SECRET or ""}
            )
            r.raise_for_status()
            logger.info("Hexxy callback acknowledged — status=%s", status)
    except Exception as exc:
        logger.error("Failed to notify Hexxy: %s", exc)
