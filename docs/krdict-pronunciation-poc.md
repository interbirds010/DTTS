# 한국어기초사전 발음사전 PoC 설계

## 범위

이번 PoC는 `자장면`, `국립`, `효과`만 조회한다. 대량 수집, TTS 런타임 API 호출,
`_KOREAN_PRONUNCIATION_READINGS` 동작 변경은 하지 않는다.

실행 전 루트 `.env`에 다음 값을 넣는다. `.env`는 Git에서 제외되어 있다.

```dotenv
KRDICT_API_KEY=발급받은_32자리_인증키
```

실행 명령은 다음과 같다. 변환된 응답은 Git에서 제외되는 `storage/`에 기록된다.

```powershell
.\.venv\Scripts\python.exe .\scripts\krdict-pronunciation-poc.py
```

## 확인 대상 필드

- 검색 API: `channel/item/word`, `target_code`, `sup_no`, `origin`, `pronunciation`, `pos`
- 상세 API: `item/word_info/word`, `pronunciation_info/pronunciation`
- 상세 활용형: `conju_info/conjugation_info/{conjugation, pronunciation_info/pronunciation}`
- 상세 준말: `abbreviation_info/{abbreviation, pronunciation_info/pronunciation}`

발음은 없거나 여러 개일 수 있으므로 항상 배열로 보존한다. 장음 기호 같은 원문 표기도
수집 단계에서는 제거하지 않는다.

## 실제 API 실행 결과 (2026-08-29)

루트 `.env`의 인증키를 사용해 위 명령을 실제 실행했다. 검색 API 3회(단어별 1회), 상세
API 3회(검색 결과의 정확히 일치하는 표제어별 1회), 합계 6회 호출했으며 결과는
`storage/krdict-poc/responses.json`에 저장했다. 이 파일에는 인증키나 요청 URL이 들어 있지
않고, `storage/`는 Git 제외 대상이다.

실제 응답을 파싱한 결과는 다음과 같다.

| 조회어 | `target_code` | 검색 API `pronunciation` | 상세 API `pronunciation_info/pronunciation` | 적용 판단 |
| --- | ---: | --- | --- | --- |
| `자장면` | `23362` | 없음 | 없음 | 발음 필드만으로 `짜장면`을 만들 수 없으므로 자동 생성 대상에서 제외하고 기존 수동 보정을 유지한다. |
| `국립` | `42224` | `궁닙` | `궁닙` | 단일 발음이므로 검토된 표제어 보정 후보로 사용할 수 있다. |
| `효과` | `62405` | `효ː과/효ː꽈` | `효ː과`, `효ː꽈` | 복수 발음이며 장음 기호도 포함하므로 자동 선택하지 않고 검토가 필요하다. |

검색 응답과 상세 응답은 복수 발음의 표현 방식이 다르다. 검색 API에서는 `효과`의 두
발음이 슬래시로 연결된 단일 `pronunciation` 요소였고, 상세 API에서는 각각 별도의
`pronunciation` 요소였다. 따라서 생성 사전의 기준 데이터는 상세 API의 배열을 사용하는
것이 안전하다. 검색 API 값의 슬래시를 일반 규칙으로 분리한다고 가정해서는 안 된다.

`국립` 상세 응답에는 다음 활용 정보도 있었다. 현재 PoC는 원문 구조 확인을 위해 보존할
뿐 런타임에 연결하지 않는다.

| 활용형 | 발음 |
| --- | --- |
| `궁립이` | `궁니비` |
| `국립도` | `궁닙또` |
| `국립만` | `궁님만` |

세 항목 모두 `sup_no`는 `0`, 품사는 `명사`였고, 준말 정보는 없었다. `자장면`의 빈
발음 배열은 파서 누락이 아니라 검색·상세 원문 모두 해당 요소가 없는 결과다.

## DTTS 연결 판단

