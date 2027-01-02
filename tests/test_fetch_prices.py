"""Outages of the price sources must not fail the run while the website still has today's prices."""
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import fetch_prices as fp  # noqa: E402

D2, D3 = date(2027, 1, 2), date(2027, 1, 3)


def day(d, price=50.0):
    t0 = int(datetime.combine(d, datetime.min.time(), fp.BERLIN).timestamp())
    return {t0 + 900 * i: price for i in range(96)}


def at(d, h, m=0):
    return datetime(d.year, d.month, d.day, h, m, tzinfo=fp.BERLIN)


def down(*a, **k):
    raise requests.HTTPError("HTTP 504")


def smard_empty(*a):
    raise RuntimeError("SMARD returned no prices")


@pytest.fixture
def site(tmp_path, monkeypatch):
    for n, f in (("HISTORY_CSV", "p.csv"), ("LATEST_JSON", "latest.json"), ("EUROPE_JSON", "europe.json")):
        monkeypatch.setattr(fp, n, tmp_path / f)
    monkeypatch.setattr(fp, "api_down", False)
    monkeypatch.setattr(fp.time, "sleep", lambda s: None)

    def clock(now):
        class Fake(datetime):
            @classmethod
            def now(cls, tz=None):
                return now.astimezone(tz)
        monkeypatch.setattr(fp, "datetime", Fake)
    return clock


def test_both_sources_down_but_today_is_stored(site, monkeypatch, capsys):   # the three failed runs of 1-2 Jan 2027
    site(at(D2, 0, 5)); monkeypatch.setattr(fp, "get", down); monkeypatch.setattr(fp, "fetch_prices_smard", smard_empty)
    fp.save_history(day(D2))
    fp.update_germany()
    latest = json.loads(fp.LATEST_JSON.read_text())
    assert len(latest["slots"]) == 96 and not latest["tomorrow_available"]
    assert "stored prices are complete" in capsys.readouterr().out


def test_missing_tomorrow_warns_in_the_afternoon(site, monkeypatch, capsys):
    site(at(D2, 15)); monkeypatch.setattr(fp, "get", down); monkeypatch.setattr(fp, "fetch_prices_smard", smard_empty)
    fp.save_history(day(D2))
    fp.update_germany()
    assert "tomorrow's prices are not available" in capsys.readouterr().out


def test_no_prices_for_today_still_fails(site, monkeypatch):
    site(at(D3, 0, 5)); monkeypatch.setattr(fp, "get", down); monkeypatch.setattr(fp, "fetch_prices_smard", smard_empty)
    fp.save_history(day(D2))
    with pytest.raises(SystemExit) as e:
        fp.update_germany()
    assert "no prices for today" in str(e.value)


def test_smard_fills_a_gap_of_energy_charts(monkeypatch, site):
    d2 = day(D2, 10.0)
    monkeypatch.setattr(fp, "get", lambda *a, **k: {"unix_seconds": list(d2), "price": list(d2.values())})
    monkeypatch.setattr(fp, "fetch_prices_smard", lambda s, e: {**day(D2, 99.0), **day(D3, 20.0)})
    fresh, source = fp.fetch_prices(D2, D3 + timedelta(1), {}, at(D2, 14))
    assert len(fresh) == 192 and source == "energy-charts" and fresh[min(fresh)] == 10.0
    monkeypatch.setattr(fp, "fetch_prices_smard", down)      # before 13:30 nothing is missing, so SMARD is not asked
    assert len(fp.fetch_prices(D2, D3 + timedelta(1), {}, at(D2, 11))[0]) == 96


def test_europe_stops_asking_when_the_api_is_down(site, monkeypatch):
    calls = []
    site(at(D2, 15)); monkeypatch.setattr(fp, "get", lambda *a, **k: calls.append(k["bzn"]) or down())
    old = {"days": ["2027-01-02"], "zones": {"PT": {"countries": ["PRT"], "hourly": {"2027-01-02": [1.0] * 24, "2027-01-01": [2.0] * 24}}}}
    fp.EUROPE_JSON.write_text(json.dumps(old))
    fp.update_europe(D2)
    assert calls == ["DE-LU", "FR"]
    assert json.loads(fp.EUROPE_JSON.read_text())["zones"]["PT"]["hourly"] == {"2027-01-02": [1.0] * 24}


def test_days_when_the_clocks_change_are_complete(site):
    spring = date(2027, 3, 28)
    assert fp.missing_days(dict(list(day(spring).items())[:92]), at(spring, 10)) == []
