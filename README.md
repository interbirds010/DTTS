# DTTS Studio

DTTS는 문장 블록마다 목소리, 감정, 속도, 블록 뒤 간격과 볼륨을 조절하는 로컬 한국어 TTS 편집기입니다.

브라우저에서 바로 실행하는 **빠른 생성(Supertonic 3)**과 로컬 GPU를 사용하는 **PC 고품질(GPT-SoVITS)** 두 모드를 제공합니다. 호환되는 PC에서는 개인 음색 강화를 위한 Chatterbox Multilingual V3를 추가로 선택 설치할 수 있습니다.

## 현재 구현된 기능

- 여러 오디오 프로젝트 생성·전환 및 브라우저 자동 저장
- 여러 줄 붙여넣기 시 줄마다 문장 블록 자동 생성
- Ctrl+Shift+V로 여러 줄을 현재 블록 하나에 붙여넣기
- 문장별 목소리, 지원되는 감정, 속도, 블록 뒤 간격과 볼륨 설정
- 속도·블록 뒤·볼륨의 슬라이더 및 좌우 미세 조절 버튼
- 문장별 재생·일시정지·탐색·다운로드
- 전체 재생·탐색 및 화면 하단 고정 플레이어
- 전체 WAV 다운로드 및 문장별 WAV ZIP 다운로드
- 한국어 안의 영단어와 AI, TTS, GPU 같은 기술 약어 발음 정규화
- 조기 종료, 비정상 장시간 무음 및 과도한 시작 무음 자동 복구
- 본인 또는 사용 허가를 받은 참조 음성의 브라우저 녹음·WAV 업로드·로컬 등록·삭제

## 두 가지 생성 모드

### 빠른 생성

- Supertonic 3 ONNX 모델을 사용자 브라우저에서 실행합니다.
- 최초 사용 시 모델을 내려받고 이후 브라우저 캐시를 사용합니다.
- 10개의 고정 음색을 제공하며 빠른 초안 확인에 적합합니다.
- 감정 표현은 지원하지 않아 일반만 선택할 수 있습니다. 감정과 섬세한 말투 표현이 필요하면 PC 고품질의 기본 캐릭터를 사용합니다.
- 입력 문장은 합성 과정에서 외부 DTTS 서버로 전송되지 않습니다. 모델 파일만 Hugging Face에서 받습니다.

### PC 고품질

- 로컬 FastAPI가 로컬 GPT-SoVITS 엔진에 요청합니다.
- 아리, 민준, 서아, 유나, 하람, 지훈 6개 캐릭터를 제공합니다.
- 캐릭터별 일반·기쁨·슬픔·화남 참고음과 일반 음색 앵커를 사용합니다.
- GTX 1660 SUPER 6GB 환경에서는 안정성을 위해 단일 요청과 FP32 추론을 사용합니다.
- 기본 캐릭터는 GPT-SoVITS V2, 새 사용자 등록 목소리는 화자 임베딩을 반영하는 V2Pro를 사용하며 기존 V4 프로필도 그대로 재생할 수 있습니다.
- Chatterbox Multilingual V3는 기본 설치에 포함하지 않습니다. 설정 화면이 GPU와 저장 공간을 검사해 조건을 충족하는 PC에서만 선택 설치 버튼을 활성화합니다.

### 내 목소리 등록

설정의 **내 목소리 등록**은 약 30초 안내 녹음에서 여러 문장에 안정적인 구간을 자동으로 고릅니다. Chatterbox V3가 설치된 호환 PC에서는 Chatterbox 개인 목소리로, 그렇지 않으면 GPT-SoVITS V2Pro 제로샷 목소리로 등록합니다.

1. 편집기에서 구분할 목소리 이름
2. 화면에 표시되는 서로 다른 안내 문장 4개를 각각 4~15초로 녹음
3. 앞뒤 무음을 제외한 실제 발화가 24초 이상인지 확인한 뒤 개인 목소리 등록 시작

