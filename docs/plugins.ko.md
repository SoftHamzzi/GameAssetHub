# 플러그인

[English](plugins.md)

플러그인은 `plugin.json`과 JavaScript 파일이 든 작은 폴더입니다. 정보 탭의 패널, 파일 메뉴의 동작, 선택한 파일에 쓰는 동작, 허브가 보여 주지 못하는 파일 형식의 미리보기를 추가할 수 있습니다. 빌드 과정도, 설치할 패키지도, 서버 코드도 없습니다.

## 플러그인 쓰기

모든 설정은 **설정 → 플러그인**에 있습니다.

1. **ZIP으로 설치**를 누르거나, **플러그인 폴더 열기**로 연 폴더(상태 폴더의 `plugins/`)에 플러그인 폴더를 넣고 **플러그인 다시 불러오기**를 누릅니다.
2. 스위치를 누릅니다. 창에서 추가되는 기능과 할 수 있는 일을 확인한 뒤 **허용하고 켜기**를 누릅니다.
3. 나중에는 **자세히**에서 같은 내용을 보고, 플러그인의 옵션을 바꾸거나 제거합니다.

허용하기 전까지 플러그인은 꺼져 있습니다. 허브는 허용한 파일의 내용을 기억하므로, 하나라도 바뀌면 다시 확인할 때까지 꺼 둡니다. 직접 끈 플러그인은 파일이 그대로면 묻지 않고 다시 켜집니다. **제거**하면 폴더가 `plugins/.removed/`로 옮겨집니다. 필요 없어지면 직접 지우세요.

예제 두 개가 꺼진 상태로 들어 있습니다.

- **텍스처 검사**: 텍스처가 너무 크거나, 2의 거듭제곱이 아니거나, 정한 접두어로 시작하지 않는지 알려 줍니다. 패널, 메뉴 동작, 선택한 파일을 검사해 태그를 붙이는 동작이 있습니다.
- **Aseprite 미리보기**: `.aseprite`와 `.ase` 파일을 보고 재생하며 PNG 스프라이트 시트로 저장합니다.

플러그인 때문에 화면이 멈추면 허브를 `--no-plugins`로 시작하세요. 플러그인을 하나도 불러오지 않으며, 설정에서 끄거나 제거할 수 있습니다.

## 5분 만에 만들기

1. **설정 → 플러그인 → 플러그인 직접 만들기**를 엽니다. `my-plugin` 같은 ID와 이름을 입력하고 **시작 파일 만들기**를 누르면 새 폴더의 경로가 나옵니다.
2. 목록에서 플러그인을 켜고 아무 파일이나 엽니다. 정보 탭에 파일 크기와 **Copy path** 버튼이 있는 패널이 생깁니다.
3. 새 폴더의 `main.js`를 열어 첫 문단의 내용을 바꿉니다.

   ```js
   size.textContent = file.size > 10 * 1024 ** 2 ? '큰 파일입니다.' : '적당한 크기입니다.';
   ```

4. **플러그인 다시 불러오기**를 누릅니다. 내용이 바뀌었으므로 다시 물어봅니다. 켜고 패널을 확인하세요.
5. 나눠 주려면 폴더를 ZIP으로 압축합니다. 받은 사람은 **ZIP으로 설치**를 누르면 됩니다.

문제가 생기면 플러그인이 보일 자리와 설정의 해당 항목에 오류가 나옵니다. `console.log` 출력은 브라우저 개발자 도구에서 볼 수 있습니다.

## plugin.json

```json
{
  "id": "my-plugin",
  "name": {"en": "My plugin", "ko": "내 플러그인"},
  "version": "1.0.0",
  "api_version": 1,
  "min_hub_version": "1.2.2",
  "author": "만든 사람",
  "description": "하는 일을 한 문장으로 적습니다.",
  "entry": "main.js",
  "permissions": {"files": "이미지 크기를 읽습니다."},
  "contributes": {"panel": {"title": "내 플러그인", "extensions": [".png"]}},
  "settings": []
}
```

`permissions`와 `settings`를 뺀 모든 항목이 필요합니다. 허브가 모르는 항목은 오류로 처리하므로, 잘못 쓴 이름을 바로 알려 줍니다.

