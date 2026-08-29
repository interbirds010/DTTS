# AGENTS.md — DTTS 로컬 한국어 음성합성 서비스 & 하이브리드 에이전트 가이드

## 1. 프로젝트 기술 스택 & 환경

- **제품**: 로컬에서 실행되는 한국어 오디오 스토리 편집기와 개인 음성 등록·합성 서비스
- **웹**: Nuxt 4.5 + Vue 3.5 + TypeScript + Pinia 4
- **스타일링**: Tailwind CSS 4, 기존 `studio` 디자인 토큰과 컴포넌트 스타일 유지
- **빠른 생성**: 브라우저 ONNX Runtime Web 기반 Supertonic 3
- **PC 고품질**: FastAPI + GPT-SoVITS API V2/V2Pro, 기존 V4 호환 + PyTorch/CUDA
- **런타임**: Windows PowerShell, Python 3.10, Node.js/npm, 로컬 NVIDIA GPU
- **패키지 매니저**: 웹은 npm, AI API는 프로젝트 `.venv`, GPT-SoVITS는 전용 Conda 환경

### 주요 디렉터리

- `apps/web/`: Nuxt 편집기, Pinia Store, Nitro 서버 API
- `services/ai/`: FastAPI, TTS 어댑터, 발음·무음 복구, 개인 음성 학습
- `services/ai/prompts/`: 기본·사용자 음성 프로필과 감정별 참고 음성
- `scripts/`: 설치, 통합 실행, 진단 및 데이터 준비 도구
- `storage/`: 사용자 녹음, 생성 음원, 학습 가중치, 로그와 실행 상태
- `vendor/GPT-SoVITS/`: 외부 엔진 소스. 프로젝트 코드만으로 해결할 수 없을 때만 수정

### 주요 명령어

- 통합 실행: `.\scripts\dtts.ps1 start`
- 상태 확인: `.\scripts\dtts.ps1 status`
- 안전한 재시작: `.\scripts\dtts.ps1 restart`
- 안전한 종료: `.\scripts\dtts.ps1 stop`
- 웹 개발 서버: `Set-Location apps\web; npm run dev`
- 웹 테스트: `Set-Location apps\web; npm test`
- 웹 타입 검사: `Set-Location apps\web; npm run typecheck`
- 웹 빌드: `Set-Location apps\web; npm run build`
- AI 테스트: `.\.venv\Scripts\python.exe -m pytest services\ai\tests -q`
- AI 린트: `.\.venv\Scripts\python.exe -m ruff check services\ai\app services\ai\tests`

## 2. Task Delegation: Advisor, Worker 역할 분리

메인 오케스트레이터는 **Advisor**다. 요구사항, 설계, 위험 통제와 최종 검증을 책임지고,
독립적으로 구현 가능한 작업은 Worker 또는 subagent에 위임한다.

### Advisor가 담당하는 일

- 요청의 의도, 현재 동작, 완료 조건과 회귀 위험을 먼저 확인한다.
- 웹, Nitro API, FastAPI, GPT-SoVITS, 학습 파이프라인의 책임 경계를 정한다.
- Worker에게 관련 파일, 확인된 사실, 변경 범위, 완료 조건과 검증 명령을 전달한다.
- Worker의 보고가 아니라 실제 diff, 테스트, 빌드와 서비스 상태로 승인한다.
- 같은 파일이나 하나의 설계 결정에 의존하는 작업은 병렬 위임하지 않는다.
- 변경이 작고 명확하며 위임 비용이 더 크면 Advisor가 직접 수정할 수 있다.
- Worker를 사용할 수 없으면 동일한 조사·구현·검증 절차로 직접 수행한다.
- 요청되지 않은 리팩터링, 모델 교체, 데이터 마이그레이션은 수행하지 않는다.

### 작업 난이도별 라우팅 정책

- 음성 학습, 모델 가중치, 프로세스 관리, 파일 권한과 데이터 보존은 높은 추론·검증 수준을 우선한다.
- 단순 문구, 국소 UI와 스타일 수정은 품질을 만족하는 가장 빠르고 비용 효율적인 방식을 사용한다.
- 모델명이나 실행 플래그를 이 파일에 고정하지 않고 현재 도구의 가용 설정을 따른다.
- 서로 독립적인 조사·테스트는 병렬화할 수 있지만 같은 GPU 추론은 동시에 실행하지 않는다.

## 3. Core Coding Rules

- **Think Before Coding**: 관련 파일과 실제 로그를 먼저 읽고, 추측과 확인된 사실을 구분한다.
- **Simplicity First**: 요청에 필요 없는 계층, 의존성, 설정과 추상화를 추가하지 않는다.
- **Surgical Changes**: 기존 구조와 관례를 유지하고 관련 없는 사용자 변경을 덮어쓰지 않는다.
- **Goal-Driven Execution**: 수정 전에 완료 조건을 정하고 테스트·빌드·상태 확인까지 마친다.
- 새 인라인 주석, Docstring, 사용자·운영자 오류 메시지는 명확한 한국어로 작성한다.

### 웹과 API 경계

