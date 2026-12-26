from rami_alerts.match import match
from rami_alerts.models import Lot, Profile, Tender

from conftest import NOW


def tender(**kwargs):
    defaults = dict(id=1, name="1/2026", kind=2, region=2, purpose=2, town_code=100,
                    town="עפולה", closes="2027-02-01T12:00:00+02:00")
    return Tender(**{**defaults, **kwargs})


def run(profile=None, **kwargs):
    return match(profile or Profile(), tender(**kwargs), NOW)


def test_closed_tender_never_matches():
    assert not run(closes="2026-12-01T12:00:00+02:00").matched


def test_kind_and_purpose_preferences_filter():
    assert not run(kind=5).matched
    assert not run(Profile(purposes=[1])).matched


def test_region_or_town_is_enough():
    assert run(Profile(regions=[2])).matched
    assert run(Profile(regions=[6], towns=[100])).matched
    assert not run(Profile(regions=[6])).matched


def test_untagged_tender_is_unknown_not_open():
    result = run()
    assert result.matched and not result.priority
    assert any("חוברת" in w for w in result.warnings)


def test_reservist_gets_priority_reason():
    result = run(Profile(reservist=True), populations=(3, 6))
    assert result.priority
    assert any("מילואימניקים" in r for r in result.reasons)
    assert any("חסרי דיור" in w for w in result.warnings)


def test_tagged_for_other_groups_only_is_excluded():
    assert not run(populations=(3,)).matched
    assert run(Profile(homeless=True), populations=(3,)).priority


def test_general_public_tag_keeps_tender_open():
    result = run(populations=(3, 5))
    assert result.matched and not result.priority


def test_local_tags_need_the_same_town():
    assert run(Profile(home_town=100), populations=(16,)).priority
    assert not run(Profile(home_town=200), populations=(16,)).matched


def test_council_tag_cannot_be_ruled_out():
    result = run(Profile(home_town=200), populations=(15,))
    assert result.matched and result.warnings


def test_combat_local_allocation_requires_both():
    local = Profile(home_town=100, reservist=True, combat_reservist=True)
    assert any("בני מקום" in r for r in run(local, populations=(8,)).reasons)
    assert not run(Profile(home_town=100, reservist=True), populations=(8,)).matched


def test_budget():
    lots = (Lot(area=300, min_price=900_000, development_cost=200_000),)
    assert not run(Profile(budget=1_000_000), lots=lots).matched
    assert run(Profile(budget=1_200_000), lots=lots).matched
    assert run(Profile(budget=1_000_000)).warnings
    assert run(Profile(budget=1_000_000), lots=lots + (Lot(),)).matched


def test_min_area():
    lots = (Lot(area=300),)
    assert not run(Profile(min_area=500), lots=lots).matched
    assert run(Profile(min_area=250), lots=lots).matched
