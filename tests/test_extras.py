from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx

from rami_alerts import bot, texts
from rami_alerts.extras import collect_extras, parse_feed, parse_offer, town_key, town_stats
from rami_alerts.models import Profile
from rami_alerts.notify import plan

from conftest import NOW

FEED = """<rss><channel>
<item><title>הגרלת דירה בהנחה נפתחת</title><link>https://example.com/a</link></item>
<item><title>מחירי השכירות עולים</title><link>https://example.com/b</link></item>
<item><title>מחיר מטרה</title><link>javascript:alert(1)</link></item>
</channel></rss>""".encode()

OFFER = {"YESHUV": "באר שבע", "MISPAR_MITHAM": 1, "MISPAR_HAGRALA": 2, "MISPAR_DIROT": "12",
         "MECHIR_LEMETER": "9,500", "SHEM_KABLAM": "<קבלן>", "LINKTOPROJECTDETAILS": "x"}


def serve(offers, fail=()):
    def handler(request):
        url = str(request.url)
        if any(part in url for part in fail):
            return httpx.Response(500)
        if "data.gov.il" in url:
            records = offers if "ea93b3c9" in url else [
                {"LamasName": "תל אביב -יפו", "LotteryEndSignupDate": "21/01/2025",
                 "LotteryHousingUnits": 10, "Subscribers": 500},
                {"LamasName": "תל אביב -יפו", "LotteryEndSignupDate": "21/01/2019",
                 "LotteryHousingUnits": 10, "Subscribers": 500}]
            return httpx.Response(200, json={"result": {"records": records}})
        return httpx.Response(200, content=FEED)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_feed_keeps_only_relevant_headlines_with_web_links():
    assert [i["link"] for i in parse_feed("x", FEED)] == ["https://example.com/a"]


def test_offer_parsing():
    offer = parse_offer(OFFER)
    assert (offer["units"], offer["price_per_meter"], offer["link"]) == (12, 9500, "")
    assert parse_offer({}) is None


def test_history_counts_only_recent_lotteries(db):
    collect_extras(db, serve([]))
    stats = db.get_meta("town_stats")[town_key("תל אביב-יפו")]
    assert (stats["lotteries"], stats["units"], stats["subscribers"]) == (1, 10, 500)
    assert town_stats([]) == {}


def test_failed_source_keeps_previous_data(db):
    collect_extras(db, serve([OFFER]))
    collect_extras(db, serve([], fail=("data.gov.il", "globes")))
    assert len(db.items("offer")) == 1 and len(db.items("news")) == 1


def test_apartment_updates_are_opt_in_escaped_and_sent_once(db):
    collect_extras(db, serve([OFFER]))
    assert plan(db, 7, Profile(), 0, NOW) == []
    profile = Profile(apartments=True)
    messages = plan(db, 7, profile, 0, NOW)
    assert len(messages) == 2 and "&lt;קבלן&gt;" in messages[0].text
    for message in messages:
        for item_id in message.items:
            db.mark_item_sent(7, item_id)
    assert plan(db, 7, profile, 0, NOW) == []


async def test_odds_and_news_commands(db):
    collect_extras(db, serve([OFFER]))
    chat = SimpleNamespace(id=7, send_message=AsyncMock())
    update = SimpleNamespace(effective_chat=chat)
    application = SimpleNamespace(bot_data={"db": db})
    for args, expected in (([], texts.ODDS_USAGE), (["אילת"], texts.ODDS_NONE)):
        await bot.odds(update, SimpleNamespace(application=application, args=args))
        assert chat.send_message.call_args.args[0] == expected
    await bot.odds(update, SimpleNamespace(application=application, args=["תל", "אביב"]))
    assert "50 נרשמים" in chat.send_message.call_args.args[0]
    await bot.news(update, SimpleNamespace(application=application))
    text = chat.send_message.call_args.args[0]
    assert "#/ProjectsList" in text and "example.com" not in text
