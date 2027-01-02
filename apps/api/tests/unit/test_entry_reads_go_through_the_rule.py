"""Guard for "Just for us": code that reads entries must ask who may see them.

It lists every function in app/ that queries entries, their photos, comments or reactions.
Each must use the shared rule (app/services/entry_access.py, or a helper built on it), or be
named below with the reason it needn't. If this test names your function:

- it answers a person: use `can_see`, `seen_by`, `seen_by_member` or `finished_for`;
- it doesn't, or its caller has checked: add it under the reason that is true of it.

What an endpoint really gives away is tested in
tests/integration/test_just_us_leaves_no_trace.py.
"""

from __future__ import annotations

import ast
import pathlib

API = pathlib.Path(__file__).resolve().parents[2]
MODELS = {"Entry", "EntryPhoto", "EntryComment", "EntryReaction", "CommentReaction"}

THE_RULE = {
    "can_see",
    "seen_by",
    "seen_by_member",
    "finished_for",
    "tagged_in",
    # Built on it:
    "feed_conditions",
    "feed_places",
    "_tagged_outside",
    "_readable_entry",
    "_known_to",
    "_photo_links",
    "_new_entries",
    "_readable",
    "_comments",
    "_reactions",
    "_get_entry_or_404",
    "_finished_entry",
}

NO_NEED: dict[str, set[str]] = {
    "only the diary's owner gets here": {
        "routers/v1/entries.py list_deleted_entries",
        "routers/v1/calendar_events.py _without_twins",
        "routers/v1/calendar_events.py create_entry_from_event",
        "services/rule_suggestions.py _published",
        "services/rule_suggestions.py count_published",
        "services/rule_suggestions.py _sent",
        "services/who_can_see.py from_outside",
        "services/export/contents.py entries_in",
        "services/export/contents.py on_own_entry",
        "services/export/contents.py first_days",
        "services/export/contents.py entries_of",
        "services/export/files.py overview",
        "services/export/files.py _photos",
        "services/new_talk.py _reactions",
    },
    "its callers let in only the owner and acting editors": {
        "routers/v1/draft_review.py waiting_drafts",
        "services/ai_draft_jobs.py diary_ai_statuses",
        "services/guest_photos.py add_to_entry",
        "services/find_entries.py entries_near",
        "services/photo_limits.py attached_counts",
        "services/new_drafts.py _news_at",
        "services/new_drafts.py new_drafts",
        "services/new_drafts.py _kept_by_a_rule",
        "services/photo_shares.py add_received",
        "services/photo_shares.py check_photos_on_entry",
        "services/photo_shares.py ensure_photo_share_allowed",
        "services/self_share.py looks_due",  # the background job too
        "services/self_share.py running",
        "services/email/share_notice.py queue_notices",  # through running
        "services/special_days.py _covered",
        "services/special_days.py entry_for",
    },
    "its caller has already let the person in to this entry": {
        "routers/v1/entries.py lock_live_entry",
        "routers/v1/entries.py _after_cursor",
        "routers/v1/talk.py _comment_or",
        "services/mentions.py _can_open",
        "services/mentions.py mention",
        "routers/v1/talk.py put_reaction",
        "routers/v1/talk.py delete_reaction",
        "services/feed.py _newly_published",
        "services/feed.py last_news_at",
        "services/feed.py opened_at",
        "services/find_entries.py entries_in_month",
        "services/find_entries.py months_with_entries",
        "services/find_entries.py search_entries",
        "services/on_this_day.py _a_month_ago",
        "services/on_this_day.py _find",
        "services/on_this_day.py _has_photo",
        "services/on_this_day.py _on_or_across",
        "services/on_this_day.py for_diary",
        "services/photo_limits.py photo_room",
        "services/photo_limits.py _attached",
        "services/talk.py reactions_for",
        "services/talk.py comments_page",
        "services/talk.py _last_said",
        "services/talk.py cursor_at",
        "services/bell.py _to_a_comment_of",
    },
    "a sent-photo link: it stops working while the entry is just for us": {
        "services/photo_shares.py share_live",
        "services/photo_shares.py available_photo_ids",
    },
    "it takes tags off, or counts them, for those who made them or keep the diary": {
        "services/tags.py _from",
        "services/tags.py count_tags_from",
        "services/tags.py end_tags_in_diary",
    },
    "the person's own photo": {
        "services/photo_library.py delete_photos",
    },
    # Andrew, 2026-12-30: else tidying up would take it out of somebody else's diary.
    "it gives away only that their own photo is on some entry, never which": {
        "services/photo_library.py on_any_entry",
    },
    "the admin panel and command line, for the person who runs Perfect Day": {
        "admin/action_routes.py _get_entry",
        "admin/action_routes.py entries_list",
        "admin/sender.py sender_accounts",
        "services/admin_ops.py find_entry",
        "services/admin_ops.py user_summary",
        "services/admin_ops.py diary_summary",
        "services/admin_ops.py soft_delete_user",
        "services/admin_ops.py soft_delete_diary",
        "services/admin_ops.py mark_diary_for_hard_delete",
        "services/llm_compare.py _entries",
    },
    "a background job: it changes or tidies entries and tells nobody about them": {
        "services/ai_catch_up.py skipped_draft_entries",
        "services/ai_catch_up.py _caught_up",
        "services/deletion_replay.py _diaries_missing_photos",
        "services/deletion_replay.py _diaries_without_home",
        "services/deletion_replay.py _entries",
        "services/deletion_replay.py _entries_out_of_place",
        "services/deletion_replay.py _kept",
        "services/deletion_replay.py rehearse",
        "services/entry_location.py load_entry_for_location",
        "services/entry_notices.py _untold",
        "services/entry_notices.py claim",
        "services/entry_notices.py people_with_news",
        "services/self_share.py look_at",
        "services/self_share.py stop_all",
        "services/taken_back.py _hide_entries",
        "services/taken_back.py _open_entries",
        "services/taken_back.py _states_here",
        "services/erasing.py entry_may_go",
        "services/erasing.py give_trash_time",
        "workers/enrichments.py enrich_entry_weather",
        "workers/erase.py _erase_entry",
        "workers/erase.py _look",
        "workers/erase.py erase_deleted",
        "workers/event_changes.py entry_has_photos",
        "workers/event_changes.py release_event_from_entry",
        "workers/handover.py _earliest_target",
        "workers/handover.py _move_photo",
        "workers/hard_delete.py hard_delete_diary",
        "workers/llm.py _generate_draft",
        "workers/photo_imports.py _diary_owner",
        "workers/photo_imports.py _can_still_edit",
        "workers/photo_imports.py _on_entry",
        "workers/photo_imports.py _attach",
        "workers/place_list.py _name_waiting_photo_places",
        "workers/rules.py _entry_for_event",
        "workers/tasks.py _release_from_untouched_draft",
        "workers/tasks.py _edit_should_redraft",
        "workers/tasks.py _first_draft_waited",
        "workers/tasks.py _evaluate_events",
        "workers/tasks.py enqueue_entry_draft",
        "workers/tasks.py _refresh_diary_locations",
        "workers/twins.py twin_entry",
        "workers/twins.py merge_twin_drafts",
        "workers/twins.py _lock_and_recheck",
    },
}

