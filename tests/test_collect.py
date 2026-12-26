import pytest

from rami_alerts.collect import SuspiciousResult, collect


def test_first_run_stores_everything_without_changes(client, db):
    summary = collect(client, db)
    assert (summary.seen, summary.new, summary.changes) == (457, 457, 0)
    assert len(client.detail_calls) == 457
    assert db.tender(20220226).populations == (3, 4, 5, 6, 16)


def test_second_run_only_rotates(client, db):
    collect(client, db)
    client.detail_calls.clear()
    assert collect(client, db, rotation=5).changes == 0
    assert len(client.detail_calls) == 5


def test_postponement_and_price_change_are_recorded(client, db):
    client.lots[20260295] = [{"Shetach": 500, "MechirSaf": 100.0}]
    collect(client, db)
    row = next(r for r in client.rows if r["MichrazID"] == 20260295)
    row["SgiraDate"] = "2027-06-01T12:00:00+03:00"
    client.lots[20260295] = [{"Shetach": 500, "MechirSaf": 90.0}]
    assert collect(client, db, rotation=0).changes == 2
    assert [c["field"] for c in db.changes_after(0)] == ["closes", "price"]


def test_vanished_tender_is_closed(client, db):
    collect(client, db)
    gone = client.rows.pop()
    assert collect(client, db, rotation=0).closed == 1
    assert gone["MichrazID"] not in {t.id for t in db.active_tenders()}


def test_suspiciously_small_result_closes_nothing(client, db):
    collect(client, db)
    client.rows = client.rows[:10]
    with pytest.raises(SuspiciousResult):
        collect(client, db)
    assert len(db.active_tenders()) == 457


def test_one_broken_record_does_not_stop_the_run(client, db):
    client.lots[20260295] = [None, {"Shetach": "?"}]
    original = client.details

    def details(tender_id):
        if tender_id == 20260321:
            raise KeyError("broken")
        return original(tender_id)

    client.details = details
    client.rows[0]["SgiraDate"] = "not a date"
    summary = collect(client, db)
    assert summary.errors == 1 and len(db.active_tenders()) == 456
    assert db.tender(client.rows[0]["MichrazID"]).closes is None


def test_lost_population_tags_abort_the_run(client, db):
    collect(client, db)
    client.tags = {}
    with pytest.raises(SuspiciousResult):
        collect(client, db)
    assert db.tender(20220226).populations


def test_failed_detail_fetch_is_retried_next_run(client, db):
    collect(client, db)
    original = client.details

    def details(tender_id):
        raise ValueError("bad")

    client.details = details
    collect(client, db, rotation=1)
    client.details = original
    client.detail_calls.clear()
    collect(client, db, rotation=0)
    assert len(client.detail_calls) == 1


def test_new_booklet_is_recorded_as_published(client, db):
    row = next(r for r in client.rows if not r["PublishedChoveret"])
    collect(client, db)
    row["PublishedChoveret"] = True
    collect(client, db, rotation=0)
    assert [c["field"] for c in db.changes_after(0)] == ["booklet_published"]
