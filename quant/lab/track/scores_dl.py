"""새 기준 트랙 1차(Fable 설계 #626) 딥러닝 테스트 5개의 fit·score(TK_DL_1~5). 시도 0, 주문 없음. torch CPU, 스레드 수 고정.

fit(train_data, knobs, ctx) → model|None (train_data는 학습 끝 날에서 이미 잘린 사전). 표준화·위아래 1% 자르기는 학습 창 값만(feats.Scaler).
DL 고정: 입력 = 특성 5 + 52주 × 2줄, 시드 3개(20261222·20261223·20261224) 평균, AdamW 학습률 0.001·가중치 감쇠 0.001(DL_1은 조절값)·
드롭아웃 0.2·20바퀴·묶음 256·Huber 손실·미리 멈춤 없음. 점수 = 예측 초과수익(SPX 0). DL_4·DL_5는 B6 6개 토큰·매주 마지막 거래일 표본,
토큰 사이에 위치 정보를 넣지 않아 그릇 순서를 바꿔도 그릇별 점수가 같다.
"""
from __future__ import annotations

import numpy as np
import torch
from torch import nn

from quant.lab.track import feats as FE

SPX = FE.SPX
MIN_SAMPLES = 100
SEEDS = (20261222, 20261223, 20261224)
LR, WD, DROPOUT, EPOCHS, BATCH, THREADS = 0.001, 0.001, 0.2, 20, 256, 1
HUBER = 1.0
NF, NW = len(FE.FEATS), FE.WEEKS
SPX_FEATS = np.array([0.0, 0.0, 0.0, 1.0, 0.0])        # SPX의 v·m·r·vol·rev(feats.Panel과 같은 값)


def _int(knobs, name):
    v = knobs[name]
    if isinstance(v, bool) or not isinstance(v, (int, float)) or int(v) != v or v < 1:
        raise ValueError(f"조절값 {name}는 1 이상의 정수: {v!r}")
    return int(v)


def _float(knobs, name):
    v = knobs[name]
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not np.isfinite(v) or v < 0:
        raise ValueError(f"조절값 {name}는 0 이상의 수: {v!r}")
    return float(v)


# ---------------------------------------------------------------- 그물

