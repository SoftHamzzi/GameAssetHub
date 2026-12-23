# GameAssetHub

[![AGPL-3.0 라이선스](https://img.shields.io/badge/license-AGPL--3.0-blue.svg)](LICENSE)
[![Python 3.11 이상](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg)](https://www.python.org/downloads/)
[English](README.md) · **한국어**

게임 애셋을 내 컴퓨터에서 살펴보고 검수하는 도구입니다. 기존 폴더를 열어 모델을 검사하고, 이미지를 비교하고, 수정 의견을 모을 수 있습니다. 원본 파일은 기존 위치에 그대로 두며, 서버는 Python 표준 라이브러리만으로 실행됩니다.

![사각 와이어프레임 조절과 애셋 폴더를 함께 보여 주는 스튜디오](docs/screenshots/wireframe-studio.png)

## 화면 미리보기

갤러리는 영문 UI로 촬영했습니다. 아래 언어 설정 절에는 한국어 화면도 있습니다.

| 3D 모델과 와이어프레임 | 애셋 폴더와 `.blend` 미리보기 |
| --- | --- |
| ![사각 모서리와 지오메트리 정보를 표시한 3D 랜턴](docs/screenshots/wireframe-studio.png) | ![Blender 내장 썸네일과 모델 정보가 있는 소품 폴더](docs/screenshots/asset-hierarchy.png) |
| **애니메이션과 뼈대 재생** | **오디오 파형 데크** |
| ![뼈대를 겹쳐 표시한 신호등과 클립 선택, 재생 위치 조절](docs/screenshots/animation-skeleton.png) | ![검 휘두르는 소리의 파형, 재생과 반복 조절](docs/screenshots/audio-deck.png) |
| **이미지 스케치와 영역 따기** | **A/B 이미지 비교** |
| ![화살표, 타원, 텍스트로 검수 의견을 표시한 콘셉트 아트](docs/screenshots/image-sketch-editor.png) | ![슬라이더로 겹쳐 비교하는 캐릭터 콘셉트 두 버전](docs/screenshots/image-compare.png) |
| **리뷰 패널** | **AI 전달 이력** |
| ![번호 붙은 레퍼런스를 가리키는 수정요청 리뷰](docs/screenshots/review-inspector.png) | ![대상 선택과 전달 동작이 있는 AI 전달함](docs/screenshots/ai-delivery-mcp.png) |
| **종류별 목록** | **엔진 연동** |
| ![종류별로 접고 펼칠 수 있는 파일 목록](docs/screenshots/grouped-list.png) | ![엔진 연동 필터와 복사할 수 있는 엔진 경로](docs/screenshots/engine-links.png) |
| **언어 설정** | |
| ![언어 선택과 추가 양식이 보이는 영문 설정](docs/screenshots/language-settings.png) | |

## 화면 언어

![한국어 UI의 화면 언어 설정](docs/screenshots/language-settings-ko.png)

**설정 → 화면 → 언어**에서 **시스템 설정 따름**(기본값), **한국어**, **English**, **日本語**, **简体中文** 중 하나를 고릅니다. 기본값은 브라우저의 선호 언어 중 지원되는 첫 언어를 쓰고, 없으면 영어를 씁니다. 변경은 즉시 반영되며 이 브라우저에 저장됩니다. 파일·폴더 이름, 사용자 태그, 리뷰 내용, AI 전달문은 번역하지 않습니다.

**언어 추가**에서 `pt-BR` 같은 코드와 그 언어로 쓴 이름을 입력하면 `state_dir/languages`에 번역 JSON이 생깁니다. 직접 편집하거나 **AI 번역 요청 복사**를 사용하세요. `source`를 참고해 빈 `text`를 채우고 키, 자리표시자, 원문, `source_fingerprint`, 완료된 번역을 보존하세요. 저장하고 설정을 다시 엽니다.

빠졌거나 오래된 번역은 이유와 함께 차단됩니다. **업데이트할 항목 내보내기**는 기존 번역을 보존하면서 다시 작업할 항목의 원문을 갱신합니다. 선택한 언어가 차단되면 시스템 언어를 쓰고 복구되면 기존 선택으로 돌아갑니다. 오른쪽에서 왼쪽으로 쓰는 화면은 지원하지 않습니다.

## 빠른 시작

### 방법 1 (추천): AI 에이전트에게 그대로 붙여넣기

```text
https://github.com/SoftHamzzi/GameAssetHub.git 저장소를 클론해서 현재 프로젝트의 아트·오디오 폴더에 맞게 hub_config.json을 만들고, 내 AI 클라이언트에 game-asset-hub MCP 서버를 등록한 뒤 로컬 에셋 허브 서버를 실행해 줘.
```

### 방법 2: 터미널에서 직접 실행하기

[릴리스](https://github.com/SoftHamzzi/GameAssetHub/releases/latest)에서 `GameAssetHub.zip`을 받아 풀거나 저장소를 클론한 뒤 해당 폴더에서 터미널을 엽니다. 서버는 Python 3.11 이상이 필요하며 별도 패키지는 필요 없습니다. CI는 Windows 3.11–3.14와 Ubuntu 3.12에서 실행합니다.

```sh
python server.py --dir "/path/to/my-assets"
```

Windows에서는 `D:\Art\MyAssets` 같은 경로를 지정하거나 `launch_hub.bat`에 같은 옵션을 전달하면 됩니다. `--dir`을 쓰면 설정 파일을 읽지 않고 선택한 폴더의 `.assethub/`에 상태를 저장합니다. `--title "소품 검수"`로 제목을, `--state-dir "../review-state"`로 저장 위치를 바꿀 수 있습니다. 상대 저장 경로는 터미널이 아니라 선택한 애셋 폴더를 기준으로 합니다.

기본 주소는 `http://127.0.0.1:8765`입니다. 포트가 사용 중이면 인접한 빈 포트를 골라 실제 주소를 출력합니다. `--port 0`은 운영체제가 포트를 선택하며, `--no-browser`는 브라우저 탭을 열지 않습니다. 종료는 `Ctrl+C`입니다. 서버는 내 컴퓨터에서만 접속할 수 있으며 네트워크 공유용이 아닙니다. 상태 폴더 하나당 서버를 한 번만 실행하세요.

```sh
git clone https://github.com/SoftHamzzi/GameAssetHub.git
```

## 업데이트

새 버전이 공개되면 화면 위쪽의 **업데이트**에서 변경 내용을 볼 수 있습니다. **지금 업데이트**를 누르거나 **설정 → 자동 업데이트**에서 자동 설치 여부를 바꾸세요. 공식 릴리스 ZIP과 업데이트 가능한 Git 클론은 기본값이 켜짐입니다. 열린 탭의 편집이 저장되면 허브가 같은 주소로 다시 열립니다. 허브를 다시 시작할지 페이지를 새로고침할지는 알림에 표시됩니다. 실행 중인 MCP는 업데이트 후 다시 연결하세요.

1.0.0과 1.1.0은 1.2.0 이상을 스스로 설치할 수 없습니다. 한 번만 직접 올려 주세요. ZIP으로 설치했다면 허브를 닫고 최신 `GameAssetHub.zip`을 허브 폴더에 덮어쓰고, Git 클론이라면 `git pull --ff-only`를 실행합니다. 애셋, 허브 설정, 검토 기록은 그대로 남습니다.

토큰 없이 공개 GitHub 릴리스만 확인합니다. 공식 ZIP으로 설치했다면 SHA-256을 확인한 뒤 프로그램 파일만 바꾸고, 새 버전이 시작되지 않으면 이전 파일로 되돌립니다. Git으로 클론했다면 변경 사항이 없어야 하고, 현재 브랜치의 커밋이 공개 릴리스 태그로 바로 이동할 수 있어야 합니다. 브랜치에 연결된 공식 원격 저장소(없으면 `origin`)에서 태그를 받고 fast-forward만 합니다. 로컬 변경, 브랜치 미선택, 갈라진 기록, 다른 원격 저장소, Git 미설치, 다른 저장소에 포함된 사본은 업데이트를 막고 설정에 해결 방법을 안내합니다. 애셋, 허브 설정, 프로젝트 상태는 바꾸지 않습니다.

### 릴리스 발행

**릴리스는 누구도 직접 만들지 않습니다.** GitHub 웹사이트에서도, `gh release create`로도 만들지 마세요. 태그를 올리면 끝이며, 발행은 태그 워크플로만 합니다.

[`VERSION`](VERSION)을 바꾸고 [`CHANGELOG.md`](CHANGELOG.md)에 그 버전의 `## [x.y.z]` 항목을 추가하세요. 릴리스 변경과 함께 커밋한 다음 같은 버전의 `v` 태그를 만들어 올립니다. 예:

```sh
git tag -a v1.0.0 -m "GameAssetHub 1.0.0"
git push origin v1.0.0
```

태그 워크플로가 Windows와 Linux에서 테스트를 실행한 뒤 `GameAssetHub.zip`, `.sha256` 파일과 변경 내용을 GitHub 릴리스에 올립니다. 태그의 릴리스가 이미 있으면 워크플로가 초안으로 숨긴 뒤 두 파일과 변경 내용을 올리고 최신 릴리스로 발행합니다. 실행이 실패하면 원인을 고쳐 다시 실행하세요. 릴리스를 손으로 마무리하지 마세요. 그런 다음 두 파일이 있는지 확인합니다.

```sh
gh release view v1.0.0 --json isDraft,assets --jq ".isDraft, .assets[].name"
```

GitHub가 자동으로 만든 소스 코드 압축 파일은 업데이트용이 아닙니다.

설치된 허브는 패키지를 검사한 뒤 설치합니다. 이 검사는 이미 사용자 컴퓨터에 있으므로 이후 릴리스로 바꿀 수 없습니다. 1.2.0 이상은 함께 배포된 프로그램 파일이 모두 같은 경로에 남아 있어야 하고, 새 파일은 `static/` 아래의 `.js`, `.css`, `.html`, `.md`, `.txt`, `.json`, `.svg`, `.woff2`만 받아들입니다. 최상위의 새 Python 모듈이나 새 바이너리 형식을 넣으면 설치된 모든 허브의 업데이트가 멈춥니다. 테스트가 이런 패키지를 거부합니다.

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

`state_dir`에는 프로젝트 기준 상대 경로나 절대 경로를 쓸 수 있습니다. 이곳에 `.asset_hub_reviews.json`, `markups/`, `thumbs/`, `collections.json`, `saved_filters.json`이 저장되며 보관함 검색에는 나타나지 않습니다. 리뷰와 첨부, 모음과 필터를 보존하려면 상태 폴더를 백업하세요. 썸네일 캐시는 다시 만들 수 있습니다. 이전 상태 폴더의 `reviews.json`과 `_AssetHub/reviews.json`, `organization.json`은 새 경로에 처음 저장할 때까지 읽기만 하며 원본은 바꾸지 않습니다.

이전 폴더 구조에서는 `roots` 대신 `source_art`, `source_audio`, `art_docs`를 쓸 수 있습니다.

### 애셋 목록 캐시

`state_dir`(기본값 `.assethub/`)의 `index-cache.sqlite3`에는 애셋당 한 행의 목록 데이터와 Blender 내장 썸네일 결과만 들어가며 둘 다 다시 만들 수 있습니다. 파일은 디스크에서 확인합니다. 기존 파일을 저장해도 목록 행은 다시 쓰지 않으며, 파일을 추가·이동·삭제하면 관련 행만 갱신합니다. 클라우드 동기화 폴더나 네트워크 폴더 대신 로컬 디스크에 두세요.

**설정 → 도구 → 썸네일 캐시 비우기**로 두 캐시를 지우거나 허브를 닫고 `index-cache.sqlite3`를 직접 삭제해도 됩니다. 리뷰, 태그, 설정 등 사용자 데이터는 별도로 보존됩니다. 캐시를 사용할 수 없어도 파일을 직접 읽어 탐색할 수 있습니다.

### 게임 엔진

`hub_config.json`에서 `roots`와 같은 수준에 다음 키를 넣습니다. 엔진 폴더와 소스 보관함은 겹치면 안 됩니다. 바꾼 뒤 허브를 다시 시작하고 실행 중인 MCP 클라이언트를 다시 연결하세요.

| 엔진 | 설정 예 | 복사하는 경로 예 |
| --- | --- | --- |
| Unreal Engine | `{"engine":"unreal","content":"Game/Content"}` | `/Game/Props/Lamp` |
| Unity | `{"engine":"unity","content":"Game/Assets"}` | `Assets/Props/Lamp.prefab` |
| Godot | `{"engine":"godot","content":"Game/assets"}` | `res://assets/Props/Lamp.tscn` |
| 사용자 지정 | `{"engine":"custom","content":"Game/Data","engine_extensions":[".mesh"],"engine_prefix":"game://"}` | `game://Props/Lamp.mesh` |
| 연동 안 함 | `{"engine":null}` | 필터와 경로 영역 없음 |

Unity는 `Assets` 폴더, Godot은 `project.godot`이 있는 폴더나 그 하위 폴더를 지정합니다. 사용자 지정에서는 확장자가 필요하고 접두사는 선택 사항입니다. 기존 Unreal 설정은 `engine` 없이 `content` 또는 `qa`를 쓰면 계속 동작합니다. [세부 연결 규칙](README.md#game-engine)을 참고하세요.

허브는 파일 이름이나 경로로 연결을 찾으며 엔진에서 임포트하거나 열지 않습니다. **엔진 연동**으로 필터링하고 **정보 → 엔진 경로**에서 복사하세요.

## 주요 기능

- **탐색과 정리:** 폴더 트리, 그리드/목록, 소속 애셋 배지가 붙은 최근 파일, 검색과 필터, 즐겨찾기, 테마 9종, 일괄 리뷰, 모음, 저장한 필터, 디스크 변경 알림을 제공합니다. 모음에 추가해도 원본은 이동하지 않습니다. 세로로 쓰인 **폴더**와 **상세** 탭은 패널 바로 바깥 위쪽에 붙어 있고, 화살표는 누르면 패널이 움직이는 방향을 가리킵니다. 가운데 탭의 **↑ 파일 목록만**과 **↓ 미리보기만**으로 한쪽만 크게 보고, **둘 다 보기**로 되돌립니다. 열어 둔 패널은 다음에도 그대로 열립니다. 나누는 선은 끌거나, 초점을 두고 맞는 방향키를 눌러 크기를 바꿉니다.
- **3D 검수:** GLB, glTF, FBX, OBJ를 열고 지오메트리, 경계 크기, 텍스처, 재질, 애니메이션을 확인합니다. 메시가 없는 FBX·GLB·glTF는 뼈대를 표시하고 첫 클립을 자동 재생합니다. 스킨 메시에서는 **뼈대**로 가려진 관절도 볼 수 있습니다. 턴테이블, 조명, 로컬 HDR도 지원합니다. 와이어프레임에서는 **윤곽/사각**과 **Tris 전체**를 고를 수 있고 **X-Ray**를 켜면 가려진 선도 보입니다. 비압축/gzip `.blend`의 썸네일은 Blender 없이 읽습니다. `.blend`를 대화형 3D로 보려면 Blender가 필요하며, 자동으로 찾지 못하면 `BLENDER_EXE`에 실행 파일을 지정하세요. 3D 기능은 처음 사용할 때 `esm.sh`에서 Three.js를 불러오므로 인터넷 연결과 WebGL 2가 필요합니다. Python 서버에는 별도 패키지가 필요 없습니다.
- **미디어 비교:** 이미지 도구 모음에서 **비교**를 눌러 현재 이미지를 기준 A로 잡습니다. 다른 이미지를 열고 **비교**를 다시 누르면 나란히 보거나 슬라이더로 비교할 수 있습니다. 확대·반복 타일·픽셀과 채널을 확인할 수 있고, 오디오 A/B와 파형, 영상 재생과 프레임 캡처, 용량을 제한한 읽기 전용 텍스트·Markdown 미리보기도 지원합니다. 미디어 재생은 브라우저 코덱에 따릅니다. Windows에서는 **정보 / 리뷰** 탭 오른쪽의 폴더 아이콘으로 원본 위치를 열 수 있습니다.
- **스케치와 첨부:** **✎ 스케치**로 이미지 전체에 그립니다. 이미지 스튜디오에서 **✂ 영역 따기**를 누르고 드래그하면 선택 영역만 새 스케치로 엽니다. 3D 시점도 캡처해 그릴 수 있습니다. PNG, JPEG, WebP를 선택·붙여넣기·끌어 놓기로 가져와 스케치, 마크업, 레퍼런스, 사진으로 구분합니다. 첨부는 리뷰 메모 위에 번호가 붙은 미리보기로 뜨고, 글에서는 `#1`, `#2`로 가리킵니다. 스케치를 리뷰에 첨부하거나 원본 옆에 새 버전으로 저장할 수 있습니다. 지원되는 정지 이미지의 덮어쓰기는 확인을 거치는 별도 동작입니다.
- **UV 배치:** 도구 모음의 **UV** 버튼을 누르면 모델에 체크무늬를 입히고 3D 화면 옆(미리보기가 좁으면 위)에 UV 배치가 밀려 들어옵니다. 재질 슬롯마다 색이 다르며 범례를 누르면 그 슬롯만 봅니다. 표시한 슬롯이 같은 베이스 색 텍스처를 쓰면 배경에 깔립니다. 휠로 확대, 드래그로 이동, 더블클릭으로 화면 맞춤을 하고, UV 세트가 여럿이면 고를 수 있으며, 모델 위에 포인터를 올리면 해당 UV 위치가 표시됩니다.
- **보기 조절:** 그리드와 목록 모두 파일 종류별로 묶이며 각 묶음을 접을 수 있습니다. 도구 모음에서 노멀, UV 체크무늬, 환경 프리셋을 바꾸고, 와이어프레임 옆 화살표에서 모서리 표시와 X-Ray를 조절합니다. **상세 3D 설정**에 관련 조절을 모아 값을 표시하며, 기본 제공하는 실내 HDR이나 로컬 Radiance HDR을 고를 수 있습니다. HDR을 끄면 이전 배경과 조명으로 돌아갑니다. 정보 탭에서 텍스처·재질·엔진 경로를 바로 복사합니다.
- **전달:** 선택 파일이나 모음의 ZIP, 컨택트 시트, 중복 파일 검사, 리뷰 JSON을 이용할 수 있습니다. **설정 → AI 생성 파일 올리기**로 도구에 관계없이 **AI 생성 받은 파일함**에 추가합니다. 압축은 풀지 않으며 Meshy 등 지원하는 도구의 결과는 **AI 생성**으로 필터링할 수 있습니다.

## AI 리뷰 전달

1. **리뷰**에서 판정을 고르고 **이유**나 요청의 선택지 메모에 문제와 기대하는 결과를 적습니다. 작성 칸에 사진을 붙여넣거나 끌어 놓고, 사진이나 스케치 버튼을 이용해도 됩니다. 첨부는 즉시 저장되고 `#1` 같은 번호가 들어갑니다. 번호를 눌러 다시 인용할 수 있으며, 첨부를 지우면 뒤 번호가 당겨집니다. **리뷰 저장** 또는 `Ctrl+Enter`로 답변을 저장하세요.
2. 빨간 배지는 애셋마다 한 번만 셉니다. 저장한 수정요청·보류 리뷰 중 아직 보내지 않은 것과, AI가 검토해 달라고 올린 애셋을 합친 수입니다. 프로젝트 폴더에서 Tern으로 AI CLI를 열고 네이티브 `tern` 명령이 `PATH`에 있는지 확인하세요.
3. **AI 전달**에는 미응답 요청과 미전달 리뷰가 있는 **검토 대기**, 애셋별 최근 전달 결과가 보이는 **전달함**이 있습니다. 창을 열기만 하면 전송되지 않습니다. 대상을 선택해 개별 또는 일괄 전달하거나, **검토 결과 복사**로 직접 전달한 뒤 완료로 표시하세요. 수정한 답변은 기존 전달 기록을 바꾸지 않고 다시 대기에 들어갑니다.
4. 프롬프트에는 저장된 메모, 애셋 상대 경로, 첨부의 **로컬 절대 경로**가 들어갑니다. 첨부 파일 자체는 보내지 않습니다. 첨부는 `[#1] 종류: 경로`로 적히므로 메모의 `#1`이 어느 파일인지 알 수 있습니다. 신뢰하는 대상으로만 보내세요. 전달 완료는 Tern의 붙여넣기와 Enter 또는 웹훅 수신 성공을 뜻하며, AI가 검토를 끝냈다는 뜻은 아닙니다.

Tern이 없어도 수동 복사와 MCP는 사용할 수 있습니다. Tern은 `tern ls`가 선택한 창에서 세션을 찾으며, 다른 프로젝트나 일반 터미널로는 자동 전달하지 않습니다. 설정 예시의 `ai_dispatch: null` 값을 `{"webhook_url":"https://example.com/review-inbox","label":"팀 AI"}`로 바꾸면 직접 선택할 수 있는 웹훅이 추가됩니다. 허브는 리디렉션을 따르지 않고 해당 URL로 `{"text":"..."}` JSON을 보냅니다. HTTPS 주소(로컬 서비스는 루프백 HTTP도 가능)를 사용하고 URL에 인증 정보, 쿼리, 프래그먼트를 넣지 마세요.

### 검토 대기함

![번호 붙은 콘셉트 아트와 추천 선택지가 보이는 검토 대기함](docs/screenshots/review-inbox.png)

AI가 만든 결과를 사람이 찾아다니지 않아도 되도록, AI가 먼저 검토를 요청할 수 있습니다. AI가 MCP 도구 `request_asset_review`(또는 `POST /api/review-inbox`)로 애셋과 짧은 메모를 올리면 **AI 전달 → 검토 대기**에 카드가 생기고 빨간 배지가 뜹니다.

- 카드에는 AI의 메모가 보입니다. 작성 칸을 벗어나지 않고 **승인**, **수정요청**, **보류**를 고르고 리뷰를 써서 저장합니다. 썸네일이나 애셋 이름, 경로를 누르면 목록에서 해당 애셋이 열립니다. **그림** 번호나 그림 링크를 누르면 쓰던 글은 그대로 두고 가운데 미리보기만 바뀝니다. 그림을 처음 열면 대기함이 미리보기 옆으로 옮겨 가고, 작성 중인 답변은 열린 채로 남습니다. 링크를 따라 다른 애셋을 봤다면 **리뷰로 돌아가기**로 돌아옵니다.
- 대기함과 애셋 리뷰 탭에 AI 요청이 보입니다. 처음에는 AI가 고른 항목이 체크되고 **추천**으로 표시됩니다. 한 번 저장하면 내가 고른 상태가 다시 열립니다. A, B 같은 선택지는 체크하지 않아도 **+ 메모 수정**을 눌러 적을 수 있습니다. **기타**에는 별도 메모 없이 칸 하나에 적습니다. 선택지 메모는 Enter나 Esc로 접으면 한 줄 미리보기가 뜨고, Shift+Enter로 줄을 바꿉니다. 저장은 **리뷰 저장**으로 합니다. 선택지 없이도 **이유**를 남길 수 있고, 기존 리뷰 메모는 읽기 전용으로 남습니다.
- 각 메모와 이유에서 클립 버튼, 붙여넣기, 끌어 놓기로 사진 번호를 넣을 수 있습니다. 연필 버튼으로 이미지나 3D 스케치를 저장하면 시작한 글 칸에 `#N`이 들어갑니다.
- **검토한 N건 AI 전달**은 검토를 마친 카드만 보내고, 아직 보지 않은 요청이 몇 건인지 AI에게 알려 줍니다. **저장하고 바로 전달**은 카드나 애셋 리뷰 탭의 답변 하나를 저장하고 바로 전달합니다. 저장할 변경이 없으면 **리뷰 저장**은 회색 **저장됨**이 되고, 아직 안 보낸 답변은 전달만 할 수 있습니다. 카드의 **×**는 검토 없이 요청만 지웁니다.

로컬 자동화에서는 `GET /api/review-inbox?scope=all|waiting|reviewed`로 요청을 보고, `POST /api/review-inbox`에 `{"items":[{"asset_id":...,"summary":...,"file":...}]}`를 보내 요청을 올리고, `POST /api/review-inbox/dismiss`에 `{"asset_ids":[...]}`를 보내 지웁니다. `POST /api/ai/send`의 `status`에는 `inbox_reviewed`(검토를 마친 요청)와 `actionable`(여기에 미전달 리뷰까지)을 쓸 수 있습니다.

로컬 자동화에서는 `GET /api/ai/status`로 연결 대상과 대기 건수를, `GET /api/reviews`로 전달할 리뷰를 확인할 수 있습니다. `POST /api/ai/send`의 `dry_run`은 실제 전송 없이 프롬프트와 `review_versions`를 돌려줍니다. 수동으로 전달한 후 `{"mark_sent":true,"review_versions":...}`를 보내면 해당 버전만 전달 완료로 표시합니다. `GET /api/ai/mcp-config`는 설정의 MCP 연결 설정과 같은 내용을 돌려줍니다. 변경 요청에는 다른 허브 API와 마찬가지로 `X-Asset-Hub: 1`이 필요합니다.

### MCP 연결

**AI 전달** 왼쪽의 톱니바퀴 **설정**에서 **MCP 연결 설정**을 펼쳐 클라이언트를 고르고 설정을 복사합니다. 같은 메뉴에서 기계용 JSON도 보거나 복사할 수 있습니다. 기존 설정 파일에 합친 다음 클라이언트를 다시 불러오세요.

| 클라이언트 | 설정 파일 |
| --- | --- |
| omp | `.omp/mcp.json` |
| Claude Code | `.mcp.json` |
| Codex | `~/.codex/config.toml` (TOML) |
| Cursor | `.cursor/mcp.json` |

명령줄에서 JSON 설정을 출력할 수도 있습니다.

```bash
python -B mcp_server.py --config path/to/hub_config.json --print-config claude
```

출력 대상은 `omp`, `claude`, `codex`, `cursor`, `generic`(기본)입니다. Codex의 `config.toml`을 직접 편집할 때는 MCP 연결 설정의 TOML을 복사하세요. MCP 서버는 Python 3.11 이상만 필요합니다. MCP `2024-11-05` 및 `2025-03-26`의 줄 구분 JSON과 `Content-Length` 프레이밍을 지원합니다. 설정은 `--config`, `GAMEASSETHUB_CONFIG`, `--root` 안이나 스크립트 옆의 `hub_config.json` 순서로 찾습니다. 웹 서버에서 `--repo-root`를 사용했다면 `--root`를 함께 지정하세요. MCP 연결 설정에서 복사한 내용에는 현재 프로젝트와 상태 경로가 반영됩니다.

`game-asset-hub`의 도구는 `list_pending_reviews`, `get_asset_review`, `update_review_status`, `request_asset_review`, `acknowledge_review`, `list_assets`, `get_hub_status`입니다. 웹과 같은 카탈로그와 리뷰 파일을 사용하므로, 로컬 애셋 정보를 읽고 리뷰를 변경해도 되는 클라이언트에만 연결하세요.

`request_asset_review`는 `question`(질문), `options`(서로 다른 짧은 키 `A`, `B`, `C` 등을 담은 `{key, label}` 2~8개, `other`는 기타용), `recommended`(추천하는 키 배열, 키 하나도 허용, `null`은 추천 없음)를 선택적으로 받습니다. 애셋 하나를 요청할 때나 `items` 안의 각 항목에 넣을 수 있습니다.

`files`에는 검토할 애셋의 파일을 `{path, caption}`으로 최대 32개까지 순서대로 넣습니다. 프로젝트 기준 상대 경로를 정확히 쓰고, 설명은 한 줄(240자 이내, 없으면 `""`)로 적습니다. 카드에서 애셋을 열면 대기함은 목록의 첫 파일을 엽니다. `file`은 설명 없는 한 개짜리 형식으로 계속 쓸 수 있지만 둘을 함께 보내지는 마세요. 목록은 판마다 따로 남습니다.

`summary`, `question`, 선택지 `label`에 `[[image:PROJECT/RELATIVE/FILE.png]]`를 쓰면 카탈로그에 있는 파일의 미리보기 링크가 됩니다. 다른 애셋이나 이전 판의 파일도 가리킬 수 있습니다. 폴더는 `/`로 구분하세요. 파일 이름만 적어도 요청의 `files` 항목 하나와 겹치지 않게 맞으면 링크가 됩니다. 링크는 그 경로의 파일을 가리킬 뿐, 그때의 그림을 따로 보관하지 않습니다. 검수자가 쓰는 `#1` 첨부 번호와는 별개입니다.

```json
{
  "asset_id_or_path": "Props/Lantern",
  "files": [
    {"path": "Assets/Props/Lantern/LanternFront.png", "caption": "호박색 유리가 보이는 정면"},
    {"path": "Assets/Props/Lantern/LanternSide.png", "caption": "손잡이 받침이 보이는 옆면"}
  ],
  "summary": "LanternFront.png를 [[image:Assets/Props/Crate/CrateSide.png]]와 같이 봐 주세요.",
  "question": "옆에서 봤을 때 손잡이가 잘 보이나요?",
  "options": [{"key": "A", "label": "현재 받침 유지"}, {"key": "B", "label": "받침을 두껍게 변경"}]
}
```

인스펙터, 검토 대기함, 애셋 목록에서 같은 판 번호와 상태를 확인할 수 있습니다. 보낸 답변은 읽기 전용으로 남습니다. **답변 고치기**를 눌러 수정한 뒤 저장하면 **고침, 다시 보내야 함**으로 표시됩니다. 새 요청이 오면 이전 판은 처리 완료로 기록되고 검토 이력에 남습니다.

AI는 전달문에 적힌 `asset_id_or_path`(애셋 ID), `round`(판 번호), `answer_version`(답변 버전)을 그대로 넣어 `acknowledge_review`를 호출합니다. 받으면 `state: "received"`와 진행 상황을, 처리를 마치면 `state: "handled"`와 결과를 한국어 한 줄 `note`로 남깁니다. 고친 답변을 다시 받은 경우 새 답변 버전을 사용하세요.

선택지나 답변이 있으면 `list_pending_reviews`의 각 항목 `choice`와 `get_asset_review`의 `review.choice`에서 `question`, `options`, `picked`, `other`, `reason`, `recommended`(항상 배열)를 읽을 수 있습니다. `option_notes`에는 A, B 같은 선택지의 메모만 담깁니다. 예전에 별도로 저장한 기타 메모는 읽을 때 `other` 내용 뒤에 붙습니다. 기타를 체크하고 내용은 비워 두면 `other_checked`가 `true`입니다. 기존 리뷰 메모는 별개이며 MCP의 `note`로 계속 수정할 수 있습니다. AI 전달에는 추천, 실제 선택, 각 메모, 이유와 사진 번호가 포함됩니다.

같은 애셋에 새 요청이 오면 새 검토로 시작하며, 그 요청의 답변을 저장하기 전에는 검토 대기에 남습니다. AI 전달에 옛 상태, 답변이나 사진을 섞지 않습니다. 이전 검토는 미리보기의 **이전 검토**나 MCP `get_asset_review`의 `review.history` (`kind: "round"`)에서 다시 읽을 수 있습니다.

미리 체크된 추천을 그대로 두면 `used_precheck: true`와 함께 저장되고 **선택 (추천 그대로)**로 전달됩니다. 직접 고르면 추천과 같아도 이 표시가 없고, 체크를 모두 풀면 `picked: []`로 저장됩니다.

### 취향 기록

**설정 → 취향 기록 → 리뷰 답변 기록**은 기본으로 꺼져 있습니다. 켜면 그때부터 새로 쓰거나 수정한 답변을 `taste_log.jsonl`과 날짜별 `YYYY-MM-DD.md`에 기록합니다. 저장 위치를 비우면 허브 상태 폴더를 쓰며, 다른 위치는 전체 경로로 지정합니다. Markdown에는 질문, 판정, 선택, 메모, 사진 링크가 들어갑니다. 기록 폴더 밖의 링크는 로컬 파일만 가리킵니다. 끄더라도 기존 기록은 남고, 쓰기 오류가 나도 리뷰 저장은 유지됩니다. `get_hub_status`는 `config.taste_log`와 `config.taste_enabled`를 표시합니다.

## 단축키

| 단축키 | 동작 |
| --- | --- |
| `/`, `?` | 검색으로 이동, 현재 단축키 목록 |
| `Ctrl+K` / `Cmd+K`, `Shift+F10` | 동작 찾기, 선택한 파일이나 폴더 동작 |
| `F`, `Shift+F` | 미리보기 크게 보기, 화면 맞춤 |
| `Home`, `1`–`7` | 시점 초기화, 3D 뷰어에 초점이 있을 때 축 방향 선택 |
| `W` / `A` / `S` / `D`, `Q` / `E`, `Shift` | 3D 캔버스에서 앞·왼쪽·뒤·오른쪽, 아래·위로 이동하거나 가속합니다. 이동 중 드래그하면 제자리에서 둘러보고, 이동 키를 놓으면 다시 모델 중심으로 회전합니다. |
| `Space`, `Esc` | 초점을 둔 미디어 재생/일시정지, 현재 메뉴나 대화상자 닫기 |
| `Ctrl+Enter` | 현재 리뷰 저장 |
| `B` / `A` / `R` / `O` / `T` / `I` / `E` / `V` | 그리기 스튜디오의 브러시 / 화살표 / 사각형 / 타원 / 텍스트 / 스포이드 / 지우개 / 화면 이동 |
| `Ctrl+Z` / `Ctrl+Y` | 그리기 실행 취소 / 다시 실행 |

## 테스트와 출처

소스 폴더에서 `python -B -m unittest test_asset_hub`를 실행합니다. Node.js가 있으면 브라우저 모듈도 검사합니다. Python Playwright, Microsoft Edge, 인터넷 연결이 있으면 `ASSETHUB_BROWSER_TESTS=1`로 브라우저 시나리오를 실행할 수 있습니다.

개발, 테스트, 풀 리퀘스트는 [기여 안내](CONTRIBUTING.ko.md)를 참고하세요.

스튜디오 화면은 [Game Asset Manager](https://github.com/iam-aydin/Game-Asset-Manager)를 참고했습니다. 3D 뷰어는 [Three.js](https://threejs.org/)를 사용하고, Blender 썸네일은 [Blender의 `.blend` 헤더와 블록 형식](https://github.com/blender/blender/blob/main/scripts/modules/_blendfile_header.py)을 읽습니다. 스크린샷에는 절차적으로 만든 예제 애셋을 사용했습니다.

기본 제공하는 실내 HDR은 Poly Haven의 Greg Zaal 작품 [Lebombo](https://polyhaven.com/a/lebombo)이며 [CC0](https://polyhaven.com/license)입니다. 와이어프레임 조절은 Blender의 [뷰포트 음영과 X-Ray](https://docs.blender.org/manual/en/latest/editors/3dview/display/shading.html)를 참고했습니다.

[GameDevHub](https://github.com/SoftHamzzi/GameDevHub)는 이 스튜디오를 게임 제작 워크플로와 ProjectMap 대시보드에 연결합니다.

[GNU AGPL v3.0 라이선스](LICENSE) · © 2026 SoftHamzzi · [GitHub](https://github.com/SoftHamzzi/GameAssetHub)
