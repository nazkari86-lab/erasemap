"""Aggregate new read-only observations without returning keys, probes or raw values."""

from datetime import UTC, datetime

from erasemap.live_stores import StoreError, inspect, valid_subject
from erasemap.sqlite_copy_audit import compare_sqlite_copy


def overview(stores, panel, subject, revision, archive=None):
    """The caller holds both locks. Remote services are still observed sequentially."""
    valid_subject(subject)
    if revision != panel.revision:
        raise StoreError("Подключения изменились. Обновите страницу и повторите проверку.")
    start = datetime.now(UTC).isoformat()
    rows = []
    if archive and not any(s.kind == "sqlite" and s.name == archive[0] for s in stores):
        raise StoreError("Выберите подключённую таблицу SQLite.")
    for store in stores:
        count = inspect((store,), subject)["stores"][0]["count"]
        row = dict(
            kind=store.kind,
            name=store.name,
            live=count,
            copy=None,
            returned=None,
            complete=False,
            residual=bool(count),
        )
        if archive and archive[0] == store.name:
            observation = compare_sqlite_copy(store, subject, archive[1])
            fields = observation["field_comparison"] or {}
            row.update(
                copy=observation["copy_count"],
                returned=observation["returned_count"],
                complete=count is not None
                and count == observation["working_count"]
                and fields.get("status", "COMPARED") == "COMPARED",
                changed=fields.get("changed_count"),
                residual=bool(count or observation["working_count"]),
            )
        rows.append(row)
    for kind in ("qdrant", "model"):
        if not getattr(panel.audit, kind):
            continue
        row = dict(
            kind=kind,
            name="Qdrant" if kind == "qdrant" else "API",
            complete=False,
            residual=False,
            live=None,
            copy=None,
            returned=None,
        )
        if kind == "model":
            row["level"] = 1
        try:
            obs = panel.compare(subject, kind)
        except StoreError:
            rows.append(row)
            continue
        row["assessment"] = obs["assessment"]["status"]
        if reason := obs["assessment"].get("reason"):
            row["reason"] = reason
        if kind == "model" and "model_output_changes" in obs:
            row["changed"] = obs["model_output_changes"]["changed_count"]
        if kind == "qdrant" and "content_comparison" in obs:
            row["changed"] = obs["content_comparison"]["changed_count"]
        row["complete"] = row["assessment"] in (
            "RETURN_DETECTED",
            "RETURN_NOT_DETECTED",
            "CONTENT_CHANGED",
        )
        row["residual"] = obs["live"]["status"] == "PRESENT"
        for field, stage in (("live", "live"), ("copy", "restored")):
            row[field] = obs[stage].get("count") if kind == "qdrant" else obs[stage]["status"]
        row["returned"] = obs.get(
            "returned_count", True if obs["returned"] else False if row["complete"] else None
        )
        rows.append(row)
    if not rows:
        raise StoreError("Сначала подключите хотя бы один источник.")
    issues = []
    if any(r["residual"] for r in rows):
        issues.append("LIVE_SIGNAL")
    if any(r["returned"] for r in rows):
        issues.append("COPY_SIGNAL")
    if any(r.get("changed") or "CONTENT_CHANGED" in r.get("assessment", "") for r in rows):
        issues.append("CHANGED")
    if not all(r["complete"] for r in rows):
        issues.append("INCOMPLETE")
    return dict(
        started_utc=start,
        finished_utc=datetime.now(UTC).isoformat(),
        status=issues[0] if issues else "NO_SIGNAL_IN_SCOPE",
        issues=issues,
        observations=rows,
        scope="sequential_registered_sources_and_selected_probes_only",
    )