- 새 Vue 컴포넌트는 `<script setup lang="ts">`와 Composition API를 사용한다.
- 상태와 비동기 작업은 기존 Pinia Store 책임을 유지하며 컴포넌트에 중복 구현하지 않는다.
- 데이터 호출은 `$fetch`/`useFetch`를 우선하고 기존 Nitro 프록시 경계를 우회하지 않는다.
- `~/`, `@/`, `~~/` 별칭을 우선하되 인접 모듈은 기존 상대 경로 관례를 따른다.
- 브라우저 빠른 생성과 PC 고품질 생성의 타입·캐시·오류 상태를 혼합하지 않는다.

### FastAPI와 음성 처리 경계

- FastAPI 요청 모델과 응답 모델은 Pydantic 타입으로 명시하고 웹 공유 타입과 함께 갱신한다.
- GPT-SoVITS HTTP 세부사항은 `services/ai/app/tts/engine.py` 어댑터 안에 유지한다.
- WAV 처리 시 PCM 인코딩, 채널 수, 샘플레이트, 무음, 길이와 피크를 검증한다.
- 합성 로직이 바뀌면 브라우저·Nitro TTS 캐시 버전을 검토하여 오래된 음성이 재사용되지 않게 한다.
- 개인 음성은 입력 정제 → 발음 대조 → 학습 → 시험 합성 검증을 통과해야 목록에 노출한다.
- 품질 검증을 우회하거나 실패 모델을 `ready`로 표시하는 임시 처리는 금지한다.
- 기본 음성 V2, 사용자 zero-shot 음성 V2Pro, 기존 V4 음성의 모델 전환 및 단일 GPU 추론 잠금을 보존한다.
- UTF-8 실행 환경(`PYTHONUTF8`, `PYTHONIOENCODING`)과 Windows 경로 처리를 깨뜨리지 않는다.

### 데이터와 외부 엔진 안전 규칙

- `storage/voice-training/`, 사용자 녹음, 개인 가중치와 생성 음원은 사용자 데이터다.
- 명시적 요청 없이 사용자 데이터, 음성 프로필, 모델 파일을 삭제·이동·덮어쓰지 않는다.
- 불량 모델은 삭제보다 `quality_verified: false` 격리를 우선하고 복구 가능성을 보존한다.
- 포트 프로세스를 임의로 강제 종료하지 말고 `scripts/dtts.ps1`의 PID 검증 흐름을 사용한다.
- 음성 복제 기능은 본인 음성 또는 명시적 이용 권한 확인 절차를 유지한다.

## 4. 작업, 테스트 및 배포 원칙

**우선순위: 사용자 데이터 안전 > 정확성 > 검증 > 최소 변경 > 명확성 > 유지보수성**

- Python 로직 변경은 관련 단위 테스트를 추가하고 전체 AI 테스트를 실행한다.
- Vue, Store, 공유 타입, Nitro API 변경은 `npm test`, `npm run typecheck`, `npm run build`로 검증한다.
- 음성 품질 변경은 파일 존재만 확인하지 말고 재생 시간, 무음, 음량과 발음 결과를 검증한다.
- 학습 흐름 변경은 recording/validation/training/ready/failed 상태 전이를 모두 확인한다.
- 서비스 코드 변경 후 프로덕션 빌드와 `.\scripts\dtts.ps1 restart`가 필요한지 판단한다.
- 실행 완료는 3000, 8001, 9880 포트와 PC 고품질 합성 준비 상태로 확인한다.
- 실패 시 `storage/logs/`와 해당 학습 세션의 `training.log`, `session.json`을 먼저 확인한다.
- 현재 저장소에는 Git 메타데이터가 없으므로 커밋·푸시·배포를 가정하지 않는다.
- 원격 저장소나 배포 대상이 추가되면 사용자 요청과 해당 배포 절차를 확인한 뒤 반영한다.
- 공개·상업 배포 전 사용 모델·외부 엔진 및 등록 음원의 이용 조건과 동의 범위를 재검토한다.

## 5. Bounded Autonomy & Root Instructions

### Must Follow

- 사용자 데이터 보존, 음성 권리 확인, 품질 게이트와 안전한 프로세스 관리
- 웹 공유 타입과 FastAPI 계약의 일치
- 기존 모드별 엔진 경계, GPU 직렬화와 캐시 무효화 규칙
- 관련 테스트·타입 검사·빌드·서비스 상태 검증

### May Adapt

- 함수 분리, 내부 검증 순서, UI 상태 표현과 테스트 픽스처 구조
- 단일 사용처 추상화를 만들지 않는 범위의 파일 내부 리팩터링

### Must Ask First

- 개인 녹음·모델·생성 음원의 삭제 또는 대량 변환
- GPT-SoVITS 버전·사전학습 모델 교체, 학습 방식의 근본 변경
- 외부 업로드, 클라우드 연동, 계정·과금·배포 환경 추가
- 호환성을 깨는 API 변경이나 기존 사용자 세션 마이그레이션

- 이 루트 파일에는 항상 필요한 규칙만 둔다.
- 장시간 학습 실험, 릴리스, E2E, 데이터 마이그레이션 절차는 별도 Skill이나 문서로 분리한다.