class MLP(nn.Module):
    """숨은 층 hidden, hidden/2 → 1. 입력은 한 줄."""

    def __init__(self, n_in, hidden):
        super().__init__()
        h2 = max(1, hidden // 2)
        self.f = nn.Sequential(nn.Linear(n_in, hidden), nn.ReLU(), nn.Dropout(DROPOUT), nn.Linear(hidden, h2), nn.ReLU(), nn.Dropout(DROPOUT), nn.Linear(h2, 1))

    def forward(self, x, w):                                   # x [B,5], w [B,52,2]
        return self.f(torch.cat([x, w.flatten(1)], dim=1)).squeeze(-1)


class CNN(nn.Module):
    """합성곱 2층 + 평균 풀링, 특성 5는 마지막 층에 붙인다."""

    def __init__(self, channels, kernel):
        super().__init__()
        p = kernel // 2
        self.c = nn.Sequential(nn.Conv1d(2, channels, kernel, padding=p), nn.ReLU(), nn.Conv1d(channels, channels, kernel, padding=p), nn.ReLU())
        self.drop = nn.Dropout(DROPOUT)
        self.out = nn.Linear(channels + NF, 1)

    def forward(self, x, w):
        z = self.c(w.transpose(1, 2)).mean(dim=2)
        return self.out(torch.cat([self.drop(z), x], dim=1)).squeeze(-1)


class LSTMNet(nn.Module):
    """LSTM 1층 + 특성."""

    def __init__(self, hidden):
        super().__init__()
        self.l = nn.LSTM(2, hidden, num_layers=1, batch_first=True)
        self.drop = nn.Dropout(DROPOUT)
        self.out = nn.Linear(hidden + NF, 1)

    def forward(self, x, w):
        _, (h, _) = self.l(w)
        return self.out(torch.cat([self.drop(h[-1]), x], dim=1)).squeeze(-1)


class TokenTransformer(nn.Module):
    """트랜스포머 인코더 1층·머리 2개. 토큰 [B,T,F] → 토큰별 출력 [B,T]. 위치 정보가 없어 토큰 순서에 무관."""

    def __init__(self, d_model):
        super().__init__()
        if d_model % 2:
            raise ValueError("d_model은 머리 수(2)로 나누어떨어져야 한다")
        self.emb = nn.Linear(NF + NW, d_model)
        self.enc = nn.TransformerEncoderLayer(d_model, nhead=2, dim_feedforward=2 * d_model, dropout=DROPOUT, batch_first=True)
        self.out = nn.Linear(d_model, 1)

    def forward(self, tok):
        return self.out(self.enc(self.emb(tok))).squeeze(-1)


class SharedMLP(nn.Module):
    """그릇마다 같은 MLP → 토큰별 로짓 [B,T]."""

    def __init__(self, hidden):
        super().__init__()
        h2 = max(1, hidden // 2)
        self.f = nn.Sequential(nn.Linear(NF + NW, hidden), nn.ReLU(), nn.Dropout(DROPOUT), nn.Linear(hidden, h2), nn.ReLU(), nn.Dropout(DROPOUT), nn.Linear(h2, 1))

    def forward(self, tok):
        return self.f(tok).squeeze(-1)


# ---------------------------------------------------------------- 손실·학습

def dl5_loss(w: torch.Tensor, y: torch.Tensor) -> torch.Tensor:
    """−mean(비중·그릇 수익 합 − SPX 수익). w [B,T] 비중(합 1), y [B,T] 그릇 수익(마지막 열 = SPX)."""
    return -(((w * y).sum(dim=1)) - y[:, -1]).mean()


def _huber(a, b):
    return nn.functional.huber_loss(a, b, delta=HUBER)


def _train(make, tensors, loss_fn, seed, wd):
    torch.set_num_threads(THREADS)
    torch.manual_seed(seed)
    net = make()
    opt = torch.optim.AdamW(net.parameters(), lr=LR, weight_decay=wd)
    g = torch.Generator().manual_seed(seed)
    n = len(tensors[0])
    net.train()
    for _ in range(EPOCHS):
        perm = torch.randperm(n, generator=g)
        for i in range(0, n, BATCH):
            b = [t[perm[i:i + BATCH]] for t in tensors]
            opt.zero_grad()
            loss_fn(net, *b).backward()
            opt.step()
    return net.eval()


def _t(a):
    return torch.as_tensor(np.asarray(a, np.float32))


# ---------------------------------------------------------------- 학습 표본

def _flat_samples(train_data, ctx):
    S = FE.train_samples(train_data, ctx, cols=FE.BOWL13, seq=True)
    return S if len(S) >= MIN_SAMPLES else None


def _token_samples(train_data, ctx):
    """B6 6개 토큰·매주 마지막 거래일 표본 → (날짜별 토큰 [D,6,57], 정답 [D,6], 스케일러 둘, y 크기)."""
    S = FE.train_samples(train_data, ctx, cols=FE.B6_COLS, weekly_samples=True, seq=True)
    if len(S) < MIN_SAMPLES:
        return None
    by: dict = {}
    for i, (d, c) in enumerate(zip(S.dates, S.cols)):
        by.setdefault(d, {})[c] = i
    rows = [[m[c] for c in FE.B6_COLS] for m in by.values() if all(c in m for c in FE.B6_COLS)]
    if len(rows) < 20:
        return None
    idx = np.array(rows)
    sx, sw = FE.Scaler(S.X), FE.Scaler(S.W[:, :, :1])
    ysd = _ysd(S.y)
    X, W, y = S.X[idx], S.W[:, :, 0][idx], S.y[idx]                       # [D,5,5] [D,5,52] [D,5]
    tok = _tokens(sx, sw, X, W)
    return tok, np.concatenate([y, np.zeros((len(y), 1))], axis=1) / ysd, sx, sw, ysd


def _tokens(sx, sw, X, W):
    """X [D,k,5], W [D,k,52] → 토큰 [D,k+1,57]: 그릇 k개 + SPX(맨 끝)."""
    D, k = X.shape[0], X.shape[1]
    xs = sx.transform(X.reshape(-1, NF)).reshape(D, k, NF)
    ws = sw.transform(W.reshape(-1, NW, 1)).reshape(D, k, NW)
    spx = np.concatenate([sx.transform(SPX_FEATS[None, :])[0], sw.transform(np.zeros((NW, 1))).reshape(NW)])
    tok = np.concatenate([xs, ws], axis=2)
    return np.concatenate([tok, np.broadcast_to(spx, (D, 1, NF + NW))], axis=1)


def _ysd(y):
    lo, hi = np.quantile(y, [0.01, 0.99])
    sd = float(np.std(np.clip(y, lo, hi)))
    return sd if np.isfinite(sd) and sd > 0 else 1.0


# ---------------------------------------------------------------- fit

def _fit_flat(train_data, ctx, make, wd=WD, kind="flat"):
    S = _flat_samples(train_data, ctx)
    if S is None:
        return None
    sx, sw = FE.Scaler(S.X), FE.Scaler(S.W)
    ysd = _ysd(S.y)
    X, W, y = _t(sx.transform(S.X)), _t(sw.transform(S.W)), _t(S.y / ysd)
    nets = [_train(make, (X, W, y), lambda net, x, w, t: _huber(net(x, w), t), s, wd) for s in SEEDS]
    return {"kind": kind, "nets": nets, "sx": sx, "sw": sw, "ysd": ysd, "n": len(S)}


def fit_mlp(train_data, knobs, ctx):
    h, wd = _int(knobs, "hidden"), _float(knobs, "weight_decay")
    return _fit_flat(train_data, ctx, lambda: MLP(NF + 2 * NW, h), wd)


def fit_cnn(train_data, knobs, ctx):
    c, k = _int(knobs, "channels"), _int(knobs, "kernel")
    return _fit_flat(train_data, ctx, lambda: CNN(c, k))


def fit_lstm(train_data, knobs, ctx):
    h = _int(knobs, "hidden")
    return _fit_flat(train_data, ctx, lambda: LSTMNet(h))


def _fit_tok(train_data, ctx, make, loss_fn, kind):
    T = _token_samples(train_data, ctx)
    if T is None:
        return None
    tok, y, sx, sw, ysd = T
    nets = [_train(make, (_t(tok), _t(y)), loss_fn, s, WD) for s in SEEDS]
    return {"kind": kind, "nets": nets, "sx": sx, "sw": sw, "ysd": ysd, "n": len(y)}


def fit_transformer(train_data, knobs, ctx):
    d = _int(knobs, "d_model")
    return _fit_tok(train_data, ctx, lambda: TokenTransformer(d), lambda net, x, t: _huber(net(x), t), "dl4")


def fit_softmax(train_data, knobs, ctx):
    h = _int(knobs, "hidden")
    return _fit_tok(train_data, ctx, lambda: SharedMLP(h), lambda net, x, t: dl5_loss(torch.softmax(net(x), dim=1), t), "dl5")


# ---------------------------------------------------------------- 점수

def _nan_scores():
    out = {c: float("nan") for c in FE.B6_COLS}
    out[SPX] = 0.0
    return out


def predict_flat(model, data, d) -> dict:
    xs, ws = FE.score_inputs(data, d, FE.B6_COLS, seq=True)
    if not xs:
        return {}
    names = list(xs)
    X = _t(model["sx"].transform(np.array([xs[c] for c in names], float)))
    W = _t(model["sw"].transform(np.array([ws[c] for c in names], float)))
    with torch.no_grad():
        pred = np.mean([n(X, W).numpy() for n in model["nets"]], axis=0) * model["ysd"]
    return {c: float(v) for c, v in zip(names, pred)}


def predict_tokens(model, data, d, order=None) -> dict:
    """결정 날 d의 {그릇: 점수, SPX: 점수}. order = 토큰에 넣는 그릇 순서(기본 B6) — 순서를 바꿔도 그릇별 점수는 같다. 5개가 다 없으면 {}."""
    order = list(FE.B6_COLS if order is None else order)
    xs, ws = FE.score_inputs(data, d, FE.B6_COLS, seq=True)
    if not all(c in xs for c in order):
        return {}
    X = np.array([[xs[c] for c in order]], float)
    W = np.array([[ws[c][:, 0] for c in order]], float)
    tok = _t(_tokens(model["sx"], model["sw"], X, W))
    with torch.no_grad():
        out = np.mean([(n(tok) if model["kind"] == "dl4" else torch.softmax(n(tok), dim=1)).numpy() for n in model["nets"]], axis=0)[0]
    if model["kind"] == "dl4":
        return {**{c: float((out[i] - out[-1]) * model["ysd"]) for i, c in enumerate(order)}, SPX: 0.0}
    return {**{c: float(out[i]) for i, c in enumerate(order)}, SPX: float(out[-1])}


def _score(d, data, model, fn):
    out = _nan_scores()
    if model is None:
        return out
    out.update(fn(model, data, d))
    return out


def score_flat(d, data, knobs, model) -> dict:
    return _score(d, data, model, predict_flat)


def score_tokens(d, data, knobs, model) -> dict:
    return _score(d, data, model, predict_tokens)
