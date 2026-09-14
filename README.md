# DTTS Studio

DTTS는 **로컬에서 실행하는 한국어 TTS 편집기**입니다.

문장 블록마다 목소리, 지원 감정, 속도, 블록 뒤 간격과 볼륨을 조절하고 문장별 또는 전체 음원을 생성할 수 있습니다.

현재 두 가지 생성 경로를 제공합니다.

- **빠른 생성**: 브라우저에서 Supertonic 3 ONNX 실행
- **PC 고품질**: 로컬 FastAPI와 GPT-SoVITS 실행

호환되는 PC에서는 **Chatterbox Multilingual V3**를 선택 설치해 추가 음성 및 개인 음성 경로에 사용할 수 있습니다.

> 문서 전체 구조와 현재 구현 기준은 [`docs/README.md`](docs/README.md), [`docs/current-state.md`](docs/current-state.md)를 참고하세요.

## 현재 구현된 기능

- 여러 오디오 프로젝트 생성·전환 및 브라우저 자동 저장
- 여러 줄 붙여넣기 시 줄마다 문장 블록 자동 생성
- `Ctrl+Shift+V`로 여러 줄을 현재 블록 하나에 붙여넣기
- 문장별 목소리, 지원 감정, 속도, 블록 뒤 간격, 볼륨 설정
- 문장별 재생·일시정지·탐색·다운로드
- 전체 재생·탐색 및 하단 고정 플레이어
- 전체 WAV 다운로드 및 문장별 WAV ZIP 다운로드
- 한국어 문장 안의 영단어와 AI, TTS, GPU 같은 기술 약어 발음 정규화
- 조기 종료, 비정상 장시간 무음, 과도한 시작 무음 자동 복구
- 본인 또는 사용 허가를 받은 참조 음성의 녹음·WAV 업로드·로컬 등록·삭제
- 개인 음성 품질 검사와 사용자 승인 게이트

## 생성 모드

### 빠른 생성

- Supertonic 3 ONNX 모델을 사용자 브라우저에서 실행합니다.
- 최초 사용 시 모델을 내려받고 이후 브라우저 캐시를 사용합니다.
- 현재 DTTS Original Voice **8종**을 제공합니다.
- 감정 표현은 일반(`normal`)만 지원합니다.
- 입력 문장은 합성 과정에서 외부 DTTS 서버로 전송되지 않습니다. 모델 파일만 공식 배포처에서 받습니다.

현재 빠른 생성 기본 음성:

- 아리
- 서아
- 유나
- 지아
- 민준
- 지훈
- 도윤
- 하람

### PC 고품질

- 로컬 FastAPI가 로컬 GPT-SoVITS 엔진에 요청합니다.
- 위 DTTS Original Voice 8종을 GPT-SoVITS 기본 캐릭터로 사용합니다.
- 기본 캐릭터는 일반·기쁨·슬픔·화남 4개 감정 프로필을 사용합니다.
- 기본 캐릭터는 GPT-SoVITS V2 계열, 신규 사용자 등록 음성은 V2Pro 계열을 사용하며 기존 V4 프로필도 호환합니다.
- 6GB급 GPU 환경에서는 안정성을 위해 GPU 작업을 직렬화합니다.

### Chatterbox Multilingual V3

Chatterbox V3는 기본 설치에 포함하지 않는 **선택 설치 엔진**입니다.

- 설정 화면에서 GPU와 저장 공간 조건을 확인한 뒤 설치할 수 있습니다.
- GPT-SoVITS와 동시에 GPU 추론하지 않고 엔진 전환 구조를 사용합니다.
- 현재 `태오`는 Chatterbox V3 기반 PC 고품질 전용 기본 프로필입니다.
- 호환 환경에서는 개인 음성 등록에도 Chatterbox V3 경로를 사용할 수 있습니다.

따라서 PC 고품질 음성 목록은 설치된 선택 엔진과 승인된 사용자 음성에 따라 달라질 수 있습니다.

## 내 목소리 등록

설정의 **내 목소리 등록**은 여러 안내 문장을 녹음한 뒤 품질 검사를 거쳐 개인 음성을 만드는 흐름입니다.

기본 흐름:

1. 편집기에서 구분할 목소리 이름 입력
2. 화면에 표시되는 안내 문장 4개를 각각 녹음
3. 앞뒤 무음을 제외한 실제 발화 길이 확인
4. 발화 내용·녹음 품질·화자 일관성 검사
5. 여러 참고음과 시드로 시험 합성
6. 발음·첫말·끝말·화자 유사도 검사
7. 사용자가 시험 음성을 직접 듣고 승인
8. 승인한 목소리만 편집기 목록에 노출

개인 등록 음성은 본인 음성 또는 명시적으로 이용 권한을 가진 음성만 사용할 수 있습니다.

녹음과 검사 결과는 외부 DTTS 서버로 올리지 않고 로컬에 저장합니다.

주요 위치:

```text
storage/voice-training/
services/ai/prompts/voices/custom-*/
```

