"""통합 바구니(#701) 시간 어림 합계: 판 하나는 150분 안이어도 두 판 합계·자료 읽기·무작위 맞수·고루 들기·한국 뺀 판을 더해 170분을 넘으면 실행 불가(정확히 170분은 통과). 합성 시계."""
from mixhelp import YEARS, make_bundle

from quant.lab.track import gates as G
from quant.lab.track import mixscore as MS
from quant.lab.track import tests_mix as TM

KNOBS = {"mom_m": 11, "trend_m": 10}
SEAM_OK = {"ok": True, "corr": 0.99, "months": 30, "min_corr": 0.95}


class Clock:
    def __init__(self, step):
        self.t, self.step = 0.0, step

    def __call__(self):
        self.t += self.step
        return self.t


def gate(read_sec, step=20.0):
    b = make_bundle(n_ke=2, n_ks=3, ke_from="2002-01-02", ks_from="2002-01-02")
    return G.mix_gate(b, TM.MIX["TK_RULE_6"], KNOBS, seam=SEAM_OK, years=YEARS, clock=Clock(step), read_sec=read_sec)


def test_total_over_170_min_is_not_runnable_even_when_each_plate_is_under_150(monkeypatch):
    """판마다 150분 안(M 1분·Q 140분)이라 옛 관문은 통과였지만 자료 읽기를 더한 합계가 190분이면 실행 불가 → 통과 아님(잠그기 전에 멈춤). 합계 136분이면 통과."""
    ok = gate(0.0)
    assert ok["time"]["cells"]["Q"] < G.LIMIT_MIN and ok["time"]["total"]["ok"] is True and ok["time"]["total"]["all_min"] < G.TOTAL_LIMIT_MIN and ok["pass"] is True
    over = gate(55 * 60.0)
    tot = over["time"]["total"]
    assert max(over["time"]["cells"].values()) < G.LIMIT_MIN and over["time"]["blocked"] == []
    assert 190.0 <= tot["all_min"] < 192.0 and tot["ok"] is False and tot["parts"]["read"] == 55.0
    assert {"main_M", "main_Q", "partner_Q", "random", "equal"} <= set(tot["parts"])
    assert over["pass"] is False and any("합계" in r and "실행 불가" in r for r in over["reasons"])
    assert gate(2040.2)["time"]["total"]["all_min"] == 170.0 and gate(2040.2)["pass"] is False          # 170분 0.2초: 반올림하면 170.00이지만 초과라 실행 불가
    assert gate(2040.0)["time"]["total"]["ok"] is True and gate(2040.0)["pass"] is True                 # 정확히 170분은 통과

    # 무작위 맞수 200개는 본판의 점수표를 공유한다: 점수표 만드는 3초는 한 번만 더하고 맞수 하나의 시간(준비 뒤)에 200을 곱한다
    clock = Clock(0.001)
    orig = MS.Scorer.__init__

    def slow(self, *a, **k):
        orig(self, *a, **k)
        clock.t += 3.0
    monkeypatch.setattr(MS.Scorer, "__init__", slow)
    b = make_bundle(n_ke=2, n_ks=3, ke_from="2002-01-02", ks_from="2002-01-02")
    tot = G.mix_time_total(b, TM.MIX["TK_RULE_6"], KNOBS, YEARS, clock)
    assert tot["parts"]["random_setup"] == 0.05 and tot["parts"]["random"] < 1.0          # 3초 ÷ 60 = 0.05분 한 번, 맞수 본 계산은 1분 안
