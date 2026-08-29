# DTTS 원본 보이스 후보 라이선스 메모

작성일: 2026-08-27

## 현재 후보 생성 경로

DTTS 원본 보이스 v1 후보는 Supertonic 3의 내장 synthetic preset `F1`~`F5`, `M1`~`M5`만 사용한다. 외부 음성 데이터, 사용자 녹음, 실제 인물 또는 실제 아동의 reference audio는 입력으로 사용하지 않는다.

- Python SDK: `supertonic==1.3.1`
- 모델: `Supertone/supertonic-3`
- 고정 revision: `724fb5abbf5502583fb520898d45929e62f02c0b`
- 후보 출력: `storage/original-voices/candidates/<run-id>/`
- 공식 Python SDK: https://github.com/supertone-inc/supertonic-py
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

## Chatterbox 후속 검토

Chatterbox 소스 코드는 현재 MIT 라이선스로 공개되어 있다. 공식 저장소와 라이선스는 다음과 같다.

- https://github.com/resemble-ai/chatterbox
- https://github.com/resemble-ai/chatterbox/blob/master/LICENSE

다만 Chatterbox는 이번 v1 후보 생성 입력이나 엔진으로 사용하지 않는다. 후보 청취 후 GPT-SoVITS reference 구성 또는 후속 합성 엔진을 선택하는 단계에서 모델 가중치, 함께 내려받는 자산, 음성 복제 동의 요건과 당시 라이선스를 별도로 재검토한다. 소스 코드의 MIT 표기만으로 모든 모델·가중치·생성 음원의 조건이 자동 확정된다고 간주하지 않는다.

## 승인 게이트

이 메모는 법률 자문이 아니다. 후보 WAV는 자동으로 기본 보이스가 되지 않으며, 음질·캐릭터 구분·실존 인물 유사성·표시 의무·상업 배포 조건을 사용자가 확인한 뒤에만 별도 등록 절차로 `services/ai/prompts`에 반영한다.