각 녹음은 등록 전에 다시 들을 수 있고, 잘못 읽은 문장만 다시 녹음할 수 있습니다. 서버는 앞뒤 무음을 제거하고 음량을 정규화하므로 조용히 기다린 시간은 녹음량에 포함되지 않습니다. 등록 전에는 음성 인식으로 안내문과 실제 발화를 대조하고, 녹음 품질과 화자 일관성을 검사합니다. 이후 여러 참고음과 시드로 시험 음성을 생성해 발음·첫말·끝말·화자 유사도를 모두 통과한 결과만 사용자 승인 단계로 보냅니다.

시험 음성을 직접 듣고 승인한 목소리만 PC 고품질 목록에 나타납니다. 개인 등록 목소리는 현재 일반 말투만 지원하며, 지원하지 않는 감정 버튼은 편집기에서 비활성 상태로 안내합니다. 녹음·검사 상태와 참고 음성은 외부 서버로 올리지 않고 `storage/voice-training/training-*`와 `services/ai/prompts/voices/custom-*`에 저장됩니다.

기존 **짧은 WAV로 빠르게 등록**도 접힌 보조 옵션으로 유지합니다. 이 방식은 3~10초 직접 녹음 또는 16-bit PCM 모노 WAV와 정확한 대본을 V2Pro 제로샷 참조로 사용합니다. 안내 녹음 방식의 다중 품질 검사를 거치지 않으므로 실제 음색 유사도가 낮을 수 있습니다. 파일 업로드의 지원 샘플레이트는 16~48kHz이며 크기는 10MB 이하여야 합니다.

## 편집 방법

| 동작 | 결과 |
| --- | --- |
| Enter | 커서 위치에서 현재 블록을 나누고 다음 블록 생성 |
| Shift+Enter | 현재 블록 안에서 줄바꿈 |
| Ctrl+V | 여러 줄을 붙여넣으면 비어 있지 않은 줄마다 블록 생성 |
| Ctrl+Shift+V | 여러 줄과 줄바꿈을 현재 블록 하나에 유지 |

한 블록은 최대 500자입니다. PC 고품질에서는 실제 문장부호를 기준으로 문장을 따로 합성하며, 65자를 넘는 긴 문장만 어절 경계에서 추가로 나눕니다. 블록 안의 단순 줄바꿈은 합성할 때 공백으로 연결됩니다.

### 블록 뒤

‘블록 뒤’는 마침표마다 적용되는 값이 아닙니다. **전체 재생 또는 전체 다운로드에서 현재 블록이 끝난 뒤 다음 블록이 시작되기 전까지의 무음**입니다.

- 문장 블록 하나만 재생하면 다음 블록을 이어서 재생하지 않으므로 차이가 들리지 않습니다.
- 한 블록 안에 문장이 여러 개 있어도 내부 마침표 간격은 TTS 엔진의 자연스러운 운율을 사용합니다.
- 마지막 블록의 값은 뒤에 이어질 블록이 없으므로 전체 음원에 추가하지 않습니다.

간격을 직접 비교하려면 두 개 이상의 블록을 만든 뒤 하단의 전체 재생 버튼을 사용하세요.

## 설치

### 요구 사항

- Windows 10/11 PowerShell
- Python 3.10
- Node.js 20 이상
- NVIDIA GPU 및 PC 고품질용 CUDA 환경
- 약 6GB 이상의 GPT-SoVITS 모델 저장 공간

PC 고품질 설치에는 기본 목소리용 V2, 사용자 목소리용 V2Pro와 화자 검사 모델이 함께 포함됩니다. Qwen3-TTS는 설치하지 않습니다.

Chatterbox V3 선택 설치는 NVIDIA GPU VRAM 5.5GB 이상과 프로젝트 드라이브 여유 공간 12GB 이상을 요구합니다. 예상 다운로드는 약 6~7GB이며, 설치 후에는 약 3.2GB의 V3 모델을 프로젝트 모델 캐시에 보관합니다. 6GB급 GPU에서는 GPT-SoVITS와 동시에 실행하지 않고 사용할 때 엔진을 전환합니다.

