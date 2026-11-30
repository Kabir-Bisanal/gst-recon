import json

from gstrecon import web


def test_run_demo_returns_results_and_evaluation():
    d = json.loads(web.run_demo(5, "normal", 30))
    assert "error" not in d
    assert d["counts"]["books"] > 0 and d["rows"] and d["suppliers"]
    assert d["evaluation"]["engine"]["auto_match"]["precision"] >= 0.99
    assert "itc_wrongly_flagged_missing_paise" in d["evaluation"]["baseline"]
    assert d["csv"]["reconciliation"].startswith("status,")
    assert set(d["ims"]) <= {"ACCEPT", "PENDING", "REJECT"}


def test_sample_files_round_trip_through_run_files():
    files = json.loads(web.sample_files(3))
    twob = [v for k, v in files.items() if k.endswith(".json")]
    d = json.loads(web.run_files(files["purchase_register.csv"], twob))
    assert "error" not in d
    assert d["evaluation"] is None
    assert d["counts"]["gstr2b"] > 0
    assert len(d["periods"]) == len(twob)


def test_errors_are_readable():
    files = json.loads(web.sample_files(3))
    reg = files["purchase_register.csv"]
    assert "purchase register" in json.loads(web.run_files("a,b\n1,2", ["{}"]))["error"]
    assert "bad.json doesn't look like a GSTR-2B" in json.loads(
        web.run_files(reg, ['{"data": {}}'], ["bad.json"]))["error"]
    assert "isn't valid JSON" in json.loads(web.run_files(reg, ["nope"], ["x.json"]))["error"]
    assert "at least one" in json.loads(web.run_files(reg, []))["error"]
