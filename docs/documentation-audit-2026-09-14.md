# DTTS 문서 점검 보고서 — 2026-09-14

## 결론

DTTS 문서는 자료량 자체는 충분하지만, **현재 구현 문서와 과거 설계·연구·계획 문서가 같은 위치에 섞여 있어 무엇이 최신 기준인지 판단하기 어려운 상태**였다.

이번 정리에서는 과거 기록을 삭제하지 않고 다음 두 기준 문서를 추가했다.

- `docs/README.md`: 문서 지도와 우선순위
- `docs/current-state.md`: 현재 구현 상태 기준

## 확인된 문제

### 1. 현재 상태와 설계 기록의 숫자 불일치

루트 README의 PC 고품질 설명에는 기본 캐릭터가 6명으로 적혀 있었지만, 저장소의 현재 음성 자산과 `dtts-original-voices-spec.md`의 최종 확정 상태는 8명을 기준으로 한다.

현재 기준 8명:

- 아리
- 서아
- 유나
- 지아
- 민준
- 지훈
- 도윤
- 하람

이 불일치는 `docs/current-state.md`에 명시했다.

### 2. Original Voice 문서 내부의 과거 표현

`dtts-original-voices-spec.md`는 제목과 일부 본문에 `10종` 제작 단계의 표현이 남아 있지만 같은 문서의 최종 확정 상태는 8명이다.

해당 문서는 제작 이력을 포함한 설계 기록으로 유지하고, 현재 제품 사양은 `docs/current-state.md`를 우선하도록 정리했다.

### 3. 현재 기능과 장기 계획이 혼재

`monetization-and-mobile-plan.md`에는 다음과 같은 아직 계획 단계인 항목이 포함되어 있다.

- Pro 구독
- Credits
- 모바일 앱
- 클라우드 프로젝트 동기화
- 원격 PC 생성
- Community Voice Library
- DTTS Cloud Voice

이 문서가 현재 구현 목록으로 오해되지 않도록 `docs/README.md`에서 장기 계획 문서로 분류했다.

### 4. 라이선스 초안과 최종 파일이 함께 존재

- `docs/THIRD_PARTY_NOTICES.draft.md`: 초안
- `THIRD_PARTY_NOTICES.txt`: 실제 배포 고지 기준

문서 인덱스에서 최종 파일의 우선순위를 명시했다.

### 5. 연구·감사 기록의 위치는 적절하지만 상태 표시가 부족

다음 문서는 삭제할 필요가 없고 기록 가치가 있다.

- `aihub-data-cleanup-audit.md`
- `krdict-pronunciation-poc.md`
- `krdict-pronunciation-safety-analysis.md`
- `third-party-license-audit.md`
- `original-voice-license-note.md`

다만 신규 기여자가 현재 제품 사양으로 오해하지 않도록 문서 인덱스에서 각각의 역할을 구분했다.

### 6. 작업 프롬프트 기록은 제품 사양이 아님

`docs/goal-prompts/`는 특정 시점의 작업 목표와 프롬프트를 보존하는 이력 디렉터리다.

현재 사양 판단에는 사용하지 않도록 문서 인덱스에 명시했다.

## 이번에 적용한 정리

### 추가

- `docs/README.md`
  - 문서 우선순위
  - 현재 상태 / 설계 / 감사 / 계획 / 작업 기록 분류
  - 문서 관리 원칙

- `docs/current-state.md`
  - 제품 개요
  - 현재 엔진 구성
  - 현재 기본 음성 8명
  - 감정 지원 기준
  - 개인 목소리 등록 경로
  - 저장 위치
  - 포트 및 실행 방법
  - 현재 문서의 알려진 불일치
  - 문서 업데이트 체크리스트

- `docs/documentation-audit-2026-09-14.md`
  - 이번 점검의 근거와 정리 내역 기록

## 후속 권장 작업

다음 문서 수정은 코드와 실제 런타임을 함께 확인한 뒤 진행하는 것이 안전하다.

1. 루트 README의 기본 캐릭터 6명 표현을 실제 제품 기준과 일치시키기
2. 빠른 생성의 고정 음색 수가 실제 UI/registry와 일치하는지 확인
3. `dtts-original-voices-spec.md` 제목을 `제작 기록` 성격이 드러나도록 바꾸거나 상단에 상태 배너 추가
4. 각 PoC·감사 문서 상단에 `상태: 기록/완료/현재 적용` 메타데이터 추가
5. 공개 배포 직전 `THIRD_PARTY_NOTICES.txt`와 `licenses/`를 다시 대조

## 문서 유지 원칙

앞으로는 다음 기준을 권장한다.

- `README.md`: 사용자가 지금 설치하고 사용할 때 필요한 정보
- `docs/current-state.md`: 개발자가 현재 구현을 빠르게 파악하는 기준
- 기능별 spec: 왜 그렇게 설계했는지에 대한 상세 기록
- audit / PoC: 특정 시점 조사·검증 결과
- plan: 구현 전 미래 계획
- goal-prompts: 작업 이력

이 구분을 유지하면 문서가 늘어나도 최신 정보와 과거 기록이 섞이지 않는다.
