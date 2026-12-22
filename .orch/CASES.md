| 경우 | 기대 동작 | 지키는 테스트 |
|---|---|---|
| [경로] 기록된 무거운 테스트 | 무거운 순으로 덜 찬 갈래에 | tests/test_shard.py "test_weighted_heavy_tests_are_balanced" |
| [겹침] 나눈 것을 합치면 | 빠짐·겹침 없이 전체 | tests/test_shard.py "test_weighted_shards_still_cover_everything_once" |
| [없음] 기록에만 있고 없는 테스트(이름 바뀜) | 끼지 않음, 무시 | tests/test_shard.py "test_weighted_shards_still_cover_everything_once" |
| [실패] 기록 파일 없음·깨짐·이상한 값 | 그 값 버리고 이름 순으로 계속 | tests/test_shard.py "test_weights_file_reads_and_bad_values_are_dropped" |
| [순서] 수집 순서가 달라도 | 같은 몫 | tests/test_shard.py "test_weighted_split_same_whatever_the_collection_order" |
| [순서] 갈래 안 순서 | 수집 순서 그대로(무거운 것 앞에 모으지 않음) | tests/test_shard.py "test_order_inside_a_shard_is_not_changed" |
| [빈 값] 기록이 비면 | 예전 이름 순과 같음 | tests/test_shard.py "test_weights_file_reads_and_bad_values_are_dropped" |
| [경계] 갈래 수 1·50 | 전체 덮음 | tests/test_shard.py "test_weighted_shards_still_cover_everything_once" |
| [잘림] | 해당 없음 — 자르는 곳 없음 | 해당 없음 |
| [되풀이] | 해당 없음 — 수집 때 한 번 계산 | 해당 없음 |
| [버그] 갈래 3 쏠림(#669 4분 54초) | 저장소 기록 파일이 읽히고 유효 | tests/test_shard.py "test_repo_weights_file_is_valid" |
