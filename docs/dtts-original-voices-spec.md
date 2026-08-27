# DTTS Original Voice 10종 제작 명세

> 기존 캐릭터 제작 명세를 유지하며, 아래 라이선스/배포 체크를 최종 배포 전 필수 게이트로 추가한다.

## 배포 및 라이선스 필수 메모

DTTS Original Voice는 AI Hub 음성이나 특정 실제 화자의 reference audio를 사용하지 않고, 상업 이용이 허용되는 합성 엔진을 이용해 독립적으로 제작한다.

Supertonic 3를 사용하는 경우 다음을 구분한다.

- 최종 생성 WAV는 Supertonic 라이선스상 `Output`으로 취급한다. 제공자는 Output에 대한 권리를 주장하지 않지만, 생성물의 사용과 후속 이용에 대한 책임은 DTTS/사용자에게 있다.
- Supertonic 모델 자체를 DTTS 설치 파일에 번들하지 않고 최초 사용 시 공식 배포처에서 받는 구조를 우선 유지한다.
- DTTS Original Voice 제작 과정에서 Supertonic의 style vector/style JSON을 혼합·변형하여 최종 제품에 포함하는 경우에는 보수적으로 Model Derivative 또는 수정 자료로 취급하고 OpenRAIL-M 배포 조건을 적용한다.
- 특정 실제 인물 사칭, 동의 없는 voice clone, 불법/유해 용도 등 OpenRAIL-M Attachment A의 사용 제한을 위반하는 기능/사용을 허용하지 않는다.

최종 Setup/배포 전 다음 파일과 UI를 준비한다.

```text
DTTS/
├─ licenses/
│  ├─ SUPERTONIC_LICENSE.txt
│  ├─ CHATTERBOX_LICENSE.txt       # 실제 배포/사용 시
│  └─ 기타 포함된 제3자 라이선스
└─ THIRD_PARTY_NOTICES.txt
```

또한 앱의 `설정 → 오픈소스 라이선스` 또는 이에 준하는 화면에서 동일한 고지에 접근할 수 있게 한다.

`THIRD_PARTY_NOTICES.txt`에는 최소한 다음을 기록한다.

- Supertonic 3 사용 사실
- Supertone 저작권/귀속 정보
- 모델 라이선스: BigScience OpenRAIL-M
- DTTS가 Supertonic 기반 custom/modified voice style 자료를 포함한다면 그 변경 사실
- OpenRAIL-M 사용 제한이 적용된다는 안내

Model/Derivative를 실제 배포하는 경우 OpenRAIL-M의 배포 조건에 따라 라이선스 사본 제공, 사용 제한 전달, 수정 파일 변경 고지, 기존 저작권/귀속 고지 유지 여부를 최종 점검한다.

AI Hub 기반 기존 음성을 최종 제품에서 제거하기로 결정하면 AI Hub WAV/reference prompt/배포 자산/관련 고지를 별도 체크리스트로 감사하고, 새 Original Voice와 출처가 섞이지 않도록 완전히 분리한다.

## 최종 배포 게이트

Original Voice 10종이 확정되더라도 다음 확인 전에는 공개 Setup에 포함하지 않는다.

1. 각 캐릭터 최종 음색 사용자 승인
2. 4감정 화자 일관성 검수
3. 사용한 모델/엔진과 정확한 버전 기록
4. 해당 버전의 라이선스 원문 보관
5. style vector/JSON 등 배포 자산이 Output인지 Model Derivative인지 보수적으로 재검토
6. 필요한 THIRD_PARTY_NOTICES 및 라이선스 파일 포함
7. AI Hub 자산 제거 여부 및 출처 분리 확인

---

## 기존 제작 명세

### 공통 감정

모든 캐릭터는 `normal / happy / sad / angry` 네 감정을 동일하게 사용한다.

### 신규 캐릭터

- n아리: 성인 여성, 맑고 귀여운 중고음, 친근하고 약간 빠른 발성
- n서아: 성인 여성, 따뜻하고 편안한 중음, 범용 나레이션
- n유나: 성인 여성, 활발하고 밝은 고음, 높은 에너지
- n지아: 성인 여성, 차분하고 신뢰감 있는 중저음
- n민준: 성인 남성, 친근하고 깔끔한 중음
- n지훈: 성인 남성, 묵직하고 힘 있는 중저음
- n도윤: 성인 남성, 활발하고 장난기 있는 중고음
- n하람: 성인 남성, 따뜻하고 부드러운 저음
- n보미: 실제 아동 화자 기반이 아닌 어린 느낌의 여성형 가상 캐릭터
- n토리: 실제 아동 화자 기반이 아닌 어린 느낌의 중성형 가상 캐릭터

### 제작 금지

- AI Hub 기존 화자 샘플 reference 사용 금지
- 유명인/성우/실제 개인 음성 모사 금지
- 실제 아동 음성 reference 사용 금지
- 단순 pitch shift만으로 캐릭터 제작 금지
- 라이선스가 불명확하거나 비상업용인 모델/가중치/데이터 사용 금지

### 제작/검수 원칙

1. 캐릭터별 여러 후보 생성
2. 특정 실존 화자와 유사하지 않은지 확인
3. normal 음색 확정
4. 동일 화자 정체성을 유지한 happy/sad/angry 제작
5. 한국어 및 혼합 발음 테스트
6. WAV 무음/클리핑/음량/발음 검사
7. 서로 지나치게 유사한 캐릭터 제거
8. 사용자 청취 승인 후에만 DTTS 레지스트리 연결

### 신규 ID

```text
nari
nseoa
nyuna
njia
nminjun
njihoon
ndoyoon
nharam
nbomi
ntori
```

기존 AI Hub 음성을 바로 삭제하거나 교체하지 않는다. 새 10종 후보 제작 → 사용자 승인 → 라이선스 확인 → 병행 등록/교체 테스트 → 최종 승인 → 기존 자산 제거 여부 결정 순서를 지킨다.
