# DTTS 로컬 한국어 발음사전

이 디렉터리는 실시간 TTS 요청에서 외부 API를 호출하지 않고 공통 발음 보정을 적용하기
위한 최소 데이터만 포함합니다. API 원본 응답과 수집 중간 데이터는 Git에서 제외되는
`storage/krdict-analysis/`에 보관합니다.

## 파일

- `manual-overrides.json`: DTTS가 직접 관리하는 관용 표기·발음 안정화 예외
- `krdict-generated.json`: 보수적인 자동 기준을 통과한 한국어기초사전 기반 발음
- `krdict-review-required.json`: 복수 발음, 장음, 동형어, 활용·문맥 위험으로 자동 적용하지
  않는 검토 대기 항목

모든 JSON은 최상위에 `_meta`와 `entries`를 둡니다. 런타임은
`manual-overrides.json`과 `krdict-generated.json`만 사용하며 검토 대기 파일은 읽지
않습니다. `raw_pronunciations`에는 사전의 `ː`를 보존하고, 실제 TTS 입력용
`selected_reading`을 승인할 때에는 장음 기호를 제거합니다.
자동 승인 항목은 장음 표기가 없는 항목만 허용하므로 현재
`krdict-generated.json`의 `normalization_flags`가 빈 배열인 것은 정상입니다.

자동 승인 기준은 단일 발음, 표제어와 다른 발음, 순수 한글, 명사, 기본 표제어
(`sup_no=0`), 전체 수집본에서 동형 표제어가 아닌 항목입니다. 장음 표기가 있거나 선택에
사람 판단이 필요한 항목은 승인하지 않습니다. 한 음절 표제어도 조사 분리와 동형 토큰
오치환 위험 때문에 `short_token_ambiguity`로 검토 대기시킵니다. 이 분류는 사전의 언어학적 완전성을
보증하지 않으며 제품 발음 보정을 위한 보수적인 필터입니다.

## 출처와 라이선스

`krdict-generated.json`과 `krdict-review-required.json`은 국립국어원
[한국어기초사전](https://krdict.korean.go.kr/)의 Open API 발음 필드를 바탕으로 만든
가공 데이터입니다. 해당 데이터에는 [CC BY-SA 2.0 KR](https://creativecommons.org/licenses/by-sa/2.0/kr/)
조건을 적용합니다. DTTS는 발음 필드 선별, 자동 안전성 분류, 장음 기호 보존·정규화,
`selected_reading` 생성을 수행했습니다. 이미지, 동영상, 음원 등 멀티미디어 자료는
포함하지 않습니다.

수동 예외 파일은 KRDict 생성 데이터와 분리되어 있으며 DTTS 프로젝트 데이터입니다.
배포 시 Setup 패키지의 제3자 고지에도 KRDict 귀속, 라이선스와 가공 사실을 함께
포함해야 합니다.

## 갱신

프로젝트 루트 `.env`의 `KRDICT_API_KEY`를 사용하는 개발용 생성 스크립트로 갱신합니다.
키는 출력 JSON, 로그, 문서에 기록하지 않습니다.

```powershell
.\.venv\Scripts\python.exe scripts\build-krdict-pronunciation-dictionary.py
```

전체 수집은 명시적 호출 예산을 적용하며 중단 시 `storage/` 체크포인트에서 재개합니다.
제품 JSON만 다시 만들 때는 `--build-only`를 사용합니다.

수집기는 순수 한글 자동 후보를 빠짐없이 검사하기 위해 완성형 한글 첫 음절 11,172개를
접두 검색하고 각 결과의 모든 페이지를 가져옵니다. 숫자, Latin 문자 또는 기호로 시작하는
표제어는 수집 범위에서 제외됩니다. 자동 후보 자체가 순수 한글만 허용하므로 승인 목록의
완전성에는 영향을 주지 않지만, `krdict-review-required.json`은 한국어기초사전 전체의
모든 검토 대상 목록을 의미하지 않습니다.
