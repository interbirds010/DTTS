# AI Hub/NIA 데이터 정리 감사 보고서

감사 및 정리 일자: 2026-08-29

## 결론

현재 DTTS Original Voice 8명, 브라우저 Supertonic 빠른 생성, GPT-SoVITS/Chatterbox
PC 고품질 생성, 개인 음성, 프로젝트 저장·복원은 루트의 AI Hub/NIA 원본 데이터를
참조하지 않는다. 코드·설정·manifest·등록 reference WAV와 실행 중 프로세스를 교차 확인한
후, 미사용이 확정된 다음 네 대상을 삭제했다.

| 삭제 대상 | 삭제 전 크기 | 내용 |
| --- | ---: | --- |
| `133.감성 및 발화 스타일 동시 고려 음성합성 데이터/` | 3,249,863,505 B | 원천·라벨 ZIP 10개. 내부 원천 WAV 10,732개와 라벨 JSON 224개 |
| `감정 음성합성 데이터셋/` | 4,248,261,354 B | `감정_음성_데이터셋.zip`. 내부 `acriil_*` RAW/TXT와 WAV 원본 |
| `New_Sample.zip` | 406,831,273 B | AI Hub 샘플 WAV/JSON 각 1,994개 |
| `Sample.zip` | 123,121,197 B | 133 데이터 형식의 샘플 WAV 350개와 JSON 7개 |

삭제 합계는 8,028,077,329바이트(8.028 GB, 7.477 GiB), 루트에 저장된 압축 파일
13개다. 삭제 전후 C 드라이브 여유 공간은 410,847,567,872바이트에서
418,880,176,128바이트로 증가했다. 파일시스템 측정 증가는 약 8.033 GB다.

## 참조 감사

- 현재 제품 코드·설정·prompt JSON에서 네 삭제 대상의 이름이나 절대경로 참조: 0건
- `acriil_*`, 과거 AI Hub 음원 식별자, `TS_*`/`TL_*` 파일 참조: 제품 경로 0건
- 현재 Original Voice 8명의 `source_ids`: 모두 `dtts-original:*`
- Original Voice 제작 manifest: `ai_hub_audio_used: false`, `personal_voice_used: false`
- Original Voice generator: `supertonic-3`
- PC 고품질 런타임 reference: `services/ai/prompts/voices/<voice>/<emotion>/reference.wav`
- 빠른 생성 런타임 자산: `apps/web/public/dtts-original-voices/v1`의 32개 style JSON
- 개인 음성: `storage/voice-training`과 `services/ai/prompts/voices/custom-*`
- 프로젝트 저장·복원: 브라우저 로컬 workspace와 `storage/audio`; AI Hub 경로 없음

Git 과거 이력에는 예전 AI Hub import 스크립트와 prompt 메타데이터 텍스트가 남아 있으나,
현재 워크트리나 제품 실행 경로에는 없고 원본 WAV/ZIP도 Git 객체에 없다. 이력 재작성은
이번 데이터 정리 범위에서 제외했다.

## 유지한 자산

| 유지 대상 | 이유 |
| --- | --- |
| `services/ai/prompts/voices/{nari,nseoa,nyuna,njia,nminjun,njihoon,ndoyoon,nharam}` | GPT-SoVITS PC 고품질이 직접 사용하는 32개 reference WAV와 설정 |
| `apps/web/public/dtts-original-voices/v1` | 브라우저 빠른 생성용 8명 × 4감정 Supertonic style 자산 |
| `storage/original-voices` | AI Hub 파생물이 아닌 Supertonic 제작·검증·provenance 기록 |
| `storage/voice-training`, `custom-*` | 사용자 녹음, 개인 음성 reference, 학습 모델과 복구 자료 |
| `storage/models/chatterbox`, `vendor/GPT-SoVITS` | 현재 합성 엔진과 사전학습 모델 |
| `scripts/stabilize-emotion-prompts.py` | 현재 자동 실행되지 않는 과거 수동 도구이며 데이터 삭제 범위 밖이어서 보존 |
| `.gitignore`의 두 데이터 폴더 규칙 | 같은 대용량 원본의 향후 오커밋 방지 |
| AI Hub 미사용 원칙을 기록한 문서 | Original Voice의 출처 분리와 재유입 방지 근거 |

## 삭제 후 검증

- Original Voice reference WAV 32개: 존재·WAV 형식·provenance SHA-256 일치
- 빠른 생성 style JSON 32개: manifest byte 크기와 SHA-256 일치
- 빠른 생성 8명: 브라우저에서 각 3~4초 오디오 생성, 오류 0건
- PC 고품질 8명: 웹 API를 통한 실제 합성 성공, 8개 WAV 모두 비무음
- 개인 음성: 승인된 Chatterbox zero-shot 음성 실제 합성 성공
- 엔진 복귀: 개인 음성 합성 후 GPT-SoVITS로 다시 전환해 합성 성공
- 프로젝트 저장·복원: 새로고침 전후 제목·3개 블록·첫 문장·첫 목소리 일치
- AI 테스트: 254개 통과
- AI Ruff: 통과
- 웹 테스트: 65개 통과
- 웹 typecheck: 통과
- Nuxt 프로덕션 build: 통과
- 최종 서비스: 웹 3000, AI API 8001, GPT-SoVITS 9880 및 PC 고품질 준비

기존 `127.0.0.1` 브라우저 탭에서는 과거 manifest 캐시 때문에 처음 한 번 계약 오류가
재현됐다. 캐시가 분리된 `localhost`에서는 현재 manifest를 읽어 모델 다운로드와 8명 합성이
모두 성공했으므로 삭제 자산과의 의존성 문제는 아니다. 현재 manifest 파일과 서버 응답의
계약 값도 모두 정상이다.
