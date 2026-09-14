# DTTS 문서 안내

이 디렉터리는 DTTS의 설계, 운영, 연구 기록과 향후 계획을 보관합니다.

문서가 늘어나면서 **현재 구현 상태**, **설계 기준**, **과거 조사 기록**, **향후 계획**이 섞여 혼동될 수 있으므로 아래 우선순위를 기준으로 읽습니다.

## 문서 우선순위

현재 동작을 판단할 때는 다음 순서를 따릅니다.

1. 실제 코드와 설정
2. 루트 `README.md`
3. `docs/current-state.md`
4. 기능별 설계 문서
5. 조사·PoC·감사 기록
6. 장기 계획 문서

문서와 실제 코드가 다르면 코드를 기준으로 하고, 문서를 함께 갱신합니다.

## 현재 상태 문서

- [`../README.md`](../README.md) — 제품 개요, 설치, 실행, 주요 기능, API, 문제 해결
- [`current-state.md`](current-state.md) — 현재 엔진 구성, 기본 음성, 데이터 저장 위치, 문서상 주의할 불일치
- [`../AGENTS.md`](../AGENTS.md) — 개발 에이전트와 기여자가 지켜야 할 작업·검증·데이터 안전 규칙

## 기능 및 설계 문서

- [`dtts-original-voices-spec.md`](dtts-original-voices-spec.md) — DTTS Original Voice 제작 기준과 캐릭터 설계 기록
- [`original-voice-license-note.md`](original-voice-license-note.md) — Original Voice 제작·배포 시 라이선스 판단 기록
- [`krdict-pronunciation-poc.md`](krdict-pronunciation-poc.md) — 한국어 발음 사전 연동 PoC
- [`krdict-pronunciation-safety-analysis.md`](krdict-pronunciation-safety-analysis.md) — 발음 사전 적용 안전성 분석

## 감사 및 라이선스 기록

- [`aihub-data-cleanup-audit.md`](aihub-data-cleanup-audit.md) — AI Hub 관련 데이터 정리 감사 기록
- [`third-party-license-audit.md`](third-party-license-audit.md) — 제3자 구성요소 라이선스 감사 기록
- [`THIRD_PARTY_NOTICES.draft.md`](THIRD_PARTY_NOTICES.draft.md) — 과거 초안. 실제 배포 고지는 루트 [`../THIRD_PARTY_NOTICES.txt`](../THIRD_PARTY_NOTICES.txt)를 기준으로 함

## 계획 문서

- [`monetization-and-mobile-plan.md`](monetization-and-mobile-plan.md) — 유료화, 모바일, 클라우드, Voice Library에 대한 장기 계획. **현재 구현 완료 목록이 아니라 계획 문서**임

## 작업 기록

- [`goal-prompts/`](goal-prompts/) — 특정 시점의 작업 목표와 프롬프트 기록. 현재 제품 사양의 기준 문서로 사용하지 않음

## 관리 원칙

문서를 수정할 때는 다음 원칙을 지킵니다.

- 현재 제공 중인 기능은 루트 `README.md`와 `current-state.md`에 반영합니다.
- 구현되지 않은 아이디어는 현재 기능처럼 표현하지 않고 계획 문서에 둡니다.
- 실험이 끝난 PoC나 감사 기록은 삭제하지 않되 문서 상단에 상태를 표시합니다.
- 숫자, 기본 음성 목록, 엔진 버전, 포트, 저장 경로처럼 쉽게 오래되는 값은 실제 코드·설정과 함께 검증합니다.
- 라이선스 초안과 최종 배포 고지가 동시에 있으면 최종 파일을 명시적으로 표시합니다.
- 문서가 코드와 달라졌음을 발견하면 코드 변경 없이도 문서 정정을 별도 커밋할 수 있습니다.
