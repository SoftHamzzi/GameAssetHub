# GameAssetHub

[![MIT 라이선스](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.11 이상](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg)](https://www.python.org/downloads/)
[English](README.md) · **한국어**

게임 애셋을 내 컴퓨터에서 살펴보고 검수하는 도구입니다. 기존 폴더를 열어 모델을 검사하고, 이미지를 비교하고, 수정 의견을 모을 수 있습니다. 원본 파일은 기존 위치에 그대로 두며, 서버는 Python 표준 라이브러리만으로 실행됩니다.

![솔리드와 사각 와이어프레임, 애셋 폴더를 함께 보여 주는 스튜디오](docs/screenshots/wireframe-studio.png)

| 애셋 폴더와 지오메트리 | 최근 파일과 리뷰 첨부 |
| --- | --- |
| ![Blender 파일, 렌더 이미지와 지오메트리 정보](docs/screenshots/asset-hierarchy.png) | ![소속 애셋 배지가 있는 최근 파일과 리뷰 첨부](docs/screenshots/recent-and-review.png) |

## 빠른 시작

소스를 내려받고 해당 폴더에서 터미널을 엽니다. Python 3.11 이상에서 다음 명령을 실행하세요.

```sh
python server.py --dir "/path/to/my-assets"
```

Windows에서는 `D:\Art\MyAssets` 같은 경로를 지정하거나 `launch_hub.bat`에 같은 옵션을 전달하면 됩니다. `--dir`을 쓰면 설정 파일을 읽지 않고 선택한 폴더의 `.assethub/`에 상태를 저장합니다. `--title "소품 검수"`로 제목을, `--state-dir "../review-state"`로 저장 위치를 바꿀 수 있습니다. 상대 저장 경로는 터미널이 아니라 선택한 애셋 폴더를 기준으로 합니다.

기본 주소는 `http://127.0.0.1:8765`입니다. 포트가 사용 중이면 인접한 빈 포트를 골라 실제 주소를 출력합니다. `--port 0`은 운영체제가 포트를 선택하며, `--no-browser`는 브라우저 탭을 열지 않습니다. 종료는 `Ctrl+C`입니다. 서버는 내 컴퓨터에서만 접속할 수 있으며 네트워크 공유용이 아닙니다. 상태 폴더 하나당 서버를 한 번만 실행하세요.

```sh
git clone https://github.com/SoftHamzzi/GameAssetHub.git
```

## 여러 보관함 설정하기

[`hub_config.example.json`](hub_config.example.json)을 `hub_config.json`으로 복사해 경로를 바꿉니다.

```json
{
  "title": "GameAssetHub",
  "state_dir": ".assethub",
  "roots": {
    "Assets": "assets",
    "Audio": "audio"
  }
}
```

`--dir` 없이 `python server.py`를 실행합니다. 작업 폴더에서 먼저 `hub_config.json`을 찾고, 없으면 스크립트 옆을 확인합니다. 설정이 없다면 작업 폴더를 열며 숨김 폴더, `node_modules`, `__pycache__`는 제외합니다. 보관함 경로는 프로젝트 루트에 대한 상대 경로이며 서로 겹치면 안 됩니다. 기본 프로젝트 루트는 설정 파일이 있는 폴더입니다. `--config path/to/hub_config.json`으로 파일을, `--repo-root path/to/project`로 기준 폴더를 지정할 수 있습니다. 스크립트 옆에 기존 방식의 설정이 있으면 상위 Git 작업 폴더를 찾아 기준으로 삼을 수 있습니다.

`state_dir`에는 프로젝트 기준 상대 경로나 절대 경로를 쓸 수 있습니다. 이곳에 `reviews.json`, `markups/`, `thumbs/`, `collections.json`, `saved_filters.json`이 저장되며 보관함 검색에는 나타나지 않습니다. 리뷰와 첨부, 모음과 필터를 보존하려면 상태 폴더를 백업하세요. 썸네일 캐시는 다시 만들 수 있습니다. 기존 `_AssetHub/reviews.json` 또는 `organization.json`은 해당 항목을 새 경로에 처음 저장할 때까지 읽기만 하며 원본을 바꾸지 않습니다.

**Unreal Engine 연동은 선택 사항입니다.** 이전 폴더 구조를 쓰려면 `roots` 대신 `source_art`, `source_audio`, `art_docs` 중 필요한 키를 설정합니다. 어느 방식에서든 `qa`(명부 폴더) 또는 `content`(UE Content 폴더)를 추가하면 **리뷰 · UE** 탭을 표시합니다. `ContentPaths.json`, `C3_ItemModels.json`, `C4_DeviceModels.json`은 `qa`가 있을 때만 읽고, `content`는 디스크에 패키지 파일이 있는지 확인하는 데 씁니다. 둘 다 없으면 UE 영역과 동기화 표시를 숨깁니다. 연동은 읽기 전용이며 엔진에서 임포트하거나 로드를 검증하지 않습니다.

## 주요 기능

- **탐색과 정리:** 폴더 트리, 스튜디오 분할 또는 그리드 전용 화면, 그리드/목록, 소속 애셋 배지가 붙은 최근 파일, 검색과 필터, 즐겨찾기, 테마 9종, 일괄 리뷰, 모음, 저장한 필터, 디스크 변경 알림을 제공합니다. 모음에 추가해도 원본은 이동하지 않습니다.
- **3D 검수:** GLB, glTF, FBX, OBJ를 열고 지오메트리, 경계 크기, 텍스처, 재질, 애니메이션을 확인합니다. 메시가 없는 FBX·GLB·glTF는 뼈대를 표시하고 첫 클립을 자동 재생합니다. 스킨 메시에서는 **뼈대**로 가려진 관절도 볼 수 있습니다. 턴테이블, 조명, 로컬 HDR도 지원합니다. 와이어프레임에서는 **윤곽/사각**과 **Tris 전체**를 고를 수 있고 **X-Ray**를 켜면 가려진 선도 보입니다. 비압축/gzip `.blend`의 썸네일은 Blender 없이 읽습니다. `.blend`를 대화형 3D로 보려면 Blender가 필요하며, 자동으로 찾지 못하면 `BLENDER_EXE`에 실행 파일을 지정하세요. 3D 기능은 처음 사용할 때 `esm.sh`에서 Three.js를 불러오므로 인터넷 연결과 WebGL 2가 필요합니다. Python 서버에는 별도 패키지가 필요 없습니다.
- **미디어 비교:** 나란히 보기 또는 슬라이더로 이미지 A/B를 비교하고, 확대·반복 타일·픽셀과 채널을 확인합니다. 오디오 A/B와 파형, 영상 재생과 프레임 캡처, 용량을 제한한 읽기 전용 텍스트·Markdown 미리보기도 지원합니다. 미디어 재생은 브라우저 코덱에 따르며 UI에서 운영체제의 파일과 폴더를 여는 기능은 Windows 전용입니다.
- **스케치와 첨부:** **✎ 스케치**로 이미지 전체에 그립니다. 이미지 스튜디오에서 **✂ 영역 따기**를 누르고 드래그하면 선택 영역만 새 스케치로 엽니다. 3D 시점도 캡처해 그릴 수 있습니다. PNG, JPEG, WebP를 선택·붙여넣기·끌어 놓기로 가져와 스케치, 마크업, 레퍼런스, 사진으로 구분합니다. 스케치를 리뷰에 첨부하거나 원본 옆에 새 버전으로 저장할 수 있습니다. 지원되는 정지 이미지의 덮어쓰기는 확인을 거치는 별도 동작입니다.
- **전달:** 선택 파일이나 모음을 ZIP으로 내보내기 전에 내용을 확인하고, 컨택트 시트를 인쇄하거나 정확히 일치하는 중복 파일을 검사하거나, 리뷰 JSON을 내보낼 수 있습니다. 애셋 폴더와 Tripo 파일함으로 파일을 가져오며 압축 파일은 풀지 않습니다.

## AI 리뷰 전달

1. 오른쪽 **리뷰**에서 **수정요청**을 선택하고 문제와 기대하는 결과를 적습니다. 필요하면 스케치나 레퍼런스를 첨부합니다.
2. **리뷰 저장**을 누릅니다. 이미지를 첨부하는 것만으로는 리뷰 상태가 바뀌지 않습니다.
3. **AI 전달**을 열고 채팅에 붙여넣을 Markdown 지시를 복사하거나 자동화용 JSON을 사용합니다. 리뷰에서 현재 애셋의 지시만 복사할 수도 있습니다. `GET /api/reviews/pending`은 저장된 수정요청 리뷰를 반환합니다.
4. 공유할 내용을 직접 확인하세요. 전달 내용에는 저장한 메모와 원본·첨부의 **로컬 절대 경로**가 포함될 수 있습니다. 프로그램이 AI 서비스에 직접 전송하지는 않으며, 다른 컴퓨터에서는 같은 경로를 바로 열 수 없습니다.

## 단축키

| 단축키 | 동작 |
| --- | --- |
| `/`, `?` | 검색으로 이동, 현재 단축키 목록 |
| `Ctrl+K` / `Cmd+K`, `Shift+F10` | 동작 찾기, 선택한 파일이나 폴더 동작 |
| `C`, `F`, `Shift+F` | 이미지 비교, 미리보기 크게 보기, 화면 맞춤 |
| `Home`, `1`–`7` | 시점 초기화, 3D 뷰어에 초점이 있을 때 축 방향 선택 |
| `Space`, `Esc` | 초점을 둔 미디어 재생/일시정지, 현재 메뉴나 대화상자 닫기 |
| `Ctrl+Enter` | 현재 리뷰 저장 |
| `B` / `A` / `R` / `O` / `T` / `I` / `E` / `V` | 그리기 스튜디오의 브러시 / 화살표 / 사각형 / 타원 / 텍스트 / 스포이드 / 지우개 / 화면 이동 |
| `Ctrl+Z` / `Ctrl+Y` | 그리기 실행 취소 / 다시 실행 |

## 테스트와 출처

소스 폴더에서 `python -B test_asset_hub.py`를 실행합니다. Node.js가 설치되어 있으면 브라우저 모듈의 문법 검사도 실행됩니다. Python Playwright, Microsoft Edge, 인터넷 연결이 있으면 `ASSETHUB_BROWSER_TESTS=1`로 GLB/glTF 재생과 이미지 스케치의 영역 따기도 검사합니다.

스튜디오 화면은 [Game Asset Manager](https://github.com/iam-aydin/Game-Asset-Manager)를 참고했습니다. 3D 뷰어는 [Three.js](https://threejs.org/)를 사용하고, Blender 썸네일은 [Blender의 `.blend` 헤더와 블록 형식](https://github.com/blender/blender/blob/main/scripts/modules/_blendfile_header.py)을 읽습니다. 스크린샷에는 절차적으로 만든 예제 애셋을 사용했습니다.

[MIT 라이선스](LICENSE) · © 2026 SoftHamzzi · [GitHub](https://github.com/SoftHamzzi/GameAssetHub)