| 항목 | 값 |
| --- | --- |
| `id` | 영문 소문자, 숫자, 하이픈 2~48자. 폴더 이름과 같아야 합니다. |
| `name`, `author`, `description` | 글자. 각각 64, 64, 300자까지입니다. |
| `version`, `min_hub_version` | `1.0.0` 형식. 허브가 `min_hub_version`보다 오래되면 쓸 수 없다고 표시합니다. |
| `api_version` | `1` |
| `entry` | 시작할 `.js` 또는 `.mjs` 파일 |

글자는 문자열 하나로 쓰거나, `en`이 들어 있는 언어별 객체로 씁니다: `{"en": "Size", "ko": "크기"}`

### contributes

아래에서 하나 이상을 씁니다. 각각 시작 파일에 같은 이름의 함수가 있어야 합니다.

| 키 | 항목 | 나타나는 곳 |
| --- | --- | --- |
| `panel` | `title`, 선택: `kinds`, `extensions` | 연 파일의 정보 탭 |
| `viewer` | `extensions` | 미리보기 영역. 허브에 미리보기가 없는 파일 형식만 됩니다. |
| `actions` | `id`, `label`, 선택: `dialog`, `kinds`, `extensions`. 8개까지 | 파일의 오른쪽 클릭 메뉴와 **…** 메뉴 |
| `batch` | `id`, `label`, 선택: `dialog`. 8개까지 | 선택한 파일의 작업 막대 |

`extensions`는 점을 포함한 소문자입니다. `kinds`는 `image`, `model`, `audio`, `video`, `blend` 같은 허브의 파일 종류입니다. 둘 중 하나에 맞는 파일에 나타나며, 둘 다 없으면 모든 파일에 나타납니다. `"dialog": true`를 쓰면 동작이 창으로 열려 화면을 보여 줄 수 있습니다. 없으면 보이지 않게 실행되며 1분까지 쓸 수 있습니다.

### permissions

필요한 것만 적고, 사용자가 읽을 이유를 함께 씁니다. 권한 없이 부른 기능은 실패합니다.

| 권한 | 쓸 수 있는 기능 |
| --- | --- |
| `files` | `hub.readFile` |
| `tags` | `hub.addTag`, `hub.removeTag` |
| `clipboard` | `hub.copy` |
| `download` | `hub.download` |

플러그인은 사용한 에셋의 이름, 경로, 크기, 상태, 태그를 항상 받습니다. 권한 확인 화면에도 나옵니다.

### settings

32개까지 쓸 수 있습니다. 입력 칸은 허브가 그리고 값도 허브가 검사합니다.

```json
[
  {"key": "grid", "type": "boolean", "label": "격자 보기", "default": true},
  {"key": "limit", "type": "number", "label": "한도", "default": 4, "min": 1, "max": 16, "step": 1},
  {"key": "prefix", "type": "text", "label": "접두어", "help": "예: T_", "default": ""},
  {"key": "mode", "type": "choice", "label": "방식", "default": "a",
   "options": [{"value": "a", "label": "첫째"}, {"value": "b", "label": "둘째"}]}
]
```

## 시작 파일

```js
export default {
  panel(hub, context) {},
  viewer(hub, context) {},
  actions: {myAction(hub, context) {}},
  batch: {myReport(hub, context) {}},
};
```

함수는 부를 때마다 새 프레임에서 실행되며 `async`여도 됩니다. 화면은 `document.body`에 그립니다. 허브의 색은 CSS 변수로 들어 있습니다: `--bg`, `--panel`, `--surface`, `--border`, `--text`, `--muted`, `--accent`, `--accent-soft`, `--ok`, `--danger`, `--hold`. 버튼, 입력 칸, 표는 이미 허브와 비슷한 모양이고 `primary`, `muted`, `ok`, `bad`, `warn`, `row` 클래스를 바로 쓸 수 있습니다. 패널 높이는 내용에 맞춰지며 600픽셀까지 커집니다.

화면이 준비되면 함수를 끝내고, 나머지는 버튼 누르기 같은 이벤트에서 처리하세요. 파일을 불러오는 데 10초가 넘거나, 함수가 끝나지도 허브를 부르지도 않은 채 60초가 지나면 허브가 플러그인을 멈춥니다.

