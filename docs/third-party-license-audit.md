# DTTS 외부 모델·데이터·런타임 라이선스 감사

감사일: 2026-08-29
기준: 현재 로컬 런타임, 웹 production build, 선택 설치 스크립트와 실제 모델 경로

이 문서는 Setup 제작 전 기술 감사 기록이며 법률 자문이 아니다. 사용자에게 제공할 최종
고지는 루트 `THIRD_PARTY_NOTICES.txt`, 원문은 `licenses/`를 기준으로 한다.

## 배포 경계별 결론

| 대상 | 현재 사용·배포 형태 | 확인된 라이선스 | Setup 처리 |
|---|---|---|---|
| Supertonic 3 모델 | 브라우저가 공식 HF 고정 revision에서 ONNX 다운로드 | BigScience OpenRAIL-M | 전문, 사용 제한, 변경 고지 포함 |
| DTTS Original Voice style JSON | Supertonic preset style 혼합·변형 8명×4감정, 앱에 직접 포함 | 보수적으로 Model Derivative/수정 자료 취급 | OpenRAIL-M 조건 전달 및 변경 표시 |
| Supertonic SDK/브라우저 포트 | upstream 보조 코드 기반 | MIT | MIT 전문 포함 |
| KRDict 생성 발음 데이터 | `krdict-generated.json` 직접 포함 | CC BY-SA 2.0 KR | 출처·가공·라이선스 URI 포함 |
| GPT-SoVITS 소스 | `vendor/GPT-SoVITS`, PC 고품질 엔진 | MIT | MIT 전문 포함 |
| GPT-SoVITS pretrained 묶음 | V2/V2Pro/V4 및 개인음성 학습 기반 가중치 | 배포처 표시는 MIT, 내부 기반 모델 별도 | 최종 weight manifest별 재검증 |
| Chatterbox V3 | 사용자 선택 설치 시 소스·모델 다운로드 | MIT | 선택 설치에도 고지 접근 가능하게 유지 |
| Perth | Chatterbox 출력 워터마커 | MIT | MIT 전문 포함 |
| ONNX Runtime Web | WASM/JS 번들 직접 배포 | MIT + upstream ThirdPartyNotices | 두 파일 모두 Setup에 포함 |
| 웹/Python 런타임 | 빌드 또는 환경에 포함 | MIT/BSD/Apache/ISC 등 | Setup freeze 시 자동 SBOM/notice 생성 |
| OpenVoice | 개발 vendor 폴더만 존재, 현재 런타임 미참조 | MIT | Setup에서 제외 |
| AI Hub/NIA/KSS | 현재 제품 경로 미사용 | 해당 데이터별 조건 | Setup에서 제외 |

## Supertonic 상세

- 모델: `Supertone/supertonic-3`
- 고정 revision: `724fb5abbf5502583fb520898d45929e62f02c0b`
- 빠른 생성은 모델 자체를 Setup에 번들하지 않고 공식 Hugging Face에서 최초 사용 시
  다운로드한다.
- `apps/web/public/dtts-original-voices/v1/styles/`의 32개 style JSON은 synthetic preset
  style을 혼합·변형한 실제 배포 자산이다.
- OpenRAIL-M은 모델/파생 모델의 원격 제공도 Distribution에 포함하고, 라이선스 사본,
  사용 제한 전달, 변경 파일 표시와 귀속 유지 조건을 둔다. style JSON의 법적 분류가
  명시적으로 확정되지 않았으므로 현재는 파생 모델로 보는 보수적 배포안을 채택했다.
- 앱/약관에는 Attachment A의 사용 제한을 사용자가 확인할 수 있는 링크가 필요하다.

## KRDict 상세

Setup에는 런타임이 실제 읽는 `krdict-generated.json`만 포함한다. 개발 검토용
`krdict-review-required.json`은 기본 Setup에서 제외한다. 고지에는 국립국어원과
한국어기초사전 출처, CC BY-SA 2.0 KR, 발음 필드 선별, 자동 안전성 분류, 장음 기호
보존·정규화와 `selected_reading` 생성 사실을 표시했다. API 원본과 멀티미디어는 배포하지
않는다.

