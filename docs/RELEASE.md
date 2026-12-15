# Lamina Desktop Release Guide

Lamina desktop installers for **macOS Apple Silicon** (`.dmg`) and **Windows x64** (`.exe` / `.msi`) are built automatically via GitHub Actions (`.github/workflows/release-desktop.yml`) and published to GitHub Releases along with `latest.json` for optional in-app updates.

---

## 1. 무료 서명 키 생성 (`tauri signer generate`) 및 공개키 등록

Tauri v2의 내장 업데이터(`tauri-plugin-updater`)는 무료 로컬 Ed25519 키 쌍으로 업데이트 아티팩트를 검증합니다.

1. 로컬에서 키 쌍을 생성합니다(비밀번호 입력 권장):
   ```bash
   npx --prefix frontend tauri signer generate -w ~/.tauri/lamina.key
   ```
2. 터미널에 출력된 **공개키(Public Key)** 문자열을 복사해 [`src-tauri/tauri.conf.json`](../src-tauri/tauri.conf.json)의 `plugins.updater.pubkey` 필드에 붙여넣습니다:
   ```json
   "plugins": {
     "updater": {
       "pubkey": "<YOUR_PUBLIC_KEY_HERE>",
       "endpoints": [
         "https://github.com/zxlxn/lamina/releases/latest/download/latest.json"
       ]
     }
   }
   ```
   > **참고:** `~/.tauri/lamina.key` 개인키는 절대 Git에 커밋하지 마세요.

---

## 2. GitHub Secrets 등록

GitHub 저장소의 **Settings → Secrets and variables → Actions → New repository secret**에서 아래 2개의 Secret을 등록합니다:

- `TAURI_SIGNING_PRIVATE_KEY`: `~/.tauri/lamina.key` 파일의 전체 내용
- `TAURI_SIGNING_PRIVATE_KEY_PASSWORD`: 키 생성 시 설정한 비밀번호(비밀번호 없이 생성했다면 빈 값 또는 미설정)

---

## 3. 버전 태그 푸시 (`git tag` → 자동 릴리스)

1. 릴리스할 버전을 아래 파일에 맞춰 동기화한 뒤 커밋합니다:
   - `src-tauri/tauri.conf.json` (`"version"`)
   - `src-tauri/Cargo.toml` (`version`)
   - `frontend/package.json` (`"version"`)
2. `v*` 형식의 Git 태그를 생성하고 푸시합니다:
   ```bash
   git tag v1.0.0
   git push origin v1.0.0
   ```
3. GitHub Actions **Release Desktop (macOS & Windows)** 워크플로가 `macos-latest` (`aarch64-apple-darwin`)와 `windows-latest` (`x86_64-pc-windows-msvc`) 빌드를 완료하면 GitHub Releases에 서명된 설치 파일과 `latest.json`이 자동으로 업로드됩니다.
