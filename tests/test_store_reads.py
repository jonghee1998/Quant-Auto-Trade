"""R2 읽기: 진짜 '파일 없음'만 없음으로 치고 나머지는 드러낸다. krx_index.load·panel.load_prices의 strict 읽기."""
from __future__ import annotations

import io

import pandas as pd
import pytest

from quant.dl.store import R2
from quant.kr import krx_index as KI
from quant.kr import panel as P


class ClientErr(Exception):
    def __init__(self, response, msg="boom"):
        super().__init__(msg)
        self.response = response


def err(code, status=None):
    return ClientErr({"Error": {"Code": code, "Message": "m"}, "ResponseMetadata": {"HTTPStatusCode": status or 0}})


class Body:
    def __init__(self, data=b"", exc=None):
        self.data, self.exc = data, exc

    def read(self):
        if self.exc:
            raise self.exc
        return self.data


class FakeClient:
    def __init__(self, files=None, exc=None, body_exc=None):
        self.files, self.exc, self.body_exc, self.did = files or {}, exc, body_exc, []

    def get_object(self, Bucket, Key):  # noqa: N803
        self.did.append(("get", Bucket, Key))
        if self.exc:
            raise self.exc
        if self.body_exc:
            return {"Body": Body(exc=self.body_exc)}
        if Key not in self.files:
            raise err("NoSuchKey", 404)
        return {"Body": Body(self.files[Key])}

    def put_object(self, Bucket, Key, Body):  # noqa: N803
        self.files[Key] = Body

    def head_object(self, Bucket, Key):  # noqa: N803
        self.did.append(("head", Bucket, Key))
        self._look(Key, "404")

    def copy_object(self, Bucket, Key, CopySource):  # noqa: N803
        self.did.append(("copy", Bucket, Key, CopySource))
        self._look(CopySource["Key"], "NoSuchKey")
        self.files[Key] = self.files[CopySource["Key"]]

    def _look(self, key, code):
        if self.exc:
            raise self.exc
        if key not in self.files:
            raise err(code, 404)


def r2(**kw):
    return R2(client=FakeClient(**kw), bucket="b")


def frame_bytes(df):
    buf = io.BytesIO()
    df.to_parquet(buf, index=False)
    return buf.getvalue()


@pytest.mark.parametrize("code", ["NoSuchKey", "404"])
def test_get_missing_codes_return_none(code):
    assert r2(exc=err(code)).get("x") is None


def test_get_other_errors_raise():
    conn = Exception("Could not connect to https://x404y.example NoSuchKey")
    cases = [conn, err("NoSuchBucket", 404), err("AccessDenied", 403), err("InternalError", 500), err("SlowDown", 503),
             ClientErr("not a dict", "NoSuchKey 404"), ClientErr({"Other": 1}, "404"), ClientErr({"Error": {}}, "404"),
             ClientErr({"Error": "x"}, "404")]
    for e in cases:
        with pytest.raises(Exception) as ei:
            r2(exc=e).get("x")
        assert ei.value is e


def test_get_body_read_timeout_raises():
    with pytest.raises(TimeoutError):
        r2(body_exc=TimeoutError("t")).get("x")


def test_copy_is_server_side():
    """copy는 서버 쪽 복사 한 번만 부르고 내용을 내려받지 않는다. exists는 head만."""
    s = r2(files={"dl/a.json": b"1"})
    assert s.copy("a.json", "b.json") is True and s.c.files == {"dl/a.json": b"1", "dl/b.json": b"1"}
    assert s.c.did == [("copy", "b", "dl/b.json", {"Bucket": "b", "Key": "dl/a.json"})]
    s.c.did.clear()
    assert s.exists("b.json") is True and s.exists("c.json") is False and [x[0] for x in s.c.did] == ["head", "head"]


def test_copy_missing_is_false_and_other_errors_raise():
    s = r2()
    assert s.copy("a.json", "b.json") is False and s.c.files == {}
    for code in ("NoSuchKey", "404"):
        assert r2(exc=err(code)).copy("a", "b") is False and r2(exc=err(code)).exists("a") is False
    for e in (Exception("NoSuchKey 404"), err("NoSuchBucket", 404), err("AccessDenied", 403), err("403", 403), err("SlowDown", 503), ClientErr({"Error": {}}, "404"), TimeoutError("t")):
        for call in (lambda x: x.copy("a", "b"), lambda x: x.exists("a")):
            x = r2(files={"dl/a": b"1"}, exc=e)
            with pytest.raises(Exception) as ei:
                call(x)
            assert ei.value is e and not [d for d in x.c.did if d[0] == "get"]


def test_missing_file_defaults():
    s = r2()
    assert s.get_json("a.json", {"d": 1}) == {"d": 1}
    assert s.get_json("a.json") is None
    assert s.get_frame("a.parquet") is None


def test_zero_byte_json_raises():
    s = r2(files={"dl/a.json": b""})
    with pytest.raises(Exception):
        s.get_json("a.json", {})


def test_zero_byte_frame_raises():
    s = r2(files={"dl/a.parquet": b""})
    with pytest.raises(Exception):
        s.get_frame("a.parquet")