현재 `_KOREAN_PRONUNCIATION_READINGS`는 `표기 -> 합성용 한글 읽기` 구조이므로, 단일하고
검토된 `word -> pronunciation`은 기술적으로 연결할 수 있다. 그러나 자동 병합은 하지 않는다.

- `자장면 -> 짜장면`은 발음 필드가 아니라 유의어 관계이므로 기존 수동 보정으로 분류한다.
- `효과`처럼 복수 발음이 있으면 원문 배열을 보존하고 사람이 `selected_reading`을 선택한다.
- 동형어 번호와 품사가 다른 항목은 문맥 판별 없이 전역 치환하지 않는다.
- 장음 기호 등 TTS 입력에 적합하지 않은 표기는 선택 단계에서 별도로 정규화한다.

향후에는 다음 두 파일을 분리하는 편이 안전하다.

1. `korean_pronunciation_overrides.json`: DTTS가 직접 관리하는 수동 보정
2. `korean_pronunciation_krdict.json`: API 원문, 출처, 라이선스, 검토 상태가 있는 생성 자료

런타임은 두 로컬 파일을 시작 시 한 번 읽어 Map/dict로 만들고, 수동 보정을 우선한다.
TTS 요청 중에는 외부 API를 호출하지 않는다. 이번 PoC에서는 두 파일을 만들거나 런타임에
연결하지 않는다.

생성 사전 항목은 다음 정도의 구조를 권장한다.

```json
{
  "word": "효과",
  "target_code": "62405",
  "sup_no": "0",
  "pronunciations": ["효ː과", "효ː꽈"],
  "selected_reading": null,
  "review_status": "needs_review",
  "normalization_note": null
}
```

## 출처와 라이선스

한국어기초사전의 별도 표시 없는 텍스트 자료는 CC BY-SA 2.0 대한민국 조건이다. 생성 JSON에는
다음 고지를 포함하고, 원문을 정규화했다면 변경 사실과 생성일도 함께 기록한다.

> 자료 출처: 국립국어원 한국어기초사전(https://krdict.korean.go.kr),
> CC BY-SA 2.0 대한민국. DTTS 발음사전 생성을 위해 형식을 변환함.

API의 텍스트 `pronunciation`만 사용한다. 소리 파일 등 멀티미디어는 개별 이용 조건이 있으므로
이 PoC의 수집 대상에서 제외한다.

## 벤치마크

아래 명령은 실제 대형 파일을 남기지 않고 4음절 표제어와 4음절 발음의 합성 데이터를 메모리에
만들어 compact/pretty JSON 크기, JSON 파싱, Map 생성, 100만 회 조회를 측정한다.

```powershell
node .\scripts\benchmark-pronunciation-map.mjs
```

이 결과는 최소 런타임 사전인 `{ "표제어": "발음" }` 형태의 추정치다. 출처와 검토 메타데이터를
각 항목에 반복 저장하는 생성 사전은 이보다 커진다. 배포 시에는 생성용 메타데이터 JSON과
런타임용 최소 JSON을 분리할 수 있다.

2026-08-29, Node.js 24.14.1(win32/x64)에서 측정한 1회 결과는 다음과 같다.

| 항목 수 | compact JSON | pretty JSON | JSON 파싱 | Map 생성 | Map 100만 회 조회 |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 10,000 | 300,001 B | 340,002 B | 1.697 ms | 2.965 ms | 16.617 ms |
| 50,000 | 1,500,001 B | 1,700,002 B | 8.885 ms | 17.001 ms | 25.152 ms |
| 100,000 | 3,000,001 B | 3,400,002 B | 22.039 ms | 61.885 ms | 29.591 ms |

100,000개에서도 최소 JSON은 약 3 MB이고 Map 조회 1회는 약 0.030 마이크로초였다. 이 수치는
합성 데이터와 해당 PC의 단일 실행 결과이므로 절대 성능 보장값이 아니라 규모 판단용이다.
