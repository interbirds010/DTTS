# DTTS 현재 구현 상태

이 문서는 DTTS의 **현재 구현 상태를 빠르게 확인하기 위한 기준 문서**입니다.

세부 설치·실행 방법은 루트 `README.md`, 개발 및 검증 규칙은 `AGENTS.md`, 장기 계획은 `docs/monetization-and-mobile-plan.md`를 참고합니다.

## 1. 제품 개요

DTTS는 로컬에서 실행하는 한국어 TTS 편집기입니다.

문장 블록마다 다음 항목을 조절할 수 있습니다.

- 목소리
- 지원되는 감정
- 속도
- 블록 뒤 간격
- 볼륨

현재 생성 경로는 크게 두 가지입니다.

### 빠른 생성

- 브라우저에서 Supertonic 3 ONNX 실행
- 외부 DTTS 서버로 합성 문장을 보내지 않음
- 빠른 초안 확인 목적
- 감정은 일반만 지원

### PC 고품질

- 로컬 FastAPI → 로컬 GPT-SoVITS
- 감정별 참고 음성을 사용하는 고품질 합성
- 기본 음성과 사용자 등록 음성을 구분
- 단일 GPU 추론 경계를 유지

호환 환경에서는 Chatterbox Multilingual V3를 선택 설치해 추가 PC 고품질 음성과 개인 음성 등록 경로에 사용할 수 있습니다.

## 2. 현재 기본 음성

### 빠른 생성 / GPT-SoVITS 공통 DTTS Original Voice 8종

저장소의 현재 빠른 생성 자산과 GPT-SoVITS 기본 음성 설정에는 다음 8개 DTTS Original Voice가 존재합니다.

- 아리 (`nari`)
- 서아 (`nseoa`)
- 유나 (`nyuna`)
- 지아 (`njia`)
- 민준 (`nminjun`)
- 지훈 (`njihoon`)
- 도윤 (`ndoyoon`)
- 하람 (`nharam`)

빠른 생성의 `apps/web/public/dtts-original-voices/v1/styles/`에도 위 8개 음성 디렉터리가 존재합니다.

### Chatterbox V3 전용 기본 프로필

- 태오 (`ntaeo`)

태오는 `engine: chatterbox-multilingual-v3`, `training_kind: chatterbox_builtin_v3`로 등록된 PC 고품질 전용 기본 프로필입니다. Chatterbox V3가 설치된 호환 환경에서 사용합니다.

따라서 **빠른 생성 기본 음성 수는 8종**이며, **PC 고품질 기본 음성은 GPT-SoVITS 8종 + 선택 설치 Chatterbox V3 프로필** 구조로 이해하는 것이 정확합니다.

`services/ai/prompts/voices/`에는 후보 또는 호환성 자산이 남아 있을 수 있으므로 디렉터리 존재만으로 제품 노출 음성이라고 판단하지 않습니다. 실제 노출 여부는 각 `voice.json`의 품질·승인 상태와 `/api/voices` 응답을 함께 확인합니다.

## 3. 감정

기본 캐릭터 설계 기준은 다음 4종입니다.

- `normal` — 일반
- `happy` — 기쁨
- `sad` — 슬픔
- `angry` — 화남

빠른 생성은 현재 일반만 지원합니다.

GPT-SoVITS 기본 캐릭터와 태오 Chatterbox V3 프로필은 4개 감정 구성을 가집니다.

사용자 등록 음성은 등록 방식과 엔진에 따라 지원 감정이 달라질 수 있으며, 지원하지 않는 감정은 UI에서 비활성 처리합니다.

## 4. 개인 목소리 등록

현재 개인 목소리 등록은 두 경로가 있습니다.

### 안내 녹음 기반 등록

- 여러 안내 문장 녹음
- 앞뒤 무음 제거 및 음량 정규화
- 발화 내용 확인
- 녹음 품질과 화자 일관성 검사
- 여러 참고음과 시드로 시험 합성
- 발음, 첫말, 끝말, 화자 유사도 검사
- 사용자가 시험 음성을 직접 듣고 승인한 경우에만 목록 노출

