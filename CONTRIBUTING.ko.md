# Game Asset Hub 기여 안내

[English](CONTRIBUTING.md)

## 저장소에서 실행하기

```sh
git clone https://github.com/SoftHamzzi/GameAssetHub.git
cd GameAssetHub
python server.py --dir "/path/to/test-assets"
```

Python 3.11 이상과 공유 가능한 테스트 에셋 폴더를 사용하세요. 서버가 출력한 로컬 주소(보통 `http://127.0.0.1:8765`)를 엽니다. 종료하려면 Ctrl+C를 누르세요. 프로젝트 설정과 MCP 연결 방법은 [README](README.ko.md)를 참고하세요.

허브는 로컬에서만 실행합니다. Python 표준 라이브러리와 정적 HTML, CSS, JavaScript 파일을 사용하고, 패키지 설치나 빌드 단계를 추가하지 마세요. 선택 기능인 3D 뷰어는 필요할 때 Three.js를 불러오며, 인터넷 연결과 WebGL 2가 필요합니다. 특정 엔진 전용 동작은 엔진 설정에 따라 적용하고, UI 문구를 바꿀 때는 지원하는 모든 언어를 함께 수정하세요.

## 테스트하기

```sh
python -B -m unittest test_asset_hub test_phone test_notifications
```

- 테스트는 창을 열지 않습니다. 테스트가 `ASSETHUB_NO_SCREEN=1`을 설정하며, 이 값이 있는 허브는 페이지, 폴더, 프로그램을 열지 않고 Tern도 쓰지 않습니다. 시험용 서버를 조용히 띄울 때도 이 값을 설정하세요.
- 기본 테스트에는 브라우저나 Blender가 필요하지 않습니다. `PATH`에 Node.js가 있으면 브라우저 모듈 검사도 실행합니다.
- 브라우저 테스트를 실행하려면 Python용 Playwright와 Microsoft Edge를 설치하고, 인터넷에 연결한 상태에서 `ASSETHUB_BROWSER_TESTS=1`을 설정한 뒤 같은 테스트 명령을 다시 실행하세요. PowerShell에서는 `$env:ASSETHUB_BROWSER_TESTS = '1'`을 실행하고, POSIX 셸에서는 테스트 명령 앞에 `ASSETHUB_BROWSER_TESTS=1`을 붙이세요.
- 자동 `.blend` 썸네일 테스트는 Blender 대신 테스트 데이터를 사용합니다. 조작 가능한 `.blend` 미리보기를 수동으로 확인하려면 Blender를 설치하고 허브에서 공유 가능한 `.blend` 파일을 여세요. 허브가 Blender를 찾지 못하면 `BLENDER_EXE`에 실행 파일 경로를 지정하세요.

## 이슈와 풀 리퀘스트

먼저 [기존 이슈](https://github.com/SoftHamzzi/GameAssetHub/issues)를 검색하세요. 양식에 따라 오류는 `bug`, 개선 제안은 `enhancement`, 사용 질문은 `question` 라벨이 붙습니다. 관리자는 `documentation`, `accessibility` 등 분류용 라벨을 추가할 수 있습니다. 보안 취약점은 공개 이슈 대신 [보안 정책](SECURITY.md)에 따라 신고하세요.

풀 리퀘스트는 한 가지 주제에 집중하고 관련 이슈를 링크하세요. 실행한 테스트와 건너뛴 선택 검사를 적고, UI 변경에는 변경 전후 스크린샷을 첨부하세요. 공유 가능한 테스트 데이터를 쓰고 비밀 정보와 비공개 프로젝트 경로는 가리세요. 리뷰에서는 제보된 문제가 해결되는지, 검증 근거가 변경된 동작을 다루는지, 위 원칙을 지키는지 확인합니다.

사용자가 체감하는 변경은 [CHANGELOG.md](CHANGELOG.md)의 `## Unreleased` 아래에 짧게 한 줄 추가하세요. 제목이 없다면 최신 릴리스 위에 만드세요. 코드에서 무엇을 바꿨는지 대신 사용자가 이제 무엇을 할 수 있는지, 또는 어떤 문제가 더 이상 발생하지 않는지 적으세요. 예: ‘정렬 순서를 바꿔도 선택한 에셋이 화면에 남습니다.’ 내부 변경만 있다면 추가하지 않아도 됩니다.

## 릴리스

GitHub 릴리스는 누구도 직접 만들지 않습니다. 관리자가 버전 태그를 올리면 태그 워크플로가 파일과 함께 발행합니다. [릴리스 발행](README.ko.md#릴리스-발행)을 따르세요.
