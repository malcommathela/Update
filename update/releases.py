from __future__ import annotations

import base64
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

from update import records as rec
from update.versions import channel_of

Transport = Callable[[str, dict[str, str], bytes | None], tuple[int, dict[str, str], bytes]]

USER_AGENT = "update-tracker/0.1 (+local maintenance; stdlib)"


class ReleaseSourceError(RuntimeError):
    pass


class RateLimitedError(ReleaseSourceError):
    def __init__(self, message: str, retry_after: int | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class OfflineError(ReleaseSourceError):
    pass


class UnsupportedSourceError(ReleaseSourceError):
    pass


def urllib_transport(url: str, headers: dict[str, str], data: bytes | None) -> tuple[int, dict[str, str], bytes]:
    request = urllib.request.Request(url, data=data, headers=headers, method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.status, {key.lower(): value for key, value in response.headers.items()}, response.read()
    except urllib.error.HTTPError as exc:
        body = exc.read() if hasattr(exc, "read") else b""
        response_headers = {key.lower(): value for key, value in exc.headers.items()} if exc.headers else {}
        return exc.code, response_headers, body
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ReleaseSourceError(f"network failure for {url}: {exc}") from exc


def fetch_json(
    url: str,
    *,
    transport: Transport = urllib_transport,
    offline: bool = False,
    retries: int = 2,
    sleep: Callable[[float], None] = time.sleep,
    extra_headers: dict[str, str] | None = None,
) -> Any:
    if offline:
        raise OfflineError(f"offline mode: refusing network fetch for {url}")
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if extra_headers:
        headers.update(extra_headers)
    last_error: ReleaseSourceError | None = None
    for attempt in range(retries + 1):
        status, response_headers, body = transport(url, headers, None)
        if status == 429 or (
            status == 403
            and (response_headers.get("x-ratelimit-remaining") == "0" or "retry-after" in response_headers)
        ):
            retry_after_raw = response_headers.get("retry-after")
            retry_after = int(retry_after_raw) if retry_after_raw and str(retry_after_raw).isdigit() else None
            raise RateLimitedError(f"rate limited by {url} (status {status})", retry_after)
        if 500 <= status < 600:
            last_error = ReleaseSourceError(f"server error {status} for {url}")
            if attempt < retries:
                sleep(0.5 * (2**attempt))
                continue
            raise last_error
        if status == 404:
            raise ReleaseSourceError(f"not found: {url}")
        if status != 200:
            raise ReleaseSourceError(f"unexpected status {status} for {url}")
        try:
            return json.loads(body.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ReleaseSourceError(f"invalid JSON from {url}") from exc
    raise last_error or ReleaseSourceError(f"failed to fetch {url}")


def fetch_text(
    url: str,
    *,
    transport: Transport = urllib_transport,
    offline: bool = False,
) -> str:
    if offline:
        raise OfflineError(f"offline mode: refusing network fetch for {url}")
    status, _headers, body = transport(url, {"User-Agent": USER_AGENT, "Accept": "text/plain"}, None)
    if status == 429:
        raise RateLimitedError(f"rate limited by {url}")
    if status != 200:
        raise ReleaseSourceError(f"unexpected status {status} for {url}")
    return body.decode("utf-8-sig")


def _github_release_records(owner_repo: str, releases: list[Any], component_id: str) -> list[dict[str, Any]]:
    repo = rec.normalize_source_id("github", owner_repo)
    records: list[dict[str, Any]] = []
    for item in releases:
        if not isinstance(item, dict) or item.get("draft"):
            continue
        tag = str(item.get("tag_name") or "")
        if not tag:
            continue
        version = tag[1:] if tag[:1] in ("v", "V") and len(tag) > 1 and tag[1].isdigit() else tag
        records.append(
            rec.make_release(
                component_id=component_id,
                source_kind="github-release",
                source_id=repo,
                version_original=tag,
                channel=channel_of(version),
                is_prerelease=bool(item.get("prerelease")) or channel_of(version) == "prerelease",
                published_at=str(item.get("published_at")) if item.get("published_at") else None,
                evidence={
                    "method": "github-releases-api",
                    "url": item.get("html_url"),
                    "api_url": item.get("url"),
                    "name": item.get("name"),
                    "normalized_version": version,
                },
                changelog_url=str(item.get("html_url")) if item.get("html_url") else None,
            )
        )
    return records


def github_releases(
    owner_repo: str,
    component_id: str,
    *,
    transport: Transport = urllib_transport,
    offline: bool = False,
    sleep: Callable[[float], None] = time.sleep,
) -> list[dict[str, Any]]:
    repo = rec.normalize_source_id("github", owner_repo)
    owner, _, name = repo.partition("/")
    if not owner or not name:
        raise UnsupportedSourceError(f"GitHub source must be owner/repo: {owner_repo}")
    collected: list[Any] = []
    page = 1
    while True:
        query = urllib.parse.urlencode({"per_page": 100, "page": page})
        data = fetch_json(
            f"https://api.github.com/repos/{owner}/{name}/releases?{query}",
            transport=transport,
            offline=offline,
            sleep=sleep,
        )
        if not isinstance(data, list):
            raise ReleaseSourceError("GitHub releases response was not a list")
        collected.extend(data)
        if len(data) < 100:
            break
        page += 1
    records = _github_release_records(repo, collected, component_id)
    if records:
        return records
    tags: list[Any] = []
    page = 1
    while True:
        query = urllib.parse.urlencode({"per_page": 100, "page": page})
        data = fetch_json(
            f"https://api.github.com/repos/{owner}/{name}/tags?{query}",
            transport=transport,
            offline=offline,
            sleep=sleep,
        )
        if not isinstance(data, list):
            break
        tags.extend(data)
        if len(data) < 100:
            break
        page += 1
    tag_records: list[dict[str, Any]] = []
    for item in tags:
        if not isinstance(item, dict) or not item.get("name"):
            continue
        tag = str(item["name"])
        version = tag[1:] if tag[:1] in ("v", "V") and len(tag) > 1 and tag[1].isdigit() else tag
        tag_records.append(
            rec.make_release(
                component_id=component_id,
                source_kind="github-tag",
                source_id=repo,
                version_original=tag,
                channel=channel_of(version),
                is_prerelease=channel_of(version) == "prerelease",
                published_at=None,
                evidence={
                    "method": "github-tags-api",
                    "commit": (item.get("commit") or {}).get("sha"),
                    "normalized_version": version,
                },
            )
        )
    return tag_records


def npm_package(
    package: str,
    component_id: str,
    *,
    transport: Transport = urllib_transport,
    offline: bool = False,
    sleep: Callable[[float], None] = time.sleep,
) -> list[dict[str, Any]]:
    quoted = urllib.parse.quote(package, safe="@")
    data = fetch_json(f"https://registry.npmjs.org/{quoted}", transport=transport, offline=offline, sleep=sleep)
    if not isinstance(data, dict):
        raise ReleaseSourceError("npm registry response was not an object")
    versions = data.get("versions", {})
    times = data.get("time", {})
    dist_tags = data.get("dist-tags", {}) if isinstance(data.get("dist-tags"), dict) else {}
    records: list[dict[str, Any]] = []
    if isinstance(versions, dict):
        for version, meta in versions.items():
            deprecated = bool(meta.get("deprecated")) if isinstance(meta, dict) else False
            channel = channel_of(str(version))
            tags_for_version = [tag for tag, tagged in dist_tags.items() if tagged == version]
            records.append(
                rec.make_release(
                    component_id=component_id,
                    source_kind="npm-registry",
                    source_id=package,
                    version_original=str(version),
                    channel="prerelease"
                    if channel == "prerelease"
                    or ("next" in tags_for_version or "beta" in tags_for_version or "alpha" in tags_for_version)
                    else "stable",
                    is_prerelease=channel == "prerelease",
                    yanked=False,
                    published_at=str(times.get(version)) if isinstance(times, dict) and times.get(version) else None,
                    evidence={"method": "npm-registry", "dist_tags": tags_for_version, "deprecated": deprecated},
                )
            )
    return records


def pypi_package(
    package: str,
    component_id: str,
    *,
    transport: Transport = urllib_transport,
    offline: bool = False,
    sleep: Callable[[float], None] = time.sleep,
) -> list[dict[str, Any]]:
    quoted = urllib.parse.quote(rec.normalize_package_name("pypi", package), safe="")
    data = fetch_json(f"https://pypi.org/pypi/{quoted}/json", transport=transport, offline=offline, sleep=sleep)
    if not isinstance(data, dict):
        raise ReleaseSourceError("PyPI response was not an object")
    releases = data.get("releases", {})
    records: list[dict[str, Any]] = []
    if isinstance(releases, dict):
        for version, files in releases.items():
            file_list = files if isinstance(files, list) else []
            yanked = any(isinstance(entry, dict) and entry.get("yanked") for entry in file_list)
            uploaded = [
                str(entry["upload_time"]) for entry in file_list if isinstance(entry, dict) and entry.get("upload_time")
            ]
            records.append(
                rec.make_release(
                    component_id=component_id,
                    source_kind="pypi-registry",
                    source_id=rec.normalize_package_name("pypi", package),
                    version_original=str(version),
                    channel=channel_of(str(version)),
                    is_prerelease=channel_of(str(version)) == "prerelease",
                    yanked=yanked,
                    published_at=min(uploaded) if uploaded else None,
                    evidence={"method": "pypi-json-api", "files": len(file_list)},
                )
            )
    return records


def crates_package(
    package: str,
    component_id: str,
    *,
    transport: Transport = urllib_transport,
    offline: bool = False,
    sleep: Callable[[float], None] = time.sleep,
) -> list[dict[str, Any]]:
    quoted = urllib.parse.quote(package, safe="")
    data = fetch_json(f"https://crates.io/api/v1/crates/{quoted}", transport=transport, offline=offline, sleep=sleep)
    if not isinstance(data, dict):
        raise ReleaseSourceError("crates.io response was not an object")
    versions = data.get("versions", [])
    records: list[dict[str, Any]] = []
    if isinstance(versions, list):
        for meta in versions:
            if not isinstance(meta, dict) or not meta.get("num"):
                continue
            version = str(meta["num"])
            records.append(
                rec.make_release(
                    component_id=component_id,
                    source_kind="crates-registry",
                    source_id=package,
                    version_original=version,
                    channel=channel_of(version),
                    is_prerelease=channel_of(version) == "prerelease",
                    yanked=bool(meta.get("yanked")),
                    published_at=str(meta.get("created_at")) if meta.get("created_at") else None,
                    evidence={"method": "crates-io-api", "crate": package},
                )
            )
    return records


def escape_go_module(module: str) -> str:
    escaped: list[str] = []
    for char in module:
        if char.isupper():
            escaped.append("!" + char.lower())
        else:
            escaped.append(char)
    return "".join(escaped)


def go_module(
    module: str, component_id: str, *, transport: Transport = urllib_transport, offline: bool = False
) -> list[dict[str, Any]]:
    escaped = escape_go_module(module)
    text = fetch_text(f"https://proxy.golang.org/{escaped}/@v/list", transport=transport, offline=offline)
    records: list[dict[str, Any]] = []
    for line in text.splitlines():
        version = line.strip()
        if not version:
            continue
        bare = version[1:] if version.startswith("v") else version
        records.append(
            rec.make_release(
                component_id=component_id,
                source_kind="go-proxy",
                source_id=module,
                version_original=version,
                channel=channel_of(bare),
                is_prerelease="-" in bare or channel_of(bare) == "prerelease",
                published_at=None,
                evidence={"method": "go-module-proxy-list", "normalized_version": bare},
            )
        )
    return records


def winget_package(
    package_id: str,
    component_id: str,
    *,
    transport: Transport = urllib_transport,
    offline: bool = False,
    sleep: Callable[[float], None] = time.sleep,
) -> list[dict[str, Any]]:
    segments = [part for part in str(package_id).split(".") if part]
    if len(segments) < 2:
        raise UnsupportedSourceError(f"WinGet package identifier must contain at least two segments: {package_id}")
    path = "/".join(urllib.parse.quote(part, safe="") for part in [segments[0][0].lower(), *segments])
    data = fetch_json(
        f"https://api.github.com/repos/microsoft/winget-pkgs/contents/manifests/{path}",
        transport=transport,
        offline=offline,
        sleep=sleep,
    )
    if not isinstance(data, list):
        raise ReleaseSourceError("winget-pkgs contents response was not a list")
    records: list[dict[str, Any]] = []
    for item in data:
        if not isinstance(item, dict) or item.get("type") != "dir":
            continue
        version = str(item.get("name") or "").strip()
        if not version or version.startswith("."):
            continue
        if not (version[0].isdigit() or (version[0] in ("v", "V") and len(version) > 1 and version[1].isdigit())):
            continue
        records.append(
            rec.make_release(
                component_id=component_id,
                source_kind="winget-pkgs",
                source_id=package_id,
                version_original=version,
                channel=channel_of(version),
                is_prerelease=channel_of(version) == "prerelease",
                published_at=None,
                evidence={"method": "winget-pkgs-contents", "manifest_path": f"manifests/{path}/{version}"},
            )
        )
    return records


def _scoop_github_owner_repo(source_id: str) -> tuple[str, str] | None:
    text = str(source_id).strip()
    if "://" in text:
        parts = urllib.parse.urlsplit(text)
        if (parts.hostname or "").lower() != "github.com":
            return None
        segments = [segment for segment in parts.path.split("/") if segment]
    else:
        segments = [segment for segment in text.split("/") if segment]
    if len(segments) != 2:
        return None
    owner, repo = segments
    return owner.lower(), repo.removesuffix(".git").lower()


def scoop_bucket_app(
    source_id: str,
    app_name: str,
    component_id: str,
    *,
    transport: Transport = urllib_transport,
    offline: bool = False,
    sleep: Callable[[float], None] = time.sleep,
) -> list[dict[str, Any]]:
    parsed = _scoop_github_owner_repo(source_id)
    if parsed is None:
        raise UnsupportedSourceError(f"Scoop bucket source is not a GitHub repository: {source_id}")
    owner, repo = parsed
    manifest_name = f"{app_name}.json"
    data = fetch_json(
        f"https://api.github.com/repos/{owner}/{repo}/contents/bucket/{urllib.parse.quote(manifest_name, safe='')}",
        transport=transport,
        offline=offline,
        sleep=sleep,
    )
    if not isinstance(data, dict) or data.get("encoding") != "base64" or not data.get("content"):
        raise ReleaseSourceError("Scoop bucket manifest response is missing base64 content")
    try:
        manifest = json.loads(base64.b64decode(str(data["content"]), validate=False).decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise ReleaseSourceError("Scoop bucket manifest is not valid JSON") from exc
    if not isinstance(manifest, dict) or not str(manifest.get("version") or "").strip():
        raise ReleaseSourceError("Scoop bucket manifest has no version")
    version = str(manifest["version"]).strip()
    return [
        rec.make_release(
            component_id=component_id,
            source_kind="scoop-bucket",
            source_id=f"{owner}/{repo}/bucket/{manifest_name}",
            version_original=version,
            channel=channel_of(version),
            is_prerelease=channel_of(version) == "prerelease",
            published_at=None,
            evidence={
                "method": "scoop-bucket-manifest",
                "bucket_repo": f"{owner}/{repo}",
                "manifest_path": f"bucket/{manifest_name}",
            },
        )
    ]


OSV_ECOSYSTEMS = {"npm": "npm", "pypi": "PyPI", "pip": "PyPI", "crates": "crates.io", "cargo": "crates.io", "go": "Go"}


def osv_advisories(
    ecosystem: str, package: str, version: str, *, transport: Transport = urllib_transport, offline: bool = False
) -> tuple[list[str], str | None]:
    osv_ecosystem = OSV_ECOSYSTEMS.get(ecosystem.lower())
    if not osv_ecosystem:
        return [], "no OSV ecosystem mapping"
    if offline:
        return [], "offline"
    payload = json.dumps({"package": {"name": package, "ecosystem": osv_ecosystem}, "version": version}).encode("utf-8")
    try:
        status, _headers, body = transport(
            "https://api.osv.dev/v1/query",
            {"User-Agent": USER_AGENT, "Content-Type": "application/json", "Accept": "application/json"},
            payload,
        )
    except Exception as exc:
        return [], str(exc)[:200]
    if status != 200:
        return [], f"OSV status {status}"
    try:
        data = json.loads(body.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return [], "invalid OSV response"
    vulns = data.get("vulns", []) if isinstance(data, dict) else []
    ids = [str(item["id"]) for item in vulns if isinstance(item, dict) and item.get("id")]
    return ids, None


def fetch_component_releases(
    component: dict[str, Any],
    *,
    transport: Transport = urllib_transport,
    offline: bool = False,
    sleep: Callable[[float], None] = time.sleep,
) -> list[dict[str, Any]]:
    component_id = str(component.get("id", ""))
    ecosystem = str(component.get("ecosystem", "")).lower()
    name = str(component.get("name", ""))
    source = component.get("source") if isinstance(component.get("source"), dict) else None
    if source and str(source.get("kind", "")).lower().startswith("github") and source.get("id"):
        return github_releases(str(source["id"]), component_id, transport=transport, offline=offline, sleep=sleep)
    if source and str(source.get("kind", "")).lower() in ("npm-registry", "npm") and source.get("id"):
        return npm_package(str(source["id"]), component_id, transport=transport, offline=offline, sleep=sleep)
    if source and str(source.get("kind", "")).lower() in ("pypi-registry", "pypi") and source.get("id"):
        return pypi_package(str(source["id"]), component_id, transport=transport, offline=offline, sleep=sleep)
    if source and str(source.get("kind", "")).lower() in ("crates-registry", "crates") and source.get("id"):
        return crates_package(str(source["id"]), component_id, transport=transport, offline=offline, sleep=sleep)
    if source and str(source.get("kind", "")).lower() in ("go-proxy", "go") and source.get("id"):
        return go_module(str(source["id"]), component_id, transport=transport, offline=offline)
    if source and str(source.get("kind", "")).lower() in ("winget-pkgs", "winget") and source.get("id"):
        return winget_package(str(source["id"]), component_id, transport=transport, offline=offline, sleep=sleep)
    if source and str(source.get("kind", "")).lower() in ("scoop-bucket", "scoop") and source.get("id"):
        return scoop_bucket_app(
            str(source["id"]), name, component_id, transport=transport, offline=offline, sleep=sleep
        )
    if ecosystem in ("npm", "node", "pnpm", "yarn"):
        return npm_package(name, component_id, transport=transport, offline=offline, sleep=sleep)
    if ecosystem in ("pypi", "python", "pip"):
        return pypi_package(name, component_id, transport=transport, offline=offline, sleep=sleep)
    if ecosystem in ("crates", "cargo", "rust"):
        return crates_package(name, component_id, transport=transport, offline=offline, sleep=sleep)
    if ecosystem == "go":
        return go_module(name, component_id, transport=transport, offline=offline)
    if ecosystem == "winget":
        evidence = component.get("evidence", {}) if isinstance(component.get("evidence"), dict) else {}
        winget_source = str(evidence.get("winget_source") or "")
        if winget_source and winget_source.lower() != "winget":
            raise UnsupportedSourceError(
                f"WinGet package {name} was discovered from source {winget_source!r}, not the winget source; "
                "it is discovery-only"
            )
        return winget_package(name, component_id, transport=transport, offline=offline, sleep=sleep)
    raise UnsupportedSourceError(
        f"no authoritative release source known for ecosystem={ecosystem} name={name}; register an explicit source"
    )