호환 환경에 Chatterbox V3가 설치되어 있으면 Chatterbox 개인 음성 경로를 사용할 수 있고, 그렇지 않으면 GPT-SoVITS V2Pro 계열 zero-shot 경로를 사용합니다.

### 짧은 WAV 빠른 등록

- 3~10초 직접 녹음 또는 WAV 업로드
- 정확한 대본 필요
- V2Pro zero-shot 참조 경로
- 안내 녹음 방식보다 품질 검사가 단순하므로 음색 유사도가 낮을 수 있음

개인 음성 등록은 본인 음성 또는 사용 권한을 가진 음성만 허용합니다.

## 5. 엔진 기준

- 빠른 생성: Supertonic 3
- PC 고품질 기본 경로: GPT-SoVITS
- GPT-SoVITS 기본 캐릭터: V2 계열 기준
- 신규 GPT-SoVITS 사용자 등록 음성: V2Pro 계열 zero-shot 경로
- 기존 V4 프로필 호환 유지
- Chatterbox Multilingual V3: 선택 설치
- 태오: Chatterbox V3 내장 conditioning 프로필
- Qwen3-TTS: 현재 기본 설치 대상 아님

## 6. 주요 저장 위치

```text
apps/web/                       Nuxt 편집기와 Nitro API
apps/web/public/dtts-original-voices/
                                빠른 생성 DTTS Original Voice 자산
services/ai/                    FastAPI 및 TTS 로직
services/ai/prompts/voices/     기본·사용자 음성 프로필/참고음
services/ai/config/             음성 및 실험 설정
storage/audio/                  생성·병합 음원
storage/voice-training/         개인 음성 등록 세션·상태·산출물
storage/logs/                   실행 로그
storage/run/                    통합 실행기 상태
vendor/                         설치 과정에서 내려받는 외부 엔진
```

## 7. 실행 및 포트

통합 실행:

```powershell
.\scripts\dtts.ps1 start
```

주요 포트:

- Web: `127.0.0.1:3000`
- AI API: `127.0.0.1:8001`
- GPT-SoVITS: `127.0.0.1:9880`

상태 확인:

```powershell
.\scripts\dtts.ps1 status
```

## 8. 문서 해석 기준

### 과거 README의 음성 수

과거 README에는 빠른 생성 10종, PC 고품질 6명이라는 표현이 있었지만 현재 저장소 자산과 맞지 않았습니다.

2026-09-14 기준 확인 결과:

- 빠른 생성 DTTS Original Voice: 8종
- GPT-SoVITS DTTS Original Voice: 같은 8종
- Chatterbox V3 기본 프로필: 태오 1종

루트 README는 이 기준으로 수정되었습니다.

### `dtts-original-voices-spec.md` 제목과 과거 표현

해당 문서는 제작 과정에서 10종 후보를 다루던 기록이 남아 있어 제목과 일부 본문에 `10종` 표현이 존재합니다. 같은 문서의 최종 확정 상태는 8명을 기준으로 합니다.

이 문서는 **제작 이력과 설계 기록** 성격이 강하므로 현재 기본 음성 목록은 이 문서보다 `current-state.md`와 실제 설정을 우선합니다.

### 계획 문서

`monetization-and-mobile-plan.md`의 Pro, Credits, 모바일 앱, 클라우드 Voice, Community Voice Library 등은 장기 계획이며 현재 구현 완료 기능으로 간주하지 않습니다.

### 라이선스 문서

- `docs/THIRD_PARTY_NOTICES.draft.md`: 초안/작업 기록
- 루트 `THIRD_PARTY_NOTICES.txt`: 실제 고지 기준 파일

## 9. 문서 업데이트 체크리스트

다음 항목이 바뀌면 문서를 함께 갱신합니다.

- 기본 음성 추가·제거·이름 변경
- TTS 엔진 또는 모델 버전 변경
- 개인 음성 등록 흐름 변경
- 포트 및 실행 명령 변경
- API 경로 추가·삭제
- 데이터 저장 위치 변경
- 공개 배포 방식 또는 라이선스 조건 변경
- 모바일·클라우드·계정 기능이 계획 단계에서 실제 구현 단계로 전환