### 짧은 WAV 빠른 등록

기존 빠른 등록 방식도 보조 옵션으로 유지합니다.

- 3~10초 직접 녹음 또는 16-bit PCM 모노 WAV
- 정확한 대본 필요
- 지원 샘플레이트 16~48kHz
- 업로드 파일 10MB 이하
- V2Pro zero-shot 경로 사용

이 방식은 안내 녹음 기반 등록보다 품질 검사가 단순하므로 실제 음색 유사도가 낮을 수 있습니다.

## 편집 방법

| 동작 | 결과 |
| --- | --- |
| Enter | 커서 위치에서 현재 블록을 나누고 다음 블록 생성 |
| Shift+Enter | 현재 블록 안에서 줄바꿈 |
| Ctrl+V | 여러 줄을 붙여넣으면 비어 있지 않은 줄마다 블록 생성 |
| Ctrl+Shift+V | 여러 줄과 줄바꿈을 현재 블록 하나에 유지 |

한 블록은 최대 500자입니다.

PC 고품질에서는 실제 문장부호를 기준으로 문장을 나눠 합성하며, 긴 문장은 어절 경계에서 추가 분할합니다. 블록 안의 단순 줄바꿈은 합성 시 공백으로 연결됩니다.

### 블록 뒤

`블록 뒤`는 현재 블록이 끝난 뒤 다음 블록이 시작되기 전까지 넣는 무음입니다.

- 한 블록만 재생하면 차이가 들리지 않습니다.
- 한 블록 안의 문장부호 간격에는 적용하지 않습니다.
- 마지막 블록 뒤에는 추가하지 않습니다.

두 개 이상의 블록을 만든 뒤 전체 재생으로 확인하는 것이 가장 정확합니다.

## 설치

### 요구 사항

- Windows 10/11 PowerShell
- Python 3.10
- Node.js 20 이상
- NVIDIA GPU 및 PC 고품질용 CUDA 환경
- GPT-SoVITS 모델 저장 공간

Python 3.10이 없다면 설치합니다.

```powershell
winget install --exact --id Python.Python.3.10
```

