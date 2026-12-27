"""8차(계획 #109) 모델. 표 모델은 scikit-learn, 신경망은 torch(CPU). 표준화·결측 대체는 학습 표본으로만 맞춘다.

신경망 공통(계획 고정): Adam 1e-3, 배치 256, 최대 12에폭, 학습 창 맨 끝 15%(앞부분과 26거래일 띄움)로 조기 종료(참을성 3), 가중치 규제 1e-4.
"""
from __future__ import annotations

import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

LR, BATCH, EPOCHS, PATIENCE, WD, VAL_SHARE, VAL_GAP = 1e-3, 256, 12, 3, 1e-4, 0.15, 26
SEG = 52                       # 직접 포지션 손실을 재는 이어진 구간(주)
COST, TAX, LEV_FEE = 0.0016, 0.22, 0.0139
Z0 = 0.7                       # 처음 출력(E = 0.3 + 0.7 = 1)


# ------------------------------------------------------------------ 표 모델
def ridge(alpha: float = 10.0):
    return make_pipeline(SimpleImputer(strategy="median"), StandardScaler(), Ridge(alpha=alpha))


def boost(depth: int, lr: float, trees: int, seed: int, quantile: float | None = None):
    kw = {"loss": "quantile", "quantile": quantile} if quantile is not None else {}
    return HistGradientBoostingRegressor(max_depth=depth, learning_rate=lr, max_iter=trees, min_samples_leaf=50, l2_regularization=1.0,
                                         max_features=0.8, random_state=seed, early_stopping=False, **kw)


def har_fit(X: np.ndarray, y: np.ndarray) -> np.ndarray:
    """HAR: 로그 실현 변동성(1·5·22일)에 최소제곱. 계수(절편 포함)를 돌려준다."""
    ok = np.isfinite(X).all(axis=1) & np.isfinite(y)
    A = np.column_stack([np.ones(ok.sum()), X[ok]])
    return np.linalg.lstsq(A, y[ok], rcond=None)[0]


def har_predict(beta: np.ndarray, X: np.ndarray) -> np.ndarray:
    return np.column_stack([np.ones(len(X)), X]) @ beta


# ------------------------------------------------------------------ 신경망
def _torch():
    import torch
    return torch


def setup(seed: int):
    torch = _torch()
    torch.manual_seed(seed)
    np.random.seed(seed)
    torch.set_num_threads(1)      # 시드마다 프로세스 하나(walk8.train_exp가 나란히 돌린다) — 스레드 수를 고정해 결과가 실행마다 같게
    torch.use_deterministic_algorithms(True, warn_only=True)
    return torch


