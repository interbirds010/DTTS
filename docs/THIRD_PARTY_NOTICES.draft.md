# DTTS Setup 제3자 데이터 고지 초안

> 이 초안의 내용은 루트 `THIRD_PARTY_NOTICES.txt`와
> `docs/third-party-license-audit.md`로 확장·정리되었습니다. Setup 제작 시에는 루트의
> 최종 고지와 `licenses/`를 사용하고, 이 문서는 KRDict 초기 설계 기록으로만 유지합니다.

> 이 문서는 구현·배포 준비를 위한 보수적인 고지 초안이며 최종 법률 판단이 아닙니다.
> 공개 또는 상업 배포 전에 실제 배포 구성과 최신 이용 조건을 다시 확인해야 합니다.

## 국립국어원 한국어기초사전 발음 데이터

- 저작자·제공자: 국립국어원
- 출처: [한국어기초사전](https://krdict.korean.go.kr/)
- 이용 조건: [Creative Commons 저작자표시-동일조건변경허락 2.0 대한민국
  (CC BY-SA 2.0 KR)](https://creativecommons.org/licenses/by-sa/2.0/kr/)
- 포함 파일:
  - `services/ai/data/pronunciation/krdict-generated.json`
  - `services/ai/data/pronunciation/krdict-review-required.json`

DTTS는 한국어기초사전 Open API의 발음 관련 필드를 선별하고 자동 적용 안전성 기준에
따라 승인·검토 대기 항목으로 분류했습니다. 원본 장음 기호 `ː`는
`raw_pronunciations`에 보존하며, 실제 TTS용 `selected_reading` 생성 시 장음 기호를
제거·정규화했습니다. 원본 API 응답 전체는 제품과 Setup 패키지에 포함하지 않습니다.

이 데이터 파일에는 한국어기초사전의 이미지, 동영상, 음원 등 멀티미디어 자료를
포함하지 않습니다. KRDict 기반 생성 데이터의 수정본을 재배포할 때에는 출처와 변경
사실을 유지하고 CC BY-SA 2.0 KR의 동일조건변경허락 의무를 검토해야 합니다.
