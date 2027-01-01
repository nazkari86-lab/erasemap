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
        row["reason"] = (
            "working_unverified"
            if count is None
            else "copy_not_selected"
            if store.kind == "sqlite"
            else "live_only"
        )
        if archive and archive[0] == store.name:
            try:
                observation = compare_sqlite_copy(store, subject, archive[1])
            except StoreError:
                if count is not None:
                    row["reason"] = "sqlite_copy_unverified"
            else:
                fields = observation["field_comparison"]
                other = observation["working_count"]
                row.update(copy=observation["copy_count"], residual=bool(count or other))
                if count != other:
                    # The two observations disagree. Do not infer which keys came back.
                    if count is not None:
                        row["reason"] = "working_changed"
                    row["live"] = None
                else:
                    row["returned"] = observation["returned_count"]
                    row["comparison_scope"] = "selected_fields" if fields else "keys"
                    row["changed"] = fields["changed_count"] if fields else None
                    row["complete"] = not fields or fields["status"] == "COMPARED"
                    if row["complete"]:
                        row.pop("reason")
                    else:
                        row["reason"] = "sqlite_fields_partial"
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
            row["reason"] = "comparison_unavailable"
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
        # A truncated inventory can establish a lower bound, never absence.
        if row["complete"] or obs["returned"]:
            row["returned"] = obs.get("returned_count", bool(obs["returned"]))
            if not row["complete"] and kind == "qdrant" and obs.get("returned_count"):
                row["lower_bound"] = True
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
