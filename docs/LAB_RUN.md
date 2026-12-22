# 실험실 운영 (아이디어 → 검토 → 계획 → 실행)

| 하는 일 | 방법 | 누가 |
|---|---|---|
| 아이디어 넣기 | Issue를 쓰고 `lab:idea` 라벨 | 나(저장소 주인만 동작) |
| 검토 | `lab-idea` 워크플로가 Fable 검토 댓글(판정·다듬은 가설·주의·겹침·시험 계획) | Fable(ORCH_FABLE off면 Opus) |
| 시험 승인 | `lab:approve` 라벨 → `[plan] 실험: …` Issue 생성 → plan-review → 엔진 구현 | 나 / 자동 아이디어는 '시험할 만함'이면 자동 |
| 실행 | Actions → `lab-run` → 전략 이름·dev/valid·Issue 번호 → 결과 표가 댓글로 | 코드(AI 아님), DB 필요 |
| 새 기준 트랙 테스트 | `lab-kr mode=run ids=TK_… period=dev`(탐색)/`valid`(확인, 테스트마다 한 번 — 다시 재려면 `TK_RERUN`에 이유). 등록된 테스트는 아직 없다(`quant/lab/track/spec.py` REGISTRY 비어 있음) | 코드(AI 아님), DB·R2 필요 |
| 자동 아이디어 | 변수 `LAB_AUTO=on`이면 매주 월 09:23 KST Fable이 2개 제출(`lab:auto`) | Fable |

- 새 기준 트랙 판 하나만 돌리기: `ids=TK_DL_3@M_all`처럼 `@<rebal>_<train|rule>`(예 `M_all`·`Q_y5`·룰은 `M_rule`)을 붙이면 그 판(기본 + 이웃)만 돌고 R2 `lab/track/<id>/disc.json`에 판 단위로 합친다. 모든 판이 모이기 전에는 테스트 전체 `promising`이 확정되지 않아 확인(`valid`)이 잠그지 않는다. 같은 판을 다시 돌리면 그 판 줄이 덮어써지고 장부에는 줄이 또 쌓인다. 판마다 코드 sha·조절값·자료 지문(`ident`)을 적어 두고, 지금과 다른 옛 판은 이어 쓰지 않는다(다시 돌려야 함). 예측 저장(캐시) 키에도 자료 지문이 들어가 자료가 고쳐지면 다시 학습한다. 짝 비교는 상대 테스트 id의 판 이름으로 찾고(상대가 룰이면 같은 rebal의 `rule` 판), 시간 관문은 보고만 'HITEC 뺀 판'의 재학습 1회를 더해 어림한다. 워크플로 입력은 늘리지 않았다(기존 `ids` 입력에 그대로 적는다). **탐색이 중간에 끊기면**: 판이 끝날 때마다 장부와 disc.json에 저장되고 log에 `저장 완료 · 남은 판 N개…: TK_X@M_y10,TK_X@…` 줄이 남는다. 이어 돌릴 때는 **마지막 저장 성공 줄의 남은 `@` 목록만** `ids`에 넣는다. `@`로 재개한 실행이 첫 판을 장부에 쓰기 전에 다시 끊겨 새 저장 줄이 없으면 **그때 입력한 `@` 목록을 그대로** 다시 넣는다. id만 넣어 전체를 다시 돌리지 않는다(이미 저장된 판까지 다시 재어 장부 줄이 또 쌓인다). 여러 id를 함께 돌리다 끊겼으면 아직 시작하지 않은 id는 처음 입력대로 덧붙인다. log에 `장부는 썼으나 저장 실패, 다시 돌리면 줄이 또 쌓임`이 있으면 그 판은 남은 목록에 들어 있고, 다시 돌리면 그 판의 장부 줄이 한 번 더 쌓인다.
- 관문: `ids=TK_GATES`(시도 0, 장부 기록·잠금 없음)는 자료 파일·SHA, 2025-07 뒤 0줄, 탐색 구간 수, ETF 첫 날, 흔들기 검사, 시간 관문(판 하나 150분 초과는 실행 불가)을 재어 `track-gates.md`·`.json`과 R2 `lab/track/gates.json`에 쓴다. 관문이 필요한(`gated`) 테스트의 탐색·확인은 거기서 통과한 테스트만 돈다. 다른 id와 함께 쓰지 않는다.
- 예측 저장: ML·DL의 해마다 결정일 점수는 R2 `lab/track/cache/<id>/<판>-<조절값 해시>/<해>.parquet`에 코드 sha·조절값 키와 함께 저장돼, 끊긴 뒤 같은 키로 다시 돌리면 이어서 돈다(키가 다르면 다시 학습). ETC_5는 재료(ML_2·DL_4)가 자기 disc.json·oos.json에 적어 둔 저장 키·예측 해로 그 저장을 읽고(자료 지문이 테스트마다 달라 ETC_5 자신의 키로는 못 읽음), 두 재료가 모두 예측한 해의 구간만 돈다. 재료가 없거나 중간에 모자라면 그 판은 자료 대기 — 장부 기록 0·disc.json에 합치지 않음(다음에 다시 돌 수 있음), 확인 단계는 잠그기 전에 대기.
- 장부 구간(`experiments.period`): 일반 실험 dev·valid·holdout·oos, 새 기준 트랙 탐색 `disc`·미국 확인(잠금 포함) `oos_us`·한국 확인 `oos_kr`. 다른 값은 DB 제약(마이그레이션 0013)이 막으므로 새 값을 쓰려면 마이그레이션을 먼저 더한다(`tests/test_track_periods.py`가 대조).
- 월 실험 계획 상한: 변수 `LAB_MONTHLY_PLANS`(기본 10). 시도 수는 `experiments` 표에 쌓이고 우연 보정(DSR)에 쓰인다.
- 홀드아웃(최종)은 `lab-run`으로 돌리지 않는다. 사람이 따로 승인한다.
- 등록 전략: `quant/strategies/__init__.py`의 `REGISTRY` (지금: trend_filter, sector_momentum, buy_and_hold).
- 설계 S0 표: `python -m quant.lab.s0 <칸.json>` — 수익 없이 S0 문턱 표, S2 자격 그릇 수는 `quant.lab.s2.count`
