# Contributing to Game Asset Hub

[한국어](CONTRIBUTING.ko.md)

## Run from a checkout

```sh
git clone https://github.com/SoftHamzzi/GameAssetHub.git
cd GameAssetHub
python server.py --dir "/path/to/test-assets"
```

Use Python 3.11 or newer and a folder of shareable test assets. Open the loopback URL printed by the server (usually `http://127.0.0.1:8765`). Press Ctrl+C to stop it. See the [README](README.md) for project configuration and MCP setup.

Keep the hub local-only: use the Python standard library and plain static HTML, CSS, and JavaScript. Do not add package installs or a build step. The optional 3D viewer loads Three.js on demand and needs internet access and WebGL 2. Keep engine-specific behavior behind the engine setting and update every supported language when changing UI text.

## Test

```sh
python -B -m unittest test_asset_hub test_phone test_notifications
```

- The tests open no window. They set `ASSETHUB_NO_SCREEN=1`, and a hub that runs with it opens no page, folder or program and does not use Tern. Set it for a trial server too when nobody should be disturbed.
- The default suite needs neither a browser nor Blender. With Node.js on `PATH`, it also runs the browser-module checks.
- For browser tests, install Python Playwright and Microsoft Edge, then set `ASSETHUB_BROWSER_TESTS=1` and rerun the suite with internet access. In PowerShell, use `$env:ASSETHUB_BROWSER_TESTS = '1'`; in a POSIX shell, prefix the test command with `ASSETHUB_BROWSER_TESTS=1`.
- The automated `.blend` thumbnail tests use fixtures, not Blender. To check interactive `.blend` previews manually, install Blender and open a shareable `.blend` in the hub. Set `BLENDER_EXE` to the executable if the hub cannot find it.

## Issues and pull requests

Search [existing issues](https://github.com/SoftHamzzi/GameAssetHub/issues) first. The forms apply `bug` for broken behavior, `enhancement` for improvements, and `question` for help. Maintainers may add triage labels such as `documentation` or `accessibility`. For vulnerabilities, follow the [security policy](SECURITY.md), not the public issue forms.

Keep pull requests focused, link the related issue, and report tests run and opt-in checks skipped. Include before and after screenshots for UI changes. Use shareable fixtures and redact secrets and private project paths. Reviewers check that the change solves the reported problem, that evidence covers the affected behavior, and that the patch fits the project principles above.

For a user-visible change, add one short bullet under `## Unreleased` in [CHANGELOG.md](CHANGELOG.md). If the heading is missing, add it above the latest release. Say what someone can now do or what no longer goes wrong, not which code changed. For example: “Keep the selected asset visible when changing the sort order.” Internal-only changes do not need a line.

## Releases

Nobody creates a GitHub release by hand. Maintainers push a version tag and the tag workflow publishes the release with its files; follow [Publishing a release](README.md#publishing-a-release).
