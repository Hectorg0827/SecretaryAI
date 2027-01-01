from datetime import date, timedelta

import pytest

from scripts.prepare_nj_abc_snapshot import generate


@pytest.mark.parametrize("code,category", [("32", "On-premise"), ("33", "On-premise"),
                                          ("43", "Grocery retail"), ("44", "Package retail")])
def test_municipal_type_matches_permit(tmp_path, capsys, code, category):
    csv = tmp_path / "sample.csv"
    today = date.today()
    csv.write_text("permit,name,street,city,zip,license_type,expiry,lat,lon,status\n"
                   f"0001-{code}-001-001,Test,1 Main,Newark,07102,{code},{today+timedelta(days=7)},40.73,-74.17,active\n")
    generate(csv, today)
    assert f"'{category}','{code}'" in capsys.readouterr().out
    csv.write_text(csv.read_text().replace(f"-{code}-", "-99-"))
    with pytest.raises(ValueError, match="type must agree"):
        generate(csv, today)
    assert capsys.readouterr().out == ""