# ---- krx_index.load strict ----
class Mem:
    def __init__(self, j=None, f=None):
        self.j, self.f = j or {}, f or {}

    def get_json(self, name, default=None):
        return self.j.get(name, default)

    def get_frame(self, name):
        return self.f.get(name)


def yr(y, v=1.0):
    return pd.DataFrame({"date": [f"{y}-01-05"], "close": [v]})


MAN = "kr/idx/manifest.json"


def two_years(**drop):
    j = {MAN: {"2020-01-05": 1, "2021-01-05": 1}}
    f = {"kr/idx/2020.parquet": yr(2020), "kr/idx/2021.parquet": yr(2021, 2.0)}
    for k in drop:
        f.pop(k)
    return Mem(j, f)


def test_krx_strict_missing_manifest_raises():
    with pytest.raises(RuntimeError, match="kr/idx"):
        KI.load(Mem(), "idx", strict=True)
    assert KI.load(Mem(), "idx").empty


def test_krx_strict_manifest_not_dict_raises():
    with pytest.raises(RuntimeError):
        KI.load(Mem({MAN: [1, 2]}), "idx", strict=True)


@pytest.mark.parametrize("bad", [[1, 2], "x", 5, True])
def test_krx_default_non_dict_manifest_raises(bad):
    with pytest.raises(Exception):
        KI.load(Mem({MAN: bad}), "idx")


@pytest.mark.parametrize("empty", [None, {}, []])
def test_krx_default_empty_manifest_is_empty_frame(empty):
    assert KI.load(Mem({MAN: empty}), "idx").empty
    assert KI.load(Mem({MAN: {"2020-01-05": 0, "2021-01-05": None}}), "idx").empty


@pytest.mark.parametrize("bad", ["1", None, True])
def test_krx_strict_non_numeric_value_raises(bad):
    with pytest.raises(RuntimeError):
        KI.load(Mem({MAN: {"2020-01-05": bad}}, {"kr/idx/2020.parquet": yr(2020)}), "idx", strict=True)


def test_krx_strict_all_zero_manifest_raises():
    with pytest.raises(RuntimeError):
        KI.load(Mem({MAN: {"2020-01-05": 0}}), "idx", strict=True)
    with pytest.raises(RuntimeError):
        KI.load(Mem({MAN: {}}), "idx", strict=True)


def test_krx_strict_missing_year_raises():
    s = two_years(**{"kr/idx/2021.parquet": 1})
    with pytest.raises(RuntimeError, match="2021"):
        KI.load(s, "idx", strict=True)
    assert len(KI.load(s, "idx")) == 1


def test_krx_strict_empty_frame_raises():
    s = two_years()
    s.f["kr/idx/2021.parquet"] = yr(2021).iloc[0:0]
    with pytest.raises(RuntimeError, match="2021"):
        KI.load(s, "idx", strict=True)


def test_krx_strict_zero_year_missing_ok():
    s = Mem({MAN: {"2020-01-05": 1, "2021-01-05": 0}}, {"kr/idx/2020.parquet": yr(2020)})
    assert len(KI.load(s, "idx", strict=True)) == 1


def test_krx_strict_all_present_equals_nonstrict():
    s = two_years()
    pd.testing.assert_frame_equal(KI.load(s, "idx", strict=True), KI.load(s, "idx"))
    assert len(KI.load(s, "idx", strict=True)) == 2


# ---- panel.load_prices strict ----
def mo(m):
    return pd.DataFrame({"date": [f"{m}-03"], "code": ["TEST01"], "close": [1]})


def px(**kw):
    return Mem(f={f"kr/px/{m}.parquet": v for m, v in kw.items()})


def test_panel_strict_empty_months_raises():
    with pytest.raises(RuntimeError):
        P.load_prices(Mem(), [], strict=True)


def test_panel_strict_missing_month_raises():
    s = Mem(f={"kr/px/2020-01.parquet": mo("2020-01")})
    with pytest.raises(RuntimeError, match="2020-02"):
        P.load_prices(s, ["2020-01", "2020-02"], strict=True)


def test_panel_strict_empty_month_raises():
    s = Mem(f={"kr/px/2020-01.parquet": mo("2020-01"), "kr/px/2020-02.parquet": mo("2020-02").iloc[0:0]})
    with pytest.raises(RuntimeError, match="2020-02"):
        P.load_prices(s, ["2020-01", "2020-02"], strict=True)


def test_panel_nonstrict_skips_missing_month():
    s = Mem(f={"kr/px/2020-01.parquet": mo("2020-01")})
    assert len(P.load_prices(s, ["2020-01", "2020-02"])) == 1


def test_panel_strict_all_present_equals_nonstrict():
    s = Mem(f={"kr/px/2020-01.parquet": mo("2020-01"), "kr/px/2020-02.parquet": mo("2020-02")})
    ms = ["2020-01", "2020-02"]
    pd.testing.assert_frame_equal(P.load_prices(s, ms, strict=True), P.load_prices(s, ms))
