"""IEM CSV contract tests; no network access."""

import pytest

from ingestion.api.iem_metar import IemMetarConnector, parse_present_weather


class Http:
    def __init__(self, text):
        self.text = text
        self.params = None

    def get(self, _url, *, params):
        self.params = params
        return type("Response", (), {"text": self.text, "raise_for_status": lambda _self: None})()


def test_iem_csv_preserves_raw_weather_and_uses_utc_exclusive_end():
    http = Http(
        "station,valid,wxcodes,vsby,metar,sknt,drct\n"
        "OMDB,2026-11-01 01:30,DU,2.50,OMDB RAW,6,50\n"
    )
    envelope = IemMetarConnector(http=http).ingest(
        stations=["OMDB", "OMDW"], date_from="2026-11-01", date_to="2026-11-02",
        aoi_id="AOI-DXB",
    )[0]
    assert http.params["station"] == ["OMDB", "OMDW"]
    assert (http.params["tz"], http.params["format"]) == ("Etc/UTC", "onlycomma")
    assert envelope._event_ts == "2026-11-01T01:30:00Z"
    assert envelope.payload["wxcodes"] == "DU"
    assert envelope.payload["vsby"] == "2.50"
    assert envelope.payload["metar"] == "OMDB RAW"
    assert envelope.payload["aoi_id"] == "AOI-DXB"


def test_iem_rejects_unrequested_station():
    conn = IemMetarConnector(http=Http(
        "station,valid,wxcodes,vsby,metar\n"
        "VIDP,2026-11-01 01:30,DU,2.50,VIDP RAW\n"
    ))
    with pytest.raises(ValueError, match="unrequested station"):
        conn.fetch_raw(stations=["OMDB"], date_from="2026-11-01", date_to="2026-11-02")


def test_iem_rejects_report_outside_exclusive_window():
    conn = IemMetarConnector(http=Http(
        "station,valid,wxcodes,vsby,metar\n"
        "OMDB,2026-11-02 00:00,DU,2.50,OMDB RAW\n"
    ))
    with pytest.raises(ValueError, match="outside the requested window"):
        conn.fetch_raw(stations=["OMDB"], date_from="2026-11-01", date_to="2026-11-02")


def test_iem_rejects_non_csv_and_invalid_ranges():
    conn = IemMetarConnector(http=Http("service unavailable"))
    with pytest.raises(ValueError, match="valid METAR CSV"):
        conn.fetch_raw(stations=["OMDB"], date_from="2026-11-01", date_to="2026-11-02")
    with pytest.raises(ValueError, match="exclusive"):
        conn.fetch_raw(stations=["OMDB"], date_from="2026-11-01", date_to="2026-11-01")
    with pytest.raises(ValueError, match="station"):
        conn.fetch_raw(stations=[], date_from="2026-11-01", date_to="2026-11-02")


def test_metar_weather_parser_excludes_haze():
    assert parse_present_weather("DU HZ BLSA") == ["DU", "BLSA"]


def test_metar_weather_parser_preserves_missing_and_intensity():
    assert parse_present_weather("M") is None
    assert parse_present_weather(None) is None
    assert parse_present_weather("HZ") == []
    assert parse_present_weather("-DU +DS VCDU") == ["DU", "DS"]


def test_manual_metar_dag_accepts_bounded_backfill_and_rejects_bad_windows(monkeypatch):
    from ingestion.batch.dags import metar_ingest_dag

    calls = []
    monkeypatch.setattr(
        metar_ingest_dag, "run_connector_to_bronze",
        lambda _connector, **kwargs: calls.append(kwargs) or {"records": 1},
    )
    run = type("Run", (), {"conf": {"date_from": "2025-01-01", "date_to": "2026-01-01"}})()
    metar_ingest_dag._ingest("AOI-DXB", dag_run=run)
    assert calls[0]["date_from"] == "2025-01-01"
    assert calls[0]["date_to"] == "2026-01-01"
    assert calls[0]["aoi_id"] == "AOI-DXB"
    for conf in (
        {"date_from": "2025-01-01"},
        {"date_from": "2025-01-01", "date_to": "2025-01-01"},
        {"date_from": "2024-01-01", "date_to": "2025-01-02"},
    ):
        with pytest.raises(ValueError):
            metar_ingest_dag._ingest("AOI-DXB", dag_run=type("Run", (), {"conf": conf})())
    assert len(calls) == 1


def test_manual_metar_dag_does_not_report_empty_as_success(monkeypatch):
    from ingestion.batch.dags import metar_ingest_dag

    monkeypatch.setattr(metar_ingest_dag, "run_connector_to_bronze",
                        lambda _connector, **_kwargs: {"records": 0})
    with pytest.raises(RuntimeError, match="empty or incomplete"):
        metar_ingest_dag._ingest("AOI-DXB")