Function = ast.FunctionDef | ast.AsyncFunctionDef


def _names(function: Function) -> set[str]:
    return {n.id for n in ast.walk(function) if isinstance(n, ast.Name)} | {
        n.attr for n in ast.walk(function) if isinstance(n, ast.Attribute)
    }


def _reads_entries(function: Function) -> bool:
    for node in ast.walk(function):
        # Entry.status, EntryPhoto.photo_id…
        if isinstance(node, ast.Attribute) and getattr(node.value, "id", None) in MODELS:
            return True
        # select(Entry), aliased(Entry), db.get(Entry, …)
        if isinstance(node, ast.Call) and any(getattr(a, "id", None) in MODELS for a in node.args):
            return True
    return False


def _functions(tree: ast.Module) -> list[Function]:
    found: list[Function] = []
    for node in tree.body:
        inside = node.body if isinstance(node, ast.ClassDef) else [node]
        found += [n for n in inside if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)]
    return found


def _readers(app: pathlib.Path) -> dict[str, bool]:
    """Every function that reads entries, and whether it uses the rule."""
    return {
        f"{path.relative_to(app).as_posix()} {function.name}": bool(_names(function) & THE_RULE)
        for path in sorted(app.rglob("*.py"))
        for function in _functions(ast.parse(path.read_text()))
        if path.name != "entry_access.py" and _reads_entries(function)
    }


def test_every_read_of_entries_asks_who_may_see_them():
    allowed = set().union(*NO_NEED.values())
    forgot = {name for name, asks in _readers(API / "app").items() if not asks} - allowed
    assert forgot == set(), (
        "These read entries without asking who may see them, and could show a private one. "
        "Read the top of this file for what to do."
    )


def test_the_list_of_exceptions_is_current():
    gone = set().union(*NO_NEED.values()) - set(_readers(API / "app"))
    assert gone == set(), "These no longer read entries (or were renamed): take them off the list."


def test_a_read_that_forgets_is_caught(tmp_path):
    (tmp_path / "new_page.py").write_text(
        "async def newest(db, diary_id):\n"
        "    return await db.scalar(select(Entry).where(Entry.diary_id == diary_id))\n"
        "async def newest_for(db, diary_id, role):\n"
        "    return await db.scalar(select(Entry).where(seen_by(role)))\n"
        "def unrelated(entry):\n"
        "    return entry.title\n"
    )
    assert _readers(tmp_path) == {"new_page.py newest": False, "new_page.py newest_for": True}
