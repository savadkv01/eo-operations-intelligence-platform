"""Iowa Environmental Mesonet METAR present-weather connector."""

from __future__ import annotations

import csv
import io
from datetime import date
from typing import Any

from ingestion.api.base import ApiConnector
from ingestion.common.metar_weather import DUST_WEATHER_CODES as DUST_WEATHER_CODES
from ingestion.common.metar_weather import parse_present_weather as parse_present_weather


class IemMetarConnector(ApiConnector):
    source_code = "METAR"
    BASE_URL = "https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py"

    def __init__(self, http=None, **_: Any) -> None:
        super().__init__(http)

    def _event_ts(self, record: dict[str, Any]) -> str | None:
        valid = record.get("valid")
        return f"{valid.replace(' ', 'T')}:00Z" if valid else None

    def fetch_raw(
        self,
        *,
        stations: list[str],
        date_from: str,
        date_to: str,
        aoi_id: str | None = None,
        **_: Any,
    ) -> tuple[list[dict[str, Any]], str]:
        if not stations:
            raise ValueError("at least one METAR station is required")
        start, end = date.fromisoformat(date_from), date.fromisoformat(date_to)
        if start >= end:
            raise ValueError("date_to must be after date_from (exclusive)")
        params = {
            "station": stations,
            "data": "all",
            "year1": date_from[:4],
            "month1": date_from[5:7],
            "day1": date_from[8:10],
            "year2": date_to[:4],
            "month2": date_to[5:7],
            "day2": date_to[8:10],
            "tz": "Etc/UTC",
            "format": "onlycomma",
            "missing": "M",
            "trace": "T",
        }
        response = self.http.get(self.BASE_URL, params=params)
        response.raise_for_status()
        reader = csv.DictReader(io.StringIO(response.text))
        required = {"station", "valid", "wxcodes", "vsby", "metar"}
        if not reader.fieldnames or not required.issubset(reader.fieldnames):
            raise ValueError("IEM response is not a valid METAR CSV")
        records = []
        requested_stations = set(stations)
        for record in reader:
            if None in record or not record.get("station") or not record.get("valid"):
                raise ValueError("IEM response contains a malformed METAR row")
            if record["station"] not in requested_stations:
                raise ValueError(f"IEM returned an unrequested station: {record['station']}")
            try:
                report_day = date.fromisoformat(record["valid"][:10])
            except ValueError as exc:
                raise ValueError("IEM response contains an invalid report date") from exc
            if not start <= report_day < end:
                raise ValueError("IEM response contains a report outside the requested window")
            row = dict(record)
            if aoi_id is not None:
                row["aoi_id"] = aoi_id
            records.append(row)
        return records, "csv"
