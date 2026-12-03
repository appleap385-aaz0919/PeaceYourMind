"""Deterministic topic history and the carried-over candidate pool.

The research session used to rebuild topic history by opening dozens of files on every
call. It spent minutes doing so, still re-proposed published topics, and treated
automatic drafts that never reached the user as history, which burned good topics.
The runner now builds the authoritative index itself and passes it in the prompt.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from reliability import atomic_json

POOL_NAME = "candidate-pool.json"
POOL_MAX_AGE_DAYS = 21
POOL_OFFER_LIMIT = 6
# A pool entry offered to three different releases without being drafted is retired,
# so an entry the model keeps ignoring is not re-offered for the whole 21 days.
POOL_MAX_OFFERS = 3
QUALITY_AXES = ("problem_relevance", "practical_payoff", "surprise", "watch_worthiness")
# reuse: a new job for an existing or discarded item; technique includes food preparation;
# decision: a verified fact that changes a choice.
FORMATS = ("reuse", "repair", "technique", "digital", "decision")


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _summary(content: dict) -> tuple[str, str]:
    title = str(content.get("title") or content.get("topic") or "").replace("#Shorts", "").strip()
    value = content.get("viewer_value") if isinstance(content.get("viewer_value"), dict) else {}
    insight = str(value.get("new_insight") or value.get("better_decision") or content.get("topic") or "").strip()
    return title, insight


def user_rejections(root: Path) -> list[str]:
    """Bolded subjects under the brief's rejection heading, in the user's own wording."""
    try:
        text = (root / "EDITORIAL_BRIEF.md").read_text(encoding="utf-8")
    except OSError:
        return []
    match = re.search(r"^## 사용자가 반려한 소재\s*$(.*?)(?=^## )", text, flags=re.M | re.S)
    if not match:
        return []
    return [item.strip(" :") for item in re.findall(r"^- \*\*(.+?)\*\*", match.group(1), flags=re.M)]


SCRIPT_FILES = ("narration.txt", "continuous-draft.txt", "source-draft.txt")


def _script_summary(folder: Path) -> tuple[str, str] | None:
    """Title and insight from a seen script that has no title field.

    The 2026-11-10 Remotion drawer sample kept only spokenScript in metadata.json and a
    narration.txt, so it never entered the index; on 12-02 a scheduled release reused its
    topic, which the user had already moved away from.
    """
    metadata = _read_json(folder / "metadata.json")
    texts = [str(metadata.get(key) or "") for key in ("spokenScript", "spoken_script")] if isinstance(metadata, dict) else []
    for name in SCRIPT_FILES:
        try:
            texts.append((folder / name).read_text(encoding="utf-8"))
        except OSError:
            continue
    for text in texts:
        sentences = [part.strip() for part in re.split(r"(?<=[.?!])\s+", " ".join(text.split())) if part.strip()]
        if sentences:
            return sentences[0], " ".join(sentences[1:3])
    return None


def _excluded(exclude: Path | tuple[Path | None, ...] | None) -> set[Path]:
    """Folders of the work being produced: its output and, for a manual run, the script it came from."""
    items = exclude if isinstance(exclude, tuple) else (exclude,)
    return {item.resolve() for item in items if item}


def _attempt_of_excluded_script(folder: Path, excluded: set[Path]) -> bool:
    """An earlier manual attempt rendered from the same shown script as the work being produced.

    Each manual retry needs a new sample folder (70-minute deadline, plan hash), so without this
    a retry after one failed attempt was reviewed as a duplicate of itself (2026-12-02 hem-tape-4).
    """
    marker = _read_json(folder / "production" / "manual-input.json")
    source = marker.get("source") if isinstance(marker, dict) else None
    return isinstance(source, str) and Path(source).resolve().parent in excluded


def build_history_index(root: Path, exclude_dir: Path | tuple[Path | None, ...] | None = None) -> list[dict[str, str]]:
    """Published releases plus samples and previews the user has actually seen."""
    work = root / "work"
    entries: list[dict[str, str]] = []
    excluded = _excluded(exclude_dir)
    for receipt in sorted(work.glob("daily/*/upload.json")):
        folder = receipt.parent
        # A remake of a manual script the user hid after upload met its own earlier upload as a duplicate
        # (12-03 hem-tape-16). The manual upload folder keeps the script's manual-input.json for this check.
        if folder.resolve() in excluded or _attempt_of_excluded_script(folder, excluded):
            continue
        content = _read_json(folder / "content.json")
        if isinstance(content, dict):
            title, insight = _summary(content)
            entries.append({"release": folder.name, "status": "published", "title": title, "insight": insight})
    seen_by_user = [("sample", path) for path in sorted(work.glob("samples/*"))]
    seen_by_user += [("preview", path) for path in sorted(work.glob("previews/*"))]
    for status, folder in seen_by_user:
        if not folder.is_dir() or folder.resolve() in excluded or _attempt_of_excluded_script(folder, excluded):
            continue
        for name in ("content.json", "plan.json", "production/approved.json", "metadata.json"):
            content = _read_json(folder / name)
            if isinstance(content, dict) and (content.get("title") or content.get("topic")):
                title, insight = _summary(content)
                entries.append({"release": folder.name, "status": status, "title": title, "insight": insight})
                break
        else:
            script = _script_summary(folder)
            if script:
                entries.append({"release": folder.name, "status": status, "title": script[0], "insight": script[1]})
    original = _read_json(work / "sample" / "metadata.json")
    if isinstance(original, dict) and (original.get("title") or original.get("topic")):
        title, insight = _summary(original)
        entries.append({"release": "sample", "status": "sample", "title": title, "insight": insight})
    unique: dict[str, dict[str, str]] = {}
    for entry in entries:
        unique.setdefault(_key(entry["title"] + entry["insight"]), entry)
    return list(unique.values())


def format_history_index(root: Path, exclude_dir: Path | tuple[Path | None, ...] | None = None) -> str:
    entries = build_history_index(root, exclude_dir)
    lines = [f"- {item['release']} [{item['status']}] {item['title'][:70]} — {item['insight'][:90]}"
             for item in entries]
    rejected = [f"- [user-rejected] {item[:110]}" for item in user_rejections(root)]
    return (
        "\nHISTORY INDEX (built by the runner; authoritative for content-level repetition). "
        "Compare a candidate's practical action, result and hook only against these entries and the user rejections. "
        "Open a listed release's content.json only when you need details of a close match; do not re-scan every past file. "
        "Automatic research drafts, rejected candidates and work/research first plans that never reached the user "
        "are NOT history: a strong topic from them may be used if it passes every check.\n"
        + "\n".join(lines + rejected) + "\n"
    )


def recent_uploads(root: Path, exclude_dir: Path | None = None, limit: int = 5) -> list[dict[str, Any]]:
    """Uploaded releases, newest first by their publish time, with the recorded format if any."""
    excluded = exclude_dir.resolve() if exclude_dir else None
    rows = []
    for receipt_path in (root / "work").glob("daily/*/upload.json"):
        folder = receipt_path.parent
        if excluded and folder.resolve() == excluded:
            continue
        receipt = _read_json(receipt_path)
        content = _read_json(folder / "content.json")
        if not isinstance(receipt, dict) or not isinstance(content, dict):
            continue
        title, _ = _summary(content)
        rows.append({"release": folder.name, "title": title,
                     "when": str(receipt.get("published_at_kst") or receipt.get("scheduled_publish_at_kst") or folder.name),
                     "format": content.get("format") if content.get("format") in FORMATS else None})
    rows.sort(key=lambda row: row["when"], reverse=True)
    return rows[:limit]


def format_balance(root: Path, exclude_dir: Path | None = None) -> str:
    """Make a run of same-format uploads visible so discovery does not keep picking close variants."""
    rows = recent_uploads(root, exclude_dir)
    if not rows:
        return ""
    lines = [f"- {row['release']} | {row['format'] or 'unrecorded'} | {row['title'][:70]}" for row in rows]
    known = [row["format"] for row in rows[:3] if row["format"]]
    streak = ""
    if known:
        common = max(set(known), key=known.count)
        if known.count(common) >= 2:
            streak = (f" Recorded formats already show a streak: {known.count(common)} of the three newest uploads are "
                      f"'{common}'. Prefer an equally strong candidate of another format.")
    return (
        "\nFORMAT BALANCE (soft preference within the slot field). Recent uploads, newest first, "
        "with their recorded format (reuse, repair, technique, digital, decision):\n" + "\n".join(lines) +
        "\nClassify any 'unrecorded' entry from its title. If two of the three newest uploads share a format, prefer an "
        "equally strong candidate of a different format; never choose weaker advice only to satisfy this." + streak + "\n"
    )


def _key(text: str) -> str:
    return re.sub(r"[\W_]+", "", str(text)).lower()[:80]


def pool_path(root: Path) -> Path:
    return root / "work" / "research" / POOL_NAME


def load_pool(root: Path) -> dict[str, dict[str, Any]]:
    value = _read_json(pool_path(root))
    return value if isinstance(value, dict) else {}


def _save_pool(root: Path, pool: dict[str, dict[str, Any]]) -> None:
    path = pool_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_json(path, pool)


def _scores(item: dict) -> dict[str, int] | None:
    scores = item.get("scores")
    if not isinstance(scores, dict):
        return None
    values = {axis: scores.get(axis) for axis in QUALITY_AXES}
    return values if all(type(value) is int for value in values.values()) else None


def merge_draft_candidates(root: Path, release: str, draft: dict, now: datetime) -> str | None:
    """Store compared candidates; return the pool key of the candidate this draft selected."""
    items = draft.get("candidate_pool")
    if not isinstance(items, list):
        return None
    pool = load_pool(root)
    selected = None
    for item in items:
        if not isinstance(item, dict) or not str(item.get("topic", "")).strip():
            continue
        key = _key(item["topic"])
        status = str(item.get("status", "")).strip()
        scores = _scores(item)
        entry = pool.get(key, {})
        if entry.get("status") in {"used", "rejected"}:
            continue
        if status == "selected":
            selected = key
            new_status = "selected"
        elif status == "eligible" and scores and min(scores.values()) >= 4:
            new_status = "eligible"
        else:
            new_status = "rejected"
        pool[key] = {
            "topic": str(item["topic"]).strip(), "field": str(item.get("field", "")),
            "format": item.get("format") if item.get("format") in FORMATS else None,
            "action": str(item.get("action", "")), "payoff": str(item.get("payoff", "")),
            "scores": scores, "evidence": [url for url in item.get("evidence", []) if isinstance(url, str)][:4],
            "status": new_status, "reason": str(item.get("reason", ""))[:400],
            "release": release, "updated_at_kst": now.isoformat(),
            "created_at_kst": entry.get("created_at_kst", now.isoformat()),
            # Re-listing an entry must not reset its retirement counters.
            "offered_to": entry.get("offered_to", []), "unfinished": entry.get("unfinished", 0),
        }
    _save_pool(root, pool)
    return selected


def mark_pool(root: Path, key: str | None, status: str, release: str, reason: str, now: datetime) -> None:
    if not key:
        return
    pool = load_pool(root)
    if key not in pool:
        return
    entry = pool[key]
    if status == "eligible":
        # An unfinished release (time, quota, image infrastructure) returns the topic to the pool,
        # but a topic that cannot be finished twice is retired instead of looping forever.
        entry["unfinished"] = int(entry.get("unfinished", 0)) + 1
        if entry["unfinished"] >= 2:
            status, reason = "rejected", f"unfinished twice; last: {reason}"
    entry.update(status=status, release=release, reason=reason[:400], updated_at_kst=now.isoformat())
    _save_pool(root, pool)


def offered_candidates(root: Path, now: datetime) -> list[dict[str, Any]]:
    cutoff = now - timedelta(days=POOL_MAX_AGE_DAYS)
    offered = []
    for entry in load_pool(root).values():
        if entry.get("status") != "eligible":
            continue
        try:
            created = datetime.fromisoformat(entry["created_at_kst"])
        except (KeyError, ValueError):
            continue
        if created >= cutoff and len(entry.get("offered_to", [])) < POOL_MAX_OFFERS:
            offered.append(entry)
    offered.sort(key=lambda entry: entry.get("updated_at_kst", ""), reverse=True)
    return offered[:POOL_OFFER_LIMIT]


# Search memory for discovery. Every discovery call used to read work/research/*.json raw: two stale
# rejection files (17 KB, last written 11-29 because the sandbox denies new writes there) and this pool
# itself (89 KB). The context was resent at every search step, and discovery took 65% of all input
# tokens from 11-17 to 12-03 (1.68M per call). The runner now passes one line per recent rejection.
REJECTION_SUMMARY_LIMIT = 25
REJECTION_REASON_CHARS = 110


def format_recent_rejections(root: Path, now: datetime, limit: int = REJECTION_SUMMARY_LIMIT) -> str:
    cutoff = now - timedelta(days=POOL_MAX_AGE_DAYS)
    rows = []
    for entry in load_pool(root).values():
        if entry.get("status") != "rejected":
            continue
        try:
            updated = datetime.fromisoformat(entry["updated_at_kst"])
        except (KeyError, ValueError):
            continue
        if updated >= cutoff:
            rows.append((updated, entry))
    rows.sort(key=lambda row: row[0], reverse=True)
    if not rows:
        return ""
    lines = [f"- {entry['topic']} | {' '.join(str(entry.get('reason', '')).split())[:REJECTION_REASON_CHARS]}"
             for _, entry in rows[:limit]]
    return (
        "\nRECENT DISCOVERY REJECTIONS (search memory, newest first; not content history). Do not propose these "
        "again unless new evidence answers the recorded reason.\n" + "\n".join(lines) + "\n"
    )


def format_pool(root: Path, now: datetime, release: str | None = None) -> str:
    offered = offered_candidates(root, now)
    if not offered:
        return ""
    if release:
        # Count distinct releases only, so retries of the same release do not use up an entry.
        pool = load_pool(root)
        for entry in offered:
            stored = pool.get(_key(entry["topic"]))
            if stored is not None and release not in stored.setdefault("offered_to", []):
                stored["offered_to"].append(release)
        _save_pool(root, pool)
    lines = [
        f"- {entry['topic']} | field: {entry.get('field', '')} | format: {entry.get('format') or 'unrecorded'} | "
        f"action: {entry.get('action', '')[:120]} | "
        f"payoff: {entry.get('payoff', '')[:100]} | evidence: {', '.join(entry.get('evidence', []))}"
        for entry in offered
    ]
    return (
        "\nCANDIDATE POOL (found eligible by an earlier session but not used yet). Before fresh discovery, re-check "
        "these against the HISTORY INDEX and EDITORIAL_BRIEF. If one still qualifies, verify its key claim from its "
        "evidence and draft it; that counts as discovery. Otherwise continue fresh discovery.\n"
        + "\n".join(lines) + "\n"
    )
