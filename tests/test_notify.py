from datetime import timedelta
from dataclasses import replace

from rami_alerts.collect import collect
from rami_alerts.models import parse_date, Profile
from rami_alerts.notify import CARD_LIMIT, matches, new_marks, plan, view

from conftest import NOW


def deliver(db, outgoing):
    for message in outgoing:
        for tender_id, kind in message.marks:
            db.mark_sent(7, tender_id, kind)


def test_first_delivery_is_capped_and_not_repeated(client, db):
    collect(client, db)
    first = plan(db, 7, Profile(), 0, NOW)
    assert len(first) >= CARD_LIMIT + 1
    assert all(len(m.text) <= 4096 for m in first)
    deliver(db, first)
    again = plan(db, 7, Profile(), db.last_change_id(), NOW)
    deliver(db, again)
    assert plan(db, 7, Profile(), db.last_change_id(), NOW) == []


def test_changes_only_for_tenders_already_sent(client, db):
    collect(client, db)
    profile = Profile()
    deliver(db, plan(db, 7, profile, 0, NOW))
    deliver(db, plan(db, 7, profile, 0, NOW))
    target = matches(db, profile, NOW)[-1][0]
    db.save_tender(replace(target, closes="2027-12-01T12:00:00+02:00"), details_fetched=False)
    db.add_change(target.id, "closes", target.closes, "2027-12-01T12:00:00+02:00")
    db.add_change(999, "booklet", None, "x")
    (message,) = plan(db, 7, profile, 0, NOW)
    assert "01.12.2027" in message.text and message.text.count("•") == 1


def test_closing_soon_reminder_is_sent_once(client, db):
    collect(client, db)
    target = next(t for t, _ in matches(db, Profile(), NOW))
    db.save_tender(replace(target, closes="2026-12-28T12:00:00+02:00"), details_fetched=False)
    for tender, _ in matches(db, Profile(), NOW):
        db.mark_sent(7, tender.id, "new")
    reminder = plan(db, 7, Profile(), db.last_change_id(), NOW)
    assert "נסגרים" in reminder[0].text
    deliver(db, reminder)
    assert plan(db, 7, Profile(), db.last_change_id(), NOW) == []


def test_delete_user_removes_all_data(db):
    db.save_profile(7, Profile(reservist=True))
    db.mark_sent(7, 1, "new")
    db.delete_user(7)
    assert db.profile(7) is None and not db.was_sent(7, 1, "new")


def test_long_reminder_list_is_split_and_fully_marked(client, db):
    collect(client, db)
    found = matches(db, Profile(), NOW)[:23]
    for tender, _ in found:
        db.save_tender(replace(tender, closes="2026-12-28T12:00:00+02:00"), details_fetched=False)
    for tender, _ in matches(db, Profile(), NOW):
        db.mark_sent(7, tender.id, "new")
    messages = plan(db, 7, Profile(), db.last_change_id(), NOW)
    assert [len(m.marks) for m in messages] == [10, 10, 3]
    assert sum(m.text.count("•") for m in messages) == 23


def test_future_tender_is_announced_again_when_it_opens(client, db):
    collect(client, db)
    target = matches(db, Profile(), NOW)[-1][0]
    assert not target.is_open(NOW)
    for tender, _ in matches(db, Profile(), NOW):
        for tender_id, kind in new_marks(tender, NOW):
            db.mark_sent(7, tender_id, kind)
    db.save_tender(replace(target, opens="2026-12-20T00:00:00+02:00"), details_fetched=False)
    (message,) = [m for m in plan(db, 7, Profile(), db.last_change_id(), NOW)
                  if "נפתחה ההגשה" in m.text]
    assert "נפתחה ההגשה" in message.text and message.marks == [(target.id, "opened")]


def test_open_tenders_come_first(client, db):
    collect(client, db)
    states = [t.is_open(NOW) for t, _ in matches(db, Profile(), NOW)]
    assert states == sorted(states, reverse=True) and True in states and False in states


def test_saved_filter_applies_to_list_and_alerts(client, db):
    collect(client, db)
    profile = Profile(only_open=True, only_booklet=True)
    found = matches(db, profile, NOW)
    assert found and all(t.is_open(NOW) and t.has_booklet for t, _ in found)
    assert len(found) < len(matches(db, Profile(), NOW))


def test_ready_made_lists(client, db):
    collect(client, db)
    found = matches(db, Profile(), NOW)
    assert len(view(found, "booklet", NOW)) + len(view(found, "nobooklet", NOW)) == len(found)
    soon = [parse_date(t.closes) for t, _ in view(found, "soon", NOW)]
    assert soon == sorted(soon) and all((c - NOW).days < 14 for c in soon)
    recent = [parse_date(t.published) for t, _ in view(found, "recent", NOW)]
    assert recent == sorted(recent, reverse=True) and all((NOW - p).days < 30 for p in recent)
    assert all(t.is_open(NOW) for t, _ in view(found, "open", NOW))


def test_turned_off_events_are_not_sent_and_not_replayed(client, db):
    collect(client, db)
    quiet = Profile(events=[], reminders=[])
    assert plan(db, 7, quiet, db.last_change_id(), NOW) == []
    assert not [m for m in plan(db, 7, Profile(reminders=[]), db.last_change_id(), NOW)]


def test_each_chosen_reminder_distance_is_sent_once(client, db):
    collect(client, db)
    target = next(t for t, _ in matches(db, Profile(), NOW)
                  if 2 <= (parse_date(t.closes) - NOW).days < 7)
    profile = Profile(events=[], reminders=[14, 7, 1])

    def reminded(now):
        messages = plan(db, 7, profile, db.last_change_id(), now)
        for message in messages:
            for tender_id, kind in message.marks:
                db.mark_sent(7, tender_id, kind)
        return [kind for m in messages for i, kind in m.marks if i == target.id]

    assert reminded(NOW) == [f"closing:7:{target.closes}"]
    assert reminded(NOW) == []
    near = parse_date(target.closes) - timedelta(hours=5)
    assert reminded(near) == [f"closing:1:{target.closes}"]


def test_changing_reminder_distances_does_not_repeat_them(client, db):
    collect(client, db)
    for tender, _ in matches(db, Profile(), NOW):
        db.mark_sent(7, tender.id, "new")
    first = plan(db, 7, Profile(events=[], reminders=[3]), db.last_change_id(), NOW)
    deliver(db, first)
    assert first and plan(db, 7, Profile(events=[], reminders=[7]), db.last_change_id(), NOW) != first
    again = plan(db, 7, Profile(events=[], reminders=[7]), db.last_change_id(), NOW)
    done = {i for m in first for i, _ in m.marks}
    assert not done & {i for m in again for i, _ in m.marks}


def test_opening_is_announced_when_only_open_and_new_is_off(client, db):
    collect(client, db)
    profile = Profile(only_open=True, events=["opened"], reminders=[])
    target = next(t for t, _ in matches(db, Profile(), NOW) if not t.is_open(NOW))
    assert plan(db, 7, profile, db.last_change_id(), NOW) == []
    db.save_tender(replace(target, opens="2026-12-20T00:00:00+02:00"), details_fetched=False)
    messages = plan(db, 7, profile, db.last_change_id(), NOW)
    assert any((target.id, "opened") in m.marks for m in messages)