GitHub 저장소에는 대용량 모델과 `vendor/` 외부 엔진 소스를 포함하지 않습니다. Git for Windows가 PATH에 있으면 GPT-SoVITS 설치와 Chatterbox 선택 설치 과정에서 각각의 공식 저장소를 자동으로 내려받습니다. Chatterbox는 검증된 호환 commit으로 고정되며, `vendor/Chatterbox` 폴더가 이미 있지만 불완전한 경우에는 기존 파일을 보호하기 위해 자동 삭제하거나 덮어쓰지 않습니다.

Python 3.10이 없다면 설치합니다.

~~~powershell
winget install --exact --id Python.Python.3.10
~~~

프로젝트 루트에서 PowerShell 스크립트 실행을 허용하고 AI 환경을 준비합니다.

~~~powershell
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\setup-ai.ps1
.\scripts\setup-gpt-sovits.ps1
.\scripts\install-gpt-sovits-korean.ps1
~~~

웹 의존성을 최초 한 번 설치합니다.

~~~powershell
Set-Location .\apps\web
npm install
Set-Location ..\..
~~~

## 통합 실행

프로젝트 루트에서 다음 명령 하나로 GPT-SoVITS, AI API, 빌드된 Nuxt 프로덕션 웹 서버를 모두 시작하고 준비 상태를 확인합니다. 웹 소스가 마지막 빌드보다 새로우면 시작 전에 자동으로 다시 빌드합니다.

~~~powershell
.\scripts\dtts.ps1 start
~~~

브라우저에서 <http://127.0.0.1:3000>을 엽니다.

지원 명령:

~~~powershell
.\scripts\dtts.ps1 status   # 세 서비스와 PC 고품질 합성 준비 상태
.\scripts\dtts.ps1 stop     # 통합 실행기가 직접 시작한 프로세스만 종료
.\scripts\dtts.ps1 restart  # 통합 실행기가 시작한 프로세스를 안전하게 재시작
~~~

이미 해당 포트에서 서비스가 실행 중이면 중복으로 시작하지 않습니다. stop은 PID, 실행 파일과 명령행이 기록과 모두 일치하는 프로세스만 종료합니다. 별도 터미널에서 사용자가 직접 실행한 프로세스는 종료하지 않습니다.

실행 로그와 상태 파일:

~~~text
storage/logs/                     서비스별 표준 출력·오류 로그
storage/run/dtts-processes.json   통합 실행기가 시작한 프로세스 기록
~~~

### 개별 실행

문제 확인이나 웹 HMR 개발이 필요하면 기존 스크립트로 각 서비스를 별도 터미널에서 실행할 수 있습니다. `run-web.ps1`은 개발용이며 장시간 서비스 실행에는 통합 실행기를 사용합니다.

~~~powershell
.\scripts\run-gpt-sovits.ps1  # 127.0.0.1:9880
.\scripts\run-ai.ps1          # 127.0.0.1:8001
.\scripts\run-web.ps1         # 127.0.0.1:3000
~~~

## 상태 확인

~~~powershell
Invoke-RestMethod http://127.0.0.1:8001/health
Invoke-RestMethod http://127.0.0.1:8001/api/system
Invoke-RestMethod http://127.0.0.1:8001/api/system/chatterbox
Invoke-RestMethod http://127.0.0.1:8001/api/tts/status
Invoke-RestMethod http://127.0.0.1:8001/api/voices
~~~

/api/tts/status의 ready가 true이면 PC 고품질 합성을 사용할 수 있습니다.

## API

FastAPI:

~~~text
GET  /health
GET  /api/system
GET  /api/system/chatterbox
POST /api/system/chatterbox/install
GET  /api/voices
POST /api/voices/custom
PATCH /api/voices/custom/{voice_id}
DELETE /api/voices/custom/{voice_id}
GET  /api/tts/status
POST /api/tts
~~~

Nuxt 서버 API:

~~~text
GET  /api/voices
POST /api/voices/custom
PATCH /api/voices/custom/{voice_id}
DELETE /api/voices/custom/{voice_id}
GET  /api/engine-status
GET  /api/optional-engines/chatterbox
POST /api/optional-engines/chatterbox/install
POST /api/audio/sentence
POST /api/audio/sentence-download
POST /api/audio/render
POST /api/audio/sentences
~~~

## 자주 발생하는 문제

### 서비스가 꺼졌거나 연결할 수 없음

