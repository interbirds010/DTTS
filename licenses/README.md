# DTTS 배포 라이선스 원문

이 디렉터리는 Setup과 함께 배포할 모델·소프트웨어 라이선스 원문 및 데이터 고지를
보관합니다. 고지 요약은 프로젝트 루트 `THIRD_PARTY_NOTICES.txt`를 사용합니다.

| 파일 | 대상 | 원문 기준 |
|---|---|---|
| `SUPERTONIC_OPENRAIL_M_LICENSE.txt` | Supertonic 3 모델·보수적으로 취급한 custom style 파생 자료 | `Supertone/supertonic-3` revision `724fb5abbf5502583fb520898d45929e62f02c0b`의 `LICENSE` |
| `SUPERTONIC_SDK_LICENSE.txt` | Supertonic SDK/보조 코드 | `supertone-inc/supertonic` revision `7e2804f96016a7028cb1ed627353c61c1e9dd281` |
| `KRDICT_NOTICE.txt` | 한국어기초사전 기반 생성 데이터 | 국립국어원 저작권 정책과 CC BY-SA 2.0 KR canonical URI |
| `GPT_SOVITS_LICENSE.txt` | GPT-SoVITS 소스 | 로컬 audited revision `48b1a0169a28582a8984402f82cf438d3bfa6aca` |
| `CHATTERBOX_LICENSE.txt` | Chatterbox 소스·모델 | source revision `5de7a54aa4e5e2baadb0182dde554908b48b85c2`, model revision `5bb1f6ee58e50c3b8d408bc82a6d3740c2db6e18` |
| `PERTH_LICENSE.txt` | Perth 워터마커 | revision `ce86c49d029f42272c1902eccb675556b9ed2330` |
| `ONNXRUNTIME_LICENSE.txt` | ONNX Runtime Web 1.27.0 | Microsoft ONNX Runtime tag `v1.27.0` |
| `APACHE_2_0_LICENSE.txt` | Apache-2.0 런타임·기반 모델 공통 전문 | Apache License 2.0 official text |

라이선스 전문 파일에는 DTTS 설명을 삽입하지 않습니다. DTTS가 수행한 변경과 사용 방식은
`THIRD_PARTY_NOTICES.txt`에만 기록합니다. `KRDICT_NOTICE.txt`는 라이선스 전문을 복제한
파일이 아니라 CC BY-SA 2.0 KR가 허용하는 canonical URI와 귀속·가공 사실을 제공하는
데이터 고지입니다.

Setup을 실제로 만들 때에는 다음 생성 산출물도 이 폴더에 추가해야 합니다.

- ONNX Runtime Web 1.27.0의 수정하지 않은 `ThirdPartyNotices.txt`
- `package-lock.json`으로 생성한 production npm dependency license notice
- 실제 포함한 Python/Conda package와 네이티브 DLL의 version-locked license notice
- GPT-SoVITS pretrained weight별 source/license/hash manifest

이 추가 산출물은 Setup 파일 목록이 확정되어야 정확히 만들 수 있으므로 이번 작업에서는
임의의 예상 목록을 라이선스 원문으로 고정하지 않았습니다.