def make_net(kind: str, shape: tuple, **kw):
    """kind: mlp / lstm / gru / tcn / trans / img / lstm_attn. shape = 표본 하나의 입력 모양."""
    torch = _torch()
    nn = torch.nn

    class MLP(nn.Module):
        def __init__(self, widths=(32, 16), dropout=0.1):
            super().__init__()
            a, b = widths
            self.f = nn.Sequential(nn.Linear(shape[0], a), nn.ReLU(), nn.Dropout(dropout), nn.Linear(a, b), nn.ReLU(), nn.Dropout(dropout))
            self.out = nn.Linear(b, 1)

        def forward(self, x):
            return self.out(self.f(x)).squeeze(-1)

    class Seq(nn.Module):
        def __init__(self, cell="lstm", hidden=32, attn=False):
            super().__init__()
            self.rnn = (nn.LSTM if cell == "lstm" else nn.GRU)(shape[1], hidden, batch_first=True)
            self.attn = nn.MultiheadAttention(hidden, 2, batch_first=True) if attn else None
            self.out = nn.Linear(hidden, 1)

        def forward(self, x):
            h, _ = self.rnn(x)
            last = h[:, -1]
            if self.attn is not None:   # 마지막 시점이 지난 시점 전체를 본다(자기주의 1층)
                a, _ = self.attn(h[:, -1:], h, h)
                last = last + a[:, 0]
            return self.out(last).squeeze(-1)

    class TCN(nn.Module):
        def __init__(self, channels=16):
            super().__init__()
            layers, c_in = [], shape[1]
            for d in (1, 2, 4, 8):       # 넓어지는 합성곱 4층(커널 3), 미래를 안 보게 왼쪽만 채운다
                layers += [nn.ConstantPad1d((2 * d, 0), 0.0), nn.Conv1d(c_in, channels, 3, dilation=d), nn.ReLU()]
                c_in = channels
            self.f = nn.Sequential(*layers)
            self.out = nn.Linear(channels, 1)

        def forward(self, x):
            return self.out(self.f(x.transpose(1, 2))[:, :, -1]).squeeze(-1)

    class Trans(nn.Module):
        def __init__(self, layers=1, dim=16, patch=7):
            super().__init__()
            self.patch, n = patch, shape[0] // patch
            self.emb = nn.Linear(patch * shape[1], dim)
            self.pos = nn.Parameter(torch.zeros(1, n, dim))
            enc = nn.TransformerEncoderLayer(dim, 2, dim * 2, dropout=0.1, batch_first=True)
            self.enc = nn.TransformerEncoder(enc, layers, enable_nested_tensor=False)
            self.out = nn.Linear(dim, 1)

        def forward(self, x):
            b, L, c = x.shape
            n = L // self.patch
            x = x[:, L - n * self.patch:].reshape(b, n, self.patch * c)
            return self.out(self.enc(self.emb(x) + self.pos).mean(dim=1)).squeeze(-1)

    class Img(nn.Module):
        """Jiang·Kelly·Xiu(2023) 20일 CNN의 축소형: 합성곱 2블록(5×3), 첫 블록은 세로 보폭 2, 채널 8 → 16(CPU 학습 시간 때문)."""

        def __init__(self):
            super().__init__()
            self.f = nn.Sequential(nn.Conv2d(1, 8, (5, 3), stride=(2, 1), padding=(2, 1)), nn.BatchNorm2d(8), nn.LeakyReLU(0.01), nn.MaxPool2d((2, 1)),
                                   nn.Conv2d(8, 16, (5, 3), padding=(2, 1)), nn.BatchNorm2d(16), nn.LeakyReLU(0.01), nn.MaxPool2d((2, 1)))
            self.out = nn.Sequential(nn.Flatten(), nn.Dropout(0.5), nn.Linear(16 * (shape[0] // 8) * shape[1], 1))

        def forward(self, x):
            return self.out(self.f(x.unsqueeze(1))).squeeze(-1)

    if kind == "mlp":
        return MLP(**kw)
    if kind in ("lstm", "gru"):
        return Seq(cell=kind, **kw)
    if kind == "lstm_attn":
        return Seq(cell="lstm", attn=True, **kw)
    if kind == "tcn":
        return TCN(**kw)
    if kind == "trans":
        return Trans(**kw)
    if kind == "img":
        return Img()
    raise ValueError(kind)


def scaler(X: np.ndarray, standardize: bool = True):
    """학습 표본으로만 맞춘 채널별 표준화(결측은 0 = 평균). 이미지는 그대로."""
    if not standardize:
        return lambda a: np.nan_to_num(a, nan=0.0).astype(np.float32)
    ax = tuple(range(X.ndim - 1))
    mu, sd = np.nanmean(X, axis=ax), np.nanstd(X, axis=ax)
    sd = np.where((sd > 1e-8) & np.isfinite(sd), sd, 1.0)
    mu = np.where(np.isfinite(mu), mu, 0.0)
    return lambda a: np.clip(np.nan_to_num((a - mu) / sd, nan=0.0), -8, 8).astype(np.float32)


def split_tail(t: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """시간 위치 t로 학습/조기 종료용 나누기: 맨 끝 15%가 검증, 그 앞 26거래일은 버린다."""
    lo, hi = np.min(t), np.max(t)
    cut = hi - VAL_SHARE * (hi - lo)
    return t <= cut - VAL_GAP, t > cut


def _loop(torch, net, n_train: int, step, val_loss, epochs: int, batch: int):
    opt = torch.optim.Adam(net.parameters(), lr=LR, weight_decay=WD)
    best, best_state, bad = np.inf, None, 0
    g = torch.Generator().manual_seed(int(torch.initial_seed()) % (2 ** 31))
    for _ in range(epochs):
        net.train()
        perm = torch.randperm(n_train, generator=g)
        for i in range(0, n_train, batch):
            b = perm[i:i + batch]
            if len(b) < 2:
                continue
            opt.zero_grad()
            loss = step(b)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(net.parameters(), 1.0)
            opt.step()
        net.eval()
        with torch.no_grad():
            v = float(val_loss())
        if v < best - 1e-6:
            best, bad, best_state = v, 0, {k: x.clone() for k, x in net.state_dict().items()}
        else:
            bad += 1
            if bad >= PATIENCE:
                break
    if best_state is not None:
        net.load_state_dict(best_state)
    net.eval()
    return net


def train_reg(kind: str, kw: dict, X: np.ndarray, y: np.ndarray, t: np.ndarray, seed: int, epochs: int = EPOCHS, standardize: bool = True):
    """회귀(로그 변동성). 돌려주는 것: 예측 함수 f(X) → 값."""
    torch = setup(seed)
    ok = np.isfinite(y)
    X, y, t = X[ok], y[ok], t[ok]
    tr, va = split_tail(t)
    sc = scaler(X[tr], standardize)
    # 목표도 학습 표본의 평균·표준편차로 맞춘다. 로그 변동성은 평균이 −2쯤이라, 그대로 두면 0에서 출발한 신경망이
    # 12에폭 안에 평균조차 따라가지 못한다(8차 첫 실행에서 MLP·이미지 CNN이 그 때문에 HAR보다 훨씬 나빴다 — docs/LAB_RESULTS.md).
    ym, ys = float(np.mean(y[tr])), float(np.std(y[tr])) or 1.0
    Xt, yt = torch.from_numpy(sc(X[tr])), torch.from_numpy(((y[tr] - ym) / ys).astype(np.float32))
    Xv, yv = torch.from_numpy(sc(X[va])), torch.from_numpy(((y[va] - ym) / ys).astype(np.float32))
    net = make_net(kind, X.shape[1:], **kw)
    mse = torch.nn.functional.mse_loss
    net = _loop(torch, net, len(Xt), lambda b: mse(net(Xt[b]), yt[b]),
                lambda: mse(_batched(torch, net, Xv), yv) if len(Xv) else torch.tensor(0.0), epochs, BATCH)

    def predict(A: np.ndarray) -> np.ndarray:
        with torch.no_grad():
            return _batched(torch, net, torch.from_numpy(sc(A))).numpy().astype(float) * ys + ym
    return predict


def _batched(torch, net, X, size: int = 2048):
    if len(X) == 0:
        return torch.zeros(0)
    return torch.cat([net(X[i:i + size]) for i in range(0, len(X), size)])


def net_returns(E, r, shy, lev, gain, tax: bool, xp=None):
    """직접 포지션 손실의 주간 순수익(계획 고정 식). E·r·…: (구간, 주). E[t]는 t주 끝에 정한 노출, r[t]는 t−1 → t 수익.
    순수익[t] = E[t−1]·r[t] + (1 − E[t−1])·shy[t] − max(E[t−1] − 1, 0)·lev[t] − 0.16%·|E[t] − E[t−1]| − [세금 대용] 0.22·max(0, E[t−1] − E[t])·gain[t]."""
    relu = (lambda a: np.maximum(a, 0)) if xp is None else xp.relu
    ab = np.abs if xp is None else xp.abs
    e0, e1 = E[:, :-1], E[:, 1:]
    out = e0 * r[:, 1:] + (1 - e0) * shy[:, 1:] - relu(e0 - 1) * lev[:, 1:] - COST * ab(e1 - e0)
    if tax:
        out = out - TAX * relu(e0 - e1) * gain[:, 1:]
    return out


def pos_loss(E, aux: dict, *, loss: str, tax: bool, excess: bool = False, mean_pen: float = 0.0, ann: bool = False, xp=None):
    """직접 포지션 손실. 기본(8차): −순 샤프(또는 −순 소르티노). 9차(계획 #116): excess면 주간 순수익에서 그 주 SHY 수익을 빼고,
    ann이면 √52를 곱해 연율로, mean_pen이면 λ × (노출 평균 − 1)²을 더한다(붙어 버리는 해 막기)."""
    nr = net_returns(E, aux["r"], aux["shy"], aux["lev"], aux["gain"], tax, xp=xp)
    if excess:
        nr = nr - aux["shy"][:, 1:]
    nr = nr.reshape(-1)
    mu = nr.mean()
    if xp is None:
        sd = nr.std(ddof=1) if loss == "sharpe" else np.sqrt((np.minimum(nr, 0.0) ** 2).mean())
    else:
        sd = nr.std() if loss == "sharpe" else xp.sqrt((xp.clamp(nr, max=0.0) ** 2).mean())
    out = -(np.sqrt(52.0) if ann else 1.0) * mu / (sd + 1e-6)
    if mean_pen:
        out = out + mean_pen * (E.mean() - 1.0) ** 2
    return out


def train_pos(kind: str, kw: dict, X: np.ndarray, aux: dict[str, np.ndarray], t_end: np.ndarray, seed: int, *, loss: str, tax: bool,
              lo: float = 0.3, epochs: int = EPOCHS, excess: bool = False, mean_pen: float = 0.0, ann: bool = False):
    """직접 포지션(Deep Momentum 계열). X: (구간, 52주, …입력), aux: r·shy·lev·gain (구간, 52주), t_end: 구간 끝의 시간 위치.
    손실 = −순 샤프 또는 −순 소르티노(비용, tax면 세금 대용까지). excess·mean_pen·ann은 pos_loss 참고(기본값이면 8차와 같다).
    돌려주는 것: f(X 표본들) → z(0~1)."""
    torch = setup(seed)
    tr, va = split_tail(t_end)
    flat = X[tr].reshape((-1,) + X.shape[2:])
    sc = scaler(flat)
    T = lambda a: torch.from_numpy(a.astype(np.float32))  # noqa: E731
    Xt, Xv = T(sc(X[tr])), T(sc(X[va]))
    At, Av = {k: T(v[tr]) for k, v in aux.items()}, {k: T(v[va]) for k, v in aux.items()}
    net = make_net(kind, X.shape[2:], **kw)
    with torch.no_grad():   # 처음에는 E = 1(= 그냥 보유)에서 출발
        net.out.weight.mul_(0.1)
        net.out.bias.fill_(float(np.log(Z0 / (1 - Z0))))

    def objective(xb, ab):
        n, w = xb.shape[0], xb.shape[1]
        z = torch.sigmoid(net(xb.reshape((n * w,) + tuple(xb.shape[2:])))).reshape(n, w)
        return pos_loss(lo + z, ab, loss=loss, tax=tax, excess=excess, mean_pen=mean_pen, ann=ann, xp=torch)

    seg_batch = max(2, BATCH // SEG)
    net = _loop(torch, net, len(Xt), lambda b: objective(Xt[b], {k: v[b] for k, v in At.items()}),
                lambda: objective(Xv, Av) if len(Xv) >= 2 else torch.tensor(0.0), epochs, seg_batch)

    def predict(A: np.ndarray) -> np.ndarray:
        with torch.no_grad():
            return torch.sigmoid(_batched(torch, net, T(sc(A)))).numpy().astype(float)
    return predict
