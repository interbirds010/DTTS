# DTTS Original Voice 라이선스 메모

작성일: 2026-08-27

## 현재 제작·배포 경로

DTTS Original Voice v1 8명×4감정은 Supertonic 3의 내장 synthetic preset
`F1`~`F5`, `M1`~`M5`만 사용해 제작했다. 외부 음성 데이터, 사용자 녹음, 실제 인물 또는
실제 아동의 reference audio는 입력으로 사용하지 않았다.

- Python SDK: `supertonic==1.3.1`
- 모델: `Supertone/supertonic-3`
- 고정 revision: `724fb5abbf5502583fb520898d45929e62f02c0b`
- 개발 산출물: `storage/original-voices/`
- 제품 style 자산: `apps/web/public/dtts-original-voices/v1/`
- 공식 SDK/런타임: https://github.com/supertone-inc/supertonic
- 공식 모델 카드: https://huggingface.co/Supertone/supertonic-3
- 공식 모델 라이선스: https://huggingface.co/Supertone/supertonic-3/blob/main/LICENSE

## 적용 라이선스와 출력물

Supertonic Python SDK 코드는 MIT 라이선스이고, Supertonic 3 모델 가중치는 BigScience OpenRAIL-M 라이선스다. 제품에서 모델을 사용하거나 모델·파생 모델을 배포할 때에는 두 조건을 구분해서 검토해야 한다.

OpenRAIL-M 제6조는 라이선서가 생성 출력물에 대한 권리를 주장하지 않는다고 명시하지만, 출력물과 후속 사용에 대한 책임은 생성자에게 있으며 라이선스의 다른 조항을 위반하는 출력 사용은 허용되지 않는다. 이는 DTTS가 출력물에 대해 무조건적인 독점권이나 제3자 권리 비침해를 보증받는다는 뜻이 아니다.

## 사용 제한과 배포 의무

OpenRAIL-M Attachment A의 금지 용도를 준수해야 한다. 특히 다음 용도로 모델 또는 파생 모델을 사용하지 않는다.

- 불법 행위, 미성년자 착취 또는 위해
- 타인을 해칠 목적으로 검증 가능한 허위 정보 생성·유포
- 개인을 해칠 수 있는 식별 정보 생성·유포
- 기계 생성물임을 명확히 알리지 않는 배포
- 명예훼손, 비방 또는 괴롭힘
- 당사자 동의 없는 사칭이나 딥페이크
- 개인의 법적 권리에 불리한 완전 자동화 의사결정
- 차별하거나 개인·집단을 해치는 용도

모델 또는 파생 모델을 제3자에게 배포하거나 원격 서비스로 제공할 경우에는 원문 제4조에 따라 사용 제한을 후속 계약에 포함하고, 수령인에게 라이선스 사본을 제공하며, 관련 저작권·특허·상표·귀속 고지를 유지해야 한다. 수정 파일에는 변경 고지도 필요하다. 제품 공개 전에는 공식 라이선스 원문 전체와 실제 배포 형태를 다시 검토한다.

## Chatterbox 현재 사용 상태

Chatterbox Multilingual V3는 현재 개인 음성용 선택 설치 엔진으로 실제 사용한다. 소스와
`ResembleAI/chatterbox` 모델은 MIT 라이선스로 표시되어 있고, 출력 워터마킹을 위해
MIT 라이선스의 Perth도 설치한다. 공식 저장소와 라이선스는 다음과 같다.

- https://github.com/resemble-ai/chatterbox
- https://github.com/resemble-ai/chatterbox/blob/master/LICENSE
- https://huggingface.co/ResembleAI/chatterbox
- https://github.com/resemble-ai/Perth

Chatterbox는 DTTS Original Voice style 제작에는 사용하지 않았다. 개인 음성 reference는
사용자가 권리를 보유하거나 명시적 이용 허락을 받은 녹음만 허용하며, 모델 소스의 MIT
표기와 사용자 reference 음원의 권리는 별도로 관리한다. Setup 고지는 루트
`THIRD_PARTY_NOTICES.txt`와 `licenses/CHATTERBOX_LICENSE.txt`,
`licenses/PERTH_LICENSE.txt`를 따른다.

## 승인 게이트

이 메모는 법률 자문이 아니다. 현재 승인된 Original Voice 8명×4감정은 제품 자산으로
등록되어 있으므로 공개·상업 배포 전 OpenRAIL-M 사용 제한, custom style 변경 고지,
실존 인물 유사성과 표시 의무를 최종 배포 manifest와 함께 다시 확인한다.