공식 정책은 별도 표시 없는 자료를 CC BY-SA 2.0 KR로 제공하지만 소리·발음 등
멀티미디어에는 개별 조건을 적용한다고 적고 있다. 이번 산출물은 음원 파일이 아닌 Open API
텍스트 발음 필드를 사용한다. 공개·상업 배포 전 국립국어원에 이 텍스트 필드의 범위를
확인하는 것을 해제 조건으로 유지한다.

## GPT-SoVITS와 기반 모델

코드 MIT 전문은 로컬 `vendor/GPT-SoVITS/LICENSE`와 공식 revision을 대조했다. 현재 DTTS는
GPT-SoVITS 자체 pretrained V2/V2Pro/V4 외에 다음 기반 모델을 직접 보유·사용한다.

- `hfl/chinese-roberta-wwm-ext-large`: Apache-2.0
- `TencentGameMate/chinese-hubert-base`: MIT
- GPT-SoVITS pretrained bundle: 현재 공식 배포처 표시는 MIT
- speaker verification, vocoder 등 추가 weight: Setup에 포함할 정확한 파일 목록을 freeze한
  뒤 원별 모델 카드와 해시를 다시 연결해야 함

따라서 `GPT_SOVITS_LICENSE.txt` 하나만으로 전체 pretrained 폴더 감사가 끝난 것으로
간주하면 안 된다.

## 라이브러리 감사

웹 직접 의존성은 ONNX Runtime Web 1.27.0, Vue 3.5.41, Nuxt 4.5.2, Pinia 4.0.3,
Tailwind CSS 4.3.3, Phosphor Icons Vue 2.2.1이다. ONNX Runtime WASM은 upstream의 대형
`ThirdPartyNotices.txt`도 함께 배포해야 한다.

Python 직접 런타임은 FastAPI, Uvicorn, Pydantic, HTTPX, g2pk2다. 선택 Chatterbox 환경은
PyTorch, TorchAudio, Transformers, Diffusers, Perth, S3Tokenizer, NumPy, Librosa 등과
네이티브 바이너리를 포함한다. Setup이 환경을 내장하는 방식이면 설치된 dist-info의
`License-Expression`, `LICENSE`, `NOTICE`와 네이티브 번들 고지를 자동 수집해야 한다.

## 앱 내 표시 권장안

`설정 → 오픈소스 및 데이터 라이선스` 화면을 두는 것이 필요하다. OpenRAIL-M 사용 제한과
KRDict 출처는 설치 폴더 안의 텍스트 파일만으로는 사용자가 합리적으로 찾기 어렵다.

최소 화면 구성:

1. Supertonic 3 / DTTS Original Voice: 제공자, OpenRAIL-M, custom style 변경 사실,
   사용 제한과 전문 열기
2. 한국어기초사전: 국립국어원 출처, CC BY-SA 2.0 KR, 가공 내용, 원문 링크
3. GPT-SoVITS / Chatterbox / Perth: 제공자, 버전·revision, 라이선스 전문 열기
4. 오픈소스 런타임: Setup에서 생성한 전체 dependency notice 열기
5. 앱 버전과 고지 생성일

이번 작업에서는 화면을 구현하지 않았다. Setup 제작 시 텍스트 파일을 앱 설치 디렉터리에
복사하고, 화면은 그 파일의 bundled read-only 사본을 표시하거나 로컬 파일을 여는 방식이
가장 단순하다.

## Setup 배포 게이트

- `THIRD_PARTY_NOTICES.txt`와 `licenses/` 전체 포함
- ONNX Runtime 1.27.0 `ThirdPartyNotices.txt` 원문 포함
- 실제 Setup 파일 manifest/SBOM 생성 후 npm·Python·Conda 전체 license scan
- GPT-SoVITS pretrained weight별 출처·license·hash 표 작성
- OpenRAIL-M Attachment A를 Setup 약관 및 앱 화면에서 접근 가능하게 제공
- KRDict 텍스트 발음 필드 적용 범위 확인
- 개발 전용 `storage/`, 검토 사전, OpenVoice, AI Hub/NIA/KSS 제외 확인
