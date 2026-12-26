import httpx
import pytest

from rami_alerts.models import Tender
from rami_alerts.rami import RamiClient, parse_lots, parse_row, with_details

from conftest import load


def test_every_row_of_a_real_search_parses(rows, towns):
    tenders = [parse_row(row, towns) for row in rows]
    assert len(tenders) == 457
    assert all(t.url.endswith(str(t.id)) and t.place for t in tenders)


def test_multi_plot_details(rows, towns):
    row = next(r for r in rows if r["MichrazID"] == 20260295)
    tender = with_details(parse_row(row, towns), load("details/20260295.json"))
    assert len(tender.lots) == 13
    assert Tender.from_dict(tender.to_dict()) == tender


def test_zero_and_placeholder_values_mean_not_published():
    (lot,) = parse_lots({"Tik": [{"Shetach": 1, "MechirSaf": 0.0, "HotzaotPituach": 0}]})
    assert (lot.area, lot.min_price, lot.total_cost) == (None, None, None)


def test_total_cost_adds_development():
    (lot,) = parse_lots({"Tik": [{"Shetach": 500, "MechirSaf": 100.0, "HotzaotPituach": 50}]})
    assert lot.total_cost == 150


def test_client_sends_population_filter_and_rejects_bad_shape():
    bodies = []

    def handler(request):
        bodies.append(request.content)
        return httpx.Response(200, json={"error": "nope"} if len(bodies) > 1 else [])

    client = RamiClient(httpx.Client(transport=httpx.MockTransport(handler)), delay=0)
    assert client.search(population=6) == []
    assert b'"Uchlusiya":[6]' in bodies[0].replace(b" ", b"")
    with pytest.raises(ValueError):
        client.search()


def test_lottery_price_comes_from_the_fixed_sum():
    lot = {"Shetach": 500, "MechirSaf": None, "SchumZchiya": 200.0, "HotzaotPituach": 50}
    assert parse_lots({"KodSugMichraz": 2, "Tik": [lot]})[0].total_cost == 250
    assert parse_lots({"KodSugMichraz": 1, "Tik": [lot]})[0].total_cost is None