프로젝트 루트에서 AI 환경을 준비합니다.

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\setup-ai.ps1
.\scripts\setup-gpt-sovits.ps1
.\scripts\install-gpt-sovits-korean.ps1
```

웹 의존성을 최초 한 번 설치합니다.

```powershell
Set-Location .\apps\web
npm install
Set-Location ..\..
```

대용량 모델과 `vendor/` 외부 엔진 소스는 GitHub 저장소에 직접 포함하지 않습니다. 설치 스크립트가 필요한 외부 엔진과 모델을 준비합니다.

## 통합 실행

프로젝트 루트에서 다음 명령으로 GPT-SoVITS, AI API, 빌드된 Nuxt 웹 서버를 실행합니다.

```powershell
.\scripts\dtts.ps1 start
```

브라우저:

```text
http://127.0.0.1:3000
```

지원 명령:

```powershell
.\scripts\dtts.ps1 status
.\scripts\dtts.ps1 stop
.\scripts\dtts.ps1 restart
```

통합 실행기는 자신이 시작한 프로세스만 기록하고 종료합니다. 사용자가 별도 터미널에서 직접 실행한 프로세스를 임의로 종료하지 않습니다.

로그와 상태 파일:

```text
storage/logs/
storage/run/dtts-processes.json
```

### 개별 실행

개발 또는 문제 확인이 필요하면 각각 실행할 수 있습니다.

```powershell
.\scripts\run-gpt-sovits.ps1  # 127.0.0.1:9880
.\scripts\run-ai.ps1          # 127.0.0.1:8001
.\scripts\run-web.ps1         # 127.0.0.1:3000
```

`run-web.ps1`은 개발용이며 일반 사용에는 통합 실행기를 권장합니다.

## 상태 확인

```powershell
Invoke-RestMethod http://127.0.0.1:8001/health
Invoke-RestMethod http://127.0.0.1:8001/api/system
Invoke-RestMethod http://127.0.0.1:8001/api/system/chatterbox
Invoke-RestMethod http://127.0.0.1:8001/api/tts/status
Invoke-RestMethod http://127.0.0.1:8001/api/voices
```

`/api/tts/status`의 `ready`가 `true`이면 PC 고품질 합성을 사용할 수 있습니다.

## API

아래는 자주 사용하는 핵심 API입니다. 개인 음성 학습 세션 등 세부 엔드포인트는 실제 FastAPI/Nitro 라우트를 기준으로 합니다.

### FastAPI

```text
GET    /health
GET    /api/system
GET    /api/system/chatterbox
POST   /api/system/chatterbox/install
GET    /api/voices
POST   /api/voices/custom
PATCH  /api/voices/custom/{voice_id}
DELETE /api/voices/custom/{voice_id}
GET    /api/tts/status
POST   /api/tts
```

### Nuxt 서버 API

```text
GET    /api/voices
GET    /api/engine-status
GET    /api/optional-engines/chatterbox
POST   /api/optional-engines/chatterbox/install
GET    /api/pronunciation-dictionary
GET    /api/third-party-licenses
POST   /api/audio/sentence
POST   /api/audio/sentence-download
POST   /api/audio/render
POST   /api/audio/sentences
GET    /api/voice-training/sessions
POST   /api/voice-training/sessions
```

`apps/web/server/api/` 아래의 파일 구조가 Nuxt 서버 API의 실제 기준입니다.

## 자주 발생하는 문제

### 서비스가 꺼졌거나 연결할 수 없음

```powershell
.\scripts\dtts.ps1 status
.\scripts\dtts.ps1 start
```

문제가 계속되면 `storage/logs/`의 최신 오류 로그와 3000, 8001, 9880 포트 사용 상태를 확인합니다.

### GPT-SoVITS에서 cp949 또는 UnicodeEncodeError 발생

제공된 실행 스크립트는 UTF-8 실행 환경을 설정합니다. 예전에 직접 실행한 GPT-SoVITS가 있다면 종료한 뒤 제공된 스크립트로 다시 시작합니다.

### 첫 음절·끝 문장이 누락되거나 중간에 긴 무음이 발생

AI API는 지나치게 짧은 결과, 비정상 내부 무음, 과도한 시작 무음 등을 검사하고 필요한 경우 재생성 또는 보정합니다.

문제가 반복되면 목소리, 감정, 속도, 입력 문장을 함께 기록해 재현합니다.

### 빠른 생성이 PC 고품질보다 기계적으로 들림

빠른 생성은 브라우저에서 빠르게 실행하는 경량 경로입니다. 감정과 섬세한 억양이 필요한 최종 음성에는 PC 고품질을 사용합니다.

### 수정 전 음성이 계속 재생됨

페이지를 `Ctrl+F5`로 새로고침한 뒤 다시 생성합니다. 문장 또는 합성 설정이 바뀌면 관련 캐시가 무효화됩니다.

## 테스트

AI API:

```powershell
.\.venv\Scripts\python.exe -m pytest services\ai\tests -q
.\.venv\Scripts\python.exe -m ruff check services\ai\app services\ai\tests
```

웹:

```powershell
Set-Location .\apps\web
npm test
npm run typecheck
npm run build
```

## 데이터와 이용 권리

빠른 생성의 기본 캐릭터는 Supertonic 3를 기반으로 제작한 DTTS Original Voice입니다. PC 고품질에서는 같은 8개 캐릭터 구성을 로컬 참고 음성으로 사용합니다.

자기 목소리나 새로운 성우 음원을 등록할 때는 당사자의 명시적 동의와 허용된 이용 범위를 확인해야 합니다.

공개·상업 배포 전에는 사용 모델, 외부 엔진, 등록 음원, 생성물의 이용 조건을 다시 확인해야 합니다.

라이선스 관련 기준 문서:

- [`THIRD_PARTY_NOTICES.txt`](THIRD_PARTY_NOTICES.txt)
- [`docs/third-party-license-audit.md`](docs/third-party-license-audit.md)
- [`docs/original-voice-license-note.md`](docs/original-voice-license-note.md)

## 프로젝트 구조

```text
DTTS/
├─ apps/web/                 Nuxt 4 편집기, 브라우저 빠른 생성, Nitro API
├─ services/ai/              FastAPI와 TTS 처리
├─ services/ai/prompts/      기본·사용자 음성 프로필과 참고 음성
├─ services/ai/config/       음성·검증·실험 설정
├─ scripts/                  설치, 실행, 진단 도구
├─ storage/audio/            생성·병합 오디오
├─ storage/voice-training/   개인 음성 등록 세션과 산출물
├─ storage/logs/             서비스 로그
├─ storage/run/              통합 실행기 상태
├─ docs/                     현재 상태, 설계, 감사, 계획 문서
└─ vendor/                   설치 과정에서 내려받는 외부 엔진 소스
```

## 문서 안내

- 현재 구현 기준: [`docs/current-state.md`](docs/current-state.md)
- 문서 전체 지도: [`docs/README.md`](docs/README.md)
- 개발·검증 규칙: [`AGENTS.md`](AGENTS.md)
- Original Voice 제작 기록: [`docs/dtts-original-voices-spec.md`](docs/dtts-original-voices-spec.md)
- 라이선스 감사: [`docs/third-party-license-audit.md`](docs/third-party-license-audit.md)
- 장기 제품 계획: [`docs/monetization-and-mobile-plan.md`](docs/monetization-and-mobile-plan.md)

계획 문서의 모바일, Pro, Credits, Cloud Voice, Community Voice Library 등은 현재 구현 기능이 아니라 향후 검토 항목입니다.

## 다음 단계

향후 작업은 README에 고정된 로드맵으로 관리하기보다 별도 계획 문서와 실제 이슈/작업 기록에서 관리합니다. README는 **현재 사용 가능한 기능과 설치·운영 방법**을 기준으로 유지합니다.
