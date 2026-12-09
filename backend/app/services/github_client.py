import asyncio
import hashlib
from typing import Any
import re
import logging
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit
import httpx
from app.config import settings

logger = logging.getLogger(__name__)

class GitHubAPIError(Exception):
    def __init__(self, message: str, status_code: int = 500):
        super().__init__(message)
        self.message = message
        self.status_code = status_code

class GitHubNotFoundError(GitHubAPIError):
    pass

class GitHubRateLimitError(GitHubAPIError):
    pass

class GitHubAuthError(GitHubAPIError):
    pass

def compute_git_blob_sha(content_bytes: bytes) -> str:
    """Computes the 40-character Git blob SHA-1 according to Git's object format."""
    header = f"blob {len(content_bytes)}\x00".encode("ascii")
    return hashlib.sha1(header + content_bytes).hexdigest()


class GitHubClient:
    BASE_URL = "https://api.github.com"

    def __init__(self, token: str | None = None):
        self.token = token or settings.GITHUB_TOKEN
        self.headers = {
            "Accept": "application/vnd.github.v3+json",
            "User-Agent": "RepoMind-Agent/1.0",
        }
        if self.token:
            self.headers["Authorization"] = f"Bearer {self.token}"

    def _handle_response_error(self, response: httpx.Response, context: str):
        if response.status_code == 404:
            raise GitHubNotFoundError(f"Repository not found on GitHub: {context}", status_code=404)
        elif response.status_code in (403, 429):
            rate_limit_remaining = response.headers.get("x-ratelimit-remaining", "0")
            if rate_limit_remaining == "0" or "rate limit" in response.text.lower():
                raise GitHubRateLimitError(
                    "GitHub API rate limit exceeded. Please configure GITHUB_TOKEN in .env or try again later.",
                    status_code=response.status_code,
                )
            raise GitHubAPIError(f"Access forbidden by GitHub: {response.text}", status_code=response.status_code)
        elif response.status_code == 401:
            raise GitHubAuthError("GitHub authentication failed. Check your GITHUB_TOKEN.", status_code=401)
        elif response.is_error:
            raise GitHubAPIError(
                f"GitHub API error ({response.status_code}): {response.text}",
                status_code=response.status_code,
            )

    async def get_repository(self, owner: str, repo: str) -> dict[str, Any]:
        url = f"{self.BASE_URL}/repos/{owner}/{repo}"
        async with httpx.AsyncClient(timeout=15.0, trust_env=False) as client:
            response = await client.get(url, headers=self.headers)
            if response.is_error:
                self._handle_response_error(response, f"{owner}/{repo}")
            return response.json()

    async def get_issues(
        self,
        owner: str,
        repo: str,
        max_pages: int | None = None,
        per_page: int = 100,
    ) -> list[dict[str, Any]]:
        """
        Retrieves all issue pages unless max_pages explicitly limits the scope.
        Pull requests returned by GitHub's Issues API are excluded.
        """
        url = f"{self.BASE_URL}/repos/{owner}/{repo}/issues"
        params = {
            "state": "all",
            "per_page": per_page,
            "page": 1,
            "sort": "created",
            "direction": "desc",
        }
        page_data = await self._get_paginated_items(
            url,
            params,
            f"{owner}/{repo} issues",
            max_pages,
        )
        return [item for item in page_data if "pull_request" not in item]

    async def get_pull_requests(
        self,
        owner: str,
        repo: str,
        max_pages: int | None = None,
        per_page: int = 100,
    ) -> list[dict[str, Any]]:
        """
        Retrieves all pull-request pages unless max_pages explicitly limits scope.
        """
        url = f"{self.BASE_URL}/repos/{owner}/{repo}/pulls"
        params = {
            "state": "all",
            "per_page": per_page,
            "page": 1,
            "sort": "created",
            "direction": "desc",
        }
        return await self._get_paginated_items(
            url,
            params,
            f"{owner}/{repo} pull requests",
            max_pages,
            log_page_progress=True,
        )

    @staticmethod
    def _canonical_url(url: str) -> str:
        parts = urlsplit(url)
        query = sorted(parse_qsl(parts.query))
        return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip('/'), urlencode(query), ''))

    def _is_safe_pagination_url(self, next_url: str, initial_url: str) -> bool:
        base_parts = urlsplit(self.BASE_URL)
        next_parts = urlsplit(next_url)
        init_parts = urlsplit(initial_url)

        # Security check: scheme and host must strictly match api.github.com
        if next_parts.scheme != base_parts.scheme or next_parts.netloc != base_parts.netloc:
            return False

        init_path = init_parts.path.rstrip('/')
        next_path = next_parts.path.rstrip('/')

        # Direct path match
        if next_path == init_path:
            return True

        # Extract target resource tail from initial endpoint
        repos_match = re.match(r'^/repos/([^/]+)/([^/]+)/(.+)$', init_path)
        numeric_repo_match = re.match(r'^/repositories/(\d+)/(.+)$', init_path)

        if repos_match:
            owner, repo, expected_tail = repos_match.group(1), repos_match.group(2), repos_match.group(3)
            # Allowed next_path shapes:
            # 1. Same repo path: /repos/{owner}/{repo}/{expected_tail}
            if next_path == f'/repos/{owner}/{repo}/{expected_tail}':
                return True
            # 2. Canonical numeric repo id path returned by GitHub: /repositories/\d+/{expected_tail}
            next_numeric_match = re.match(r'^/repositories/\d+/(.+)$', next_path)
            if next_numeric_match and next_numeric_match.group(1) == expected_tail:
                return True
            return False

        elif numeric_repo_match:
            repo_id, expected_tail = numeric_repo_match.group(1), numeric_repo_match.group(2)
            if next_path == f'/repositories/{repo_id}/{expected_tail}':
                return True
            next_repos_match = re.match(r'^/repos/([^/]+)/([^/]+)/(.+)$', next_path)
            if next_repos_match and next_repos_match.group(3) == expected_tail:
                return True
            return False

        return False

    async def _get_paginated_items(
        self,
        url: str,
        params: dict[str, Any] | None,
        context: str,
        max_pages: int | None,
        log_page_progress: bool = False,
    ) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        visited_urls: set[str] = set()
        page_count = 0
        initial_url = url
        initial_params = dict(params or {})
        max_retries = 3
        async with httpx.AsyncClient(timeout=20.0, trust_env=False) as client:
            while url:
                canonical = self._canonical_url(url)
                if canonical in visited_urls:
                    raise GitHubAPIError(
                        f"GitHub returned a repeated pagination link while fetching {context}."
                    )
                visited_urls.add(canonical)

                # Bounded retry loop for transient network/server errors
                response = None
                for attempt in range(max_retries):
                    try:
                        response = await client.get(
                            url,
                            headers=self.headers,
                            params=params,
                        )
                        # Retry transient 5xx server errors
                        if response.status_code in (500, 502, 503, 504) and attempt < max_retries - 1:
                            logger.warning(
                                "GitHub transient error %d fetching %s (attempt %d/%d). Retrying...",
                                response.status_code,
                                context,
                                attempt + 1,
                                max_retries,
                            )
                            await asyncio.sleep(0.5 * (2**attempt))
                            continue
                        break
                    except (httpx.TimeoutException, httpx.NetworkError) as exc:
                        if attempt < max_retries - 1:
                            logger.warning(
                                "GitHub network/timeout error fetching %s: %s (attempt %d/%d). Retrying...",
                                context,
                                exc,
                                attempt + 1,
                                max_retries,
                            )
                            await asyncio.sleep(0.5 * (2**attempt))
                            continue
                        raise GitHubAPIError(
                            f"GitHub request timed out or network error while fetching {context}: {exc}"
                        ) from exc

                params = None
                page_count += 1
                if response is None:
                    raise GitHubAPIError(f"Failed to fetch {context}.")

                if response.is_error:
                    if log_page_progress:
                        logger.warning(
                            "GitHub pull-request page failed: page=%d records=0 "
                            "has_next_page=false status_code=%d",
                            page_count,
                            response.status_code,
                        )
                    self._handle_response_error(
                        response, f"{context} (page {page_count})"
                    )
                try:
                    page_data = response.json()
                except ValueError as error:
                    if log_page_progress:
                        logger.warning(
                            "GitHub pull-request page was invalid: page=%d "
                            "records=unknown has_next_page=unknown",
                            page_count,
                        )
                    raise GitHubAPIError(
                        f"GitHub returned invalid JSON while fetching {context} "
                        f"(page {page_count})."
                    ) from error
                if not isinstance(page_data, list) or any(
                    not isinstance(item, dict) for item in page_data
                ):
                    if log_page_progress:
                        logger.warning(
                            "GitHub pull-request page was invalid: page=%d "
                            "records=unknown has_next_page=unknown",
                            page_count,
                        )
                    raise GitHubAPIError(
                        f"GitHub returned an unexpected response while fetching {context} "
                        f"(page {page_count})."
                    )
                items.extend(page_data)

                link_header = getattr(response, "headers", {}).get("link", "")
                next_link = response.links.get("next", {}).get("url")
                if log_page_progress:
                    logger.info(
                        "GitHub pull-request page fetched: page=%d records=%d "
                        "has_next_page=%s",
                        page_count,
                        len(page_data),
                        bool(next_link),
                    )
                if not next_link and re.search(r"\brel\s*=\s*['\"]?next\b", link_header, re.IGNORECASE):
                    raise GitHubAPIError(
                        f"GitHub returned an invalid pagination link while fetching {context}."
                    )
                if not page_data and not next_link:
                    break
                if max_pages is not None and page_count >= max_pages:
                    break
                if not next_link:
                    if len(page_data) < initial_params.get("per_page", 100):
                        break
                    parts = urlsplit(url)
                    query = dict(parse_qsl(parts.query))
                    next_page = int(query.get("page", initial_params.get("page", 1))) + 1
                    query = {**initial_params, **query, "page": next_page}
                    url = urlunsplit(
                        (parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment)
                    )
                    continue
                next_link = urljoin(url, next_link)
                if not self._is_safe_pagination_url(next_link, initial_url):
                    raise GitHubAPIError(
                        f"GitHub returned an unexpected pagination link while fetching {context}."
                    )
                url = next_link
        if log_page_progress:
            logger.info(
                "GitHub pull-request pagination finished: pages_fetched=%d "
                "total_records_fetched=%d has_next_page=%s",
                page_count,
                len(items),
                bool(next_link) if "next_link" in locals() else False,
            )
        return items

    async def get_pull_request_commits(
        self,
        owner: str,
        repo: str,
        pull_number: int,
        max_pages: int = 1,
        per_page: int = 50,
    ) -> list[dict[str, Any]]:
        """
        Retrieves commits associated with a specific pull request.
        """
        commits: list[dict[str, Any]] = []
        async with httpx.AsyncClient(timeout=20.0, trust_env=False) as client:
            for page in range(1, max_pages + 1):
                url = f"{self.BASE_URL}/repos/{owner}/{repo}/pulls/{pull_number}/commits"
                params = {"per_page": per_page, "page": page}
                response = await client.get(url, headers=self.headers, params=params)
                if response.is_error:
                    self._handle_response_error(
                        response, f"{owner}/{repo} PR #{pull_number} commits (page {page})"
                    )

                page_data = response.json()
                if not isinstance(page_data, list) or len(page_data) == 0:
                    break

                for item in page_data:
                    commits.append(item)

                if len(page_data) < per_page:
                    break

        return commits

    async def get_pull_request_files(
        self,
        owner: str,
        repo: str,
        pull_number: int,
        max_pages: int = 2,
        per_page: int = 50,
    ) -> list[dict[str, Any]]:
        """
        Retrieves changed files and code diff patches for a specific pull request.
        """
        files: list[dict[str, Any]] = []
        async with httpx.AsyncClient(timeout=20.0, trust_env=False) as client:
            for page in range(1, max_pages + 1):
                url = f"{self.BASE_URL}/repos/{owner}/{repo}/pulls/{pull_number}/files"
                params = {"per_page": per_page, "page": page}
                response = await client.get(url, headers=self.headers, params=params)
                if response.is_error:
                    self._handle_response_error(
                        response, f"{owner}/{repo} PR #{pull_number} files (page {page})"
                    )

                page_data = response.json()
                if not isinstance(page_data, list) or len(page_data) == 0:
                    break

                for item in page_data:
                    files.append(item)

                if len(page_data) < per_page:
                    break

        return files

    @staticmethod
    def _get_tree_via_git(owner: str, repo: str) -> list[dict[str, Any]]:
        """Fallback to git clone metadata when GitHub API tree endpoint is rate limited."""
        try:
            import os
            import shutil
            import subprocess
            import tempfile
            tmp_parent = tempfile.mkdtemp(prefix=f"repomind_{owner}_{repo}_")
            tmp_dir = os.path.join(tmp_parent, f"{owner}_{repo}")
            subprocess.run(
                ["git", "clone", "--depth", "1", "--filter=blob:none", "--no-checkout", f"https://github.com/{owner}/{repo}.git", tmp_dir],
                capture_output=True,
                check=True,
                timeout=30,
            )
            tree_res = subprocess.run(
                ["git", "-C", tmp_dir, "ls-tree", "-r", "HEAD"],
                capture_output=True,
                text=True,
                check=True,
                timeout=15,
            )
            entries = []
            for line in tree_res.stdout.strip().splitlines():
                parts = line.split(None, 3)
                if len(parts) == 4:
                    mode, type_, sha, path = parts
                    entries.append({"mode": mode, "type": type_, "sha": sha, "path": path, "size": 0})
            shutil.rmtree(tmp_parent, ignore_errors=True)
            return entries
        except Exception as e:
            logger.warning(f"Git CLI tree fallback failed for {owner}/{repo}: {e}")
            return []

    async def get_repository_tree_with_metadata(
        self, owner: str, repo: str, default_branch: str = "main"
    ) -> dict[str, Any]:
        """
        Retrieves the repository tree and metadata (including truncation status).
        Returns {"tree": list[dict[str, Any]], "truncated": bool, "sha": str | None}
        """
        async with httpx.AsyncClient(timeout=25.0, trust_env=False) as client:
            url = f"{self.BASE_URL}/repos/{owner}/{repo}/git/trees/{default_branch}?recursive=1"
            response = await client.get(url, headers=self.headers)
            if response.status_code == 404 and default_branch == "main":
                # Fallback to master
                url_master = f"{self.BASE_URL}/repos/{owner}/{repo}/git/trees/master?recursive=1"
                response = await client.get(url_master, headers=self.headers)
            elif response.status_code == 401 and "Authorization" in self.headers:
                # If authentication failed due to invalid token, retry unauthenticated for public repos
                unauth_headers = {k: v for k, v in self.headers.items() if k != "Authorization"}
                response = await client.get(url, headers=unauth_headers)
                if response.status_code == 404 and default_branch == "main":
                    url_master = f"{self.BASE_URL}/repos/{owner}/{repo}/git/trees/master?recursive=1"
                    response = await client.get(url_master, headers=unauth_headers)

            if response.status_code == 403 and default_branch in ("main", "master", "HEAD"):
                # REST API rate limited on default branch - fall back to Git CLI shallow metadata
                git_tree = self._get_tree_via_git(owner, repo)
                if git_tree:
                    return {"tree": git_tree, "truncated": False, "sha": None}

            if response.is_error:
                self._handle_response_error(response, f"{owner}/{repo} tree")

            data = response.json()
            return {
                "tree": data.get("tree", []),
                "truncated": bool(data.get("truncated", False)),
                "sha": data.get("sha"),
            }

    async def get_repository_tree(
        self, owner: str, repo: str, default_branch: str = "main"
    ) -> list[dict[str, Any]]:
        """
        Retrieves the repository tree recursively using the GitHub Git Trees API.
        """
        meta = await self.get_repository_tree_with_metadata(owner, repo, default_branch)
        return meta.get("tree", [])

    async def get_file_content_bytes(
        self, owner: str, repo: str, path: str, ref: str = "HEAD"
    ) -> tuple[bytes | None, str | None]:
        """
        Fetches the raw bytes of a single repository file at ref.
        Returns (content_bytes, error_reason).
        """
        raw_url = f"https://raw.githubusercontent.com/{owner}/{repo}/{ref}/{path}"
        headers = {}
        if self.token:
            headers["Authorization"] = f"token {self.token}"

        try:
            async with httpx.AsyncClient(timeout=15.0, trust_env=False) as client:
                response = await client.get(raw_url, headers=headers)
                if response.status_code == 200:
                    return response.content, None
                if headers and response.status_code in (401, 403, 404):
                    unauth_response = await client.get(raw_url)
                    if unauth_response.status_code == 200:
                        return unauth_response.content, None
                    if unauth_response.status_code == 404:
                        return None, "file_not_found"
                    if unauth_response.status_code in (401, 403):
                        return None, "auth_or_rate_limit"

                if ref == "HEAD":
                    for fallback_ref in ("master", "main"):
                        fallback_url = f"https://raw.githubusercontent.com/{owner}/{repo}/{fallback_ref}/{path}"
                        fallback_res = await client.get(fallback_url)
                        if fallback_res.status_code == 200:
                            return fallback_res.content, None

                if response.status_code == 404:
                    return None, "file_not_found"
                if response.status_code in (401, 403):
                    return None, "auth_or_rate_limit"
                return None, f"http_status_{response.status_code}"
        except httpx.TimeoutException:
            return None, "transient_network_timeout"
        except Exception as e:
            return None, f"network_error: {str(e)}"

    async def get_file_content(
        self, owner: str, repo: str, path: str, ref: str = "HEAD"
    ) -> str | None:
        """
        Fetches the raw text content of a single repository file.
        """
        content_bytes, _ = await self.get_file_content_bytes(owner, repo, path, ref=ref)
        if content_bytes is not None:
            try:
                return content_bytes.decode("utf-8")
            except UnicodeDecodeError:
                return content_bytes.decode("latin-1", errors="replace")
        return None

    async def resolve_issue_baseline_commit(
        self,
        owner: str,
        repo: str,
        issue_number: int | None = None,
        pinned_commit_sha: str | None = None,
        issue_state: str | None = None,
    ) -> dict[str, Any]:
        """
        Determines the exact target commit SHA for historical baseline reconstruction.
        Hierarchy:
        1. Explicit `pinned_commit_sha` (strict: never silently falls back to HEAD if invalid).
        2. Linked merged/closed PR pre-fix commit (`merge_parents[0]` or `base.sha`) or closing commit parent.
        3. Repository default branch HEAD ONLY when open / non-historical and reachable.
        """
        async with httpx.AsyncClient(timeout=20.0, trust_env=False) as client:
            async def _get(url: str, extra_headers: dict[str, str] | None = None) -> tuple[int, Any]:
                req_headers = {**self.headers, **(extra_headers or {})}
                try:
                    resp = await client.get(url, headers=req_headers)
                    if resp.status_code == 401 and "Authorization" in req_headers:
                        unauth = {k: v for k, v in req_headers.items() if k != "Authorization"}
                        resp = await client.get(url, headers=unauth)
                    if resp.status_code == 200:
                        return 200, resp.json()
                    return resp.status_code, None
                except Exception as exc:
                    logger.warning(f"GitHub HTTP request failed for {url}: {exc}")
                    return 503, None

            # 1. Explicit commit pin takes strict precedence
            if pinned_commit_sha and pinned_commit_sha.strip():
                ref = pinned_commit_sha.strip()
                status, data = await _get(f"{self.BASE_URL}/repos/{owner}/{repo}/commits/{ref}")
                if status == 200 and isinstance(data, dict) and data.get("sha"):
                    return {
                        "commit_sha": data["sha"],
                        "source": "explicit_commit_pin",
                        "strict_historical": True,
                        "pr_number": None,
                        "base_sha": None,
                        "merge_commit_sha": None,
                        "error": None,
                    }
                return {
                    "commit_sha": None,
                    "source": "pinned_commit_unverified",
                    "strict_historical": True,
                    "pr_number": None,
                    "base_sha": None,
                    "merge_commit_sha": None,
                    "error": f"Pinned commit '{ref}' could not be verified on GitHub (status={status}).",
                }

            # 2. Automatic PR / closing-commit resolution for tracked issues
            if issue_number and issue_number > 0:
                tl_status, tl = await _get(
                    f"{self.BASE_URL}/repos/{owner}/{repo}/issues/{issue_number}/timeline?per_page=100",
                    {"Accept": "application/vnd.github+json"},
                )
                closing_commits: list[str] = []
                candidate_prs: dict[int, dict[str, Any]] = {}

                if tl_status == 200 and isinstance(tl, list):
                    for ev in tl:
                        ev_type = ev.get("event")
                        if ev_type == "cross-referenced":
                            src = (ev.get("source") or {}).get("issue") or {}
                            if src.get("pull_request") and src.get("number"):
                                pnum = int(src["number"])
                                if pnum not in candidate_prs:
                                    ps, pd = await _get(f"{self.BASE_URL}/repos/{owner}/{repo}/pulls/{pnum}")
                                    if ps == 200 and isinstance(pd, dict):
                                        candidate_prs[pnum] = pd
                        elif ev_type in ("closed", "referenced", "merged") and ev.get("commit_id"):
                            cid = str(ev["commit_id"])
                            if cid not in closing_commits:
                                closing_commits.append(cid)

                for cid in closing_commits[:3]:
                    ps, plist = await _get(f"{self.BASE_URL}/repos/{owner}/{repo}/commits/{cid}/pulls")
                    if ps == 200 and isinstance(plist, list):
                        for pd in plist:
                            if pd.get("number"):
                                candidate_prs[int(pd["number"])] = pd

                if not candidate_prs and (issue_state or "").lower() == "closed":
                    qs, sr = await _get(f"{self.BASE_URL}/search/issues?q=repo:{owner}/{repo}+type:pr+{issue_number}&per_page=5")
                    if qs == 200 and isinstance(sr, dict):
                        for item in sr.get("items") or []:
                            pnum = item.get("number")
                            if pnum and int(pnum) not in candidate_prs:
                                ps, pd = await _get(f"{self.BASE_URL}/repos/{owner}/{repo}/pulls/{int(pnum)}")
                                if ps == 200 and isinstance(pd, dict):
                                    candidate_prs[int(pnum)] = pd

                merged_prs = [p for p in candidate_prs.values() if p.get("merged_at")]
                chosen_pr = merged_prs[0] if merged_prs else (list(candidate_prs.values())[0] if candidate_prs else None)
                if chosen_pr:
                    base_sha = (chosen_pr.get("base") or {}).get("sha")
                    merge_sha = chosen_pr.get("merge_commit_sha")
                    pre_fix_sha = base_sha
                    if chosen_pr.get("merged_at") and merge_sha:
                        cs, cdata = await _get(f"{self.BASE_URL}/repos/{owner}/{repo}/commits/{merge_sha}")
                        if cs == 200 and isinstance(cdata, dict) and cdata.get("parents"):
                            pre_fix_sha = cdata["parents"][0].get("sha") or base_sha
                    if pre_fix_sha:
                        return {
                            "commit_sha": pre_fix_sha,
                            "source": "pr_pre_fix_commit",
                            "strict_historical": True,
                            "pr_number": chosen_pr.get("number"),
                            "base_sha": base_sha,
                            "merge_commit_sha": merge_sha,
                            "error": None,
                        }

                # Fallback to closing commit's parent if issue was closed directly by commit without PR
                if (issue_state or "").lower() == "closed" and closing_commits:
                    cs, cdata = await _get(f"{self.BASE_URL}/repos/{owner}/{repo}/commits/{closing_commits[0]}")
                    if cs == 200 and isinstance(cdata, dict) and cdata.get("parents"):
                        return {
                            "commit_sha": cdata["parents"][0].get("sha"),
                            "source": "closing_commit_parent",
                            "strict_historical": True,
                            "pr_number": None,
                            "base_sha": None,
                            "merge_commit_sha": closing_commits[0],
                            "error": None,
                        }

            # 3. Default branch HEAD when no historical commit/PR applies
            rs, rdata = await _get(f"{self.BASE_URL}/repos/{owner}/{repo}")
            def_branch = (rdata.get("default_branch") if rs == 200 and isinstance(rdata, dict) else None) or "main"
            bs, bdata = await _get(f"{self.BASE_URL}/repos/{owner}/{repo}/branches/{def_branch}")
            head_sha = ((bdata.get("commit") or {}).get("sha")) if bs == 200 and isinstance(bdata, dict) else None
            return {
                "commit_sha": head_sha,
                "source": "repository_head" if head_sha else "head_unavailable",
                "strict_historical": False,
                "pr_number": None,
                "base_sha": None,
                "merge_commit_sha": None,
                "error": None if head_sha else f"Could not resolve branch '{def_branch}' HEAD.",
            }