### context

```js
{
  file: 'Assets/Lamp/T_Lamp.png',   // 연 파일. 선택한 파일에 쓰는 동작에서는 null
  files: [{path, name, ext, kind, size, asset}],
  assets: [{id, name, status, tags}],
}
```

패널, 미리보기, 메뉴 동작에서는 연 파일이 `files`의 첫 번째입니다. 패널과 미리보기는 같은 에셋의 다른 파일도 받습니다. 선택한 파일에 쓰는 동작은 선택한 파일을 받습니다. `asset`은 파일이 속한 에셋의 ID이며 없으면 `null`입니다.

### hub

| 이름 | 하는 일 |
| --- | --- |
| `api` | `1` |
| `locale` | `ko-KR` 같은 화면 언어 |
| `settings` | 플러그인 설정값 |
| `text(value)` | `{en, ko, …}`에서 화면 언어를 고릅니다 |
| `pluginFile(path)` | 플러그인에 든 파일을 `Blob`으로 줍니다 |
| `await readFile(path, {start, end}?)` | `context.files`의 파일을 `ArrayBuffer`로 읽습니다. 전체 또는 `start`부터 `end` 앞까지 |
| `await addTag(assetIds, tag)`, `await removeTag(assetIds, tag)` | `context.assets`의 에셋에 태그를 붙이거나 뗍니다. ID 하나 또는 목록 |
| `await copy(text)` | 글자를 복사합니다 |
| `await download(name, data)` | 64MB까지의 `Blob`, 바이트, 글자를 브라우저 다운로드로 저장합니다 |
| `await notify(text)` | 짧은 알림을 보여 줍니다 |
| `await open(path)` | `context.files`의 파일을 허브에서 엽니다 |

실패한 호출은 사용자 언어로 된 메시지를 담은 `Error`를 던집니다. 처리하지 않은 오류가 나면 플러그인이 멈추고 오류가 표시됩니다.

플러그인의 다른 파일에는 웹 주소가 없습니다. `URL.createObjectURL(hub.pluginFile('icon.png'))`를 쓰거나, 두 번째 스크립트라면 그 주소를 `import()`하세요. 일반적인 `import './other.js'`는 되지 않습니다.

## 파일과 한도

- `.js`, `.mjs`, `.json`, `.css`, `.html`, `.txt`, `.md`, `.svg`, `.png`, `.jpg`, `.webp`, `.gif`, `.woff2` 파일을 씁니다. 다른 파일, 숨김 파일, `node_modules`는 제외합니다.
- 파일 200개, 16MB까지이며 ZIP은 8MB까지입니다. ZIP에는 파일을 바로 넣거나 폴더 하나에 담습니다.
- `../file` 같은 위험한 이름이나 링크가 하나라도 있으면 ZIP 전체를 거부합니다.

## 어디까지 믿을 수 있나

허브 서버는 플러그인 코드를 실행하지 않습니다. 플러그인은 격리된 브라우저 프레임에서 실행되며 허브 화면, 주소, 쿠키, 저장된 데이터에 접근할 수 없습니다. 프레임의 페이지 정책이 네트워크로 불러오거나 보내는 것을 막습니다. 허브와는 `hub` 객체로만 이야기하고, 허브는 권한과 값, 그리고 사용자가 플러그인을 쓴 파일이나 에셋인지를 검사합니다. 플러그인은 에셋 파일을 바꾸거나 지울 수 없습니다.

그래도 남는 한계가 있으니 믿을 수 있는 플러그인만 켜세요.

- 이런 프레임에서 WebRTC를 막는 방법이 브라우저에 아직 없습니다. 악의적으로 만든 플러그인은 읽을 수 있는 내용을 이 길로 내보낼 수 있습니다.
- 계산을 끝없이 하는 플러그인은 화면을 멈출 수 있습니다. 탭을 닫고 `--no-plugins`로 시작하세요.
- `clipboard`와 `download` 권한이 있으면 플러그인이 사용자의 클릭 없이 실행할 수 있습니다. 복사할 때는 허브가 알림을 보여 줍니다.