~~~powershell
.\scripts\dtts.ps1 status
.\scripts\dtts.ps1 start
~~~

준비 실패가 계속되면 storage/logs의 최신 *.err.log를 확인합니다. 다른 프로그램이 3000, 8001 또는 9880 포트를 사용 중이면 해당 프로세스를 먼저 확인해야 합니다.

### GPT-SoVITS에서 cp949 또는 UnicodeEncodeError 발생

통합 실행기와 run-gpt-sovits.ps1은 PYTHONUTF8=1, PYTHONIOENCODING=utf-8을 설정합니다. 예전에 직접 띄운 GPT-SoVITS가 있다면 종료한 뒤 제공된 스크립트로 다시 시작합니다.

### 첫 음절·끝 문장이 누락되거나 중간에 긴 무음이 발생

AI API는 입력 길이에 비해 지나치게 짧거나 2초를 넘는 내부 무음이 있는 결과를 자동 재생성합니다. 긴 시작 무음은 첫 음절 앞의 짧은 여유만 남기고 줄입니다. 문제가 반복되면 목소리, 감정, 속도와 정확한 문장을 기록해 재현합니다.

### 빠른 생성이 PC 고품질보다 기계적으로 들림

빠른 생성은 브라우저에서 빠르게 실행되는 고정 음색 경량 모델입니다. 감정과 섬세한 억양이 필요한 최종 음성에는 PC 고품질을 사용합니다.

### 수정 전 음성이 계속 재생됨

페이지를 Ctrl+F5로 새로고침한 뒤 다시 생성합니다. 설정이나 문장을 변경하면 해당 블록과 전체 음원 캐시는 자동으로 무효화됩니다.

## 테스트

AI API:

~~~powershell
.\.venv\Scripts\python.exe -m pytest services\ai\tests -q
.\.venv\Scripts\python.exe -m ruff check services\ai\app services\ai\tests
~~~

웹:

~~~powershell
Set-Location .\apps\web
npm test
npm run typecheck
npm run build
~~~

## 데이터와 이용 권리

빠른 생성의 기본 캐릭터는 Supertonic 3의 합성 프리셋을 바탕으로 제작한 DTTS Original Voice이며, PC 고품질에서도 같은 캐릭터 구성을 로컬 참고 음성으로 사용합니다. Original Voice의 제작 근거와 모델 라이선스는 `docs/original-voice-license-note.md`에 기록합니다.

자기 목소리나 새로운 성우 음원을 등록할 때는 당사자의 명시적 동의와 허용된 이용 범위를 확인해야 합니다. 등록 화면에서 권한 확인에 동의해야 하며, 등록 자료는 로컬에만 저장되고 같은 화면에서 삭제할 수 있습니다. 공개·상업 배포 전에는 Supertonic 3과 선택 설치 엔진의 라이선스, 등록 음원의 동의 범위와 생성물 이용 조건을 다시 확인해야 합니다. KSS는 CC BY-NC-SA 4.0이므로 상용 서비스 기본 음성으로 포함하지 않습니다.

## 프로젝트 구조

~~~text
DTTS/
├─ apps/web/                 Nuxt 4 편집기와 브라우저 빠른 생성
├─ services/ai/              FastAPI와 GPT-SoVITS 어댑터
├─ services/ai/prompts/      캐릭터·감정별 참고 음성
├─ scripts/                  설치, 개별 실행, 통합 실행 도구
├─ storage/audio/            생성·병합 오디오
├─ storage/voice-training/   1분 녹음, 단계별 학습 상태와 개인 가중치
├─ storage/logs/             서비스 실행 로그
└─ vendor/                   설치 과정에서 내려받는 외부 음성 엔진 소스
~~~

## 다음 단계

1. 빠른 생성과 PC 고품질의 실제 브라우저 회귀 테스트 자동화
2. 공개 웹과 사용자 PC companion 연결·보안 구조 확정
3. 마이크 입력 음량 표시와 녹음 구간 자르기 지원
4. 계정, 프로젝트 동기화와 선택적 오디오 업로드 정책 확정
5. 모바일 브라우저 호환성 검증
6. 도메인, HTTPS, 로그·오류 수집과 공개 배포 준비
